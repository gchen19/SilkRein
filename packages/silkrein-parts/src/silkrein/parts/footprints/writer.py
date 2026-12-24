"""A footprint in memory, and KiCad's ``.kicad_mod`` text for it (#600).

Only what the generators draw: pads, lines, circles, filled polygons and texts. The text
follows KiCad's published file format
(https://dev-docs.kicad.org/en/file-formats/sexpr-footprint/), in the version KiCad 9 and
10 both read. No identifiers are written, so one part always gives the same file; KiCad
adds its own when it saves one.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, NamedTuple

from silkrein.core.sexpr import quote

FORMAT_VERSION = 20241229
#: A rounded pad's corner: this share of its short side, and never more than so many mm.
CORNER_RATIO, MAX_CORNER_MM = 0.25, 0.25


class Point(NamedTuple):
    x: float
    y: float


def _point(value: Sequence[float] | float) -> Point:
    """A pair, or one number for both sides of a square."""
    if isinstance(value, int | float):
        return Point(float(value), float(value))
    x, y = value
    return Point(float(x), float(y))


def number(value: float) -> str:
    """As KiCad writes it: at most six decimals, no trailing zeros, no minus zero."""
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def _xy(word: str, p: Point) -> str:
    return f"({word} {number(p.x)} {number(p.y)})"


def _at(p: Point, rotation: float) -> str:
    turned = f" {number(rotation)}" if rotation else ""
    return f"(at {number(p.x)} {number(p.y)}{turned})"


def _stroke(width: float) -> str:
    return f"(stroke (width {number(width)}) (type solid))"


def _corners(points: Iterable[Point]) -> str:
    return f"(pts {' '.join(_xy('xy', p) for p in points)})"


@dataclass
class Line:
    start: Point
    end: Point
    layer: str
    width: float

    def __post_init__(self) -> None:
        self.start, self.end = _point(self.start), _point(self.end)

    def text(self) -> str:
        return (f"(fp_line {_xy('start', self.start)} {_xy('end', self.end)} "
                f"{_stroke(self.width)} (layer {quote(self.layer)}))")


@dataclass
class Circle:
    center: Point
    radius: float
    layer: str
    width: float

    def __post_init__(self) -> None:
        self.center = _point(self.center)

    def text(self) -> str:
        edge = Point(self.center.x + self.radius, self.center.y)
        return (f"(fp_circle {_xy('center', self.center)} {_xy('end', edge)} "
                f"{_stroke(self.width)} (fill no) (layer {quote(self.layer)}))")


@dataclass
class Polygon:
    """Filled. Without a layer it is a primitive of a custom pad."""
    nodes: list[Point]
    layer: str = ""
    width: float = 0.0

    def __post_init__(self) -> None:
        self.nodes = [_point(p) for p in self.nodes]

    def text(self) -> str:
        return (f"(fp_poly {_corners(self.nodes)} {_stroke(self.width)} (fill yes) "
                f"(layer {quote(self.layer)}))")

    def primitive(self) -> str:
        return f"(gr_poly {_corners(self.nodes)} (width {number(self.width)}) (fill yes))"


@dataclass
class Text:
    """``kind`` is ``reference``, ``value`` or ``user``."""
    kind: str
    content: str
    at: Point
    layer: str
    rotation: float = 0.0
    size: Point | float = 1.0
    thickness: float = 0.15

    def __post_init__(self) -> None:
        self.at, self.size = _point(self.at), _point(self.size)

    def text(self) -> str:
        head = f"fp_text user {quote(self.content)}" if self.kind == "user" else (
            f"property {quote(self.kind.capitalize())} {quote(self.content)}")
        # a property has its angle written out, 0 as well
        at = f"(at {number(self.at.x)} {number(self.at.y)} {number(self.rotation)})"
        return (f"({head} {at} (layer {quote(self.layer)}) "
                f"(effects (font {_xy('size', self.size)} "
                f"(thickness {number(self.thickness)}))))")


@dataclass
class Pad:
    TYPE_SMT: ClassVar[str] = "smd"
    TYPE_THT: ClassVar[str] = "thru_hole"
    TYPE_NPTH: ClassVar[str] = "np_thru_hole"
    SHAPE_RECT: ClassVar[str] = "rect"
    SHAPE_ROUNDRECT: ClassVar[str] = "roundrect"
    SHAPE_CIRCLE: ClassVar[str] = "circle"
    SHAPE_OVAL: ClassVar[str] = "oval"
    SHAPE_CUSTOM: ClassVar[str] = "custom"
    LAYERS_SMT: ClassVar[tuple[str, ...]] = ("F.Cu", "F.Mask", "F.Paste")
    LAYERS_THT: ClassVar[tuple[str, ...]] = ("*.Cu", "*.Mask")

    number: str
    type: str
    shape: str
    at: Point
    size: Point
    layers: Sequence[str]
    rotation: float = 0.0
    drill: float | Sequence[float] | None = None        # a pair is a slot
    corner_ratio: float | None = None                   # None: as the constants above say
    primitives: list[Polygon] = field(default_factory=list)
    kicad_property: str | None = None                   # pad_prop_heatsink, ...
    solder_mask_margin: float | None = None
    solder_paste_margin: float | None = None
    pinfunction: str = ""       # not written: KiCad keeps it on boards, not in libraries

    def __post_init__(self) -> None:
        self.number = str(self.number)
        self.at, self.size = _point(self.at), _point(self.size)
        if min(self.size) <= 0:
            msg = f"pad {self.number!r} has the size {self.size.x:g} x {self.size.y:g} mm"
            raise ValueError(msg)
        if self.shape not in {"rect", "roundrect", "circle", "oval", "custom"}:
            msg = f"pad {self.number!r} has the unknown shape {self.shape!r}"
            raise ValueError(msg)
        if self.shape == self.SHAPE_OVAL and self.size.x == self.size.y:
            self.shape = self.SHAPE_CIRCLE
        if (self.type == self.TYPE_SMT) != (self.drill is None):
            msg = f"pad {self.number!r} is {self.type} and its drill is {self.drill}"
            raise ValueError(msg)

    def _corner(self) -> float:
        if self.corner_ratio is not None:
            return self.corner_ratio
        return min(CORNER_RATIO, MAX_CORNER_MM / min(self.size))

    def text(self) -> str:
        out = [f"(pad {quote(self.number)} {self.type} {self.shape}",
               _at(self.at, self.rotation), _xy("size", self.size)]
        if self.drill is not None:
            hole = _point(self.drill)
            out.append(f"(drill {number(hole.x)})" if hole.x == hole.y else
                       f"(drill oval {number(hole.x)} {number(hole.y)})")
        if self.kicad_property:
            out.append(f"(property {self.kicad_property})")
        out.append(f"(layers {' '.join(map(quote, self.layers))})")
        if self.shape == self.SHAPE_ROUNDRECT:
            out.append(f"(roundrect_rratio {number(self._corner())})")
        out += [f"({word} {number(value)})" for word, value in (
            ("solder_mask_margin", self.solder_mask_margin),
            ("solder_paste_margin", self.solder_paste_margin)) if value is not None]
        if self.shape == self.SHAPE_CUSTOM:
            out.append("(options (clearance outline) (anchor circle))")
            out.append(f"(primitives {' '.join(p.primitive() for p in self.primitives)})")
        return " ".join(out) + ")"


Node = Line | Circle | Polygon | Text | Pad


def poly_lines(points: Sequence[Sequence[float]], *, layer: str, width: float) -> list[Line]:
    """The lines from each point to the next."""
    return [Line(_point(a), _point(b), layer, width)
            for a, b in zip(points, points[1:], strict=False)]


def rect_lines(start: Sequence[float], end: Sequence[float], *, layer: str,
               width: float) -> list[Line]:
    (x0, y0), (x1, y1) = start, end
    return poly_lines([(x0, y0), (x0, y1), (x1, y1), (x1, y0), (x0, y0)],
                      layer=layer, width=width)


def pad_row(count: int, first: int, *, start: Sequence[float], step: Sequence[float],
            shape: str, type: str, **pad: object) -> list[Pad]:  # noqa: A002  KiCad's word
    """``count`` like pads in a line, numbered from ``first``. A plated pad 1 is a rounded
    rectangle among round ones, so that it can be told on the board."""
    (x, y), (dx, dy) = start, step
    return [Pad(number=str(first + i), type=type,
                shape="roundrect" if type == Pad.TYPE_THT and first + i == 1 else shape,
                at=Point(x + i * dx, y + i * dy), **pad) for i in range(count)]


@dataclass
class Footprint:
    name: str
    description: str = ""
    tags: str = ""
    attribute: str | None = None                        # "smd" or "through_hole"
    nodes: list[Node] = field(default_factory=list)
    zones: list[str] = field(default_factory=list)      # rule areas, as KiCad's text
    notes: list[str] = field(default_factory=list)      # for the caller; never in the file

    def append(self, node: Node) -> None:
        self.nodes.append(node)

    def extend(self, nodes: Iterable[Node]) -> None:
        self.nodes.extend(nodes)

    def of(self, kind: type[Node]) -> Iterator[Node]:
        return (n for n in self.nodes if isinstance(n, kind))

    def text(self) -> str:
        """The ``.kicad_mod`` file. A name, value or reference the generator did not draw
        gets KiCad's own default when it is loaded."""
        head = [f"(version {FORMAT_VERSION})", '(generator "silkrein")', '(layer "F.Cu")']
        head += [f"({word} {quote(value)})" for word, value in (
            ("descr", self.description), ("tags", self.tags)) if value]
        if self.attribute:
            head.append(f"(attr {self.attribute})")
        order = (Text, Line, Circle, Polygon, Pad)
        body = [n.text() for kind in order for n in self.of(kind)]
        lines = "\n".join(f"\t{line}" for line in [*head, *body, *self.zones])
        return f"(footprint {quote(self.name)}\n{lines}\n)\n"

    def write(self, path: Path | str) -> Path:
        path = Path(path)
        path.write_text(self.text(), encoding="utf-8")
        return path


__all__ = [
    "Circle", "Footprint", "Line", "Node", "Pad", "Point", "Polygon", "Text", "pad_row",
    "poly_lines", "rect_lines",
]
