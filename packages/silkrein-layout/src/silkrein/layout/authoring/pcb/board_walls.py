"""Where a board has no laminate, as polygons the placer keeps parts off (#633).

``board.mounting_holes``, ``board.cutouts`` and the part of an ``outline_polygon``'s
bounding box that is not board: a part there cannot be built, whatever side it is on. Until
#633 the placer saw neither. It read a polygon as its bounding box, so an
L-shaped board got parts in its notch, and it put parts on a mounting hole; both
placements scored as perfect.

:mod:`.keepout_field` turns these into fixed obstacles beside the board's own
footprint-barring rule areas, so every stage that keeps a part out of one keeps
it off these. Pure geometry here: no placer, no board file.
"""
from __future__ import annotations

import math
from itertools import pairwise

Pt = tuple[float, float]
Rect = tuple[float, float, float, float]

OUTLINE_NAME = "board outline"
_EPS = 1e-6
_HOLE_SIDES = 16


def hole_outline(hole) -> list[Pt]:
    """A mounting hole as a polygon AROUND its circle: the drill, the annular pad
    of a plated one, or the ``keepout_diameter_mm`` the screw head needs."""
    return circle_outline(hole.at_mm, hole.blocked_diameter_mm)


def circle_outline(at: Pt, diameter_mm: float) -> list[Pt]:
    """A regular polygon AROUND the circle: every point of the circle is in it."""
    half = math.pi / _HOLE_SIDES
    r = diameter_mm / 2.0 / math.cos(half)
    x, y = at
    return [(x + r * math.cos((2 * i + 1) * half), y + r * math.sin((2 * i + 1) * half))
            for i in range(_HOLE_SIDES)]


def hole_name(index: int, hole) -> str:
    """The reference the hole's footprint gets on the board."""
    return hole.ref or f"MH{index + 1}"


def off_board(polygon, rect: Rect | None = None) -> list[list[Pt]]:
    """The convex pieces of ``polygon``'s bounding box (joined with ``rect``) that
    are outside it; ``[]`` when the polygon fills its box.

    Cut into horizontal bands at every vertex: in one band the outline is a set
    of straight sides that do not cross, so what lies between them is
    trapezoids. Bands whose piece is the same upright rectangle are joined, so
    an L-shaped board's notch is one rectangle."""
    pts = [(float(x), float(y)) for x, y in polygon]
    corners = pts + ([] if rect is None else [(rect[0], rect[1]), (rect[2], rect[3])])
    x0, x1 = min(p[0] for p in corners), max(p[0] for p in corners)
    levels = _levels(p[1] for p in corners)
    sides = [(a, b) for a, b in zip(pts, pts[1:] + pts[:1], strict=True)
             if abs(a[1] - b[1]) > _EPS]
    done: list[list[Pt]] = []
    growing: dict[tuple[float, float], Rect] = {}
    for top, bottom in pairwise(levels):
        mid = (top + bottom) / 2.0
        cuts = sorted((s for s in sides if min(s[0][1], s[1][1]) < mid < max(s[0][1], s[1][1])),
                      key=lambda s: _x_at(s, mid))
        walls = [(x0, x0), *((_x_at(s, top), _x_at(s, bottom)) for s in cuts), (x1, x1)]
        still: dict[tuple[float, float], Rect] = {}
        for (lt, lb), (rt, rb) in zip(walls[::2], walls[1::2], strict=True):   # outside
            if rt - lt <= _EPS and rb - lb <= _EPS:
                continue
            if abs(lt - lb) <= _EPS and abs(rt - rb) <= _EPS:
                key = (round(lt, 6), round(rt, 6))
                above = growing.pop(key, None)
                still[key] = (lt, above[1] if above else top, rt, bottom)
            else:
                done.append([(lt, top), (rt, top), (rb, bottom), (lb, bottom)])
        done += [_corners(r) for r in growing.values()]
        growing = still
    return done + [_corners(r) for r in growing.values()]


def _levels(ys) -> list[float]:
    out: list[float] = []
    for y in sorted(ys):
        if not out or y - out[-1] > _EPS:
            out.append(y)
    return out


def _x_at(side, y: float) -> float:
    (ax, ay), (bx, by) = side
    t = min(1.0, max(0.0, (y - ay) / (by - ay)))
    return ax + (bx - ax) * t


def _corners(r: Rect) -> list[Pt]:
    return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]
