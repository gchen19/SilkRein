"""Where pads lie and how they are numbered around a package (#573).

Everything is in the extraction's frame: mm, top view, +Y down.
"""
from __future__ import annotations

import math
import re
from itertools import combinations, pairwise
from statistics import median

from silkroute.parts.extraction.models import Pad

Box = tuple[float, float, float, float]
Point = tuple[float, float]

#: Coordinates closer than this (mm) are one row.
ROW_TOL_MM = 0.05
#: Two pads closer than this (mm) sit on one point.
SAME_POINT_MM = 0.02
#: Pads of different numbers may reach this far into each other (rounding).
OVERLAP_TOL_MM = 0.005

def pad_box(p: Pad) -> Box:
    (x, y), (w, h) = p.position_mm, p.size_mm
    return x - w / 2, y - h / 2, x + w / 2, y + h / 2


def union_box(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def pad_area(p: Pad) -> float:
    return p.size_mm[0] * p.size_mm[1]


def median_area(pads: list[Pad]) -> float:
    areas = sorted(map(pad_area, pads))
    return areas[len(areas) // 2]


def pads_extent(pads: list[Pad]) -> Box:
    return union_box([pad_box(p) for p in pads])


def _core(p: Pad) -> tuple[Box, float]:
    """The pad as every point within ``r`` of a box (round shapes have a core)."""
    x0, y0, x1, y1 = pad_box(p)
    if p.shape.lower() not in ("circle", "oval"):
        return (x0, y0, x1, y1), 0.0
    r = min(p.size_mm) / 2
    return (x0 + r, y0 + r, x1 - r, y1 - r), r


def pad_gap(a: Pad, b: Pad) -> float:
    """Clear distance between two pads' copper in mm, negative when they overlap."""
    (ax0, ay0, ax1, ay1), ra = _core(a)
    (bx0, by0, bx1, by1), rb = _core(b)
    dx, dy = max(bx0 - ax1, ax0 - bx1), max(by0 - ay1, ay0 - by1)
    core = math.hypot(max(dx, 0.0), max(dy, 0.0)) or max(dx, dy)
    return core - ra - rb


def overlapping_pads(pads: list[Pad], tol: float = OVERLAP_TOL_MM) -> list[tuple[Pad, Pad, float]]:
    """``(a, b, depth)`` for every two pads of different numbers that overlap."""
    order = sorted(pads, key=lambda p: pad_box(p)[0])
    out = []
    for i, a in enumerate(order):
        right = pad_box(a)[2]
        for b in order[i + 1:]:
            if pad_box(b)[0] >= right:
                break
            if a.number != b.number and (gap := pad_gap(a, b)) < -tol:
                out.append((a, b, -gap))
    return out


def rows(pads: list[Pad], axis: int) -> list[list[Pad]]:
    """Pads grouped by equal coordinate on ``axis`` (0: columns of one x), each
    group sorted along the other axis; groups of one are kept."""
    out: list[list[Pad]] = []
    for p in sorted(pads, key=lambda q: q.position_mm[axis]):
        if out and abs(p.position_mm[axis] - out[-1][-1].position_mm[axis]) <= ROW_TOL_MM:
            out[-1].append(p)
        else:
            out.append([p])
    return [sorted(r, key=lambda q: q.position_mm[1 - axis]) for r in out]


def two_row_axis(pads: list[Pad]) -> int | None:
    """0 when the pads sit in exactly two columns (rows on -X and +X), 1 for two
    lines on -Y and +Y, None for anything else. A 2x2 or a two-pad part is None."""
    counts = [len(rows(pads, axis)) for axis in (0, 1)]
    if counts[0] == 2 and counts[1] > 2:
        return 0
    if counts[1] == 2 and counts[0] > 2:
        return 1
    return None


def winding(pads: list[Pad]) -> int:
    """+1 when the numbers run counter-clockwise seen from the top (the usual
    way), -1 clockwise, 0 when the numbers do not say (fewer than 3 in sequence,
    or the pads lie on one line)."""
    by_number: dict[int, list[float]] = {}
    for p in pads:
        if p.number.strip().isdigit():
            by_number.setdefault(int(p.number), p.position_mm)
    pts = [by_number[n] for n in sorted(by_number)]
    if len(pts) < 3:
        return 0
    turn = sum(a[0] * b[1] - b[0] * a[1] for a, b in pairwise([*pts, pts[0]]))
    x0, y0, x1, y1 = (min(p[0] for p in pts), min(p[1] for p in pts),
                      max(p[0] for p in pts), max(p[1] for p in pts))
    if abs(turn) < 0.05 * max((x1 - x0) * (y1 - y0), 0.01):
        return 0
    return -1 if turn > 0 else 1        # +Y points down


def ring(pads: list[Pad]) -> list[str] | None:
    """Pad numbers in the order they lie around the package, counter-clockwise seen
    from the top, or None when the numeric pads do not lie on one convex outline
    (inner rows, staggered leads, one line)."""
    at: dict[int, list[float]] = {}
    for p in pads:
        if not p.number.strip().isdigit() or int(p.number) in at:
            return None
        at[int(p.number)] = p.position_mm
    if len(at) < 4:
        return None
    xs, ys = zip(*at.values(), strict=True)
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    order = sorted(at, key=lambda n: math.atan2(cy - at[n][1], at[n][0] - cx))
    size = max(max(xs) - min(xs), max(ys) - min(ys))
    for a, b, c in zip(order, order[1:] + order[:1], order[2:] + order[:2], strict=True):
        (ax, ay), (bx, by), (px, py) = at[a], at[b], at[c]
        if (bx - ax) * (py - by) - (by - ay) * (px - bx) > ROW_TOL_MM * size:    # a dent
            return None
    if min(max(xs) - min(xs), max(ys) - min(ys)) <= ROW_TOL_MM:
        return None
    return [str(n) for n in order]


def runs_round(pads: list[Pad]) -> int:
    """:func:`winding` where the numbers do run round the outline of a part whose family no
    rule knows, else 0: a connector, a relay or a zigzag may be numbered in any way."""
    at: dict[int, list[float]] = {}
    for p in pads:
        if p.number.strip().isdigit():
            at.setdefault(int(p.number), p.position_mm)
    pts = [at[n] for n in sorted(at)]
    if len(pts) < 6 or len(pts) < 0.8 * len({p.number for p in pads}):
        return 0
    steps = [math.dist(a, b) for a, b in pairwise(pts)]
    usual = median(steps)
    near = sum(s <= 1.5 * usual and min(abs(a[0] - b[0]), abs(a[1] - b[1])) <= ROW_TOL_MM
               for s, (a, b) in zip(steps, pairwise(pts), strict=True))
    nearest = median(min(math.dist(a, b) for b in pts if b is not a) for a in pts)
    area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in pairwise([*pts, pts[0]]))) / 2
    xs, ys = zip(*pts, strict=True)
    if (usual > 1.3 * nearest or near < 0.55 * len(steps)
            or area < 0.5 * (max(xs) - min(xs)) * (max(ys) - min(ys))):
        return 0
    return winding(pads)


