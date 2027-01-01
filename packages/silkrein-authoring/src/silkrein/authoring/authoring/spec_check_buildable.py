"""The spec-check rules that say what the build would refuse, and values that cannot be
right (#854).

* ``structure.node_without_pad`` — the rows of the build's own gate (:mod:`.pad_binding_gate`).
* ``parts.footprint_kicad_5`` — the footprint's file is a KiCad 5 ``(module …)`` one (#1250).
* ``parts.symbol_not_found`` — KiCad has no such symbol, and the sheet cannot be drawn.
* ``parts.value_unreadable`` / ``parts.value_wrong_unit`` — the value of a resistor,
  capacitor or inductor is no magnitude, not above zero, or in another part's unit.
* ``structure.part_shorted`` — both ends of a two-pin part are on one net.

Each function returns rows of ``{rule, message, refs, nets}``.
"""
from __future__ import annotations

import difflib
import re

from silkrein.authoring.authoring.spec_check_supply import SymbolPins, is_connector
from silkrein.core.component_values import parse
from silkrein.parts.authoring.library_footprint import kicad_5_footprint_error

_UNIT_OF = {"R": ("ohm", "ohms", "r"), "C": ("f",), "L": ("h",)}
_WHAT = {"R": "resistor", "C": "capacitor", "L": "inductor"}
_OWNER = {"f": "farad", "h": "henry", "ohm": "ohm", "ohms": "ohm", "r": "ohm"}
#: Behind a value people write its rating, tolerance or dielectric: ``4.7k 1%``, ``100nF/50V``.
_FIRST_WORD = re.compile(r"[\s/,;_(@]+")
#: Values that say "no part here", not a magnitude.
_NOT_FITTED = re.compile(r"(?:DNP|DNF|DNI|DNM|NC|N/A|NF|NP|NO_?POP|NOFIT)\b", re.IGNORECASE)
#: A manufacturer's part number: letters first, digits after, long.
_PART_NUMBER = re.compile(r"(?=.{6,})(?=\D*\d.*\d)[A-Za-z][\w.+/-]*")


def refused_rows(circuit, sym: SymbolPins) -> list[dict]:
    """The nodes and symbols the build refuses, in the build's own words."""
    from silkrein.authoring.authoring.pad_binding_gate import nodes_without_pad
    from silkrein.parts.authoring.pcb.pin_pad_map import pin_pad_warnings
    from silkrein.parts.authoring.symbol_lib import SymbolNotFound
    rows = []
    by_part: dict[str, list[dict]] = {}
    for row in nodes_without_pad(circuit, sym.catalog._preloaded):
        by_part.setdefault(row["ref"], []).append(row)
    for ref, lost in by_part.items():
        rows.append({"rule": "structure.node_without_pad", "refs": [ref],
                     "nets": sorted({r["net"] for r in lost}),
                     "message": f"{'. '.join(pin_pad_warnings([], lost))}. The build refuses "
                                "this."})
    if (old := kicad_5_footprint_error(circuit.parts)) is not None:
        rows.append({"rule": "parts.footprint_kicad_5", "nets": [],
                     "refs": [ref for ref, _footprint in old.parts],
                     "message": f"{', '.join(dict(old.parts))}: {old} The build refuses this."})
    lost_symbols: dict[str, list[str]] = {}
    for ref, (lib_id, exc) in sorted(sym.failed.items()):
        if isinstance(exc, SymbolNotFound) and _stock_names("Device"):
            lost_symbols.setdefault(lib_id, []).append(ref)
    rows.extend(
        {"rule": "parts.symbol_not_found", "refs": refs, "nets": [],
         "message": f"{', '.join(refs)}: KiCad has no symbol {lib_id!r}{_near(lib_id)}. The "
                    "build cannot draw the sheet: correct \"symbol\", or carry your own in the "
                    "spec's \"_lib_symbols\"."}
        for lib_id, refs in lost_symbols.items())
    return rows


