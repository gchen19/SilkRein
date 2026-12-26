"""The move search of the placement repair loop (#908): nudge, quarter turn, swap.

Given a board, the parts that may move and the nets the router could not finish,
:func:`quench` moves those parts a little so that the nets get shorter and cross less, and
returns the new poses. It takes a move only when the cost falls ("zero temperature"), looks
at the parts one after another, and stops when a pass over all of them moves nothing. There
is no random choice in it: the same input gives the same poses.

The cost and its weights, the candidate grid, the order of the moves and the rule that a
move must pay for its distance are adapted from KiCadRoutingTools
(``py_placer/placement/quench.py`` and the defaults of ``py_placer/place_route_loop.py``),
MIT License, Copyright (c) 2026 drandyhaas — see THIRD_PARTY_NOTICES.md. Which poses are
allowed is not: that is SilkRein's, in :mod:`quench_legality`.
"""
from __future__ import annotations

import math
import time
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field

import numpy as np

from .footprint_geom import _rotate2
from .quench_board import Pose, RepairBoard
from .quench_legality import Box, Legality, _shift, box_gap, box_line_distance

_EPS = 1e-6


@dataclass(frozen=True)
class Weights:
    """KiCadRoutingTools' defaults for its loop."""
    step_mm: float = 0.5
    length: float = 0.3                 # per mm of ratsnest
    crossing: float = 30.0              # per pair of crossing ratsnest lines
    failed_net: float = 3.0             # a net the router left open counts this often
    # room round a part: base + coef * sqrt(pads), per part of a pair
    halo_base_mm: float = 0.5
    halo_coef_mm: float = 0.15
    halo: float = 2.0                   # per mm² of what is missing of it
    edge_halo_mm: float = 2.0
    edge: float = 2.0
    min_gain_per_mm: float = 0.1        # a move must pay for its distance
    turn_mm: float = 0.5                # and a turn for this much of one
    max_passes: int = 10


@dataclass
class QuenchReport:
    poses: dict[str, Pose]
    moves: list[dict] = field(default_factory=list)
    cost_before: float = 0.0
    cost_after: float = 0.0
    passes: int = 0
    cut_short: bool = False             # the clock ended the search


# --- the ratsnest -----------------------------------------------------------

def spanning_lines(pts: np.ndarray) -> np.ndarray:
    """The shortest tree over each of ``n`` point sets, ``(n, k, 2)`` in and
    ``(n, k - 1, 4)`` lines out (Prim, all sets in step)."""
    n, k, _ = pts.shape
    rows = np.arange(n)
    done = np.zeros((n, k), bool)
    done[:, 0] = True
    dist = np.hypot(pts[..., 0] - pts[:, :1, 0], pts[..., 1] - pts[:, :1, 1])
    link = np.zeros((n, k), int)
    out = np.empty((n, k - 1, 4))
    for i in range(k - 1):
        nxt = np.argmin(np.where(done, np.inf, dist), axis=1)
        done[rows, nxt] = True
        new = pts[rows, nxt]
        out[:, i, :2], out[:, i, 2:] = pts[rows, link[rows, nxt]], new
        d = np.hypot(pts[..., 0] - new[:, None, 0], pts[..., 1] - new[:, None, 1])
        closer = d < dist
        dist, link = np.where(closer, d, dist), np.where(closer, nxt[:, None], link)
    return out


