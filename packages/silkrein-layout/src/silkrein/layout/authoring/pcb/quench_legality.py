"""Which poses a part may take while the placement repair loop moves it (#908).

The rules are SilkRein's own (:mod:`placement_check`), asked of many candidate poses at
once:

* the courtyard stays inside the board outline and off its cutouts, and the pads and the
  courtyard keep the board's copper-to-edge distance;
* courtyards on one side do not overlap (touching is legal: the clearance is inside the
  box), and a through-hole part's pads do not land in a courtyard on the other side;
* no footprint or pad in a rule area that bars it, and no wired pad in one that bars
  tracks: the router could not join it without breaking the rule;
* pads keep the net classes' clearance to other parts' pads, and drilled holes keep apart;
* pads keep that clearance to the tracks and vias already on the board. Moving a part does
  not move copper, so a pad set down on another net's track is a short the router cannot
  remove.

A board may start with a violation. A move may then leave a pair of parts that is too
close, or overlaps, as it is or better, never worse. A part that starts off the board may
move only to a place that is less so.

"Not worse than at the start", "less off the board" and the exemption of a courtyard that
covers half the board are adapted from KiCadRoutingTools
(``py_placer/placement/quench.py``, ``legality.py``), MIT License,
Copyright (c) 2026 drandyhaas — see THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

import numpy as np
from silkrein.core.authoring.outline_shape import point_in_polygon

from .footprint_geom import _rotate2
from .placement_board import BoardPart, _rotated_size
from .quench_board import Pose, RepairBoard

Box = tuple[float, float, float, float]

_TOL_MM = 1e-3                 # placement_check's
_HOLE_TO_HOLE_MM = 0.25        # KiCad's Board Setup default
# A courtyard this much of the board is a frame round the design (a module's outline),
# not a body other parts must keep out of.
_FRAME_SHARE = 0.5
_OFF_THE_BOARD = 1000.0        # mm; outweighs any overhang


@dataclass(frozen=True)
class _Pad:
    """One pad in the footprint's frame."""
    net: str
    at: tuple[float, float]
    size: tuple[float, float]
    layers: int                # bit per copper layer
    hole: tuple[float, float]
    drill: float
    clearance: float

    def box(self, rot: float) -> Box:
        cx, cy = _rotate2(*self.at, rot)
        w, h = _rotated_size(*self.size, rot)
        return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)


