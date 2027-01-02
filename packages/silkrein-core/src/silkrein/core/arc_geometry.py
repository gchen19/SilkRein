"""The circle behind a KiCad ``start / mid / end`` arc (SR-3346).

Every arc reader in the tree needs the same first step: the centre, radius, start
angle and signed sweep of the arc through three points. Each used to carry its own
copy of the circumcentre construction, and each copy fell over the same way on an
arc whose start equals its end: the three points are then collinear, the
determinant is zero, and the copy read the arc as a straight run or a point.

pcbnew does not. For ``(start 113 110) (mid 107 110) (end 113 110)`` KiCad 10.0.0
draws the WHOLE CIRCLE on the diameter start–mid, on every board layer it was
measured on: a ``gr_arc`` on F.Cu and Edge.Cuts (SR-3325), a ``gr_arc`` on F.Mask and
F.SilkS, an ``fp_arc`` on F.SilkS and F.CrtYd (where ``courtyards_overlap`` treats
it as the closed disc), and an arc track (DRC reports its length as 2πr and the
Gerber is a full-turn ``G75`` arc). :func:`arc_circle` carries that rule, so a
reader that tessellates, measures or bounds the result gets it for free.

Two contexts do NOT follow it, and their readers must test for start == end
before calling here: a pad-primitive ``gr_arc`` stays a dot (SR-3345), and so does a
schematic / symbol arc — eeschema plots only the start point.

Angles are in the frame of the coordinates given (``atan2(y - cy, x - cx)``); no
y-flip is applied.
"""
from __future__ import annotations

import math
from typing import NamedTuple

Point = tuple[float, float]

# start and end closer than this are the same point (mm; KiCad stores 1 nm).
SAME_POINT_MM = 1e-9
_TAU = 2.0 * math.pi


class ArcCircle(NamedTuple):
    """Centre, radius, angle of the start point, and signed sweep to the end."""
    cx: float
    cy: float
    r: float
    a0: float
    sweep: float

    @property
    def whole(self) -> bool:
        return abs(self.sweep) >= _TAU

    @property
    def length(self) -> float:
        return self.r * abs(self.sweep)

    def fan(self, n: int) -> list[Point]:
        """``n + 1`` points at equal angles from the start to the end."""
        cx, cy, r, a0, sweep = self
        return [(cx + r * math.cos(a0 + sweep * k / n), cy + r * math.sin(a0 + sweep * k / n))
                for k in range(n + 1)]

    def covers_angle(self, q: float) -> bool:
        """Whether the direction ``q`` (radians) from the centre lies on the arc."""
        off = (q - self.a0) % _TAU if self.sweep >= 0 else (self.a0 - q) % _TAU
        return off <= abs(self.sweep)

    def axis_extremes(self) -> list[Point]:
        """The circle's +x, +y, -x, -y points that lie on the arc — with the two
        end points, everything a bounding box of the arc needs (SR-3355)."""
        return [(self.cx + self.r * math.cos(q), self.cy + self.r * math.sin(q))
                for q in (k * math.pi / 2 for k in range(4)) if self.covers_angle(q)]


def is_whole_turn(start: Point, end: Point) -> bool:
    """start == end: pcbnew's whole circle, eeschema's dot."""
    return math.hypot(start[0] - end[0], start[1] - end[1]) < SAME_POINT_MM


def arc_circle(start: Point, mid: Point, end: Point, *,
               collinear_eps: float = 1e-12) -> ArcCircle | None:
    """The circle of the arc ``start → mid → end``, as pcbnew reads it.

    ``None`` when the three points define no circle: all three coincide (a dot), or
    they are distinct and collinear (a straight run; ``collinear_eps`` bounds the
    determinant, twice the signed area of the triangle times two). ``start == end``
    with a distinct ``mid`` is the whole circle on the diameter start–mid, swept
    counter-clockwise from the start point.
    """
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    if is_whole_turn(start, end):
        r = math.hypot(x2 - x1, y2 - y1) / 2.0
        if r < SAME_POINT_MM:
            return None
        return ArcCircle((x1 + x2) / 2.0, (y1 + y2) / 2.0, r,
                         math.atan2(y1 - y2, x1 - x2), _TAU)
    d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < collinear_eps:
        return None
    s1, s2, s3 = x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, x3 * x3 + y3 * y3
    cx = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d
    cy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)
    a1 = math.atan2(y1 - cy, x1 - cx)
    a2 = math.atan2(y2 - cy, x2 - cx)
    a3 = math.atan2(y3 - cy, x3 - cx)
    sweep = (a3 - a1) % _TAU                     # counter-clockwise candidate
    if (a2 - a1) % _TAU > sweep:                 # mid is not on it: go the other way
        sweep -= _TAU
    return ArcCircle(cx, cy, r, a1, sweep)


