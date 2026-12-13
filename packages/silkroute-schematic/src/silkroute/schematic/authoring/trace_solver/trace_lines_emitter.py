"""Phase 4d-trace-2 — drawn trace-line emission.

Turn each MST ``TraceEdge`` into one or more orthogonal
``WireSegment``s. KiCad wires are axis-aligned, so each pair of pin
tips produces a straight segment (when colinear), an L-shape
(2 segments + 1 bend), or a Z-shape (3 segments + 2 bends).

# Ported from tscircuit/schematic-trace-solver (MIT — see THIRD_PARTY_NOTICES.md)
# Original: lib/solvers/SchematicTraceLinesSolver/SchematicTraceSingleLineSolver/
#           generateElbowVariants.ts

The chooser scores each variant by ``total_length_mm + bend_penalty *
bends + body_collision_penalty + wire_crossing_penalty``.
body_collision_penalty is ∞ if any segment crosses a non-self body bbox
(uses ``segment_crosses_bbox`` from ``sch.geometry``). wire_crossing_penalty
(Phase 4d-trace-tighten-10) is a SOFT penalty —
``WIRE_CROSSING_PENALTY_MM * other_net_perpendicular_crossing_count`` —
so the chooser prefers variants that don't slice through other nets'
already-emitted wires when an alternative exists. KiCad treats unjunctioned
crossings as electrically separate, so the penalty exists to clean up the
*rendered* schematic, not to fix ERC.

Best-effort fallback emits a straight segment with a UserWarning when every
variant collides with a hard obstacle.

Iteration order (Phase 4d-trace-tighten-10): nets are emitted in
alphabetic order by net name; edges within a net follow MST output order.
This determinism matters because a net scored later sees the prior nets'
segments as crossing-penalty contributors — same input always produces the
same output.

Decision #5: iterate, don't optimize. We don't search the full elbow
space — five hand-picked variants cover the practical cases.
"""
from __future__ import annotations

import math
import warnings

from ..sch.geometry import segment_crosses_bbox as _segment_crosses_bbox
from .astar_router import (
    A_STAR_BBOX_PAD_MM,
    A_STAR_GRID_MM,
    MAX_A_STAR_NODES,
    astar_route,
)
from .mst_pair_solver import DEGENERATE_EPS_MM
from .types import MstSolution, TraceEdge, WireSegment

# Default bend penalty in mm. 1.0 means a 5 mm L-shape (5 mm + 1 bend ×
# 1.0 = 6.0) is preferred over a 6.5 mm Z-shape (6.5 + 2 = 8.5). Picked
# to bias toward fewer bends without forcing the chooser past a body
# obstacle.
DEFAULT_BEND_PENALTY_MM = 1.0

# Penalty added when a variant crosses a hard obstacle (part body,
# pin tip, or another net's already-emitted wire segment).
# Effectively infinity — any non-colliding variant beats a colliding
# one. We use a finite large value so the chooser still picks the
# "least bad" colliding variant when *all* variants collide (rare on
# well-placed boards but possible).
COLLISION_PENALTY_MM = 1e6

# Soft penalty added when a variant crosses a text-annotation bbox
# (Reference / Value text, free-floating notes, etc). Text is a visual
# nuisance to overrun, but a wire crossing a "10k" caption is
# acceptable when the alternatives are: a 50 mm detour, a body
# crossing, or a trace-vs-trace electrical merge. 50 mm equals "I will
# happily route 50 mm extra to keep this caption legible, but won't
# accept an unconnectable detour or a wrong-net merge."
TEXT_COLLISION_PENALTY_MM = 50.0

# Phase 4d-trace-tighten-10: soft penalty per perpendicular crossing
# with an already-emitted segment of a DIFFERENT net. 5.0 mm = one
# wire-grid cell of cost; the ratio to ``DEFAULT_BEND_PENALTY_MM``
# (5×) matters more than the absolute value — the chooser would
# rather add 5 bends than create 1 unnecessary crossing.
#
# Same-net segment touching is intentionally NOT counted (adjacent
# MST edges share endpoints; that's a legitimate junction, not a
# crossing). Bbox-derived T-junction merges (where two different
# nets' segments share a vertex or run along each other) remain a
# HARD obstacle via the existing ``_segment_to_obstacle_bbox`` path —
# those are electrically wrong, not just visually messy.
WIRE_CROSSING_PENALTY_MM = 5.0


