"""#1169: a regulator and the parts its layout recipe holds to it go on the board as one body.

:func:`.placer_rel_anchor._apply_relative_anchors` seats a recipe's parts round their IC, and
the output capacitors go beyond the inductor. Neither looks at the outline, and both freeze
what they seat, so nothing later moves it: with the IC packed near an edge, the inductor and
the capacitors beyond it stayed off the board, on a board with room to spare.

* :func:`clear_of_ic` steps a frozen part that lies in its IC straight out of it, before the
  row of output capacitors is laid from the inductor.
* :func:`fit_groups` moves the IC and all that was seated round it by the smallest shift that
  puts the frozen parts inside the outline and clear of the connectors and of the parts the
  user locked. No part moves against another of the group.

A group that is on the board and clear of those already does not move, and neither does one
whose IC the user placed. Both run only when the first placement of a build with the recipe
was not legal (:mod:`.recipe_fallback`).

Only frozen parts are kept clear at first: the legalizer moves the rest. It has no place for a
large one on a connector, so a further try (``fit_seated_parts``, #1261) keeps every seated part
clear, but for the gap an unfrozen one has to its chip.
"""
from __future__ import annotations

import math

from . import footprint_geom as geom
from .keepout_field import TOL_MM, box_depth, depth_in, side_of
from .placer_constraints import _part_rect
from .two_sides import side_map

#: Kept to what a part or a group is moved clear of, so that rounding in the file leaves them apart.
_CLEAR_MM = 0.01
_EPS = 1e-9


def _rects(refs, by_ref, positions, rotations) -> dict[str, tuple]:
    return {r: _part_rect(by_ref[r], positions[r], rotations.get(r, by_ref[r].rotation_deg))
            for r in refs if r in positions and r in by_ref}


def clear_of_ic(rel, frozen, by_ref, positions, rotations) -> None:
    """Step each part of ``frozen`` that lies in its IC straight out over the nearest side.
    Changes ``positions``."""
    sides = side_map([by_ref[r] for r in positions if r in by_ref])
    for a in rel:
        if a.ref not in frozen or a.ref not in positions or a.ic_ref not in positions:
            continue
        if sides is not None and sides.apart(a.ref, a.ic_ref):
            continue
        box = _rects((a.ref, a.ic_ref), by_ref, positions, rotations)
        part, ic = box[a.ref], box[a.ic_ref]
        if box_depth(part, ic) <= TOL_MM:
            continue
        ways = ((ic[0] - part[2] - _CLEAR_MM, 0.0), (ic[2] - part[0] + _CLEAR_MM, 0.0),
                (0.0, ic[1] - part[3] - _CLEAR_MM), (0.0, ic[3] - part[1] + _CLEAR_MM))
        dx, dy = min(ways, key=lambda w: abs(w[0]) + abs(w[1]))
        x, y = positions[a.ref]
        positions[a.ref] = (x + dx, y + dy)


def fit_groups(p, rel, frozen, seated, positions, rotations) -> dict[str, list[float]]:
    """Move each recipe group that is off the board, or on a part that stays, back as one body.

    ``p`` is the cascade's pass. ``rel`` are its relative anchors, ``frozen`` the parts nothing
    later moves and ``seated`` those put beside an anchor or its companion. Changes
    ``positions``; returns ``{ic: [dx, dy]}``, how far each group moved."""
    ics = [r for r in dict.fromkeys(a.ic_ref for a in rel)
           if r in frozen and r in positions and r not in p.anchored]
    if not ics:
        return {}
    bodies = _bodies(rel, ics, (frozen | seated) - p.anchored, p.by_ref, positions, rotations)
    stay = {*p.locked_refs, *(c.ref for c in p.connectors)} & positions.keys()
    room = _Room(p, positions, rotations, loose=seated - frozen)
    moves = {}
    for ic in ics:
        moves[ic] = [0.0, 0.0]
        body = bodies[ic]
        held = body if p.cfg.fit_seated_parts else [r for r in body if r in frozen]
        others = stay.union(*(set(b) & frozen for i, b in bodies.items() if i != ic)) - set(body)
        if not room.misplaced(held, others):
            continue
        shift = room.shift(held, others)
        if shift is None:
            continue
        for r in body:
            positions[r] = (positions[r][0] + shift[0], positions[r][1] + shift[1])
        moves[ic] = [round(v, 3) for v in shift]
    return moves


