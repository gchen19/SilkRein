"""Line up the small parts: a last pass over a finished floorplan.

The search leaves two resistors side by side half a millimetre out of line, because half a
millimetre costs it nothing. People line them up. A part moves here only when that is all but free:
it stays legal, breaks no rule and no distance limit, and the floorplan's cost hardly rises.
"""

from __future__ import annotations

import math

import numpy as np

from .brief import MET_MM

KINDS = ("R", "C", "L", "D", "FB", "LED")
#: Two parts are neighbours up to here, and in line when their middles share an x or a y.
NEAR_MM = 4.0
IN_LINE_MM = 0.02
#: How far a part goes to be in line, and what the floorplan's cost may rise for each one that is.
REACH_MM = 2.5
WORTH = 4.0
ROUNDS = 4


def line_up(s, free) -> int:
    """Move the small parts among ``free`` into line with their neighbours, one at a time, for as
    long as more of them are; returns how many are in line that were not."""
    small = np.array(
        [i for i, p in enumerate(s.parts) if p.prefix in KINDS and len(p.numbers) == 2], int
    )
    if len(small) < 2:
        return 0
    first = sum(_in_line(s, small))
    for _ in range(ROUNDS):
        before = sum(_in_line(s, small))
        for k, i in enumerate(small.tolist()):
            if i in free and not _in_line(s, small)[k]:
                _move(s, small, k)
        if sum(_in_line(s, small)) == before:
            break
    return sum(_in_line(s, small)) - first


def _middles(s, small):
    return np.array([s.pads[s.pad0[i] : s.pad0[i + 1]].mean(0) for i in small])


def _in_line(s, small) -> list[bool]:
    at, side = _middles(s, small), np.array([s.parts[i].side for i in small])
    d = np.abs(at[:, None] - at[None])
    near = (np.hypot(d[..., 0], d[..., 1]) < NEAR_MM) & (side[:, None] == side[None])
    np.fill_diagonal(near, False)
    return (near & (d.min(2) < IN_LINE_MM)).any(1).tolist()


def _move(s, small, k) -> None:
    """The cheapest place in line with a neighbour for the part ``small[k]``, if one is worth it."""
    i = int(small[k])
    now, at = sum(_in_line(s, small)), _middles(s, small)
    x, y = s.at[i].tolist()
    old, best, pose = _faults(s, i), math.inf, None
    for turn in (s.rot[i], (s.rot[i] + 90) % 360):
        middle = s._turn(i, turn)[0].mean(0)
        spots = {(round(x, 2), round(float(q[1] - middle[1]), 2)) for q in _others(s, small, k, at)}
        spots |= {
            (round(float(q[0] - middle[0]), 2), round(y, 2)) for q in _others(s, small, k, at)
        }
        for spot in sorted(spots):
            if math.dist(spot, (x, y)) > REACH_MM:
                continue
            delta, token = s.try_move({i: (*spot, turn)}, min(best, WORTH * 2))
            if not token:
                continue
            gain = sum(_in_line(s, small)) - now
            if gain > 0 and delta <= WORTH * gain and delta < best and _faults(s, i) <= old:
                best, pose = delta, (*spot, turn)
            s.undo(token)
    if pose:
        s.try_move({i: pose})


def _others(s, small, k, at):
    side = s.parts[small[k]].side
    return [
        q
        for n, q in enumerate(at)
        if n != k and s.parts[small[n]].side == side and math.dist(q, at[k]) < NEAR_MM + REACH_MM
    ]


def _faults(s, i) -> set:
    """All that is wrong with part ``i``: whom it overlaps, the rules it breaks, the distance
    limits it exceeds. A move may take some away and bring none."""
    out: set = {("over", j) for j in np.flatnonzero(s.meet[i] & (s._depths(i) > 1e-6)).tolist()}
    if s._off(i) > 0.03:
        out.add("off the board")
    out |= {("rule", k) for k in s.rules_of[i] if s.rules[k][2]() > MET_MM}
    for k in map(int, s.links_of[i]):
        limit = s.links[k].limit_mm
        if limit and math.dist(s.pads[s.la[k]], s.pads[s.lb[k]]) > limit:
            out.add(("limit", k))
    return out
