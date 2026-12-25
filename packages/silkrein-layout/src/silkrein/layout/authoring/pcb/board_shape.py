"""Where a board with arcs, rounded corners or cutouts has laminate (#705).

* :func:`edge_keep` and :func:`off_board_boxes`: for the generators that put copper
  on a board of their own accord (stitching vias, fiducials);
* :func:`read_shape`: the outline and the cutouts off a board file's ``Edge.Cuts``
  graphics, for the checks that read the file.
"""
from __future__ import annotations

import math
from collections.abc import Callable

from silkrein.core import sexpr
from silkrein.core.authoring.outline_shape import (
    Pt,
    arc_points,
    circle_polygon,
    distance_to_polygon,
    point_in_polygon,
)

from .board_walls import off_board
from .courtyard_outline import _area2, _chain, _clean, _closed_shape, _near, _open_path, _xy

Rect = tuple[float, float, float, float]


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

    Always true on a board with no arc and no cutout, whose caller has kept the vias
    inside its box. An ``outline_polygon`` of straight sides is one of those: a stitch
    grid still covers its whole bounding box."""
    cutouts = [c.polygon for c in getattr(board, "cutouts", None) or ()]
    polygon = board.outline_polygon if getattr(board, "outline_edges", None) else None
    return lambda x, y: on_laminate((x, y), polygon, cutouts, room_mm)


def off_board_boxes(board) -> list[Rect]:
    """Boxes over the cutouts and the corners a rounded outline leaves out; ``[]`` for a
    board with neither, as :func:`edge_keep`."""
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
        shape = _whole_circle(node) if tag == "gr_circle" else _closed_shape(node)
        if shape is not None:
            loops.append((shape, [node]))
            continue
        path = _open_path(node)
        if path is None:
            return []
        if (mid := _xy(node, "mid")) is not None:
            path = arc_points(path[0], mid, path[-1])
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
