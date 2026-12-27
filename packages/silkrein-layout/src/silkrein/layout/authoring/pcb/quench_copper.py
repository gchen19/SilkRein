"""The copper of a board that no part carries with it, for the placement repair loop (#908):
tracks, vias, and copper drawn as graphics. :mod:`quench_legality` keeps a moved part off it.

* A curve becomes straight runs that stray from it by at most :data:`CURVE_ERR_MM`, and the
  runs are drawn that much wider, so the shape read here always covers the copper.
* ``gr_*`` graphics on a copper layer are read with their net, and so is what a footprint
  draws on one (``fp_*``, or a visible text). No move of the footprint is checked for that
  copper, so :mod:`quench_board` keeps such a footprint in place.
* The outline of a text's letters is not worked out. A text is a box that is larger than
  the text in any of KiCad's own letters; a text variable is measured as it is written.
* :attr:`Track.over` says how much of a piece may be no copper, so that a part near a text
  is not taken to touch it already.

Zones are not read: KiCad fills them again round the part's new place.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _extract_net_id, _num, _parse_at
from silkrein.core.copper_geometry import _expand_copper, _is_filled, _Reader, _stroke_width
from silkrein.core.copper_raster import arc_points

from .footprint_geom import _rotate2
from .placement_board import _graphic_points, _layer_names

Point = tuple[float, float]
Item = tuple[int, ...]           # where in the file: (n,), or (n, m) inside a footprint

CURVE_ERR_MM = 0.005
_CURVED = 2 * CURVE_ERR_MM       # a run inside its curve, drawn wider by as much again
_TEXT_TAGS = ("gr_text", "fp_text", "property")
# Of a text's size: a letter with the space after it (KiCad's widest is 1.3), and a line.
_LETTER, _LINE = 1.4, 1.7


@dataclass(frozen=True)
class Track:
    """A straight piece of copper: a line grown by ``half_width``. A via is a point. The
    pieces of one arc, or of one drawing, share their ``item``."""
    net: str
    start: Point
    end: Point
    half_width: float
    layers: tuple[str, ...]              # ("*.Cu",) for a via through the board
    item: Item = ()
    drill: float = 0.0                   # of a via
    over: float = 0.0                    # how much wider it may be than the copper
    drawn: bool = False                  # a graphic, and no track or via


@dataclass(frozen=True)
class Area:
    """The inside of a filled drawing. Its border is in the tracks of the same ``item``."""
    corners: tuple[Point, ...]
    item: Item


def _xy(node: list, key: str) -> Point | None:
    v = sexpr.first(node, key)
    return (_num(v[1]), _num(v[2])) if v is not None and len(v) >= 3 else None


def net_of(node: list, net_names: dict, name_to_id: dict) -> str:
    """The net a piece of copper names, ``""`` for none."""
    nid = _extract_net_id(node, name_to_id)
    return net_names.get(nid or 0, "") if nid else ""


# --- tracks and vias ----------------------------------------------------------

def read_tracks(root: list, net_names: dict, name_to_id: dict) -> list[Track]:
    out: list[Track] = []
    for i, node in enumerate(root):
        tag = sexpr.tag_of(node) if isinstance(node, list) else None
        if tag not in ("segment", "arc", "via"):
            continue
        net = net_of(node, net_names, name_to_id)
        if tag == "via":
            if (at := _xy(node, "at")) is not None:
                out.append(_via(node, net, at, (i,)))
            continue
        half, over = _num(sexpr.value_of(node, "width", 0.0)) / 2, 0.0
        pts = [p for k in ("start", "mid", "end") if (p := _xy(node, k))]
        if tag == "arc" and len(pts) == 3:
            pts, half, over = arc_points(*pts, CURVE_ERR_MM), half + CURVE_ERR_MM, _CURVED
        layers = tuple(_layer_names(node))
        out.extend(Track(net, a, b, half, layers, (i,), over=over) for a, b in pairwise(pts))
    return out


def _via(node: list, net: str, at: Point, item: Item) -> Track:
    ends = tuple(ly for ly in _layer_names(node) if ly.endswith(".Cu"))
    # a blind via names its two ends; what lies between is not worth guessing
    through = not ends or {"F.Cu", "B.Cu"} <= set(ends)
    return Track(net, at, at, _num(sexpr.value_of(node, "size", 0.0)) / 2,
                 ("*.Cu",) if through else ends, item,
                 drill=_num(sexpr.value_of(node, "drill", 0.0) or 0.0))


# --- drawings -----------------------------------------------------------------

def _hidden(node: list) -> bool:
    for where in (node, sexpr.first(node, "effects") or []):
        hide = sexpr.first(where, "hide")
        if hide is not None:
            return len(hide) < 2 or sexpr._sym(hide[1]) != "no"
        if any(sexpr._sym(a) == "hide" for a in where[1:]):
            return True
    return False


def draws_copper(node) -> bool:
    """Is ``node`` a visible drawing on a copper layer?"""
    tag = (sexpr.tag_of(node) or "") if isinstance(node, list) else ""
    if not (tag.startswith(("gr_", "fp_")) or tag == "property"):
        return False
    return any(ly.endswith(".Cu") for ly in _layer_names(node)) \
        and not (tag in _TEXT_TAGS and _hidden(node))


def read_drawings(root: list, net_names: dict,
                  name_to_id: dict) -> tuple[list[Track], list[Area]]:
    """Every drawing on a copper layer, the board's own and each footprint's."""
    reader = _Reader(root, CURVE_ERR_MM)
    tracks: list[Track] = []
    areas: list[Area] = []

    def add(node: list, tf: Callable[[float, float], Point], item: Item) -> None:
        layers = tuple(_expand_copper(_layer_names(node), reader.copper))
        if not layers:
            return
        net = net_of(node, net_names, name_to_id)
        for run, half, filled, over in _runs(node, tf, reader, layers[0]):
            tracks.extend(Track(net, a, b, half, layers, item, over=over, drawn=True)
                          for a, b in pairwise(run))
            if filled:
                areas.append(Area(tuple(run[:-1]), item))

    for i, node in enumerate(root):
        if draws_copper(node):
            add(node, lambda x, y: (x, y), (i,))
        elif isinstance(node, list) and sexpr.tag_of(node) == "footprint":
            for j, child in enumerate(node):
                if draws_copper(child):
                    add(child, _board_frame(node), (i, j))
    return tracks, areas


def _board_frame(footprint: list) -> Callable[[float, float], Point]:
    fx, fy, rot = _parse_at(footprint)

    def tf(x: float, y: float) -> Point:
        dx, dy = _rotate2(x, y, rot)
        return fx + dx, fy + dy
    return tf


_Run = tuple[list[Point], float, bool, float]


def _runs(node: list, tf, reader: _Reader, layer: str) -> list[_Run]:
    """The pen strokes of a drawing in board coordinates, each ``(points, half width,
    closed and filled, over)``. Never empty for a drawing with a place."""
    tag = sexpr.tag_of(node) or ""
    if tag in _TEXT_TAGS:
        return [(_closed(_text_box(node, tf)), 0.0, True, math.inf)]
    reader.graphic(node, tf)
    shapes = reader.shapes[layer]["graphics"]
    for kinds in reader.shapes.values():
        kinds["graphics"] = []
    grow, over = (CURVE_ERR_MM, _CURVED) if tag.endswith(("arc", "circle", "curve")) \
        or _arc_edges(node) else (0.0, 0.0)
    out = [(list(s.args[:2]), s.args[2] / 2 + grow, False, over)
           for s in shapes if s.op == "capsule"]
    out += [(_closed(list(s.args[0])), grow, True, over) for s in shapes if s.op == "poly"]
    return out or _boxed(node, tf)


def _closed(pts: list[Point]) -> list[Point]:
    return [*pts, pts[0]] if pts else []


def _arc_edges(node: list) -> bool:
    return any(isinstance(c, list) and sexpr.tag_of(c) == "arc"
               for c in sexpr.first(node, "pts") or [])


def _boxed(node: list, tf) -> list[_Run]:
    """A drawing of a kind the reader does not know (a text box): the box of its points."""
    pts = _graphic_points(node)
    if not pts:
        return []
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    box = [tf(x, y) for x, y in ((min(xs), min(ys)), (max(xs), min(ys)),
                                 (max(xs), max(ys)), (min(xs), max(ys)))]
    return [(_closed(box), _stroke_width(node) / 2, not _open_line(node), math.inf)]


def _open_line(node: list) -> bool:
    return (sexpr.tag_of(node) or "")[3:] in ("line", "arc", "curve") and not _is_filled(node)


def _text_box(node: list, tf) -> list[Point]:
    """The corners of a box round a text. One that is not centred on its anchor may lie on
    any side of it: KiCad turns a text that would stand on its head."""
    x, y, angle = _parse_at(node)
    lines = str(node[1] if sexpr.tag_of(node) == "gr_text" else node[2]).split("\n")
    effects = sexpr.first(node, "effects") or []
    font = sexpr.first(effects, "font") or []
    size = max((_num(v) for v in (sexpr.first(font, "size") or [])[1:]), default=1.0)
    pen = _num(sexpr.value_of(font, "thickness", 0.0) or 0.0) or 0.2 * size
    reach = 1.0 if sexpr.first(effects, "justify") is not None else 0.5
    w = reach * (max(map(len, lines)) * _LETTER * size + pen)
    h = reach * (len(lines) * _LINE * size + pen)
    ox, oy = tf(x, y)
    return [(ox + dx, oy + dy) for dx, dy in (
        _rotate2(u, v, angle) for u, v in ((-w, -h), (w, -h), (w, h), (-w, h)))]
