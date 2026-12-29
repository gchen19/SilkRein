"""How near a part's copper comes to a milled edge of the board.

A courtyard does not answer that: KiCad's own 0402 keeps 0.15 mm round its pads and a mounting hole
may keep several, while the board asks for one distance between its edge and copper.
"""

from __future__ import annotations

import math
from itertools import pairwise

import numpy as np

RASTER = 0.25
#: Copper nearer than it may be by less than this is not reported by KiCad either.
HAIR_MM = 5e-4
#: What copper too near an edge counts for beside the distance that lacks: more than any area
#: that still passes for on the board.
TOO_NEAR = 0.1
#: A curved edge is read as short straight ones, which cut inside a hollow by up to this part of
#: their length.
BENT, BENT_MM = 0.02, 0.02
AT_ONCE = 4000


class Map:
    """Good and bad cells of the board's box, and how much of a rectangle is not good, in O(1).
    Everything beyond the box is bad."""

    def __init__(self, problem):
        self.x0, self.y0, x1, y1 = problem.rect
        self.nx, self.ny = round((x1 - self.x0) / RASTER), round((y1 - self.y0) / RASTER)
        self.xs, self.ys = np.meshgrid(
            self.x0 + (np.arange(self.nx) + 0.5) * RASTER,
            self.y0 + (np.arange(self.ny) + 0.5) * RASTER,
        )

    def fill(self, good) -> None:
        self.sum = np.zeros((self.ny + 1, self.nx + 1))
        self.sum[1:, 1:] = good.cumsum(0).cumsum(1)

    def area(self, r) -> float:
        # cells the rectangle touches, a hair of it aside
        a, b = (
            math.floor((r[0] - self.x0) / RASTER + 0.04),
            math.ceil((r[2] - self.x0) / RASTER - 0.04),
        )
        c, d = (
            math.floor((r[1] - self.y0) / RASTER + 0.04),
            math.ceil((r[3] - self.y0) / RASTER - 0.04),
        )
        whole = (b - a) * (d - c)
        a, b = min(max(a, 0), self.nx), min(max(b, 0), self.nx)
        c, d = min(max(c, 0), self.ny), min(max(d, 0), self.ny)
        s = self.sum
        return (whole - float(s[d, b] - s[c, b] - s[d, a] + s[c, a])) * RASTER * RASTER

    def areas(self, xs, ys, r):
        """:meth:`area` of the rectangle ``r`` moved to each of the points."""
        a = np.floor((xs + r[0] - self.x0) / RASTER + 0.04).astype(int)
        b = np.ceil((xs + r[2] - self.x0) / RASTER - 0.04).astype(int)
        c = np.floor((ys + r[1] - self.y0) / RASTER + 0.04).astype(int)
        d = np.ceil((ys + r[3] - self.y0) / RASTER - 0.04).astype(int)
        whole = (b - a) * (d - c)
        a, b = np.clip(a, 0, self.nx), np.clip(b, 0, self.nx)
        c, d = np.clip(c, 0, self.ny), np.clip(d, 0, self.ny)
        s = self.sum
        return (whole - (s[d, b] - s[c, b] - s[d, a] + s[c, a])) * RASTER * RASTER


