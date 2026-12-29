"""Board outlines with arcs, rounded corners and internal cutouts.

A closed shape is kept twice. Its :class:`OutlineEdge` list is exact: it is what the
emitter draws on ``Edge.Cuts``. Its polygon is the same shape as straight sides, with
every arc cut to :data:`CHORD_ERROR_MM`: it is what the placer, the outline check and
the quote read, as they already read ``board.outline_polygon``.

A path is written as a list of points; an item ``{"mid": [x, y], "end": [x, y]}`` is
an arc from the point before it, through ``mid``, to ``end`` (KiCad's own three
points). It closes on its first point.

Pure geometry on spec values: no KiCad, no board file.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import pairwise
from typing import NamedTuple

from ..arc_geometry import arc_circle

Pt = tuple[float, float]

#: How far a side of the polygon may be from the arc it stands for.
CHORD_ERROR_MM = 0.01
_SAME_MM = 1e-4          # the emitter's resolution: closer points are one point
_EPS = 1e-9


class OutlineEdge(NamedTuple):
    """One side of a closed shape; ``mid`` is ``None`` for a straight one."""
    start: Pt
    end: Pt
    mid: Pt | None = None


@dataclass
class Cutout:
    """A hole milled through the board. ``polygon`` is its outline as straight
    sides, ``edges`` the exact one; a round cutout has its circle instead."""
    name: str
    polygon: list[Pt]
    edges: list[OutlineEdge] = field(default_factory=list)
    circle: tuple[Pt, float] | None = None       # centre, diameter


# --- reading ------------------------------------------------------------------

def parse_point(raw, where: str) -> Pt:
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        msg = f"{where} must be [x, y]"
        raise ValueError(msg)
    x, y = float(raw[0]), float(raw[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        msg = f"{where} must be two finite numbers"
        raise ValueError(msg)
    return (x, y)


def has_arcs(raw) -> bool:
    return isinstance(raw, (list, tuple)) and any(isinstance(item, dict) for item in raw)


def parse_path(raw, where: str) -> list[OutlineEdge]:
    """The closed path ``raw`` (module docstring) as edges."""
    if not isinstance(raw, (list, tuple)) or len(raw) < 2 or isinstance(raw[0], dict):
        msg = f"{where} must be a list that starts with an [x, y] point"
        raise ValueError(msg)
    first = here = parse_point(raw[0], f"{where}[0]")
    edges: list[OutlineEdge] = []
    for i, item in enumerate(raw[1:], 1):
        at, mid = f"{where}[{i}]", None
        if isinstance(item, dict):
            if set(item) != {"mid", "end"}:
                msg = f"{at} must be [x, y] or an arc {{'mid': [x, y], 'end': [x, y]}}"
                raise ValueError(msg)
            mid, end = parse_point(item["mid"], f"{at}.mid"), parse_point(item["end"], f"{at}.end")
            if _same(here, end) or arc_circle(here, mid, end, collinear_eps=1e-6) is None:
                msg = f"{at} is not an arc: its three points are on one line"
                raise ValueError(msg)
        else:
            end = parse_point(item, at)
        if not _same(here, end):
            edges.append(OutlineEdge(here, end, mid))
        here = end
    if not _same(here, first):
        edges.append(OutlineEdge(here, first))
    elif edges:
        edges[-1] = edges[-1]._replace(end=first)
    return edges


def _same(a: Pt, b: Pt) -> bool:
    return math.dist(a, b) < _SAME_MM


def rect_points(x0: float, y0: float, x1: float, y1: float) -> list[Pt]:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def straight_edges(points: list[Pt]) -> list[OutlineEdge]:
    return [OutlineEdge(a, b) for a, b in zip(points, points[1:] + points[:1], strict=True)]


def round_corners(points: list[Pt], radius: float, where: str) -> list[OutlineEdge]:
    """The polygon ``points`` with every corner replaced by a tangent arc of
    ``radius``. Refused where two arcs do not fit on the side between them."""
    if not (math.isfinite(radius) and radius > 0):
        msg = f"{where} must be > 0"
        raise ValueError(msg)
    n = len(points)
    corners = []                      # (cut length, arc start, arc mid, arc end) or None
    for i, at in enumerate(points):
        before, after = points[i - 1], points[(i + 1) % n]
        la, lb = math.dist(at, before), math.dist(at, after)
        if min(la, lb) < _SAME_MM:
            msg = f"{where}: the outline repeats the point ({at[0]:g}, {at[1]:g})"
            raise ValueError(msg)
        ua = ((before[0] - at[0]) / la, (before[1] - at[1]) / la)
        ub = ((after[0] - at[0]) / lb, (after[1] - at[1]) / lb)
        half = math.acos(max(-1.0, min(1.0, ua[0] * ub[0] + ua[1] * ub[1]))) / 2.0
        if math.pi / 2.0 - half < 1e-6:                    # straight on: no corner
            corners.append((0.0, at, None, at))
            continue
        if half < 1e-6:
            msg = f"{where}: the outline turns back on itself at ({at[0]:g}, {at[1]:g})"
            raise ValueError(msg)
        cut = radius / math.tan(half)
        bx, by = ua[0] + ub[0], ua[1] + ub[1]
        size = math.hypot(bx, by)
        reach = radius / math.sin(half) - radius           # corner to the arc's mid point
        corners.append((cut, (at[0] + ua[0] * cut, at[1] + ua[1] * cut),
                        (at[0] + bx / size * reach, at[1] + by / size * reach),
                        (at[0] + ub[0] * cut, at[1] + ub[1] * cut)))
    edges: list[OutlineEdge] = []
    for i, (cut, start, mid, end) in enumerate(corners):
        nxt = corners[(i + 1) % n]
        side = math.dist(points[i], points[(i + 1) % n])
        if cut + nxt[0] > side + _EPS:
            msg = (f"{where} ({radius:g} mm) does not fit the {side:g} mm side from "
                   f"({points[i][0]:g}, {points[i][1]:g}): its two corners need "
                   f"{cut + nxt[0]:.4g} mm")
            raise ValueError(msg)
        if mid is not None:
            edges.append(OutlineEdge(start, end, mid))
        if not _same(end, nxt[1]):
            edges.append(OutlineEdge(end, nxt[1]))
    # a side the two arcs use up leaves their ends a rounding apart: join them
    return [e._replace(end=edges[(i + 1) % len(edges)].start) for i, e in enumerate(edges)]


# --- straight sides -------------------------------------------------------------

def flatten(edges: list[OutlineEdge]) -> list[Pt]:
    """The closed shape as a polygon. An arc's points are ON it, its axis extremes
    among them, so the polygon has the shape's own bounding box."""
    return [p for e in edges for p in (
        [e.start] if e.mid is None else arc_points(e.start, e.mid, e.end)[:-1])]