def out_of_order(order: list[str]) -> list[str]:
    """The numbers of a :func:`ring` that break its count, empty when it runs one way
    round. A left-out number (a cut lead) breaks nothing."""
    rank = {n: i for i, n in enumerate(sorted(order, key=int))}
    steps = [(rank[b] - rank[a]) % len(order)
             for a, b in zip(order, order[1:] + order[:1], strict=True)]
    way = 1 if steps.count(1) >= steps.count(len(order) - 1) else len(order) - 1
    wrong = {n for a, b, s in zip(order, order[1:] + order[:1], steps, strict=True)
             if s != way for n in (a, b)}
    return sorted(wrong, key=int)


def exchanged(pads: list[Pad]) -> tuple[str, str] | None:
    """The two pads whose numbers must be exchanged for the count to run round, None when
    it does or when more is wrong."""
    order = ring(pads)
    wrong = out_of_order(order) if order else []
    if order is None or not 0 < len(wrong) <= 6:
        return None
    for a, b in combinations(wrong, 2):
        if not out_of_order([{a: b, b: a}.get(n, n) for n in order]):
            return a, b
    return None


def _ball(number: str) -> tuple[int, int] | None:
    """Row and column of a ball name (``B3``, ``AA12``), counted from 0."""
    m = re.fullmatch(r"([A-Z]{1,2})(\d{1,3})", number.strip().upper())
    if m is None:
        return None
    row = 0
    for letter in m.group(1):
        row = row * 26 + ord(letter) - 64
    return row, int(m.group(2))


def ball_hand(pads: list[Pad]) -> int:
    """+1 when a grid of ball names is a top view (from A1 the letters go down and the
    numbers to the right, turned or not), -1 for its mirror image, 0 when the names do
    not say. JEDEC names every ball grid the same way round."""
    named = [(b, p.position_mm) for p in pads if (b := _ball(p.number))]
    if len(named) < 4 or len(named) < 0.8 * len(pads):
        return 0
    n = len(named)
    rows_, cols = [b[0] for b, _ in named], [b[1] for b, _ in named]
    x, y = [at[0] for _, at in named], [at[1] for _, at in named]

    def along(names: list[int], at: list[float]) -> float:
        a, b = sum(names) / n, sum(at) / n
        return sum((u - a) * (v - b) for u, v in zip(names, at, strict=True))

    cross = along(cols, x) * along(rows_, y) - along(cols, y) * along(rows_, x)
    size = (max(x) - min(x)) * (max(y) - min(y)) * n * n
    spread = (max(cols) - min(cols)) * (max(rows_) - min(rows_))
    if not size or not spread or abs(cross) < 1e-3 * size * spread:
        return 0
    return 1 if cross > 0 else -1


def turn_point(p: tuple[float, float] | list[float], degrees: int) -> tuple[float, float]:
    """``p`` turned counter-clockwise as seen on screen (+Y down) by a multiple of
    90: left goes to the bottom, bottom to the right."""
    x, y = p[0], p[1]
    for _ in range(degrees // 90 % 4):
        x, y = y, -x
    return x + 0.0, y + 0.0