class Edge(Map):
    """The outline, the cutouts and the loose lines of the edge, and the copper they keep off."""

    def __init__(self, problem):
        super().__init__(problem)
        loops = [[*loop, loop[0]] for loop in (problem.outline, *problem.cutouts)]
        rows = [(*a, *b) for line in (*loops, *problem.lines) for a, b in pairwise(line) if a != b]
        self.rows = np.array(rows, float).reshape(-1, 4)
        long = np.hypot(*(self.rows[:, 2:] - self.rows[:, :2]).T)
        askew = (np.abs(self.rows[:, 2:] - self.rows[:, :2]) > 1e-6).all(1)
        self.need = problem.edge_clearance + askew * np.minimum(BENT * long, BENT_MM)
        # a cell that is far enough whole; what lies on such cells alone needs no closer look
        good = np.ones(self.xs.shape, bool)
        for row, need in zip(self.rows.tolist(), self.need.tolist(), strict=True):
            good &= _from_line(self.xs, self.ys, row) >= need + RASTER * math.sqrt(0.5)
        self.fill(good)

    def lacks(self, rects) -> np.ndarray:
        """By how much each rectangle is nearer to an edge than copper may be; 0: far enough."""
        rects = np.asarray(rects, float).reshape(-1, 4)
        return np.concatenate([np.zeros(0), *map(self._lacks, _parts_of(rects))])

    def _lacks(self, rects):
        lack = self.need - _between(rects, self.rows)
        lack[lack < HAIR_MM] = 0.0
        return lack.max(1)

    def off(self, copper) -> float:
        """What a part whose copper is these rectangles costs."""
        if not len(copper) or self._far(copper):
            return 0.0
        lack = float(self.lacks(copper).max())
        return lack + TOO_NEAR if lack else 0.0

    def _far(self, copper) -> bool:
        return self.area([*copper[:, :2].min(0).tolist(), *copper[:, 2:].max(0).tolist()]) == 0

    def clear(self, xs, ys, copper):
        """At which of the points is the copper, drawn round (0, 0), far enough from every edge?"""
        if not len(copper) or not len(xs):
            return np.ones(len(xs), bool)
        whole = np.concatenate([copper[:, :2].min(0), copper[:, 2:].max(0)])
        at = np.stack([xs, ys, xs, ys], 1)
        good = self.areas(xs, ys, whole.tolist()) == 0
        for shape in (whole[None], copper):
            left = np.flatnonzero(~good)
            rects = (at[left][:, None] + shape).reshape(-1, 4)
            good[left] = (self.lacks(rects).reshape(len(left), len(shape)) == 0).all(1)
        return good


def _parts_of(rects):
    return [rects[n : n + AT_ONCE] for n in range(0, len(rects), AT_ONCE)]


def _from_line(xs, ys, row):
    """The distance of points from the straight line between two."""
    ax, ay, bx, by = row
    dx, dy = bx - ax, by - ay
    t = np.clip(((xs - ax) * dx + (ys - ay) * dy) / (dx * dx + dy * dy), 0.0, 1.0)
    return np.hypot(xs - ax - t * dx, ys - ay - t * dy)


def _between(rects, rows):
    """The distance of every rectangle from every straight line, 0 where they touch."""
    r, (ax, ay, bx, by) = rects[:, :, None], rows.T
    ends = [
        np.hypot(
            np.maximum(np.maximum(r[:, 0] - x, x - r[:, 2]), 0.0),
            np.maximum(np.maximum(r[:, 1] - y, y - r[:, 3]), 0.0),
        )
        for x, y in ((ax, ay), (bx, by))
    ]
    spots = [_from_line(r[:, i], r[:, j], (ax, ay, bx, by)) for i in (0, 2) for j in (1, 3)]
    off = np.minimum.reduce([*ends, *spots])
    off[_crosses(r, ax, ay, bx - ax, by - ay)] = 0.0
    return off


def _crosses(r, ax, ay, dx, dy):
    start, end = np.zeros((len(r), len(ax))), np.ones((len(r), len(ax)))
    for lo, hi, p, d in ((r[:, 0], r[:, 2], ax, dx), (r[:, 1], r[:, 3], ay, dy)):
        flat = np.abs(d) < 1e-9
        by = np.where(flat, 1.0, d)
        u, v = (lo - p) / by, (hi - p) / by
        start = np.where(flat, start, np.maximum(start, np.minimum(u, v)))
        end = np.where(flat, end, np.minimum(end, np.maximum(u, v)))
        end = np.where(flat & ((p < lo) | (p > hi)), -1.0, end)
    return start <= end
