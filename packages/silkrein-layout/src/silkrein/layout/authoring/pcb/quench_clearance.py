"""The copper and the holes of a part against everything they must keep away from, for the
placement repair loop (#908): the pads of other parts, and the tracks, vias and drawings on
the board. :mod:`quench_legality` says what the rules are.

Each rule is a :class:`_Kind`, an array of the distances one part has at many candidate
poses, and :func:`_no_worse` holds those against what the part had at the start.

A distance is first taken between boxes, which hold the copper. Where the boxes keep the
rule, so does the copper. The few pairs where they do not are measured again between the
real outlines (:mod:`quench_shapes`), the start as well as the candidates: a round pad beside
a slanted track is not in violation because the corner of its box is. A hole is an outline
too: a point grown by its radius, or the centre line of a slot.
"""
from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass

import numpy as np
from silkrein.core.authoring.hole_room import pad_hole_need

from .placement_board import BoardPad
from .quench_board import Pose, RepairBoard
from .quench_kernels import _hull, _shift, box_gap, box_line_distance, inside
from .quench_shapes import UNKNOWN, Outline, Outlines, gaps, pad_outline, turn

_TOL_MM = 1e-3                 # placement_check's
# KiCad's DRC forgives 0.0005 mm, and a pose is written to 0.0001 mm.
_SHORT_TOL_MM = 3e-4
_TOUCH_MM = 1e-6
_CELLS = 400_000               # of one pairwise array


@dataclass
class _Kind:
    """One rule between the pads of a part and other copper: ``(poses, pads, others)``."""
    short: np.ndarray            # what is missing of the distance; not above 0 for none
    gap: np.ndarray
    over: np.ndarray | float     # how much of ``short`` may be the outlines' and not real

    def bad(self) -> np.ndarray:
        return self.short > _SHORT_TOL_MM

    def surely_bad(self) -> np.ndarray:
        """What counts at the start: a violation of the copper itself."""
        return self.bad() & (self.short - self.over > _SHORT_TOL_MM)


def _kind(gap: np.ndarray, need: np.ndarray, over: np.ndarray | float) -> _Kind:
    """``need``: ``(pads, others)``, minus infinity where the rule does not hold."""
    return _Kind(need[None] - gap, gap, over)


