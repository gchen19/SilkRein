"""The outline of one drawn shape, curves included.

:func:`~.pdn_parse._parse_graphic_polys` read ``*_poly`` and ``*_line`` and kept
only the ``(xy …)`` points of a polygon. A ``gr_arc``, ``gr_circle`` or ``gr_rect``
on copper was left out with no message, and a polygon with an ``(arc …)`` in its
``pts`` lost the arc's points: a four-cornered shape with one rounded side came
back as two points and was dropped. Loops, coils and curved flex antennas are
drawn with exactly those.
"""
from __future__ import annotations

import math
from itertools import pairwise

from .. import sexpr
from ..copper_raster import arc_points, circle_points

__all__ = ["GRAPHIC_KINDS", "joined_ring", "outline_points", "shape_outlines"]

#: Tag suffixes after ``fp_`` / ``gr_``.
GRAPHIC_KINDS = ("poly", "line", "arc", "rect", "circle")
#: Chord error of a flattened curve (mm): under any mesh cell, few points.
CURVE_ERR_MM = 0.01
_SAME_MM = 1e-6

_XY = tuple[float, float]


def _xy(node: list, tag: str) -> _XY | None:
    p = sexpr.first(node, tag)
    return (float(p[1]), float(p[2])) if p is not None and len(p) >= 3 else None


def outline_points(pts: list) -> list[_XY]:
    """The points of a ``(pts …)`` list, each ``(arc (start)(mid)(end))`` in it
    flattened and the point it shares with a neighbour kept once. A list with no
    arc comes back as it is written."""
    out: list[_XY] = []
    joins = False                                  # the last item, or this one, is an arc
    for p in pts[1:]:
        if not isinstance(p, list):
            continue
        tag = sexpr.tag_of(p)
        if tag == "xy" and len(p) >= 3:
            run, arc = [(float(p[1]), float(p[2]))], False
        elif tag == "arc" and None not in (ends := [_xy(p, k) for k in ("start", "mid", "end")]):
            run, arc = arc_points(*ends, CURVE_ERR_MM), True
        else:
            continue
        # an arc's ends come back from its circle, a last bit off the point written
        shared = (joins or arc) and out and math.dist(run[0], out[-1]) < _SAME_MM
        out.extend(run[1:] if shared else run)
        joins = arc
    return out


def _reach(ring: list[_XY], x: float, y: float) -> tuple[float, int] | None:
    """Where a ray from ``(x, y)`` to the left first meets ``ring``: ``(x there, the side
    it is on)``; ``None`` for a point that is not inside."""
    met = []
    for i, ((ax, ay), (bx, by)) in enumerate(pairwise([*ring, ring[0]])):
        if (ay <= y) != (by <= y) and (at := ax + (y - ay) * (bx - ax) / (by - ay)) <= x + _SAME_MM:
            met.append((at, i))
    return max(met) if len(met) % 2 else None


def _side_at(ring: list[_XY], x: float, y: float) -> int | None:
    """The side of ``ring`` that ``(x, y)`` lies on."""
    for i, ((ax, ay), (bx, by)) in enumerate(pairwise([*ring, ring[0]])):
        dx, dy = bx - ax, by - ay
        t = ((x - ax) * dx + (y - ay) * dy) / ((dx * dx + dy * dy) or 1.0)
        t = min(1.0, max(0.0, t))
        if math.hypot(ax + t * dx - x, ay + t * dy - y) <= _SAME_MM:
            return i
    return None


def _point_inside(ring: list[_XY]) -> _XY | None:
    """A point in ``ring`` and off its line; ``None`` for a ring without area."""
    heights = sorted({y for _x, y in ring})
    if len(heights) < 2:
        return None
    y = (heights[0] + heights[1]) / 2
    met = sorted(ax + (y - ay) * (bx - ax) / (by - ay)
                 for (ax, ay), (bx, by) in pairwise([*ring, ring[0]]) if (ay <= y) != (by <= y))
    return (met[0] + met[1]) / 2, y


def joined_ring(rings: list[list[_XY]]) -> list[_XY]:
    """The polygons of one zone as a single ring. KiCad takes the first for the outline and
    every other for a hole in it (#1069). Each hole is joined to the outline by a line that
    is walked both ways, the form in which KiCad itself writes a filled island with holes:
    the inside test and the area of the ring are those of the copper. A ring that does not
    lie in the first cuts nothing out of it and is left out."""
    out, *holes = rings
    if len(out) < 3:
        return out
    turn = _turn(out)
    # from the left: whatever a ray to the left can meet is already part of the ring
    for hole in sorted((h for h in holes if len(h) >= 3), key=min):
        k = hole.index(min(hole))
        x, y = hole[k]
        touched = _side_at(out, x, y)
        met = _reach(out, x, y) if touched is None else (x, touched)
        # one that touches the ring may still lie beside it
        if met is None or (touched is not None and not (
                (p := _point_inside(hole)) and _reach(out, *p))):
            continue
        way = [*hole[k:], *hole[:k]]
        if _turn(hole) * turn > 0:
            way = [way[0], *way[:0:-1]]
        at, side = (met[0], y), met[1]
        way = [out[side], at, *way, way[0], at, out[(side + 1) % len(out)]]
        # a hole that touches the outline, or lies level with a corner, needs no line there
        way = [b for a, b in pairwise(way) if math.dist(a, b) > _SAME_MM]
        out = [*out[:side + 1], *way, *out[side + 2:]] if side + 1 < len(out) else [*out, *way[:-1]]
    return out


def _turn(ring: list[_XY]) -> float:
    """Twice the signed area."""
    return sum(ax * by - bx * ay for (ax, ay), (bx, by) in pairwise([*ring, ring[0]]))


def _filled(node: list, *, unsaid: bool = False) -> bool:
    """Is the shape copper inside its outline? KiCad takes one that says ``yes``, ``solid``
    or a hatch for full; ``unsaid`` is its answer for a shape with no ``(fill …)``."""
    fill = sexpr.first(node, "fill")
    if fill is None:
        return unsaid
    return len(fill) > 1 and str(fill[1]).strip('"') not in ("no", "none")


def _sides(ring: list[_XY]) -> list[list[_XY]]:
    return [[a, b] for a, b in pairwise([*ring, ring[0]]) if a != b]


def shape_outlines(node: list) -> list[list[_XY]]:
    """``node`` as outlines a reader draws: one closed polygon for a filled
    shape, one two-point stroke per side or chord for an open or hollow one.
    Empty when the shape is malformed."""
    kind = str(sexpr.tag_of(node)).partition("_")[2]
    pts = sexpr.first(node, "pts")
    if pts is not None:
        ring = outline_points(pts)
        # KiCad fills a polygon that does not say (#1069)
        return [ring] if len(ring) < 3 or _filled(node, unsaid=True) else _sides(ring)
    a, b = _xy(node, "start"), _xy(node, "end")
    if kind == "line":
        return [[a, b]] if a and b else []
    if kind == "arc":
        mid = _xy(node, "mid")
        if not (a and b and mid):
            return []
        return [list(s) for s in pairwise(arc_points(a, mid, b, CURVE_ERR_MM))]
    if kind == "rect" and a and b:
        ring = [a, (b[0], a[1]), b, (a[0], b[1])]
    elif kind == "circle" and (c := _xy(node, "center")) and b:
        r = ((b[0] - c[0]) ** 2 + (b[1] - c[1]) ** 2) ** 0.5
        ring = circle_points(*c, r, CURVE_ERR_MM)
    else:
        return []
    return [ring] if _filled(node) else _sides(ring)
