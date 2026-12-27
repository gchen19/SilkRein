"""The geometry of the placement repair loop (#908), over many candidates at once: boxes,
which answer most questions, and convex polygons for the rest."""
from __future__ import annotations

import numpy as np

Box = tuple[float, float, float, float]


def _hull(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _shift(box: Box, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """``box`` at each ``(x, y)``: shape ``(n, 4)``."""
    return np.stack([xs + box[0], ys + box[1], xs + box[2], ys + box[3]], axis=1)


def box_gap(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Distance between every box of ``a`` ``(n, 4)`` and of ``b`` ``(m, 4)``: ``(n, m)``,
    negative by the overlap depth."""
    dx = np.maximum(a[:, None, 0] - b[None, :, 2], b[None, :, 0] - a[:, None, 2])
    dy = np.maximum(a[:, None, 1] - b[None, :, 3], b[None, :, 1] - a[:, None, 3])
    return np.where((dx > 0) & (dy > 0), np.hypot(dx, dy), np.maximum(dx, dy))


def box_line_distance(boxes: np.ndarray, lines: np.ndarray) -> np.ndarray:
    """Distance between every box ``(n, 4)`` and every line ``x1 y1 x2 y2`` ``(m, 4)``;
    0 where they touch or cross."""
    b, s = boxes[:, None, :], lines[None, :, :]
    x1, y1 = s[..., 0], s[..., 1]
    dx, dy = s[..., 2] - x1, s[..., 3] - y1

    def outside(px, py):
        return np.hypot(np.maximum(np.maximum(b[..., 0] - px, px - b[..., 2]), 0.0),
                        np.maximum(np.maximum(b[..., 1] - py, py - b[..., 3]), 0.0))

    best = np.minimum(outside(x1, y1), outside(s[..., 2], s[..., 3]))
    length2 = np.maximum(dx * dx + dy * dy, 1e-18)
    for cx, cy in ((0, 1), (2, 1), (2, 3), (0, 3)):
        t = np.clip(((b[..., cx] - x1) * dx + (b[..., cy] - y1) * dy) / length2, 0.0, 1.0)
        best = np.minimum(best, np.hypot(x1 + t * dx - b[..., cx], y1 + t * dy - b[..., cy]))
    # both ends outside, yet the line goes through the box: clip it to the box's sides
    lo, hi = np.zeros_like(best), np.ones_like(best)
    for d, p, near, far in ((dx, x1, b[..., 0], b[..., 2]), (dy, y1, b[..., 1], b[..., 3])):
        flat = np.abs(d) < 1e-12
        safe = np.where(flat, 1.0, d)
        t0, t1 = (near - p) / safe, (far - p) / safe
        within = (p >= near) & (p <= far)
        lo = np.maximum(lo, np.where(flat, np.where(within, 0.0, 2.0), np.minimum(t0, t1)))
        hi = np.minimum(hi, np.where(flat, 1.0, np.maximum(t0, t1)))
    return np.where(lo <= hi, 0.0, best)


def inside(pts: np.ndarray, polygon) -> np.ndarray:
    """Which of the points ``(n, 2)`` lie in ``polygon``."""
    p = np.asarray(polygon, float)
    a, b = p[None], np.roll(p, -1, axis=0)[None]
    x, y = pts[:, None, 0], pts[:, None, 1]
    spans = (a[..., 1] > y) != (b[..., 1] > y)
    rise = np.where(spans, b[..., 1] - a[..., 1], 1.0)
    return (spans & (x < a[..., 0] + (y - a[..., 1]) * (b[..., 0] - a[..., 0]) / rise)
            ).sum(axis=1) % 2 == 1


# --- convex polygons ----------------------------------------------------------

_CHUNK = 20_000                # questions at a time, so that they stay in the cache


def difference(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """The Minkowski difference ``b - a`` of convex polygons, pair by pair: ``a`` ``(n, k, 2)``
    moved by ``p`` meets ``b`` ``(n, m, 2)`` where ``p`` lies in it. ``(n, k + m, 2)``, all
    counter-clockwise; a repeated corner does no harm, so a point and a line are polygons
    too."""
    edges = np.concatenate([a - np.roll(a, -1, axis=1), np.roll(b, -1, axis=1) - b], axis=1)
    turn = np.arctan2(edges[..., 1], edges[..., 0])
    edges = np.take_along_axis(edges, np.argsort(turn, axis=1, kind="stable")[..., None], axis=1)
    out = np.cumsum(edges, axis=1)
    # the edges give the shape; where it lies follows from its farthest sides
    return out + (b.max(axis=1) - a.min(axis=1) - out.max(axis=1))[:, None]


def outside(shapes: np.ndarray, which: np.ndarray, points: np.ndarray) -> np.ndarray:
    """How far each of ``points`` ``(q, 2)`` is from the convex polygon ``which[q]`` of
    ``shapes``, and inside it how far from its nearest side, as a negative number."""
    side = shapes - np.roll(shapes, 1, axis=1)
    length = np.hypot(side[..., 0], side[..., 1])
    real = length > 1e-9
    unit = side / np.where(real, length, 1.0)[..., None]
    flat = ~real.any(axis=1)               # a point against a point
    out = np.empty(len(points))
    for i in range(0, len(points), _CHUNK):
        at, p = which[i:i + _CHUNK], points[i:i + _CHUNK]
        d, u, long, ok = p[:, None] - shapes[at], unit[at], length[at], real[at]
        across = np.where(ok, d[..., 0] * u[..., 1] - d[..., 1] * u[..., 0], -np.inf).max(axis=1)
        # from the end of each side back along it
        back = np.clip(-(d[..., 0] * u[..., 0] + d[..., 1] * u[..., 1]), 0.0,
                       np.where(ok, long, 0.0))
        away = np.hypot(d[..., 0] + back * u[..., 0], d[..., 1] + back * u[..., 1]).min(axis=1)
        out[i:i + _CHUNK] = np.where((across < -1e-9) & ~flat[at], across, away)
    return out