def _segment_length(a: tuple[float, float], b: tuple[float, float]) -> float:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _generate_elbow_variants(
    a: tuple[float, float], b: tuple[float, float],
) -> list[list[tuple[float, float]]]:
    """Return candidate polylines from ``a`` to ``b``.

    # Ported from tscircuit/schematic-trace-solver (MIT — see THIRD_PARTY_NOTICES.md)
    # Original: lib/solvers/SchematicTraceLinesSolver/SchematicTraceSingleLineSolver/
    #           generateElbowVariants.ts

    Each variant is a polyline (list of vertex points). Segments are
    produced by zipping consecutive vertices; that's what
    ``emit_wire_segments`` does next.

    Variants:
      1. Straight (only when ``a`` and ``b`` share a row or column).
      2. L-shape, horizontal-first (corner at ``(b.x, a.y)``).
      3. L-shape, vertical-first (corner at ``(a.x, b.y)``).
      4. Z-shape via mid-X (two corners at ``(mid_x, a.y)`` /
         ``(mid_x, b.y)``).
      5. Z-shape via mid-Y (two corners at ``(a.x, mid_y)`` /
         ``(b.x, mid_y)``).
    """
    ax, ay = a
    bx, by = b
    variants: list[list[tuple[float, float]]] = []

    same_x = abs(ax - bx) < 1e-6
    same_y = abs(ay - by) < 1e-6

    if same_x or same_y:
        variants.append([a, b])
        return variants

    # L-shape, horizontal-first.
    variants.append([a, (bx, ay), b])
    # L-shape, vertical-first.
    variants.append([a, (ax, by), b])
    # Z-shape via mid-X.
    mid_x = (ax + bx) / 2.0
    variants.append([a, (mid_x, ay), (mid_x, by), b])
    # Z-shape via mid-Y.
    mid_y = (ay + by) / 2.0
    variants.append([a, (ax, mid_y), (bx, mid_y), b])

    return variants


# Phase 4c-keepout-tighten-2: detour-corridor margin. 5.08 mm = 2 ×
# wire grid — clear past a body's edge without kissing it, narrow
# enough that the detour wire stays close to the original path.
_DETOUR_MARGIN_MM = 5.08

# Phase 4d-trace-tighten-2: U-detour clearance past the union bbox of
# in-the-way obstacles (one wire-grid step = 2.54 mm). Chosen so the
# U-shape detour clears the obstacle edge without kissing it but
# stays one grid step away — the minimum that yields a non-colliding
# segment under ``segment_crosses_bbox``'s 0.01 mm margin.
DETOUR_CLEARANCE_MM = 2.54

# KiCad's default schematic wire grid (50 mil = 1.27 mm). ERC flags
# ``endpoint_off_grid`` for wire vertices that aren't on this grid.
# Detour-corner snapping uses this so U-shape vertices land on-grid
# even when the obstacle bbox edges (computed from rotated symbol
# geometry) sit at sub-grid offsets.
_WIRE_GRID_MM = 1.27


def _generate_u_detour_variants(
    a: tuple[float, float], b: tuple[float, float],
    obstacles: list[tuple[float, float, float, float]],
) -> list[list[tuple[float, float]]]:
    """Phase 4d-trace-tighten-2: U-shape detour variants.

    Produces up to 4 U-shape polylines (3 segments / 2 bends each)
    that route around the union bbox of the obstacles that lie
    between the two pin anchors:

      - **U-up**: A → up to ``Y_top = max(union.y1, max(a.y, b.y))
        + DETOUR_CLEARANCE_MM`` → across to B's column → down to B.
      - **U-down**: A → down to ``Y_bot = min(union.y0, min(a.y, b.y))
        - DETOUR_CLEARANCE_MM`` → across → up.
      - **U-left**: A → left to ``X_left = min(union.x0,
        min(a.x, b.x)) - DETOUR_CLEARANCE_MM`` → across to B's row →
        right to B.
      - **U-right**: symmetric on the right.

    The union bbox lets a single U-detour clear multiple bodies that
    stack between the pins — one body wouldn't help if the obstacle
    after it is also in the way.

    These complement the existing Z-shape detours: U-detours go
    *past* both endpoints' coords (the across-segment lies fully
    outside the union of {obstacles, endpoints}), making them
    more robust when the obstacles extend beyond the corner of the
    natural L paths.

    Returns ``[]`` when ``a`` and ``b`` are colinear (no useful
    detour) or when no obstacle overlaps the path bbox.
    """
    if not obstacles:
        return []
    ax, ay = a
    bx, by = b
    same_x = abs(ax - bx) < 1e-6
    same_y = abs(ay - by) < 1e-6
    if same_x and same_y:
        return []

    # Skip U-detour generation when either pin sits off the KiCad
    # absolute 50-mil grid. The U-shape's vertical-first corners
    # inherit the pin's x (and the horizontal-first corners inherit
    # the pin's y); an off-grid pin would generate off-grid corners
    # that ERC flags as ``endpoint_off_grid``. The base chooser's
    # straight + L variants hide the pin's off-grid coord inside the
    # pin-endpoint segment (only the pin endpoint is off-grid, not
    # any corner) so leave the off-grid case to those.
    _GRID_EPS = 1e-4  # tolerate sub-micron float error
    a_on_grid = (
        abs(ax / _WIRE_GRID_MM - round(ax / _WIRE_GRID_MM)) < _GRID_EPS
        and abs(ay / _WIRE_GRID_MM - round(ay / _WIRE_GRID_MM)) < _GRID_EPS
    )
    b_on_grid = (
        abs(bx / _WIRE_GRID_MM - round(bx / _WIRE_GRID_MM)) < _GRID_EPS
        and abs(by / _WIRE_GRID_MM - round(by / _WIRE_GRID_MM)) < _GRID_EPS
    )
    if not (a_on_grid and b_on_grid):
        return []

    path_xmin = min(ax, bx)
    path_xmax = max(ax, bx)
    path_ymin = min(ay, by)
    path_ymax = max(ay, by)

    # Union bbox of obstacles overlapping the path's bounding box.
    relevant: list[tuple[float, float, float, float]] = []
    for bb in obstacles:
        xmin, ymin, xmax, ymax = bb
        if (xmax < path_xmin or xmin > path_xmax
                or ymax < path_ymin or ymin > path_ymax):
            continue
        relevant.append(bb)
    if not relevant:
        return []

    u_xmin = min(bb[0] for bb in relevant)
    u_ymin = min(bb[1] for bb in relevant)
    u_xmax = max(bb[2] for bb in relevant)
    u_ymax = max(bb[3] for bb in relevant)

    # Snap detour corners outward to the KiCad ABSOLUTE 50-mil
    # schematic grid (origin (0, 0)). ERC's ``endpoint_off_grid``
    # check uses this reference, so a wire vertex at e.g.
    # 147.2803 mm (where some solar_charger lib_symbols place pin
    # tips) would be flagged off-grid; we route the detour corner
    # on the absolute grid even if the pin tip itself is off it.
    # The pin tip remains the polyline's first/last vertex — the
    # corner snap only controls the U-shape vertices.
    def _grid_above(y: float) -> float:
        return math.ceil(y / _WIRE_GRID_MM) * _WIRE_GRID_MM

    def _grid_below(y: float) -> float:
        return math.floor(y / _WIRE_GRID_MM) * _WIRE_GRID_MM

    def _grid_right(x: float) -> float:
        return math.ceil(x / _WIRE_GRID_MM) * _WIRE_GRID_MM

    def _grid_left(x: float) -> float:
        return math.floor(x / _WIRE_GRID_MM) * _WIRE_GRID_MM

    out: list[list[tuple[float, float]]] = []
    # U-up and U-down: vertical excursion, then horizontal "across"
    # segment, then vertical back. The across segment has non-zero
    # length only when a.x != b.x.
    if not same_x:
        y_top = _grid_above(max(u_ymax, path_ymax) + DETOUR_CLEARANCE_MM)
        out.append([a, (ax, y_top), (bx, y_top), b])
        y_bot = _grid_below(min(u_ymin, path_ymin) - DETOUR_CLEARANCE_MM)
        out.append([a, (ax, y_bot), (bx, y_bot), b])
    # U-left and U-right: horizontal excursion, then vertical
    # "across" segment, then horizontal back. The across segment
    # has non-zero length only when a.y != b.y.
    if not same_y:
        x_left = _grid_left(min(u_xmin, path_xmin) - DETOUR_CLEARANCE_MM)
        out.append([a, (x_left, ay), (x_left, by), b])
        x_right = _grid_right(max(u_xmax, path_xmax) + DETOUR_CLEARANCE_MM)
        out.append([a, (x_right, ay), (x_right, by), b])
    return out


