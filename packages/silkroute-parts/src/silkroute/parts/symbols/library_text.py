"""Read and merge the text of a ``.kicad_sym`` library (SR-3081).

Symbols are found by token: a string is one token whatever it contains, and
indentation means nothing. A merge splices into the target's own text, so what
it does not add or replace keeps its bytes, the header included; the result is
parsed again and compared with what it must hold before anything is written.
"""
from __future__ import annotations

import os
import re
import stat
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NoReturn

from silkroute.core import sexpr

_BOM = "﻿"
_STRING = r'"[^"\\]*(?:\\.[^"\\]*)*"'
# A lone quote is a string that never ends; "#" may open a comment line.
_TOKEN = re.compile(rf'[()]|{_STRING}|["#]', re.DOTALL)
_HEAD = re.compile(r"\(\s*([^\s()\"]+)")
_SYMBOL = re.compile(rf'\(\s*symbol\s*(?:({_STRING})|(?<=\s)([^\s()"]+))', re.DOTALL)
_STR_OR_HASH = re.compile(rf'{_STRING}|^[ \t]*#[^\n]*', re.DOTALL | re.MULTILINE)


class SymbolLibraryMergeError(ValueError):
    """The merge was refused; the target was not touched."""


def _refuse(why: str) -> NoReturn:
    raise SymbolLibraryMergeError(why)


@dataclass
class _Scan:
    """The top-level symbols of one library text: ``(name, start, end)`` of each
    ``(symbol …)`` list, in file order, and where the library's own list ends."""
    text: str
    symbols: list[tuple[str, int, int]] = field(default_factory=list)
    close: int = -1
    error: str | None = None

    def span(self, name: str) -> tuple[int, int]:
        return next((s, e) for n, s, e in self.symbols if n == name)


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _line_start(text: str, pos: int) -> int:
    """Where the line of ``pos`` starts, if only blanks precede it, else ``pos``."""
    start = pos
    while start and text[start - 1] in " \t":
        start -= 1
    return start if not start or text[start - 1] in "\r\n" else pos


def _unquote(quoted: str) -> str:
    """As :mod:`sexpr` decodes a string."""
    return str(sexpr.loads(f"({quoted})")[0]) if "\\" in quoted else quoted[1:-1]


def _scan(text: str) -> _Scan:
    """Never raises: a text that is not one whole library has an ``error``, and
    the symbols that ended before the fault."""
    out = _Scan(text)
    depth = 0
    opened: tuple[str, int] | None = None
    tokens = _TOKEN.finditer(text)
    while m := next(tokens, None):
        tok, at = m[0], m.start()
        if tok == '"':
            out.error = f"the string at line {_line(text, at)} never ends"
            return out
        if tok == "#":
            start = _line_start(text, at)
            if start == 0 or text[start - 1] in "\r\n":
                end = text.find("\n", at)
                tokens = _TOKEN.finditer(text, len(text) if end < 0 else end)
        elif tok == "(":
            if out.close >= 0:
                break
            if depth == 0:
                head = _HEAD.match(text, at)
                if head is None or head[1] != "kicad_symbol_lib":
                    break
            elif depth == 1 and (s := _SYMBOL.match(text, at)):
                opened = (_unquote(s[1]) if s[1] else s[2], at)
            depth += 1
        elif tok == ")":
            depth -= 1
            if depth < 0:
                out.error = f"unmatched ')' at line {_line(text, at)}"
                return out
            if depth == 1 and opened:
                out.symbols.append((*opened, m.end()))
                opened = None
            elif depth == 0:
                out.close = at
    if out.close < 0:
        out.error = ("a '(' is never closed" if depth
                     else "it is not a (kicad_symbol_lib …) file")
    elif _code(text[out.close + 1:]).strip():
        out.error = (f"there is text after the library's closing parenthesis, "
                     f"line {_line(text, out.close)}")
    return out


def extract_symbol_blocks(library_text: str) -> dict[str, str]:
    """``{name: block_text}`` of each top-level symbol, in file order.

    A block is the symbol's own text with its first line's indentation and no
    trailing newline; CRLF comes back as LF. A text that is not a library gives
    ``{}``, a truncated one the symbols that are whole.
    """
    library_text = library_text.removeprefix(_BOM)
    blocks = {name: library_text[_line_start(library_text, start):end]
              for name, start, end in _scan(library_text).symbols}
    if "\r" in library_text:
        blocks = {n: b.replace("\r\n", "\n") for n, b in blocks.items()}
    return blocks


# --- merge -------------------------------------------------------------------

def _code(text: str) -> str:
    """``text`` without its comment lines, which :mod:`sexpr` does not know."""
    if "#" not in text:
        return text
    return _STR_OR_HASH.sub(lambda m: m[0] if m[0][0] == '"' else "", text)


def _parse(text: str, what: str) -> tuple[_Scan, list, dict[str, list]]:
    """Scan ``text`` and parse it with :mod:`sexpr`, which must agree."""
    scan = _scan(text)
    if scan.error:
        _refuse(f"{what}: {scan.error}")
    try:
        root = sexpr.loads(_code(text))
    except Exception as exc:
        _refuse(f"{what} does not parse: {exc}")
    nodes = [n for n in root if sexpr.tag_of(n) == "symbol" and len(n) > 1]
    if Counter(_text(n[1]) for n in nodes) != Counter(n for n, _s, _e in scan.symbols):
        _refuse(f"{what}: its symbols cannot be told apart")
    return scan, root, {_text(n[1]): n for n in nodes}


def _text(atom: Any) -> str:
    return sexpr.tag_of([atom]) or str(atom)


