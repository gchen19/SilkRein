"""A derived library symbol, flattened as KiCad flattens it (SR-3093).

``(symbol "C" (extends "P") …)`` holds only fields: pins, graphics, units and
flags are ``P``'s, and KiCad loads nothing from a library that has no ``P``.
:func:`flatten_symbol` writes out what ``LIB_SYMBOL::Flatten`` (KiCad 10.0.0,
``eeschema/lib_symbol.cpp``) makes of the two:

* a mandatory field, the keywords and the footprint filters are the derived
  symbol's unless empty, then the parent's (a field whole, position included);
* any other field is the derived symbol's, empty or not, else the parent's;
* all else is the root's: whatever else the derived symbol states is ignored,
  except the files it embeds.

Every list is copied as it is written; only symbol names change.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

from silkroute.parts.symbols.library_text import _BOM, _HEAD, _TOKEN, _code, _Scan, _scan, _unquote

_ARG = r'(?:"[^"\\]*(?:\\.[^"\\]*)*"|[^\s()"]+)'
_NAMED = re.compile(rf'\(\s*(?:symbol|extends|property)\s*(?:private\s+)?({_ARG})', re.DOTALL)
_PROPERTY = re.compile(rf'\(\s*property\s+(?:private\s+)?{_ARG}\s*({_ARG})', re.DOTALL)
_VERSION = re.compile(r'\(\s*(?:version\s+"?(\w+)|symbol\b)')
_UNIT = re.compile(r'_\d+_\d+$')
_MANDATORY = {n.lower(): n for n in (
    "Reference", "Value", "Footprint", "Datasheet", "Description")}
# Not fields to KiCad, but with the same rule: an empty one inherits.
_EMPTY_INHERITS = {*_MANDATORY.values(), "ki_keywords", "ki_fp_filters"}
# These KiCad takes from the immediate parent, derived or not.
_PARENT_FLAGS = ("exclude_from_sim", "in_bom", "on_board")
_TILDE_IS_TEXT = 20250318  # in an older file, "~" is an empty field


class DerivedSymbolError(ValueError):
    """The symbol cannot be flattened; the message says why."""


def _refuse(why: str) -> NoReturn:
    raise DerivedSymbolError(why)


@dataclass(frozen=True)
class _Item:
    """One list directly inside another: its tag, the name it carries (as it
    reads; for a ``symbol``, ``extends`` or ``property``), its text."""
    tag: str
    name: str
    text: str


def _atom(token: str) -> str:
    return _unquote(token) if token.startswith('"') else token


def _items(block: str) -> list[_Item]:
    """The lists directly inside ``block``, a list that is whole."""
    block = _code(block)
    out: list[_Item] = []
    depth = start = 0
    for m in _TOKEN.finditer(block):
        if m[0] == "(":
            depth += 1
            if depth == 2:
                start = m.start()
        elif m[0] == ")":
            depth -= 1
            if depth == 1:
                text = block[start:m.end()]
                head, named = _HEAD.match(text), _NAMED.match(text)
                out.append(_Item(head[1] if head else "",
                                 _atom(named[1]) if named else "", text))
    return out


def _name(name: str) -> str:
    """As KiCad compares symbol names."""
    return name.replace("{slash}", "/")


def extends_of(block: str) -> str | None:
    """The parent a symbol names, or ``None`` when it is not derived."""
    return next((i.name for i in _items(block) if i.tag == "extends"), None)


# --- finding the chain -------------------------------------------------------

def _read(path: Path) -> str:
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _refuse(f"{path} cannot be read: {exc}")
    return text.removeprefix(_BOM).replace("\r\n", "\n")


def _version(text: str) -> str:
    m = _VERSION.search(text)
    return (m[1] or "") if m else ""


def _blocks(scan: _Scan) -> dict[str, str]:
    return {_name(n): scan.text[s:e] for n, s, e in scan.symbols}


def _siblings(path: Path, name: str) -> Iterator[tuple[Path, str]]:
    """The other files of a per-symbol library that may hold ``name``, the one
    called that first."""
    if path.parent.suffix != ".kicad_symdir":
        return
    files = {p.stem: p for p in sorted(path.parent.glob("*.kicad_sym")) if p != path}
    first = files.pop(name.replace("/", "{slash}"), None)
    if first is not None:
        yield first, _read(first)
    for sibling in files.values():
        if name in _name(text := _read(sibling)):
            yield sibling, text


def _parent_block(path: Path, own: dict[str, str], version: str,
                  child: str, parent: str) -> str:
    if parent in own:
        return own[parent]
    for where, text in _siblings(path, parent):
        if (block := _blocks(_scan(text)).get(parent)) is None:
            continue
        if _version(text) != version:
            _refuse(
                f"symbol {child!r} is in library format {version or '?'} and its "
                f"parent {parent!r} in {_version(text) or '?'} ({where}); save both "
                f"in one format")
        return block
    _refuse(
        f"symbol {child!r} extends {parent!r}, which is not in its library ({path}); "
        f"KiCad cannot load it either")


def _chain(path: Path, own: dict[str, str], version: str, name: str) -> list[str]:
    """The blocks from the symbol up to the root it is derived from."""
    blocks, seen = [own[name]], [name]
    while (parent := extends_of(blocks[-1])) is not None:
        parent = _name(parent)
        if parent in seen:
            _refuse(
                f"symbol {name!r} extends itself: {' -> '.join([*seen, parent])} ({path})")
        blocks.append(_parent_block(path, own, version, seen[-1], parent))
        seen.append(parent)
    return blocks


# --- flattening --------------------------------------------------------------

def _fields(items: list[_Item]) -> dict[str, str]:
    """``{field: property text}``. A repeated user field is another field to
    KiCad, which numbers it."""
    out: dict[str, str] = {}
    for item in items:
        if item.tag != "property":
            continue
        key = _MANDATORY.get(item.name.lower(), item.name)
        if key == "ki_description":  # a v7 file's Description
            key = "Description"
        if key in out and key not in _EMPTY_INHERITS:
            key = next((k for n in range(1, 10) if (k := f"{key}_{n}") not in out), key)
        out[key] = item.text
    return out


def _is_empty(prop: str, key: str, version: str) -> bool:
    m = _PROPERTY.match(prop)
    value = _atom(m[1]) if m else ""
    if value == "~" and version.isdigit() and int(version) < _TILDE_IS_TEXT:
        return True
    return not (value.split() if key == "ki_fp_filters" else value)


def _merged_fields(chain: list[list[_Item]], version: str) -> list[str]:
    fields = _fields(chain[-1])
    for items in reversed(chain[:-1]):
        for key, text in _fields(items).items():
            if key == "ki_locked" or (
                    key in fields and key in _EMPTY_INHERITS
                    and _is_empty(text, key, version)):
                continue
            fields[key] = text
    return list(fields.values())


def _embedded_files(root: list[_Item], own: list[_Item]) -> list[str]:
    """The root's embedded files and the derived symbol's other ones."""
    files: dict[str, str] = {}
    lists = [i.text for i in (*root, *own) if i.tag == "embedded_files"]
    for text in lists:
        for item in _items(text):
            names = [i.text for i in _items(item.text) if i.tag == "name"]
            files.setdefault(names[0] if names else item.text, item.text)
    if not lists:
        return []
    return ["(embedded_files" + "".join(f"\n\t\t\t{f}" for f in files.values()) + "\n\t\t)"]


def _flatten(blocks: list[str], header: str, version: str) -> str:
    """One symbol from the blocks of a chain, derived first; ``header`` is its
    name as the library writes it."""
    chain = [_items(b) for b in blocks]
    root = chain[-1]
    flags = {i.tag: i.text for i in chain[1] if i.tag in _PARENT_FLAGS}
    before: list[str] = []
    after: list[str] = []
    for item in root:
        if item.tag in ("property", "embedded_files"):
            continue
        if item.tag == "symbol":
            unit = _UNIT.search(item.name)
            if unit is None:
                _refuse(f"unit {item.name!r} has no unit number")
            named = _NAMED.match(item.text)
            assert named is not None
            after.append(f'{item.text[:named.start(1)]}"{header}{unit[0]}"'
                         f'{item.text[named.end(1):]}')
        elif item.tag in _PARENT_FLAGS:
            if item.tag in flags:
                before.append(flags.pop(item.tag))
        else:
            (after if after or item.tag == "embedded_fonts" else before).append(item.text)
    before += flags.values()
    parts = [*before, *_merged_fields(chain, version), *after,
             *_embedded_files(root, chain[0])]
    return f'\t(symbol "{header}"' + "".join(f"\n\t\t{p}" for p in parts) + "\n\t)"


def flatten_symbol(path: Path, name: str) -> str | None:
    """A library text with the derived symbol ``name`` of the library file
    ``path`` alone, flattened, under that file's header; ``None`` when the
    symbol is not a derived one (or not there).

    ``path`` is a whole library, or one file of a ``.kicad_symdir``, where the
    symbol may be the only one and the parents are in the other files. Raises
    :class:`DerivedSymbolError` when a parent is missing, or is the symbol.
    """
    text = _read(path)
    if "extends" not in text:
        return None
    scan = _scan(text)
    own = _blocks(scan)
    if path.parent.suffix == ".kicad_symdir" and len(own) == 1:
        (name,) = own
    name = _name(name)
    if name not in own or extends_of(own[name]) is None:
        return None
    if scan.error:
        _refuse(f"{path}: {scan.error}")
    version = _version(text)
    blocks = _chain(path, own, version, name)
    named = _NAMED.match(blocks[0])
    assert named is not None  # the scan found its name
    header = named[1][1:-1] if named[1].startswith('"') else named[1]
    head = _code(text[:min(s for _n, s, _e in scan.symbols)]).rstrip()
    flat = f"{head}\n{_flatten(blocks, header, version)}\n)\n"
    got = _scan(flat)
    if got.error or [_name(n) for n, _s, _e in got.symbols] != [name]:
        _refuse(
            f"{path}: symbol {name!r} could not be flattened ({got.error or 'not one symbol'})")
    return flat
