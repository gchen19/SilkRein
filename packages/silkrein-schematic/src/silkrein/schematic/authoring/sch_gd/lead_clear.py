"""SR-3496 — the comb may not stand one part's lead in another part's body.

``comb_planner`` hangs each bank decap off its supply pin at one reach, pad
level with the pin. Two supply pins on neighbouring rows get two caps in one
column a row apart, each cap's lead drawn through the other's plates
(tps546c25: C10 on VCC, C11 on VDRV, 2.54 mm apart at the same x). No lens
prices it: a body box is the plates alone, and a lead is not a wire. The lever
was declined on that sheet only by a dangling wire end the run-based crossing
count left behind; counted on the drawn line (SR-3165) the end is gone, the comb
is taken, and a blind judge prefers the sheet without it in both orders.

:func:`leads_through_bodies` counts the defect on a build, and
:func:`comb_stacks` is what the ``comb_planner`` lever asks before it calls a
candidate an improvement: the comb is not one when it draws more leads through
bodies than the incumbent does. A candidate refused for that is not kept for
the rescues to weigh either (:func:`weighable`, asked where the fold and its
re-offer collect what they built): the family rescue takes "a candidate a lever
declined", and took this one, bare, on tps546c25.
"""
from __future__ import annotations

#: A/B switch. ``False``: the comb lever does not ask (the behaviour before SR-3496).
ENABLED = True
#: A lead this near a body's edge is beside it, not through it.
_EDGE_MM = 0.05


def _crosses(a, b, box) -> bool:
    """The axis-parallel lead ``a``-``b`` runs through the inside of ``box``."""
    x0, x1 = sorted((a[0], b[0]))
    y0, y1 = sorted((a[1], b[1]))
    return (x0 < box[2] - _EDGE_MM and x1 > box[0] + _EDGE_MM
            and y0 < box[3] - _EDGE_MM and y1 > box[1] + _EDGE_MM)


def leads_through_bodies(res) -> list:
    """``[(ref, other)]`` — each two-pin part whose lead line (pad to pad)
    runs through the body of another part."""
    from ..sch.geometry import pin_world_position
    from ._util import _lib_id
    leads: dict = {}
    for ref, part in sorted(res.parts.items()):
        try:
            pads = list(res.catalog.pin_numbers(_lib_id(part)))
            if len(pads) != 2:
                continue
            leads[ref] = tuple(pin_world_position(part, str(p), res.catalog) for p in pads)
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    return [(ref, other) for ref, (a, b) in leads.items()
            for other, box in sorted(res.ref_bboxes.items())
            if other != ref and box is not None and _crosses(a, b, box)]


def comb_stacks(cand, chosen) -> bool:
    """The comb candidate ``cand`` draws more leads through bodies than the
    incumbent ``chosen`` (builds as the selector holds them)."""
    if not ENABLED:
        return False
    return len(leads_through_bodies(cand[1])) > len(leads_through_bodies(chosen[1]))


def weighable(cand, chosen) -> bool:
    """A candidate the fold built may go into the pool the rescues weigh: not
    a comb refused by :func:`comb_stacks`."""
    return not (cand[0].get("comb_planner") and comb_stacks(cand, chosen))
