"""The one bbox-overlap primitive the schematic stack shares (SR-2369, SR-2400).

Two boxes whose edges coincide are a TOUCH, not an overlap. Their shared edge is
computed from different float sums (a grid-snapped part origin plus a body
offset vs a label anchor plus a text extent), so an exact touch comes out as a
sliver of 0 mm or ~1.4e-14 mm depending on the absolute coordinates. Page
centring is a rigid translation, so a strict ``x0 >= x1`` boundary let WHERE a
touch sits on the page decide whether it is ink.

SR-2369 fixed that for the scorer's pair gate. SR-2400 makes it the only
definition: the scorer, the ink sums and the move vetoes in the emitter
(glyph_reface, pwr_flag_unstack, wire_across_flag, legibility,
annotation_collisions, pair_classify, caption_crowding, annotation_resolve, ...)
all read overlap through :func:`overlap_area` / :func:`overlap_rect`, so a
decision cannot differ between the two sides of the pipeline either.

Leaf module (stdlib only) so ``sch_gd`` helpers can import it without pulling
in the scorer.
"""
from __future__ import annotations

from typing import Optional

_BBox = tuple[float, float, float, float]

# 1e-6 mm is eight orders below the narrowest real ink in a sheet (a 0.1 mm
# wire box) and eight above the float noise of a coincident edge.
TOUCH_TOL_MM = 1e-6


def overlap_area(a: _BBox, b: _BBox) -> float:
    """Intersection area of two axis-aligned bboxes; 0.0 unless the overlap is
    wider than :data:`TOUCH_TOL_MM` on BOTH axes.

    A width tolerance, not an area one: a long noise sliver cannot get through,
    and a 1e-5 mm real overlap still counts.

    Hot path (score_pool's grid candidate scan calls this ~29k x/board x every
    refine score, and legibility's pair loop more): short-circuit on the x-axis
    before touching y, with direct compares instead of builtin min/max."""
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    x0 = ax0 if ax0 > bx0 else bx0  # noqa: FURB136
    x1 = ax1 if ax1 < bx1 else bx1  # noqa: FURB136
    if x1 - x0 <= TOUCH_TOL_MM:
        return 0.0
    y0 = ay0 if ay0 > by0 else by0  # noqa: FURB136
    y1 = ay1 if ay1 < by1 else by1  # noqa: FURB136
    if y1 - y0 <= TOUCH_TOL_MM:
        return 0.0
    return (x1 - x0) * (y1 - y0)


def overlap_rect(a: _BBox, b: _BBox) -> Optional[_BBox]:
    """The overlap rectangle of two bboxes, or None when :func:`overlap_area`
    would call them disjoint or touching (same tolerance, same boundary)."""
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    if x1 - x0 <= TOUCH_TOL_MM or y1 - y0 <= TOUCH_TOL_MM:
        return None
    return (x0, y0, x1, y1)