def _generate_detour_variants(
    a: tuple[float, float], b: tuple[float, float],
    obstacles: list[tuple[float, float, float, float]],
) -> list[list[tuple[float, float]]]:
    """Phase 4c-keepout-tighten-2: obstacle-aware Z-shape detours.

    For each obstacle that lies between ``a`` and ``b`` (its bbox
    overlaps the union bbox of the two endpoints), generate four
    Z-shape candidates that route around it:
      - Right detour: vertical mid-segment at ``xmax + margin``
      - Left detour:  vertical mid-segment at ``xmin - margin``
      - Top detour:   horizontal mid-segment at ``ymin - margin``
      - Bottom detour: horizontal mid-segment at ``ymax + margin``

    The base 5-variant set already handles the common cases. These
    detours kick in when every base variant collides — typically when
    a SOIC body sits between an MCU pin and its decoupler, or two
    side-by-side ICs share a long signal across the row.

    Performance: ``O(obstacles)``. We don't pre-filter by overlap
    since the scoring loop will discard non-improvements via the
    1e6 collision penalty anyway, and adding a few extra polylines
    per edge is cheap compared to the cost of an unrouted trace
    crashing through a symbol body in the rendered schematic.
    """
    if not obstacles:
        return []
    ax, ay = a
    bx, by = b
    same_x = abs(ax - bx) < 1e-6
    same_y = abs(ay - by) < 1e-6
    if same_x and same_y:
        return []

    # Bbox of the two endpoints — only obstacles intersecting this
    # bounding box are worth detouring around. Anything outside the
    # path's footprint can't possibly be in the way.
    path_xmin = min(ax, bx)
    path_xmax = max(ax, bx)
    path_ymin = min(ay, by)
    path_ymax = max(ay, by)

    # Phase 4d-trace-tighten-2: snap detour corners to the KiCad
    # ABSOLUTE 50-mil schematic grid so ERC's endpoint_off_grid
    # check doesn't flag detour vertices that originated at
    # sub-grid bbox edges.
    def _grid_right_x(x: float) -> float:
        return math.ceil(x / _WIRE_GRID_MM) * _WIRE_GRID_MM

    def _grid_left_x(x: float) -> float:
        return math.floor(x / _WIRE_GRID_MM) * _WIRE_GRID_MM

    def _grid_above_y(y: float) -> float:
        return math.ceil(y / _WIRE_GRID_MM) * _WIRE_GRID_MM

    def _grid_below_y(y: float) -> float:
        return math.floor(y / _WIRE_GRID_MM) * _WIRE_GRID_MM

    out: list[list[tuple[float, float]]] = []
    for bb in obstacles:
        xmin, ymin, xmax, ymax = bb
        # Skip obstacles outside the path bbox.
        if (xmax < path_xmin or xmin > path_xmax
                or ymax < path_ymin or ymin > path_ymax):
            continue
        # Right detour: vertical column at xmax + margin
        det_x = _grid_right_x(xmax + _DETOUR_MARGIN_MM)
        out.append([a, (det_x, ay), (det_x, by), b])
        # Left detour
        det_x = _grid_left_x(xmin - _DETOUR_MARGIN_MM)
        out.append([a, (det_x, ay), (det_x, by), b])
        # Top detour: horizontal row at ymin - margin
        det_y = _grid_below_y(ymin - _DETOUR_MARGIN_MM)
        out.append([a, (ax, det_y), (bx, det_y), b])
        # Bottom detour
        det_y = _grid_above_y(ymax + _DETOUR_MARGIN_MM)
        out.append([a, (ax, det_y), (bx, det_y), b])
    return out


