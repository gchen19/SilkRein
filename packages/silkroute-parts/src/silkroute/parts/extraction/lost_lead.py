"""Where a lead is missing from a pad list, by the way the pads lie (#573).

A pin count, a package name and a pad number are read, and any of them can agree with a
list that lost a lead: a thermal pad that nobody numbered fills the gap. The other
leads do not agree. Opposite sides of a package hold the same places, so an empty place
opposite a lead, where the numbers leave room for one, is a lead that was not read, or
one the package does not have.
"""
from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from functools import lru_cache
from itertools import combinations

from silkroute.parts.extraction.models import Pad

#: Below this part of the leads with a lead opposite, a package has no two like sides.
_MIN_OPPOSED = 0.5
#: How far a lead may lie from its place, as a part of the distance between leads.
_PLACE_TOL = 0.4

Point = tuple[float, float]


def _numbered(leads: Sequence[Pad]) -> dict[int, Point]:
    """``{number: place}``; empty when a lead has no number, or two have the same."""
    out = {int(p.number): (p.position_mm[0], p.position_mm[1]) for p in leads
           if p.number.strip().isdigit()}
    return out if len(out) == len(leads) else {}


def _free(at: dict[int, Point], centre: Point, flip: Point, tol: float) -> list[Point]:
    """The places a package turned or mirrored onto itself would fill and that no lead
    has. ``flip`` is (-1, -1) for a half turn, (1, -1) and (-1, 1) for the mirrors."""
    (cx, cy), (fx, fy) = centre, flip
    places = [(cx + fx * (x - cx), cy + fy * (y - cy)) for x, y in at.values()]
    return [q for q in places if all(math.dist(q, p) > tol for p in at.values())]


def _around(at: dict[int, Point], centre: Point, place: Point) -> tuple[int, int]:
    """The numbers of the leads on both sides of ``place``, the lower one first."""
    def angle(p: Point) -> float:
        return math.atan2(centre[1] - p[1], p[0] - centre[0])

    here, turn = angle(place), 2 * math.pi
    ahead = min(at, key=lambda n: (angle(at[n]) - here) % turn)
    behind = min(at, key=lambda n: (here - angle(at[n])) % turn)
    return min(ahead, behind), max(ahead, behind)


def _left_out(at: dict[int, Point], low: int, high: int, places: int) -> set[int]:
    """The numbers of ``places`` leads between ``low`` and ``high``; empty when the
    numbers leave no room for one."""
    first, last = min(at), max(at)
    if (low, high) == (first, last):        # where the last lead and the first one meet
        return set(range(1, first)) or set(range(last + 1, last + 1 + places))
    between = set(range(low + 1, high))
    return set() if between & at.keys() else between


def leaves_a_gap(leads: Sequence[Pad], number: int) -> bool:
    """Whether the leads before and after ``number`` stand in one row with one place free
    between them. The middle lead of a side needs this: it may have none opposite."""
    at = _numbered(leads)
    near = [at.get(number + i) for i in (-1, 1)]
    if None in near:
        return False
    before, after = near
    step = math.dist(before, after)
    pitches = [math.dist(at[n], at[n + 1]) for n in at if n + 1 in at]
    return (min(abs(before[i] - after[i]) for i in (0, 1)) < 0.1 * step
            and abs(step - 2 * min(pitches, default=0)) < 0.1 * step)


def empty_places(leads: Sequence[Pad]) -> set[int] | None:
    """The numbers of leads that are missing from ``leads``, by symmetry alone; empty
    for a package with every place taken, None when the pads do not say: one row, or no
    two like sides."""
    gone = _empty(tuple(_numbered(leads).items()))
    return None if gone is None else set(gone)


@lru_cache(maxsize=64)          # asked several times for every part
def _empty(places: tuple[tuple[int, Point], ...]) -> frozenset[int] | None:
    at = dict(places)
    if len(at) < 3:
        return None
    tol = _PLACE_TOL * min(math.dist(a, b) for a, b in combinations(at.values(), 2))
    xs, ys = zip(*at.values(), strict=True)
    if min(max(xs) - min(xs), max(ys) - min(ys)) <= tol:
        return None
    middle = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2)

    # Pads are measured from the body's centre. Without the only lead of a side, the
    # middle of the others is off it.
    def best(flip: Point) -> tuple[list[Point], Point]:
        return min(((_free(at, c, flip, tol), c) for c in (middle, (0.0, 0.0))),
                   key=lambda found: len(found[0]))

    free, centre = best((-1, -1))
    # A few packages are only their own mirror image. A lost lead that lies on the
    # mirror line would go unseen there, so one place less is no reason to take it.
    for flip in ((1, -1), (-1, 1)):
        mirrored = best(flip)
        if len(mirrored[0]) + 2 <= len(free):
            free, centre = mirrored
    if len(free) > (1 - _MIN_OPPOSED) * len(at):
        return None
    gaps = Counter(_around(at, centre, q) for q in free)
    return frozenset().union(*(_left_out(at, *gap, places) for gap, places in gaps.items()))


__all__ = ["empty_places", "leaves_a_gap"]