def arc_points(start: Pt, mid: Pt, end: Pt) -> list[Pt]:
    """The arc as straight sides, both ends included."""
    arc = arc_circle(start, mid, end)
    if arc is None:
        return [start, end]
    step = 2.0 * math.acos(max(0.0, 1.0 - CHORD_ERROR_MM / arc.r))
    n = max(2, math.ceil(abs(arc.sweep) / max(step, 1e-3)))
    turns = {i / n for i in range(1, n)}
    for quarter in range(-8, 9):                           # the axis extremes
        t = (quarter * math.pi / 2.0 - arc.a0) / arc.sweep
        if 1e-6 < t < 1.0 - 1e-6:
            turns.add(t)
    angles = [arc.a0 + t * arc.sweep for t in sorted(turns)]
    return [start, *((arc.cx + arc.r * math.cos(a), arc.cy + arc.r * math.sin(a))
                          for a in angles), end]


def circle_edges(at: Pt, diameter_mm: float) -> list[OutlineEdge]:
    x, y, r = *at, diameter_mm / 2.0
    return [OutlineEdge((x - r, y), (x + r, y), (x, y - r)),
            OutlineEdge((x + r, y), (x - r, y), (x, y + r))]


def circle_polygon(at: Pt, diameter_mm: float) -> list[Pt]:
    return flatten(circle_edges(at, diameter_mm))


