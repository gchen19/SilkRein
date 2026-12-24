"""Cut a copper outline at the edge of a cropped region (#681).

Sutherland-Hodgman gives back ONE ring whatever the shape. Where the crop line cuts a
slot or a hole of the ring - a pour's clearance round a foreign track - that ring runs
along the line to the other side and back, a strip of no width. The engine counts a point
on an outline as inside it, so the strip was copper, and it joined the pour to the track
that ends on the same line. Here each stretch of copper on the line closes its own piece.
"""
from __future__ import annotations

import math

_XY = tuple[float, float]
#: A piece smaller than this is a touch of the line, not copper, mm².
_NO_AREA_MM2 = 1e-9
#: Half the smallest gap a mesh keeps apart by default (0.1 mm).
_THIN_MM = 0.05


def ring_area_mm2(ring: list[_XY]) -> float:
    """Unsigned shoelace area."""
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(
        ring, [*ring[1:], *ring[:1]], strict=True))) / 2.0


def is_a_sliver(ring: list[_XY]) -> bool:
    """Is a piece thinner than any mesh cell? A crop line that shaves a pour leaves such
    pieces, and the engine reports each as copper gone missing."""
    around = sum(math.dist(a, b) for a, b in zip(ring, [*ring[1:], *ring[:1]], strict=True))
    return ring_area_mm2(ring) < _THIN_MM * around / 2.0


def _cut(ring: list[_XY], axis: int, at: float, sign: int) -> list[list[_XY]]:
    """The pieces of ``ring`` where ``sign * coordinate[axis] > sign * at``: what a line a
    hair further in would leave. So copper that only touches the line is gone."""
    side = [sign * (p[axis] - at) for p in ring]
    if not any(d > 0 for d in side):
        return []
    if not any(d < 0 for d in side):
        return [ring]

    out: list[_XY] = []
    along: dict[int, tuple[float, float]] = {}

    def cross(i: int, k: int) -> int:
        """The edge from ``i``, inside, to ``k``: where it meets the line, and to which
        side it runs from there, which orders the edges that meet it in one point."""
        a, b = ring[i], ring[k]
        slope = (a[1 - axis] - b[1 - axis]) / (side[i] - side[k])
        other = a[1 - axis] - slope * side[i] if side[k] else b[1 - axis]
        along[len(out)] = (other, slope)
        out.append((at, other) if axis == 0 else (other, at))
        return len(out) - 1

    enters, leaves = [], []             # where in ``out`` the ring comes back, and goes
    for i in range(len(ring)):
        k = (i + 1) % len(ring)
        if side[i] > 0:
            out.append(ring[i])
            if side[k] <= 0:
                leaves.append(cross(i, k))
        elif side[k] > 0:
            enters.append(cross(k, i))

    # Copper lies on the line between a place where the ring leaves and the one where it
    # comes back, and these stretches do not overlap. So in order along the line the n-th
    # leaves and the n-th comes back belong together, also where two stretches touch.
    back_at = dict(zip(sorted(leaves, key=along.get), sorted(enters, key=along.get),
                       strict=True))
    if len(leaves) == 1:
        return [out]
    # the run of ``out`` that starts at each way in, to the next way out
    runs = {}
    for i in enters:
        n = next(k for k in range(len(out)) if (i + k) % len(out) in back_at)
        runs[i] = [(i + k) % len(out) for k in range(n + 1)]
    pieces = []
    while runs:
        first = here = next(iter(runs))
        piece: list[_XY] = []
        while True:
            run = runs.pop(here)
            piece += [out[i] for i in run]
            here = back_at[run[-1]]
            if here == first:
                break
        pieces.append(piece)
    return [p for p in pieces if ring_area_mm2(p) > _NO_AREA_MM2]


def holds(ring: list[_XY], x: float, y: float) -> bool:
    """Is the point in ``ring`` or on it? A crop ends a track, or keeps a via, right on the
    edge of the pour it cuts (#681), where the even-odd rule alone says inside on two sides
    and outside on the other two."""
    inside = False
    for (x0, y0), (x1, y1) in zip(ring, [*ring[1:], *ring[:1]], strict=True):
        dx, dy = x1 - x0, y1 - y0
        t = ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy) if dx or dy else 0.0
        t = min(1.0, max(0.0, t))
        if math.hypot(x0 + t * dx - x, y0 + t * dy - y) < 1e-6:
            return True
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) / dy * dx:
            inside = not inside
    return inside


def clip_to_rect(ring: list[_XY], rect: tuple[float, float, float, float]) -> list[list[_XY]]:
    """The pieces of ``ring`` inside ``rect = (xmin, ymin, xmax, ymax)``, mm; none when it
    lies outside. A ring that no side of ``rect`` cuts twice stays one piece."""
    pieces = [list(ring)]
    for axis, at, sign in ((0, rect[0], 1), (0, rect[2], -1), (1, rect[1], 1), (1, rect[3], -1)):
        pieces = [q for p in pieces for q in _cut(p, axis, at, sign)]
    return pieces
