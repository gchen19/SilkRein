"""A custom pad's copper as convex pieces, for the pad-on-pad test (#192).

:mod:`.pad_clash` judges two pads by a signed gap: the board between them when
they are apart, minus a penetration depth when they share copper. Its pads are
oriented boxes grown by a radius. A ``custom`` pad's land is its anchor plus
its primitives (:func:`silkrein.parts.authoring.pcb.custom_pad.copper_shapes`)
— a comb polygon is not a box, and its bounding box would refuse a neighbour
that sits in a notch of the comb.

Here every shape is a CONVEX piece grown by a radius, ``(pts, r)``:

* a filled circle — one point grown by its radius;
* a capsule (a stroked line or outline) — its two ends grown by half its width;
* a filled polygon — the triangles of its ear-clipping, radius 0 (a polygon
  the ear clipper cannot split is its convex hull, which can only over-report);
* a box from :mod:`.pad_clash` — its four corners grown by its radius.

The gap between two pieces is exact when they are apart (segment-to-segment
distances, or 0 when one holds the other). When they overlap it is minus the
separating-axis depth over the edge normals of both, which for two convex
pieces is the shallowest translation that parts them. The gap between two
pads is the smallest gap over their piece pairs: exact when they are apart,
and negative exactly when some piece of one overlaps some piece of the other.
"""
from __future__ import annotations

import functools
import math
from dataclasses import dataclass

__all__ = ["Pieces", "box_pieces", "pieces_from_shapes", "pieces_gap", "triangulate"]

_AREA_EPS = 1e-12


@dataclass(frozen=True)
class Pieces:
    """A pad's copper as convex ``(pts, r)`` pieces in board mm, with each
    piece's grown bounding box (for pruning) and the union's."""
    items: tuple[tuple[tuple[tuple[float, float], ...], float], ...]
    boxes: tuple[tuple[float, float, float, float], ...]
    box: tuple[float, float, float, float]


def _signed_area(pts) -> float:
    return 0.5 * sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1)
                     in zip(pts, pts[1:] + pts[:1], strict=True))


def _cross(o, a, b) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _hull(pts) -> list:
    """Convex hull, counter-clockwise (monotone chain)."""
    p = sorted(set(pts))
    if len(p) <= 2:
        return p
    lo: list = []
    for q in p:
        while len(lo) >= 2 and _cross(lo[-2], lo[-1], q) <= 0:
            lo.pop()
        lo.append(q)
    hi: list = []
    for q in reversed(p):
        while len(hi) >= 2 and _cross(hi[-2], hi[-1], q) <= 0:
            hi.pop()
        hi.append(q)
    return lo[:-1] + hi[:-1]


def _in_triangle(p, a, b, c) -> bool:
    return _cross(a, b, p) >= 0 and _cross(b, c, p) >= 0 and _cross(c, a, p) >= 0


def triangulate(pts) -> list[tuple]:
    """A simple polygon as triangles (ear clipping). Repeated and collinear
    vertices are dropped first; a polygon with no ear left (self-touching, or
    self-intersecting) gives its convex hull as the last piece, a bound that
    can only over-report a clash."""
    poly = []
    for raw in pts:
        q = (float(raw[0]), float(raw[1]))
        if not poly or math.dist(poly[-1], q) > 1e-9:
            poly.append(q)
    if len(poly) > 1 and math.dist(poly[0], poly[-1]) <= 1e-9:
        poly.pop()
    if _signed_area(poly) < 0:
        poly.reverse()
    out: list[tuple] = []
    while len(poly) > 3:
        n = len(poly)
        for i in range(n):
            a, b, c = poly[i - 1], poly[i], poly[(i + 1) % n]
            turn = _cross(a, b, c)
            if abs(turn) <= _AREA_EPS:          # collinear: b adds nothing
                poly.pop(i)
                break
            if turn < 0:
                continue                        # reflex corner
            if any(_in_triangle(q, a, b, c) for q in poly
                   if q not in (a, b, c)):
                continue
            out.append((a, b, c))
            poly.pop(i)
            break
        else:
            out.append(tuple(_hull(poly)))
            return out
    if len(poly) == 3 and abs(_signed_area(poly)) > _AREA_EPS:
        out.append(tuple(poly))
    return out


@functools.lru_cache(maxsize=1024)
def _local_triangles(pts: tuple) -> tuple:
    """:func:`triangulate` of a footprint-local polygon, once: the placer only
    moves and turns it, which keeps every triangle a triangle."""
    return tuple(triangulate(pts))


def _box_of(pts, r) -> tuple[float, float, float, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r)


