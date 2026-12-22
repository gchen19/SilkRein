"""SR-2599 — a subsystem frame's border drawn through a symbol body.

``emit_subsystem_box`` draws a grey ``(rectangle …)`` around each laid-out
group. Its extent is the group's part boxes, grown to enclose the glyphs and
labels the group owns. When that growth reaches a part that is NOT in the
group, the border runs through that part's body: the reported nRF52832 sheet
had the left edge of a two-part LED group's frame at x = 87.2 drawn vertically
through the MCU (body x 76.2 … 116.8). ERC is clean, the netlist is right, and
no kind priced it: ``cluster_bbox_overlap`` compares frames with frames,
``cross_cluster_wire`` compares wires with frames, and the pairwise pass skips a
region (a frame is a keep-out, not ink).

The rule, per frame and per symbol body:

* one of the frame's four edges lies strictly inside the body's span on its
  axis (by more than ``EDGE_TOL_MM``), and
* that edge's run overlaps the body's span on the other axis by more than
  ``EDGE_TOL_MM``.

A body wholly inside or wholly outside a frame is not reported; neither is a
body whose edge merely touches the border. One HARD ``frame_through_body`` per
(frame, body), located at the centre of the crossed stretch. HARD, the
``label_struck_by_own_wire`` rung: a line through a symbol reads as part of
the symbol and splits it across two blocks; not LETHAL, the netlist is what
the drawing says.

REPORTER-ONLY, the ``glyph_into_own_pin`` shape:
``score_schematic(detect_frame_through_body=True)`` runs it, which the eyeball
lens does (``schematic_inspect.EYEBALL_SCORE_KWARGS`` and
``corpus_render.diagnose``'s default ink frame). It is OFF in
``score_schematic``'s own default and in every ``diagnose(...,
ink_overlaps=False)`` call, so selection, the rescue, the ship guard and the
floors are untouched — it reports and never decides.

The page border itself is ``detect_outside_sheet``'s business (SR-279), not
this rule's.
"""
from __future__ import annotations

from collections.abc import Iterator

from .boundary_score_model import Tier, Violation, ViolationKind
from .obstacle_pool import Kind, ObstaclePool

#: How far inside a body an edge must lie, and how long the crossed run must
#: be, before it counts. A frame edge that only grazes a body outline (KiCad
#: snaps both to the 1.27 mm grid, so a shared coordinate is common) is not a
#: line through the symbol.
EDGE_TOL_MM = 0.25


def border_crossings(frame, body) -> list[tuple[str, float, float]]:
    """``[(edge, x, y)]`` — the frame edges drawn through ``body``, each with
    the centre of the crossed stretch."""
    fx0, fy0, fx1, fy1 = frame
    bx0, by0, bx1, by1 = body
    out = []
    oy0, oy1 = max(fy0, by0), min(fy1, by1)
    if oy1 - oy0 > EDGE_TOL_MM:
        for name, x in (("left", fx0), ("right", fx1)):
            if bx0 + EDGE_TOL_MM < x < bx1 - EDGE_TOL_MM:
                out.append((name, x, (oy0 + oy1) / 2.0))
    ox0, ox1 = max(fx0, bx0), min(fx1, bx1)
    if ox1 - ox0 > EDGE_TOL_MM:
        for name, y in (("top", fy0), ("bottom", fy1)):
            if by0 + EDGE_TOL_MM < y < by1 - EDGE_TOL_MM:
                out.append((name, (ox0 + ox1) / 2.0, y))
    return out


def detect_frame_through_body(pool: ObstaclePool) -> Iterator[Violation]:
    """HARD ``frame_through_body`` per (subsystem frame, symbol body) whose
    border runs through the body."""
    frames = list(pool.iter_kind(Kind.SUBSYSTEM_REGION))
    if not frames:
        return
    bodies = list(pool.iter_kind(Kind.BODY))
    for fr in frames:
        for body in bodies:
            hits = border_crossings(fr.bbox, body.bbox)
            if not hits:
                continue
            edges = "/".join(h[0] for h in hits)
            yield Violation(
                tier=Tier.HARD,
                kind=ViolationKind.FRAME_THROUGH_BODY,
                items=(fr.uuid, body.uuid),
                overlap_area_mm2=0.0,
                location=(hits[0][1], hits[0][2]),
                description=(
                    f"subsystem frame '{fr.name}' {edges} edge drawn through "
                    f"the body of '{body.name}'"
                ),
            )