def _perpendicular_crosses(
    seg_a: tuple[tuple[float, float], tuple[float, float]],
    seg_b: tuple[tuple[float, float], tuple[float, float]],
) -> bool:
    """Phase 4d-trace-tighten-10: true if two axis-aligned segments cross
    perpendicularly at a point that is INTERIOR to both segments.

    Returns False for:
      - parallel (both horizontal or both vertical) segments,
      - perpendicular segments whose intersection sits on either
        segment's endpoint (legitimate T-junction at a shared MST
        vertex — caller is responsible for filtering same-net pairs
        upstream),
      - non-intersecting perpendicular pairs.
    """
    eps = 1e-6
    interior_eps = 0.01  # match segment_crosses_bbox's margin convention
    (ax0, ay0), (ax1, ay1) = seg_a
    (bx0, by0), (bx1, by1) = seg_b

    a_horiz = abs(ay0 - ay1) < eps
    a_vert = abs(ax0 - ax1) < eps
    b_horiz = abs(by0 - by1) < eps
    b_vert = abs(bx0 - bx1) < eps

    if a_horiz and b_vert:
        h, v = seg_a, seg_b
    elif a_vert and b_horiz:
        h, v = seg_b, seg_a
    else:
        return False  # parallel or degenerate

    (hx0, hy0), (hx1, _) = h
    (vx0, vy0), (_, vy1) = v
    hy = hy0
    vx = vx0
    hxmin, hxmax = min(hx0, hx1), max(hx0, hx1)
    vymin, vymax = min(vy0, vy1), max(vy0, vy1)

    # Intersection point is (vx, hy). Must be STRICTLY interior to both
    # (legitimate T-junctions at MST vertex endpoints don't count).
    if not (hxmin + interior_eps < vx < hxmax - interior_eps):
        return False
    if not (vymin + interior_eps < hy < vymax - interior_eps):
        return False
    return True


def _count_other_net_crossings(
    variant: list[tuple[float, float]],
    other_net_segments: list[
        tuple[tuple[float, float], tuple[float, float]]
    ],
) -> int:
    """Phase 4d-trace-tighten-10: count perpendicular crossings between
    ``variant``'s consecutive-vertex segments and every entry in
    ``other_net_segments`` (which is already filtered to OTHER nets).
    """
    if not other_net_segments:
        return 0
    n = 0
    for p1, p2 in zip(variant[:-1], variant[1:]):
        for other in other_net_segments:
            if _perpendicular_crosses((p1, p2), other):
                n += 1
    return n