def crossings(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Do the lines ``x1 y1 x2 y2`` of ``a`` and ``b`` cross? Broadcasts over the leading
    axes; lines that only touch do not cross."""
    def side(p, q, r):
        return ((q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]))

    a1, a2 = (a[..., 0], a[..., 1]), (a[..., 2], a[..., 3])
    b1, b2 = (b[..., 0], b[..., 1]), (b[..., 2], b[..., 3])
    return ((side(a1, a2, b1) * side(a1, a2, b2) < -_EPS)
            & (side(b1, b2, a1) * side(b1, b2, a2) < -_EPS))


# --- the cost ---------------------------------------------------------------

class QuenchState:
    def __init__(self, board: RepairBoard, *, movable: Collection[str],
                 failed_nets: Collection[str] = (), weights: Weights | None = None):
        self.w = weights or Weights()
        self.board = board
        self.poses: dict[str, Pose] = board.poses
        self.legality = Legality(board, self.poses)
        parts = board.placed.parts
        # most pads first: the small parts then settle round the big ones
        self.movable = sorted((r for r in movable if r in parts),
                              key=lambda r: (-self._wired(r), r))
        self.nets: dict[str, list[tuple[str, tuple[float, float]]]] = {}
        for ref, part in parts.items():
            for p in part.pads:
                if p.net:
                    self.nets.setdefault(p.net, []).append((ref, p.copper_local_at))
        self.nets = {n: pads for n, pads in self.nets.items() if len(pads) >= 2}
        self.weight = {n: self.w.failed_net if n in failed_nets else 1.0 for n in self.nets}
        self.of_part = {r: sorted({p.net for p in part.pads} & set(self.nets))
                        for r, part in parts.items()}
        self.halo = {r: self.w.halo_base_mm + self.w.halo_coef_mm * math.sqrt(self._wired(r))
                     for r in parts}
        self.lines = {n: self._lines(n, {}, 1)[0] for n in self.nets}

    def _wired(self, ref: str) -> int:
        return sum(1 for p in self.board.placed.parts[ref].pads if p.net)

    def _lines(self, net: str, moved: dict[str, tuple], n: int) -> np.ndarray:
        """The net's ratsnest with the parts of ``moved`` at ``(xs, ys, rot)``."""
        pts = np.empty((n, len(self.nets[net]), 2))
        for i, (ref, at) in enumerate(self.nets[net]):
            x, y, rot = moved.get(ref) or self.poses[ref]
            dx, dy = _rotate2(*at, rot)
            pts[:, i, 0], pts[:, i, 1] = x + dx, y + dy
        return spanning_lines(pts)

    def net_cost(self, moved: dict[str, tuple], n: int) -> np.ndarray:
        """Length and crossings of every net the ``moved`` parts are on, at each of ``n``
        candidates. The other nets do not change, so their own share is left out."""
        nets = sorted({net for r in moved for net in self.of_part[r]})
        cost = np.zeros(n)
        if not nets:
            return cost
        mine = [self._lines(net, moved, n) for net in nets]
        for net, ln in zip(nets, mine, strict=True):
            length = np.hypot(ln[..., 2] - ln[..., 0], ln[..., 3] - ln[..., 1]).sum(axis=1)
            cost += self.w.length * self.weight[net] * length
        for i, net in enumerate(nets):
            wide = np.concatenate([np.zeros((n, 0, 4)), *mine[i + 1:]], axis=1)
            share = np.array([max(self.weight[net], self.weight[o])
                              for o, ln in zip(nets[i + 1:], mine[i + 1:], strict=True)
                              for _ in range(ln.shape[1])])
            if len(share):
                hit = crossings(mine[i][:, :, None], wide[:, None])
                cost += self.w.crossing * (hit * share).sum(axis=(1, 2))
        rest = [o for o in self.lines if o not in set(nets)]
        if rest:
            fixed = np.concatenate([self.lines[o] for o in rest])
            other = np.concatenate([np.full(len(self.lines[o]), self.weight[o]) for o in rest])
            for net, ln in zip(nets, mine, strict=True):
                share = np.maximum(other, self.weight[net])
                hit = crossings(ln[:, :, None], fixed[None, None])
                cost += self.w.crossing * (hit * share).sum(axis=(1, 2))
        return cost

    def room_cost(self, ref: str, xs, ys, rot: float, exclude: Collection[str] = ()) -> np.ndarray:
        """What is missing of the room a part wants round itself: to its neighbours on the
        same side (or to any, for a part with drilled pads) and to the board's edge."""
        legal = self.legality
        yard = _shift(legal.local_courtyard(ref, rot), xs, ys)
        cost = np.zeros(len(xs))
        part = legal.part(ref)
        near: list[Box] = []
        want: list[float] = []
        for other, o in self.board.placed.parts.items():
            if other == ref or other in exclude or other in legal.frames:
                continue
            if o.side == part.side or o.through_hole or part.through_hole:
                near.append(legal.courtyard(other))
                want.append(self.halo[ref] + self.halo[other])
        if near and ref not in legal.frames:
            short = np.maximum(np.array(want) - box_gap(yard, np.array(near)), 0.0)
            cost += self.w.halo * (short ** 2).sum(axis=1)
        x0, y0, x1, y1 = legal.outline
        if legal._walls:
            lines = np.concatenate(legal._walls)
            gaps = [box_line_distance(yard, lines).min(axis=1)]
        else:
            gaps = [yard[:, 0] - x0, yard[:, 1] - y0, x1 - yard[:, 2], y1 - yard[:, 3]]
        for gap in gaps:
            short = np.maximum(self.w.edge_halo_mm - np.maximum(gap, 0.0), 0.0)
            cost += self.w.edge * short ** 2
        return cost

    def cost(self, ref: str, xs, ys, rot: float) -> np.ndarray:
        out = np.empty(len(xs))
        for i in range(0, len(xs), 512):          # bounds the crossing arrays
            x, y = xs[i:i + 512], ys[i:i + 512]
            out[i:i + 512] = (self.net_cost({ref: (x, y, rot)}, len(x))
                              + self.room_cost(ref, x, y, rot))
        return out

    def pair_cost(self, a: str, pa: Pose, b: str, pb: Pose) -> float:
        def one(p: Pose):
            return np.array([p[0]]), np.array([p[1]]), p[2]
        return float(self.net_cost({a: one(pa), b: one(pb)}, 1)[0]
                     + self.room_cost(a, *one(pa), (b,))[0]
                     + self.room_cost(b, *one(pb), (a,))[0])

    def total(self) -> float:
        """The whole board's cost; for the report, not for the search."""
        nets = list(self.lines)
        cost = 0.0
        for i, net in enumerate(nets):
            ln = self.lines[net]
            cost += self.w.length * self.weight[net] * float(
                np.hypot(ln[:, 2] - ln[:, 0], ln[:, 3] - ln[:, 1]).sum())
            for o in nets[i + 1:]:
                cost += self.w.crossing * max(self.weight[net], self.weight[o]) * float(
                    crossings(ln[:, None], self.lines[o][None]).sum())
        return cost

    def move(self, poses: dict[str, Pose]) -> None:
        self.poses.update(poses)          # the same dict the legality rules read
        for net in {n for r in poses for n in self.of_part[r]}:
            self.lines[net] = self._lines(net, {}, 1)[0]


# --- the moves --------------------------------------------------------------

def offsets(cap_mm: float, step_mm: float) -> tuple[np.ndarray, np.ndarray]:
    """The grid of offsets no longer than ``cap_mm``, the zero offset among them."""
    n = int(cap_mm / step_mm + 1e-9)
    k = np.arange(-n, n + 1) * step_mm
    dx, dy = (g.ravel() for g in np.meshgrid(k, k, indexing="ij"))
    keep = np.hypot(dx, dy) <= cap_mm + 1e-9
    return dx[keep], dy[keep]


def turns(rot: float) -> list[float]:
    """A part's own angle and the three quarter turns from it."""
    return [round((rot % 90.0) + q, 6) % 360.0 for q in (0.0, 90.0, 180.0, 270.0)]


def best_nudge(state: QuenchState, ref: str, seed: Pose, cap_mm: float) -> dict | None:
    """The cheapest legal pose of ``ref`` within ``cap_mm`` of ``seed``, or ``None`` when
    none beats the current one by enough to pay for the way there."""
    x, y, rot = state.poses[ref]
    now = float(state.cost(ref, np.array([x]), np.array([y]), rot)[0])
    dx, dy = offsets(cap_mm, state.w.step_mm)
    xs, ys = seed[0] + dx, seed[1] + dy
    best: tuple[float, Pose] | None = None
    for turn in turns(rot):
        ok = state.legality.legal(ref, xs, ys, turn)
        if not ok.any():
            continue
        cost = state.cost(ref, xs[ok], ys[ok], turn)
        i = int(np.argmin(cost))                   # the first of equals: order is fixed
        if best is None or cost[i] < best[0] - _EPS:
            best = (float(cost[i]), (float(xs[ok][i]), float(ys[ok][i]), turn))
    if best is None:
        return None
    pose = best[1]
    turned = abs((pose[2] - rot + 180.0) % 360.0 - 180.0) > _EPS
    way = math.dist(pose[:2], (x, y)) + (state.w.turn_mm if turned else 0.0)
    if now - best[0] <= _EPS + state.w.min_gain_per_mm * way:
        return None
    return {"kind": "turn" if turned else "nudge", "refs": [ref], "gain": now - best[0],
            "poses": {ref: pose}}


def swap_pairs(state: QuenchState, seeds: dict[str, Pose],
               cap_mm: float) -> Iterator[tuple[str, str]]:
    """Movable parts of one footprint, each within ``cap_mm`` of where the other began."""
    groups: dict[tuple, list[str]] = {}
    for ref in sorted(state.movable):
        part = state.legality.part(ref)
        groups.setdefault((part.footprint, part.side), []).append(ref)
    for _key, refs in sorted(groups.items()):
        for i, a in enumerate(refs):
            for b in refs[i + 1:]:
                if (math.dist(state.poses[b][:2], seeds[a][:2]) <= cap_mm + 1e-9
                        and math.dist(state.poses[a][:2], seeds[b][:2]) <= cap_mm + 1e-9):
                    yield a, b


def best_swap(state: QuenchState, a: str, b: str) -> dict | None:
    pa, pb = state.poses[a], state.poses[b]
    if not state.legality.can_swap(a, b):
        return None
    gain = state.pair_cost(a, pa, b, pb) - state.pair_cost(a, pb, b, pa)
    if gain <= _EPS + state.w.min_gain_per_mm * 2.0 * math.dist(pa[:2], pb[:2]):
        return None
    return {"kind": "swap", "refs": [a, b], "gain": gain, "poses": {a: pb, b: pa}}


def quench(board: RepairBoard, *, movable: Collection[str], failed_nets: Collection[str] = (),
           cap_mm: float = 3.0, swap_cap_mm: float | None = None,
           weights: Weights | None = None, deadline: float | None = None) -> QuenchReport:
    """Move ``movable`` parts of ``board`` until no move helps. ``cap_mm`` bounds how far a
    part may end from where it is now, ``swap_cap_mm`` (default: the same) how far a swap may
    take it. ``deadline`` is a :func:`time.monotonic` value; a search it ends returns what it
    has, marked ``cut_short``."""
    state = QuenchState(board, movable=movable, failed_nets=failed_nets, weights=weights)
    seeds = dict(state.poses)
    swap_cap = cap_mm if swap_cap_mm is None else min(swap_cap_mm, cap_mm)
    report = QuenchReport(state.poses, cost_before=state.total())

    def late() -> bool:
        report.cut_short = deadline is not None and time.monotonic() > deadline
        return report.cut_short

    def take(move: dict | None) -> bool:
        if move is None:
            return False
        state.move(move["poses"])
        report.moves.append({"kind": move["kind"], "refs": move["refs"],
                             "gain": round(move["gain"], 3)})
        return True

    for _ in range(state.w.max_passes):
        before = len(report.moves)
        for ref in state.movable:
            if late():
                break
            take(best_nudge(state, ref, seeds[ref], cap_mm))
        for a, b in swap_pairs(state, seeds, swap_cap):
            if report.cut_short or late():
                break
            take(best_swap(state, a, b))
        report.passes += 1
        if report.cut_short or len(report.moves) == before:
            break
    report.poses = {r: p for r, p in state.poses.items() if p != seeds[r]}
    report.cost_after = state.total()
    return report
