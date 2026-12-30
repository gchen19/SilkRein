"""#693 — the pins a KiCad schematic joins to a wired pin because they sit on it.

Libraries draw one pin for several pads by stacking the others, hidden, on the same
point: ``RF_Module:ESP32-WROOM-32`` puts GND pins 15, 38 and 39 on visible pin 1. A spec
wires the pin it can see, KiCad's netlist puts all four on the net, and the board used to
net pad 1 alone: the thermal pad shipped floating.

The rule is KiCad's, measured on its netlist export (10.0.9):

* pins of one unit at exactly the same point are one net, hidden or not, whatever their
  names and electrical types;
* a pin typed ``no_connect`` is never joined, in either direction;
* a number in stacked notation (``"[1,15,38,39]"``) is all of its pads.

A stack the spec puts on two nets is left as the spec has it: the schematic shorts it,
and that is refused elsewhere.
"""
from __future__ import annotations

import functools
from dataclasses import replace

from silkrein.core.authoring.stacked_pin_numbers import expand_pin_number
from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkrein.parts.authoring.symbol_lib import (
    parse_unit_pins,
    select_body_style,
)


def pin_stacks(block: str) -> list[list[str]]:
    """The pins of a symbol ``block`` that KiCad joins by position, as lists of two or
    more numbers in declaration order. A pin in stacked notation contributes its own
    text and every pad it stands for."""
    return [list(s) for s in _pin_stacks(block)]


@functools.lru_cache(maxsize=2048)        # one symbol serves many parts of a design (#854)
def _pin_stacks(block: str) -> tuple[tuple[str, ...], ...]:
    pins = [(unit, p) for unit, p in parse_unit_pins(select_body_style(block))
            if p["type"] != "no_connect"]
    stacks: list[tuple[str, ...]] = []
    for unit in sorted({u for u, _p in pins} - {0}) or [0]:
        at: dict[tuple, dict[str, None]] = {}
        for u, p in pins:
            if u in (0, unit):              # unit 0 is drawn with every unit
                numbers = dict.fromkeys([p["number"], *expand_pin_number(p["number"])])
                at.setdefault(p["at"][:2], {}).update(numbers)
        stacks.extend(s for s in map(tuple, at.values()) if len(s) > 1 and s not in stacks)
    return tuple(stacks)


def _stacks_of(part, catalog) -> list[list[str]]:
    """``part``'s stacks; none for a symbol the catalog cannot resolve (the schematic
    stage reports that itself)."""
    try:
        return pin_stacks(catalog.block(
            part.symbol or default_symbol_for(part.ref, part.footprint)))
    except (LookupError, ValueError, TypeError, OSError):
        return []


def stacked_nodes(circuit, catalog) -> dict[str, list[tuple[str, str, str]]]:
    """``{net name: [(ref, pin, wired pin)]}``: the nodes KiCad adds to each spec net."""
    net_of = {(ref, str(pin)): net.name for net in circuit.nets for ref, pin in net.nodes}
    wired = {ref for ref, _pin in net_of}
    out: dict[str, list[tuple[str, str, str]]] = {}
    seen: set[tuple[str, str]] = set()
    for part in circuit.parts:
        if part.ref not in wired:
            continue
        for stack in _stacks_of(part, catalog):
            on = {net_of[part.ref, n]: n for n in reversed(stack) if (part.ref, n) in net_of}
            if len(on) != 1:
                continue
            ((net, pin),) = on.items()
            for n in stack:
                if (part.ref, n) not in net_of and (part.ref, n) not in seen:
                    seen.add((part.ref, n))
                    out.setdefault(net, []).append((part.ref, n, pin))
    return out


def with_stacked_nodes(circuit, catalog) -> tuple:
    """``(circuit, added)``: each spec net with the stacked pins KiCad joins to it, and
    those nodes as ``{(ref, pin): wired pin}``. No stack on a wired pin ⇒ the same
    circuit object."""
    extra = stacked_nodes(circuit, catalog)
    if not extra:
        return circuit, {}
    nets = [replace(net, nodes=[*net.nodes, *((r, n) for r, n, _w in extra[net.name])])
            if net.name in extra else net for net in circuit.nets]
    added = {(r, n): w for rows in extra.values() for r, n, w in rows}
    return replace(circuit, nets=nets), added
