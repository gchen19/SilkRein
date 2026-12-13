"""Wired 2D spreader helpers — derive lane geometry from the actual placed layout
instead of per-IC magic constants.

The spreader principle (validated on bq, see CONCLUSIONS 2026-06-18): on a dense IC
edge, power decaps stay AT their pins (near lane); SIGNAL groups move to an OUTER
x-lane BEYOND the decap fan, at their own pin height. The one thing that was hand-
tuned was *where* that outer lane sits (bq used gap=15.24). `signal_lane_x` computes
it from the already-placed power-decap extent, so the lane clears the decaps on any
IC — no magic constant.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.geometry import body_world_bbox, pin_world_position
from kicad_mcp.authoring.sch_gd._util import _lib_id

from motifs import _snap, GRID


def signal_lane_x(parts, catalog, ic_ref, outward, *, consider, clearance=6.35):
    """Outer-lane x for a signal column on the `outward` edge of `ic_ref`.

    Projects the `consider` parts (the power decaps already placed on this edge) onto
    the outward axis, takes the furthest body extent, and returns one clearance beyond
    it (snapped). `clearance` budgets the decap value text that renders past the body.
    `consider` MUST be the placed-decap refs — projecting every part would catch the
    not-yet-placed appendages still sitting at their far spec positions. Returns None
    if nothing qualifies (caller falls back to the motif's own gap)."""
    ox, oy = outward
    ic = parts[ic_ref]
    icx, icy = ic.at_mm
    best = None
    for ref in consider:
        if ref == ic_ref or ref not in parts:
            continue
        p = parts[ref]
        cx, cy = p.at_mm
        # only parts on this edge's outboard side, roughly in its half-plane
        if (cx - icx) * ox + (cy - icy) * oy <= 0:
            continue
        try:
            x0, y0, x1, y1 = body_world_bbox(p, _lib_id(p), catalog)
        except Exception:
            continue
        # furthest body corner along +outward
        proj = max((x0, y0), (x0, y1), (x1, y0), (x1, y1),
                   key=lambda c: c[0] * ox + c[1] * oy)
        d = proj[0] * ox + proj[1] * oy
        best = d if best is None else max(best, d)
    if best is None:
        return None
    lane = best + clearance
    # snap the scalar lane onto the grid along the outward axis
    return _snap(lane)
