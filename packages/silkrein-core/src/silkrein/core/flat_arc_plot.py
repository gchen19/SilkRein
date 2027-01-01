"""What KiCad's gerber plot makes of a graphic arc that is almost straight (#124).

KiCad keeps the centre of a ``gr_arc`` / ``fp_arc`` as two 32-bit numbers of nm, and a
gerber holds the centre's offset from the start the same way, so neither goes past
2³¹ nm (2.147 m). The flatter the arc, the further off its centre: the mid point of a
slanted line, rounded to 1 nm, is enough to put it out of range, and then KiCad cuts the
centre off at the limit, x and y each on its own. That turns the direction to it, and the
arc drawn about it from the start misses the end by up to the length of the arc.

Cutting off does no harm where it only shortens the way to the centre: a horizontal or
vertical arc a few nm off its line still has its centre square to the middle, and plots as
an arc 2.1 m in radius, which is the straight run. So the test here is not how near the
points are to one line, and not whether the centre is out of range, but where the plotted
arc ends. :func:`flat_arc_plot` follows the centre through KiCad's steps (cut off, turned
and moved with the footprint, written as an offset) to find that.

Three points exactly on one line have no centre. KiCad divides by almost nothing and gets
one that is far out, on a side that says nothing of how the arc was drawn: across the
line for a horizontal one (and often the wrong way round, which is almost a whole circle
of 2.1 m radius), to the left for a vertical one whose mid point is between its ends, and
into a corner of the range for any other.

Measured on KiCad 10.0.0, 10.0.4 and 10.0.9 with 15 400 arcs: slanted, along an axis, on
one line, with the centre near the limit, and in turned footprints. None that plots right
is called :data:`UNDEFINED`, and 3 that do not are missed, each with a radius of 2.3 to
2.7 m. KiCad 10.0.9 draws the straight run where the centre itself is out of range; an
offset that is out of range while the centre is not is still cut off there.
"""
from __future__ import annotations

import math

from .arc_geometry import Point, plotted_arc_circle

NmPoint = tuple[int, int]

#: The plot is the straight run from start to end.
STRAIGHT = "straight"
#: The plot is an arc whose two ends do not fit one centre, or the long way round.
UNDEFINED = "undefined"

#: How far (nm) the plotted arc may miss the arc's end and still count as drawn right.
END_TOLERANCE_NM = 10_000

_LIMIT = 2 ** 31
_CENTRE_MIN, _CENTRE_MAX = 100 - _LIMIT, _LIMIT - 101      # KiCad keeps 100 nm clear
_TAU = 2.0 * math.pi
#: A flatter sweep than this is plotted as a line between the two ends, with no centre.
_LINE_BELOW = math.radians(0.1)


def _cut(v: float, low: int = -_LIMIT, high: int = _LIMIT - 1) -> int:
    return round(max(low, min(high, v)))


def _wrapped(v: int) -> int:
    """A sum or difference of two 32-bit numbers, which goes round at the limit."""
    return (v + _LIMIT) % (2 * _LIMIT) - _LIMIT


def _minus(p: NmPoint, q: NmPoint) -> NmPoint:
    return _wrapped(p[0] - q[0]), _wrapped(p[1] - q[1])


def _plus(p: NmPoint, q: NmPoint) -> NmPoint:
    return _wrapped(p[0] + q[0]), _wrapped(p[1] + q[1])


def _turned(p: NmPoint, angle: float) -> NmPoint:
    """``p`` turned by a footprint's ``angle`` (degrees) about the origin."""
    x, y = p
    quarter = {0.0: (x, y), 90.0: (y, -x), 180.0: (-x, -y), 270.0: (-y, x)}.get(angle % 360.0)
    if quarter is not None:
        return quarter
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return _cut(x * c + y * s), _cut(y * c - x * s)


def _centre(s: NmPoint, m: NmPoint, e: NmPoint) -> Point:
    """The centre KiCad works out, in nm, before it is cut off. Infinite on one line."""
    bx, by, cx, cy = m[0] - s[0], m[1] - s[1], e[0] - s[0], e[1] - s[1]
    d = 2 * (bx * cy - by * cx)
    if d:                       # whole numbers up to here: a flat arc needs every digit
        b2, c2 = bx * bx + by * by, cx * cx + cy * cy
        return s[0] + (cy * b2 - by * c2) / d, s[1] + (bx * c2 - cx * b2) / d
    if m in (s, e):             # its own rule (SR-3480)
        arc = plotted_arc_circle(*((p[0] / 1e6, p[1] / 1e6) for p in (s, m, e)))
        return (arc.cx * 1e6, arc.cy * 1e6) if arc else (math.inf, math.inf)
    if cy == 0:
        return (s[0] + 2 * m[0] + e[0]) / 4, math.copysign(math.inf, -cx)
    if cx == 0:
        return math.copysign(math.inf, -by * (e[1] - m[1])), (s[1] + e[1]) / 2
    return math.copysign(math.inf, cy), math.copysign(math.inf, -cx)


