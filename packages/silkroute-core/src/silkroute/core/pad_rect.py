"""Where a pad's copper is, read off a ``.kicad_pcb`` — one transform, one place.

A board file gives a footprint ``(at fx fy F)`` and each pad ``(at px py A)``
with ``(size w h)``. Measured against KiCad 10's DRC (the ``actual`` clearance
it reports from eight vias round a 0.6 x 1.6 mm pad, SR-3442), for footprints at
0 / 90 / 180 / 270 / 45, pad angles 0 / 30 / 90 / F / F + 90, on F.Cu and B.Cu,
as written by hand and as rewritten by KiCad's own writer:

* the pad's **centre** is ``(fx, fy) + R(-F) · (px, py)`` — KiCad's frame is
  y-down, so a positive angle turns clockwise on screen. A back-side footprint
  is stored already mirrored: the same expression holds, nothing is negated;
* the pad's **angle is absolute**. ``A`` already includes the footprint's
  rotation (KiCad and our emitter both write ``A = F + the pad's own angle``),
  so the rectangle's corners are ``centre + R(-A) · (±w/2, ±h/2)``. ``F`` must
  NOT be added again: ``(F + A) % 180`` reads every pad of a quarter-turned
  footprint with its width and height exchanged (SR-3442).

All 42 rectangle cases agree with DRC to its four printed decimals under that
reading; ``F + A`` is off by up to 0.5 mm on that pad.

A ``roundrect`` / ``oval`` / ``circle`` pad lies inside its ``(size w h)``
rectangle at the same angle, so treating it as that rectangle can only report
a smaller gap than the true one (DRC: 0 to 0.12 mm larger on the probe) — the
safe direction for a clearance guard. A ``custom`` pad is NOT bounded by it:
``(size …)`` is only its anchor and the ``(primitives …)`` copper reaches
further (0.25 mm on a UDFN-4 corner pad, SR-3462). This module does not read
primitives: :mod:`silkroute.core.pad_copper` does, and is what a clearance
guard should iterate.

The rectangle is NOT always centred on the pad's ``(at …)``. A pad whose drill
carries ``(offset dx dy)`` — ``(drill 0.3 (offset 0.4 0))``, or ``(drill (offset
…))`` on an SMD pad — has its hole (and its position) at ``(at …)`` and its
SHAPE moved by the offset, written in the pad's own frame: the shape's centre
is ``pad position + R(-A) · (dx, dy)`` (SR-3503; DRC ``actual`` on 0.3 mm vias
round such pads, 0 / 90 / 180 / 270 / 45, both sides: the rectangle at the pad
position reads up to the whole offset MORE gap than there is, the one at the
shape centre agrees to the four decimals). :func:`pad_shape_offset` reads it,
:func:`file_pad_rect` takes it and :func:`iter_file_pad_rects` applies it, so
``PadRect.cx, cy`` is where the COPPER is centred; a caller that wants the hole
reads the pad's ``(at …)``. A ``trapezoid`` with a ``rect_delta`` is one more
shape its ``(size w h)`` rectangle does not bound (one side is ``delta / 2``
wider at each corner); like the custom pad it is read by ``pad_copper``. A
reader that wants a BOX rather than the copper (an extent, a keep-out, a hull)
hands :func:`file_pad_rect` the pad's :func:`pad_rect_delta` and gets the
smallest rectangle at the pad's angle that holds the trapezoid (SR-3531).

The CIRCUIT model is a different frame and does not use this module: a catalog
pad there is footprint-local at 0° and the emitter adds the rotation
(``pcb.footprint_geom._rect_aabb``).
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

from . import sexpr

__all__ = ["PadRect", "file_pad_rect", "iter_file_pad_rects", "pad_rect_delta",
           "pad_shape_offset", "parse_at", "trapezoid_bound"]

#: An angle this close to a multiple of 90° is that multiple (file angles are
#: printed with a few decimals; 1e-6° moves a 10 mm pad's corner by 0.2 nm).
_ANGLE_EPS_DEG = 1e-6


def _num(v) -> float:
    return float(v) if isinstance(v, (int, float)) else float(str(v))


def parse_at(node) -> tuple[float, float, float]:
    """``(x, y, angle)`` of a node's ``(at X Y [ANGLE])`` child; zeros when it
    has none (the reading of ``analysis.pdn_parse._parse_at``)."""
    at = sexpr.first(node, "at")
    if at is None or len(at) < 3:
        return 0.0, 0.0, 0.0
    return _num(at[1]), _num(at[2]), (_num(at[3]) if len(at) >= 4 else 0.0)


def pad_shape_offset(pad) -> tuple[float, float]:
    """``(dx, dy)`` of a pad node's ``(drill … (offset dx dy))`` — how far the
    pad's SHAPE is moved off its position, in the pad's own frame; ``(0, 0)``
    when the pad has no drill node or no offset in it (SR-3503)."""
    drill = sexpr.first(pad, "drill")
    off = sexpr.first(drill, "offset") if drill is not None else None
    if off is None or len(off) < 3:
        return 0.0, 0.0
    return _num(off[1]), _num(off[2])


def pad_rect_delta(pad) -> tuple[float, float]:
    """``(dx, dy)`` of a ``trapezoid`` pad node's ``(rect_delta dx dy)``;
    ``(0, 0)`` for any other shape (KiCad reads the delta of a trapezoid only)
    or without one (SR-3503)."""
    if len(pad) <= 3 or str(sexpr._sym(pad[3]) or pad[3]) != "trapezoid":
        return 0.0, 0.0
    d = sexpr.first(pad, "rect_delta")
    if d is None or len(d) < 3:
        return 0.0, 0.0
    return _num(d[1]), _num(d[2])


def trapezoid_bound(size: tuple[float, float],
                    delta: tuple[float, float]) -> tuple[float, float]:
    """The ``(w, h)`` of the smallest rectangle, at the pad's own angle and on
    its shape centre, that holds a trapezoid of ``(size w h)`` and
    ``(rect_delta dx dy)``: ``dx`` makes one vertical side ``|dx|`` longer
    (``|dx| / 2`` at each corner) and ``dy`` one horizontal side — the corners
    of :func:`silkroute.core.copper_geometry.trapezoid_corners`, DRC-measured
    in SR-3503. ``size`` itself when the delta is zero."""
    return (float(size[0]) + abs(float(delta[1])),
            float(size[1]) + abs(float(delta[0])))


def _unit(angle_deg: float) -> tuple[float, float]:
    """``(cos, sin)`` of ``angle_deg``, exact at multiples of 90° so that an
    axis-aligned pad keeps exactly its file size."""
    q = angle_deg / 90.0
    if abs(q - round(q)) * 90.0 < _ANGLE_EPS_DEG:
        return ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[round(q) % 4]
    t = math.radians(angle_deg)
    return math.cos(t), math.sin(t)


@dataclass(frozen=True)
class PadRect:
    """A pad's ``(size w h)`` rectangle in board coordinates.

    ``angle_deg`` is the ABSOLUTE angle, exactly as a board file stores it on
    the pad. Exact for a ``rect`` pad, an outer bound for the rounded shapes,
    and only the anchor of a ``custom`` one (SR-3462). ``cx, cy`` is the centre
    of the SHAPE: the pad's position plus its drill offset, when the reader
    was given one (SR-3503).
    """

    cx: float
    cy: float
    w: float
    h: float
    angle_deg: float = 0.0

    def to_local(self, x: float, y: float) -> tuple[float, float]:
        """A board point in the pad's own frame (origin at the pad centre, axes
        along its width and height)."""
        c, s = _unit(self.angle_deg)
        dx, dy = x - self.cx, y - self.cy
        # corners are centre + R(-A)·local, so local = R(+A)·(board offset)
        return dx * c - dy * s, dx * s + dy * c

    def corners(self) -> list[tuple[float, float]]:
        """The four corners in board coordinates, in drawing order."""
        c, s = _unit(self.angle_deg)
        hw, hh = self.w / 2.0, self.h / 2.0
        return [(self.cx + u * c + v * s, self.cy - u * s + v * c)
                for u, v in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))]

    def aabb_half(self) -> tuple[float, float]:
        """Half-extents of the axis-aligned box round the rectangle: exactly
        ``(w/2, h/2)`` or ``(h/2, w/2)`` at a multiple of 90°, the true
        bounding box of the turned rectangle otherwise."""
        c, s = _unit(self.angle_deg)
        return ((abs(c) * self.w + abs(s) * self.h) / 2.0,
                (abs(s) * self.w + abs(c) * self.h) / 2.0)

    def aabb(self) -> tuple[float, float, float, float]:
        hx, hy = self.aabb_half()
        return self.cx - hx, self.cy - hy, self.cx + hx, self.cy + hy

    def within_reach(self, x: float, y: float, reach: float) -> bool:
        """Is ``(x, y)`` within ``reach`` of the rectangle (on it, inside it,
        or no further than ``reach`` from its nearest edge or corner)?

        This is the pad guard's rule: a circle of radius ``r`` centred at a
        point that is NOT within ``r + clearance`` has more than ``clearance``
        of gap to the rectangle, at any pad angle, and one that is has that
        much or less. Off a face it is the plain "inside the grown box" test;
        off a corner the distance is taken to the corner itself — a grown box
        with square corners would also refuse a via up to ``reach·(√2 − 1)``
        clear of the clearance.
        """
        lx, ly = self.to_local(x, y)
        hw, hh = self.w / 2.0, self.h / 2.0
        if abs(lx) > hw + reach or abs(ly) > hh + reach:
            return False
        ex, ey = abs(lx) - hw, abs(ly) - hh
        return ex <= 0.0 or ey <= 0.0 or math.hypot(ex, ey) <= reach

    def distance(self, x: float, y: float) -> float:
        """Distance from ``(x, y)`` to the rectangle; 0 inside it or on its
        edge. A circle of radius ``r`` centred there has ``distance - r`` of
        copper gap to a ``rect`` pad (negative = overlap)."""
        lx, ly = self.to_local(x, y)
        return math.hypot(max(abs(lx) - self.w / 2.0, 0.0),
                          max(abs(ly) - self.h / 2.0, 0.0))


def file_pad_rect(fp_at: tuple[float, float, float],
                  pad_at: tuple[float, float, float],
                  size: tuple[float, float],
                  offset: tuple[float, float] = (0.0, 0.0),
                  rect_delta: tuple[float, float] = (0.0, 0.0)) -> PadRect:
    """The rectangle of a pad from the things a board file states: the
    footprint's ``(at fx fy F)``, the pad's ``(at px py A)``, its ``(size w h)``
    and — when it has one — its drill ``(offset dx dy)``
    (:func:`pad_shape_offset`). ``F`` places the pad; ``A`` alone orients the
    shape, and turns the offset that moves the shape off the pad's position.

    ``rect_delta`` (:func:`pad_rect_delta`) makes it the BOX of a trapezoid:
    :func:`trapezoid_bound` in place of ``size`` (SR-3531). A reader of the
    copper itself leaves it out and reads the corners
    (:func:`silkroute.core.pad_copper.file_pad_copper`, which lays them round
    the plain ``(size w h)`` this returns without it)."""
    if rect_delta[0] or rect_delta[1]:
        size = trapezoid_bound(size, rect_delta)
    fx, fy, frot = fp_at
    px, py, prot = pad_at
    c, s = _unit(frot)
    cx, cy = fx + px * c + py * s, fy - px * s + py * c
    ox, oy = offset
    if ox or oy:
        c, s = _unit(prot)
        cx, cy = cx + ox * c + oy * s, cy - ox * s + oy * c
    return PadRect(cx, cy, float(size[0]), float(size[1]), prot)


def iter_file_pad_rects(doc) -> Iterator[tuple[list, list, PadRect]]:
    """``(footprint node, pad node, PadRect)`` for every pad of a parsed board
    that carries a positive ``(size w h)``, centred on the pad's SHAPE (its
    drill offset applied, SR-3503). Layers, nets and shapes are left to the
    caller — they are on the pad node."""
    for fp in sexpr.find_all(doc, "footprint"):
        fp_at = parse_at(fp)
        for pad in fp:
            if not (isinstance(pad, list) and pad and sexpr.tag_of(pad) == "pad"):
                continue
            size = sexpr.first(pad, "size")
            if size is None or len(size) < 3:
                continue
            w, h = float(size[1]), float(size[2])
            if w <= 0 or h <= 0:
                continue
            yield fp, pad, file_pad_rect(fp_at, parse_at(pad), (w, h),
                                         pad_shape_offset(pad))
