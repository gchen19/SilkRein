"""Which units of a package are on the sheet: those with a pin that the spec wires, and those it
lists by their number.

The others belong to another sheet, or to nobody. Drawn here, their crosses would say that their
pins are open, also those of a supply unit whose supply the author wired elsewhere. So they are
left out and named (``Report.left_out``), and KiCad's rule check names them as well
(``missing_unit``, ``missing_power_pin``).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace


def unit_letters(unit):
    """KiCad's name of a unit: 1 is ``A``, 26 ``Z``, 27 ``AA``."""
    out = ""
    while unit > 0:
        unit, k = divmod(unit - 1, 26)
        out = chr(ord("A") + k) + out
    return out


def listed_units(raws):
    """``{ref: units}`` that the entries of a spec's parts state: ``unit`` of an entry, or
    ``units`` where the entries of one part were joined. An entry without a number states none."""
    out = defaultdict(set)
    for raw in raws:
        if said := {int(u) for u in raw.get("units") or [raw.get("unit")] if u}:
            out[str(raw["ref"])] |= said
    return dict(out)


def keep_wired(parts, spec, cat, bodies=()):
    """Give each part of ``parts`` its wired and its listed units; returns ``{ref: {letter:
    pads}}`` of the units that are left out. A part with none keeps the unit it has, and so does
    each of the ``bodies`` of a package that is drawn unit by unit (:mod:`.bodies`)."""
    wired = {(str(r), str(p)) for n in spec["nets"] for r, p in n["nodes"]}
    listed = listed_units(spec["parts"])
    known, drawn = {}, defaultdict(set)
    for key, p in parts.items():
        if not cat.is_multi_unit(p.symbol):
            continue
        pads = defaultdict(list)
        for q in cat.pin_numbers(p.symbol):
            pads[int(cat.pin_unit(p.symbol, q))].append(q)
        pads.pop(0, None)  # the pins that every unit shows
        use = {int(getattr(p, "unit", 1) or 1)}
        if key not in bodies:
            on = {u for u, qs in pads.items() if any((key, q) in wired for q in qs)}
            use = on | (listed.get(key, set()) & pads.keys()) or use
            first = p.unit if p.unit in use else min(use)
            parts[key] = replace(p, unit=first, extra_units=tuple(sorted(use - {first})))
        known[p.ref] = pads
        drawn[p.ref] |= use
    left = {ref: {unit_letters(u): tuple(pads[u]) for u in sorted(pads.keys() - drawn[ref])}
            for ref, pads in known.items()}
    return {ref: units for ref, units in left.items() if units}