def _angle(p: NmPoint, centre: NmPoint) -> float:
    return math.atan2(p[1] - centre[1], p[0] - centre[0])


def _middle(s: NmPoint, e: NmPoint, centre: NmPoint) -> NmPoint:
    """The point half way from ``s`` to ``e`` by increasing angle about ``centre``."""
    half = ((_angle(e, centre) - _angle(s, centre)) % _TAU) / 2.0
    return _plus(_turned(_minus(s, centre), -math.degrees(half)), centre)


def _plotted_right(s: NmPoint, e: NmPoint, centre: NmPoint, sweep: float) -> bool:
    """Whether the arc of ``sweep`` about ``centre`` from ``s`` ends at ``e``, and still
    does when the gerber holds the offset to the centre."""
    a = _angle(s, centre) + sweep
    r = math.dist(s, centre)
    end = centre[0] + r * math.cos(a), centre[1] + r * math.sin(a)
    if math.dist(end, e) > END_TOLERANCE_NM:
        return False
    if abs(sweep) < _LINE_BELOW:
        return True
    written = s[0] + _cut(centre[0] - s[0]), s[1] + _cut(centre[1] - s[1])
    return abs(math.dist(s, written) - math.dist(end, written)) <= END_TOLERANCE_NM


def flat_arc_plot(start: Point, mid: Point, end: Point,
                  at: tuple[float, float, float] = (0.0, 0.0, 0.0), *,
                  straightens: bool) -> str | None:
    """How the gerber plot draws a ``gr_arc`` / ``fp_arc`` whose centre is out of range.

    ``start`` / ``mid`` / ``end`` are the item's own coordinates in mm and ``at`` the
    ``(x, y, angle)`` of the footprint that holds it. ``straightens``: KiCad 10.0.9's
    way. ``None`` for every arc whose centre and offsets are in range, which plots as it
    is written; else :data:`STRAIGHT` or :data:`UNDEFINED`.
    """
    s, m, e = ((round(p[0] * 1e6), round(p[1] * 1e6)) for p in (start, mid, end))
    if s == e:                                  # a whole circle, or a dot
        return None
    move = round(at[0] * 1e6), round(at[1] * 1e6)
    far = _centre(s, m, e)
    # twice the way to the centre: KiCad also works out the far side of the circle
    reach = 2 * math.hypot(*far) + math.hypot(*move) + 2 * max(math.hypot(*s), math.hypot(*e))
    if reach < _CENTRE_MAX:
        return None
    out = not all(_CENTRE_MIN <= v <= _CENTRE_MAX for v in far)
    if straightens and (out or m in (s, e)):
        return STRAIGHT
    centre = (_cut(far[0], _CENTRE_MIN, _CENTRE_MAX), _cut(far[1], _CENTRE_MIN, _CENTRE_MAX))
    # KiCad keeps an arc by increasing angle: it swaps the ends when the middle it works
    # out is further from the mid point than from the centre
    middle = _middle(s, e, centre)
    swapped = math.hypot(*_minus(middle, m)) > math.hypot(*_minus(middle, centre))
    if swapped:
        s, e = e, s
    between = (m[0] - s[0]) * (m[0] - e[0]) + (m[1] - s[1]) * (m[1] - e[1]) <= 0
    s, m, e, centre = (_plus(_turned(p, at[2]), move) for p in (s, m, e, centre))
    if swapped:
        m = _middle(s, e, centre)
    sweep = (_angle(e, centre) - _angle(s, centre)) % _TAU
    if (e[0] - s[0]) * (m[1] - s[1]) > (e[1] - s[1]) * (m[0] - s[0]):
        sweep -= _TAU
    wrong_way = abs(sweep) > math.pi and (out or between)
    if wrong_way or not _plotted_right(s, e, centre, sweep):
        return UNDEFINED
    return STRAIGHT if out else None


__all__ = ["END_TOLERANCE_NM", "STRAIGHT", "UNDEFINED", "flat_arc_plot"]
