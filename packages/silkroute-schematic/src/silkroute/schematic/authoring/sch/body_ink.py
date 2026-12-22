"""SR-2419 — a part body's DRAWN ink, for pricing label text against what is drawn.

A body obstacle's ``bbox`` is the union of every stroke in the library symbol:
``Device:LED``'s two emission arrows reach 0.76 mm past the cathode pin tip, so
the box covers an empty corner beside the diode. A label at that tip whose text
reads away from the LED clears every drawn stroke, yet its text zone still
overlaps the box by 1.20-1.35 mm² — the ``label_inside_body`` HARD the issue
calls a phantom (led_single_sink's ``STAT``, bq25622_charger's ``STAT_DRV``,
mosfet_gate_drive's ``LOAD``, regulator_with_fb_and_indicator's ``PGIND``; the
render shows each one clean).

The box stays what it is — it is the keepout every placer and the wire × body
rules read, and a wire drawn through the arrows IS an overprint. What changes
is the ONE rule the phantom reaches: under the ink frame, label text counts as
inside a body only when its text zone touches a drawn stroke (a rectangle edge,
a polyline segment, an arc, a circle) or lies inside a CLOSED outline (an IC's
rectangle, a diode's triangle). Text in an empty corner of the box is what it
renders as: clear.

Shapes are kept in lib-local coordinates per ``lib_id`` (``("poly", pts,
closed)``, ``("arc", start, mid, end)``, ``("circle", cx, cy, r)``) and taken
to world per placed symbol by :func:`world_ink_shapes`, with the emitter's own
order of operations (flip lib Y, rotate, then mirror in screen space — see
``geometry.pin_world_position``).
"""
from __future__ import annotations

import math
from itertools import pairwise

from silkroute.core.arc_geometry import arc_circle, is_whole_turn

from .geometry import rotate_2d

_XY = tuple[float, float]
_Rect = tuple[float, float, float, float]
#: Chords an arc is sampled into for the touch test (an inductor's coil arcs
#: are ~1.3 mm radius; 8 chords keep the sagitta under 0.03 mm).
_ARC_CHORDS = 8


def world_ink_shapes(shapes, anchor: _XY, rotation_deg: int, mirror: str | None) -> tuple:
    """``shapes`` (lib-local) placed at ``anchor`` / ``rotation_deg`` / ``mirror``."""
    def _pt(p: _XY) -> _XY:
        rx, ry = rotate_2d(p[0], -p[1], rotation_deg)
        if mirror == "x":
            ry = -ry
        elif mirror == "y":
            rx = -rx
        return (round(rx + anchor[0], 4), round(ry + anchor[1], 4))

    out = []
    for sh in shapes:
        if sh[0] == "poly":
            out.append(("poly", tuple(_pt(p) for p in sh[1]), bool(sh[2])))
        elif sh[0] == "arc":
            out.append(("arc", _pt(sh[1]), _pt(sh[2]), _pt(sh[3])))
        elif sh[0] == "circle":
            cx, cy = _pt((sh[1], sh[2]))
            out.append(("circle", cx, cy, float(sh[3])))
    return tuple(out)


def label_ink_in_body(label, body, overlap_area: float, ink_frame: bool) -> float:
    """The label area (mm²) ``body`` is charged with. Outside the ink frame, or
    for a global / hierarchical label, that is the bbox ``overlap_area`` the
    caller measured. In the ink frame a plain label is priced by its TEXT ZONE
    (SR-1535: the text side of the anchor, not the connection-pad strip; #559: as
    long as KiCad draws it, ``label_text_ink.label_ink_zone``) against the body's
    bbox — unless the body carries its
    strokes and the text zone touches none of them (nor sits in a closed
    outline), which is 0.0: the box's empty corner, not the body (SR-2419).
    ``Device:LED``'s arrows are the case: a label at the cathode tip reading
    away from the diode measured 1.20-1.35 mm² "inside" it with nothing under
    the glyphs (led_single_sink's STAT, bq25622_charger's STAT_DRV,
    mosfet_gate_drive's LOAD, regulator_with_fb_and_indicator's PGIND)."""
    from .boundary_score_model import _overlap_area
    from .label_text_ink import label_ink_zone
    from .obstacle_pool import Kind
    if not (ink_frame and label.kind is Kind.LABEL):
        return overlap_area
    zone = label_ink_zone(label)
    ink = _overlap_area(zone, body.bbox)
    shapes = getattr(body, "ink_shapes", None)
    if ink > 0.0 and shapes is not None and not rect_touches_ink(zone, shapes):
        return 0.0
    return ink


