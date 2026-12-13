"""A pad's copper as a clearance guard must read it — its rectangle, and for a
``custom`` pad the ``(primitives …)`` drawn round the anchor (SR-3462).

:mod:`silkroute.core.pad_rect` reads a pad as its ``(size w h)`` rectangle. That
is exact for ``rect`` and an outer bound for ``roundrect`` / ``oval`` /
``circle``. For a ``custom`` pad it is neither: ``(size …)`` is only the ANCHOR
and the primitives reach past it. Measured against KiCad 10's DRC (the
``actual`` gap from 0.3 mm vias round every pad of
``Package_DFN_QFN:UDFN-4-1EP_1x1mm_P0.65mm_EP0.48x0.48mm``, footprint at 0 / 90
/ 180 / 270 / 45, F.Cu and B.Cu): the anchor rectangle reads up to 0.25 mm MORE
gap than there is.

:class:`PadCopper` is the reading that closes it:

* a pad that is not ``custom`` is its :class:`~silkroute.core.pad_rect.PadRect`
  — the same numbers as before, to the bit;
* a ``custom`` pad is its anchor (a rectangle, or a circle of diameter ``w``
  for ``(anchor circle)``) **∪ each primitive**, and the distance to it is the
  smallest of the distances to those pieces. The primitives are the shapes
  :func:`silkroute.core.copper_geometry.pad_primitive_shapes` builds — the same
  ones the copper reader draws — in the pad's own frame: origin at the pad's
  centre, turned by the pad's ABSOLUTE file angle, nothing negated on the back
  side (a back-side footprint is stored already mirrored, primitives included).

It is the copper itself, not a bounding box: a via is refused off a custom pad
exactly when its ring is within the clearance of the anchor or of a primitive,
so a refusal still names a real violation. Against DRC (1195 via/pad pairs over
ten primitive kinds, 5916 more on the UDFN-4): polygon, line, rectangle and
filled-circle primitives agree to the four decimals DRC prints; a stroked arc
or circle outline reads up to 0.001 mm MORE gap than DRC (KiCad polygonises it
a hair outside the curve) and a bezier up to 0.0024 mm less. Treat 0.002 mm as
the tolerance on the unsafe side.

Two more forms leave the ``(size w h)`` rectangle at the pad's position, and
are read as their copper too (SR-3503):

* a pad whose drill carries an ``(offset dx dy)`` has its SHAPE moved off its
  position by it, in the pad's frame. ``rect`` is centred on the shape
  (:func:`~silkroute.core.pad_rect.pad_shape_offset`), and a custom pad's
  primitives move with it;
* a ``trapezoid`` with a non-zero ``(rect_delta dx dy)`` is its four-corner
  polygon, ``outline`` — one pair of sides is ``delta / 2`` longer at each
  corner than ``(size …)`` says, the other pair leans. Without a delta it is
  the rectangle, as before.

Against DRC (hand-written pads, footprint at 0 / 90 / 180 / 270 / 45, F.Cu and
B.Cu, as written and after KiCad rewrites the file): the rectangle at the pad's
position reads up to the whole offset, or ``rect_delta / 2``, MORE gap than
there is; this reading agrees with DRC to its four printed decimals on ``rect``
and ``trapezoid`` pads and stays on the safe side on the rounded ones.

What it does not read is named: ``PadCopper.unread`` lists primitive kinds the
reader does not know.
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

from . import sexpr
from .copper_geometry import Shape, pad_primitive_shapes, rect_delta, trapezoid_corners
from .pad_rect import PadRect, iter_file_pad_rects, parse_at

__all__ = ["PadCopper", "file_pad_copper", "iter_file_pad_copper", "shape_distance"]


def _segment_distance(x: float, y: float, a, b) -> float:
    ax, ay = a
    dx, dy = b[0] - ax, b[1] - ay
    span = dx * dx + dy * dy
    t = 0.0 if span <= 0.0 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / span))
    return math.hypot(x - (ax + t * dx), y - (ay + t * dy))


def _inside(x: float, y: float, pts) -> bool:
    """Even-odd point-in-polygon."""
    hit = False
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True):
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            hit = not hit
    return hit


def shape_distance(shape: Shape, x: float, y: float) -> float:
    """Distance from ``(x, y)`` to a ``circle`` / ``capsule`` / ``poly``
    :class:`~silkroute.core.copper_geometry.Shape`; 0 inside it or on its edge."""
    if shape.op == "circle":
        cx, cy, r = shape.args
        return max(math.hypot(x - cx, y - cy) - r, 0.0)
    if shape.op == "capsule":
        a, b, width = shape.args
        return max(_segment_distance(x, y, a, b) - width / 2.0, 0.0)
    if shape.op == "poly":
        pts = list(shape.args[0])
        if _inside(x, y, pts):
            return 0.0
        return min(_segment_distance(x, y, a, b)
                   for a, b in zip(pts, pts[1:] + pts[:1], strict=True))
    raise ValueError(shape.op)


@dataclass(frozen=True)
class PadCopper:
    """One pad's copper in board coordinates.

    ``rect`` is the ``(size w h)`` rectangle exactly as
    :mod:`~silkroute.core.pad_rect` reads it, centred on the pad's shape (drill
    offset applied) — the whole pad unless ``shape`` is ``custom``, where it is
    the anchor and ``primitives`` holds the rest, or ``outline`` is set.
    """

    rect: PadRect
    shape: str = "rect"
    primitives: tuple[Shape, ...] = ()
    #: a ``custom`` pad's ``(options (anchor circle))``: the anchor is the
    #: circle of diameter ``rect.w``, not the rectangle
    anchor_circle: bool = False
    #: primitive kinds the reader did not understand, ``{kind: count}`` — their
    #: copper is NOT in ``primitives``
    unread: tuple[tuple[str, int], ...] = ()
    #: a ``trapezoid`` with a ``rect_delta``: its four corners, board mm. When
    #: set this polygon IS the copper and ``rect`` is not a bound on it (SR-3503)
    outline: tuple[tuple[float, float], ...] = ()

    @property
    def is_custom(self) -> bool:
        return self.shape == "custom"

    def _outline_distance(self, x: float, y: float) -> float:
        return shape_distance(Shape("poly", (list(self.outline),)), x, y)

    def anchor_distance(self, x: float, y: float) -> float:
        if self.anchor_circle:
            return max(math.hypot(x - self.rect.cx, y - self.rect.cy)
                       - self.rect.w / 2.0, 0.0)
        return self.rect.distance(x, y)

    def distance(self, x: float, y: float) -> float:
        """Distance from ``(x, y)`` to the pad's copper; 0 on or inside it. A
        circle of radius ``r`` centred there has ``distance - r`` of gap."""
        if self.outline:
            return self._outline_distance(x, y)
        if not self.is_custom:
            return self.rect.distance(x, y)
        d = self.anchor_distance(x, y)
        for shape in self.primitives:
            if d <= 0.0:
                break
            d = min(d, shape_distance(shape, x, y))
        return d

    def within_reach(self, x: float, y: float, reach: float) -> bool:
        """Is ``(x, y)`` within ``reach`` of the pad's copper? The guard's rule
        (:meth:`PadRect.within_reach`), over the anchor and every primitive, or
        over a trapezoid's outline."""
        if self.outline:
            return self._outline_distance(x, y) <= reach
        if not self.is_custom:
            return self.rect.within_reach(x, y, reach)
        return self.distance(x, y) <= reach


