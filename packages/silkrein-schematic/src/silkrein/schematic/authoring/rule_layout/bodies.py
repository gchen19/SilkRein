"""The bodies of a package: one for each gate in use, and one for a unit of supply pins.

The layout places BODIES. Nearly every part is one body and its reference names it. A package
with several gates in use (a dual op-amp, a quad NAND, a resistor network, a two-pole switch) is
one body per unit, named as KiCad prints it: ``U1A``, ``U1B``. :func:`split` turns such a spec
into one that lists the bodies as parts, so that no later step needs to know about packages:
nets, placement, wires and captions all speak of bodies. Two entries of a split part say where it
came from: ``package``, the reference of the spec, and ``unit``, the unit of its symbol. Only
:class:`.sheet.Drawing` reads them, and the emitter writes the reference and the unit it finds
there.

A unit nothing is wired to stays off the sheet, as with the search engine; KiCad's rule check
then names it (``missing_unit``). A unit with supply inputs is drawn all the same, and so is a
unit the spec lists by its number. A pin that the symbol gives to all of its units (unit 0) is
drawn by KiCad on each of them, and each needs its net: a copy left open would be a net of its
own (``different_unit_net``).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import replace

from silkrein.parts.authoring.symbol_lib import (
    _subsymbol_spans,
    parse_body_bbox,
    parse_pins_from_symbol_block,
    select_body_style,
)

_KEPT = ("parts", "nets", "board", "_lib_symbols", "_comment")  # what the layout reads of a spec
_ONE_OF_MANY = {"resistor_array": "resistor"}  # a two-pin unit of an array is a part of its own
_INWARD = {0: (1, 0), 90: (0, 1), 180: (-1, 0), 270: (0, -1)}  # from the tip of a pin, Y up
_THIN = 0.635  # half the width of a body nobody drew


def unit_letters(unit):
    """KiCad's name of a unit: 1 is ``A``, 26 ``Z``, 27 ``AA``."""
    out = ""
    while unit > 0:
        unit, k = divmod(unit - 1, 26)
        out = chr(ord("A") + k) + out
    return out


# --- which packages, and into what
def _units(d, ref):
    """``(units with a wired pin that is no supply pin, all units with a wired pin or a supply
    input)`` of a part, without the unit that is common to all."""
    lib = d.parts[ref].symbol
    if not d.cat.is_multi_unit(lib):
        return set(), set()
    unit = {p: int(d.cat.pin_unit(lib, p)) for p in d.cat.pin_numbers(lib)}
    kind = {p: d.cat.pin_type(lib, p) for p in unit}
    wired = [p for p in unit if (ref, p) in d.net_of]
    gates = {unit[p] for p in wired if not kind[p].startswith("power")}
    fed = {unit[p] for p in unit if kind[p] == "power_in"}
    return gates - {0}, ({unit[p] for p in wired} | fed) - {0}


def packages(d, spec):
    """``{ref: {unit: name of the body}}`` of the packages that are drawn as several bodies: those
    with more than one gate in use, and with them every other package of the same symbol, so that
    one sheet draws a symbol in one way. A unit that the spec lists by its number is among them."""
    listed = defaultdict(set)
    for p in spec["parts"]:
        listed[str(p["ref"])] |= {int(u) for u in (p.get("units") or [p.get("unit") or 0])}
    units = {ref: _units(d, ref) for ref in d.parts}
    several = {d.parts[ref].symbol for ref, (gates, _all) in units.items() if len(gates) > 1}
    out, taken = {}, set(d.parts)
    for ref, (gates, drawn) in units.items():
        lib = d.parts[ref].symbol
        if not gates or lib not in several:
            continue
        known = {int(d.cat.pin_unit(lib, p)) for p in d.cat.pin_numbers(lib)} - {0}
        for u in sorted(drawn | (listed[ref] & known)):
            key = ref + unit_letters(u)
            while key in taken:
                key += "\u200b"  # another part has that name: the same text, another key
            taken.add(key)
            out.setdefault(ref, {})[u] = key
    return out