# --- checks -----------------------------------------------------------------------

def point_in_polygon(pt: Pt, polygon: list[Pt]) -> bool:
    x, y = pt
    inside = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def distance_to_polygon(pt: Pt, polygon: list[Pt]) -> float:
    """How far ``pt`` is from the nearest side of ``polygon``, inside or out."""
    return min(_to_segment(pt, a, b)
               for a, b in zip(polygon, polygon[1:] + polygon[:1], strict=True))


def distance_to_edges(pt: Pt, edges: list[OutlineEdge]) -> float:
    """How far ``pt`` is from the nearest of ``edges``, arcs measured as arcs: the
    polygon's side is up to :data:`CHORD_ERROR_MM` further from a point outside the arc."""
    return min(_to_segment(pt, e.start, e.end) if e.mid is None else _to_arc(pt, e)
               for e in edges)


def _to_arc(pt: Pt, edge: OutlineEdge) -> float:
    arc = arc_circle(edge.start, edge.mid, edge.end)
    if arc is None:
        return _to_segment(pt, edge.start, edge.end)
    if arc.covers_angle(math.atan2(pt[1] - arc.cy, pt[0] - arc.cx)):
        return abs(math.dist(pt, (arc.cx, arc.cy)) - arc.r)
    return min(math.dist(pt, edge.start), math.dist(pt, edge.end))


def _to_segment(p: Pt, a: Pt, b: Pt) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    size = dx * dx + dy * dy
    t = 0.0 if size == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / size))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _cross(o: Pt, a: Pt, b: Pt) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _touch(a: Pt, b: Pt, c: Pt, d: Pt) -> bool:
    """Do the segments ``a-b`` and ``c-d`` cross or touch?"""
    if (max(a[0], b[0]) < min(c[0], d[0]) - _SAME_MM or max(c[0], d[0]) < min(a[0], b[0]) - _SAME_MM
            or max(a[1], b[1]) < min(c[1], d[1]) - _SAME_MM
            or max(c[1], d[1]) < min(a[1], b[1]) - _SAME_MM):
        return False
    if ((_cross(a, b, c) > 0) != (_cross(a, b, d) > 0)
            and (_cross(c, d, a) > 0) != (_cross(c, d, b) > 0)):
        return True
    return min(_to_segment(c, a, b), _to_segment(d, a, b),
               _to_segment(a, c, d), _to_segment(b, c, d)) < _SAME_MM


def _sides(polygon: list[Pt]) -> list[tuple[Pt, Pt]]:
    return [(a, b) for a, b in pairwise([*polygon, polygon[0]]) if not _same(a, b)]


def _meet(p: list[Pt], q: list[Pt]) -> bool:
    return any(_touch(a, b, c, d) for a, b in _sides(p) for c, d in _sides(q))


def check_simple(polygon: list[Pt], where: str) -> None:
    """Refuse a shape with no area, or one whose sides cross or touch each other."""
    sides = _sides(polygon)
    n = len(sides)
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in sides)) / 2.0
    if n < 3 or area < _SAME_MM:
        msg = f"{where} encloses no area"
        raise ValueError(msg)
    for i in range(n):
        for j in range(i + 2, n):
            if (i, j) != (0, n - 1) and _touch(*sides[i], *sides[j]):
                x, y = sides[j][0]
                msg = f"{where} crosses or touches itself near ({x:.4g}, {y:.4g})"
                raise ValueError(msg)


# --- the board's fields -------------------------------------------------------------

