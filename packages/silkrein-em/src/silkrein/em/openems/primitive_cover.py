"""Which drawn primitive the engine would find no cell for (#659).

openEMS gives each cell to the highest priority there, and reports a primitive that got
none as unused: a warning that means nothing when the primitive lies under others, and the
only sign when a radiator went missing (SR-2624). So what lies wholly under others is not
drawn. Whether it does is asked of the others TOGETHER: two tracks that meet in a pad, or
the row of clearances beside it, cover what none of them covers alone.

The question is put to a raster, because the outlines are of any shape and this
environment has no polygon library. A strip thinner than :data:`GRID_MM` counts as covered,
since the mesh has hardly ever a line in it. Hardly: a clearance is not left out on this
word (:func:`.tht_pads.draw_tht_pads`), for copper would run through the hair to the pad.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

import numpy as np

_XY = tuple[float, float]
GRID_MM = 0.04
#: Samples along one side of a tile.
_TILE = 400
_EPS = 1e-6


class Prim(NamedTuple):
    """One drawn solid: its priority, its height and its outline."""

    priority: int
    z_low: float
    z_high: float
    ring: list


def disc(at: _XY, r: float, n: int = 48) -> list[_XY]:
    return [(at[0] + r * math.cos(2 * math.pi * k / n), at[1] + r * math.sin(2 * math.pi * k / n))
            for k in range(n)]


def area(ring: list[_XY]) -> float:
    """Signed area of a closed ring."""
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(
        ring, [*ring[1:], ring[0]], strict=True)) / 2.0


def inside(ring: list[_XY], x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Which points lie in ``ring`` (even-odd)."""
    a = np.asarray(ring, dtype=float)
    b = np.roll(a, -1, axis=0)
    rising = a[:, 1] != b[:, 1]
    a, b, px, py = a[rising], b[rising], x.ravel(), y.ravel()
    hit = np.zeros(px.shape, dtype=bool)
    step = max(1, 2_000_000 // max(1, px.size))
    for k in range(0, len(a), step):
        (ax, ay), (bx, by) = a[k:k + step, :, None].transpose(1, 0, 2), \
            b[k:k + step, :, None].transpose(1, 0, 2)
        crossed = ((ay > py) != (by > py)) & (px < ax + (py - ay) * (bx - ax) / (by - ay))
        hit ^= np.logical_xor.reduce(crossed, axis=0)
    return hit.reshape(x.shape)


def _on_grid(ring: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """:func:`inside` for the grid ``x`` by ``y`` (ascending), a row at a time: a big fill
    has tens of thousands of corners."""
    a, b = ring, np.roll(ring, -1, axis=0)
    low, high = np.minimum(a[:, 1], b[:, 1]), np.maximum(a[:, 1], b[:, 1])
    near = (low < y[-1]) & (high >= y[0]) & (low != high) if y.size else np.zeros(len(a), bool)
    a, b = a[near], b[near]
    edge, row = np.nonzero((a[:, 1, None] > y) != (b[:, 1, None] > y))
    (ax, ay), (bx, by) = a[edge].T, b[edge].T
    at = np.searchsorted(x, ax + (y[row] - ay) * (bx - ax) / (by - ay))
    n = len(x) + 1
    crossings = np.bincount(row * n + at, minlength=len(y) * n).reshape(len(y), n)
    return (crossings[:, ::-1].cumsum(axis=1)[:, ::-1][:, 1:] % 2).astype(bool)


def _blocks(mask: np.ndarray) -> bool:
    """Is there a 2 x 2 block of samples: something as wide as the grid?"""
    return bool((mask[1:, 1:] & mask[:-1, 1:] & mask[1:, :-1] & mask[:-1, :-1]).any())


def _box(ring: list[_XY]) -> tuple[float, float, float, float]:
    xs, ys = zip(*ring, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def covered(ring: list[_XY], covers: list[list[_XY]]) -> bool:
    """Does ``ring`` lie in the union of ``covers``, but for strips thinner than
    :data:`GRID_MM`?"""
    return Pile([Prim(1, 0.0, 0.0, c) for c in covers]).over(Prim(0, 0.0, 0.0, ring))


class Pile:
    """Drawn solids, to ask of another whether it lies under them. Their boxes are held
    against each question first: a dense pin field has hundreds of them."""

    def __init__(self, prims: list[Prim]) -> None:
        self.rings = [np.asarray(p.ring, dtype=float) for p in prims]
        self.box = np.array([_box(p.ring) for p in prims], dtype=float).reshape(-1, 4)
        self.head = np.array([p[:3] for p in prims], dtype=float).reshape(-1, 3)
        self.area = np.array([abs(area(p.ring)) for p in prims], dtype=float)
        self.corners = np.concatenate([*self.rings, np.empty((0, 2))])
        self.starts = np.cumsum([0, *map(len, self.rings)])[:-1]

    def _meet(self, box: tuple) -> np.ndarray:
        x0, y0, x1, y1 = box
        b = self.box
        return (b[:, 0] < x1) & (b[:, 2] > x0) & (b[:, 1] < y1) & (b[:, 3] > y0)

    def _beside(self, ring: np.ndarray, near: np.ndarray) -> np.ndarray:
        """Those of ``near`` that a long slanted ``ring`` runs past: in a diagonal bus every
        track is in the box of every other."""
        run = np.roll(ring, -1, axis=0) - ring
        dx, dy = run[np.argmax(np.hypot(*run.T))]
        own, all_ = (c @ np.array([-dy, dx]) for c in (ring, self.corners))
        low, high = (f.reduceat(all_, self.starts)[near] for f in (np.minimum, np.maximum))
        return (high <= own.min()) | (low >= own.max())

    def spanning(self, p: Prim, *, level: bool = False) -> np.ndarray:
        """Which are above ``p`` (with ``level`` also those as high) at its full height."""
        prio, low, high = self.head.T
        return ((prio >= p.priority if level else prio > p.priority)
                & (low <= p.z_low + _EPS) & (high >= p.z_high - _EPS))

    def over(self, p: Prim, which: np.ndarray | None = None) -> bool:
        """Do those above ``p``, or ``which``, cover it but for a hair?

        The step is never coarser than the grid, however long the shape: at a coarser one
        a 0.3 mm pour of 80 mm was thinner than the samples, and gone."""
        x0, y0, x1, y1 = box = _box(p.ring)
        near = np.flatnonzero((self.spanning(p) if which is None else which) & self._meet(box))
        own = np.asarray(p.ring, dtype=float)
        if near.size > 8 and (x1 - x0) * (y1 - y0) > 4 * abs(area(p.ring)):
            near = near[~self._beside(own, near)]
        if not near.size:
            return False
        b = self.box[near]
        if (b[:, 0].min() > x0 + GRID_MM or b[:, 1].min() > y0 + GRID_MM
                or b[:, 2].max() < x1 - GRID_MM or b[:, 3].max() < y1 - GRID_MM
                or abs(area(p.ring)) * 0.8 > self.area[near].sum()):
            return False
        seen, among = False, np.zeros(len(self.rings), dtype=bool)
        among[near] = True
        for x, y in _tiles(p.ring, box, lambda at: self._holds(at, near)):
            left = _on_grid(own, x, y)
            if not _blocks(left):
                continue
            seen = True
            here = (x[0], y[0], x[-1], y[-1])
            for k in np.flatnonzero(among & self._meet(here)):
                # only the samples in the cover's own box
                q = self.box[k]
                c = slice(*np.searchsorted(x, (q[0], q[2])))
                r = slice(*np.searchsorted(y, (q[1], q[3])))
                left[r, c] &= ~_on_grid(self.rings[k], x[c], y[r])
            if _blocks(left):
                return False
        return seen                     # not once: too thin for this grid to say

    def _holds(self, at: np.ndarray, near: np.ndarray) -> np.ndarray:
        hit = np.zeros(len(at), dtype=bool)
        for k in near:
            q = self.box[k]
            i = np.flatnonzero(~hit & (at[:, 0] > q[0]) & (at[:, 0] < q[2])
                               & (at[:, 1] > q[1]) & (at[:, 1] < q[3]))
            if i.size:
                hit[i] = inside(self.rings[k], at[i, 0], at[i, 1])
        return hit


def _tiles(ring: list[_XY], box: tuple, held: Callable) -> Iterator[tuple]:
    """The rows and columns of samples over ``ring``'s box, in tiles that share a row with the next;
    first those where a point of its edge is not ``held`` by a cover."""
    x0, y0, x1, y1 = box
    nx, ny = (max(8, math.ceil(v / GRID_MM)) for v in (x1 - x0, y1 - y0))
    dx, dy = (x1 - x0) / nx, (y1 - y0) / ny
    order = [(i, k) for i in range(0, nx, _TILE) for k in range(0, ny, _TILE)]
    if len(order) > 1:
        a = np.asarray(ring, dtype=float)
        b = np.roll(a, -1, axis=0)
        n = np.ceil(np.hypot(*(b - a).T)).astype(int) + 1            # a point per mm
        pts = np.concatenate([p + (q - p) * ((np.arange(m) + 0.5) / m)[:, None]
                              for p, q, m in zip(a, b, n, strict=True)])
        first = {(min(int((x - x0) / dx), nx - 1) // _TILE * _TILE,
                  min(int((y - y0) / dy), ny - 1) // _TILE * _TILE) for x, y in pts[~held(pts)]}
        order.sort(key=lambda t: t not in first)
    for i, k in order:
        yield (x0 + (np.arange(i, min(i + _TILE + 1, nx)) + 0.5) * dx,
               y0 + (np.arange(k, min(k + _TILE + 1, ny)) + 0.5) * dy)


def drawn(csx: Any) -> list[Prim]:
    """Every upright solid in a CSXCAD structure, or in the quick estimate's recorder."""
    if hasattr(csx, "prims"):
        return [Prim(p["priority"], *p["z"], disc(p["at"], p["r"]) if p["shape"] == "cylinder"
                     else p["pts"]) for p in csx.prims if p["shape"] != "box"]
    out = []
    for prop in csx.GetAllProperties():
        for p in prop.GetAllPrimitives():
            kind = p.GetTypeName()
            if kind == "LinPoly":
                z = p.GetElevation()
                ring = [tuple(map(float, q)) for q in np.asarray(p.GetCoords()).T]
                out.append(Prim(p.GetPriority(), z, z + p.GetLength(), ring))
            elif kind == "Cylinder":
                a, b = p.GetStart(), p.GetStop()
                out.append(Prim(p.GetPriority(), *sorted((a[2], b[2])),
                                disc((a[0], a[1]), p.GetRadius())))
    return out


def needed(items: list[Prim], above: list[Prim]) -> list[bool]:
    """Which of ``items`` own a cell among each other and ``above``. Of several that cover
    one another the largest stay, and what they cover together stays covered."""
    pile, n = Pile([*items, *above]), len(items)
    mine = np.arange(len(pile.rings)) < n
    there = np.ones(len(pile.rings), dtype=bool)
    for i in np.argsort(pile.area[:n], kind="stable"):
        which = pile.spanning(items[i]) | (mine & pile.spanning(items[i], level=True))
        which[i] = False
        there[i] = not pile.over(items[i], which & there)
    return there[:n].tolist()
