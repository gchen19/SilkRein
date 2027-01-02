"""Footprint-local geometry of one ``fp_*`` graphic: its extreme points and
its layer.

Pure s-expression reading, so the footprint resolver (parts) and the board's
courtyard and body checks (layout, ``authoring.pcb.footprint_geom``) share it.
Moved out of ``footprint_geom`` by SR-3092, which still exposes both names.
"""
from __future__ import annotations

import math

from silkrein.core import sexpr
from silkrein.core.arc_geometry import arc_circle

__all__ = ["_graphic_layer", "_graphic_local_points"]

#: A quarter arc ends at its extreme: what it is past it by less than this (mm) is rounding.
_ROUNDED_MM = 1e-4


def _graphic_local_points(node) -> tuple[list[tuple[float, float]], float]:
    """``(points, stroke_width)`` of one ``fp_*`` graphic, footprint-local mm.

    Points are the extreme candidates of the primitive: line/rect endpoints,
    circle bbox corners, poly/curve vertices, arc start/mid/end with what the
    arc reaches past the three along an axis. That is up to half its radius and
    more on a long arc, such as the courtyard of a coin cell holder.
    """
    tag = sexpr.tag_of(node)
    stroke = sexpr.first(node, "stroke")
    width = stroke and sexpr.value_of(stroke, "width")
    if width is None:
        width = sexpr.value_of(node, "width", 0.0)  # legacy pre-v7 token
    pts: list[tuple[float, float]] = []
    if tag in ("fp_line", "fp_rect"):
        for t in ("start", "end"):
            c = sexpr.first(node, t)
            if c is not None and len(c) >= 3:
                pts.append((float(c[1]), float(c[2])))
    elif tag == "fp_circle":
        c = sexpr.first(node, "center")
        e = sexpr.first(node, "end")
        if c is not None and e is not None and len(c) >= 3 and len(e) >= 3:
            cx, cy = float(c[1]), float(c[2])
            r = math.hypot(float(e[1]) - cx, float(e[2]) - cy)
            pts.extend(((cx - r, cy - r), (cx + r, cy + r)))
    elif tag == "fp_arc":
        pts += _arc_points(node)
    elif tag in ("fp_poly", "fp_curve"):
        pts_node = sexpr.first(node, "pts")
        if pts_node is not None:
            for xy in sexpr.find_all(pts_node, "xy"):
                if len(xy) >= 3:
                    pts.append((float(xy[1]), float(xy[2])))
            for arc in sexpr.find_all(pts_node, "arc"):
                pts += _arc_points(arc)
    return pts, float(width or 0.0)


def _arc_points(node) -> list[tuple[float, float]]:
    """Start, mid and end of an arc, then the points it reaches outside their box."""
    at = [sexpr.first(node, t) for t in ("start", "mid", "end")]
    ends = [(float(c[1]), float(c[2])) for c in at if c is not None and len(c) >= 3]
    arc = arc_circle(*ends) if len(ends) == 3 else None
    if arc is None:
        return ends
    xs, ys = zip(*ends, strict=True)
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    return ends + [(x, y) for x, y in arc.axis_extremes()
                   if max(x0 - x, x - x1, y0 - y, y - y1) > _ROUNDED_MM]


def _graphic_layer(node) -> str:
    layer = sexpr.value_of(node, "layer")
    return str(layer) if layer is not None else ""
