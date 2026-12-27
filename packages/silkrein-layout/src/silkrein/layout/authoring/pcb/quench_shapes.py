"""The real outline of pads, holes and courtyards for the placement repair loop (#908).

An outline is a few convex pieces, each a point, a line or a polygon grown by a radius: a
round pad is a point, an oval a line, a rounded rectangle a smaller rectangle. So one
distance (:func:`quench_kernels.outside`) serves every shape at every angle.

* ``circle``, ``oval``, ``rect``, ``roundrect`` (with or without cut corners) and
  ``trapezoid`` are the copper itself.
* A ``custom`` pad is its anchor and its primitives (:mod:`silkrein.core.pad_copper`);
  curves are followed within :data:`_CURVE_MM` and drawn that much wider.
* A pad with other shapes on other layers is all of them together.

:attr:`Outline.over` says by how much an outline may be larger than the copper. It is never
smaller, so a pose that clears the outline clears the copper; and a start that breaks a rule
by no more than ``over`` may in truth break none, so it excuses nothing.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from silkrein.core import sexpr
from silkrein.core.copper_geometry import (
    _is_filled,
    pad_primitive_shapes,
    rect_delta,
    trapezoid_corners,
)
from silkrein.core.pad_copper import _with_at
from silkrein.core.pad_rect import pad_shape_offset, parse_at

from .courtyard_outline import polygon_pieces
from .footprint_geom import _rotate2
from .pad_pieces import _hull
from .quench_kernels import difference, outside

Point = tuple[float, float]
Piece = tuple[list[Point], float]        # corners, the radius they are grown by

UNKNOWN = math.inf               # an ``over``: the outline is a guess on the safe side
_CURVE_MM = 0.001
_MAX_CORNERS = 200               # a polygon with more, and not convex, becomes its hull


@dataclass(frozen=True)
class Outline:
    """The copper of one pad in its footprint's frame."""
    pieces: tuple[Piece, ...]
    over: float = 0.0


# --- pads -------------------------------------------------------------------

def pad_outline(pad: list, rot: float) -> Outline:
    """The copper of the file's ``pad`` in the frame of its footprint, which is turned by
    ``rot``."""
    x, y, angle = parse_at(pad)
    pieces, over = _shape(pad)
    pieces = _moved(pieces, pad_shape_offset(pad))
    for other, offset in _layer_shapes(pad):
        pieces, over = pieces + _moved(_shape(other)[0], offset), UNKNOWN

    def place(p: Point) -> Point:
        dx, dy = _rotate2(*p, angle - rot)
        return x + dx, y + dy
    return Outline(tuple(([place(p) for p in pts], r) for pts, r in pieces), over)


def _moved(pieces: list[Piece], by: Point) -> list[Piece]:
    return [([(x + by[0], y + by[1]) for x, y in pts], r) for pts, r in pieces]


def _layer_shapes(pad: list) -> list[tuple[list, Point]]:
    """The pad as it is on each layer that a ``(padstack …)`` gives a shape of its own, and
    how far that shape is from the pad's place."""
    out = []
    for ly in (sexpr.first(pad, "padstack") or [])[1:]:
        if isinstance(ly, list) and sexpr.tag_of(ly) == "layer":
            by = sexpr.first(ly, "offset") or [None, 0.0, 0.0]
            out.append(([*pad[:3], sexpr.value_of(ly, "shape", pad[3]), *ly[2:]],
                        (float(by[1]), float(by[2]))))
    return out


def _size(pad: list) -> Point:
    size = sexpr.first(pad, "size") or []
    w = float(size[1]) if len(size) > 1 else 0.0
    return w, float(size[2]) if len(size) > 2 else w


def _box(w: float, h: float, r: float = 0.0) -> Piece:
    x, y = max(w / 2 - r, 0.0), max(h / 2 - r, 0.0)
    return [(-x, -y), (x, -y), (x, y), (-x, y)], r


