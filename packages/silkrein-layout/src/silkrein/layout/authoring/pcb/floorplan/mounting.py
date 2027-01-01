"""#1267: the mounting holes of a spec, given as parts, go to the corners of the board.

No net pulls a hole anywhere, so the search left it wherever there was room, often in the middle of
the circuit. A hole nobody said anything about stands in a corner from the start instead, and the
search places the others round it. :func:`.solve.solve` does without where that does not work out.
"""

from __future__ import annotations

import math

import numpy as np

#: ``(right, bottom)`` of each corner, in the order they are filled.
CORNERS = ((0, 0), (1, 0), (0, 1), (1, 1))
DIAGONALS = (((0, 0), (1, 1)), ((1, 0), (0, 1)))
#: The middle of a hole is a multiple of this from the edges.
STEP_MM = 0.5
#: How far from its corner a hole still counts as in it: this part of the board's shorter side.
NEAR = 0.25


def is_mounting_hole(part) -> bool:
    """KiCad's ``MountingHole:MountingHole_3.2mm_M3_Pad``, and one of that name elsewhere."""
    return part.footprint.rpartition(":")[2].lower().startswith("mountinghole")


def to_corners(s, holes) -> set[int]:
    """Put each of ``holes`` in a corner that has none yet, clear of what is held and of each
    other, or as near to it as there is room; returns those for which there was a corner."""
    holes = sorted(holes, key=lambda i: (len(s.parts[i].ref), s.parts[i].ref))
    there = [*s.problem.screws, *_asked_for(s)]
    taken = [c for c in CORNERS if any(_is_in(s, c, *hole) for hole in there)]
    if len(holes) == 2 and not taken:
        before = {i: (*s.at[i].tolist(), s.rot[i]) for i in holes}
        for pair in DIAGONALS:
            if len(done := _fill(s, holes, pair)) == 2:
                return done
            s.try_move(before)
    free = [c for c in CORNERS if c not in taken]
    # across from a hole that is there, before beside it
    free.sort(key=lambda c: (1 - c[0], 1 - c[1]) not in taken)
    return _fill(s, holes, free)


def _fill(s, holes, corners) -> set[int]:
    left, done = list(holes), set()
    for corner in corners:
        for i in left:
            # those that have no place yet are not in the way
            at = _place(s, i, corner, {j for j in range(s.n) if j not in s.held and j not in done})
            if at:
                s.try_move({i: at})
                left.remove(i)
                done.add(i)
                break
    return done


def _place(s, i, corner, others) -> tuple[float, float, float] | None:
    """The free place for hole ``i`` that is nearest to the corner. They are looked at from there,
    so that the same is in the way gives the same place in each corner."""
    x0, y0, x1, y1 = s.problem.rect
    box = s._turn(i, 0.0)[1].tolist()
    room = max(s.problem.edge_clearance, 0.25)
    right, bottom = corner
    x = x1 - _step(room + box[2]) if right else x0 + _step(room - box[0])
    y = y1 - _step(room + box[3]) if bottom else y0 + _step(room - box[1])
    reach = NEAR * min(x1 - x0, y1 - y0)
    steps = np.arange(0.0, reach + 1e-6, STEP_MM)
    dx, dy = (d.ravel() for d in np.meshgrid(steps, steps))
    far = np.hypot(dx, dy).round(3)
    order = np.lexsort((dx, far))
    order = order[far[order] <= reach]
    xs = (x + dx[order] * (-1 if right else 1)).round(2)
    ys = (y + dy[order] * (-1 if bottom else 1)).round(2)
    fits = np.flatnonzero(s.fits_at(i, 0.0, xs, ys, others))
    return (float(xs[fits[0]]), float(ys[fits[0]]), 0.0) if len(fits) else None


def _asked_for(s) -> list[tuple[float, float, float]]:
    """``(x, y, radius)`` of the holes whose place the brief has a word on: where they are held,
    or the middle of the region they have to be in."""
    x0, y0 = s.problem.rect[:2]
    region = {ref: r["rect_mm"] for r in s.brief.regions for ref in r["refs"]}
    out = []
    for i, part in enumerate(s.parts):
        if not is_mounting_hole(part):
            continue
        radius = max(part.box[2] - part.box[0], part.box[3] - part.box[1]) / 2
        if i in s.held:
            out.append((*s.at[i].tolist(), radius))
        elif part.ref in region:
            a, b, c, d = region[part.ref]
            out.append((x0 + (a + c) / 2, y0 + (b + d) / 2, radius))
    return out


def _is_in(s, corner, x, y, radius) -> bool:
    """No further from where a hole of that size stands in the corner than one is put."""
    x0, y0, x1, y1 = s.problem.rect
    short = min(x1 - x0, y1 - y0)
    off = max(x1 - x if corner[0] else x - x0, y1 - y if corner[1] else y - y0)
    return off < short / 2 and off <= NEAR * short + s.problem.edge_clearance + radius


def _step(mm: float) -> float:
    return math.ceil(round(mm / STEP_MM, 6)) * STEP_MM
