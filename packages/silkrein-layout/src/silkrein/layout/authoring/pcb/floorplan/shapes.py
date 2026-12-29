"""What a part takes of each side of the board, as a few rectangles.

A courtyard is often no rectangle: a radial capacitor's is round, a QFP's has its corners cut. And
on the other side of the board a part with leads takes the room of its leads, not of its body.
Taken as one box each, 17 of 24 boards people built were impossible (``experiments/floorplan_162``).
"""

from __future__ import annotations

import math
from itertools import pairwise

from ..footprint_geom import _rotate2

Rect = tuple[float, float, float, float]
#: Slices a curved courtyard is cut into.
SLICES = 6
#: A shape that saves less than this of its box is the box.
WORTH = 0.08
#: Leads are one block while the block is no more than this much larger than they are.
LOOSE = 1.6
MOST_LEADS = 24


def _corners(r: Rect):
    return (r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])


def around(points) -> Rect:
    xs, ys = zip(*points, strict=True)
    return min(xs), min(ys), max(xs), max(ys)


def turned(r: Rect, turn: float) -> Rect:
    """The box of a rectangle turned round the origin of its part."""
    return tuple(round(v, 4) for v in around([_rotate2(*p, turn) for p in _corners(r)]))


def area(r: Rect) -> float:
    return max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])


def covered(rects) -> float:
    """The area the rectangles take together, what lies in several counted once."""
    total = 0.0
    for a, b in pairwise(sorted({x for r in rects for x in (r[0], r[2])})):
        top = -math.inf
        for _, y0, _, y1 in sorted(
            (r for r in rects if r[0] <= a and r[2] >= b), key=lambda r: r[1]
        ):
            total += (b - a) * max(0.0, y1 - max(y0, top))
            top = max(top, y1)
    return total


def joined(a: Rect, b: Rect) -> Rect:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def cover(polygons) -> list[Rect]:
    """A few rectangles that hold all of ``polygons`` (convex, in one frame) and little else."""
    box = around([p for poly in polygons for p in poly])
    best = min((_slabs(polygons, box, k) for k in (0, 1)), key=lambda rs: sum(map(area, rs)))
    return best if sum(map(area, best)) < (1 - WORTH) * area(box) else [box]


def _slabs(polygons, box, k) -> list[Rect]:
    """``polygons`` cut across axis ``k``, each slice as wide as they are anywhere in it."""
    lo, hi = box[k], box[k + 2]
    cuts = sorted({round(p[k], 3) for poly in polygons for p in poly})
    if len(cuts) > SLICES + 1:
        cuts = [lo + (hi - lo) * n / SLICES for n in range(SLICES + 1)]
    cuts[0], cuts[-1] = lo, hi
    out: list[Rect] = []
    for a, b in pairwise(cuts):
        # a hair inside the slice: what only touches it belongs to the next one
        spans = [s for poly in polygons for s in _span(poly, k, a + 1e-4, b - 1e-4)]
        if not spans:
            continue
        c, d = min(spans), max(spans)
        new = (c, a, d, b) if k else (a, c, b, d)
        whole = joined(out[-1], new) if out else new
        if out and area(whole) <= 1.001 * (area(out[-1]) + area(new)):
            out[-1] = whole
        else:
            out.append(new)
    return out


def _span(poly, k, a, b) -> list[float]:
    """Where, across axis ``k``, the polygon has points between ``a`` and ``b``."""
    out = []
    for p, q in zip(poly, [*poly[1:], poly[0]], strict=True):
        if max(p[k], q[k]) < a or min(p[k], q[k]) > b:
            continue
        for at in (a, b, p[k], q[k]):
            if a <= at <= b and min(p[k], q[k]) <= at <= max(p[k], q[k]):
                if p[k] == q[k]:
                    out += [p[1 - k], q[1 - k]]
                else:
                    out.append(p[1 - k] + (q[1 - k] - p[1 - k]) * (at - p[k]) / (q[k] - p[k]))
    return out


def blocks(rects) -> list[Rect]:
    """The rectangles, those that belong together taken as one: a row of pins is one block, the
    two rows of a module are two."""
    out = sorted(rects)
    while len(out) > 1:
        cost, i, j = min(
            (area(joined(a, b)) / max(area(a) + area(b), 1e-9), i, j)
            for i, a in enumerate(out)
            for j, b in enumerate(out[i + 1 :], i + 1)
        )
        if cost > LOOSE and len(out) <= MOST_LEADS:
            break
        one = joined(out[i], out[j])
        out = sorted([r for n, r in enumerate(out) if n not in (i, j)] + [one])
    return out