def _make(items) -> Pieces:
    items = tuple((tuple(p), float(r)) for p, r in items if p)
    boxes = tuple(_box_of(p, r) for p, r in items)
    box = (min(b[0] for b in boxes), min(b[1] for b in boxes),
           max(b[2] for b in boxes), max(b[3] for b in boxes))
    return Pieces(items, boxes, box)


def pieces_from_shapes(shapes, place) -> Pieces:
    """:class:`Pieces` of ``((op, args), ...)`` shapes (:func:`custom_pad.copper_shapes`),
    each point mapped to the board by ``place(x, y)``."""
    items = []
    for op, args in shapes:
        if op == "circle":
            cx, cy, r = args
            items.append(((place(cx, cy),), r))
        elif op == "capsule":
            a, b, width = args
            items.append(((place(*a), place(*b)), width / 2.0))
        else:
            items.extend((tuple(place(*q) for q in tri), 0.0)
                         for tri in _local_triangles(tuple(map(tuple, args[0]))))
    return _make(items)


def box_pieces(corners, r) -> Pieces:
    """A :mod:`.pad_clash` box (its four corners, grown by ``r``) as one piece. The
    core of a round pad is one point and an oval's two: taken for a polygon, a
    point would hold every other (#1194)."""
    kept: list = []
    for c in corners:
        if all(math.dist(c, k) > 1e-9 for k in kept):
            kept.append(c)
    return _make([(tuple(kept), r)])


def _point_segment(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    l2 = dx * dx + dy * dy
    t = 0.0 if l2 <= 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / l2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _segments_cross(a, b, c, d) -> bool:
    d1, d2 = _cross(c, d, a), _cross(c, d, b)
    d3, d4 = _cross(a, b, c), _cross(a, b, d)
    return ((d1 > 0) != (d2 > 0) and d1 != 0 and d2 != 0
            and (d3 > 0) != (d4 > 0) and d3 != 0 and d4 != 0)


def _edges(pts) -> list[tuple]:
    if len(pts) == 1:
        return [(pts[0], pts[0])]
    if len(pts) == 2:
        return [(pts[0], pts[1])]
    return list(zip(pts, pts[1:] + pts[:1], strict=True))


def _contains(poly, p) -> bool:
    """``p`` inside or on convex ``poly`` (3+ points, either winding)."""
    if len(poly) < 3:
        return False
    signs = [_cross(a, b, p) for a, b in zip(poly, poly[1:] + poly[:1], strict=True)]
    return all(s >= -_AREA_EPS for s in signs) or all(s <= _AREA_EPS for s in signs)


def _core_distance(pa, pb) -> float:
    """Distance between two convex cores (point, segment or polygon); 0 when
    they touch or overlap."""
    if any(_contains(pb, p) for p in pa) or any(_contains(pa, p) for p in pb):
        return 0.0
    best = math.inf
    for a0, a1 in _edges(pa):
        for b0, b1 in _edges(pb):
            if _segments_cross(a0, a1, b0, b1):
                return 0.0
            best = min(best, _point_segment(a0, b0, b1), _point_segment(a1, b0, b1),
                       _point_segment(b0, a0, a1), _point_segment(b1, a0, a1))
    return best


def _depth(pa, pb) -> float:
    """Separating-axis overlap of two convex cores that touch: the smallest
    overlap of their projections over the edge normals of both."""
    depth = math.inf
    for pts in (pa, pb):
        if len(pts) < 2:
            continue
        for a, b in _edges(pts):
            nx, ny = a[1] - b[1], b[0] - a[0]
            norm = math.hypot(nx, ny)
            if norm <= 0.0:
                continue
            nx, ny = nx / norm, ny / norm
            sa = [x * nx + y * ny for x, y in pa]
            sb = [x * nx + y * ny for x, y in pb]
            depth = min(depth, max(sa) - min(sb), max(sb) - min(sa))
    return 0.0 if depth == math.inf else max(depth, 0.0)


def _box_gap(a, b) -> float:
    return math.hypot(max(a[0] - b[2], b[0] - a[2], 0.0), max(a[1] - b[3], b[1] - a[3], 0.0))


def pieces_gap(a: Pieces, b: Pieces) -> float:
    """Board between two pads of :class:`Pieces` (mm); negative when they
    share copper (see the module doc)."""
    best = math.inf
    for (pa, ra), ba in zip(a.items, a.boxes, strict=True):
        for (pb, rb), bb in zip(b.items, b.boxes, strict=True):
            bound = _box_gap(ba, bb)    # the grown boxes: never more than the gap
            if bound > 0.0 and bound >= best:
                continue
            d = _core_distance(pa, pb)
            gap = d - ra - rb if d > 0.0 else -_depth(pa, pb) - ra - rb
            best = min(best, gap)
    return best