def _hull(boxes: list[Box]) -> Box:
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _shift(box: Box, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """``box`` at each ``(x, y)``: shape ``(n, 4)``."""
    return np.stack([xs + box[0], ys + box[1], xs + box[2], ys + box[3]], axis=1)


def box_gap(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Distance between every box of ``a`` ``(n, 4)`` and of ``b`` ``(m, 4)``: ``(n, m)``,
    negative by the overlap depth."""
    dx = np.maximum(a[:, None, 0] - b[None, :, 2], b[None, :, 0] - a[:, None, 2])
    dy = np.maximum(a[:, None, 1] - b[None, :, 3], b[None, :, 1] - a[:, None, 3])
    return np.where((dx > 0) & (dy > 0), np.hypot(dx, dy), np.maximum(dx, dy))


def box_line_distance(boxes: np.ndarray, lines: np.ndarray) -> np.ndarray:
    """Distance between every box ``(n, 4)`` and every line ``x1 y1 x2 y2`` ``(m, 4)``;
    0 where they touch or cross."""
    b, s = boxes[:, None, :], lines[None, :, :]
    x1, y1 = s[..., 0], s[..., 1]
    dx, dy = s[..., 2] - x1, s[..., 3] - y1

    def outside(px, py):
        return np.hypot(np.maximum(np.maximum(b[..., 0] - px, px - b[..., 2]), 0.0),
                        np.maximum(np.maximum(b[..., 1] - py, py - b[..., 3]), 0.0))

    best = np.minimum(outside(x1, y1), outside(s[..., 2], s[..., 3]))
    length2 = np.maximum(dx * dx + dy * dy, 1e-18)
    for cx, cy in ((0, 1), (2, 1), (2, 3), (0, 3)):
        t = np.clip(((b[..., cx] - x1) * dx + (b[..., cy] - y1) * dy) / length2, 0.0, 1.0)
        best = np.minimum(best, np.hypot(x1 + t * dx - b[..., cx], y1 + t * dy - b[..., cy]))
    # both ends outside, yet the line goes through the box: clip it to the box's sides
    lo, hi = np.zeros_like(best), np.ones_like(best)
    for d, p, near, far in ((dx, x1, b[..., 0], b[..., 2]), (dy, y1, b[..., 1], b[..., 3])):
        flat = np.abs(d) < 1e-12
        safe = np.where(flat, 1.0, d)
        t0, t1 = (near - p) / safe, (far - p) / safe
        within = (p >= near) & (p <= far)
        lo = np.maximum(lo, np.where(flat, np.where(within, 0.0, 2.0), np.minimum(t0, t1)))
        hi = np.minimum(hi, np.where(flat, 1.0, np.maximum(t0, t1)))
    return np.where(lo <= hi, 0.0, best)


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
        self.pads = {r: [self._pad(p) for p in part.pads] for r, part in placed.parts.items()}
        area = max(1e-9, (self.outline[2] - self.outline[0]) * (self.outline[3] - self.outline[1]))
        self.frames = {r for r in placed.parts if _area(self.courtyard(r)) >= _FRAME_SHARE * area}
        self._walls = [np.array([(*a, *b) for a, b in zip(poly, poly[1:] + poly[:1], strict=True)])
                       for poly in (*([placed.outline_polygon] if placed.outline_polygon else []),
                                    *placed.cutouts)]
        self._tracks = [t for t in board.tracks if self._mask(t.layers)]
        self._lines = np.array([(*t.start, *t.end) for t in self._tracks]).reshape(-1, 4)
        self._baseline: dict[tuple[str, str], float] = {}
        self._track_baseline: dict[str, np.ndarray] = {}

    # --- one part's shapes ---------------------------------------------------

    def _mask(self, layers) -> int:
        if "*.Cu" in layers:
            return -1
        return sum(self._bits.get(ly, 0) for ly in set(layers))

    def _pad(self, p) -> _Pad:
        placed = self.board.placed
        clear = max(placed.min_clearance_mm, placed.net_class(p.net)["clearance"])
        # a hole with no copper still keeps copper of every layer away
        mask = -1 if p.through else self._mask(p.layers)
        return _Pad(p.net, p.copper_local_at, p.local_size, mask, p.local_at, p.drill_mm, clear)

    def part(self, ref: str) -> BoardPart:
        return self.board.placed.parts[ref]

    def local_courtyard(self, ref: str, rot: float) -> Box:
        x0, y0, x1, y1 = self.part(ref).courtyard_local
        pts = [_rotate2(x, y, rot) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        return (min(p[0] for p in pts), min(p[1] for p in pts),
                max(p[0] for p in pts), max(p[1] for p in pts))

    def courtyard(self, ref: str) -> Box:
        x, y, rot = self.poses[ref]
        b = self.local_courtyard(ref, rot)
        return (b[0] + x, b[1] + y, b[2] + x, b[3] + y)

    def _through_box(self, ref: str, rot: float) -> Box | None:
        """What a part with drilled pads shows to the other side of the board."""
        boxes = [p.box(rot) for p in self.pads[ref] if p.drill > 0]
        return _hull(boxes) if boxes else None

    # --- the rules, each a mask over candidate positions at one rotation -------

    def legal(self, ref: str, xs, ys, rot: float, exclude: Collection[str] = ()) -> np.ndarray:
        """``True`` per candidate ``(xs[i], ys[i], rot)`` that breaks no rule. ``exclude``:
        parts taken off the board for this question."""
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
        if not self._walls:
            return out
        inner = box + np.array([_TOL_MM, _TOL_MM, -_TOL_MM, -_TOL_MM])
        for lines in self._walls:
            near = box_line_distance(inner, lines).min(axis=1)
            out += np.maximum(keep - near, 0.0) + np.where(near <= 0.0, _OFF_THE_BOARD, 0.0)
        placed = self.board.placed
        mid = np.stack([(box[:, 0] + box[:, 2]) / 2, (box[:, 1] + box[:, 3]) / 2], axis=1)
        for i, m in enumerate(map(tuple, mid)):
            if (placed.outline_polygon and not point_in_polygon(m, placed.outline_polygon)) or any(
                    point_in_polygon(m, c) for c in placed.cutouts):
                out[i] += _OFF_THE_BOARD
        return out

    def _overhang(self, ref: str, xs, ys, rot: float) -> tuple[np.ndarray, np.ndarray]:
        """``(broken, tight)``: how far each pose is off the board or has a pad too near its
        edge, and how much its courtyard lacks of the same distance."""
        yard = _shift(self.local_courtyard(ref, rot), xs, ys)
        broken = self._outside(yard, 0.0)
        if self.pads[ref]:
            hull = _hull([p.box(rot) for p in self.pads[ref]])
            broken = broken + self._outside(_shift(hull, xs, ys), self.edge_mm)
        return broken, self._outside(yard, self.edge_mm)

    def _on_board(self, ref, xs, ys, rot, _exclude) -> np.ndarray:
        """A pad at the edge distance is legal, but leaves the track and the via that join
        it no way out along the edge. So a courtyard keeps that distance too, unless the part
        began nearer the edge (a connector does): it then gets no nearer."""
        broken, tight = self._overhang(ref, xs, ys, rot)
        if not (broken.any() or tight.any()):
            return np.ones(len(xs), bool)
        x, y, r = self.poses[ref]
        now_broken, now_tight = (float(v[0]) for v in self._overhang(
            ref, np.array([x]), np.array([y]), r))
        return (((broken == 0) | (broken < now_broken - _TOL_MM))
                & (tight <= now_tight + _TOL_MM))

    def _overlaps(self, ref: str, xs, ys, rot: float, exclude: Collection[str]) -> np.ndarray:
        """How deep each candidate is in each courtyard it must stay out of: ``(n, pairs)``."""
        side, own = self.part(ref).side, _shift(self.local_courtyard(ref, rot), xs, ys)
        through = self._through_box(ref, rot)
        same, far_yard, far_pads = [], [], []
        for other, part in self.board.placed.parts.items():
            if other == ref or other in exclude or other in self.frames:
                continue
            if part.side == side:
                same.append(self.courtyard(other))
                continue
            if through:
                far_yard.append(self.courtyard(other))
            x, y, r = self.poses[other]
            if (b := self._through_box(other, r)) is not None:
                far_pads.append((b[0] + x, b[1] + y, b[2] + x, b[3] + y))
        checks = [(own, same), (own, far_pads)]
        if through:
            checks.append((_shift(through, xs, ys), far_yard))
        return np.concatenate([np.zeros((len(xs), 0)), *(
            np.maximum(-box_gap(mine, np.array(theirs)), 0.0)
            for mine, theirs in checks if theirs)], axis=1)

    def _courtyards_clear(self, ref, xs, ys, rot, exclude) -> np.ndarray:
        if ref in self.frames:
            return np.ones(len(xs), bool)
        deep = self._overlaps(ref, xs, ys, rot, exclude)
        if (deep < _TOL_MM).all():
            return np.ones(len(xs), bool)
        x, y, r = self.poses[ref]
        now = self._overlaps(ref, np.array([x]), np.array([y]), r, exclude)[0]
        return ((deep < _TOL_MM) | (deep <= now)).all(axis=1)

    def _outside_rule_areas(self, ref, xs, ys, rot, _exclude) -> np.ndarray:
        """Boxes against the area's box: stricter than KiCad on a slanted area, never
        looser. An area the part started in does not hold it."""
        ok = np.ones(len(xs), bool)
        side, pads = self.part(ref).side, self.pads[ref]
        yard = self.local_courtyard(ref, rot)
        for area in self.board.placed.keepouts:
            bars_body = area.bars_footprints_on(side)
            pad_boxes = [p.box(rot) for p in pads if p.layers & self._mask(area.layers)
                         and ("pads" in area.bars or ("tracks" in area.bars and p.net))]
            if area.owner == ref or not (bars_body or pad_boxes):
                continue
            pts = area.outline
            box = np.array([[min(p[0] for p in pts), min(p[1] for p in pts),
                             max(p[0] for p in pts), max(p[1] for p in pts)]])
            start = self._at_start(ref, box)
            for mine in ([yard] if bars_body else []) + pad_boxes:
                if not start:
                    ok &= (box_gap(_shift(mine, xs, ys), box) > -_TOL_MM)[:, 0]
        return ok

    def _at_start(self, ref: str, box: np.ndarray) -> bool:
        x, y, rot = self.start[ref]
        at = _shift(self.local_courtyard(ref, rot), np.array([x]), np.array([y]))
        return bool(box_gap(at, box)[0, 0] <= -_TOL_MM)

    # --- copper to copper -----------------------------------------------------

    def _shortfall(self, ref, xs, ys, rot, other: str, pose: Pose) -> np.ndarray:
        """By how much the worst pad pair of ``ref`` and ``other`` misses its clearance."""
        worst = np.zeros(len(xs))
        ox, oy = np.array([pose[0]]), np.array([pose[1]])
        for a in self.pads[ref]:
            mine = _shift(a.box(rot), xs, ys)
            hole = _rotate2(*a.hole, rot)
            for b in self.pads[other]:
                if (a.net != b.net or not a.net) and a.layers & b.layers:
                    gap = box_gap(mine, _shift(b.box(pose[2]), ox, oy))[:, 0]
                    worst = np.maximum(worst, max(a.clearance, b.clearance) - gap)
                if a.drill > 0 and b.drill > 0:
                    hx, hy = _rotate2(*b.hole, pose[2])
                    gap = np.hypot(xs + hole[0] - hx - ox, ys + hole[1] - hy - oy) \
                        - (a.drill + b.drill) / 2
                    worst = np.maximum(worst, _HOLE_TO_HOLE_MM - gap)
        return worst

    def _start_shortfall(self, a: str, b: str) -> float:
        key = (a, b) if a < b else (b, a)
        if key not in self._baseline:
            x, y, rot = self.start[a]
            self._baseline[key] = float(self._shortfall(
                a, np.array([x]), np.array([y]), rot, b, self.start[b])[0])
        return self._baseline[key]

    def _reach(self, ref: str, rot: float) -> Box | None:
        return _hull([p.box(rot) for p in self.pads[ref]]) if self.pads[ref] else None

    def _pads_clear(self, ref, xs, ys, rot, exclude) -> np.ndarray:
        ok = np.ones(len(xs), bool)
        mine = self._reach(ref, rot)
        if mine is None:
            return ok
        hull = _shift(mine, xs, ys)
        clear = max(p.clearance for p in self.pads[ref])
        for other, pose in self.poses.items():
            theirs = None if other == ref or other in exclude else self._reach(other, pose[2])
            if theirs is None:
                continue
            need = max(clear, _HOLE_TO_HOLE_MM, *(p.clearance for p in self.pads[other]))
            box = _shift(theirs, np.array([pose[0]]), np.array([pose[1]]))
            near = ok & (box_gap(hull, box)[:, 0] < need)
            if near.any():
                short = self._shortfall(ref, xs[near], ys[near], rot, other, pose)
                ok[near] = short <= self._start_shortfall(ref, other) + _TOL_MM
        return ok

    def _track_shortfall(self, ref, xs, ys, rot) -> np.ndarray:
        """``(n, tracks)``: how far each track is inside the clearance of a foreign pad."""
        out = np.zeros((len(xs), len(self._tracks)))
        placed = self.board.placed
        for pad in self.pads[ref]:
            use = [i for i, t in enumerate(self._tracks)
                   if (t.net != pad.net or not pad.net) and self._mask(t.layers) & pad.layers]
            if not use:
                continue
            gap = box_line_distance(_shift(pad.box(rot), xs, ys), self._lines[use])
            need = np.array([self._tracks[i].half_width + max(
                pad.clearance, placed.net_class(self._tracks[i].net)["clearance"]) for i in use])
            out[:, use] = np.maximum(out[:, use], need - gap)
        return out

    def _tracks_clear(self, ref, xs, ys, rot, _exclude) -> np.ndarray:
        if not self._tracks or not self.pads[ref]:
            return np.ones(len(xs), bool)
        if ref not in self._track_baseline:
            x, y, r = self.start[ref]
            self._track_baseline[ref] = self._track_shortfall(
                ref, np.array([x]), np.array([y]), r)[0]
        short = self._track_shortfall(ref, xs, ys, rot)
        return (short <= self._track_baseline[ref] + _TOL_MM).all(axis=1)

    # --- two parts changing places --------------------------------------------

    def can_swap(self, a: str, b: str) -> bool:
        """May ``a`` and ``b`` take each other's pose? Only for two parts of one footprint
        on one side with equal courtyards: the space they fill is then the same, so what is
        left to ask is whether the nets now at each place clear what is round them."""
        pa, pb = self.part(a), self.part(b)
        if (pa.footprint != pb.footprint or pa.side != pb.side
                or not np.allclose(pa.courtyard_local, pb.courtyard_local, atol=_TOL_MM)):
            return False
        for ref, other in ((a, b), (b, a)):
            x, y, rot = self.poses[other]
            at = (np.array([x]), np.array([y]), rot)
            if not (self._pads_clear(ref, *at, (other,))[0]
                    and self._tracks_clear(ref, *at, ())[0]):
                return False
        x, y, rot = self.poses[b]
        short = self._shortfall(a, np.array([x]), np.array([y]), rot, b, self.poses[a])[0]
        return bool(short <= self._start_shortfall(a, b) + _TOL_MM)


def _area(b: Box) -> float:
    return (b[2] - b[0]) * (b[3] - b[1])
