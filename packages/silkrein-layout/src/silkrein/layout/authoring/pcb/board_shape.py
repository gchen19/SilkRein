"""Where a board that is not a plain rectangle has laminate (#705, #825).

* :func:`edge_keep` and :func:`off_board_boxes`: for the generators that put copper
  on a board of their own accord (stitching vias, fiducials);
* :func:`read_shape`: the outline and the cutouts off a board file's ``Edge.Cuts``
  graphics, for the checks that read the file (:func:`closed_outline`: with the polygon
  of a rectangle too, and ``None`` for what is not one outline).
"""
from __future__ import annotations

import math
from collections.abc import Callable
from itertools import pairwise

from silkrein.core import sexpr
from silkrein.core.authoring.outline_shape import (
    CHORD_ERROR_MM,
    OutlineEdge,
    Pt,
    arc_points,
    circle_edges,
    circle_polygon,
    distance_to_edges,
    distance_to_polygon,
    point_in_polygon,
    straight_edges,
)
from silkrein.core.copper_geometry import _pts as _poly_points
from silkrein.core.copper_raster import bezier_points

from .board_walls import off_board
from .courtyard_outline import (
    _area2,
    _chain,
    _clean,
    _closed_shape,
    _near,
    _open_path,
    _poly_pts,
    _xy,
)

Rect = tuple[float, float, float, float]

#: A point exactly on the inset line may compute a rounding short of it.
_SLOP_MM = 1e-6

#: How far a straight line may be from the Bezier it stands for: as far as KiCad's own DRC
#: lets its lines be, and less on a small curve, by this share of its size. But for a tight
#: turn that is within what ``floorplan/edges.py`` allows for: 2 % of the line (``BENT``).
_CURVE_ERROR_MM, _CURVE_ERROR_SHARE = 0.005, 5e-4


def on_laminate(pt: Pt, polygon, cutouts, room_mm: float = 0.0) -> bool:
    """Is the disc of radius ``room_mm`` round ``pt`` on the board? ``polygon`` may be
    ``None`` (a rectangle the caller has tested itself)."""
    if polygon and not (point_in_polygon(pt, polygon)
                        and distance_to_polygon(pt, polygon) >= room_mm):
        return False
    return not any(point_in_polygon(pt, c) or distance_to_polygon(pt, c) < room_mm
                   for c in cutouts)


def edge_keep(board, room_mm: float) -> Callable[[float, float], bool]:
    """``keep(x, y)``: is a via whose copper needs ``room_mm`` clear of every edge?

    Measured to the outline and the cutouts as they are drawn, arcs as arcs. Always true
    on a rectangle with no cutout, whose caller has kept the vias inside its box."""
    holes = [(c.polygon, c.edges or circle_edges(*c.circle))
             for c in getattr(board, "cutouts", None) or ()]
    outline = _shaped_outline(board)

    def keep(x: float, y: float) -> bool:
        pt = (x, y)
        if outline and not (point_in_polygon(pt, outline[0]) and _clear(pt, outline[1])):
            return False
        return all(not point_in_polygon(pt, polygon) and _clear(pt, edges)
                   for polygon, edges in holes)

    def _clear(pt: Pt, edges: list[OutlineEdge]) -> bool:
        return distance_to_edges(pt, edges) >= room_mm - _SLOP_MM

    return keep


def _shaped_outline(board) -> tuple[list[Pt], list[OutlineEdge]] | None:
    """The outline as ``(polygon, edges)``; ``None`` when it is an upright rectangle, or
    the board declares none."""
    polygon = getattr(board, "outline_polygon", None)
    edges = getattr(board, "outline_edges", None)
    if not polygon or not (edges or off_board(polygon)):
        return None
    return polygon, edges or straight_edges(polygon)


def is_shaped(board) -> bool:
    """Does the board declare an outline that is not an upright rectangle?"""
    return _shaped_outline(board) is not None


def off_board_boxes(board) -> list[Rect]:
    """Boxes over the cutouts and the corners a rounded outline leaves out; ``[]`` for a
    board with neither, an ``outline_polygon`` of straight sides included."""
    shapes = [c.polygon for c in getattr(board, "cutouts", None) or ()]
    if getattr(board, "outline_edges", None):
        shapes += off_board(board.outline_polygon)
    return [(min(x for x, _y in s), min(y for _x, y in s),
             max(x for x, _y in s), max(y for _x, y in s)) for s in shapes]


def read_shape(nodes: list) -> tuple[list[Pt] | None, list[list[Pt]]]:
    """``(polygon, cutouts)`` of a board's ``Edge.Cuts`` graphics.

    ``polygon`` is ``None`` for an outline that is an upright rectangle (its bounding
    box says it all), and for graphics that are not one closed outline with holes
    in it: open runs, or two boards in one file. Those have no cutouts here either."""
    loops = _read_loops(nodes)
    if not loops:
        return None, []
    outer = loops[0][0]
    return (None if _upright(outer) else outer), [polygon for polygon, _nodes in loops[1:]]