def split(spec, d, parted):
    """The spec with each package of ``parted`` (:func:`packages`) replaced by its bodies."""
    home = {}  # (ref, pad) -> the bodies that draw the pad
    for ref, names in parted.items():
        lib = d.parts[ref].symbol
        for u, key in names.items():
            for pad in d.cat.pin_numbers(lib, u):
                home.setdefault((ref, pad), []).append(key)
    parts, done = [], set()
    for raw in spec["parts"]:
        ref = str(raw["ref"])
        if ref not in parted:
            parts.append(raw)
        elif ref not in done:
            done.add(ref)
            lib = d.parts[ref].symbol
            parts += [
                {**raw, "ref": key, "symbol": lib, "unit": u, "package": ref}
                for u, key in parted[ref].items()
            ]
    at = {ref: _supplied(d, ref, names) for ref, names in parted.items()}
    out = {k: spec[k] for k in _KEPT if k in spec}
    out["parts"] = [_aimed(p, "decouples", home, at) for p in parts]
    out["nets"] = [
        {
            **_aimed(n, "driver", home, at),
            "nodes": [[k, p] for r, p in n["nodes"] for k in home.get((r, str(p)), [r])],
        }
        for n in spec["nets"]
    ]
    return out


def _supplied(d, ref, names):
    """The body a capacitor of the package stands at: the first one with a supply pin."""
    cat, lib = d.cat, d.parts[ref].symbol
    fed = (
        key
        for u, key in names.items()
        if any(cat.pin_type(lib, p) == "power_in" for p in cat.pin_numbers(lib, u))
    )
    return next(fed, next(iter(names.values())))


def _aimed(entry, field, home, at):
    """An entry whose ``field`` points at a package (``U1``, ``U1.8``, ``U1/8``) points at the
    body that is meant."""
    said = str(entry.get(field) or "")
    cut = next((i for i, c in enumerate(said) if c in "./"), len(said))
    ref, pad = said[:cut], said[cut + 1 :]
    if ref not in at:
        return entry
    key = home.get((ref, pad), [at[ref]])[0]
    return {**entry, field: key + said[cut:]}


def identities(parts, parted, d):
    """What each body is: the package's identity, with the pins of that body."""
    out = {}
    for ref, part in parts.items():
        if ref not in parted:
            out[ref] = part
            continue
        lib = d.parts[ref].symbol
        for u, key in parted[ref].items():
            pads = [p for p in d.cat.pin_numbers(lib, u) if p in part.pins]
            kind = _ONE_OF_MANY.get(part.kind, part.kind) if len(pads) == 2 else part.kind
            out[key] = replace(part, ref=key, kind=kind, pins={p: part.pins[p] for p in pads})
    return out


# --- the drawn shape of one unit
class UnitBox:
    """What :func:`body_world_bbox` asks a catalog for, for one unit of a symbol: the box of the
    unit's own graphics and of those common to all units. A unit without any (the supply pins of
    an op-amp) reaches from pin to pin."""

    def __init__(self, cat, lib, unit):
        self.box = _unit_box(_unit_block(cat.block(lib), unit))

    def body_bbox(self, _lib):
        """The box, library-local, Y up."""
        return self.box


def _unit_box(block):
    if re.search(r"\((?:rectangle|polyline|arc|circle)\b", block):
        return parse_body_bbox(block)
    ends = [_inner_end(q) for q in parse_pins_from_symbol_block(block)] or [(0.0, 0.0)]
    xs, ys = [x for x, _y in ends], [y for _x, y in ends]
    return min(xs) - _THIN, min(*ys, -_THIN), max(xs) + _THIN, max(*ys, _THIN)


def _inner_end(pin):
    x, y, turn = pin["at"]
    dx, dy = _INWARD.get(int(turn) % 360, (0, 0))
    return x + dx * pin["length"], y + dy * pin["length"]


def _unit_block(block, unit):
    """The sub-symbols of one unit and those common to all, as one text."""
    drawn = select_body_style(block)
    parts = list(_subsymbol_spans(drawn))[1:]  # the first is the symbol itself
    own = re.compile(rf"_(?:0|{unit})_\d+$")
    return "\n".join(drawn[a:b] for name, a, b in parts if own.search(name))


def like_pads(cat, lib, unit):
    """``{pad: the pad at the same place in the first unit drawn alike}``: what tells that pin 5
    of a dual op-amp does in its second gate what pin 3 does in the first."""

    def places(u):
        return {
            (cat.pin_local(lib, p), cat.pin_type(lib, p)): p
            for p in cat.pin_numbers(lib, u)
            if cat.pin_unit(lib, p) == u
        }

    mine = places(unit)
    first = next(theirs for u in range(1, unit + 1) if (theirs := places(u)).keys() == mine.keys())
    return {p: first[at] for at, p in mine.items()}
