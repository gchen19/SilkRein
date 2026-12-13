"""Stroke-versus-pad geometry for the silk checks in :mod:`.validate` (SR-2766).

The silk checks used to intersect each graphic's axis-aligned bbox with each
pad's. That was wrong in both directions:

* a straight horizontal or vertical stroke has a zero-height (or zero-width)
  bbox, so it never overlapped anything, even when it ran straight across a
  pad, and its stroke width was ignored. That was a false PASS;
* an outline drawn *around* a pad (a body rectangle, a circle round a peg
  hole) has a bbox that covers the pad, so it was reported even though no ink
  touches the copper. That was a false alarm.

Here a silk graphic is turned into the ink it actually prints:

* **strokes**: line segments with a half-width. An ``fp_line`` is one, an
  ``fp_rect`` / ``fp_poly`` outline is its closed edge loop, and an ``fp_arc``
  is a polyline through its three points (chords at most 2 degrees apart);
* **rings**: an unfilled ``fp_circle``, the band ``r +/- half_width``;
* **fills**: the interior of a filled ``fp_rect`` / ``fp_poly`` (polygon) or a
  filled ``fp_circle`` (disk).

A pad is a rounded rectangle in its own frame, which covers every stock shape
exactly: ``rect`` / ``trapezoid`` / ``custom`` (the anchor box; the last two
conservatively) have radius 0, ``roundrect`` has ``rratio * min(w, h)``,
``oval`` and ``circle`` have ``min(w, h) / 2``. The silk is moved into the
pad's frame (so pad rotation is exact, not a rotated bbox), and the distance
from ink to copper is measured. Ink reaches the pad when that distance is less
than the stroke's half-width plus the requested clearance, by more than the
tolerance.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

from silkroute.core import sexpr
from silkroute.core.arc_geometry import arc_circle
from silkroute.parts.footprints.parse import Pad

Point = tuple[float, float]

_ARC_STEP_DEG = 2.0
_FILLED = {"yes", "solid", "true"}


# --- silk ink ---------------------------------------------------------------

@dataclass(frozen=True)
class SilkInk:
    """What one silk graphic prints, in footprint coordinates."""
    layer: str
    half_width: float
    segments: tuple[tuple[Point, Point], ...] = ()
    ring: tuple[float, float, float] | None = None   # (cx, cy, r)
    fill_poly: tuple[Point, ...] = ()
    fill_disk: tuple[float, float, float] | None = None


def _point(node: list, key: str) -> Point | None:
    pt = sexpr.first(node, key)
    if pt is None or len(pt) < 3:
        return None
    try:
        return (float(pt[1]), float(pt[2]))
    except (TypeError, ValueError):
        return None


def _stroke_width(node: list) -> float:
    stroke = sexpr.first(node, "stroke")
    for holder in (stroke, node):
        if holder is None:
            continue
        w = sexpr.value_of(holder, "width")
        try:
            return max(0.0, float(w))
        except (TypeError, ValueError):
            continue
    return 0.0


def _is_filled(node: list) -> bool:
    fill = sexpr.first(node, "fill")
    if fill is None or len(fill) < 2:
        return False
    tok = fill[1]
    word = sexpr._sym(tok) or (tok if isinstance(tok, str) else "")
    return str(word).lower() in _FILLED


def _loop(pts: list[Point]) -> tuple[tuple[Point, Point], ...]:
    if len(pts) == 1:
        return ((pts[0], pts[0]),)
    return tuple((pts[i], pts[(i + 1) % len(pts)]) for i in range(len(pts)))


def _poly_points(node: list) -> list[Point]:
    pts = sexpr.first(node, "pts")
    out = []
    for xy in (pts[1:] if pts else []):
        if isinstance(xy, list) and sexpr.tag_of(xy) == "xy" and len(xy) >= 3:
            try:
                out.append((float(xy[1]), float(xy[2])))
            except (TypeError, ValueError):
                continue
    return out


def arc_polyline(start: Point, mid: Point, end: Point) -> list[Point]:
    """Points along the circular arc from ``start`` through ``mid`` to ``end``
    (a straight run when the three are collinear). An arc whose start is its end
    is the whole circle on the diameter start-mid, as KiCad prints it (SR-3346)."""
    arc = arc_circle(start, mid, end)
    if arc is None:
        return [start, mid, end]
    return arc.fan(max(2, math.ceil(abs(math.degrees(arc.sweep)) / _ARC_STEP_DEG)))


def _circle_ink(node: list, layer: str, hw: float) -> SilkInk | None:
    c, e = _point(node, "center"), _point(node, "end")
    if c is None or e is None:
        return None
    disk = (c[0], c[1], math.hypot(e[0] - c[0], e[1] - c[1]))
    if _is_filled(node):
        return SilkInk(layer, hw, fill_disk=disk)
    return SilkInk(layer, hw, ring=disk)


def _rect_corners(node: list) -> list[Point]:
    s, e = _point(node, "start"), _point(node, "end")
    if s is None or e is None:
        return []
    return [s, (e[0], s[1]), e, (s[0], e[1])]


def silk_ink(node: list, layer: str) -> SilkInk | None:
    """The ink of one ``fp_line`` / ``fp_rect`` / ``fp_poly`` / ``fp_circle``
    / ``fp_arc`` node, or None when it carries no usable coordinates."""
    tag = sexpr.tag_of(node)
    hw = _stroke_width(node) / 2
    if tag == "fp_circle":
        return _circle_ink(node, layer, hw)
    if tag == "fp_line":
        s, e = _point(node, "start"), _point(node, "end")
        return None if s is None or e is None else SilkInk(layer, hw, ((s, e),))
    if tag == "fp_arc":
        s, m, e = (_point(node, k) for k in ("start", "mid", "end"))
        if s is None or e is None:
            return None
        pts = arc_polyline(s, m, e) if m is not None else [s, e]
        return SilkInk(layer, hw, tuple(itertools.pairwise(pts)))
    pts = _poly_points(node) if tag == "fp_poly" else _rect_corners(node)
    if not pts:
        return None
    fill = tuple(pts) if _is_filled(node) and len(pts) >= 3 else ()
    return SilkInk(layer, hw, _loop(pts), fill_poly=fill)


# --- pad shape --------------------------------------------------------------

@dataclass(frozen=True)
class PadShape:
    """A pad as a rounded rectangle: the points within ``radius`` of the
    centred box ``[-inner_hw, inner_hw] x [-inner_hh, inner_hh]`` in the pad's
    own frame, which sits at ``centre`` turned by ``rot_deg``."""
    centre: Point
    rot_deg: float
    inner_hw: float
    inner_hh: float
    radius: float

    def to_local(self, p: Point) -> Point:
        """Footprint coordinates to the pad's frame. KiCad turns a pad
        counter-clockwise on screen (y down), so this applies the inverse."""
        t = math.radians(self.rot_deg)
        dx, dy = p[0] - self.centre[0], p[1] - self.centre[1]
        return (dx * math.cos(t) - dy * math.sin(t),
                dx * math.sin(t) + dy * math.cos(t))

    def _box_dist(self, q: Point) -> float:
        return math.hypot(max(abs(q[0]) - self.inner_hw, 0.0),
                          max(abs(q[1]) - self.inner_hh, 0.0))

    def point_distance(self, p: Point) -> float:
        """Distance from ``p`` to the pad (0 inside it)."""
        return max(0.0, self._box_dist(self.to_local(p)) - self.radius)

    def farthest_distance(self, p: Point) -> float:
        """Distance from ``p`` to the farthest point of the pad."""
        qx, qy = self.to_local(p)
        return (math.hypot(abs(qx) + self.inner_hw, abs(qy) + self.inner_hh)
                + self.radius)

    def segment_distance(self, a: Point, b: Point) -> float:
        """Distance from segment ``a``-``b`` to the pad (0 when it crosses)."""
        la, lb = self.to_local(a), self.to_local(b)
        hw, hh = self.inner_hw, self.inner_hh
        if _segment_crosses_box(la, lb, hw, hh):
            return 0.0
        corners = ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))
        d = min([self._box_dist(la), self._box_dist(lb)]
                + [_point_segment_distance(c, la, lb) for c in corners])
        return max(0.0, d - self.radius)


def _shape_centre(pad: Pad) -> Point:
    """Where the copper shape sits: the hole position moved by the drill
    ``(offset)``, which turns with the pad (KiCad places ``(at)`` on the hole)."""
    ox, oy = pad.shape_offset_mm
    t = math.radians(pad.rotation_deg or 0.0)
    cx, cy = pad.position_mm
    return (cx + ox * math.cos(t) + oy * math.sin(t),
            cy - ox * math.sin(t) + oy * math.cos(t))


def pad_shape(pad: Pad, *, min_size_mm: float = 0.0) -> PadShape:
    """The :class:`PadShape` of ``pad``'s copper. ``min_size_mm`` (an NPTH
    hole whose ``(size)`` is smaller than its drill) makes it at least the
    drill, centred on the hole itself rather than any shape offset."""
    if min_size_mm > 0 and min_size_mm >= max(pad.size_mm):
        return PadShape(pad.position_mm, 0.0, 0.0, 0.0, min_size_mm / 2)
    w = max(pad.size_mm[0], min_size_mm)
    h = max(pad.size_mm[1], min_size_mm)
    shape = (pad.shape or "rect").lower()
    if shape in ("circle", "oval"):
        r = min(w, h) / 2
    elif shape == "roundrect":
        r = min(w, h) * min(max(pad.roundrect_rratio or 0.25, 0.0), 0.5)
    else:   # rect, trapezoid and custom: the anchor box
        r = 0.0
    return PadShape(_shape_centre(pad), pad.rotation_deg or 0.0,
                    w / 2 - r, h / 2 - r, r)


# --- distance primitives ----------------------------------------------------

def _point_segment_distance(p: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    seg2 = dx * dx + dy * dy
    t = 0.0 if seg2 == 0 else max(0.0, min(1.0, (
        (p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / seg2))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _segment_crosses_box(a: Point, b: Point, hw: float, hh: float) -> bool:
    """Liang-Barsky clip of segment ``a``-``b`` against the centred box."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] + hw), (dx, hw - a[0]),
                 (-dy, a[1] + hh), (dy, hh - a[1])):
        if p == 0.0:
            if q < 0.0:
                return False
            continue
        r = q / p
        if p < 0.0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True


def _point_in_polygon(p: Point, poly: tuple[Point, ...]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
        crosses = (y0 > p[1]) != (y1 > p[1])
        if crosses and p[0] < x0 + (p[1] - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


# --- the test ---------------------------------------------------------------

def ink_reaches_pad(ink: SilkInk, pad: PadShape, *,
                    clearance_mm: float = 0.0,
                    tolerance_mm: float = 1e-6) -> bool:
    """True when ``ink`` comes within ``clearance_mm`` of ``pad`` by more than
    ``tolerance_mm`` (``clearance_mm = 0``: ink actually printed on it)."""
    reach = ink.half_width + clearance_mm - tolerance_mm
    if any(pad.segment_distance(a, b) < reach for a, b in ink.segments):
        return True
    if ink.fill_poly and _point_in_polygon(pad.centre, ink.fill_poly):
        return True
    if ink.fill_disk is not None:
        cx, cy, r = ink.fill_disk
        return pad.point_distance((cx, cy)) < r + reach
    if ink.ring is not None:
        cx, cy, r = ink.ring
        return (pad.point_distance((cx, cy)) < r + reach
                and pad.farthest_distance((cx, cy)) > r - reach)
    return False
