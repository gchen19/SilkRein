"""The board outline as KiCad cuts it (#1054).

The shared reader gives a box where this module gives a shape: for a board drawn as one circle
or one rectangle with round corners, and for the part of an outline that footprints draw. A
card-edge connector (PCI Express, SODIMM) has its tongue on ``Edge.Cuts`` itself, and without
it the connector's pads would lie off the board.
"""
from __future__ import annotations

import math
from itertools import pairwise

from silkrein.core import sexpr
from silkrein.core.authoring.outline_shape import arc_points

from ..board_shape import closed_outline
from ..courtyard_outline import _closed_shape, _open_path
from ..footprint_geom import _rotate2
from ..placement_board import PlacedBoard, _bbox, _graphic_points, _layer_names

CORNER_STEPS = 12
_POINTS = ("start", "mid", "end", "center", "xy")


def _moved(node, at: tuple[float, float, float]):
    """``node`` with every point taken from the footprint's frame to the board's."""
    if not isinstance(node, list):
        return node
    if (sexpr.tag_of(node) or "") in _POINTS and len(node) >= 3:
        x, y = _rotate2(float(node[1]), float(node[2]), at[2])
        return [node[0], at[0] + x, at[1] + y, *node[3:]]
    return [_moved(n, at) for n in node]


def _as_board_graphic(node: list, at: tuple[float, float, float]) -> list:
    kind = sexpr.tag_of(node)[3:]
    if kind == "rect":                          # turned, it is no longer a rectangle
        (x0, y0), (x1, y1) = (map(float, sexpr.first(node, k)[1:3]) for k in ("start", "end"))
        text = "".join(f"(xy {x} {y})" for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
        node, kind = sexpr.loads(f'(fp_poly (pts {text}) (layer "Edge.Cuts"))'), "poly"
    return [sexpr.loads(f"(gr_{kind})")[0], *_moved(node, at)[1:]]


def footprint_edges(doc: list, layer: str = "Edge.Cuts") -> list[list]:
    """What the footprints draw on ``layer``, as graphics of the board."""
    out = []
    for fp in sexpr.find_all(doc, "footprint"):
        drawn = [n for n in fp if isinstance(n, list)
                 and (sexpr.tag_of(n) or "").startswith("fp_")
                 and not (sexpr.tag_of(n) or "").startswith("fp_text")
                 and layer in _layer_names(n)]
        if drawn:
            pos = [float(x) for x in sexpr.first(fp, "at")[1:4]]
            at = (pos[0], pos[1], pos[2] if len(pos) > 2 else 0.0)
            out += [_as_board_graphic(n, at) for n in drawn]
    return out


def _round_corners(node: list) -> list:
    """A ``gr_rect`` with a corner radius as the polygon it is; any other graphic as it stands."""
    r = float(sexpr.value_of(node, "radius", 0.0) or 0.0)
    if sexpr.tag_of(node) != "gr_rect" or r <= 0:
        return node
    a, b = (list(map(float, sexpr.first(node, k)[1:3])) for k in ("start", "end"))
    (x0, x1), (y0, y1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
    r = min(r, (x1 - x0) / 2, (y1 - y0) / 2)
    corners = ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90),
               (x0 + r, y0 + r, 180))
    turn = [(cx, cy, math.radians(a0 + 90 * k / CORNER_STEPS))
            for cx, cy, a0 in corners for k in range(CORNER_STEPS + 1)]
    text = "".join(f"(xy {cx + r * math.cos(t):.6f} {cy + r * math.sin(t):.6f})"
                   for cx, cy, t in turn)
    return sexpr.loads(f'(gr_poly (pts {text}) (layer "Edge.Cuts"))')


def _of_board(doc: list, layer: str) -> list[list]:
    return [n for n in doc if isinstance(n, list) and (sexpr.tag_of(n) or "").startswith("gr_")
            and layer in _layer_names(n)]


def drawn_lines(doc: list, layer: str) -> list[list]:
    """What is drawn on ``layer``, as pairs of points. KiCad keeps copper off the lines of
    ``Margin`` as off the board's edge."""
    out = []
    for node in map(_round_corners, _of_board(doc, layer) + footprint_edges(doc, layer)):
        path = _closed_shape(node)
        if path is not None:
            path = [*path, path[0]]
        elif (path := _open_path(node)) is not None and (mid := sexpr.first(node, "mid")):
            path = arc_points(path[0], (float(mid[1]), float(mid[2])), path[-1])
        out += [[a, b] for a, b in pairwise(path or [])]
    return out


def complete_outline(placed: PlacedBoard, doc: list) -> bool:
    """Give ``placed`` the outline KiCad cuts; ``False`` when it is not one closed shape, and
    then only its box is known."""
    extra = footprint_edges(doc)
    nodes = _of_board(doc, "Edge.Cuts") + extra
    if extra:
        placed.outline = _bbox([p for n in nodes for p in _graphic_points(n)])
    shape = closed_outline([_round_corners(n) for n in nodes]) if nodes else None
    if shape is None:
        return False
    placed.outline_polygon, placed.cutouts = shape
    return True
