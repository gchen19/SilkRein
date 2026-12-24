"""Build the symbol of an extraction and compare its pins with the ground truth (#680).

The symbol's counterpart of :mod:`.built_check`. Names and KiCad pin types are
counted apart, because they fail apart: a wrong name misleads the reader of the
schematic, a wrong type misleads ERC. Only a ground truth whose pins carry an
``electrical_type`` is compared; the older corpus has functions only.
"""
from __future__ import annotations

import re
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkrein.parts.extraction.exposed_pad import exposed_pad_number
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.symbols.symbol_pins import SymbolPin, read_symbol_pins

_SIGNS = str.maketrans({"\u2013": "-", "\u2014": "-", "\u2212": "-",
                        "\u2019": "'", "\u2032": "'"})


@dataclass
class SymbolCheck:
    """``matches`` is None when the ground truth has no pin types to compare with."""
    built: bool | None = None
    matches: bool | None = None
    pins: int = 0
    names_right: int = 0
    types_right: int = 0
    problems: list[str] = field(default_factory=list)


def _plain_name(name: str) -> str:
    text = unicodedata.normalize("NFKD", (name or "").translate(_SIGNS)).upper()
    return re.sub(r"[^A-Z0-9+\-']", "", text)


def same_pin_name(want: str, got: str) -> bool:
    """Whether two readings of one pin name agree.

    Case, spaces, underscores and overbars differ between a figure and its table,
    and an active-low ``N`` is one way to write the overbar. A reading that gives
    every function of a shared pin (``SENSE/FB``) agrees with one of them."""
    def equal(a: str, b: str) -> bool:
        return a == b or (min(len(a), len(b)) >= 2 and (a == "N" + b or b == "N" + a))

    plain = _plain_name(want)
    if not plain:
        return not _plain_name(got)
    return any(equal(plain, _plain_name(g)) for g in (got, *re.split(r"[/(),]", got)))


def _type_ok(want: str, pin: SymbolPin, pins: list[SymbolPin]) -> bool:
    """A second pin of one output is passive on purpose: two outputs on a net are
    an ERC error, so KiCad's libraries type only one of them."""
    if pin.electrical_type == want:
        return True
    return pin.electrical_type == "passive" and any(
        p.number != pin.number and p.name == pin.name and p.electrical_type == want
        for p in pins)


def compare_symbol(pins: list[SymbolPin], extraction: FootprintExtraction,
                   groundtruth: dict[str, Any]) -> SymbolCheck:
    """The symbol's pins against the ground truth's, pin by pin."""
    wanted = groundtruth.get("pins") or []
    check = SymbolCheck(built=True, pins=len(wanted))
    by_number = {p.number: p for p in pins}
    for want in wanted:
        number = str(want["number"])
        got = by_number.pop(number, None)
        if got is None:
            check.problems.append(f"pin {number} ({want['name']}) is missing")
            continue
        if same_pin_name(want["name"], got.name):
            check.names_right += 1
        else:
            check.problems.append(f"pin {number} is named {got.name!r}, not {want['name']!r}")
        if _type_ok(want["electrical_type"], got, pins):
            check.types_right += 1
        else:
            check.problems.append(f"pin {number} ({want['name']}) is {got.electrical_type}, "
                                  f"not {want['electrical_type']}")
    exposed = exposed_pad_number(extraction)
    if groundtruth.get("exposed_pad") and by_number.pop(exposed, None) is None:
        check.problems.append("the exposed pad has no pin")
    check.problems += [f"pin {n} ({p.name}) is not in the ground truth"
                       for n, p in by_number.items()]
    check.matches = not check.problems
    return check


def check_built_symbol(extraction: FootprintExtraction, groundtruth: dict[str, Any]
                       ) -> SymbolCheck:
    """Build ``extraction``'s symbol in a scratch folder and compare it. Never raises
    for a symbol that cannot be built: that is the finding."""
    wanted = groundtruth.get("pins") or []
    if not wanted or not all(p.get("electrical_type") for p in wanted):
        return SymbolCheck()
    from silkrein.parts.extraction.symbol_build import build_symbol_from_extraction
    with tempfile.TemporaryDirectory(prefix="silkrein-bench-") as folder:
        path = Path(folder) / "part.kicad_sym"
        try:
            result = build_symbol_from_extraction(extraction, path)
            if not result.ok:
                error = result.error or "no file was written"
                return SymbolCheck(built=False, matches=False, pins=len(wanted),
                                   problems=[f"the symbol was not built: {error}"])
            pins = read_symbol_pins(path)
        except Exception as e:      # any failure to build is a failed part, not a failed bench
            return SymbolCheck(built=False, matches=False, pins=len(wanted),
                               problems=[f"the symbol was not built: {type(e).__name__}: {e}"])
    return compare_symbol(pins, extraction, groundtruth)


__all__ = ["SymbolCheck", "check_built_symbol", "compare_symbol", "same_pin_name"]
