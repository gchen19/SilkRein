"""Cut a copper outline at the edge of a cropped region (#681).

Sutherland-Hodgman gives back ONE ring whatever the shape. Where the crop line cuts a
slot or a hole of the ring - a pour's clearance round a foreign track - that ring runs
along the line to the other side and back, a strip of no width. The engine counts a point
on an outline as inside it, so the strip was copper, and it joined the pour to the track
that ends on the same line. Here each stretch of copper on the line closes its own piece.
"""
from __future__ import annotations

_XY = tuple[float, float]
#: A piece smaller than this is a touch of the line, not copper, mm².
_NO_AREA_MM2 = 1e-9


def ring_area_mm2(ring: list[_XY]) -> float:
    """Unsigned shoelace area."""
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(
        ring, [*ring[1:], *ring[:1]], strict=True))) / 2.0


def _cut(ring: list[_XY], axis: int, at: float, sign: int) -> list[list[_XY]]:
    """The pieces of ``ring`` where ``sign * coordinate[axis] >= sign * at``."""
    def kept(p: _XY) -> bool:
        return sign * p[axis] >= sign * at

    def crossing(a: _XY, b: _XY) -> _XY:
        t = (at - a[axis]) / (b[axis] - a[axis])
        other = a[1 - axis] + t * (b[1 - axis] - a[1 - axis])
        return (at, other) if axis == 0 else (other, at)

    out: list[_XY] = []
    enters, leaves = [], []             # where in ``out`` the ring comes back, and goes
    for a, b in zip(ring, [*ring[1:], *ring[:1]], strict=True):
        if kept(a):
            out.append(a)
            if not kept(b):
                leaves.append(len(out))
                out.append(crossing(a, b))
        elif kept(b):
            enters.append(len(out))
            out.append(crossing(a, b))
    if len(leaves) < 2:
        return [out] if out else []

    def along(i: int) -> float:
        return out[i][1 - axis]

    # Copper lies on the line between a place where the ring leaves and the one where it
    # comes back, and these stretches do not overlap. So in order along the line the n-th
    # leaves and the n-th comes back belong together, also where two stretches touch.
    back_at = dict(zip(sorted(leaves, key=along), sorted(enters, key=along), strict=True))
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
        if ring_area_mm2(piece) > _NO_AREA_MM2:
            pieces.append(piece)
    return pieces


def clip_to_rect(ring: list[_XY], rect: tuple[float, float, float, float]) -> list[list[_XY]]:
    """The pieces of ``ring`` inside ``rect = (xmin, ymin, xmax, ymax)``, mm; none when it
    lies outside. A ring that no side of ``rect`` cuts twice stays one piece."""
    pieces = [list(ring)]
    for axis, at, sign in ((0, rect[0], 1), (0, rect[2], -1), (1, rect[1], 1), (1, rect[3], -1)):
        pieces = [q for p in pieces for q in _cut(p, axis, at, sign)]
    return pieces