def _tally(kind: _Kind, bad: np.ndarray, first: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """``(count, sum)`` of the violations ``bad`` with each group of others, ``(poses,
    groups)``; ``first``: the column each group begins at."""
    total = np.where(bad, kind.short, 0.0).sum(axis=1)
    return np.add.reduceat(bad.sum(axis=1), first, axis=1), np.add.reduceat(total, first, axis=1)


def _no_worse(new: dict[str, _Kind], owner: np.ndarray, start: Callable[[], dict[str, _Kind]],
              start_owner: np.ndarray, seen: np.ndarray) -> np.ndarray:
    """Per pose: is it at least as good as the start against each other thing? ``owner``
    names what each column of ``new`` belongs to, in rising order. ``start`` gives the
    rules at the start, by the same names, for the columns ``start_owner``; ``seen`` are
    those ``new`` has. A rule that ``new`` lacks is broken nowhere there.

    As good: no two pieces touch that were apart, and of each rule and with each other thing
    there are no more violations and they do not sum to more. What was clear at the start
    stays clear, and less of one rule's violations does not pay for one of another's."""
    ok = np.ones(len(new["copper"].gap), bool)
    at_fault = np.logical_or.reduce([k.bad().any(axis=(1, 2)) for k in new.values()])
    if not at_fault.any():
        return ok
    idx = np.nonzero(at_fault)[0]
    new, old = {n: _Kind(k.short[idx], k.gap[idx], k.over) for n, k in new.items()}, start()
    names, first = np.unique(owner, return_index=True)
    start_names, start_first = np.unique(start_owner, return_index=True)
    column = np.searchsorted(start_names, names)
    good = np.ones(len(idx), bool)
    for rule, k in new.items():
        count, total = _tally(k, k.bad(), first)
        count0, total0 = _tally(old[rule], old[rule].surely_bad(), start_first)
        good &= ((count <= count0[:, column]) & (total <= total0[:, column] + _TOL_MM)).all(axis=1)
        apart = (old[rule].gap + old[rule].over)[:, :, seen] > _TOL_MM
        good &= ~(k.bad() & (k.gap <= _TOUCH_MM) & apart).any(axis=(1, 2))
    ok[idx] = good
    return ok


# --- what a part consists of --------------------------------------------------------

@dataclass
class _Turned:
    """A part's pads at one angle, about its own place: one row per pad, and the corners of
    all their outlines."""
    boxes: np.ndarray
    holes: np.ndarray            # the box of a hole's centre line; its radius comes on top
    corners: np.ndarray
    hole_corners: np.ndarray


@dataclass
class _Poses:
    """A part at many places, at one angle."""
    boxes: np.ndarray            # (poses, pads, 4)
    holes: np.ndarray
    at: np.ndarray               # (poses, 2)
    turned: _Turned


@dataclass
class _Board:
    """Where every pad is, one row each; ``at`` is the place of its part."""
    boxes: np.ndarray
    holes: np.ndarray
    at: np.ndarray
    corners: np.ndarray
    hole_corners: np.ndarray

    def copy(self) -> _Board:
        return _Board(*(getattr(self, f).copy() for f in self.__dataclass_fields__))


def _outline(pad: BoardPad, rot: float) -> Outline:
    if pad.node is not None:
        return pad_outline(pad.node, rot)
    x, y = pad.copper_local_at
    w, h = pad.local_size
    return Outline((([(x - w / 2, y - h / 2), (x + w / 2, y - h / 2), (x + w / 2, y + h / 2),
                      (x - w / 2, y + h / 2)], 0.0),), UNKNOWN)


def _bare(pad: BoardPad) -> bool:
    """An unplated hole without a ring. KiCad holds only the hole rule there."""
    return (pad.kind == "np_thru_hole" and pad.through
            and max(pad.local_size) <= pad.drill_mm + 1e-6)


class _Pads:
    """Every pad of the board, in the order of its parts: one row each."""

    def __init__(self, board: RepairBoard, mask: Callable[[Collection[str]], int]):
        placed, floors = board.placed, board.floors
        pads = [(i, p) for i, part in enumerate(placed.parts.values()) for p in part.pads]
        names = {"": 0}
        self.nets = names
        self.owner = np.array([i for i, _p in pads], int)
        self.net = np.array([names.setdefault(p.net, len(names)) for _i, p in pads], int)
        # a hole with no copper still keeps copper of every layer away
        self.layers = np.array([-1 if p.through else mask(p.layers) for _i, p in pads], np.int64)
        self.floor = placed.min_clearance_mm
        self.clear = np.array([max(self.floor, placed.net_class(p.net)["clearance"])
                               for _i, p in pads])
        self.own = np.array([p.own_clearance_mm or 0.0 for _i, p in pads])
        # how far its opening in the solder mask reaches past its copper, and on which sides
        # it has one (1 front, 2 back); a bare hole's is not held to the web between two
        self.margin = np.array([board.mask_margin_mm if p.mask_margin_mm is None
                                else p.mask_margin_mm for _i, p in pads])
        self.open = np.array([sum(1 << "FB".index(s) for s in p.mask_sides) for _i, p in pads], int)
        self.web = np.array([0.0 if _bare(p) else board.mask_web_mm for _i, p in pads])
        # nothing to look at where every clearance is more than any two openings need
        least = min([*self.clear, *self.own[self.own > 0], np.inf])
        self.mask_need = board.mask_web_mm + 2 * max(
            [0.0, board.mask_margin_mm, *self.margin[self.open > 0]])
        self.masked = self.mask_need > least - _SHORT_TOL_MM
        self.radius = np.array([p.hole_radius if p.through else 0.0 for _i, p in pads])
        self.round = np.array([p.through and p.slot_local == (0.0, 0.0) for _i, p in pads], bool)
        # what the hole must keep to a track or a via, and a via's hole to this pad's copper
        lead = [pad_hole_need(floors, p.kind, p.drill_mm)[1] for _i, p in pads]
        # an unplated slot is milled: KiCad asks the board edge's distance from it
        self.milled = np.array([placed.edge_clearance_mm if p.kind == "np_thru_hole" and p.through
                                and p.slot_local != (0.0, 0.0) else 0.0 for _i, p in pads])
        self.lead = np.maximum(np.maximum(lead, self.own), self.milled)
        self.via = np.array([need if p.through else floors["via_hole_clearance"]
                             for need, (_i, p) in zip(lead, pads, strict=True)])
        shapes = [_outline(p, part.rot) for part in placed.parts.values() for p in part.pads]
        self.over = np.array([UNKNOWN if _bare(p) else s.over
                              for s, (_i, p) in zip(shapes, pads, strict=True)])
        self.copper = Outlines([s.pieces for s in shapes])
        self.hole = Outlines([[([(x - dx, y - dy), (x + dx, y + dy)], 0.0)] for (x, y), (dx, dy) in
                              ((p.local_at, p.slot_local) for _i, p in pads)])
        first = np.cumsum([0, *(len(part.pads) for part in placed.parts.values())])
        self.rows = {ref: slice(int(a), int(b)) for ref, a, b in
                     zip(placed.parts, first[:-1], first[1:], strict=True)}
        self.number = {ref: i for i, ref in enumerate(placed.parts)}
        self._turned: dict[tuple[str, float], _Turned] = {}

    def turned(self, ref: str, rot: float) -> _Turned:
        if (ref, rot) not in self._turned:
            rows = self.rows[ref]
            corners, holes = (turn(o.corners[o.part(rows)], rot) for o in (self.copper, self.hole))
            ends = holes.reshape(-1, 2, 2)
            self._turned[ref, rot] = _Turned(
                self.copper.boxes(rows, corners),
                np.concatenate([ends.min(axis=1), ends.max(axis=1)], axis=1), corners, holes)
        return self._turned[ref, rot]

    def need(self, a: slice, b: np.ndarray) -> np.ndarray:
        """The clearance between the copper of the pads ``a`` and ``b``: KiCad takes a
        pad's own in place of the classes', even where it is the smaller, but never less
        than the board's minimum. A bare hole has no copper to have one of its own."""
        own = np.where(np.isinf(self.over), 0.0, self.own)
        return _clearance(own[a], own[b], self.clear[a], self.clear[b], self.floor)

    def mask(self, a: slice, b: np.ndarray) -> np.ndarray:
        """How far apart the copper of the pads ``a`` and ``b`` must be for the solder mask,
        minus infinity where neither lies open beside the other: the margins of both, and
        the mask's least web between two openings. Measured with kicad-cli 10.0.9, which
        adds both margins also where only one of them is open."""
        mine, theirs = self.open[a][:, None], self.open[b][None]
        one = ((mine & self.layers[b]) | (self.layers[a][:, None] & theirs)) & 3
        web = np.where((mine & theirs) != 0, np.minimum(self.web[a][:, None], self.web[b]), 0.0)
        return np.where(one != 0, self.margin[a][:, None] + self.margin[b] + web, -np.inf)


def _clearance(own_a, own_b, clear_a, clear_b, floor: float) -> np.ndarray:
    own = np.maximum(own_a[:, None], own_b[None])
    return np.where(own > 0, np.maximum(own, floor),
                    np.maximum(clear_a[:, None], clear_b[None]))


class _Lines:
    """The copper that no part carries: one row per straight piece, sorted by item."""

    def __init__(self, board: RepairBoard, pads: _Pads, mask: Callable[[Collection[str]], int]):
        tracks = sorted((t for t in board.tracks if mask(t.layers)), key=lambda t: t.item)
        number: dict[tuple[int, ...], int] = {}
        self.item = np.array([number.setdefault(t.item, len(number)) for t in tracks], int)
        self.lines = np.array([(*t.start, *t.end) for t in tracks], float).reshape(-1, 4)
        self.half = np.array([t.half_width for t in tracks])
        self.over = np.array([t.over for t in tracks])
        self.outline = Outlines([[([t.start, t.end], 0.0)] for t in tracks])
        self.layers = np.array([mask(t.layers) for t in tracks], np.int64)
        self.net = np.array([pads.nets.setdefault(t.net, len(pads.nets)) for t in tracks], int)
        self.clear = np.array([board.placed.net_class(t.net)["clearance"] for t in tracks])
        self.drill = np.array([t.drill / 2 for t in tracks])
        # to the solder mask a drawing is as large as an opening over it would be; a track
        # and a via are their copper (measured with kicad-cli 10.0.9)
        self.margin = np.array([board.mask_margin_mm if t.drawn else 0.0 for t in tracks])
        self.areas: dict[int, list[np.ndarray]] = {}
        for a in board.areas:
            if a.item in number:
                self.areas.setdefault(number[a.item], []).append(np.array(a.corners, float))
        # what a pad must be near to be near the piece; the inside of a drawing counts
        x, y = np.sort(self.lines[:, [0, 2]], axis=1), np.sort(self.lines[:, [1, 3]], axis=1)
        self.reach = np.stack([x[:, 0] - self.half, y[:, 0] - self.half,
                               x[:, 1] + self.half, y[:, 1] + self.half], axis=1)
        for i, polygons in self.areas.items():
            # the border is drawn with a pen, so its strokes reach further than the corners
            pts, rows = np.concatenate(polygons), self.item == i
            low = np.minimum(pts.min(axis=0), self.reach[rows, :2].min(axis=0))
            high = np.maximum(pts.max(axis=0), self.reach[rows, 2:].max(axis=0))
            self.reach[rows] = (*low, *high)


class Clearance:
    """The rules between copper and copper and holes. The caller tells :meth:`put` where
    each part is; where they were when this was made is the start."""

    def __init__(self, board: RepairBoard, poses: dict[str, Pose],
                 mask: Callable[[Collection[str]], int]):
        self.floors = board.floors
        self.pads = _Pads(board, mask)
        self.lines = _Lines(board, self.pads, mask)
        self.start, self.at = dict(poses), dict(poses)
        n = len(self.pads.owner)
        self.now = _Board(np.zeros((n, 4)), np.zeros((n, 4)), np.zeros((n, 2)),
                          self.pads.copper.corners.copy(), self.pads.hole.corners.copy())
        for ref, pose in poses.items():
            self.put(ref, pose)
        self.then = self.now.copy()
        needs = (self.pads.clear, self.pads.own, self.lines.clear, self.pads.lead, self.pads.via,
                 self.pads.milled)
        # nothing further off than this matters to any rule
        self._far = max(self.floors["pad_hole_to_hole"], self.floors["via_hole_to_hole"],
                        self.pads.mask_need, *(float(v.max()) for v in needs if len(v)))

    def put(self, ref: str, pose: Pose) -> None:
        at, p, rows = np.array(pose[:2]), self.pads, self.pads.rows[ref]
        self.at[ref], turned = pose, p.turned(ref, pose[2])
        self.now.boxes[rows] = turned.boxes + np.tile(at, 2)
        self.now.holes[rows] = turned.holes + np.tile(at, 2)
        self.now.at[rows] = at
        self.now.corners[p.copper.part(rows)] = turned.corners
        self.now.hole_corners[p.hole.part(rows)] = turned.hole_corners

    def _mine(self, ref: str, xs, ys, rot: float) -> _Poses:
        at = np.stack([xs, ys], axis=1)
        box, turned = np.tile(at, 2)[:, None], self.pads.turned(ref, rot)
        return _Poses(box + turned.boxes, box + turned.holes, at, turned)

    def _start_of(self, ref: str) -> _Poses:
        x, y, rot = self.start[ref]
        return self._mine(ref, np.array([x]), np.array([y]), rot)

    # --- the real distance -------------------------------------------------------

    def _measure(self, gap: np.ndarray, need: np.ndarray, ref: str, mine: _Poses, my_hole: bool,
                 other: tuple[Outlines, np.ndarray, np.ndarray], rows: np.ndarray) -> np.ndarray:
        """``gap`` ``(poses, pads, others)``, from boxes, with every entry below ``need``
        ``(pads, others)`` taken again from the outlines: my pads' or, for ``my_hole``,
        their holes', and those of the things ``rows`` of ``other``, ``(outlines, corners,
        places)``."""
        pose, i, j = np.nonzero(gap < need[None] - _SHORT_TOL_MM)
        if not len(pose):
            return gap
        table = self.pads.hole if my_hole else self.pads.copper
        own = self.pads.rows[ref]
        corners = mine.turned.hole_corners if my_hole else mine.turned.corners
        begin = int(table.start[table.first[own.start]])
        full = np.zeros((begin + len(corners), 2))          # as the table counts them
        full[begin:] = corners
        outlines, theirs, places = other
        name, which = np.unique(i * len(rows) + j, return_inverse=True)
        a, b = name // len(rows), rows[name % len(rows)]
        gap = gap.copy()
        gap[pose, i, j] = gaps(table, full, outlines, theirs, (own.start + a, b),
                               which.reshape(-1), mine.at[pose] - places[rows[j]])
        return gap

    # --- to other parts --------------------------------------------------------

    def _to_pads(self, ref: str, mine: _Poses, others: np.ndarray,
                 board: _Board) -> dict[str, _Kind]:
        """The rules between ``ref`` at ``mine`` and the pads ``others`` of ``board``."""
        p, a, b = self.pads, self.pads.rows[ref], others
        foreign = (p.net[a][:, None] != p.net[b][None]) | (p.net[a] == 0)[:, None]
        meet = (p.layers[a][:, None] & p.layers[b][None]) != 0
        ra, rb = p.radius[a], p.radius[b]
        copper = (p.copper, board.corners, board.at)
        hole = (p.hole, board.hole_corners, board.at)
        boxes, holes = board.boxes[b], board.holes[b]

        def kind(my_hole: bool, theirs: tuple, their_boxes: np.ndarray, less,
                 where: np.ndarray, need, over, more=-np.inf) -> _Kind:
            """``less``: the radii of the holes, which the distance is to be less by.
            ``more``: what another rule needs of the same distance."""
            need = np.where(where, need, -np.inf)
            gap = _gaps(mine.holes if my_hole else mine.boxes, their_boxes)
            gap = self._measure(gap, np.maximum(need, more) + less, ref, mine, my_hole, theirs, b)
            return _kind(gap - less, need, over)

        over_a, over_b, none = p.over[a][:, None], p.over[b][None], np.zeros((len(ra), len(b)))
        mask = np.where(foreign, p.mask(a, b), -np.inf) if p.masked else -np.inf
        out = {"copper": kind(False, copper, boxes, none, foreign & meet, p.need(a, b),
                              over_a + over_b, mask)}
        if p.masked:
            out["mask"] = _kind(out["copper"].gap, mask, over_a + over_b)
        rule = np.maximum(self.floors["min_hole_clearance"],
                          np.maximum(np.where(np.isinf(p.over), p.own, 0.0), p.milled))
        if rb.any():
            out["copper to hole"] = kind(
                False, hole, holes, none + rb, foreign & (rb > 0) & (p.layers[a] != 0)[:, None],
                rule[b], over_a)
        if ra.any():
            out["hole to copper"] = kind(
                True, copper, boxes, none + ra[:, None],
                foreign & (ra > 0)[:, None] & (p.layers[b] != 0),
                rule[a][:, None], over_b)
        if ra.any() and rb.any():
            out["hole to hole"] = kind(
                True, hole, holes, ra[:, None] + rb, p.round[a][:, None] & p.round[b][None],
                self.floors["pad_hole_to_hole"], 0.0)
        return out

    def pads_clear(self, ref: str, xs, ys, rot: float, exclude: Collection[str]) -> np.ndarray:
        p = self.pads
        others = np.nonzero(~np.isin(p.owner, [p.number[r] for r in (ref, *exclude)]))[0]
        return self._judge(
            ref, xs, ys, rot, others, _join(self.now.boxes, self.now.holes, p.radius)[others],
            p.owner, lambda mine, rows: self._to_pads(ref, mine, rows, self.now),
            lambda rows: self._to_pads(ref, self._start_of(ref), rows, self.then),
            lambda rows: (rows, p.owner[rows]))

    def _judge(self, ref: str, xs, ys, rot: float, others: np.ndarray, reach: np.ndarray,
               owner: np.ndarray, now: Callable, start: Callable, columns: Callable) -> np.ndarray:
        """:func:`_no_worse` for the poses and the rows ``others`` that are near each other.
        ``now(mine, rows)`` and ``start(rows)`` give the rules, and ``columns(rows)`` which
        column of them is what, and whose: two rising arrays."""
        ok = np.ones(len(xs), bool)
        own = self.pads.rows[ref]
        if own.start == own.stop or not len(others):
            return ok
        turned = self.pads.turned(ref, rot)
        hull = _hull(_join(turned.boxes, turned.holes, self.pads.radius[own]))
        near = box_gap(_shift(hull, xs, ys), reach) < self._far
        others, poses = others[near.any(axis=0)], np.nonzero(near.any(axis=1))[0]
        if not len(poses):
            return ok
        # at the start a near thing counts whole, also where no candidate comes to it
        whole = np.nonzero(np.isin(owner, owner[others]))[0]
        (here, whose), (there, whose0) = columns(others), columns(whole)
        seen = np.searchsorted(there, here)
        known: list[dict[str, _Kind]] = []

        def at_start() -> dict[str, _Kind]:
            if not known:
                known.append(start(whole))
            return known[0]
        step = max(1, _CELLS // (len(turned.boxes) * len(others)))
        for i in range(0, len(poses), step):
            at = poses[i:i + step]
            ok[at] = _no_worse(now(self._mine(ref, xs[at], ys[at], rot), others), whose,
                               at_start, whose0, seen)
        return ok

    def _pair(self, a: str, pa: Pose, b: str, pb: Pose) -> dict[str, _Kind]:
        """The rules between two parts, ``a`` at ``pa`` and ``b`` at ``pb``."""
        rows, before = self.pads.rows[b], self.at[b]
        self.put(b, pb)
        try:
            return self._to_pads(a, self._mine(a, np.array([pa[0]]), np.array([pa[1]]), pa[2]),
                                 np.arange(rows.start, rows.stop), self.now)
        finally:
            self.put(b, before)

    def pair_clear(self, a: str, pa: Pose, b: str, pb: Pose) -> bool:
        """Do ``a`` at ``pa`` and ``b`` at ``pb`` clear each other as well as at the start?"""
        rows = self.pads.rows[b]
        n = rows.stop - rows.start
        if not n or not len(self.pads.turned(a, pa[2]).boxes):
            return True
        one = np.zeros(n, int)
        return bool(_no_worse(self._pair(a, pa, b, pb), one, lambda: self._pair(
            a, self.start[a], b, self.start[b]), one, np.arange(n))[0])

    def start_shortfall(self, a: str, b: str) -> float:
        """What two parts lack of their distances at the start, summed over their pads."""
        kinds = self._pair(a, self.start[a], b, self.start[b])
        return float(sum(k.short[k.surely_bad()].sum() for k in kinds.values()))

    # --- to tracks, vias and drawings --------------------------------------------

    def _to_lines(self, ref: str, mine: _Poses, use: np.ndarray) -> dict[str, _Kind]:
        """The rules between ``ref`` at ``mine`` and the items the rows ``use`` make up."""
        p, t, a = self.pads, self.lines, self.pads.rows[ref]
        foreign = (p.net[a][:, None] != t.net[use][None]) | (p.net[a] == 0)[:, None]
        meet = foreign & ((p.layers[a][:, None] & t.layers[use][None]) != 0)
        ra, half, rv, none = p.radius[a], t.half[use], t.drill[use], -np.inf
        first = np.unique(t.item[use], return_index=True)[1]
        over, bare = t.over[use][first][None], np.isinf(p.over[a])
        own = np.where(bare, 0.0, p.own[a])
        copper = np.where(meet, _clearance(own, np.zeros(len(use)), p.clear[a], t.clear[use],
                                           p.floor), none)
        to_hole = np.where(meet & (rv > 0), p.via[a][:, None], none)
        mask = np.where(foreign & ((p.open[a][:, None] & t.layers[use]) != 0),
                        p.margin[a][:, None] + t.margin[use], none) if p.masked else none
        gap = self._line_gaps(ref, mine, use, np.maximum(
            np.maximum(copper, mask) + half, to_hole + rv), False)
        over_a = p.over[a][:, None]
        rules = {"copper": (gap - half, copper, over_a + over)}
        if p.masked:
            rules["mask"] = (gap - half, mask, over_a + over)
        if rv.any():
            rules["copper to hole"] = (gap - rv, to_hole, over_a)
        if ra.any():
            to_copper = np.where(foreign & (ra > 0)[:, None], p.lead[a][:, None], none)
            apart = np.where(p.round[a][:, None] & (rv > 0), self.floors["via_hole_to_hole"], none)
            hole = self._line_gaps(ref, mine, use, ra[:, None] + np.maximum(
                to_copper + half, apart + rv), True) - ra[:, None]
            rules["hole to copper"] = (hole - half, to_copper, over)
            if rv.any():
                rules["hole to hole"] = (hole - rv, apart, 0.0)
        return {rule: _Kind(np.maximum.reduceat(need[None] - gap, first, axis=2),
                            np.minimum.reduceat(gap, first, axis=2), over)
                for rule, (gap, need, over) in rules.items()}

    def _line_gaps(self, ref: str, mine: _Poses, use: np.ndarray, need: np.ndarray,
                   my_hole: bool) -> np.ndarray:
        """From every pad or hole of ``mine`` to every line: ``(poses, pads, lines)``. Inside
        a filled drawing it is negative by the way out of it."""
        t, boxes = self.lines, mine.holes if my_hole else mine.boxes
        flat = boxes.reshape(-1, 4)
        shape = (*boxes.shape[:2], len(use))
        found = box_line_distance(flat, t.lines[use]).reshape(shape)
        found = self._measure(found, need, ref, mine, my_hole,
                              (t.outline, t.outline.corners, np.zeros((len(t.item), 2))), use)
        for item in sorted(set(t.item[use].tolist()) & set(t.areas)):
            column = np.nonzero(t.item[use] == item)[0]
            for polygon in t.areas[item]:
                depth = self._depth_inside(ref, mine, my_hole, polygon)
                found[:, :, column] = np.minimum(found[:, :, column], -depth[:, :, None])
        return found

    def _depth_inside(self, ref: str, mine: _Poses, my_hole: bool,
                      polygon: np.ndarray) -> np.ndarray:
        """How far each pad must go to be out of the filled ``polygon``, ``(poses, pads)``; minus
        infinity for a pad that has no copper in its middle or its middle outside: the
        lines of the polygon's border are what that one meets."""
        table = self.pads.hole if my_hole else self.pads.copper
        corners = mine.turned.hole_corners if my_hole else mine.turned.corners
        rows = self.pads.rows[ref]
        piece = table.first[rows]                           # of each pad its first
        begin = table.start[piece] - table.start[table.first[rows.start]]
        mid = np.array([corners[s:s + n].mean(axis=0) for s, n in
                        zip(begin, table.size[piece], strict=True)])
        points = (mine.at[:, None] + mid[None]).reshape(-1, 2)
        out = np.full(len(points), -np.inf)
        within = np.nonzero(inside(points, polygon))[0]
        if len(within):
            at, a, b = points[within][:, None], polygon[None], np.roll(polygon, -1, axis=0)[None]
            way = b - a
            length2 = np.maximum((way ** 2).sum(axis=2), 1e-18)
            s = np.clip(((at - a) * way).sum(axis=2) / length2, 0.0, 1.0)
            to = a + s[..., None] * way - at
            far = np.hypot(to[..., 0], to[..., 1])
            near = np.argmin(far, axis=1)
            row = np.arange(len(within))
            dist = far[row, near]
            unit = to[row, near] / np.maximum(dist, 1e-12)[:, None]
            box = (mine.holes if my_hole else mine.boxes).reshape(-1, 4)[within]
            low, high = box[:, :2] - at[:, 0], box[:, 2:] - at[:, 0]
            # the pad's own far side must come out too
            out[within] = dist + np.maximum(-unit * low, -unit * high).sum(axis=1)
        return out.reshape(len(mine.at), -1)

    def tracks_clear(self, ref: str, xs, ys, rot: float) -> np.ndarray:
        t = self.lines
        return self._judge(
            ref, xs, ys, rot, np.arange(len(t.item)), t.reach, t.item,
            lambda mine, rows: self._to_lines(ref, mine, rows),
            lambda rows: self._to_lines(ref, self._start_of(ref), rows),
            lambda rows: (np.unique(t.item[rows]),) * 2)


def _gaps(mine: np.ndarray, theirs: np.ndarray) -> np.ndarray:
    return box_gap(mine.reshape(-1, 4), theirs).reshape(*mine.shape[:2], len(theirs))


def _join(boxes: np.ndarray, holes: np.ndarray, radius: np.ndarray) -> np.ndarray:
    """The box round each pad's copper and its hole."""
    grown = holes + radius[:, None] * np.array([-1.0, -1.0, 1.0, 1.0])
    drilled = (radius > 0)[:, None]
    low, high = np.minimum(boxes, grown), np.maximum(boxes, grown)
    return np.where(drilled, np.concatenate([low[:, :2], high[:, 2:]], axis=1), boxes)
