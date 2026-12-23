"""ERC errors that the circuit itself has, whatever the drawing (#366).

Two outputs that the spec puts on one net fight on every sheet of that spec, and an input that
nothing drives is undriven on each. A supply input that a plain output feeds is an error with a
PWR_FLAG on the net and without one. Refusing a sheet for such an error gains nothing: the next
engine draws the same pins on the same nets. An error counts as the circuit's own only when every
pin in it is a pin of a part of the spec and has the type that the spec's own symbol gives it. One
that names a flag, a supply symbol, a wire or a label is a fault of the drawing.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

_PIN = re.compile(r"Symbol (\S+) Pin (\S+) \[(?:.*, )?([^,\]]+), [^,\]]+\]$", re.DOTALL)
#: KiCad's words for the types of the pins that can be in such an error.
_TYPES = {"Input": "input", "Output": "output", "Bidirectional": "bidirectional",
          "Tri-state": "tri_state", "Passive": "passive", "Unspecified": "unspecified",
          "Power output": "power_out", "Power input": "power_in",
          "Open collector": "open_collector",
          "Open emitter": "open_emitter"}


@dataclass(frozen=True)
class SpecPins:
    """The net of every wired pin of a spec, and its type by the symbol the spec names."""

    nets: Mapping[tuple[str, str], str]
    types: Mapping[tuple[str, str], str]
    places: Mapping[tuple[str, str], tuple]     # where the symbol has the pin


def spec_pins(circuit, spec: Mapping) -> SpecPins:
    """``circuit`` is the parsed ``spec``."""
    cat = SymbolCatalog(preloaded=spec.get("_lib_symbols") or {})
    nets = {(ref, str(pad)): n.name for n in circuit.nets for ref, pad in n.nodes}
    types, places = {}, {}
    for part in circuit.parts:
        for pad, (kind, at) in _drawn_pins(cat, part.symbol).items():
            types[part.ref, pad], places[part.ref, pad] = kind, (part.ref, *at)
    return SpecPins(nets, types, places)


def _drawn_pins(cat: SymbolCatalog, symbol: str | None) -> dict[str, tuple]:
    """``{pad: (type, place)}``; none for a symbol nobody has, and then nothing is excused."""
    try:
        cat.ensure(symbol)
        return {pad: (cat.pin_type(symbol, pad), cat.pin_local(symbol, pad))
                for pad in cat.pin_numbers(symbol)}
    except (LookupError, ValueError, AttributeError, TypeError):
        return {}


def circuit_errors(rows: Iterable[Mapping], pins: SpecPins) -> list[str]:
    """One phrase for each of the ERC errors ``rows`` that the circuit itself has."""
    return [said for row in rows if (said := _own(row, pins))]


def _fed_by_an_output(net: str, pins: SpecPins) -> bool:
    """Does an output make the net, and no supply? On any other net it is our PWR_FLAG that is
    missing."""
    on = {pins.types.get(at) for at, name in pins.nets.items() if name == net}
    return "output" in on and "power_out" not in on


def _own(row: Mapping, pins: SpecPins) -> str:
    kind, found = row.get("type"), []
    for item in row.get("items") or ():
        m = _PIN.match(str(item.get("description") or ""))
        if m is None or (at := (m[1], m[2])) not in pins.nets \
                or _TYPES.get(m[3]) is None or pins.types.get(at) != _TYPES[m[3]]:
            return ""
        found.append((at, m[3].lower()))
    names = [f"{ref} pin {pad} ({said})" for (ref, pad), said in found]
    nets = {pins.nets[at] for at, _said in found}
    # Pins that a symbol stacks on one point are one pin to KiCad: only a box pulls them apart.
    apart = len({pins.places[at] for at, _said in found}) == len(found)
    if kind == "pin_to_pin" and len(found) == 2 and len(nets) == 1 and apart:
        return f"{names[0]} and {names[1]} are both on {nets.pop()!r}"
    if kind == "pin_not_driven" and len(found) == 1:
        return f"nothing drives {names[0]} on {nets.pop()!r}"
    if kind == "power_pin_not_driven" and len(found) == 1 \
            and _fed_by_an_output(net := nets.pop(), pins):
        return f"only a plain output feeds {names[0]} on {net!r}"
    return ""
