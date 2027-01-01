"""ERC errors that the circuit itself has, whatever the drawing (#366).

Two outputs that the spec puts on one net fight on every sheet of that spec, and an input that
nothing drives is undriven on each. A supply input that a plain output feeds is an error with a
PWR_FLAG on the net and without one. Refusing a sheet for such an error gains nothing: the next
engine draws the same pins on the same nets. An error counts as the circuit's own only when every
pin in it is a pin of a part of the spec and has the type that the spec's own symbol gives it.
KiCad may name our supply or ground symbol for the net it stands on; then the pins of that net
decide, and one of them must be a supply input itself. A package whose supply unit the spec does
not wire is without a supply on every sheet too (:mod:`.open_supplies`). Pads that a symbol stacks
on one point, on a net that has nothing else, are open pins to KiCad on every sheet as well. An
error that names a flag, a wire or a label is a fault of the drawing.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from silkrein.authoring.authoring.open_supplies import open_supplies
from silkrein.core import sexpr
from silkrein.parts.authoring.pcb.part_declarations import unwired_reasons
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.schematic.authoring.rule_layout.net_use import FLAG_CLASH

_PIN = re.compile(r"Symbol (\S+) Pin (\S+) \[(?:.*, )?([^,\]]+), [^,\]]+\]$", re.DOTALL)
_PART = re.compile(r"Symbol (\S+) \[")
#: KiCad's words for the types of the pins that can be in such an error.
_TYPES = {"Input": "input", "Output": "output", "Bidirectional": "bidirectional",
          "Tri-state": "tri_state", "Passive": "passive", "Unspecified": "unspecified",
          "Power output": "power_out", "Power input": "power_in",
          "Open collector": "open_collector",
          "Open emitter": "open_emitter"}


@dataclass(frozen=True)
class SpecPins:
    """The net of every wired pin of a spec, its type by the symbol the spec names, and its type
    on the sheet, where the part may have another symbol."""

    nets: Mapping[tuple[str, str], str]
    types: Mapping[tuple[str, str], str]
    places: Mapping[tuple[str, str], tuple]     # where the symbol has the pin
    drawn: Mapping[tuple[str, str], str]
    symbols: Mapping[str, str]      # {reference: net} of the supply and ground symbols we added
    bare: Mapping[str, str] = field(default_factory=dict)   # {reference: what supply it lacks}
    unwired: frozenset[str] = frozenset()   # the spec says why these are in no net (#1301)

    def on(self, net: str) -> list[tuple[str, str]]:
        return [at for at, name in self.nets.items() if name == net]

    def as_given(self, net: str) -> bool:
        """Has every pin of the net on the sheet the type that the spec's symbol gives it? One we
        drew with another type may be what drives the net on another drawing."""
        return all(self.types.get(at) is not None and self.types[at] == self.drawn.get(at)
                   for at in self.on(net))


def supply_symbols(sheet: str) -> dict[str, str]:
    """``{reference: net}`` of the supply and ground symbols of a sheet, its flags left out."""
    out = {}
    for symbol in sexpr.find_all(sexpr.loads(sheet), "symbol"):
        lib = next((str(k[1]) for k in sexpr.find_all(symbol, "lib_id")), "")
        said = {str(p[1]): str(p[2]) for p in sexpr.find_all(symbol, "property")}
        if lib.startswith("power:") and lib != "power:PWR_FLAG":
            out[said.get("Reference", "")] = said.get("Value", "")
    return out


def spec_pins(circuit, spec: Mapping, drawing, symbols: Mapping[str, str]) -> SpecPins:
    """``circuit`` is the parsed ``spec``, ``drawing`` the sheet made from it, ``symbols`` its
    :func:`supply_symbols`."""
    cat = SymbolCatalog(preloaded=spec.get("_lib_symbols") or {})
    nets = {(ref, str(pad)): n.name for n in circuit.nets for ref, pad in n.nodes}
    types, places = {}, {}
    for part in circuit.parts:
        for pad, (kind, at) in _drawn_pins(cat, part.symbol).items():
            types[part.ref, pad], places[part.ref, pad] = kind, (part.ref, *at)
    drawn = {(drawing.parts[r].ref, q.num): q.type for r in drawing.parts for q in drawing.pins(r)}
    return SpecPins(nets, types, places, drawn, symbols, open_supplies(circuit, cat, drawing),
                    frozenset(unwired_reasons(circuit.parts)))


def _drawn_pins(cat: SymbolCatalog, symbol: str | None) -> dict[str, tuple]:
    """``{pad: (type, place)}``; none for a symbol nobody has, and then nothing is excused."""
    try:
        cat.ensure(symbol)
        return {pad: (cat.pin_type(symbol, pad),
                      (cat.pin_unit(symbol, pad), *cat.pin_local(symbol, pad)))
                for pad in cat.pin_numbers(symbol)}
    except (LookupError, ValueError, AttributeError, TypeError):
        return {}


def circuit_errors(rows: Iterable[Mapping], pins: SpecPins) -> list[str]:
    """One phrase for each of the ERC errors ``rows`` that the circuit itself has."""
    return [said for row in rows if (said := _open_supply(row, pins) or _own(row, pins))]


def _open_supply(row: Mapping, pins: SpecPins) -> str:
    """The supply that a package lacks whose supply unit is not on the sheet."""
    items = row.get("items") or ()
    if row.get("type") != "missing_power_pin" or len(items) != 1:
        return ""
    m = _PART.match(str(items[0].get("description") or ""))
    return pins.bare.get(m[1], "") if m else ""


def _outputs(net: str, pins: SpecPins) -> list[str]:
    """The outputs that feed a net with no power output on it, those of a bus or an open collector
    among them: KiCad lets no PWR_FLAG stand beside one. On a net without them it is our flag that
    is missing."""
    on = pins.on(net)
    if "power_out" in {pins.types.get(at) for at in on}:
        return []
    return [f"{ref} pin {pad}" for ref, pad in on if pins.types.get((ref, pad)) in FLAG_CLASH]


def _undriven(net: str, reader: str, pins: SpecPins) -> str:
    """The supply net that only outputs feed, in words; empty for any other."""
    fed = _outputs(net, pins) if pins.as_given(net) else []
    verb = "is an output" if len(fed) == 1 else "are outputs"
    return f"the net {net!r} has no power output for {reader}; {' and '.join(fed)} {verb}" \
        if fed else ""


def _own(row: Mapping, pins: SpecPins) -> str:
    if ours := _our_symbol(row, pins):
        # Without a supply input of the spec on the net, the symbol we drew is the only one there.
        reads = "power_in" in {pins.types.get(at) for at in pins.on(ours)}
        return _undriven(ours, "its supply symbol", pins) if reads else ""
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
    return _of_one_pin(kind, names[0], nets.pop(), pins) if len(found) == 1 else ""


def _of_one_pin(kind: str | None, name: str, net: str, pins: SpecPins) -> str:
    """The error of a single pin on ``net``, in words; empty where the drawing may be at fault."""
    if kind == "power_pin_not_driven":
        return _undriven(net, name, pins)
    if kind == "pin_not_connected":
        on = pins.on(net)
        stacked = len(on) > 1 and len({pins.places[at] for at in on}) == 1
        return f"{name} is wired to nothing but the pads on its own point" if stacked else ""
    undriven = kind == "pin_not_driven" and pins.as_given(net)
    return f"nothing drives {name} on {net!r}" if undriven else ""


def _our_symbol(row: Mapping, pins: SpecPins) -> str:
    """The net of the one supply symbol of ours that KiCad calls undriven, else empty."""
    items = row.get("items") or ()
    if row.get("type") != "power_pin_not_driven" or len(items) != 1:
        return ""
    m = _PIN.match(str(items[0].get("description") or ""))
    return pins.symbols.get(m[1], "") if m and m[3] == "Power input" else ""
