"""Phase 4d-trace-tighten-2 — micro-A* fallback router.

Last-resort obstacle avoidance for the trace-line elbow chooser. When
all 5 baseline variants (straight, L×2, Z×2) AND all 4 U-shape detours
collide with hard obstacles, this module routes a path on a 1.27 mm
grid expanded to ``bbox_pad_mm`` beyond the two endpoints' bounding
box.

Decision #4 (locked): generator stays bounded. Hard caps on grid size
(``max_nodes`` per call) keep worst-case compute negligible on dense
boards while reliably finding a route past a couple of in-the-way
bodies — the practical case after baseline + U-detour exhaust.

The router is pure: input (endpoints + obstacles) → output (segment
list or None). Same input → same output across runs (heap is broken
by integer-grid tuple).
"""
from __future__ import annotations

import heapq
import math

from ..sch.geometry import segment_crosses_bbox as _segment_crosses_bbox
from .types import WireSegment

# KiCad's default schematic wire grid (50 mil = 1.27 mm). ERC's
# ``endpoint_off_grid`` check uses this reference, so emitting at
# this grid keeps A* output ERC-clean. Smaller would explode the
# node count without giving the router meaningful extra room.
A_STAR_GRID_MM = 1.27

# Search-region padding beyond the union bbox of the two endpoints.
# 20 mm = ~8 grid steps; enough to route around a SOIC body
# (12 mm wide) without exploding the search space.
A_STAR_BBOX_PAD_MM = 20.0

# Hard cap on expanded nodes. Above this, the router bails and the
# caller falls back to labels with the existing warning. 2000 grid
# nodes at 1.27 mm spacing covers a ~30×60 mm free-space corridor (or
# equivalent area when obstacles split it) — sized to find routes
# for the realistic short-to-medium pin-pin runs that escape the
# U-detour generator. Larger caps add compute cost AND can blow up
# downstream when an A* route consumes corridor real-estate that
# subsequent nets need; 2000 is the empirical sweet spot on the
# solar_charger benchmark.
MAX_A_STAR_NODES = 2000


def _snap_to_grid(
    x: float, y: float, origin: tuple[float, float], grid_mm: float,
) -> tuple[float, float]:
    """Snap a world coord to the nearest grid point relative to ``origin``."""
    ox, oy = origin
    return (
        ox + round((x - ox) / grid_mm) * grid_mm,
        oy + round((y - oy) / grid_mm) * grid_mm,
    )


def _point_in_bbox(
    p: tuple[float, float],
    bbox: tuple[float, float, float, float],
    margin: float = 0.01,
) -> bool:
    """Is ``p`` strictly inside ``bbox`` (with a small margin)?

    Margin matches ``segment_crosses_bbox`` in ``sch.geometry`` so a
    grid node on a bbox edge isn't flagged as blocked — endpoints
    on body edges (pin tips) need to remain reachable.
    """
    xmin, ymin, xmax, ymax = bbox
    return (
        xmin + margin < p[0] < xmax - margin
        and ymin + margin < p[1] < ymax - margin
    )


def _polyline_to_segments(
    polyline: list[tuple[float, float]], net_name: str,
) -> list[WireSegment]:
    """Convert a polyline into ``WireSegment``s, dropping near-zero hops.

    Uses a 0.01 mm threshold (~10 microns) rather than 1e-6, matching
    DEGENERATE_EPS_MM in mst_pair_solver. KiCad's ERC flags wire
    fragments below this as ``endpoint_off_grid`` / ``wire_dangling``,
    so we discard them at emission time.
    """
    out: list[WireSegment] = []
    for p1, p2 in zip(polyline[:-1], polyline[1:]):
        if abs(p1[0] - p2[0]) + abs(p1[1] - p2[1]) < 0.01:
            continue
        out.append(WireSegment(a=p1, b=p2, net_name=net_name))
    return out