def _shape(pad: list) -> tuple[list[Piece], float]:
    """``(pieces, over)`` about the centre of the pad's shape, in the pad's own frame."""
    shape = str(sexpr._sym(pad[3]) or pad[3]) if len(pad) > 3 else "rect"
    w, h = _size(pad)
    if shape == "circle":
        return [([(0.0, 0.0)], w / 2)], 0.0
    if shape == "oval":
        half, r = abs(w - h) / 2, min(w, h) / 2
        x, y = (half, 0.0) if w >= h else (0.0, half)
        return [([(-x, -y), (x, y)], r)], 0.0
    if shape == "roundrect":
        return _rounded(pad, w, h), 0.0
    if shape == "trapezoid":
        corners = [(float(x), float(y)) for x, y in trapezoid_corners(
            0.0, 0.0, w, h, rect_delta(pad), 0.0)]
        return [(p, 0.0) for p in polygon_pieces(corners)] or [_box(w, h)], 0.0
    if shape == "custom":
        return _custom(pad, w, h)
    return [_box(w, h)], 0.0


def _rounded(pad: list, w: float, h: float) -> list[Piece]:
    """A rounded rectangle, some of whose corners may be cut straight instead: a polygon
    through the ends of every corner, and a disc in each round one."""
    short = min(w, h)
    r = min(max(float(sexpr.value_of(pad, "roundrect_rratio", 0.25)), 0.0), 0.5) * short
    cut = float(sexpr.value_of(pad, "chamfer_ratio", 0.0)) * short
    corners = {str(sexpr._sym(c) or c) for c in (sexpr.first(pad, "chamfer") or [])[1:]}
    if not corners or cut <= 0:
        return [_box(w, h, r)]
    points: list[Point] = []
    discs: list[Piece] = []
    for name, sx, sy in (("top_left", -1, -1), ("top_right", 1, -1),
                         ("bottom_right", 1, 1), ("bottom_left", -1, 1)):
        c = cut if name in corners else r
        points += [(sx * w / 2, sy * (h / 2 - c)), (sx * (w / 2 - c), sy * h / 2)]
        if name not in corners and r > 0:
            discs.append(([(sx * (w / 2 - r), sy * (h / 2 - r))], r))
    return [(_hull(points), 0.0), *discs]


def _custom(pad: list, w: float, h: float) -> tuple[list[Piece], float]:
    options = sexpr.first(pad, "options") or []
    anchor = sexpr.value_of(options, "anchor", "circle") if options else "circle"
    round_ = str(sexpr._sym(anchor) or anchor) == "circle"
    out: list[Piece] = [([(0.0, 0.0)], w / 2) if round_ else _box(w, h)]
    flat = [c for c in _with_at(pad, (0.0, 0.0, 0.0)) if not (
        isinstance(c, list) and sexpr.tag_of(c) == "drill")]
    shapes, unread = pad_primitive_shapes(flat, (0.0, 0.0, 0.0), max_err_mm=_CURVE_MM)
    curved = any(map(_curved, (sexpr.first(pad, "primitives") or [])[1:]))
    grow = _CURVE_MM if curved else 0.0
    # the core reader draws a filled circle's stroke; KiCad's DRC does not see it
    over = max(2 * grow, *(float(sexpr.value_of(c, "width", 0.0)) / 2 for c in sexpr.first(
        pad, "primitives") or [] if isinstance(c, list) and sexpr.tag_of(c) == "gr_circle"
        and _is_filled(c)), 0.0)
    for s in shapes:
        if s.op == "circle":
            out.append(([(s.args[0], s.args[1])], s.args[2]))
        elif s.op == "capsule":
            out.append(([s.args[0], s.args[1]], s.args[2] / 2 + grow))
        else:
            corners = [(float(x), float(y)) for x, y in s.args[0]]
            pieces = polygon_pieces(corners) if len(corners) <= _MAX_CORNERS else []
            if not pieces:
                pieces, over = [_hull(corners)], UNKNOWN
            out += [(p, grow) for p in pieces]
    return out, UNKNOWN if unread else over


def _curved(primitive) -> bool:
    tag = (sexpr.tag_of(primitive) or "") if isinstance(primitive, list) else ""
    return tag.endswith(("arc", "curve")) or (tag.endswith("circle") and not _is_filled(
        primitive)) or (tag.endswith("poly") and any(
            isinstance(c, list) and sexpr.tag_of(c) == "arc"
            for c in sexpr.first(primitive, "pts") or []))


