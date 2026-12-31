"""#1170: which connectors the left edge has no room for.

A connector whose spec names no edge goes to the left one by default. Read as a wish of the
user it made the brief ask for more of that edge than there is, and the board was refused for
an edge nobody had named."""

from __future__ import annotations

from .brief import corners, corners_at
from .problem import length_along

#: Two parts this much in each other's length still stand side by side.
_EPS = 1e-6


def without_room(problem, edges, loose, fixed, keepouts) -> list[str]:
    """The parts of ``loose``, on the left edge in ``edges`` by default, that do not fit there
    beside the parts told that edge, the mounting holes, the keepouts and the ``fixed`` parts."""
    x0, y0, _, y1 = problem.rect
    taken = [
        *problem.keepouts,
        *problem.cutouts,
        *([(x + x0, y + y0) for x, y in corners(row["rect_mm"])] for row in keepouts),
        *(_standing(problem.by_ref[r], f, x0, y0) for r, f in fixed.items()),
    ]
    left = [r for r, e in edges.items() if e == "left"]
    told = [r for r in left if r not in loose]
    free, out = y0, []
    for ref in [*told, *(r for r in left if r in loose)]:
        part = problem.by_ref[ref]
        long = length_along(part, "left")
        w, h = part.box[2] - part.box[0], part.box[3] - part.box[1]
        deep = w + h - long
        # what is in the way of a part this deep, from the top down
        walls = sorted(
            (min(y for _, y in shape), max(y for _, y in shape))
            for shape in taken
            if min(x for x, _ in shape) < x0 + deep - _EPS
        )
        at = free
        for low, high in walls:
            if low < at + long - _EPS and high > at + _EPS:
                at = high
        if at + long <= y1 + _EPS:
            free = at + long
        elif ref in loose:
            out.append(ref)
    return out


def _standing(part, f, x0, y0):
    at = (f["at_mm"][0] + x0, f["at_mm"][1] + y0)
    return corners_at(part, at, f.get("rotation_deg", part.rot))