def file_pad_copper(fp_at: tuple[float, float, float], pad: list, rect: PadRect) -> PadCopper:
    """The copper of one pad node, given its footprint's ``(at fx fy F)`` and
    the :class:`PadRect` already read for it (by
    :func:`~silkroute.core.pad_rect.iter_file_pad_rects`, so centred on the
    shape: a trapezoid's corners are laid round ``rect.cx, rect.cy``)."""
    shape = str(sexpr._sym(pad[3]) or pad[3]) if len(pad) > 3 else "rect"
    if shape == "trapezoid":
        delta = rect_delta(pad)
        if delta[0] or delta[1]:
            return PadCopper(rect, shape, outline=tuple(trapezoid_corners(
                rect.cx, rect.cy, rect.w, rect.h, delta, rect.angle_deg)))
    if shape != "custom":
        return PadCopper(rect, shape)
    opts = sexpr.first(pad, "options")
    anchor = sexpr.value_of(opts, "anchor", "circle") if opts is not None else "circle"
    shapes, unread = pad_primitive_shapes(pad, fp_at)
    return PadCopper(rect, shape, tuple(shapes),
                     str(sexpr._sym(anchor) or anchor) == "circle",
                     tuple(sorted(unread.items())))


def iter_file_pad_copper(doc) -> Iterator[tuple[list, list, PadCopper]]:
    """``(footprint node, pad node, PadCopper)`` for every pad
    :func:`~silkroute.core.pad_rect.iter_file_pad_rects` yields."""
    for fp, pad, rect in iter_file_pad_rects(doc):
        yield fp, pad, file_pad_copper(parse_at(fp), pad, rect)
