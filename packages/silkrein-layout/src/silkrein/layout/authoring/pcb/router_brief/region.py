"""Shapes on a raster and on a line: board edge, cutouts, pours and rule areas (#1054).

A shape is a list of polygons. What lies in an odd number of them lies in the shape, so a
rule area that frames the board is its outer polygon and the hole.
"""
from __future__ import annotations

import numpy as np

Pt = tuple[float, float]
Shape = list[list[Pt]]
FAR = 1e3
#: No rule reaches further than this from an edge, so further away nothing is measured.
REACH_MM = 3.0


def _sides(shape: Shape):
    return (s for poly in shape for s in zip(poly, [*poly[1:], poly[0]], strict=True))


def inside(shape: Shape, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Which cells ``(ys, xs)`` lie in ``shape``."""
    out = np.zeros((len(ys), len(xs)), bool)
    for (ax, ay), (bx, by) in _sides(shape):
        rows = np.nonzero((ay > ys) != (by > ys))[0]
        if len(rows):
            at = ax + (ys[rows] - ay) * (bx - ax) / (by - ay)
            out[rows] ^= xs[None, :] < at[:, None]
    return out


def edge_gap(shape: Shape, xs: np.ndarray, ys: np.ndarray, reach: float = REACH_MM) -> np.ndarray:
    """Distance of each cell to the nearest side of ``shape``, exact up to ``reach``."""
    out = np.full((len(ys), len(xs)), FAR)
    for (ax, ay), (bx, by) in _sides(shape):
        i0, i1 = np.searchsorted(ys, (min(ay, by) - reach, max(ay, by) + reach))
        j0, j1 = np.searchsorted(xs, (min(ax, bx) - reach, max(ax, bx) + reach))
        if i0 == i1 or j0 == j1:
            continue
        x, y = xs[None, j0:j1], ys[i0:i1, None]
        dx, dy = bx - ax, by - ay
        t = np.clip(((x - ax) * dx + (y - ay) * dy) / max(dx * dx + dy * dy, 1e-18), 0, 1)
        gap = np.hypot(x - ax - t * dx, y - ay - t * dy)
        out[i0:i1, j0:j1] = np.minimum(out[i0:i1, j0:j1], gap)
    return out


def spans(shape: Shape, axis: int, at: float) -> list[tuple[float, float]]:
    """The stretches of the line ``axis = at`` that lie in ``shape``."""
    met = sorted(a[1 - axis] + (at - a[axis]) / (b[axis] - a[axis]) * (b[1 - axis] - a[1 - axis])
                 for a, b in _sides(shape) if (a[axis] > at) != (b[axis] > at))
    return list(zip(met[::2], met[1::2], strict=False))


def holds(shape: Shape, p: Pt) -> bool:
    """Is ``p`` in ``shape``?"""
    return any(a <= p[1] < b for a, b in spans(shape, 0, p[0]))


def ends(shape: Shape) -> tuple[np.ndarray, np.ndarray]:
    """The sides of ``shape`` as the arrays of their two ends."""
    a, b = (np.array([s[k] for s in _sides(shape)], float) for k in (0, 1))
    return a, b


def covers(sides: tuple[np.ndarray, np.ndarray], points: np.ndarray) -> np.ndarray:
    """Which of ``points``, one ``(x, y)`` a row, lie in the shape with these :func:`ends`."""
    a, b = sides
    out = np.zeros(len(points), bool)
    for k in range(0, len(points), 2000):
        x, y = points[k:k + 2000, 0, None], points[k:k + 2000, 1, None]
        met = (a[:, 1] > y) != (b[:, 1] > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            at = a[:, 0] + (y - a[:, 1]) * (b[:, 0] - a[:, 0]) / (b[:, 1] - a[:, 1])
        out[k:k + 2000] = ((x < at) & met).sum(1) % 2 == 1
    return out


def chord(poly: list[Pt], grow: float, axis: int, at: float) -> list[tuple[float, float]]:
    """The stretches of the line ``axis = at`` within ``grow`` of a convex ``poly``; of any
    other, those in it."""
    if grow <= 0:
        return spans([poly], axis, at)
    met = []
    for a, b in _sides([poly]):
        if (d := abs(a[axis] - at)) <= grow:
            half = (grow * grow - d * d) ** 0.5
            met += [a[1 - axis] - half, a[1 - axis] + half]
        dx, dy = b[0] - a[0], b[1] - a[1]
        size = float(np.hypot(dx, dy))
        for s in (grow, -grow) if size > 1e-9 else ():
            p, q = ((c[0] - s * dy / size, c[1] + s * dx / size) for c in (a, b))
            if (p[axis] > at) != (q[axis] > at):
                t = (at - p[axis]) / (q[axis] - p[axis])
                met.append(p[1 - axis] + t * (q[1 - axis] - p[1 - axis]))
    return [(min(met), max(met))] if met else []
