"""The ``fb_divider`` pose as it was chosen before SR-3138, for controls that need it.

Two regression controls reproduce a defect of ANOTHER mechanism on the sheet
lmr33630 drew when the divider column was picked from ``pose_corridor``'s four
taps against the pre-pass pool: SR-2857's shipped hold (a BOOT trunk left across
a foreign wire) and SR-3076's flag rider (a GND flag left on a lead its glyph
moved off). SR-3138's lane arrangement draws a different sheet there, on which
neither defect arises, so a control run on today's pose would no longer show
that its fix is what holds. ``pre_3138_pose`` swaps the old chooser back in for
the duration of one test; it changes nothing else.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.layer2_templates import fb_lane, pose_corridor


def _arrange(prim, m, ctx, node, ux):
    """``fb_divider.emit``'s corridor choice up to SR-3138, verbatim in effect:
    the least-cost of ``pose_corridor.candidates`` against ``build_occupancy``
    on ``ctx.part_at``, the first fully clear one taken."""
    rt, rb, cff = m["r_top"], m["r_bot"], m.get("c_ff")
    own = {rt, rb} | ({cff} if cff else set())
    own_pin = (m["ic_ref"], m["ic_pad"])
    pool = pose_corridor.build_occupancy(
        ctx, exclude_bodies=own | {m["ic_ref"]}, exclude_pins=own, own_pin=own_pin)
    best, best_cost = None, None
    for cand in pose_corridor.candidates(node, (ux, 0.0)):
        plan = prim._plan(cand, m, ctx, ctx.part_at[rt], ctx.part_at[rb])
        if plan is None:
            continue
        cost = pose_corridor.plan_cost(plan, pool, m["fb_net"], own_pin)
        if best_cost is None or cost < best_cost:
            best, best_cost = plan, cost
            if cost == 0.0:
                break
    if best is None:
        return None
    return {"placed": best["placed"], "wires": best["wires"], "nets": set(),
            "pins": frozenset(), "captions": {}}


def pre_3138_pose(monkeypatch) -> None:
    """Have ``fb_divider`` choose its column the pre-SR-3138 way until teardown."""
    monkeypatch.setattr(fb_lane, "arrange", _arrange)
