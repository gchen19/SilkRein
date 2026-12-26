"""What a ``.kicad_mod`` draws, as the 3D-model check needs it.

:func:`read_outline` gives the courtyard box, the boxes the package itself may
fill, and whether the part has pins that go through the board. Boxes are in the
FOOTPRINT's frame: mm, +y DOWN. A 3D model's frame has +y UP
(:meth:`Box2.in_model_frame`); measured by exporting a board with an offset,
turned model through ``kicad-cli pcb export step``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.arc_geometry import arc_circle

_FRONT_COURTYARD = frozenset({"F.CrtYd"})
_GRAPHIC_TAGS = frozenset(
    {"fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc", "fp_curve"})

Point = tuple[float, float]


@dataclass(frozen=True)
class Box2:
    xmin: float
    xmax: float
    ymin: float
    ymax: float

    @property
    def extents(self) -> tuple[float, float]:
        return (max(0.0, self.xmax - self.xmin), max(0.0, self.ymax - self.ymin))

    def in_model_frame(self) -> Box2:
        """The same box with +y up, as a 3D model's coordinates have it."""
        return Box2(self.xmin, self.xmax, -self.ymax, -self.ymin)

    def holds(self, x: float, y: float) -> bool:
        return self.xmin <= x <= self.xmax and self.ymin <= y <= self.ymax


@dataclass(frozen=True)
class FootprintOutline:
    courtyard: Box2 | None
    """The box of the F.CrtYd graphics; None when the file draws none."""
    package: tuple[Box2, ...] = ()
    """The boxes a correct model may fill: the F.Fab outline (a body without
    its leads) and that outline with the pads (a body with them)."""
    through_board: bool = False
    """The part has pins or pegs that go into the board."""


def _box(points: list[Point]) -> Box2 | None:
    if not points:
        return None
    xs, ys = zip(*points, strict=True)
    return Box2(min(xs), max(xs), min(ys), max(ys))


def _point(node: list, tag: str) -> Point | None:
    child = sexpr.first(node, tag)
    if child is None or len(child) < 3:
        return None
    return float(child[1]), float(child[2])


def _legacy_arc_points(centre: Point, start: Point, degrees: float) -> list[Point]:
    """KiCad 5's ``(fp_arc (start CENTRE) (end START) (angle A))``."""
    dx, dy = start[0] - centre[0], start[1] - centre[1]

    def at(deg: float) -> Point:
        a = math.radians(deg)
        c, s = math.cos(a), math.sin(a)
        return centre[0] + dx * c - dy * s, centre[1] + dx * s + dy * c

    if degrees == 0 or (dx == 0 and dy == 0):
        return [start]
    half = arc_circle(at(0.0), at(degrees / 2), at(degrees))
    return [start, at(degrees), *(half.axis_extremes() if half else ())]


def _arc_points(node: list) -> list[Point]:
    start, mid, end = (_point(node, t) for t in ("start", "mid", "end"))
    angle = sexpr.value_of(node, "angle")
    if mid is None and angle is not None and start and end:
        return _legacy_arc_points(start, end, float(angle))
    drawn = [p for p in (start, mid, end) if p is not None]
    if len(drawn) == 3:
        circle = arc_circle(*drawn)
        if circle is not None:
            drawn += circle.axis_extremes()
    return drawn


def _graphic_points(node: list) -> list[Point]:
    """Points whose box is the box of one ``fp_*`` graphic's centreline (a
    curve's control points, which hold it)."""
    tag = sexpr.tag_of(node)
    if tag == "fp_arc":
        return _arc_points(node)
    if tag == "fp_circle":
        centre, edge = _point(node, "center"), _point(node, "end")
        if centre is None or edge is None:
            return []
        r = math.dist(centre, edge)
        return [(centre[0] - r, centre[1] - r), (centre[0] + r, centre[1] + r)]
    if tag in ("fp_poly", "fp_curve"):
        pts = sexpr.first(node, "pts") or []
        out = [(float(xy[1]), float(xy[2])) for xy in sexpr.find_all(pts, "xy")]
        for arc in sexpr.find_all(pts, "arc"):
            out += _arc_points(arc)
        return out
    return [p for p in (_point(node, "start"), _point(node, "end")) if p is not None]


def drawn_courtyard(doc: list, layers: frozenset[str] = _FRONT_COURTYARD) -> Box2 | None:
    """The box of the courtyard graphics on ``layers`` in a parsed footprint, of
    a library file or of a board, whatever primitive draws it."""
    return _box([
        p for node in doc
        if isinstance(node, list) and sexpr.tag_of(node) in _GRAPHIC_TAGS
        and str(sexpr.value_of(node, "layer")) in layers
        for p in _graphic_points(node)])


def _package_boxes(path: Path, doc: list) -> tuple[Box2, ...]:
    from silkrein.parts.authoring.footprint_resolver import drawn_extents
    from silkrein.parts.footprints.parse import parse_kicad_mod
    from silkrein.parts.threed.heights import _pad_bbox_local

    body = drawn_extents(parse_kicad_mod(path)).get("body_bbox")
    if body is None:
        return ()
    x0, y0, x1, y1 = body
    out = [Box2(x0, x1, y0, y1)]
    pads = _pad_bbox_local(doc)
    if pads is not None:
        out.append(Box2(min(x0, pads[0]), max(x1, pads[2]),
                        min(y0, pads[1]), max(y1, pads[3])))
    return tuple(out)


def _through_board(doc: list) -> bool:
    """A drilled pad that is not a thermal via of a surface-mount land."""
    pads = [p for p in sexpr.find_all(doc, "pad") if len(p) > 2]
    surface = {str(p[1]) for p in pads if str(p[2]) in ("smd", "connect")}
    return any(
        str(p[2]) == "np_thru_hole"
        or (str(p[2]) == "thru_hole" and str(p[1]) not in surface)
        for p in pads)


def _load(path: Path) -> list:
    """The parsed footprint. Raises ``OSError`` / ``ValueError``."""
    try:
        doc = sexpr.load(path)
    except OSError:
        raise
    except Exception as exc:              # the parser's own error types vary
        msg = f"not a readable footprint: {exc}"
        raise ValueError(msg) from exc
    if sexpr.tag_of(doc) not in ("footprint", "module"):
        msg = "not a footprint file"
        raise ValueError(msg)
    return doc


def courtyard_box(kicad_mod_path: Path | str) -> Box2 | None:
    """The box of every F.CrtYd graphic, whatever primitive draws it."""
    return drawn_courtyard(_load(Path(kicad_mod_path)))


def read_outline(kicad_mod_path: Path | str) -> FootprintOutline:
    path = Path(kicad_mod_path)
    doc = _load(path)
    return FootprintOutline(
        courtyard=drawn_courtyard(doc),
        package=_package_boxes(path, doc),
        through_board=_through_board(doc))


__all__ = ["Box2", "FootprintOutline", "courtyard_box", "drawn_courtyard", "read_outline"]