def _score_variant(
    variant: list[tuple[float, float]],
    body_bboxes: list[tuple[float, float, float, float]],
    bend_penalty_mm: float,
    *,
    soft_obstacles: list[tuple[float, float, float, float]] | None = None,
    other_net_segments: list[
        tuple[tuple[float, float], tuple[float, float]]
    ] | None = None,
) -> tuple[float, bool, int]:
    """Score a polyline. Lower is better. Returns
    ``(score, collides, crossing_count)``.

    Score = total_length + bend_penalty × bends +
            COLLISION_PENALTY_MM × n_hard_collisions +
            TEXT_COLLISION_PENALTY_MM × n_soft_collisions +
            WIRE_CROSSING_PENALTY_MM × other_net_crossing_count.

    ``body_bboxes`` are HARD obstacles (bodies, pins, other nets'
    wires represented as thin bboxes) — crossing them is electrically
    catastrophic. ``soft_obstacles`` are TEXT bboxes (Reference /
    Value / free-text annotations) — crossing them is visually ugly
    but tolerable when there's no alternative.

    ``other_net_segments`` (Phase 4d-trace-tighten-10) is a list of
    already-emitted axis-aligned ``(a, b)`` segment tuples on
    DIFFERENT nets from the one being scored. Each perpendicular
    crossing with one of these adds ``WIRE_CROSSING_PENALTY_MM`` to
    the score — a SOFT signal that prefers non-crossing variants
    when one exists but won't override a body collision or force an
    unconnectable detour.

    ``collides`` in the return tuple reflects HARD collisions only —
    that's what the detour-fallback path looks at to decide whether
    to generate obstacle-aware Z-shapes. Soft collisions and wire
    crossings influence the chooser's ranking but don't trigger
    detour.

    ``crossing_count`` is returned alongside so the caller can set
    ``WireSegment.is_crossing=True`` on segments of the winning
    variant when it was forced to accept a crossing.
    """
    total_len = 0.0
    n_hard = 0
    n_soft = 0
    for p1, p2 in zip(variant[:-1], variant[1:]):
        total_len += _segment_length(p1, p2)
        for bb in body_bboxes:
            if _segment_crosses_bbox(p1, p2, bb):
                n_hard += 1
                break  # one collision per segment counts once
        if soft_obstacles:
            for bb in soft_obstacles:
                if _segment_crosses_bbox(p1, p2, bb):
                    n_soft += 1
                    break

    # Phase 4d-trace-tighten-10: perpendicular crossing with an
    # already-emitted other-net segment is a SOFT penalty (visual
    # only; KiCad treats unjunctioned crossings as electrically
    # separate). Hard collisions via bbox dominate this term;
    # the soft penalty discriminates between residual variants
    # AND lets us set ``is_crossing=True`` on emitted segments
    # that ended up crossing despite the chooser's preferences.
    n_cross = _count_other_net_crossings(variant, other_net_segments or [])

    bends = max(0, len(variant) - 2)  # 2-vertex polyline has 0 bends
    score = (
        total_len
        + bend_penalty_mm * bends
        + COLLISION_PENALTY_MM * n_hard
        + TEXT_COLLISION_PENALTY_MM * n_soft
        + WIRE_CROSSING_PENALTY_MM * n_cross
    )
    return (score, n_hard > 0, n_cross)


_BODY_CLEARANCE_MM = 0.5


def _trim_body_for_pin(
    body_bbox: tuple[float, float, float, float],
    pin_pos: tuple[float, float],
    outward: tuple[float, float],
    *,
    clearance_mm: float = _BODY_CLEARANCE_MM,
) -> tuple[float, float, float, float]:
    """Phase 4c-keepout-tighten-9: split an endpoint's body bbox at the
    pin tip and return the half on the OPPOSITE side of the pin's
    outward direction.

    Why this matters: many KiCad symbols (Connector_Generic:Conn_01xN,
    SOIC, etc.) have pin tips at the **center** of the body bbox in
    library-local coords, not at the bbox edge. Excluding the whole
    body from collision means a wire from a pin going INWARD (across
    the body interior) doesn't trip the check — that's the case the
    user identified ("wire goes through U2's body").

    Trimming to the half OPPOSITE the pin's outward direction:
      - pin outward = -X (pin on body's LEFT): trim keeps right half
        (from pin_x to body_xmax). A wire going LEFT from the pin
        doesn't intersect (segment ends at pin_x = trimmed left edge).
        A wire going RIGHT from the pin INTO the body crosses the
        trimmed obstacle → flagged.
      - Same logic for +X / -Y / +Y on the dominant axis.

    The result: pins can emit wires AWAY from the body without
    spurious collisions, but wires going INTO the body interior
    are caught.
    """
    bx0, by0, bx1, by1 = body_bbox
    px, py = pin_pos
    ox, oy = outward
    # Inflate the trim by clearance on the non-exit sides so wires
    # routing past a body edge maintain ``clearance_mm`` standoff
    # instead of grazing the edge (which renders as "wire touching
    # body outline").
    c = clearance_mm
    if abs(ox) >= abs(oy):
        if ox < 0:
            return (px, by0 - c, bx1 + c, by1 + c)
        return (bx0 - c, by0 - c, px, by1 + c)
    if oy < 0:
        return (bx0 - c, py, bx1 + c, by1 + c)
    return (bx0 - c, by0 - c, bx1 + c, py)


def _segment_to_obstacle_bbox(
    a: tuple[float, float], b: tuple[float, float],
    half_width: float = 0.5,
) -> tuple[float, float, float, float]:
    """Treat an emitted axis-aligned wire segment as a thin bbox so
    the variant-scoring collision predicate can detect orthogonal
    crossings between different nets. ``half_width`` is the
    perpendicular padding around the segment line — kept narrow
    (0.5 mm) so two parallel wires in adjacent grid rows
    (2.54 mm apart) don't register as colliding obstacles. Only
    orthogonal CROSSINGS or near-coincident runs trip the check.
    """
    ax, ay = a
    bx, by = b
    return (
        min(ax, bx) - half_width, min(ay, by) - half_width,
        max(ax, bx) + half_width, max(ay, by) + half_width,
    )