def _check_version(root: list, what: str, newest: int, *, required: bool) -> None:
    version = sexpr.value_of(root, "version")
    if version is None and not required:
        return
    if not isinstance(version, int):
        _refuse(f"{what} states no format version")
    if version > newest:
        _refuse(
            f"{what} is in library format {version}, newer than the {newest} "
            f"written here; mixing the two would mislabel one of them")


def _check_unique(scan: _Scan, names: set[str], what: str) -> None:
    twice = sorted(n for n, c in Counter(n for n, _s, _e in scan.symbols).items()
                   if c > 1 and n in names)
    if twice:
        _refuse(
            f"{what} holds more than one symbol named {', '.join(map(repr, twice))}")


def _check_parents(nodes: dict[str, list], incoming: set[str], what: str) -> None:
    """KiCad loads nothing from a library in which one ``extends`` has no parent."""
    for name in incoming:
        seen = [name]
        while (parent := sexpr.value_of(nodes[seen[-1]], "extends")) is not None:
            parent = _text(parent)
            if parent in seen:
                _refuse(
                    f"{what}: symbol {name!r} would extend itself")
            if parent not in nodes:
                _refuse(
                    f"{what}: symbol {seen[-1]!r} extends {parent!r}, which is in "
                    f"neither library; KiCad could not load the result")
            seen.append(parent)


def _splice(target: _Scan, blocks: dict[str, str], replace: set[str]) -> str:
    """``target``'s text with the blocks of ``replace`` exchanged in place and
    the other ones added before the library's closing parenthesis."""
    text = target.text
    nl = "\r\n" if "\r\n" in text else "\n"
    edits: list[tuple[int, int, str]] = []
    added = ""
    for name, lf_block in blocks.items():
        block = lf_block.replace("\n", nl)
        if name in replace:
            edits.append((*target.span(name), block.lstrip(" \t")))
        else:
            added += (block if block[0] in " \t" else "\t" + block) + nl
    at = _line_start(text, target.close)
    if added and not (at == 0 or text[at - 1] in "\r\n"):
        added = nl + added
    edits.append((at, at, added))
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    return text


def merge_library_texts(
    target_text: str, source_text: str, *, newest: int,
    target: str = "target", source: str = "source",
) -> tuple[str, list[str]]:
    """``target_text`` with every symbol of ``source_text`` added to it, and what
    to report.

    A symbol of the same name is replaced, with a note unless the two are the
    same symbol. Raises :class:`SymbolLibraryMergeError` when either text is not
    a whole library in a format up to ``newest``, or when the result would not
    hold exactly the symbols of both.
    """
    old, old_root, old_nodes = _parse(target_text, target)
    new, new_root, new_nodes = _parse(source_text, source)
    _check_version(old_root, target, newest, required=True)
    _check_version(new_root, source, newest, required=False)
    _check_unique(new, set(new_nodes), source)
    _check_unique(old, set(new_nodes), target)

    blocks = {n: b for n, b in extract_symbol_blocks(source_text).items()
              if old_nodes.get(n) != new_nodes[n]}
    replaced = {n for n in blocks if n in old_nodes}
    if not blocks:
        _check_parents({**old_nodes, **new_nodes}, set(new_nodes), target)
        return target_text, []
    result = _splice(old, blocks, replaced)
    _check_result(result, old, {**old_nodes, **new_nodes}, replaced, set(new_nodes), target)
    return result, [
        f"symbol: {target} already held a different symbol {n!r}, which was "
        f"replaced; if it was not an earlier version of this part, restore it "
        f"and give one of the two another name" for n in blocks if n in replaced]


def _check_result(
    result: str, old: _Scan, want: dict[str, list], replaced: set[str],
    incoming: set[str], target: str,
) -> None:
    """``result`` must hold the symbols ``want``, and those it keeps of ``old``
    byte for byte."""
    scan, _root, nodes = _parse(result, f"the merged {target}")
    kept = [old.text[s:e] for n, s, e in old.symbols if n not in replaced]
    had = {n for n, _s, _e in old.symbols}
    now = [result[s:e] for n, s, e in scan.symbols if n in had and n not in replaced]
    if nodes != want or kept != now:
        _refuse(
            f"{target}: the merged library would not hold the symbols of both")
    _check_parents(nodes, incoming, target)


# --- files -------------------------------------------------------------------

def read_library(path: Path) -> str:
    """The text of a library, newlines as they are, less a byte-order mark
    (KiCad does not load a library that has one)."""
    try:
        return path.read_bytes().decode("utf-8").removeprefix(_BOM)
    except UnicodeDecodeError as exc:
        _refuse(f"{path} is not UTF-8 text: {exc}")


def write_library(path: Path, text: str) -> None:
    """Replace ``path``, or the file it is a link to, in one step; an existing
    file keeps its permissions."""
    real = path.resolve()
    data = text.encode("utf-8")
    old = real.stat() if real.exists() else None
    if old and real.read_bytes() == data:
        return
    real.parent.mkdir(parents=True, exist_ok=True)
    tmp = real.with_name(f".{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if old:
            os.chmod(tmp, stat.S_IMODE(old.st_mode))
        os.replace(tmp, real)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def merge_into_file(
    target: Path, source_text: str, empty: str, *, newest: int, source: str,
) -> list[str]:
    """Merge ``source_text`` into the library file ``target`` (an absent or blank
    one is ``empty``); on a refusal the file is as it was. What to report."""
    old = read_library(target) if target.exists() else ""
    text, notes = merge_library_texts(
        old if old.strip() else empty, source_text, newest=newest,
        target=str(target), source=source)
    write_library(target, text)
    return notes
