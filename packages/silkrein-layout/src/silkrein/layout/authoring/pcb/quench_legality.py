"""Which poses a part may take while the placement repair loop moves it (#908).

The rules are SilkRein's own (:mod:`placement_check`), asked of many candidate poses at
once:

* the courtyard stays inside the board outline and off its cutouts, and the pads and the
  courtyard keep the board's copper-to-edge distance;
* courtyards on one side do not overlap (touching is legal: the clearance is inside the
  box). A footprint may draw one on each side, and is then in the way on both. A drilled pad
  does not land in a courtyard on either side, unless that is where its own part's
  courtyard keeps it out already;
* no footprint or pad in a rule area that bars it, and no wired pad in one that bars
  tracks: the router could not join it without breaking the rule. What lies in one at the
  start, a courtyard or a single pad, is not held by it; the part's other pads are;
* pads keep the net classes' clearance to other parts' pads. A ``(clearance x)`` of a pad's
  own, or else of its footprint, goes in place of the classes', also where it is the
  smaller; of two the larger counts, and never less than the board's minimum;
* pads whose openings in the solder mask would else meet, or reach each other's copper, keep
  what the mask needs: both margins and its least web (:meth:`quench_clearance._Pads.mask`),
  and a pad's opening keeps off foreign tracks, vias and drawings;
* pads keep that clearance to the tracks, vias and drawings already on the board. Moving a
  part does not move copper, so a pad set down on another net's track is a short the router
  cannot remove;
* a hole keeps the board's hole rules, both ways round: a part's pads off the holes of
  other parts and vias, and its own holes off other copper and other holes.

What KiCad counts between a hole and copper or another hole, measured with kicad-cli
10.0.9: copper beside a plated hole of its own net is no error, beside an unplated hole it
always is; two round holes are too close whatever their nets, and a slot is not held to
that distance. An unplated hole without a copper ring is held to the hole rule alone by
KiCad; here pads keep their copper clearance to it as well, where that is more. An unplated
slot is milled, so copper keeps the board edge's distance from it.

All of it is asked of the real outlines, at the start as well as of each candidate: a pad's
copper at its angle (:mod:`quench_shapes`), the courtyard as drawn, the outline's slanted
sides. Boxes only say which pairs are worth that. So a board that is clean at the start gets
no pose that breaks a rule above; where an outline can only be known to hold the copper, it
is held against a candidate but excuses none.

Not looked at: zones (and so a pad with too few thermal spokes), dimensions, tables and
pictures on copper, a via's other shape on an inner layer, openings in the solder mask that
no pad makes, and the rules of a ``.kicad_dru`` file beyond its hole rules. What this misses
KiCad's DRC sees: :mod:`route_feedback_quench` grades each new placement before it is routed.

A board may start with a violation. A move may then leave a pair of parts, or a part and a
track, as bad as it is or better, never worse: no two pieces of copper that were apart may
touch, and there may be no more pads at fault nor a larger sum of what they lack, for each
rule by itself. A part that starts off the board may move only to a place that is less so.

A courtyard that covers half the board is a frame round the parts that lie in it at the
start: they may move about in it. Every other part stays out of it as out of any.

"Not worse than at the start", "less off the board" and the exemption of a courtyard that
covers half the board are adapted from KiCadRoutingTools
(``py_placer/placement/quench.py``, ``legality.py``), MIT License,
Copyright (c) 2026 drandyhaas — see THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

from collections.abc import Callable, Collection

import numpy as np

from .courtyard_outline import polygon_pieces
from .footprint_geom import _rotate2
from .placement_board import _KEEPOUT_ARC_ERR_MM, BoardKeepout, BoardPart
from .quench_board import Pose, RepairBoard
from .quench_clearance import _SHORT_TOL_MM, Clearance
from .quench_kernels import Box, _hull, _shift, box_gap, box_line_distance, inside
from .quench_shapes import Outlines, gaps, turn

_TOL_MM = 1e-3                 # placement_check's
# A courtyard this much of the board is a frame round the parts that lie in it at the start
# (a module's outline), and no body to them. To every other part it is one.
_FRAME_SHARE = 0.5
_STEP_SHARE = 0.004            # of its radius a circle strays from a 36-sided polygon
_OFF_THE_BOARD = 1000.0        # mm; outweighs any overhang


class Legality:
    """The rules above for one board. ``poses`` is the live placement and is shared with
    the caller, which changes it as parts move; the start is copied here."""

    def __init__(self, board: RepairBoard, poses: dict[str, Pose]):
        self.board, self.poses, self.start = board, poses, dict(poses)
        placed = board.placed
        if placed.outline is None:
            msg = "the board has no Edge.Cuts outline"
            raise ValueError(msg)
        self.outline: Box = placed.outline
        self.edge_mm = placed.edge_clearance_mm
        self._bits = {ly: 1 << i for i, ly in enumerate(
            dict.fromkeys(["F.Cu", "B.Cu", *placed.copper_layers]))}
        self.clearance = Clearance(board, poses, self._mask)
        self._number = {r: i for i, r in enumerate(placed.parts)}
        self._boxes: dict[tuple[str, float], tuple[Box, Box | None, Box | None]] = {}
        self._sides: dict[tuple[str, float], list[np.ndarray | None]] = {}
        # kept up to date by _follow, nan for what a part has not: one row per part, the box
        # round its courtyards and that of its drilled pads, and two rows per part, its
        # courtyard on the front and on the back
        n = len(placed.parts)
        self._whole, self._drilled = (np.full((n, 4), np.nan) for _ in "ab")
        self._yards = np.full((2 * n, 4), np.nan)
        self._put: dict[str, Pose] = {}
        # the drawn courtyards, for the pairs whose boxes overlap
        self._drawn, self._drawn_over = _courtyards(list(placed.parts.values()))
        self._drawn_now = self._drawn.corners.copy()
        self._follow()
        self._holed = ~np.isnan(self._drilled[:, 0])
        self._loose = np.array([self._pads_loose(r) for r in placed.parts]).reshape(n, 2)
        self._framed = self._find_frames()
        self.frames = {r for r, i in self._number.items() if self._framed[i].any()}
        self._areas, self._area_over, self._area_boxes = _rule_areas(placed.keepouts)
        self.walls = [np.array([(*a, *b) for a, b in zip(poly, poly[1:] + poly[:1], strict=True)])
                       for poly in (*([placed.outline_polygon] if placed.outline_polygon else []),
                                    *placed.cutouts)]

    # --- one part's shapes ---------------------------------------------------

    def _mask(self, layers) -> int:
        if "*.Cu" in layers:
            return -1
        outer = {"F.Cu", "B.Cu"} if "F&B.Cu" in layers else set()
        return sum(self._bits.get(ly, 0) for ly in {*layers, *outer})

    def part(self, ref: str) -> BoardPart:
        return self.board.placed.parts[ref]

    def _follow(self) -> None:
        """Takes over what has moved in :attr:`poses` since the last question."""
        for ref, pose in self.poses.items():
            if self._put.get(ref) == pose:
                continue
            i, at = self._number[ref], np.array([pose[0], pose[1]] * 2)
            yard, _pads, drilled = self._shape(ref, pose[2])
            self._whole[i] = at + yard
            for side, box in enumerate(self._side_yards(ref, pose[2])):
                self._yards[2 * i + side] = np.nan if box is None else at + box
            self._drilled[i] = np.nan if drilled is None else at + drilled
            self.clearance.put(ref, pose)
            own = self._drawn.part(slice(2 * i, 2 * i + 2))
            self._drawn_now[own] = turn(self._drawn.corners[own], pose[2]) + np.array(pose[:2])
            self._put[ref] = pose

    def yards(self) -> np.ndarray:
        """The box round each part's courtyard, in the order of the board's parts."""
        self._follow()
        return self._whole

    def _side_yards(self, ref: str, rot: float) -> list[np.ndarray | None]:
        """The boxes of the part's courtyards on the front and on the back, about its place."""
        if (ref, rot) not in self._sides:
            row = 2 * self._number[ref]
            rows = [slice(row, row + 1), slice(row + 1, row + 2)]
            self._sides[ref, rot] = [
                self._drawn.boxes(r, turn(self._drawn.corners[self._drawn.part(r)], rot))[0]
                if self._drawn.count[r.start] else None for r in rows]
        return self._sides[ref, rot]

    def _pads_loose(self, ref: str) -> list[bool]:
        """Per side: may a drilled pad of the part reach out of its own courtyard there? Then
        keeping the courtyards apart does not keep the pad out of another's."""
        drilled, row, out = self._shape(ref, 0.0)[2], 2 * self._number[ref], []
        for side, yard in enumerate(self._side_yards(ref, 0.0)):
            drawn = self._drawn.corners[self._drawn.part(slice(row + side, row + side + 1))]
            level = yard is not None and len(drawn) == 4 and np.minimum(
                abs(drawn - yard[:2]), abs(drawn - yard[2:])).max() < _TOL_MM
            out.append(drilled is not None and (not level or bool(
                _sticks_out(np.array([drilled]), yard[None])[0])))
        return out

    def _find_frames(self) -> np.ndarray:
        """``[a, b]``: is ``a`` a frame round ``b``, which lies in it at the start?"""
        area, n = max(1e-9, _area(self.outline)), len(self._number)
        out = np.zeros((n, n), bool)
        for ref, i in self._number.items():
            if _area(self.courtyard(ref)) < _FRAME_SHARE * area:
                continue
            for mine in (2 * i, 2 * i + 1):
                other = np.arange(mine % 2, 2 * n, 2)
                other = other[(box_gap(self._yards[mine:mine + 1], self._yards[other])[0] < 0)
                              & (other != mine)]
                if len(other):
                    gap = gaps(self._drawn, self._drawn_now, self._drawn, self._drawn_now,
                               (np.full(len(other), mine), other), np.arange(len(other)),
                               np.zeros((len(other), 2)))
                    over = self._drawn_over[mine] + self._drawn_over[other]
                    out[i, other[gap + over <= -_TOL_MM] // 2] = True
        return out

    def _shape(self, ref: str, rot: float) -> tuple[Box, Box | None, Box | None]:
        """``(courtyard, box of the pads, box of the drilled pads)`` about the part's place.
        The last is what a part shows to the other side of the board."""
        if (ref, rot) not in self._boxes:
            part = self.part(ref)
            x0, y0, x1, y1 = part.courtyard_local
            pts = [_rotate2(x, y, rot) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
            pads = self._pad_boxes(ref, rot)
            drilled = [b for p, b in zip(part.pads, pads, strict=True)
                       if p.through and p.hole_radius > 0]
            self._boxes[ref, rot] = (_hull([(*p, *p) for p in pts]),
                                     _hull(pads) if pads else None,
                                     _hull(drilled) if drilled else None)
        return self._boxes[ref, rot]

    def _pad_boxes(self, ref: str, rot: float) -> list[Box]:
        return [tuple(b) for b in self.clearance.pads.turned(ref, rot).boxes.tolist()]

    def local_courtyard(self, ref: str, rot: float) -> Box:
        return self._shape(ref, rot)[0]

    def courtyard(self, ref: str) -> Box:
        x, y, rot = self.poses[ref]
        b = self.local_courtyard(ref, rot)
        return (b[0] + x, b[1] + y, b[2] + x, b[3] + y)

    # --- the rules, each a mask over candidate positions at one rotation -------

    def legal(self, ref: str, xs, ys, rot: float, exclude: Collection[str] = ()) -> np.ndarray:
        """``True`` per candidate ``(xs[i], ys[i], rot)`` that breaks no rule. ``exclude``:
        parts taken off the board for this question."""
        self._follow()
        xs, ys = np.asarray(xs, float), np.asarray(ys, float)
        ok = np.zeros(len(xs), bool)
        for i in range(0, len(xs), 4096):       # bounds the size of the pairwise arrays
            idx = np.arange(i, min(i + 4096, len(xs)))
            for rule in (self._on_board, self._courtyards_clear, self._outside_rule_areas,
                         self._pads_clear, self._tracks_clear):
                if not len(idx):
                    break
                idx = idx[rule(ref, xs[idx], ys[idx], rot, exclude)]
            ok[idx] = True
        return ok

    def _outside(self, box: np.ndarray, keep: float) -> np.ndarray:
        """By how much each box ``(n, 4)`` misses ``keep`` mm of room to the board's edge and
        its cutouts, 0 when it has it; a box that crosses one is off the board."""
        x0, y0, x1, y1 = self.outline
        sides = (x0 + keep - box[:, 0], y0 + keep - box[:, 1],
                 box[:, 2] + keep - x1, box[:, 3] + keep - y1)
        out = sum(np.maximum(s - _TOL_MM, 0.0) for s in sides)
        if not self.walls:
            return out
        inner = box + np.array([_TOL_MM, _TOL_MM, -_TOL_MM, -_TOL_MM])
        for lines in self.walls:
            near = box_line_distance(inner, lines).min(axis=1)
            out += np.maximum(keep - near, 0.0) + np.where(near <= 0.0, _OFF_THE_BOARD, 0.0)
        placed = self.board.placed
        mid = np.stack([(box[:, 0] + box[:, 2]) / 2, (box[:, 1] + box[:, 3]) / 2], axis=1)
        off = np.zeros(len(box), bool)
        if placed.outline_polygon:
            off |= ~inside(mid, placed.outline_polygon)
        for cutout in placed.cutouts:
            off |= inside(mid, cutout)
        return out + np.where(off, _OFF_THE_BOARD, 0.0)

    def _overhang(self, ref: str, xs, ys, rot: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """``(off, near, tight)``: how far each pose is off the board, how much its pads lack
        of the distance to the board's edge, and how much its courtyard lacks of it."""
        yard = _shift(self.local_courtyard(ref, rot), xs, ys)
        hull = self._shape(ref, rot)[1]
        near = np.zeros(len(xs)) if hull is None else self._outside(
            _shift(hull, xs, ys), self.edge_mm)
        return self._outside(yard, 0.0), near, self._outside(yard, self.edge_mm)

    def _pads_near_edge(self, ref: str, pose: Pose) -> bool:
        """Is the copper itself too near a slanted or inner edge, or off the board? The box
        of the pads says so too early."""
        lines = np.concatenate(self.walls).reshape(-1, 2, 2)
        edge = Outlines([[([tuple(p) for p in ends], 0.0)] for ends in lines.tolist()])
        copper, rows = self.clearance.pads.copper, self.clearance.pads.rows[ref]
        turned, corners = self.clearance.pads.turned(ref, pose[2]), copper.corners.copy()
        middle = (turned.boxes[:, :2] + turned.boxes[:, 2:]) / 2 + np.array(pose[:2])
        if self._outside(np.tile(middle, 2), 0.0).any():
            return True
        corners[copper.part(rows)] = turned.corners
        pads, walls = np.meshgrid(np.arange(rows.start, rows.stop), np.arange(len(lines)))
        which = np.arange(pads.size)
        gap = gaps(copper, corners, edge, edge.corners, (pads.ravel(), walls.ravel()), which,
                   np.tile(np.array(pose[:2]), (pads.size, 1)))
        return bool(gap.min() < self.edge_mm - _TOL_MM)

    def _on_board(self, ref, xs, ys, rot, _exclude) -> np.ndarray:
        """A pad at the edge distance is legal, but leaves the track and the via that join
        it no way out along the edge. So a courtyard keeps that distance too, unless the part
        began nearer the edge (a connector does): it then gets no nearer. Nor do its pads: a
        courtyard over the edge is no error to KiCad, and does not pay for one."""
        off, near, tight = self._overhang(ref, xs, ys, rot)
        if not (off.any() or near.any() or tight.any()):
            return np.ones(len(xs), bool)
        x, y, r = pose = self.poses[ref]
        now_off, now_near, now_tight = (float(v[0]) for v in self._overhang(
            ref, np.array([x]), np.array([y]), r))
        broken = off + near
        ok = (((broken == 0) | (broken < now_off + now_near - _TOL_MM))
              & (near <= now_near + _TOL_MM) & (tight <= now_tight + _TOL_MM))
        if self.walls and now_near > 0 and not self._pads_near_edge(ref, pose):
            ok &= near == 0
        return ok

    def _overlaps(self, ref: str, xs, ys, rot: float,
                  exclude: Collection[str]) -> tuple[np.ndarray, list[tuple[int, int]]]:
        """How deep each candidate is in each courtyard it must stay out of, ``(n, pairs)``. A
        pair is the part with the holes, minus one for two courtyards, and the row of the
        courtyard: for two, of the other part's."""
        me, at = self._number[ref], np.stack([xs, ys] * 2, axis=1)
        there = np.ones(len(self._drilled), bool)
        there[[me, *(self._number[r] for r in exclude)]] = False
        round_me, in_me = self._framed[:, me], self._framed[me]
        body = there & ~round_me & ~in_me
        yards, through = self._side_yards(ref, rot), self._shape(ref, rot)[2]
        checks, pairs = [], []
        for side in (0, 1):
            here, drawn = yards[side], ~np.isnan(self._yards[side::2, 0])
            if here is not None:
                other = np.nonzero(body & drawn)[0]
                checks.append((at + here, self._yards[2 * other + side]))
                pairs += [(-1, 2 * int(i) + side) for i in other]
                # drilled pads that no courtyard of their own keeps out of mine
                other = np.nonzero(there & self._holed & ~in_me
                                   & (self._loose[:, side] | round_me))[0]
                checks.append((at + here, self._drilled[other]))
                pairs += [(int(i), 2 * me + side) for i in other]
            if through is not None:
                other = np.nonzero(there & drawn & ~round_me & (self._loose[me, side] | in_me))[0]
                checks.append((at + through, self._yards[2 * other + side]))
                pairs += [(me, 2 * int(i) + side) for i in other]
        deep = np.concatenate([np.zeros((len(xs), 0)), *(
            np.maximum(-box_gap(mine, theirs), 0.0) for mine, theirs in checks)], axis=1)
        mine = self._yards_at(ref, rot)
        for col in np.nonzero((deep >= _TOL_MM).any(axis=0))[0]:       # so do the boxes
            n = np.nonzero(deep[:, col] >= _TOL_MM)[0]
            (holed, yard), to = pairs[col], at[n, :2]
            if holed < 0:
                gap = gaps(self._drawn, mine, self._drawn, self._drawn_now,
                           (np.array([2 * me + yard % 2]), np.array([yard])),
                           np.zeros(len(n), int), to)
            else:
                yards = mine if yard // 2 == me else self._drawn_now
                gap = self._drilled_gap(ref, rot, to, holed, yards, yard)
            deep[n, col] = np.maximum(0.0, -gap)
        return deep, pairs

    def _drilled_gap(self, ref: str, rot: float, at: np.ndarray, holed: int, yards: np.ndarray,
                     yard: int) -> np.ndarray:
        """From the drilled pads of the part ``holed`` to the courtyard ``yard``, one of which is
        ``ref``'s at each of ``at``: the least distance at each place."""
        pads, now = self.clearance.pads, self.clearance.now
        rows, corners = np.nonzero((pads.owner == holed) & (pads.radius > 0))[0], now.corners
        if yard // 2 == self._number[ref]:
            apart = now.at[rows][None] - at[:, None]
        else:
            corners = self._corners_at(ref, rot)
            apart = np.repeat(at[:, None], len(rows), axis=1)
        gap = gaps(pads.copper, corners, self._drawn, yards, (rows, np.full(len(rows), yard)),
                   np.tile(np.arange(len(rows)), len(at)), apart.reshape(-1, 2))
        return gap.reshape(len(at), -1).min(axis=1)

    def _yards_at(self, ref: str, rot: float) -> np.ndarray:
        """The corners of all courtyards as they are, but ``ref``'s at ``rot`` about its place."""
        row, corners = 2 * self._number[ref], self._drawn_now.copy()
        own = self._drawn.part(slice(row, row + 2))
        corners[own] = turn(self._drawn.corners[own], rot)
        return corners

    def _corners_at(self, ref: str, rot: float) -> np.ndarray:
        """The corners of all pads about their parts' places, ``ref``'s turned to ``rot``."""
        pads, corners = self.clearance.pads, self.clearance.now.corners.copy()
        corners[pads.copper.part(pads.rows[ref])] = pads.turned(ref, rot).corners
        return corners

    def _surely(self, me: int, deep: float, pair: tuple[int, int]) -> bool:
        """Is the overlap ``deep`` of a :meth:`_overlaps` pair real where the parts are now? For a
        drilled pad that is its hole in the courtyard, which is what KiCad reports."""
        holed, yard = pair
        if holed < 0:
            return (deep - self._drawn_over[2 * me + yard % 2] - self._drawn_over[yard]
                    >= _TOL_MM)
        pads, now = self.clearance.pads, self.clearance.now
        rows = np.nonzero((pads.owner == holed) & (pads.radius > 0))[0]
        gap = gaps(pads.hole, now.hole_corners, self._drawn, self._drawn_now,
                   (rows, np.full(len(rows), yard)), np.arange(len(rows)), now.at[rows])
        return bool((gap - pads.radius[rows] <= -self._drawn_over[yard]).any())

    def _courtyards_clear(self, ref, xs, ys, rot, exclude) -> np.ndarray:
        deep, _pairs = self._overlaps(ref, xs, ys, rot, exclude)
        if (deep < _TOL_MM).all():
            return np.ones(len(xs), bool)
        x, y, r = self.poses[ref]
        now, pairs = self._overlaps(ref, np.array([x]), np.array([y]), r, exclude)
        excused = now[0] >= _TOL_MM
        for i in np.nonzero(excused & (deep >= _TOL_MM).any(axis=0))[0]:
            excused[i] = self._surely(self._number[ref], now[0, i], pairs[i])
        return ((deep < _TOL_MM) | ((deep <= now[0]) & excused)).all(axis=1)

    def _outside_rule_areas(self, ref, xs, ys, rot, _exclude) -> np.ndarray:
        """The drawn courtyards off each area that bars footprints on the part's side, and each
        pad off each that bars it. What lies in an area at the start is not held by it."""
        ok, part = np.ones(len(xs), bool), self.part(ref)
        first, start = self.clearance.pads.rows[ref].start, self.start[ref]
        row, at = 2 * self._number[ref], np.stack([xs, ys], axis=1)
        for i, area in enumerate(self.board.placed.keepouts):
            if area.owner == ref:
                continue
            on = self._mask(area.layers)
            barred = np.array([first + n for n, p in enumerate(part.pads)
                               if self._mask(("*.Cu",) if p.through else p.layers) & on
                               and ("pads" in area.bars or ("tracks" in area.bars and p.net))], int)
            if len(barred):
                pads = self.clearance.pads
                ok &= self._off_area(i, at, start, pads.copper, barred, pads.over[barred],
                                     lambda angle: self._corners_at(ref, angle), rot)
            if area.bars_footprints_on(part.side):
                # KiCad then asks it of the courtyard on each side the area is on
                yards = np.array([row + s for s in (0, 1)
                                  if on & (1 << s) and self._drawn.count[row + s]], int)
                ok &= self._off_area(i, at, start, self._drawn, yards, self._drawn_over[yards],
                                     lambda angle: self._yards_at(ref, angle), rot)
        return ok

    def _off_area(self, area: int, at: np.ndarray, start: Pose, things: Outlines, rows: np.ndarray,
                  over: np.ndarray, corners: Callable[[float], np.ndarray],
                  rot: float) -> np.ndarray:
        """Per place ``at`` and at the angle ``rot``: are the ``rows`` of ``things`` that ``area``
        does not hold at the start off it? ``corners`` gives those of the things at an angle."""
        def gap(place: np.ndarray, angle: float) -> np.ndarray:
            pairs = rows, np.full(len(rows), area)
            return gaps(things, corners(angle), self._areas, self._areas.corners, pairs,
                        np.tile(np.arange(len(rows)), len(place)),
                        np.repeat(place, len(rows), axis=0)).reshape(len(place), -1)
        x0, y0, x1, y1 = self._area_boxes[area]
        turned = corners(rot)
        reach = max(float(np.hypot(*turned[things.part(slice(r, r + 1))].T).max(initial=0.0)
                          + things.radius[things.first[r]:things.first[r + 1]].max(initial=0.0))
                    for r in rows)
        ok = np.ones(len(at), bool)
        near = np.nonzero((at[:, 0] > x0 - reach) & (at[:, 0] < x1 + reach)
                          & (at[:, 1] > y0 - reach) & (at[:, 1] < y1 + reach))[0]
        if len(near):
            now = gap(np.array([start[:2]]), start[2])[0]
            free = now + over + self._area_over[area] < -_SHORT_TOL_MM
            ok[near] = ((gap(at[near], rot) > -_SHORT_TOL_MM) | free).all(axis=1)
        return ok

    # --- copper and holes: quench_clearance --------------------------------------

    def _pads_clear(self, ref, xs, ys, rot, exclude) -> np.ndarray:
        return self.clearance.pads_clear(ref, xs, ys, rot, exclude)

    def _tracks_clear(self, ref, xs, ys, rot, _exclude) -> np.ndarray:
        return self.clearance.tracks_clear(ref, xs, ys, rot)

    def _start_shortfall(self, a: str, b: str) -> float:
        return self.clearance.start_shortfall(a, b)

    # --- two parts changing places --------------------------------------------

    def _same_shape(self, a: str, b: str) -> bool:
        """A name is no proof: one of two parts of a footprint may have been edited."""
        def outlines(ref: str):
            row, pads = 2 * self._number[ref], self.clearance.pads
            yield self._drawn.corners[self._drawn.part(slice(row, row + 2))]
            for table in (pads.copper, pads.hole):
                yield table.corners[table.part(pads.rows[ref])]
        return all(p.shape == q.shape and np.allclose(p, q, atol=_TOL_MM)
                   for p, q in zip(outlines(a), outlines(b), strict=True))

    def can_swap(self, a: str, b: str) -> bool:
        """May ``a`` and ``b`` take each other's pose? Only for two parts of one footprint
        on one side with equal pads and courtyards: the space they fill is then the same, so
        what is left to ask is whether the nets now at each place clear what is round them."""
        pa, pb = self.part(a), self.part(b)
        if (pa.footprint != pb.footprint or pa.side != pb.side
                or not self._same_shape(a, b)):
            return False
        self._follow()
        for ref, other in ((a, b), (b, a)):
            x, y, rot = self.poses[other]
            at = (np.array([x]), np.array([y]), rot)
            if not (self._pads_clear(ref, *at, (other,))[0]
                    and self._tracks_clear(ref, *at, ())[0]):
                return False
        return self.clearance.pair_clear(a, self.poses[b], b, self.poses[a])


def _courtyards(parts: list[BoardPart]) -> tuple[Outlines, np.ndarray]:
    """Each part's courtyards as they are drawn, about its place, a row for the front and one
    for the back, and how much larger each may be here. One of four corners is exact. Any
    other may be a curve that was cut in steps of 10 degrees, and is grown by what a step can
    leave out. A part that draws none on its own side has there what it is placed by."""
    rows, over = [], []
    for part in parts:
        x0, y0, x1, y1 = part.courtyard_local
        for side in "FB":
            pieces = part.courtyard_by_side.get(side) or (
                [] if side != part.side else
                part.courtyard_pieces_local or [[(x0, y0), (x1, y0), (x1, y1), (x0, y1)]])
            grow = 0.0 if _square(pieces) or not pieces else (
                _STEP_SHARE * max(x1 - x0, y1 - y0) / 2)
            rows.append([(piece, grow) for piece in pieces])
            over.append(grow)
    return Outlines(rows), np.array(over)


def _square(pieces: list) -> bool:
    return len(pieces) == 1 and len(pieces[0]) <= 4


def _rule_areas(areas: list[BoardKeepout]) -> tuple[Outlines, np.ndarray, list[Box]]:
    """The rule areas, how much larger each may be here, and the box round each."""
    grow = [_KEEPOUT_ARC_ERR_MM if a.curved else 0.0 for a in areas]
    rows = [[(p, g) for p in polygon_pieces(a.outline) or [a.outline]]
            for a, g in zip(areas, grow, strict=True)]
    return Outlines(rows), 2 * np.array(grow), [
        (min(xs) - g, min(ys) - g, max(xs) + g, max(ys) + g)
        for (xs, ys), g in zip((zip(*a.outline, strict=True) for a in areas), grow, strict=True)]


def _sticks_out(inner: np.ndarray, outer: np.ndarray) -> np.ndarray:
    """Per row, is the first box partly outside the second? No for a row of nan."""
    return ((inner[:, :2] < outer[:, :2] - _TOL_MM) | (inner[:, 2:] > outer[:, 2:] + _TOL_MM)
            ).any(axis=1)


def _area(b: Box) -> float:
    return (b[2] - b[0]) * (b[3] - b[1])
