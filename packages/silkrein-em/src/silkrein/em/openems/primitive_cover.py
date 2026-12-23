"""Which drawn primitive the engine would find no cell for (#659).

openEMS gives each cell to the highest priority there, and reports a primitive that got
none as unused: a warning that means nothing when the primitive lies under others, and the
only sign when a radiator went missing (SR-2624). So what lies wholly under others is not
drawn. Whether it does is asked of the others TOGETHER: two tracks that meet in a pad, or
the row of clearances beside it, cover what none of them covers alone.

The question is put to a raster, because the outlines are of any shape and this
environment has no polygon library. A strip thinner than :data:`GRID_MM` counts as covered,
since the mesh has hardly ever a line in it; :func:`slivers` tells when there is one.
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any, NamedTuple

import numpy as np

_XY = tuple[float, float]
GRID_MM = 0.04
#: What :func:`slivers` still sees (mm).
FINE_MM = 0.008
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


def _blocks(mask: np.ndarray) -> bool:
    """Is there a 2 x 2 block of samples: something as wide as the grid?"""
    return bool((mask[1:, 1:] & mask[:-1, 1:] & mask[1:, :-1] & mask[:-1, :-1]).any())


def _box(ring: list[_XY]) -> tuple[float, float, float, float]:
    xs, ys = zip(*ring, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def covered(ring: list[_XY], covers: list[list[_XY]], grid: float = GRID_MM) -> bool:
    """Does ``ring`` lie in the union of ``covers``, but for strips thinner than ``grid``?

    The step is never coarser than ``grid``, however long the shape: at a coarser one a
    0.3 mm pour of 80 mm was thinner than the samples, and gone."""
    x0, y0, x1, y1 = _box(ring)
    near = [(c, q) for c in covers for q in [_box(c)]
            if q[0] < x1 and q[2] > x0 and q[1] < y1 and q[3] > y0]
    if (not near or min(q[0] for _, q in near) > x0 + grid
            or min(q[1] for _, q in near) > y0 + grid
            or max(q[2] for _, q in near) < x1 - grid
            or max(q[3] for _, q in near) < y1 - grid
            or abs(area(ring)) * 0.8 > sum(abs(area(c)) for c, _ in near)):
        return False
    rings = [c for c, _ in near]
    seen = False
    for x, y in _tiles(ring, rings, grid):
        left = inside(ring, x, y)
        if not _blocks(left):
            continue
        seen = True
        for c in rings:
            left &= ~inside(c, x, y)
            if not _blocks(left):
                break
        else:
            return False
    return seen                         # not once: too thin for this grid to say


def _tiles(ring: list[_XY], covers: list[list[_XY]], grid: float) -> Iterator[tuple]:
    """The samples over ``ring``'s box as ``(x, y)`` tiles that share a row with the next;
    first those where a point of its edge lies under no cover."""
    x0, y0, x1, y1 = _box(ring)
    nx, ny = (max(8, math.ceil(v / grid)) for v in (x1 - x0, y1 - y0))
    dx, dy = (x1 - x0) / nx, (y1 - y0) / ny
    order = [(i, k) for i in range(0, nx, _TILE) for k in range(0, ny, _TILE)]
    if len(order) > 1:
        a = np.asarray(ring, dtype=float)
        b = np.roll(a, -1, axis=0)
        n = np.ceil(np.hypot(*(b - a).T)).astype(int) + 1            # a point per mm
        pts = np.concatenate([p + (q - p) * ((np.arange(m) + 0.5) / m)[:, None]
                              for p, q, m in zip(a, b, n, strict=True)])
        bare = ~np.logical_or.reduce([inside(c, pts[:, 0], pts[:, 1]) for c in covers])
        first = {(min(int((x - x0) / dx), nx - 1) // _TILE * _TILE,
                  min(int((y - y0) / dy), ny - 1) // _TILE * _TILE) for x, y in pts[bare]}
        order.sort(key=lambda t: t not in first)
    for i, k in order:
        yield np.meshgrid(x0 + (np.arange(i, min(i + _TILE + 1, nx)) + 0.5) * dx,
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
    keep = [True] * len(items)
    for i in sorted(range(len(items)), key=lambda k: abs(area(items[k].ring))):
        p = items[i]
        over = [q.ring for q in above if q.priority > p.priority and _spans(q, p)]
        over += [q.ring for k, q in enumerate(items)
                 if k != i and keep[k] and q.priority >= p.priority and _spans(q, p)]
        keep[i] = not covered(p.ring, over)
    return keep


def slivers(p: Prim, others: list[Prim]) -> bool:
    """Of a primitive that is not :func:`needed`: is there a strip that ``others`` leave
    bare after all? The mesh may still have a cell in it. Where ``p`` is copper that is a
    hair less copper; where it is a clearance, copper that runs up to the pad."""
    return not covered(p.ring, [q.ring for q in others
                                if q.priority >= p.priority and _spans(q, p)], FINE_MM)


def _spans(q: Prim, p: Prim) -> bool:
    return q.z_low <= p.z_low + _EPS and q.z_high >= p.z_high - _EPS