def turn(points: np.ndarray, rot: float) -> np.ndarray:
    """``points`` ``(n, 2)`` turned as a footprint turns them."""
    if not rot % 360.0:
        return points
    (c, s), (ms, _c) = _rotate2(1.0, 0.0, rot), _rotate2(0.0, 1.0, rot)
    return points @ np.array([[c, s], [ms, c]])


# --- many outlines at once -----------------------------------------------------

class Outlines:
    """The pieces of many things in one table: ``rows[i]`` is what thing ``i`` consists of.
    Their corners, :attr:`corners`, are kept apart from the rest, because a turned or
    moved thing has other corners and all else the same."""

    def __init__(self, rows: Sequence[Sequence[Piece]]):
        pieces = [p for row in rows for p in row]
        self.count = np.array([len(row) for row in rows], int)
        self.first = np.cumsum([0, *self.count])
        self.size = np.array([len(pts) for pts, _r in pieces], int)
        self.start = np.cumsum([0, *self.size])
        self.radius = np.array([r for _pts, r in pieces], float)
        self.corners = np.array([p for pts, _r in pieces for p in pts], float).reshape(-1, 2)

    def part(self, rows: slice) -> slice:
        """The corners of the things ``rows``."""
        return slice(int(self.start[self.first[rows.start]]),
                     int(self.start[self.first[rows.stop]]))

    def boxes(self, rows: slice, corners: np.ndarray) -> np.ndarray:
        """The box round each of the things ``rows``, whose corners are ``corners``."""
        if rows.start == rows.stop:
            return np.zeros((0, 4))
        a, b = self.first[rows.start], self.first[rows.stop]
        grow = np.repeat(self.radius[a:b], self.size[a:b])[:, None]
        first = self.start[self.first[rows.start:rows.stop]] - self.start[a]
        return np.concatenate([np.minimum.reduceat(corners - grow, first),
                               np.maximum.reduceat(corners + grow, first)], axis=1)

    def take(self, pieces: np.ndarray, corners: np.ndarray) -> np.ndarray:
        """``(pieces, k, 2)``: their corners, the last repeated to fill the row."""
        size = self.size[pieces]
        k = np.minimum(np.arange(size.max())[None], size[:, None] - 1)
        return corners[self.start[pieces][:, None] + k]


def gaps(a: Outlines, a_corners: np.ndarray, b: Outlines, b_corners: np.ndarray,
         pairs: tuple[np.ndarray, np.ndarray], which: np.ndarray,
         apart: np.ndarray) -> np.ndarray:
    """The distance between two outlines, negative by the depth of their overlap: the way
    the one must go to be clear of the other. ``pairs`` are the things of ``a`` and ``b``
    to compare. Question ``n`` is about pair ``which[n]`` with the thing of ``a`` moved by
    ``apart[n]`` ``(x, y)`` against the thing of ``b``."""
    ia, ib = pairs
    many = a.count[ia] * b.count[ib]
    first = np.cumsum([0, *many])
    pair = np.repeat(np.arange(len(ia)), many)
    k = np.arange(first[-1]) - first[pair]
    pa = a.first[ia][pair] + k // b.count[ib][pair]
    pb = b.first[ib][pair] + k % b.count[ib][pair]
    # each question asks once for every two pieces of its pair
    asks = many[which]
    begin = np.cumsum([0, *asks])[:-1]
    piece = np.repeat(first[which] - begin, asks) + np.arange(asks.sum())
    at = np.repeat(apart, asks, axis=0)
    out = np.empty(len(piece))
    few = a.size[pa] + b.size[pb] <= 8
    for group in (few, ~few):               # so that a polygon of 60 does not widen all
        use = np.nonzero(group)[0]
        if not len(use):
            continue
        shape = difference(a.take(pa[use], a_corners), b.take(pb[use], b_corners))
        place = np.zeros(len(pa), int)
        place[use] = np.arange(len(use))
        here = np.nonzero(group[piece])[0]
        out[here] = outside(shape, place[piece[here]], at[here])
    out -= a.radius[pa][piece] + b.radius[pb][piece]
    return out if len(out) == len(which) else np.minimum.reduceat(out, begin)
