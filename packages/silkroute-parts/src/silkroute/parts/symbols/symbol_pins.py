"""Read the pins of a ``.kicad_sym`` file back as KiCad will see them (#574)."""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from silkroute.parts.symbols.derived import _atom, _items, flatten_symbol
from silkroute.parts.symbols.library_text import (
    _TOKEN,
    SymbolLibraryMergeError,
    _scan,
    read_library,
)

_PIN = re.compile(r"\(\s*pin\s+(?P<type>[a-z_]+)(?=[\s(])")
_VALUE = re.compile(r'\(\s*(?:name|number)\s+("[^"\\]*(?:\\.[^"\\]*)*"|[^\s()"]+)', re.DOTALL)
_RANGE = re.compile(r"([A-Za-z]*)(\d+)\s*-\s*([A-Za-z]*)(\d+)")
_MAX_RANGE = 1000


class SymbolPin(NamedTuple):
    number: str
    name: str
    electrical_type: str


@dataclass(frozen=True)
class PinText:
    """One ``(pin …)`` list and where its type word stands in the text."""
    number: str                 # as written: "[1,6,10]" is not expanded
    name: str
    electrical_type: str
    type_start: int
    type_end: int


def iter_pin_texts(text: str, start: int = 0, end: int | None = None) -> Iterator[PinText]:
    """Every pin written in ``text[start:end]``. A ``(pin`` inside a string is not
    one, and neither is the ``(pin "1" …)`` a schematic instance holds."""
    end = len(text) if end is None else end
    depth = 0
    opened: tuple[re.Match[str], int] | None = None
    for token in _TOKEN.finditer(text, start, end):
        if token[0] == "(":
            depth += 1
            if opened is None and (m := _PIN.match(text, token.start())):
                opened = (m, depth)
        elif token[0] == ")":
            if opened and depth == opened[1]:
                m = opened[0]
                given = {item.tag: item.text for item in _items(text[m.start():token.end()])}
                name, number = (_value(given.get(tag, "")) for tag in ("name", "number"))
                yield PinText(number, name, m["type"], m.start("type"), m.end("type"))
                opened = None
            depth -= 1


def _value(text: str) -> str:
    m = _VALUE.match(text)
    return _atom(m[1]) if m else ""


def expand_pin_number(number: str) -> list[str]:
    """The pad numbers of a pin: KiCad 10 writes a stack as ``[1,6,10]`` or
    ``[1-4,A7]``."""
    if not (number.startswith("[") and number.endswith("]")):
        return [number]
    out: list[str] = []
    for part in (p.strip() for p in number[1:-1].split(",")):
        m = _RANGE.fullmatch(part)
        if m and m[3] in ("", m[1]) and 0 <= int(m[4]) - int(m[2]) <= _MAX_RANGE:
            out.extend(f"{m[1]}{n}" for n in range(int(m[2]), int(m[4]) + 1))
        elif part:
            out.append(part)
    return out or [number]


def read_symbol_pins(sym_path: Path | str, symbol_name: str | None = None) -> list[SymbolPin]:
    """``(number, name, electrical type)`` of every pin, all units, in file order.

    A pin drawn in both body styles is listed once. A derived symbol gives its
    parent's pins. A library that holds several symbols needs ``symbol_name``.

    ``ValueError``: not a symbol library, no such symbol, or no way to tell which
    symbol is meant.
    """
    path = Path(sym_path)
    text = read_library(path)
    scan = _scan(text)
    if scan.error:
        msg = f"{path}: {scan.error}"
        raise SymbolLibraryMergeError(msg)
    names = [name for name, _, _ in scan.symbols]
    if symbol_name is None:
        blocks = {name: text[s:e] for name, s, e in scan.symbols}
        parents = {i.name for b in blocks.values() for i in _items(b) if i.tag == "extends"}
        leaves = [n for n in names if n not in parents]
        if len(leaves) != 1:
            msg = f"{path} holds {len(names)} symbols ({', '.join(names[:5])}); name one"
            raise ValueError(msg)
        symbol_name = leaves[0]
    elif symbol_name not in names:
        msg = f"{path} holds no symbol {symbol_name!r}"
        raise ValueError(msg)

    start, end = scan.span(symbol_name)
    block = flatten_symbol(path, symbol_name) or text[start:end]
    seen: set[str] = set()
    pins: list[SymbolPin] = []
    for pin in iter_pin_texts(block):
        if pin.number in seen:
            continue
        seen.add(pin.number)
        pins.extend(SymbolPin(n, pin.name, pin.electrical_type)
                    for n in expand_pin_number(pin.number))
    return pins


__all__ = ["PinText", "SymbolPin", "expand_pin_number", "iter_pin_texts", "read_symbol_pins"]
