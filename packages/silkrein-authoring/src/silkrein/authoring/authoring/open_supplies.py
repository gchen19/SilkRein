"""Chips whose supply pins the spec leaves open, each in one plain sentence (#366).

No drawing can mend that. KiCad has an error for it (``missing_power_pin``) only where the supply
pins are a unit of their own that is not on the sheet; its words name the unit and not the pins.
On any other chip the sheet has a cross at each open pin, and KiCad then says nothing.
"""
from __future__ import annotations

from collections.abc import Mapping

from silkrein.schematic.authoring.part_identity.rails import is_ground_name
from silkrein.schematic.authoring.rule_layout.box_need import hidden_supplies
from silkrein.schematic.authoring.rule_layout.rail_names import is_supply_name, plain
from silkrein.schematic.authoring.rule_layout.values import CHIPS

_SHOWN = 4  # so many pins, or names of pins, are listed; of more only the number


def open_supplies(circuit, cat, drawing) -> dict[str, str]:
    """``{ref: sentence}`` for the chips of ``circuit`` that get no supply at all, and for any part
    with an open supply pin on a unit that ``drawing`` leaves out. ``cat`` knows the spec's
    symbols."""
    wired = {(str(ref), str(pad)) for net in circuit.nets for ref, pad in net.nodes}
    chips = {p.ref for key, p in drawing.parts.items() if drawing.kinds.get(key) in CHIPS}
    out = {}
    for ref, symbol in {p.ref: p.symbol for p in circuit.parts}.items():
        lost = {pad for pads in drawing.left_out.get(ref, {}).values() for pad in pads}
        names = _names(cat, symbol, lost)
        fed = any(_powers(cat, symbol, pad, name) for pad, name in names.items()
                  if (ref, pad) in wired)
        left = {pad: name for pad, name in names.items()
                if (ref, pad) not in wired and cat.pin_type(symbol, pad) == "power_in"
                and (pad in lost or (ref in chips and not fed))}
        if left:
            out[ref] = _sentence(ref, left, fed)
    return out


def _names(cat, symbol, lost) -> dict[str, str]:
    """``{pad: name}`` of the pins that a sheet has to wire. KiCad joins a hidden supply pin by its
    name, but for one that is ``lost`` with its unit. None for a symbol nobody has."""
    try:
        cat.ensure(symbol)
        hidden = hidden_supplies(cat.block(symbol))
        return {pad: plain(cat.pin_name(symbol, pad)) for pad in cat.pin_numbers(symbol)
                if pad in lost or pad not in hidden}
    except (LookupError, ValueError, AttributeError, TypeError):
        return {}


def _powers(cat, symbol, pad, name) -> bool:
    """Can the chip get its supply through this pin, or give it back? A module is fed at the pin
    of its own regulator as well, and many a symbol calls its ground pin passive."""
    return cat.pin_type(symbol, pad).startswith("power") or is_ground_name(name) \
        or is_supply_name(name)


def _sentence(ref: str, left: Mapping[str, str], fed: bool) -> str:
    by_name: dict[str, list[str]] = {}
    for pad, name in sorted(left.items(), key=lambda pin: is_ground_name(pin[1])):
        by_name.setdefault(name, []).append(pad)
    said = [_pins(pads) + (f" ({name})" if name else "") for name, pads in by_name.items()]
    if len(said) == 1:
        return f"{ref} has an open supply: the spec does not wire {said[0]}"
    what = "open supplies" if fed else "no supply"
    if len(said) == 2:
        return f"{ref} has {what}: the spec wires neither {said[0]} nor {said[1]}"
    more = [f"{len(said) - _SHOWN} more"] if len(said) > _SHOWN else []
    *first, last = said[:_SHOWN] + more
    return f"{ref} has {what}: the spec wires none of {', '.join(first)} and {last}"


def _pins(pads: list[str]) -> str:
    return f"pin {pads[0]}" if len(pads) == 1 else f"pins {', '.join(pads)}" \
        if len(pads) <= _SHOWN else f"{len(pads)} pins"
