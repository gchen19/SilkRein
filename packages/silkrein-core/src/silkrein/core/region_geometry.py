"""Plane geometry for rectangle queries (#249): what reaches into ``(x, y, w, h)``.

Pure functions on mm tuples; :mod:`silkrein.core.queries` feeds them kipy items.
A point on the rectangle's edge counts as inside.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from itertools import pairwise

Point = tuple[float, float]
Rect = tuple[float, float, float, float]

#: How far a flattened arc may lie from the true one.
ARC_SAGITTA_MM = 0.002
#: kipy speaks whole nanometres; below this a distance is zero.
_EPS_MM = 1e-7


def point_in_rect(p: Point, rect: Rect) -> bool:
    x, y, w, h = rect
    return x <= p[0] <= x + w and y <= p[1] <= y + h


def segment_hits_rect(a: Point, b: Point, rect: Rect) -> bool:
    """Liang-Barsky: some part of the segment ``a``-``b`` lies in ``rect``."""
    x, y, w, h = rect
    dx, dy = b[0] - a[0], b[1] - a[1]
    lo, hi = 0.0, 1.0
    for p, q in ((-dx, a[0] - x), (dx, x + w - a[0]),
                 (-dy, a[1] - y), (dy, y + h - a[1])):
        if p == 0.0:
            if q < 0.0:
                return False
            continue
        t = q / p
        if p < 0.0:
            lo = max(lo, t)
        else:
            hi = min(hi, t)
        if lo > hi:
            return False
    return True


def point_segment_distance(p: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0.0 else max(
        0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _corners(rect: Rect) -> list[Point]:
    x, y, w, h = rect
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def point_rect_distance(p: Point, rect: Rect) -> float:
    x, y, w, h = rect
    return math.hypot(max(x - p[0], 0.0, p[0] - x - w), max(y - p[1], 0.0, p[1] - y - h))


def stroke_touches_rect(path: Sequence[Point], width: float, rect: Rect) -> bool:
    """Copper of ``width`` drawn along ``path`` (round ends) reaches ``rect``."""
    reach = width / 2.0 + _EPS_MM
    x, y, w, h = rect
    near = (x - reach, y - reach, w + 2 * reach, h + 2 * reach)
    for a, b in pairwise(path):
        if not segment_hits_rect(a, b, near):
            continue
        if segment_hits_rect(a, b, rect):
            return True
        # Two disjoint convex shapes are closest at a vertex of one of them.
        if min(point_rect_distance(a, rect), point_rect_distance(b, rect),
               *(point_segment_distance(c, a, b) for c in _corners(rect))) <= reach:
            return True
    return False


def arc_points(start: Point, mid: Point, end: Point) -> list[Point]:
    """The arc from ``start`` through ``mid`` to ``end`` as a polyline that
    stays within :data:`ARC_SAGITTA_MM` of it."""
    (ax, ay), (bx, by), (cx, cy) = start, mid, end
    if start == end and mid != start:              # a full circle
        ox, oy = (ax + bx) / 2, (ay + by) / 2
        sweep = math.tau
    else:
        d = 2 * ((bx - ax) * (cy - ay) - (by - ay) * (cx - ax))
        if abs(d) < 1e-12:                         # collinear: a straight track
            return [start, mid, end]
        b2 = (bx - ax) ** 2 + (by - ay) ** 2
        c2 = (cx - ax) ** 2 + (cy - ay) ** 2
        ox = ax + ((cy - ay) * b2 - (by - ay) * c2) / d
        oy = ay + ((bx - ax) * c2 - (cx - ax) * b2) / d
        a0 = math.atan2(ay - oy, ax - ox)
        to_mid = (math.atan2(by - oy, bx - ox) - a0) % math.tau
        sweep = (math.atan2(cy - oy, cx - ox) - a0) % math.tau
        if to_mid > sweep:                         # the other way round
            sweep -= math.tau
    radius = math.hypot(ax - ox, ay - oy)
    first = math.atan2(ay - oy, ax - ox)
    step = 2 * math.acos(max(0.0, 1 - ARC_SAGITTA_MM / radius))
    n = max(2, math.ceil(abs(sweep) / step))
    return [start, *((ox + radius * math.cos(first + sweep * i / n),
                      oy + radius * math.sin(first + sweep * i / n))
                     for i in range(1, n)), end]


def _edges(ring: Sequence[Point]) -> Iterable[tuple[Point, Point]]:
    return zip(ring, [*ring[1:], ring[0]], strict=True)


def polygon_hits_rect(rings: Sequence[Sequence[Point]], rect: Rect) -> bool:
    """The polygon ``rings`` (outline, then holes) overlaps ``rect``.

    A rectangle lying wholly in a hole does not overlap."""
    rings = [r for r in rings if len(r) >= 3]
    if not rings:
        return False
    xs, ys = [p[0] for p in rings[0]], [p[1] for p in rings[0]]
    x, y, w, h = rect
    if min(xs) > x + w or max(xs) < x or min(ys) > y + h or max(ys) < y:
        return False
    if any(segment_hits_rect(a, b, rect) for ring in rings for a, b in _edges(ring)):
        return True
    # No edge reaches the rectangle, so it is all inside or all outside.
    crossings = sum((a[1] > y) != (b[1] > y)
                    and x < (b[0] - a[0]) * (y - a[1]) / (b[1] - a[1]) + a[0]
                    for ring in rings for a, b in _edges(ring))
    return crossings % 2 == 1


__all__ = ["ARC_SAGITTA_MM", "arc_points", "point_in_rect", "point_rect_distance",
           "point_segment_distance",
           "polygon_hits_rect", "segment_hits_rect", "stroke_touches_rect"]