def _same_nm(p: Point, q: Point) -> bool:
    return round(p[0] * 1e6) == round(q[0] * 1e6) and round(p[1] * 1e6) == round(q[1] * 1e6)


#: A pad-primitive arc whose mid point is one of its ends and whose sweep would be this
#: or more is plotted as the straight run (measured: 239.99° is an arc, 240° is not).
PAD_ARC_STRAIGHT_FROM = math.radians(240.0)


def plotted_arc_circle(start: Point, mid: Point, end: Point, *,
                       track: bool = False, pad: bool = False) -> ArcCircle | None:
    """:func:`arc_circle`, except for an arc whose mid point IS its start or its end
    (equal in nm, the two ends distinct) — read the way KiCad 10.0.0's GERBER PLOT
    draws it (SR-3480). Opt-in: KiCad's DRC reads such a track arc differently again,
    and no other surface has been measured, so :func:`arc_circle` keeps its rule.

    There are no three points to put a circle through, and pcbnew's centre
    construction (``CalcArcCenter``) falls into its special cases. Measured on
    gerber plots, every case one ``G02`` / ``G03`` arc:

    * start → end parallel to an axis: the centre is the point halfway between them —
      a HALF circle;
    * otherwise the centre is where the perpendicular bisector of start–end crosses
      the vertical line through the point the mid point repeats (``x = start.x`` for
      mid = start, ``x = end.x`` for mid = end) — a circle through both ends, not on
      the diameter;
    * the sweep is the shorter way from start to end. The half circle is a tie, and
      pcbnew breaks it one way for a track ``arc`` (``track=True``: +π in board
      coordinates, y down) and the other for a ``gr_arc`` / ``fp_arc`` (−π);
    * a custom pad's ``gr_arc`` primitive (``pad=True``, #124) has the same centre but
      always sweeps the negative way, in the pad's own frame, short or long — and is
      the straight run (``None``) where that sweep would be 240° or more.

    Coordinates are the item's own: KiCad builds a footprint's arc in its local frame
    and turns the result, so a turned footprint keeps the half circle.
    """
    if is_whole_turn(start, end) or not (_same_nm(mid, start) or _same_nm(mid, end)):
        return arc_circle(start, mid, end)
    (x1, y1), (x3, y3) = start, end
    if round(x1 * 1e6) == round(x3 * 1e6) or round(y1 * 1e6) == round(y3 * 1e6):
        cx, cy = (x1 + x3) / 2.0, (y1 + y3) / 2.0
    else:
        cx = x1 if _same_nm(mid, start) else x3
        # on the perpendicular bisector of start–end
        cy = (y1 + y3) / 2.0 - (cx - (x1 + x3) / 2.0) * (x3 - x1) / (y3 - y1)
    r = math.hypot(x1 - cx, y1 - cy)
    a1 = math.atan2(y1 - cy, x1 - cx)
    sweep = math.atan2(y3 - cy, x3 - cx) - a1
    if pad:
        sweep = sweep % _TAU - _TAU
        return None if -sweep >= PAD_ARC_STRAIGHT_FROM else ArcCircle(cx, cy, r, a1, sweep)
    while sweep > math.pi:
        sweep -= _TAU
    while sweep < -math.pi:
        sweep += _TAU
    if abs(abs(sweep) - math.pi) < 1e-9:        # the half circle: pcbnew's tie-break
        sweep = math.pi if track else -math.pi
    return ArcCircle(cx, cy, r, a1, sweep)