def parse_outline(raw: dict, points: list[Pt] | None, rect: tuple | None
                  ) -> tuple[list[Pt] | None, list[OutlineEdge] | None]:
    """``(polygon, edges)`` of a ``board`` block. ``points`` is its ``outline_polygon``
    when that has straight sides only, ``rect`` its ``size_mm`` box. ``edges`` is
    ``None``, and the polygon untouched, on a board with no arc and no corner radius."""
    radius = raw.get("corner_radius_mm")
    if has_arcs(raw.get("outline_polygon")):
        if radius is not None:
            msg = ("board.corner_radius_mm rounds an outline of straight sides; this "
                   "board.outline_polygon has arcs of its own")
            raise ValueError(msg)
        edges = parse_path(raw["outline_polygon"], "board.outline_polygon")
    elif not radius:                                       # absent, null or 0: square
        return points, None
    else:
        if points is None and rect is None:
            msg = "board.corner_radius_mm needs board.size_mm or board.outline_polygon"
            raise ValueError(msg)
        edges = round_corners(rect_points(*rect) if points is None else points,
                              float(radius), "board.corner_radius_mm")
    polygon = flatten(edges)
    check_simple(polygon, "board.outline_polygon")
    return polygon, edges


def parse_cutout(i: int, raw: dict) -> Cutout:
    """One ``board.cutouts`` entry: a ``rect_mm``, a ``polygon`` (arcs allowed), or a
    round one from ``at_mm`` + ``diameter_mm``."""
    where = f"board.cutouts[{i}]"
    if not isinstance(raw, dict):
        msg = f"{where} must be a dict"
        raise ValueError(msg)      # noqa: TRY004 - as every other board block
    name = str(raw.get("name") or f"cutout{i + 1}")
    rect, path, dia = raw.get("rect_mm"), raw.get("polygon"), raw.get("diameter_mm")
    if sum(v is not None for v in (rect, path, dia)) != 1:
        msg = f"{where} needs one of 'rect_mm', 'polygon' or 'at_mm' + 'diameter_mm'"
        raise ValueError(msg)
    radius = raw.get("corner_radius_mm")
    if radius and (dia is not None or has_arcs(path)):
        msg = f"{where}.corner_radius_mm rounds a 'rect_mm' or a 'polygon' of straight sides"
        raise ValueError(msg)
    if dia is not None:
        at, dia = parse_point(raw.get("at_mm"), f"{where}.at_mm"), float(dia)
        if not (math.isfinite(dia) and dia > 0):
            msg = f"{where}.diameter_mm must be > 0"
            raise ValueError(msg)
        return Cutout(name, circle_polygon(at, dia), circle=(at, dia))
    if rect is not None:
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            msg = f"{where}.rect_mm must be [x0, y0, x1, y1]"
            raise ValueError(msg)
        (ax, ay), (bx, by) = (parse_point(rect[k:k + 2], f"{where}.rect_mm") for k in (0, 2))
        edges = straight_edges(rect_points(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
    else:
        edges = parse_path(path, f"{where}.polygon")
    if radius:
        edges = round_corners([e.start for e in edges], float(radius),
                              f"{where}.corner_radius_mm")
    cutout = Cutout(name, flatten(edges), edges)
    check_simple(cutout.polygon, where)
    return cutout


def parse_cutouts(raw, polygon: list[Pt] | None, rect: tuple | None) -> list[Cutout]:
    """``board.cutouts``, each inside the board and clear of the others."""
    if raw is None or raw == []:
        return []
    if not isinstance(raw, list):
        msg = "board.cutouts must be a list"
        raise ValueError(msg)      # noqa: TRY004 - as every other board block
    board = polygon or (rect and rect_points(*rect))
    if not board:
        msg = "board.cutouts needs board.size_mm or board.outline_polygon"
        raise ValueError(msg)
    out: list[Cutout] = []
    for i, item in enumerate(raw):
        c = parse_cutout(i, item)
        if any(c.name == o.name for o in out):
            msg = f"board.cutouts[{i}]: the name {c.name!r} is taken"
            raise ValueError(msg)
        if _meet(c.polygon, board) or not point_in_polygon(c.polygon[0], board):
            msg = (f"board.cutouts[{i}] ({c.name!r}) is not inside the board outline; a "
                   "notch in the edge belongs in board.outline_polygon")
            raise ValueError(msg)
        for o in out:
            if (_meet(c.polygon, o.polygon) or point_in_polygon(c.polygon[0], o.polygon)
                    or point_in_polygon(o.polygon[0], c.polygon)):
                msg = f"board.cutouts[{i}] ({c.name!r}) overlaps {o.name!r}"
                raise ValueError(msg)
        out.append(c)
    return out