def emit_wire_segments(
    mst: MstSolution,
    body_bboxes: list[tuple[float, float, float, float]],
    bend_penalty_mm: float = DEFAULT_BEND_PENALTY_MM,
    *,
    endpoint_bboxes: dict[str, tuple[float, float, float, float]] | None = None,
    pin_obstacles_by_ref: dict[str, list[tuple[float, float, float, float]]] | None = None,
    label_obstacles_by_net: dict[str, list[tuple[float, float, float, float]]] | None = None,
    text_obstacles: list[tuple[float, float, float, float]] | None = None,
    failed_nets_out: set[str] | None = None,
    astar_calls_out: list[int] | None = None,
    skip_nets: set[str] | None = None,
) -> list[WireSegment]:
    """Emit concrete wire segments for every edge in ``mst``.

    Args:
        mst: output of :func:`solve_mst_pairs`. ``edges_per_net`` is
            iterated in net-name order for stable output.
        body_bboxes: every part's body bbox in world coords. Variants
            that cross any of these get penalized. Pass an empty list
            to disable body avoidance (used in unit tests for the
            simple "straight wire" cases).
        bend_penalty_mm: bend penalty in mm. Higher means the chooser
            prefers straight + L over Z.
        endpoint_bboxes: optional ``ref → bbox`` map for excluding the
            two endpoint parts' body bboxes from the collision check.
            A wire ending ON its own pin is fine — it's the connection.
            When omitted, all bboxes apply.

    Returns:
        List of WireSegment in (net_name, edge_index, segment_index)
        order — matches the strategy-doc requirement of stable output.
    """
    segments: list[WireSegment] = []

    # Track previously-emitted segments per-net so we can mark
    # OTHER nets' segments as hard obstacles for subsequent edges.
    # Same-net prior segments are intentionally not added to
    # obstacles — adjacent MST edges share a pin endpoint and
    # legitimately touch (KiCad renders that as a junction).
    emitted_segments_by_net: dict[str, list[
        tuple[tuple[float, float], tuple[float, float]]
    ]] = {}

    soft = list(text_obstacles or [])

    skip_nets = skip_nets or set()
    for net_name in sorted(mst.edges_per_net):
        if net_name in skip_nets:
            # Phase 4f bus router: the caller has already emitted
            # these nets' wires (typically as a recognized bus). Don't
            # re-route or score them here.
            continue
        for edge in mst.edges_per_net[net_name]:
            # Phase 4d-trace-tighten-1: skip degenerate-coordinate edges
            # for REAL pin-pin pairs. Defensive — solve_mst_pairs
            # already coalesces these, but a caller constructing an
            # MstSolution by hand (tests, future template-stitched
            # corpus blocks) could still feed us a near-zero edge.
            # Synthetic Steiner anchors (#PWR_*) are intentionally
            # co-located with a pin (Decision #2); the existing
            # per-segment zero-length filter below handles the
            # actual cleanup for those.
            is_steiner = (
                edge.a.ref.startswith("#") or edge.b.ref.startswith("#")
            )
            if (not is_steiner
                    and (abs(edge.a.pos[0] - edge.b.pos[0])
                         + abs(edge.a.pos[1] - edge.b.pos[1])
                         < DEGENERATE_EPS_MM)):
                continue
            # Build the per-edge obstacle list. The two endpoint
            # parts' bboxes are excluded — wires terminating on their
            # own bodies' pin tips are valid (the wire is the
            # connection). When ``endpoint_bboxes`` is provided we
            # treat any bbox keyed by an endpoint ref as belonging to
            # this edge's endpoints and filter it out of ``body_bboxes``.
            if endpoint_bboxes is not None:
                # Phase 4c-keepout-tighten-9: replace the FULL endpoint
                # body bbox with a HALF-body trim anchored at the pin
                # tip. A wire going AWAY from the body in the pin's
                # outward direction doesn't intersect the trimmed
                # bbox; a wire going INTO the body interior does.
                # This catches the "wire crosses through U2's body
                # to reach U1" case the previous full-exclusion
                # logic missed.
                exclude = {
                    endpoint_bboxes[r]
                    for r in (edge.a.ref, edge.b.ref)
                    if r in endpoint_bboxes
                }
                obs = [bb for bb in body_bboxes if bb not in exclude]
                for endpoint in (edge.a, edge.b):
                    full_bb = endpoint_bboxes.get(endpoint.ref)
                    if full_bb is None:
                        continue
                    obs.append(_trim_body_for_pin(
                        full_bb, endpoint.pos, endpoint.outward,
                    ))
            else:
                obs = list(body_bboxes)

            # Phase 4c-keepout-tighten-5: include pin tips (as small
            # bboxes) for refs other than the two endpoints. Bodies-only
            # obstacle lists let traces route through unrelated pins,
            # T-junctioning into other nets at render time. The trace
            # legitimately terminates on the two specific endpoint pins;
            # every OTHER pin on the same parts is still a hard obstacle.
            # (Previously this excluded ALL pins of endpoint refs, which
            # let routes pass through unrelated pin columns of the same
            # chip — visible on tests/datasets/label_placement/dangling_label_in_body
            # where SENSE U1.1↔U2.8 routed through U1's no-connect pins.)
            if pin_obstacles_by_ref:
                endpoint_positions = (edge.a.pos, edge.b.pos)
                for ref, pin_bbs in pin_obstacles_by_ref.items():
                    for bb in pin_bbs:
                        cx = (bb[0] + bb[2]) / 2.0
                        cy = (bb[1] + bb[3]) / 2.0
                        is_endpoint_pin = any(
                            abs(cx - ex) < 0.5 and abs(cy - ey) < 0.5
                            for ex, ey in endpoint_positions
                        )
                        if is_endpoint_pin:
                            continue
                        obs.append(bb)

            # Other-net label glyphs (global_label hex-arrow, hier_label
            # port, plain label) as HARD obstacles. The detour generators
            # (`_generate_u_detour_variants`, `_generate_detour_variants`)
            # and the A* fallback all build their search around `obs`;
            # without label bboxes there they're free to route a wire
            # at the exact x/y of a label edge — the boundary passes the
            # strict-inequality `_segment_crosses_bbox` check but reads
            # visually as "wire touches label". Excluding the OWN net's
            # labels lets the wire reach its own per-pin labels cleanly;
            # OTHER nets' labels become hard obstacles.
            if label_obstacles_by_net:
                for other_net, label_bbs in label_obstacles_by_net.items():
                    if other_net == net_name:
                        continue
                    for bb in label_bbs:
                        obs.append(bb)

            # Phase 4c-keepout-tighten-6: include other nets'
            # already-emitted wire segments as hard obstacles. Two
            # different nets crossing at right angles render as a
            # T-junction and electrically merge in KiCad — that's the
            # bug the user hit. Same-net prior segments are excluded
            # because adjacent MST edges legitimately share endpoints.
            #
            # Phase 4d-trace-tighten-10: ALSO collect the raw
            # ``(a, b)`` segments separately for the soft
            # perpendicular-crossing penalty. The keep-as-hard
            # treatment dominates the chooser when a hard collision
            # is detected (1e6 vs ~5 mm); the soft penalty exists
            # mainly to discriminate between residual variants that
            # all collide via the bbox check but differ in actual
            # right-angle crossing count, AND to set
            # ``is_crossing=True`` on emitted segments that did end
            # up crossing (when the chooser had no clean option).
            other_net_segs: list[
                tuple[tuple[float, float], tuple[float, float]]
            ] = []
            for other_net, other_segs in emitted_segments_by_net.items():
                if other_net == net_name:
                    continue
                for (sa, sb) in other_segs:
                    obs.append(_segment_to_obstacle_bbox(sa, sb))
                    other_net_segs.append((sa, sb))

            # Baseline elbow variants (5: straight, L×2, Z×2).
            variants = _generate_elbow_variants(edge.a.pos, edge.b.pos)
            best: tuple[
                float, bool, int, list[tuple[float, float]]
            ] | None = None
            for v in variants:
                score, collides, n_cross = _score_variant(
                    v, obs, bend_penalty_mm, soft_obstacles=soft,
                    other_net_segments=other_net_segs,
                )
                if best is None or score < best[0]:
                    best = (score, collides, n_cross, v)

            # Phase 4c-keepout-tighten-2 + 4d-trace-tighten-2: if
            # every base variant still collides, fall back to
            # obstacle-aware detours. U-shape detours (4d-tighten-2,
            # 3-segment routes that swing past the union bbox of
            # in-the-way obstacles) and the legacy Z-shape detours
            # (4c-keepout-tighten-2, per-obstacle Z paths) are both
            # scored against the current best. Running them only as
            # fallback keeps baseline scoring byte-identical when a
            # baseline variant already clears.
            assert best is not None  # variants always produces ≥1
            if best[1] and obs:
                fallback_variants = (
                    _generate_u_detour_variants(edge.a.pos, edge.b.pos, obs)
                    + _generate_detour_variants(edge.a.pos, edge.b.pos, obs)
                )
                for v in fallback_variants:
                    score, collides, n_cross = _score_variant(
                        v, obs, bend_penalty_mm, soft_obstacles=soft,
                        other_net_segments=other_net_segs,
                    )
                    if score < best[0]:
                        best = (score, collides, n_cross, v)

            # Phase 4d-trace-tighten-2: micro-A* fallback. When every
            # baseline + U-detour + Z-detour still collides, search a
            # 1.27 mm grid through the placement bbox expanded by
            # ``A_STAR_BBOX_PAD_MM``. The fallback is bounded by
            # ``MAX_A_STAR_NODES``; on pathological mazes it returns
            # None and the caller falls through to the existing label
            # fallback with the unchanged warning.
            #
            # Skip A* when either pin is off the KiCad absolute grid.
            # A* on the absolute grid emits a route whose endpoints
            # land on absolute-grid cells; prepending the raw pin
            # coord would leave the connecting segment endpoint
            # off-grid. ERC flags those; the existing label fallback
            # is cleaner for off-grid pins.
            ax_g = abs(edge.a.pos[0] / _WIRE_GRID_MM
                       - round(edge.a.pos[0] / _WIRE_GRID_MM))
            ay_g = abs(edge.a.pos[1] / _WIRE_GRID_MM
                       - round(edge.a.pos[1] / _WIRE_GRID_MM))
            bx_g = abs(edge.b.pos[0] / _WIRE_GRID_MM
                       - round(edge.b.pos[0] / _WIRE_GRID_MM))
            by_g = abs(edge.b.pos[1] / _WIRE_GRID_MM
                       - round(edge.b.pos[1] / _WIRE_GRID_MM))
            both_pins_on_grid = (
                ax_g < 1e-4 and ay_g < 1e-4
                and bx_g < 1e-4 and by_g < 1e-4
            )
            if best[1] and obs and both_pins_on_grid:
                astar_segs = astar_route(
                    edge.a.pos, edge.b.pos, obs,
                    grid_mm=A_STAR_GRID_MM,
                    bbox_pad_mm=A_STAR_BBOX_PAD_MM,
                    max_nodes=MAX_A_STAR_NODES,
                    bend_penalty_mm=bend_penalty_mm,
                    net_name=net_name,
                )
                if astar_calls_out is not None:
                    astar_calls_out.append(1)
                if astar_segs is not None and astar_segs:
                    # Rebuild polyline from segments for unified
                    # downstream handling (zero-length filtering,
                    # other-net obstacle bookkeeping). Segments are
                    # contiguous (output of astar_route).
                    polyline: list[tuple[float, float]] = [astar_segs[0].a]
                    for s in astar_segs:
                        polyline.append(s.b)
                    # Final defensive check: every vertex must land on
                    # the KiCad wire grid. Off-grid pins are filtered
                    # upstream by ``both_pins_on_grid``; this catches
                    # any subtle float drift from the snap/reconstruct
                    # path that would otherwise add
                    # ``endpoint_off_grid`` ERC violations.
                    all_on_grid = all(
                        abs(p[0] / _WIRE_GRID_MM
                            - round(p[0] / _WIRE_GRID_MM)) < 1e-4
                        and abs(p[1] / _WIRE_GRID_MM
                            - round(p[1] / _WIRE_GRID_MM)) < 1e-4
                        for p in polyline
                    )
                    if all_on_grid:
                        score, collides, n_cross = _score_variant(
                            polyline, obs, bend_penalty_mm,
                            soft_obstacles=soft,
                            other_net_segments=other_net_segs,
                        )
                        if not collides:
                            best = (score, False, n_cross, polyline)

            score, collides, n_cross_chosen, polyline = best

            if collides:
                # Phase 4c-keepout-tighten-7: drop the entire net from
                # drawn-trace emission and signal the caller to fall
                # back to per-pin labels. A wire that crosses bodies
                # or unrelated pins produces a wrong netlist (KiCad
                # T-junctions through the colliding pin/wire); a
                # label-stub at each endpoint is unambiguously correct
                # even though it's less visually elegant. Same-net
                # segments already emitted for prior edges are
                # discarded too (otherwise the partial wire would
                # silently merge with the labels).
                warnings.warn(
                    f"trace from {edge.a.ref}.{edge.a.pin_number} to "
                    f"{edge.b.ref}.{edge.b.pin_number} (net {net_name}) "
                    f"couldn't avoid hard obstacles; falling back to labels",
                    stacklevel=2,
                )
                if failed_nets_out is not None:
                    failed_nets_out.add(net_name)
                # Drop any segments already emitted for this net.
                segments = [s for s in segments if s.net_name != net_name]
                emitted_segments_by_net.pop(net_name, None)
                # Skip remaining edges for this net.
                break  # break the per-edge loop; outer for_net continues
            else:
                net_segs = emitted_segments_by_net.setdefault(net_name, [])
                # Phase 4d-trace-tighten-10: per-segment crossing flag.
                # When the chosen variant has any unavoidable crossings
                # with other-net segments, mark just the specific
                # segments that actually cross — not the whole
                # polyline — so the schema (Locked Decision #7)
                # accurately documents which segments are deliberate
                # crossings.
                mark_crossings = n_cross_chosen > 0
                for p1, p2 in zip(polyline[:-1], polyline[1:]):
                    # Phase 4d-trace-tighten-1: tightened from 1e-6 to
                    # DEGENERATE_EPS_MM (10 microns). A polyline whose
                    # segments collapse below 10 microns is a fragment
                    # that KiCad's ERC flags as wire_dangling; refuse
                    # to emit it regardless of which earlier stage
                    # produced it.
                    if (abs(p1[0] - p2[0]) + abs(p1[1] - p2[1])
                            < DEGENERATE_EPS_MM):
                        # Zero/near-zero length segment can sneak in
                        # when both pins coincide (Steiner point at
                        # pin position) or when a chooser's variant
                        # collapses on coincident endpoints. Skip.
                        continue
                    seg_is_crossing = False
                    if mark_crossings:
                        for other in other_net_segs:
                            if _perpendicular_crosses((p1, p2), other):
                                seg_is_crossing = True
                                break
                    segments.append(WireSegment(
                        a=p1, b=p2, net_name=net_name,
                        is_crossing=seg_is_crossing,
                    ))
                    # Phase 4c-keepout-tighten-6: register so subsequent
                    # edges' obstacle list includes this segment.
                    net_segs.append((p1, p2))

    return segments


__all__ = [
    "DEFAULT_BEND_PENALTY_MM",
    "DETOUR_CLEARANCE_MM",
    "WIRE_CROSSING_PENALTY_MM",
    "emit_wire_segments",
]
