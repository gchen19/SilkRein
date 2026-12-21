"""A pad's copper as polygons: the area, perimeter and largest disc of their
union (#311).

:class:`~silkroute.core.pad_copper.PadCopper` reads a ``custom`` pad as its
anchor ∪ each primitive and answers "how far is this point from the copper".
Some readers need more than a distance or a box:

* a stencil's IPC-7525B area ratio is the aperture's AREA over its wall
  (PERIMETER × foil), and a comb pad's notches are wall too;
* a probe lands on the largest DISC inside the copper, not on its box;
* an EM model draws the copper itself.

This module turns a :class:`PadCopper` into closed polygons
(:func:`copper_polygons`; a circle or a stroke's round end is polygonised with
chord error ``max_err``, inside the curve) and reads their union without
building it: :func:`union_boundary` keeps the part of each polygon's edge that
no other polygon covers, oriented so the copper is on its left. The union's
area is the shoelace sum over those pieces (holes come out negative by
themselves) and its perimeter their length — exact for the polygons, which sit
within ``max_err`` of the curves they stand for. :func:`grown` is the union
grown by a margin (each polygon plus a stadium round each edge: the Minkowski
sum with a disc), the way a mask or paste margin opens a pad, and
:func:`eroded` the union shrunk by one (#384): what is left once every point
within the margin of the union's boundary is taken away, as the boundary of
that region. Its convex corners stay sharp and its concave ones turn to arcs
of the margin's radius, as KiCad 10 plots a custom pad's negative paste or
mask margin. A region given by its boundary is read with
:func:`edges_area_perimeter`, :func:`inside_boundary`,
:func:`inscribed_disc_of` and :func:`boundary_rings`.

No polygon library: the pieces are cut where an edge crosses another polygon,
and a piece is kept when the point just outside its midpoint is in no polygon.
Two polygons that share an edge from the same side keep it once (the lower
index), and from opposite sides not at all.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import pairwise

import numpy as np

from .copper_raster import Point, circle_points
from .pad_copper import PadCopper

__all__ = ["MAX_ERR_MM", "Edge", "boundary_rings", "copper_polygons", "edges_area_perimeter",
           "eroded", "grown", "inscribed_disc", "inscribed_disc_of", "inside",
           "inside_boundary", "union_area_perimeter", "union_boundary"]

Edge = tuple[Point, Point]

#: Chord error of a polygonised curve, mm.
MAX_ERR_MM = 0.0005
#: How far off an edge the outside / inside probes sit, mm.
_PROBE_MM = 1e-6
_TINY = 1e-12


def _signed_area(pts: Sequence[Point]) -> float:
    acc = 0.0
    for (xa, ya), (xb, yb) in zip(pts, [*pts[1:], pts[0]], strict=True):
        acc += xa * yb - xb * ya
    return acc / 2.0


def _positive(pts: Sequence[Point]) -> list[Point] | None:
    """``pts`` turned to positive signed area; ``None`` when degenerate."""
    pts = list(pts)
    if len(pts) > 1 and math.dist(pts[0], pts[-1]) < _TINY:
        pts.pop()
    if len(pts) < 3:
        return None
    a = _signed_area(pts)
    if abs(a) < _TINY:
        return None
    return pts if a > 0 else pts[::-1]


def _stadium(a: Point, b: Point, r: float, max_err: float) -> list[Point]:
    """The polygon of a capsule: segment ``a → b`` grown by ``r``."""
    length = math.dist(a, b)
    if length < _TINY:
        return circle_points(a[0], a[1], r, max_err)
    base = math.atan2(b[1] - a[1], b[0] - a[0])
    step = 2.0 * math.acos(max(0.0, 1.0 - max_err / r)) if r > max_err else math.pi / 2
    n = max(2, math.ceil(math.pi / max(step, 1e-3)))
    pts = [(b[0] + r * math.cos(base - math.pi / 2 + math.pi * k / n),
            b[1] + r * math.sin(base - math.pi / 2 + math.pi * k / n)) for k in range(n + 1)]
    pts += [(a[0] + r * math.cos(base + math.pi / 2 + math.pi * k / n),
             a[1] + r * math.sin(base + math.pi / 2 + math.pi * k / n)) for k in range(n + 1)]
    return pts


def _shape_polygon(shape, max_err: float) -> list[Point]:
    if shape.op == "circle":
        cx, cy, r = shape.args
        return circle_points(cx, cy, r, max_err)
    if shape.op == "capsule":
        a, b, width = shape.args
        return _stadium(a, b, width / 2.0, max_err)
    return list(shape.args[0])


def copper_polygons(cu: PadCopper, max_err: float = MAX_ERR_MM) -> list[list[Point]]:
    """The pad's copper as closed polygons in board mm, each of positive
    signed area: a trapezoid's outline, a ``custom`` pad's anchor (rectangle,
    or circle for ``(anchor circle)``) and every primitive, else the
    ``(size …)`` rectangle. Their union is the copper."""
    if cu.outline:
        raw = [list(cu.outline)]
    elif not cu.is_custom:
        raw = [cu.rect.corners()]
    else:
        r = cu.rect
        raw = [circle_points(r.cx, r.cy, r.w / 2.0, max_err) if cu.anchor_circle
               else r.corners()]
        raw += [_shape_polygon(s, max_err) for s in cu.primitives]
    return [p for p in (_positive(q) for q in raw) if p is not None]


def grown(polys: Sequence[Sequence[Point]], margin: float,
          max_err: float = MAX_ERR_MM) -> list[list[Point]]:
    """Polygons whose union is the union of ``polys`` grown by ``margin`` ≥ 0
    (each polygon, and a stadium of radius ``margin`` round each of its
    edges)."""
    out = [list(p) for p in polys]
    if margin <= 0:
        return out
    for p in polys:
        for a, b in zip(p, [*p[1:], p[0]], strict=True):
            q = _positive(_stadium(a, b, margin, max_err))
            if q is not None:
                out.append(q)
    return out


def _box(pts: Sequence[Point]) -> tuple[float, float, float, float]:
    xs = [x for x, _ in pts]
    ys = [y for _, y in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a, b, grow: float = _PROBE_MM) -> bool:
    return not (a[2] + grow < b[0] or b[2] + grow < a[0]
                or a[3] + grow < b[1] or b[3] + grow < a[1])


def _in_poly(pts: Sequence[Point], x: float, y: float) -> bool:
    hit = False
    for (x0, y0), (x1, y1) in zip(pts, [*pts[1:], pts[0]], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def inside(polys: Sequence[Sequence[Point]], x: float, y: float) -> bool:
    """Is ``(x, y)`` inside any of ``polys``?"""
    return any(_in_poly(p, x, y) for p in polys)


def _cuts(a: Point, b: Point, c: Point, d: Point) -> list[float]:
    """Parameters along ``a → b`` where segment ``c → d`` meets it."""
    rx, ry = b[0] - a[0], b[1] - a[1]
    sx, sy = d[0] - c[0], d[1] - c[1]
    den = rx * sy - ry * sx
    qx, qy = c[0] - a[0], c[1] - a[1]
    span = rx * rx + ry * ry
    if abs(den) <= _TINY * max(span, 1.0):
        if abs(qx * ry - qy * rx) > _TINY * max(span, 1.0):
            return []                               # parallel, apart
        out = []
        for px, py in (c, d):                       # collinear: the overlap's ends
            t = ((px - a[0]) * rx + (py - a[1]) * ry) / span
            if 0.0 < t < 1.0:
                out.append(t)
        return out
    t = (qx * sy - qy * sx) / den
    u = (qx * ry - qy * rx) / den
    if -_TINY <= u <= 1.0 + _TINY and 0.0 < t < 1.0:
        return [t]
    return []


def union_boundary(polys: Sequence[Sequence[Point]]) -> list[tuple[Point, Point]]:
    """The boundary of the union of ``polys`` (each of positive signed area)
    as directed segments, copper on the left of each."""
    boxes = [_box(p) for p in polys]
    out: list[tuple[Point, Point]] = []
    for i, poly in enumerate(polys):
        for a, b in zip(poly, [*poly[1:], poly[0]], strict=True):
            length = math.dist(a, b)
            if length < _TINY:
                continue
            ebox = _box((a, b))
            others = [j for j in range(len(polys)) if j != i and _overlap(boxes[j], ebox)]
            ts = {0.0, 1.0}
            for j in others:
                pj = polys[j]
                for c, d in zip(pj, [*pj[1:], pj[0]], strict=True):
                    ts.update(_cuts(a, b, c, d))
            nx, ny = (b[1] - a[1]) / length, -(b[0] - a[0]) / length   # outward
            cuts = sorted(ts)
            for t0, t1 in pairwise(cuts):
                if (t1 - t0) * length < _TINY:
                    continue
                tm = (t0 + t1) / 2.0
                mx, my = a[0] + tm * (b[0] - a[0]), a[1] + tm * (b[1] - a[1])
                ox, oy = mx + _PROBE_MM * nx, my + _PROBE_MM * ny
                if any(_in_poly(polys[j], ox, oy) for j in others):
                    continue                        # covered: inside the union
                ix, iy = mx - _PROBE_MM * nx, my - _PROBE_MM * ny
                if any(_in_poly(polys[j], ix, iy) for j in others if j < i):
                    continue                        # the same edge, kept by j
                out.append(((a[0] + t0 * (b[0] - a[0]), a[1] + t0 * (b[1] - a[1])),
                            (a[0] + t1 * (b[0] - a[0]), a[1] + t1 * (b[1] - a[1]))))
    return out


def union_area_perimeter(polys: Sequence[Sequence[Point]]) -> tuple[float, float]:
    """``(area mm², perimeter mm)`` of the union of ``polys``."""
    return edges_area_perimeter(union_boundary(polys))


def edges_area_perimeter(edges: Sequence[Edge]) -> tuple[float, float]:
    """``(area mm², perimeter mm)`` of the region whose boundary is ``edges``
    (directed, region on the left; holes come out negative by themselves)."""
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in edges) / 2.0
    return area, sum(math.dist(a, b) for a, b in edges)


def inside_boundary(edges: Sequence[Edge], x: float, y: float) -> bool:
    """Is ``(x, y)`` inside the region whose boundary is ``edges``? (A ray's
    crossings, so the edges need not be chained and a hole is a hole.)"""
    hit = False
    for (x0, y0), (x1, y1) in edges:
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def _key(p: Point) -> tuple[int, int]:
    return (round(p[0] * 1e7), round(p[1] * 1e7))


def boundary_rings(edges: Sequence[Edge]) -> list[list[Point]]:
    """``edges`` chained end to start into closed rings: an outline has
    positive signed area, a hole negative. A chain that does not close up is
    dropped."""
    starts: dict[tuple[int, int], list[int]] = {}
    for i, (a, _b) in enumerate(edges):
        starts.setdefault(_key(a), []).append(i)
    used = [False] * len(edges)
    rings: list[list[Point]] = []
    for i in range(len(edges)):
        if used[i]:
            continue
        ring: list[Point] = []
        j: int | None = i
        last = i
        while j is not None:
            used[j] = True
            ring.append(edges[j][0])
            last = j
            j = next((k for k in starts.get(_key(edges[j][1]), ()) if not used[k]), None)
        if len(ring) >= 3 and _key(edges[last][1]) == _key(edges[i][0]):
            rings.append(ring)
    return rings


def _cutters(edges: Sequence[Edge], r: float, max_err: float) -> list[list[Point]]:
    """Polygons whose union holds every point of the region within ``r`` of
    its boundary ``edges``: a rectangle on the region's side of each edge, and
    a disc at each vertex where the boundary turns away from the region (a
    convex corner needs none — a point inside next to it is beside an edge).
    A vertex whose next edge is not found gets a disc too."""
    out: list[list[Point]] = []
    starts: dict[tuple[int, int], Edge] = {}
    for e in edges:
        starts.setdefault(_key(e[0]), e)
    for a, b in edges:
        length = math.dist(a, b)
        if length < _TINY:
            continue
        nx, ny = -(b[1] - a[1]) / length * r, (b[0] - a[0]) / length * r   # inward
        out.append([a, b, (b[0] + nx, b[1] + ny), (a[0] + nx, a[1] + ny)])
        nxt = starts.get(_key(b))
        turn = (-1.0 if nxt is None else
                (b[0] - a[0]) * (nxt[1][1] - nxt[0][1]) - (b[1] - a[1]) * (nxt[1][0] - nxt[0][0]))
        if turn < -_TINY:                                  # a concave corner
            out.append(circle_points(b[0], b[1], r, max_err))
    return out


def eroded(polys: Sequence[Sequence[Point]], margin: float,
           keep: Sequence[Sequence[Point]] = (),
           max_err: float = MAX_ERR_MM) -> list[Edge]:
    """The boundary (directed, region on the left) of the union of ``polys``
    shrunk by ``margin`` > 0 — every point farther than ``margin`` from the
    union's boundary — together with the polygons ``keep``. Empty when nothing
    is left. ``polys`` and ``keep`` have positive signed area.

    The region is the union less a cutter round each boundary edge
    (:func:`_cutters`); its boundary is the pieces of the cutters' and
    ``keep``'s edges, cut where they cross any edge, that have the region on
    exactly one side."""
    if margin <= 0:
        return union_boundary(polys)
    cut = _cutters(union_boundary(polys), margin, max_err)
    keep = [q for q in (_positive(k) for k in keep) if q is not None]
    cands = [q for q in (_positive(c) for c in cut) if q is not None] + keep
    cboxes = [_box(c) for c in cands]
    pboxes = [_box(p) for p in polys]
    ncut = len(cands) - len(keep)

    def member(x: float, y: float) -> bool:
        if any(_in_poly(k, x, y) for k in keep):
            return True
        pt = (x, y, x, y)
        if not any(_overlap(b, pt) and _in_poly(p, x, y) for b, p in zip(pboxes, polys,
                                                                       strict=True)):
            return False
        return not any(_overlap(cboxes[j], pt) and _in_poly(cands[j], x, y)
                       for j in range(ncut))

    out: list[Edge] = []
    seen: set[tuple] = set()
    for i, poly in enumerate(cands):
        for a, b in zip(poly, [*poly[1:], poly[0]], strict=True):
            length = math.dist(a, b)
            if length < _TINY:
                continue
            ebox = _box((a, b))
            ts = {0.0, 1.0}
            for j, other in enumerate(cands):
                if j != i and _overlap(cboxes[j], ebox):
                    for c, d in zip(other, [*other[1:], other[0]], strict=True):
                        ts.update(_cuts(a, b, c, d))
            for bj, other in zip(pboxes, polys, strict=True):
                if _overlap(bj, ebox):
                    for c, d in zip(other, [*other[1:], other[0]], strict=True):
                        ts.update(_cuts(a, b, c, d))
            nx, ny = -(b[1] - a[1]) / length, (b[0] - a[0]) / length     # left
            for t0, t1 in pairwise(sorted(ts)):
                if (t1 - t0) * length < _TINY:
                    continue
                tm = (t0 + t1) / 2.0
                mx, my = a[0] + tm * (b[0] - a[0]), a[1] + tm * (b[1] - a[1])
                left = member(mx + _PROBE_MM * nx, my + _PROBE_MM * ny)
                if left == member(mx - _PROBE_MM * nx, my - _PROBE_MM * ny):
                    continue
                p0 = (a[0] + t0 * (b[0] - a[0]), a[1] + t0 * (b[1] - a[1]))
                p1 = (a[0] + t1 * (b[0] - a[0]), a[1] + t1 * (b[1] - a[1]))
                seg = (p0, p1) if left else (p1, p0)
                key = (_key(seg[0]), _key(seg[1]))
                if key not in seen:
                    seen.add(key)
                    out.append(seg)
    return out


def _depths(pts: np.ndarray, seg_a: np.ndarray, seg_b: np.ndarray) -> np.ndarray:
    """Distance from each point to the boundary ``seg_a → seg_b``; -1 outside
    the region it bounds (a ray's crossings of the boundary)."""
    d = seg_b - seg_a
    span = np.maximum((d * d).sum(axis=1), _TINY)
    rel = pts[:, None, :] - seg_a[None, :, :]
    t = np.clip((rel * d[None, :, :]).sum(axis=2) / span[None, :], 0.0, 1.0)
    near = rel - t[:, :, None] * d[None, :, :]
    dist = np.sqrt((near * near).sum(axis=2)).min(axis=1)
    x0, y0 = seg_a[:, 0][None, :], seg_a[:, 1][None, :]
    x1, y1 = seg_b[:, 0][None, :], seg_b[:, 1][None, :]
    x, y = pts[:, 0][:, None], pts[:, 1][:, None]
    cross = (y0 > y) != (y1 > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        xint = x0 + (y - y0) * (x1 - x0) / (y1 - y0)
    hit = (np.count_nonzero(cross & (x < xint), axis=1) % 2).astype(bool)
    return np.where(hit, dist, -1.0)


def inscribed_disc(polys: Sequence[Sequence[Point]], *, grid: int = 48,
                   tol_mm: float = 1e-5) -> tuple[float, float, float]:
    """``(x, y, r)``: the largest disc inside the union of ``polys`` (a grid
    over the union's box, then a pattern search from its best few points, to
    ``tol_mm``). ``(0, 0, 0)`` for no polygons."""
    return inscribed_disc_of(union_boundary(polys), grid=grid, tol_mm=tol_mm)


def inscribed_disc_of(edges: Sequence[Edge], *, grid: int = 48,
                      tol_mm: float = 1e-5) -> tuple[float, float, float]:
    """:func:`inscribed_disc` of the region whose boundary is ``edges``."""
    if not edges:
        return 0.0, 0.0, 0.0
    seg_a = np.array([a for a, _ in edges], dtype=float)
    seg_b = np.array([b for _, b in edges], dtype=float)
    x0, y0, x1, y1 = _box([p for e in edges for p in e])
    xs = np.linspace(x0, x1, grid)
    ys = np.linspace(y0, y1, grid)
    pts = np.array([(x, y) for x in xs for y in ys])
    depth = _depths(pts, seg_a, seg_b)
    best = (-1.0, 0.0, 0.0)
    for k in np.argsort(-depth)[:6]:
        if depth[k] < 0:
            break
        x, y, r = float(pts[k][0]), float(pts[k][1]), float(depth[k])
        step = max(x1 - x0, y1 - y0) / grid
        while step > tol_mm:
            moves = np.array([(x + dx * step, y + dy * step)
                              for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy])
            got = _depths(moves, seg_a, seg_b)
            j = int(np.argmax(got))
            if got[j] > r + _TINY:
                x, y, r = float(moves[j][0]), float(moves[j][1]), float(got[j])
            else:
                step /= 2.0
        if r > best[0]:
            best = (r, x, y)
    return (best[1], best[2], max(best[0], 0.0))
