"""Copper as shapes, and whether two of them touch: the one rule for it (#989, #1048).

KiCad joins two items of a net wherever their copper overlaps on a layer (:func:`touch`).
What counts the pieces of a net (:mod:`.net_copper`) and what follows its route
(:mod:`.analysis.net_route_path`) both ask here.

So does what looks for a stale fill (#1049): :mod:`.net_copper` and
``analysis.pdn_reference_plane.detect_stale_fills``. A fill has no mark that it is stale,
but a fresh one holds no copper of another net (:func:`lies_in_fill`) and stays inside its
zone's outline (:func:`outside_outline`).
"""
from __future__ import annotations

import math
from collections.abc import Iterable

import numpy as np

from .copper_geometry import Shape
from .copper_raster import rot

#: A gap or an overlap smaller than this is not told from the other: KiCad flattens a
#: curve to within 0.005 mm of it.
TOLERANCE_MM = 0.005
_SAMPLES = 48
_BAND_EDGES = 256


class Blob:
    """Copper as every point within ``r`` of a polygon or, if not ``solid``, of a line."""

    __slots__ = ("_bands", "box", "p", "q", "r", "solid")

    def __init__(self, points: Iterable, r: float = 0.0, *, solid: bool = False):
        pts = np.asarray(points, dtype=float).reshape(-1, 2)
        self.r, self.solid = r, solid
        if solid or len(pts) == 1:
            self.p, self.q = pts, np.roll(pts, -1, axis=0)
        else:
            self.p, self.q = pts[:-1], pts[1:]
        lo, hi = pts.min(axis=0) - r, pts.max(axis=0) + r
        self.box = (lo[0], lo[1], hi[0], hi[1])
        self._bands = self._banded() if len(self.p) > _BAND_EDGES else None

    def _banded(self) -> tuple[float, float, list[np.ndarray]]:
        """The edges by the strips of ``y`` they reach into: a pour has thousands."""
        low, high = self.p[:, 1].min(), self.p[:, 1].max()
        n = min(256, len(self.p) // 32)
        step = max((high - low) / n, 1e-9)
        at = np.clip((np.stack([self.p[:, 1], self.q[:, 1]]) - low) // step, 0, n - 1).astype(int)
        first, last = at.min(axis=0), at.max(axis=0)
        rows: list[list[int]] = [[] for _ in range(n)]
        for i, (a, b) in enumerate(zip(first.tolist(), last.tolist(), strict=True)):
            for k in range(a, b + 1):
                rows[k].append(i)
        return low, step, [np.asarray(r, dtype=int) for r in rows]

    def edges(self, box, reach: float) -> np.ndarray:
        """The numbers of the edges within ``reach`` of ``box``."""
        x0, y0, x1, y1 = box[0] - reach, box[1] - reach, box[2] + reach, box[3] + reach
        some = self._strip(y0, y1)
        p, q = (self.p, self.q) if some is None else (self.p[some], self.q[some])
        near = np.nonzero((np.minimum(p[:, 0], q[:, 0]) <= x1)
                          & (np.maximum(p[:, 0], q[:, 0]) >= x0)
                          & (np.minimum(p[:, 1], q[:, 1]) <= y1)
                          & (np.maximum(p[:, 1], q[:, 1]) >= y0))[0]
        return near if some is None else some[near]

    def _strip(self, y0: float, y1: float) -> np.ndarray | None:
        if self._bands is None:
            return None
        low, step, rows = self._bands
        a = max(0, min(len(rows) - 1, int((y0 - low) // step)))
        b = max(0, min(len(rows) - 1, int((y1 - low) // step)))
        return rows[a] if a == b else np.unique(np.concatenate(rows[a:b + 1]))

    def holds(self, pts: np.ndarray) -> np.ndarray:
        """Which of ``pts`` the polygon has inside, even-odd."""
        some = self._strip(pts[:, 1].min(), pts[:, 1].max())
        p, q = (self.p, self.q) if some is None else (self.p[some], self.q[some])
        x, y = pts[:, :1], pts[:, 1:]
        up = (p[:, 1] > y) != (q[:, 1] > y)
        rise = q[:, 1] - p[:, 1]
        at = p[:, 0] + (y - p[:, 1]) * (q[:, 0] - p[:, 0]) / np.where(rise == 0, 1.0, rise)
        return np.count_nonzero(up & (x < at), axis=1) % 2 == 1

    def samples(self, box) -> np.ndarray:
        """Some of its corners, edge middles and its middle, those in ``box``."""
        pts = np.concatenate([self.p, self.q[-1:], (self.p + self.q) / 2])
        if self.solid:
            middle = self.p.mean(axis=0, keepdims=True)
            if self.holds(middle)[0]:
                pts = np.concatenate([middle, pts])
        pts = pts[(pts[:, 0] >= box[0]) & (pts[:, 0] <= box[2])
                  & (pts[:, 1] >= box[1]) & (pts[:, 1] <= box[3])]
        return pts[::max(1, math.ceil(len(pts) / _SAMPLES))]


def to_segments(pts: np.ndarray, p: np.ndarray, q: np.ndarray) -> np.ndarray:
    """Distance of each point to each segment, ``(points, segments)``."""
    d = q - p
    n = (d * d).sum(axis=1)
    rel = pts[:, None, :] - p[None, :, :]
    t = np.clip((rel * d).sum(axis=2) / np.where(n == 0, 1.0, n), 0.0, 1.0)
    return np.hypot(rel[..., 0] - t * d[:, 0], rel[..., 1] - t * d[:, 1])


def _off_line(pts: np.ndarray, p: np.ndarray, q: np.ndarray) -> np.ndarray:
    """Signed distance of each point from the line through each segment."""
    d = q - p
    n = np.hypot(d[:, 0], d[:, 1])
    rel = pts[:, None, :] - p[None, :, :]
    return (rel[..., 1] * d[:, 0] - rel[..., 0] * d[:, 1]) / np.where(n == 0, 1.0, n)


def _edge_gap(ap, aq, bp, bq) -> tuple[float, float]:
    """``(distance, depth)`` between two sets of segments; ``depth`` is above 0 where two
    of them cross: how far the crossing would have to be moved to be none."""
    a1, a2 = _off_line(ap, bp, bq), _off_line(aq, bp, bq)
    b1, b2 = _off_line(bp, ap, aq).T, _off_line(bq, ap, aq).T
    cross = (a1 * a2 < 0) & (b1 * b2 < 0)
    if cross.any():
        depth = np.minimum(np.minimum(abs(a1), abs(a2)), np.minimum(abs(b1), abs(b2)))
        return 0.0, float(depth[cross].max())
    return float(min(to_segments(ap, bp, bq).min(), to_segments(aq, bp, bq).min(),
                     to_segments(bp, ap, aq).min(), to_segments(bq, ap, aq).min())), 0.0


def gap(a: Blob, b: Blob) -> float:
    """How far apart two blobs are, mm; below 0 how deep they overlap. Exact near 0, and
    no more than a bound of it further off."""
    reach = a.r + b.r + 4 * TOLERANCE_MM
    near_a, near_b = a.edges(b.box, reach), b.edges(a.box, reach)
    dist = reach
    if len(near_a) and len(near_b):
        step = max(1, 1_000_000 // len(near_b))
        bp, bq = b.p[near_b], b.q[near_b]
        for k in range(0, len(near_a), step):
            some = near_a[k:k + step]
            d, depth = _edge_gap(a.p[some], a.q[some], bp, bq)
            dist = min(dist, d)
            if depth > TOLERANCE_MM:
                return -(a.r + b.r + depth)
    deepest = None
    for solid, other in ((a, b), (b, a)):
        if not solid.solid:
            continue
        pts = other.samples(solid.box)
        pts = pts[solid.holds(pts)] if len(pts) else pts
        if len(pts):
            own = solid.edges((*pts.min(axis=0), *pts.max(axis=0)), reach)
            depth = (float(min(reach, to_segments(pts, solid.p[own], solid.q[own])
                               .min(axis=1).max())) if len(own) else reach)
            deepest = max(deepest or 0.0, depth)
    return (dist if deepest is None else -deepest) - a.r - b.r


def blobs(shapes: Iterable[Shape]) -> list[Blob]:
    out: list[Blob] = []
    pen: list = []                           # the points of a stroke drawn in several runs
    width = 0.0
    for shape in (*shapes, None):
        run = shape is not None and shape.op == "capsule"
        if pen and not (run and shape.args[0] == pen[-1] and shape.args[2] == width):
            out.append(Blob(pen, width / 2))
            pen = []
        if run:
            a, b, width = shape.args
            pen = [*pen, b] if pen else [a, b]
        elif shape is not None:
            out.append(_blob(shape))
    return out


def _blob(shape: Shape) -> Blob:
    if shape.op == "circle":
        x, y, r = shape.args
        return Blob([(x, y)], r)
    if shape.op == "rrect":
        cx, cy, w, h, r, angle = shape.args
        r = min(r, w / 2, h / 2)
        return box_at(cx, cy, w / 2 - r, h / 2 - r, angle, r)
    return Blob(shape.args[0], solid=True)


def box_at(cx: float, cy: float, hw: float, hh: float, angle: float, r: float = 0.0) -> Blob:
    """A rectangle at a pad's angle, grown by ``r``."""
    return _turned([(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)], cx, cy, angle, r)


def _turned(pts: list, cx: float, cy: float, angle: float, r: float = 0.0) -> Blob:
    at = [rot(u, v, -angle) for u, v in pts]
    return Blob([(cx + u, cy + v) for u, v in at], r, solid=True)


def _apart(a: Blob, b: Blob) -> bool:
    """Their boxes are too far from each other for the copper to touch."""
    return (max(a.box[0], b.box[0]) - min(a.box[2], b.box[2]) > TOLERANCE_MM
            or max(a.box[1], b.box[1]) - min(a.box[3], b.box[3]) > TOLERANCE_MM)


def touch(a: Blob, b: Blob) -> bool | None:
    """Whether KiCad joins the two; ``None`` where they are too close to tell."""
    if _apart(a, b):
        return False
    apart = gap(a, b)
    return None if abs(apart) <= TOLERANCE_MM else apart < 0


def lies_in_fill(fill: Blob, copper: Blob) -> bool:
    """A sign of a stale fill: ``copper``, of another net, is in it. KiCad clears a fill
    round the whole of such copper, so a track that crosses the fill shows as well as one
    that ends in it."""
    return not _apart(fill, copper) and gap(fill, copper) < -TOLERANCE_MM


def outside_outline(outline: Blob, fill: Blob, smoothing_mm: float = 0.0) -> np.ndarray | None:
    """The other sign: a corner of the fill out of its zone's outline, as one has that was
    filled before the outline was drawn smaller. ``None`` if there is none. A corner rounded
    by ``smoothing_mm`` may cut an inner corner of the outline."""
    for some in (fill.p[k:k + 512] for k in range(0, len(fill.p), 512)):
        out = some[~outline.holds(some)]
        if len(out):
            far = to_segments(out, outline.p, outline.q).min(axis=1)
            if far.max() > smoothing_mm + TOLERANCE_MM:
                return out[far.argmax()]
    return None


def chamfered(rect: tuple, cut_mm: float, corners: Iterable[str]) -> Blob:
    """What is copper for certain of a rounded rectangle ``(cx, cy, w, h, r, angle)`` with
    ``corners`` cut off straight: a round corner is taken as its chord."""
    cx, cy, w, h, round_, angle = rect
    named, pts = set(corners), []
    for name, u, v in (("top_left", -1, -1), ("top_right", 1, -1), ("bottom_right", 1, 1),
                       ("bottom_left", -1, 1)):
        cut = cut_mm if name in named else round_
        ends = [(u * (w / 2 - cut), v * h / 2), (u * w / 2, v * (h / 2 - cut))]
        pts += ends if u * v < 0 else ends[::-1]
    return _turned(pts, cx, cy, angle)
