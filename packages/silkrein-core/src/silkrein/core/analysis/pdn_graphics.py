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

__all__ = ["GRAPHIC_KINDS", "outline_points", "shape_outlines"]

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


def _filled(node: list) -> bool:
    fill = sexpr.first(node, "fill")
    return fill is not None and len(fill) > 1 and str(fill[1]).strip('"') in ("yes", "solid")


def shape_outlines(node: list) -> list[list[_XY]]:
    """``node`` as outlines a reader draws: one closed polygon for a filled
    shape, one two-point stroke per side or chord for an open or hollow one.
    Empty when the shape is malformed."""
    kind = str(sexpr.tag_of(node)).partition("_")[2]
    pts = sexpr.first(node, "pts")
    if pts is not None:
        return [outline_points(pts)]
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
    return [ring] if _filled(node) else [list(s) for s in pairwise([*ring, ring[0]])]