def _stock_names(library: str) -> list[str]:
    """The symbols of a stock library; none when it, or KiCad, is not installed."""
    from silkrein.parts.authoring.symbol_lib import list_symbol_names
    return list_symbol_names(library)


def _near(lib_id: str) -> str:
    library, _, name = lib_id.partition(":")
    names = _stock_names(library)
    if not names:
        return f" (no library {library!r})"
    upper = {n.upper(): n for n in names}
    close = difflib.get_close_matches(name.upper(), upper, n=3, cutoff=0.5)
    return f" in library {library}" + (
        f"; close: {', '.join(upper[c] for c in close)}" if close else "")


def _letter(sym: SymbolPins, ref: str) -> str:
    """``R`` / ``C`` / ``L`` for a two-pin KiCad resistor, capacitor or inductor whose
    reference agrees: a connector ``J1`` drawn as a resistor has no resistance, and a bead
    ``FB1`` drawn as an inductor is valued in ohms."""
    lib, _, name = sym.symbol(sym.parts[ref]).rpartition(":")
    m = re.match(r"([RCL])(?:_(?!Pack|Network|Array|Photo|Variable|Potentiometer|Trim)|$)", name)
    if m is None or lib != "Device" or len(sym.pins.get(ref, ())) != 2:
        return ""
    return m.group(1) if ref[:1].upper() == m.group(1) else ""


def _read(text: str):
    """The value as :func:`parse` reads it: the whole text, else what stands before a rating
    or tolerance; ``4,7k`` is read with its decimal comma."""
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    return parse(text) or parse(_FIRST_WORD.split(text, maxsplit=1)[0])


def value_rows(sym: SymbolPins) -> list[dict]:
    rows = []
    for ref, part in sym.parts.items():
        letter = _letter(sym, ref)
        text = str(part.value or "").strip()
        if not letter or part.dnp or _NOT_FITTED.match(text) or "{" in text:
            continue
        what, got = _WHAT[letter], _read(text)
        if got is None:
            if not _PART_NUMBER.fullmatch(text):
                rows.append(("parts.value_unreadable", ref,
                             f"{ref}: {text!r} cannot be read as the value of a {what}"))
        elif got.unit and got.unit not in _UNIT_OF[letter] and got.value:
            unit = _OWNER.get(got.unit, got.unit)
            rows.append(("parts.value_wrong_unit", ref,
                         f"{ref} is a {what} and its value {text!r} is in {unit}"))
        elif got.value < 0 or (got.value == 0 and letter == "C"):
            rows.append(("parts.value_unreadable", ref,
                         f"{ref}: a {what} cannot be {text!r}"))
    return [{"rule": rule, "refs": [ref], "nets": [],
             "message": f"{said}. Write it like {_LIKE[_letter(sym, ref)]}."}
            for rule, ref, said in rows]


_LIKE = {"R": "4.7k, 4k7 or 0R", "C": "100nF or 4.7uF", "L": "10uH"}


def shorted_rows(sym: SymbolPins) -> list[dict]:
    """Two-pin parts with both pins on one net. A connector may bring one net out twice."""
    rows = []
    for ref, pins in sorted(sym.pins.items()):
        nets = {sym.net_of.get((ref, p)) for p in pins}
        if len(pins) == 2 and len(nets) == 1 and None not in nets \
                and not is_connector(sym, ref) \
                and not sym.symbol(sym.parts[ref]).startswith("Mechanical"):
            net, = nets
            rows.append({"rule": "structure.part_shorted", "refs": [ref], "nets": [net],
                         "message": f"both pins of {ref} ({sym.parts[ref].value}) are on net "
                                    f"{net!r}, so it does nothing. Move one of them."})
    return rows


def buildable_rows(circuit, sym: SymbolPins) -> list[dict]:
    """The rows of every rule here."""
    return [*refused_rows(circuit, sym), *value_rows(sym), *shorted_rows(sym)]