def _compress_collinear(
    polyline: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    """Drop intermediate vertices when 3 consecutive points are colinear.

    A* produces vertex-per-grid-step polylines; collapsing colinear
    runs gives the minimal-bend polyline the elbow chooser expects.
    """
    if len(polyline) < 3:
        return list(polyline)
    out = [polyline[0]]
    for i in range(1, len(polyline) - 1):
        prev = out[-1]
        cur = polyline[i]
        nxt = polyline[i + 1]
        # Direction prev→cur and cur→nxt: drop cur if they're parallel.
        dx1, dy1 = cur[0] - prev[0], cur[1] - prev[1]
        dx2, dy2 = nxt[0] - cur[0], nxt[1] - cur[1]
        # Axis-aligned segments: parallel iff one axis is zero on both.
        if abs(dx1) < 1e-9 and abs(dx2) < 1e-9:
            continue  # both vertical → drop cur
        if abs(dy1) < 1e-9 and abs(dy2) < 1e-9:
            continue  # both horizontal → drop cur
        out.append(cur)
    out.append(polyline[-1])
    return out


def astar_route(
    a: tuple[float, float],
    b: tuple[float, float],
    body_bboxes: list[tuple[float, float, float, float]],
    *,
    grid_mm: float = A_STAR_GRID_MM,
    bbox_pad_mm: float = A_STAR_BBOX_PAD_MM,
    max_nodes: int = MAX_A_STAR_NODES,
    bend_penalty_mm: float = 0.05,
    net_name: str = "",
) -> list[WireSegment] | None:
    """Find a 4-connected grid route from ``a`` to ``b`` around obstacles.

    Returns a list of ``WireSegment`` on success, or ``None`` if no
    route exists within ``max_nodes`` expansions.

    Cost model:
      - Edge cost = ``grid_mm`` per step.
      - Bend cost = ``bend_penalty_mm`` each time the direction changes.
      - Heuristic = Manhattan distance to goal.

    Obstacles: any grid node interior to any ``body_bboxes`` is
    impassable. The start and goal nodes are exempt — endpoints can
    coincide with their own body bbox (they're pin tips on the
    perimeter of a body the caller already excluded, but the
    snap-to-grid step can land inside).
    """
    # Work in INTEGER grid indices (i, j) anchored on the KiCad
    # ABSOLUTE origin (0, 0) so intermediate wire vertices land on
    # KiCad's 50-mil schematic grid — that's the reference ERC's
    # ``endpoint_off_grid`` check uses. If pin ``a`` or ``b`` happens
    # to be at a sub-grid offset (some lib_symbols in solar_charger
    # have pins off the standard grid), the snapped start/goal are
    # the nearest absolute-grid cell; we then prepend / append the
    # raw pin coord at path-reconstruction time so the wire still
    # terminates exactly on the pin.
    origin = (0.0, 0.0)
    start_ij = (
        round(a[0] / grid_mm),
        round(a[1] / grid_mm),
    )
    goal_ij = (
        round(b[0] / grid_mm),
        round(b[1] / grid_mm),
    )

    def ij_to_world(ij: tuple[int, int]) -> tuple[float, float]:
        return (ij[0] * grid_mm, ij[1] * grid_mm)

    # Search region in integer grid units. Pad in mm → ceil to grid.
    pad_steps = int(math.ceil(bbox_pad_mm / grid_mm))
    imin = min(start_ij[0], goal_ij[0]) - pad_steps
    imax = max(start_ij[0], goal_ij[0]) + pad_steps
    jmin = min(start_ij[1], goal_ij[1]) - pad_steps
    jmax = max(start_ij[1], goal_ij[1]) + pad_steps

    def in_region(ij: tuple[int, int]) -> bool:
        return imin <= ij[0] <= imax and jmin <= ij[1] <= jmax

    def blocked(ij: tuple[int, int]) -> bool:
        # Endpoints exempt — pin tips can sit on body edges.
        if ij == start_ij or ij == goal_ij:
            return False
        p = ij_to_world(ij)
        for bb in body_bboxes:
            if _point_in_bbox(p, bb):
                return True
        return False

    def segment_blocked(
        a_ij: tuple[int, int], b_ij: tuple[int, int],
    ) -> bool:
        """Test the 1-grid-step segment between two adjacent nodes
        against the obstacle set using the SAME segment-crossing
        check ``_score_variant`` uses downstream. Pin-tip bboxes
        narrower than the 1.27 mm grid step can slip between
        node-only checks; this catches them so the A* output
        isn't rejected by the post-routing collision re-score.
        """
        pa = ij_to_world(a_ij)
        pb = ij_to_world(b_ij)
        for bb in body_bboxes:
            if _segment_crosses_bbox(pa, pb, bb):
                return True
        return False

    if blocked(goal_ij):
        return None

    # Priority queue: (f_score, counter, point, came_from_dir).
    # came_from_dir is the (dx, dy) of the step that arrived at this
    # point — used only for the *path-cost* bend penalty, NOT for
    # state-uniqueness. Keeping state == point (without direction)
    # caps the open set at one entry per grid cell, which keeps
    # search bounded under MAX_A_STAR_NODES on dense boards.
    # Trade-off: ignoring direction in the closed-set check means
    # A* can occasionally pick a non-minimum-bend path for two
    # near-equal cost alternatives. For schematic wires that's
    # acceptable — the cleanup_segments pass collapses co-linear
    # runs downstream anyway.
    counter = 0
    open_heap: list[tuple[float, int, tuple[int, int], tuple[int, int]]] = []
    g_scores: dict[tuple[int, int], float] = {}
    came_from: dict[tuple[int, int], tuple[int, int]] = {}

    start_dir = (0, 0)
    g_scores[start_ij] = 0.0
    h = (abs(goal_ij[0] - start_ij[0]) + abs(goal_ij[1] - start_ij[1])) * grid_mm
    heapq.heappush(open_heap, (h, counter, start_ij, start_dir))

    steps_ij = [(1, 0), (-1, 0), (0, 1), (0, -1)]
    expanded = 0

    while open_heap:
        f, _c, current, cur_dir = heapq.heappop(open_heap)
        # Skip stale heap entries — when a cheaper path to ``current``
        # was found after this entry was pushed, this entry's f-score
        # corresponds to the older (higher) g. Standard A* lazy-
        # deletion pattern; keeps the expanded counter accurate.
        g_cur = g_scores[current]
        h_cur = (
            (abs(goal_ij[0] - current[0]) + abs(goal_ij[1] - current[1]))
            * grid_mm
        )
        if f > g_cur + h_cur + 1e-9:
            continue
        if current == goal_ij:
            # Reconstruct polyline (in float world coords).
            path_ij: list[tuple[int, int]] = [current]
            s = current
            while s in came_from:
                s = came_from[s]
                path_ij.append(s)
            path_ij.reverse()
            path: list[tuple[float, float]] = [
                ij_to_world(ij) for ij in path_ij
            ]
            # If snapped goal differs from raw ``b``, append the raw
            # endpoint so the final wire lands exactly on the pin.
            if (abs(path[-1][0] - b[0]) + abs(path[-1][1] - b[1])
                    > 1e-6):
                path.append((b[0], b[1]))
            # Same for start vs ``a``.
            if (abs(path[0][0] - a[0]) + abs(path[0][1] - a[1])
                    > 1e-6):
                path.insert(0, (a[0], a[1]))
            compressed = _compress_collinear(path)
            return _polyline_to_segments(compressed, net_name)

        expanded += 1
        if expanded > max_nodes:
            return None

        for (di, dj) in steps_ij:
            nxt = (current[0] + di, current[1] + dj)
            if not in_region(nxt):
                continue
            if blocked(nxt):
                continue
            if segment_blocked(current, nxt):
                # Step crosses a body bbox interior. Even endpoint-
                # adjacent steps must respect this — the caller's
                # ``_trim_body_for_pin`` half-bbox already pre-permits
                # the outward direction by excluding the half of the
                # body BEHIND the pin tip; remaining bbox interior
                # is the body the wire must steer around.
                continue
            step_dir = (di, dj)
            bend = (
                0.0 if cur_dir == (0, 0) or cur_dir == step_dir
                else bend_penalty_mm
            )
            tentative_g = g_cur + grid_mm + bend
            if tentative_g < g_scores.get(nxt, math.inf):
                g_scores[nxt] = tentative_g
                came_from[nxt] = current
                h_nxt = (
                    (abs(goal_ij[0] - nxt[0]) + abs(goal_ij[1] - nxt[1]))
                    * grid_mm
                )
                f_nxt = tentative_g + h_nxt
                counter += 1
                heapq.heappush(open_heap, (f_nxt, counter, nxt, step_dir))

    return None


__all__ = [
    "A_STAR_BBOX_PAD_MM",
    "A_STAR_GRID_MM",
    "MAX_A_STAR_NODES",
    "astar_route",
]