def strip_label_ruler_mm2(label, body, overlap_area: float) -> float:
    """The area the connector-strip HARD boundary was judged on (SR-1552 / SR-1553): the
    label's 0.85-per-character text zone in the strip's box. Kept on that ruler by #559:
    on the drawn width the 2.90 mm² labels the judge put in the soft band read 3.50-4.05
    and would turn HARD with nothing on the sheet changed."""
    from .boundary_score_api import _label_text_zone
    from .boundary_score_model import _overlap_area
    from .obstacle_pool import Kind
    if label.kind is not Kind.LABEL:
        return overlap_area
    return _overlap_area(_label_text_zone(label), body.bbox)


def rect_touches_ink(rect: _Rect, shapes) -> bool:
    """True when ``rect`` meets a drawn stroke of ``shapes`` or lies inside one of
    its closed outlines (closed test: the rect's centre)."""
    x0, y0, x1, y1 = rect
    if x1 < x0:
        x0, x1 = x1, x0
    if y1 < y0:
        y0, y1 = y1, y0
    r = (x0, y0, x1, y1)
    for sh in shapes:
        if sh[0] == "poly":
            pts, closed = sh[1], sh[2]
            if len(pts) == 1:
                if _point_in_rect(pts[0], r):
                    return True
                continue
            for a, b in pairwise(pts):
                if _segment_hits_rect(a, b, r):
                    return True
            if closed and len(pts) >= 3 and _point_in_polygon(
                    ((x0 + x1) / 2.0, (y0 + y1) / 2.0), pts):
                return True
        elif sh[0] == "arc":
            pts = _arc_points(sh[1], sh[2], sh[3])
            for a, b in pairwise(pts):
                if _segment_hits_rect(a, b, r):
                    return True
        elif sh[0] == "circle":
            if _circle_hits_rect(sh[1], sh[2], sh[3], r):
                return True
    return False


def _point_in_rect(p: _XY, r: _Rect) -> bool:
    return r[0] <= p[0] <= r[2] and r[1] <= p[1] <= r[3]


def _segment_hits_rect(a: _XY, b: _XY, r: _Rect) -> bool:
    """Liang-Barsky: the closed segment ``a``-``b`` meets the closed box ``r``."""
    x0, y0, x1, y1 = r
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        t = q / p
        if p < 0:
            if t > t1:
                return False
            t0 = max(t0, t)
        else:
            if t < t0:
                return False
            t1 = min(t1, t)
    return t0 <= t1


def _point_in_polygon(p: _XY, pts) -> bool:
    """Even-odd ray cast; a point on an edge is caught by the segment test."""
    x, y = p
    inside = False
    n = len(pts)
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        if (ay > y) != (by > y):
            xi = ax + (y - ay) * (bx - ax) / (by - ay)
            if x < xi:
                inside = not inside
    return inside


def _circle_hits_rect(cx: float, cy: float, rad: float, r: _Rect) -> bool:
    nx = min(max(cx, r[0]), r[2])
    ny = min(max(cy, r[1]), r[3])
    return math.hypot(nx - cx, ny - cy) <= rad


def _arc_points(s: _XY, m: _XY, e: _XY) -> list[_XY]:
    """``_ARC_CHORDS`` + 1 points along the circular arc through s, m, e (the
    two chords s-m, m-e when the three are collinear).

    An arc whose start is its end is a DOT at that point, not the whole circle
    pcbnew makes of it: eeschema (KiCad 10.0.0, PDF / PS / SVG plots of a symbol
    arc and of a sheet-level arc) inks only the start point (SR-3346)."""
    if is_whole_turn(s, e):
        return [s, e]
    arc = arc_circle(s, m, e, collinear_eps=1e-9)
    if arc is None:
        return [s, m, e]
    return arc.fan(_ARC_CHORDS)