def _bodies(rel, ics, members, by_ref, positions, rotations) -> dict[str, list[str]]:
    """``{ic: [refs]}``: the IC, its companions, and of the other ``members`` (output
    capacitors, a feedback divider, …) those that were seated nearest to its group."""
    own = {a.ref: a.ic_ref for a in rel if a.ic_ref in ics and a.ref in members}
    own.update((ic, ic) for ic in ics)
    box = _rects({*own, *members}, by_ref, positions, rotations)
    core = sorted(own.keys() & box.keys())
    for r in box.keys() - own.keys():
        own[r] = own[min(core, key=lambda o: (geom.rect_gap(box[r], box[o]), o))]
    return {ic: sorted(r for r, i in own.items() if i == ic) for ic in ics}


class _Room:
    """Where on the board a group of parts can stand."""

    def __init__(self, p, positions, rotations, loose=frozenset()):
        # a part nothing froze may still be pushed up to its chip (``fit_seated_parts``)
        self.loose, self.play = loose, p.cfg.rel_anchor_gap_mm
        self.by_ref, self.positions, self.rotations = p.by_ref, positions, rotations
        self.outline, self.keep = p.expl, None
        if p.expl is not None:              # the legalizer's keep-in box
            x0, y0, x1, y1 = p.expl
            inset = p.cfg.edge_anchor_inset_mm
            self.keep = (x0 + inset, y0 + inset, x1 - inset, y1 - inset)
        self.walls = p.keepouts.fixed if p.keepouts else ()
        self.sides = side_map([p.by_ref[r] for r in positions if r in p.by_ref])

    def _boxes(self, refs) -> dict[str, tuple]:
        boxes = _rects(refs, self.by_ref, self.positions, self.rotations)
        for r in self.loose & boxes.keys():
            x0, y0, x1, y1 = boxes[r]
            by = min(self.play, (x1 - x0) / 4, (y1 - y0) / 4)
            boxes[r] = (x0 + by, y0 + by, x1 - by, y1 - by)
        return boxes

    def _pairs(self, refs, others) -> list[tuple]:
        """The boxes of every two parts that may not overlap."""
        mine, theirs = self._boxes(refs), self._boxes(others)
        return [(a, b) for r, a in mine.items() for o, b in theirs.items()
                if self.sides is None or not self.sides.apart(r, o)]

    def misplaced(self, refs, others) -> bool:
        """Is one of ``refs`` over the edge of the board or on one of ``others``?"""
        o = self.outline
        over = o is not None and any(
            b[0] < o[0] - TOL_MM or b[1] < o[1] - TOL_MM
            or b[2] > o[2] + TOL_MM or b[3] > o[3] + TOL_MM for b in self._boxes(refs).values())
        return over or any(box_depth(a, b) > TOL_MM for a, b in self._pairs(refs, others))

    def shift(self, refs, others) -> tuple[float, float] | None:
        """The smallest move of ``refs`` as one body to where they are inside the board's
        keep-in box and clear of ``others``, of holes and of rule areas; ``None`` when there
        is none. The nearest such place touches what is in the way, or lies level with where
        the body is, so only those offsets are tried."""
        boxes = self._boxes(refs)
        low, high = [-math.inf] * 2, [math.inf] * 2
        for b in boxes.values() if self.keep is not None else ():
            for k in (0, 1):
                low[k] = max(low[k], self.keep[k] - b[k])
                high[k] = min(high[k], self.keep[k + 2] - b[k + 2])
        if low[0] > high[0] + _EPS or low[1] > high[1] + _EPS:
            return None
        walls = [(r, b, ob) for r, b in boxes.items() for ob in self.walls
                 if side_of(self.by_ref[r]) in ob.sides]
        taken = [(b[0] - a[2] - _CLEAR_MM, b[1] - a[3] - _CLEAR_MM,
                  b[2] - a[0] + _CLEAR_MM, b[3] - a[1] + _CLEAR_MM)
                 for a, b in self._pairs(refs, others)]
        edges = taken + [(ob.box[0] - b[2], ob.box[1] - b[3], ob.box[2] - b[0], ob.box[3] - b[1])
                         for _r, b, ob in walls]

        def tries(k: int) -> list[float]:
            all_of = {0.0, low[k], high[k], *(e[k] for e in edges), *(e[k + 2] for e in edges)}
            return sorted(v for v in all_of
                          if math.isfinite(v) and low[k] - _EPS <= v <= high[k] + _EPS)

        def free(dx: float, dy: float) -> bool:
            return not (any(t[0] + _EPS < dx < t[2] - _EPS and t[1] + _EPS < dy < t[3] - _EPS
                            for t in taken)
                        or any(depth_in((b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy), ob) > 0.0
                               for _r, b, ob in walls))

        ys = tries(1)
        spots = sorted((math.hypot(dx, dy), dx, dy) for dx in tries(0) for dy in ys)
        return next(((dx, dy) for _far, dx, dy in spots if free(dx, dy)), None)
