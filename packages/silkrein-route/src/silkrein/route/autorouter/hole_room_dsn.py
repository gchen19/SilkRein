"""#904 — a component hole's room, in the only terms a Specctra DSN has.

The DSN Freerouting reads says nothing of holes. A via padstack is its copper circle on each
layer and a pad is its copper; the drill appears only in the padstack's name
(``Via[0-1]_450:300_um``). What keeps a hole away from copper is therefore

* a via's hole from a pad: the via's ring plus the class clearance;
* a pad's hole from a via or track: the pad's ring plus the class clearance.

:func:`.dsn.guard_dsn_via_hole_clearances` widens the circle of a via whose ring is too thin
for the figure it is given, 0.25 mm by default. On a board that asks more beside a component
pad (``pad_hole_to_track``) it is given that figure, so a thin-ring via is corrected before
the route. A DSN has one circle per padstack, so the via then keeps the larger distance from
all copper.

Not said to the router: a pad's own thin ring, and the hole-to-hole distance between a via
and a pad. The guard for the latter counts two vias. The default 0.60 / 0.30 mm via at
0.15 mm clearance from a pad with a 0.15 mm ring leaves 0.45 mm between the holes, where a
JLCPCB board asks 0.50; KiCad's DRC reports it after the route.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.core.authoring.hole_room import COMPONENT_PAD_KEY, takes_a_lead
from silkrein.core.authoring.pad_holes import BoardHoles, read_hole_floors


def via_hole_clearance_um(pcb: Path | str, asked_um: float) -> float:
    """``asked_um``, or the board's distance beside a component pad where that is larger and
    the board has such a pad. ``0`` (the guard is off) stays ``0``."""
    if not asked_um:
        return asked_um
    floors = read_hole_floors(pcb)
    lead = floors[COMPONENT_PAD_KEY]
    if lead <= floors["min_hole_clearance"] or lead * 1000.0 <= asked_um:
        return asked_um
    if not any(takes_a_lead(p.kind, p.drill_mm) for p in BoardHoles(pcb).pads):
        return asked_um
    return round(lead * 1000.0, 3)
