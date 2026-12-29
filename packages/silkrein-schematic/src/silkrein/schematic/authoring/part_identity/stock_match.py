"""The stock KiCad symbol a part's value names, and whether its pin numbers fit the nets (#366).

A symbol may be offered as a replacement, or lend its pin names, only when it is drawn for
the part's package, every wired pad is one of its pins, and no net contradicts a pin. When
several symbols pass the name and package tests and their pinouts differ, none is right.
"""
from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from silkrein.parts.authoring.stock_symbols import (
    StockIndex,
    StockPin,
    part_numbers,
    voltage_variants,
)

from .contradictions import confirmed, contradictions
from .kinds import symbol_kind
from .pin_names import pin_role


@dataclass(frozen=True)
class StockMatch:
    """What the installed libraries say of a part. ``kind`` needs only the name; ``lib_id``
    also needs the package, and ``agrees`` the nets and what the spec says of the pins (``why``
    says what they contradict). ``proven``: something also spoke for the pin numbers."""

    kind: str | None = None
    named: str = ""                 # the symbol, in any package, that gave the kind
    exact: bool = False             # the value is that symbol's name, not only its family
    lib_id: str | None = None
    agrees: bool = False
    why: str = ""
    proven: bool = False
    pins: tuple[tuple[str, StockPin], ...] = ()

    @property
    def pin_map(self) -> dict[str, StockPin]:
        return dict(self.pins)


def stock_kind(index: StockIndex, lib_id: str) -> str | None:
    """The kind of part a library symbol draws."""
    prop = index.properties(lib_id)
    text = f"{prop.get('Description', '')} {prop.get('ki_keywords', '')}"
    return symbol_kind(lib_id, text, [p.name for p in index.pins(lib_id).values()])


def match_stock(value: str | None, mpn: str | None, footprint: str | None,
                pads: Mapping[str, str], index: StockIndex, *,
                told: Mapping[str, str] | None = None, alone: Collection[str] = ()) -> StockMatch:
    """The :class:`StockMatch` of one part wired as ``pads`` (``{pad: net}``). ``told`` is what
    the spec calls its pins; for ``alone`` see :func:`.contradictions.contradictions`."""
    kind, named, exact = None, "", False
    for base in part_numbers(value, mpn):
        if kind is None:
            exact = bool(index.named(base))
            ids = index.named(base) or index.family(base)
            kinds = {stock_kind(index, lib_id) for lib_id in ids[:60]}
            if len(kinds) == 1 and None not in kinds:
                kind, named = kinds.pop(), ids[0]
        found = index.candidates(base, footprint or "")
        whole = [lib_id for lib_id in found if lib_id.partition(":")[2].upper() == base]
        right = voltage_variants(whole or found, base, str(value or ""))
        if not found:
            continue
        lib_id = (right or found)[0]
        own = stock_kind(index, lib_id) or "ic"
        pins = index.pins(lib_id)
        if not pins or len({_pinout(index, i, own) for i in (whole or found)}) != 1:
            return StockMatch(kind or own, lib_id, exact=True,
                              why="its variants in this package have different pinouts")
        against = contradictions(own, pins, pads, told, alone)
        if not right:
            against.append("there is no variant of this voltage")
        return StockMatch(own, lib_id, True, lib_id, bool(pads) and not against,
                          "; ".join(against), confirmed(own, pins, pads, told),
                          tuple(pins.items()))
    return StockMatch(kind, named, exact)


def _pinout(index: StockIndex, lib_id: str, kind: str) -> tuple:
    return tuple(sorted((pad, pin_role(p.name, p.type, kind), p.unit)
                        for pad, p in index.pins(lib_id).items()))
