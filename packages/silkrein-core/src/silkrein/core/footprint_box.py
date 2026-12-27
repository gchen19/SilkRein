"""The box KiCad draws round a footprint, read off a ``.kicad_pcb`` (#873).

The live board has it from pcbnew (``get_item_bounding_box``). Compared with that box in
KiCad 10.0.9, footprint by footprint:

* every pad's copper and every drawing count, a drawing with half its line width; so
  does a zone inside the footprint. Texts and dimensions do not, a text box does;
* drawings on the four comment layers (``Dwgs.User``, ``Cmts.User``, ``Eco1.User``,
  ``Eco2.User``) do not, unless the footprint has nothing on either side of the board;
* the box is never smaller than 0.5 x 0.5 mm round the footprint's position.

A footprint that holds nothing but texts gets the box of its texts from pcbnew. Text
extents need KiCad's fonts, so here it gets the 0.5 mm one.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Iterator

from . import sexpr
from .arc_geometry import arc_circle
from .copper_geometry import _layers_of, _pts, _stroke_width, _xy
from .pad_copper import is_custom_pad, pad_node_copper
from .pad_rect import PadRect, file_pad_rect, parse_at

Point = tuple[float, float]
Box = tuple[float, float, float, float]         # x0, y0, x1, y1

_MIN_HALF_MM = 0.25
_CHORD_MM = 0.0005
_CURVE_STEPS = 200
_COMMENT_LAYERS = frozenset({"Dwgs.User", "Cmts.User", "Eco1.User", "Eco2.User"})
_SIDED = frozenset({"Cu", "Mask", "Paste", "SilkS", "Adhes", "CrtYd", "Fab"})
_SHAPES = ("line", "rect", "circle", "arc", "poly", "curve", "text_box")


def _round(cx: float, cy: float, r: float) -> list[Point]:
    return [(cx - r, cy - r), (cx + r, cy + r)]


def _grown(points: Iterable[Point], by: float) -> list[Point]:
    return [p for x, y in points for p in _round(x, y, by)]


def _bezier(points: list[Point]) -> list[Point]:
    a, b, c, d = points
    out = []
    for i in range(_CURVE_STEPS + 1):
        t = i / _CURVE_STEPS
        k = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3)
        out.append(tuple(k[0] * p + k[1] * q + k[2] * r + k[3] * s
                         for p, q, r, s in zip(a, b, c, d, strict=True)))
    return out


def shape_points(node: list, frame: tuple[float, float, float] = (0.0, 0.0, 0.0),
                 ) -> list[Point]:
    """Board points whose box is the box of a ``gr_*`` / ``fp_*`` drawing's centre line;
    ``frame`` is its footprint's ``(x, y, angle)``. ``[]`` for a text (its box counts, a bare
    text does not) or a dimension."""
    kind = (sexpr.tag_of(node) or "").partition("_")[2]
    if kind not in _SHAPES:
        return []

    def board(p: Point) -> Point:
        at = file_pad_rect(frame, (p[0], p[1], 0.0), (0.0, 0.0))
        return at.cx, at.cy

    if kind in ("poly", "curve") or sexpr.first(node, "pts") is not None:
        points = [board(p) for p in _pts(node, _CHORD_MM)]
        return _bezier(points) if kind == "curve" and len(points) == 4 else points
    start, end = _xy(sexpr.first(node, "start")), _xy(sexpr.first(node, "end"))
    if kind == "circle":
        centre = _xy(sexpr.first(node, "center"))
        return _round(*board(centre), math.dist(centre, end)) if centre and end else []
    if not start or not end:
        return []
    if kind in ("rect", "text_box"):
        return [board(p) for p in (start, (end[0], start[1]), end, (start[0], end[1]))]
    mid = _xy(sexpr.first(node, "mid")) if kind == "arc" else None
    points = [board(start), board(end)]
    circle = arc_circle(points[0], board(mid), points[1]) if mid else None
    return points if circle is None else [*points, *circle.axis_extremes()]


def _along(rect: PadRect, u: float, v: float) -> Point:
    """The board point at ``(u, v)`` in the pad's own frame."""
    at = file_pad_rect((rect.cx, rect.cy, rect.angle_deg), (u, v, 0.0), (0.0, 0.0))
    return at.cx, at.cy


def _pad_points(fp_at: tuple[float, float, float], pad: list) -> list[Point]:
    """Points whose box is the box of the pad's copper, its round corners included."""
    cu = pad_node_copper(fp_at, pad)
    rect, hw, hh = cu.rect, cu.rect.w / 2.0, cu.rect.h / 2.0
    if is_custom_pad(pad):
        out = _round(rect.cx, rect.cy, hw) if cu.anchor_circle else rect.corners()
        for shape in cu.primitives:
            if shape.op == "circle":
                out += _round(*shape.args)
            elif shape.op == "capsule":
                a, b, width = shape.args
                out += _grown((a, b), width / 2.0)
            else:
                out += shape.args[0]
        return out
    if cu.outline:
        return list(cu.outline)
    ratio = {"circle": 0.5, "oval": 0.5,
             "roundrect": float(sexpr.value_of(pad, "roundrect_rratio", 0.0))}.get(cu.shape, 0.0)
    if cu.shape == "circle":
        hh = hw                                 # KiCad reads a circle's first size only
    if not ratio or sexpr.first(pad, "chamfer_ratio") is not None:
        return rect.corners()
    r = 2 * ratio * min(hw, hh)
    return _grown((_along(rect, u, v) for u in (r - hw, hw - r) for v in (r - hh, hh - r)), r)


def _drawn(fp: list) -> Iterator[list]:
    return (c for c in fp if isinstance(c, list) and (sexpr.tag_of(c) or "").startswith("fp_")
            and (sexpr.tag_of(c) or "")[3:] in _SHAPES)


def _tagged(node: list, tag: str) -> list[list]:
    return [c for c in node if isinstance(c, list) and sexpr.tag_of(c) == tag]


def _has_side(items: Iterable[list]) -> bool:
    for item in items:
        for name in _layers_of(item):
            side, _, what = name.partition(".")
            if what in _SIDED and side in ("F", "B", "*", "F&B"):
                return True
    return False


def footprint_box(fp: list) -> Box:
    """``(x0, y0, x1, y1)`` of a parsed ``footprint`` node, in board mm."""
    at = parse_at(fp)
    pads, zones, drawn = _tagged(fp, "pad"), _tagged(fp, "zone"), list(_drawn(fp))
    sided = _has_side([*pads, *drawn, *zones])
    points = _round(at[0], at[1], _MIN_HALF_MM)
    for pad in pads:
        points += _pad_points(at, pad)
    for item in drawn:
        if not (sided and _COMMENT_LAYERS.intersection(_layers_of(item))):
            points += _grown(shape_points(item, at), _stroke_width(item) / 2.0)
    for zone in zones:                          # written in board coordinates
        for outline in _tagged(zone, "polygon"):
            points += _pts(outline, _CHORD_MM)
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


__all__ = ["footprint_box", "shape_points"]
