"""#1267: the mounting holes of a spec, given as parts, go to the corners of the board.

No net pulls a hole anywhere, so the search left it wherever there was room, often in the middle of
the circuit. A hole nobody said anything about stands in a corner from the start instead, and the
search places the others round it (:class:`.solve.Annealer`)."""

from __future__ import annotations

import math

#: Rows and columns of the corners in the order they are filled; two holes stand across.
_TOP_LEFT, _TOP_RIGHT, _BOTTOM_LEFT, _BOTTOM_RIGHT = (0, 0), (1, 0), (0, 1), (1, 1)
#: The middle of a hole is a multiple of this from both edges.
STEP_MM = 0.5
#: How far from its corner a hole still counts as in it: this part of the board's shorter side.
NEAR = 0.25


def is_mounting_hole(part) -> bool:
    """KiCad's ``MountingHole:MountingHole_3.2mm_M3_Pad``, and one of that name elsewhere."""
    return part.footprint.rpartition(":")[2].lower().startswith("mountinghole")


def to_corners(s, holes) -> set[int]:
    """Put each of ``holes`` in a corner of its own, clear of what is held and of each other, or as
    near to it as there is room; returns those for which there was a corner."""
    done: set[int] = set()
    left = sorted(holes, key=lambda i: (len(s.parts[i].ref), s.parts[i].ref))
    if len(left) == 2:
        corners = (_TOP_LEFT, _BOTTOM_RIGHT, _TOP_RIGHT, _BOTTOM_LEFT)
    else:
        corners = (_TOP_LEFT, _TOP_RIGHT, _BOTTOM_LEFT, _BOTTOM_RIGHT)
    for corner in corners:
        if not left:
            break
        others = {j for j in range(s.n) if j not in s.held and j not in done}
        if _put(s, left[0], corner, others):
            done.add(left.pop(0))
    return done


def _put(s, i, corner, others) -> bool:
    """``others`` have no place yet, so they are not in the way."""
    x0, y0, x1, y1 = s.problem.rect
    before = (*s.at[i].tolist(), s.rot[i])
    box = s._turn(i, 0.0)[1].tolist()
    room = max(s.problem.edge_clearance, 0.25)
    right, bottom = corner
    x = x1 - _step(room + box[2]) if right else x0 + _step(room - box[0])
    y = y1 - _step(room + box[3]) if bottom else y0 + _step(room - box[1])
    s.try_move({i: (x, y, 0.0)})
    met = s.meet[i] & (s._depths(i) > 1e-6)
    if s._off(i) <= 0.03 and not any(met[j] for j in range(s.n) if j not in others):
        return True
    for at in s.gaps(i, 1, but=others):
        if math.dist(at[:2], (x, y)) <= NEAR * min(x1 - x0, y1 - y0):
            s.try_move({i: at})
            return True
    s.try_move({i: before})
    return False


def _step(mm: float) -> float:
    return math.ceil(round(mm / STEP_MM, 6)) * STEP_MM