def closed_outline(nodes: list) -> tuple[list[Pt], list[list[Pt]]] | None:
    """``(polygon, cutouts)`` as :func:`read_shape`, with a rectangle's polygon too;
    ``None`` when the graphics are not one closed outline with holes in it."""
    loops = _read_loops(nodes)
    return (loops[0][0], [polygon for polygon, _nodes in loops[1:]]) if loops else None


def loose_edges(root) -> list[list[Pt]]:
    """The lines on ``Edge.Cuts`` of a board whose graphics there do not close into one outline
    with holes in it, so that :func:`read_shape` has nothing to say; else none."""
    drawn = [n for n in root if isinstance(n, list) and (sexpr.tag_of(n) or "").startswith("gr_")
             and "Edge.Cuts" in _edge_layers(n)]
    return [] if _read_loops(drawn) else drawn_paths(drawn)


def _edge_layers(node) -> list[str]:
    return [str(v).strip('"') for tag in ("layer", "layers")
            for v in (sexpr.first(node, tag) or [])[1:]]


def drawn_paths(nodes: list) -> list[list[Pt]]:
    """What each graphic draws, as a run of points; a closed shape ends where it began."""
    out = []
    for node in nodes:
        shape, path = _traced(node)
        if shape:
            out.append([*shape, shape[0]])
        elif path:
            out.append(list(path))
    return out


def _traced(node) -> tuple[list[Pt] | None, list[Pt] | None]:
    """``(shape, None)`` of a graphic that closes on itself, ``(None, path)`` of one with two
    ends, and two ``None`` for what is neither."""
    if sexpr.tag_of(node) == "gr_curve":
        path = curve_points(node)
        # one that never leaves its start is a dot, which closes nothing
        if path and _near(path[0], path[-1]) and not all(_near(path[0], p) for p in path):
            return path[:-1], None
        return None, path
    if sexpr.tag_of(node) == "gr_poly":           # its arcs as finely as any other (#1120)
        return _poly_points(node, CHORD_ERROR_MM), None
    shape = _whole_circle(node) if sexpr.tag_of(node) == "gr_circle" else _closed_shape(node)
    if shape is not None:
        return shape, None
    path = _open_path(node)
    if path is not None and (mid := _xy(node, "mid")) is not None:
        path = arc_points(path[0], mid, path[-1])
    return None, path


def curve_points(node) -> list[Pt] | None:
    """A ``gr_curve`` as short straight lines, both ends included (#1117); ``None`` without
    its four points."""
    pts = _poly_pts(node)
    if len(pts) != 4:
        return None
    size = sum(math.dist(a, b) for a, b in pairwise(pts))
    return bezier_points(*pts, min(_CURVE_ERROR_MM, _CURVE_ERROR_SHARE * size))


def cutout_nodes(nodes: list) -> list:
    """Those of a board's ``Edge.Cuts`` graphics that draw its cutouts."""
    return [n for _polygon, drawn in _read_loops(nodes)[1:] for n in drawn]


def _read_loops(nodes: list) -> list[tuple[list[Pt], list]]:
    """``(polygon, its graphics)`` per closed shape, the outline first; ``[]`` when the
    graphics are not one outline with holes in it."""
    loops: list[tuple[list[Pt], list]] = []
    runs: list[tuple[list[list[Pt]], list]] = []      # paths that meet, and their graphics
    for node in nodes:
        tag = sexpr.tag_of(node) or ""
        if "text" in tag or "dimension" in tag:
            continue
        shape, path = _traced(node)
        if shape is not None:
            loops.append((shape, [node]))
            continue
        if path is None:
            return []
        met = [r for r in runs if any(_near(a, b) for p in r[0] for a in (p[0], p[-1])
                                      for b in (path[0], path[-1]))]
        runs = [r for r in runs if r not in met]
        runs.append(([*(p for r in met for p in r[0]), path],
                     [*(n for r in met for n in r[1]), node]))
    for paths, drawn in runs:
        chained = _chain(paths)
        if chained is None or len(chained) != 1:
            return []
        loops.append((chained[0], drawn))
    loops = [(lp, drawn) for polygon, drawn in loops
             if len(lp := _clean(polygon)) >= 3 and _area2(lp)]
    loops.sort(key=lambda lp: -abs(_area2(lp[0])))
    if not all(point_in_polygon(h[0], loops[0][0]) for h, _nodes in loops[1:]):
        return []
    return loops


def _whole_circle(node) -> list[Pt] | None:
    centre, end = _xy(node, "center"), _xy(node, "end")
    return circle_polygon(centre, 2.0 * math.dist(centre, end)) if centre and end else None


def _upright(poly: list[Pt]) -> bool:
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    return len(poly) == 4 and all(
        min(abs(x - min(xs)), abs(x - max(xs))) < 1e-6
        and min(abs(y - min(ys)), abs(y - max(ys))) < 1e-6 for x, y in poly)
