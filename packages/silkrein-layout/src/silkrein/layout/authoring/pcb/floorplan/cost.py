"""The state of a floorplan and its cost, kept up to date move by move.

    hard   courtyards overlapping, area off the board or in a keepout, a brief's distance or
           region broken
    soft   weighted ratsnest, the links of :mod:`.intents`, ratsnest crossings, copper-free
           lanes in front of chip pins, room to route around a chip

Millimetres throughout, so the weights read as "this is worth N mm of signal track".
"""

from __future__ import annotations

import math
from dataclasses import replace
from functools import cached_property
from itertools import pairwise

import numpy as np

from ..footprint_geom import _rotate2
from ..placement_board import _strip
from .brief import MET_MM, corners, corners_at, keepout_name, standing
from .drawn import Shape, gap, rect
from .edges import RASTER, Edge, Map
from .intents import (
    Netlist,
    all_links,
    bridge_pads,
    counted_pins,
    is_chip,
    isolated_sides,
    net_weights,
    noisy_and_quiet,
    switch_nodes,
    unmeasured,
)
from .joined import joined_sides
from .problem import COURTYARD_MM, GAP_MM
from .shapes import covered, turned

W = {
    "overlap": 40.0,
    "off_board": 25.0,
    "brief": 20.0,
    "over_limit": 4.0,
    "crossing": 3.0,
    "lane": 2.5,
    "room": 2.0,
    "escape": 5.0,
    "noise": 3.0,
    "barrier": 6.0,
}
LANE_MM = 1.3
#: The hair by which a part may touch a cell of the map (:meth:`Forbidden.area`).
KEEPOUT_MET_MM = 0.015
#: The parts of a group are together when no more than this lies between one and the next.
GROUP_GAP_MM = 3.0
#: The empty box of a part with nothing there.
NOWHERE = 1e6
NOTHING = ((NOWHERE, NOWHERE, -NOWHERE, -NOWHERE),)
MAX_ROOM_MM = 3.0
#: What a chip's own capacitors and resistors leave free in front of its pins, at the most, when the
#: board has room: the tracks of the other pins have to get out between them.
MAX_ESCAPE_MM = 2.0
#: A via and its clearance: pins closer together than this cannot each have one beside it.
VIA_PITCH_MM = 0.8
#: What the two sides of an isolation barrier keep between them unless the brief says more.
ISOLATION_MM = 6.0
#: On a board with room, parts that do not belong together keep up to this much more apart.
SPREAD_MM = 0.6


def _points_inside(poly, xs, ys):
    inside = np.zeros(xs.shape, bool)
    for (x0, y0), (x1, y1) in zip(poly, [*poly[1:], poly[0]], strict=True):
        if y0 == y1:
            continue
        cond = (y0 > ys) != (y1 > ys)
        inside ^= cond & (xs < (x1 - x0) * (ys - y0) / (y1 - y0) + x0)
    return inside


def _cells_crossed(poly, xs, ys):
    """The cells the polygon's sides pass through, by more than a hair: with those whose centre is
    inside it, every cell it touches, however thin it is and wherever its sides lie."""
    half, hit = RASTER / 2 - 1e-6, np.zeros(xs.shape, bool)
    for a, b in pairwise([*poly, poly[0]]):
        start, end = np.zeros(xs.shape), np.ones(xs.shape)
        for p, d, mid in ((a[0], b[0] - a[0], xs), (a[1], b[1] - a[1], ys)):
            if abs(d) < 1e-9:
                end[np.abs(mid - p) > half] = -1.0
                continue
            u, v = (mid - half - p) / d, (mid + half - p) / d
            start, end = np.maximum(start, np.minimum(u, v)), np.minimum(end, np.maximum(u, v))
        hit |= start <= end
    return hit


class Forbidden(Map):
    """Area of a rectangle that is not usable board, in O(1): off the outline (or closer to it than
    copper may be), in a cutout or in a keepout of its side. Everything beyond the map is off the
    board."""

    def __init__(self, problem, keepouts=(), side="F"):
        super().__init__(problem)
        xs, ys = self.xs, self.ys
        # a courtyard keeps about COURTYARD_MM round the copper; what it does is for Edge to see
        inset = max(0.0, problem.edge_clearance - COURTYARD_MM)
        good = np.ones(xs.shape, bool)
        for dx, dy in ((0, 0), (inset, 0), (-inset, 0), (0, inset), (0, -inset)):
            good &= _points_inside(problem.outline, xs + dx, ys + dy)
        # a cutout is a milled edge like the outline
        round_it = [(x, y) for x in (-inset, 0, inset) for y in (-inset, 0, inset)]
        milled = [[(x + dx, y + dy) for x, y in c] for c in problem.cutouts for dx, dy in round_it]
        back = side == "B" and problem.keepouts_back is not None
        for poly in (*milled, *(problem.keepouts_back if back else problem.keepouts), *keepouts):
            good &= ~(_points_inside(poly, xs, ys) | _cells_crossed(poly, xs, ys))
        for a, b in (ab for line in problem.lines for ab in pairwise(line)):
            wide = _strip(a, b, max(inset, 0.05) - 1e-3)
            good &= ~(_points_inside(wide, xs, ys) | _cells_crossed(wide, xs, ys))
        self.fill(good)


class Art(Map):
    """Area of a rectangle that lies on copper art, wherever the board ends."""

    beyond = False

    def __init__(self, problem, art):
        super().__init__(problem)
        good = np.ones(self.xs.shape, bool)
        for poly in art:
            good &= ~(
                _points_inside(poly, self.xs, self.ys) | _cells_crossed(poly, self.xs, self.ys)
            )
        self.fill(good)


def room_mm(part, nl, layers: int, pitch: float) -> float:
    """The width a chip's own signals need to turn beside it: tracks per side times the pitch,
    shared by the two outer layers."""
    if not is_chip(part):
        return 0.0
    signals = len(
        {p.net for p in part.pads if p.net and p.net not in nl.ground and p.net not in nl.supply}
    )
    return min(MAX_ROOM_MM, max(0.5, signals / 4 * pitch / (2 if layers <= 2 else 3)))


def escape_mm(part, nl) -> float:
    """How deep a fine-pitched chip's busiest row of pins has to fan out until each signal has room
    for a via: the pins spread at 45 degrees (as in :func:`..pin_order.escape_gap_mm`). None for a
    switching regulator: the loops through its capacitors matter more than its few signals."""
    if not is_chip(part) or {q.net for q in part.pads} & set(switch_nodes(nl)):
        return 0.0
    rows: dict[tuple, list] = {}
    for q in part.pads:
        if q.net and q.net not in nl.ground and q.net not in nl.supply:
            flat = q.w >= q.h
            rows.setdefault((flat, round(q.x if flat else q.y, 1)), []).append(q.y if flat else q.x)
    deep = 0.0
    for at in map(sorted, rows.values()):
        pitch = min((b - a for a, b in pairwise(at) if b - a > 0.01), default=VIA_PITCH_MM)
        deep = max(deep, len(at) * (VIA_PITCH_MM - pitch) / 2)
    return min(MAX_ESCAPE_MM, deep)


class State:
    def __init__(self, problem, brief, declared=None, weights=None, hold=()):
        self.problem, self.brief = problem, brief
        self.w = {**W, **(weights or {})}
        self.parts = problem.parts
        self.index = {p.ref: i for i, p in enumerate(self.parts)}
        n = self.n = len(self.parts)
        self.nl = nl = Netlist(problem)
        self.links = all_links(nl, declared)
        self.at = np.array([p.at for p in self.parts], float)
        self.rot = [p.rot % 360 for p in self.parts]
        self.turns: list[dict] = [{} for _ in self.parts]
        self.copper_boxes: dict[tuple[int, float], tuple[float, ...]] = {}
        self.rects = np.zeros((n, 4))
        # what each part takes of its own side, of the other side, and what it bars to others
        self.solids = _Shapes([p.solids for p in self.parts])
        self.tails = _Shapes([p.tails for p in self.parts])
        self.bars = _Shapes([[p.bars] if p.bars else [] for p in self.parts])
        self.bars_behind = _Shapes([[p.bars_behind] if p.bars_behind else [] for p in self.parts])
        self.bounds = _Shapes([p.bounds for p in self.parts])
        self.bounds_behind = _Shapes([p.bounds_behind for p in self.parts])
        self.copper = _Shapes([p.copper for p in self.parts])
        self.kinds = (
            self.solids,
            self.tails,
            self.bars,
            self.bars_behind,
            self.bounds,
            self.bounds_behind,
            self.copper,
        )
        self.barred = any(p.bars or p.bars_behind for p in self.parts)
        # a courtyard on the back of a front part: two of those meet there as well
        self.backed = any(
            covered([*p.solids, *p.tails]) > covered(p.solids) + 1e-3 for p in self.parts
        )
        keep = [corners(_there(k["rect_mm"], problem)) for k in brief.keepouts]
        sides = {s: Forbidden(problem, keep, s) for s in sorted({p.side for p in self.parts})}
        self.forbidden = [sides[p.side] for p in self.parts]
        self.edge = Edge(problem)
        # leads stand on nothing that is drawn in copper where they come out
        art = {s: Art(problem, shapes) for s, shapes in problem.art.items() if shapes}
        self.lands_on = [art.get("F" if p.side == "B" else "B") for p in self.parts]
        self.held = {self.index[r] for r in (*brief.fixed, *hold, *problem.stuck)}
        self._pads()
        self._pairs()
        self._nets(weights or {})
        self._link_arrays()
        self._rules()
        for i in range(n):
            self._refresh(i)
        self.edges = np.zeros((self.slots, 4))
        for k in range(len(self.net_pads)):
            self._mst(k)
        self.cross = self._cross_rows(np.arange(self.slots))

    # ── fixed data ────────────────────────────────────────────────────────
    def _pads(self):
        """Every pad gets a row; a part's rows are ``pad0[i]:pad0[i + 1]``."""
        self.pad0 = np.cumsum([0] + [len(p.pads) for p in self.parts]).tolist()
        self.pads = np.zeros((self.pad0[-1], 2))
        lanes = []
        for i, p in enumerate(self.parts):
            if not is_chip(p):
                continue
            x0, y0 = min(q.x for q in p.pads), min(q.y for q in p.pads)
            x1, y1 = max(q.x for q in p.pads), max(q.y for q in p.pads)
            for q in p.pads:
                if not q.net or q.net in self.nl.ground:
                    continue
                near = [(q.x - x0, -1, 0), (x1 - q.x, 1, 0), (q.y - y0, 0, -1), (y1 - q.y, 0, 1)]
                gap, dx, dy = min(
                    near, key=lambda t: (round(t[0], 3), -abs(t[1] * q.w + t[2] * q.h))
                )
                if gap < 0.3:
                    half = (q.w if dx else q.h) / 2
                    lanes.append(
                        (i, q.net, q.x + dx * (half + LANE_MM / 2), q.y + dy * (half + LANE_MM / 2))
                    )
        self.lane_part = np.array([r[0] for r in lanes], int)
        self.lane_local = [(r[2], r[3]) for r in lanes]
        self.lane_xy = np.zeros((len(lanes), 2))
        self.lane_rows = [np.flatnonzero(self.lane_part == i) for i in range(self.n)]
        has = [{q.net for q in p.pads if q.net} for p in self.parts]
        self.lane_foreign = np.array(
            [[r[1] not in has[j] and j != r[0] for j in range(self.n)] for r in lanes], float
        ).reshape(len(lanes), self.n)

    def _turn(self, i: int, rot: float) -> tuple:
        """Pad offsets, box, lane offsets, and the shapes on this side, on the other, barred to
        others here, barred to them there, to be on the board on either side and of copper, of
        part ``i`` at ``rot``, kept."""
        rot = round(rot % 360, 3)
        got = self.turns[i].get(rot)
        if got is None:
            p = self.parts[i]
            pads = np.array([_rotate2(q.x, q.y, rot) for q in p.pads], float).reshape(-1, 2)
            lanes = np.array(
                [_rotate2(*self.lane_local[k], rot) for k in self.lane_rows[i]], float
            ).reshape(-1, 2)
            got = self.turns[i][rot] = (
                pads,
                _turned(p.box, rot),
                lanes,
                *(kind.turned(i, rot) for kind in self.kinds),
            )
        return got

    def _copper_box(self, i, rot):
        """The box of the part's copper round its own origin, kept."""
        got = self.copper_boxes.get((i, rot))
        if got is None:
            c = self._turn(i, rot)[-1]
            got = (*c[:, :2].min(0).tolist(), *c[:, 2:].max(0).tolist())
            self.copper_boxes[i, rot] = got
        return got

    def _pairs(self):
        """Which parts can collide, and the gap each pair should keep."""
        side = np.array([p.side for p in self.parts])
        far = np.array([bool(p.tails or p.bars_behind) for p in self.parts], bool)
        held = np.isin(np.arange(self.n), list(self.held))
        self.across = side[:, None] != side[None]
        self.meet = ~(held[:, None] & held[None]) & (~self.across | far[:, None] | far[None])
        np.fill_diagonal(self.meet, False)
        self.two_sided = bool((self.across & self.meet).any())
        x0, y0, x1, y1 = self.problem.rect
        full = sum(p.area for p in self.parts) / max((x1 - x0) * (y1 - y0), 1e-9)
        spare = min(1.0, max(0.0, (0.75 - full) / 0.35))
        gap = GAP_MM + SPREAD_MM * spare
        room = [
            room_mm(p, self.nl, self.problem.layers, self.problem.track_pitch) for p in self.parts
        ]
        self.room = np.array(
            [[max(gap, room[i], room[j]) for j in range(self.n)] for i in range(self.n)]
        )
        self.room_w = np.full((self.n, self.n), self.w["room"])
        escape = [spare * escape_mm(p, self.nl) for p in self.parts]
        for ln in self.links:
            i, j = self.index[ln.a[0]], self.index[ln.b[0]]
            near = max(escape[i], escape[j])
            self.room[i, j] = self.room[j, i] = max(near, min(gap, 2 * GAP_MM))
            if near:
                self.room_w[i, j] = self.room_w[j, i] = self.w["escape"]

    def _nets(self, extra):
        weights = net_weights(self.nl)
        boost = extra.get("nets", {})
        linked = {ln.a[0] for ln in self.links}
        pins = {n: counted_pins(self.nl, n, linked) for n in self.nl.nets if n in weights}
        self.net_names = [n for n in pins if len(pins[n]) > 1]
        self.net_w = [weights[n] * boost.get(n, 1.0) for n in self.net_names]
        self.net_pads = [
            np.array([self.pad0[self.index[r]] + k for r, k in pins[n]]) for n in self.net_names
        ]
        self.slot0 = np.cumsum([0] + [len(p) - 1 for p in self.net_pads]).tolist()
        self.slots = self.slot0[-1]
        self.slot_net = np.repeat(
            np.arange(len(self.net_pads)), [len(p) - 1 for p in self.net_pads]
        )
        self.slot_w = np.array(
            [0.5 if self.net_names[k] in self.nl.supply else 1.0 for k in self.slot_net]
        )
        self.of_part: list[list[int]] = [[] for _ in range(self.n)]
        for k, name in enumerate(self.net_names):
            for i in sorted({self.index[r] for r, _ in pins[name]}):
                self.of_part[i].append(k)
        self.net_len = [0.0] * len(self.net_pads)

    def _link_arrays(self):
        def row(at):
            return self.pad0[self.index[at[0]]] + at[1]

        self.la = np.array([row(ln.a) for ln in self.links], int)
        self.lb = np.array([row(ln.b) for ln in self.links], int)
        self.lw = np.array([ln.weight for ln in self.links], float)
        self.lmax = np.array([ln.limit_mm or 1e9 for ln in self.links], float)
        self.links_of = [
            np.array(
                [
                    k
                    for k, ln in enumerate(self.links)
                    if self.index[ln.a[0]] == i or self.index[ln.b[0]] == i
                ],
                int,
            )
            for i in range(self.n)
        ]

    def _rules(self):
        """The brief's rows as ``(parts, function -> mm broken)``, and the noise pairs."""
        self.rules: list[tuple[set[int], str, object]] = []
        for row in self.brief.regions:
            r = _there(row["rect_mm"], self.problem)
            for ref in row["refs"]:
                i = self.index[ref]
                self.rules.append(
                    ({i}, f"region: {ref}", lambda i=i, r=r: _outside(self._box(i), r))
                )
        for key, field, sign in (("near", "max_mm", 1), ("apart", "min_mm", -1)):
            for row in getattr(self.brief, key):
                a, b = self._ends(row["a"]), self._ends(row["b"])
                self.rules.append(
                    (
                        {a[0], b[0]},
                        f"{key}: {row['a']} - {row['b']} {row[field]:g} mm",
                        lambda a=a, b=b, m=row[field], s=sign: max(0.0, s * (self._gap(a, b) - m)),
                    )
                )
        for row in self.brief.group:
            ids = [self.index[r] for r in row["refs"]]
            self.rules.append(
                (
                    set(ids),
                    f"group: {', '.join(row['refs'])}",
                    lambda ids=ids: max(0.0, _widest_gap(self.rects[ids].tolist()) - GROUP_GAP_MM),
                )
            )
        self.rules_of = [[k for k, r in enumerate(self.rules) if i in r[0]] for i in range(self.n)]
        #: How far apart two parts want to be, courtyard to courtyard; 0: no matter.
        self.keep = np.zeros((self.n, self.n))
        for a, b, mm in noisy_and_quiet(self.nl):
            i, j = self.index[a], self.index[b]
            self.keep[i, j] = self.keep[j, i] = mm
        sides = isolated_sides(self.nl)
        for a, one in sides.items():
            for b, other in sides.items():
                if one != other:
                    i, j = self.index[a], self.index[b]
                    self.keep[i, j] = max(self.keep[i, j], ISOLATION_MM)
        self.keeps = self.keep.any(1).tolist()
        self.sides = sides
        #: The parts of each side, and the pads by which a part that bridges the barrier meets it.
        self.side_of = np.array([sides.get(p.ref, -1) for p in self.parts])
        self.bridges = [
            (
                self.index[r],
                {t: [self.pad0[self.index[r]] + k for k in pads] for t, pads in e.items()},
            )
            for r, e in bridge_pads(self.nl, sides).items()
        ]
        self.across_pads = _BridgePads(self) if self.bridges else None

    @cached_property
    def barrier_notes(self) -> dict:
        """What :func:`isolation` says beside the distance: who is not measured, who is no barrier.
        Only a report reads it, so a search does not pay for it."""
        notes = {"not_measured": unmeasured(self.nl), "joined": joined_sides(self.nl)}
        return {k: v for k, v in notes.items() if v}

    def _ends(self, name):
        ref, _, num = name.partition(".")
        i = self.index[ref]
        return i, [
            self.pad0[i] + k for k, p in enumerate(self.parts[i].pads) if num in (p.num, "*")
        ] if num else None

    def _gap(self, a, b) -> float:
        pa, pb = (self.pads[e[1]] if e[1] else self.at[[e[0]]] for e in (a, b))
        return float(np.sqrt(((pa[:, None] - pb[None]) ** 2).sum(2)).min())

    # ── moving ────────────────────────────────────────────────────────────
    def _refresh(self, i):
        pads, box, lanes, *shapes = self._turn(i, self.rot[i])
        at = self.at[i]
        twice = np.concatenate((at, at))
        for kind, local in zip(self.kinds, shapes, strict=True):
            kind.put(i, local + twice)
        self.pads[self.pad0[i] : self.pad0[i + 1]] = pads + at
        self.rects[i] = box + twice
        if len(lanes):
            self.lane_xy[self.lane_rows[i]] = lanes + at

    def _mst(self, k):
        """The net's shortest tree (Prim), into its slots."""
        pts = self.pads[self.net_pads[k]]
        s0, m = self.slot0[k], len(pts)
        if m <= 7:
            self.net_len[k], rows = _small_tree(pts.tolist())
            self.edges[s0 : s0 + m - 1] = rows
            return
        d = np.sqrt(((pts[:, None] - pts[None]) ** 2).sum(2)).round(4)
        best, frm = d[0].copy(), np.zeros(m, int)
        best[0], total = np.inf, 0.0
        done = np.zeros(m, bool)
        done[0] = True
        for e in range(m - 1):
            j = int(best.argmin())
            total += float(best[j])
            self.edges[s0 + e, :2], self.edges[s0 + e, 2:] = pts[frm[j]], pts[j]
            done[j] = True
            closer = d[j] < best
            closer &= ~done
            best[closer], frm[closer] = d[j][closer], j
            best[j] = np.inf
        self.net_len[k] = total

    def _cross_rows(self, rows):
        a, e = self.edges[rows], self.edges
        ax, ay, bx, by = (a[:, c, None] for c in range(4))
        cx, cy, dx, dy = (e[None, :, c] for c in range(4))
        ux, uy, vx, vy = bx - ax, by - ay, dx - cx, dy - cy
        s1 = ux * (cy - ay) - uy * (cx - ax)
        s2 = ux * (dy - ay) - uy * (dx - ax)
        s3 = vx * (ay - cy) - vy * (ax - cx)
        s4 = vx * (by - cy) - vy * (bx - cx)
        hit = (
            (s1 * s2 < -1e-9)
            & (s3 * s4 < -1e-9)
            & (self.slot_net[rows, None] != self.slot_net[None])
        )
        return hit * self.slot_w[rows, None] * self.slot_w[None]

    # ── cost ──────────────────────────────────────────────────────────────
    def _depths(self, i):
        """How far part ``i`` reaches into every other part. Two parts on different sides meet only
        where the leads of one come out under the body of the other."""
        mine = self.solids.of(i)
        deep = self.solids.reach(mine)
        if self.barred:
            deep = np.maximum(deep, self.bars.reach(mine))
            deep = np.maximum(deep, self.solids.reach(self.bars.of(i)))
        if self.backed:
            deep = np.maximum(deep, self.tails.reach(self.tails.of(i)))
        if self.two_sided:
            other = np.maximum(self.tails.reach(mine), self.solids.reach(self.tails.of(i)))
            if self.barred:
                other = np.maximum(other, self.bars_behind.reach(mine))
                other = np.maximum(other, self.solids.reach(self.bars_behind.of(i)))
            deep = np.where(self.across[i], other, deep)
        return deep

    def _meeting(self, i, shapes, j):
        """``(rectangle of i, rectangle of j)`` for all that may not touch: :meth:`_depths` for
        one pair and shapes of ``i`` that need not be where it is."""
        solids, tails, bars, behind, *_ = shapes
        if self.across[i, j]:
            pairs = [(solids, self.tails), (tails, self.solids)]
            if self.barred:
                pairs += [(solids, self.bars_behind), (behind, self.solids)]
        else:
            pairs = [(solids, self.solids)]
            if self.barred:
                pairs += [(solids, self.bars), (bars, self.solids)]
            if self.backed:
                pairs.append((tails, self.tails))
        return [(a, b) for mine, his in pairs for a in mine.tolist() for b in his.of(j).tolist()]

    def apart(self, i, rot, xs, ys, j):
        """At which of the points is part ``i``, turned ``rot``, clear of part ``j``?"""
        free = np.ones(len(xs), bool)
        for mine, his in self._meeting(i, self._turn(i, rot)[3:], j):
            free &= (
                (xs + mine[0] >= his[2])
                | (xs + mine[2] <= his[0])
                | (ys + mine[1] >= his[3])
                | (ys + mine[3] <= his[1])
            )
        return free

    def _off(self, i) -> float:
        """The area of part ``i`` that is not on usable board."""
        off = sum(map(self.forbidden[i].area, self.bounds.of(i).tolist()))
        x, y = self.at[i].tolist()
        x0, y0, x1, y1 = self._copper_box(i, self.rot[i])
        if self.edge.area((x0 + x, y0 + y, x1 + x, y1 + y)):
            off += self.edge.off(self.copper.of(i))
        if self.lands_on[i] is not None and self.parts[i].tails:
            off += sum(map(self.lands_on[i].area, self.bounds_behind.of(i).tolist()))
        return off

    def _bodies(self, ids) -> float:
        r, w, total = self.rects, self.w, 0.0
        for n, i in enumerate(ids):
            deep = self._depths(i)
            close = self.meet[i] & (deep > -self.room[i])
            for j in ids[:n]:
                close[j] = False
            depth = deep[close]
            if len(depth):
                hard = depth > 1e-6
                if hard.any():
                    # the long side counts too: two headers on one edge part by sliding
                    wide = np.maximum(0.0, np.maximum(*_into(r[close][hard], r[i])))
                    total += w["overlap"] * float((depth[hard] + 0.5 + 0.2 * wide).sum())
                total += float((self.room_w[i][close] * (depth + self.room[i][close])).sum())
            off = 0.0 if i in self.held else self._off(i)
            if off:
                total += w["off_board"] * (off + 0.5)
        return total

    def _lanes(self, ids) -> float:
        if not len(self.lane_xy):
            return 0.0
        r, total = self.rects, 0.0
        for i in ids:
            x, y = self.lane_xy[:, 0], self.lane_xy[:, 1]
            on = (x > r[i, 0]) & (x < r[i, 2]) & (y > r[i, 1]) & (y < r[i, 3])
            total += float((on * self.lane_foreign[:, i] * self.meet[i][self.lane_part]).sum())
            rows = self.lane_rows[i]
            if len(rows):
                px, py = x[rows, None], y[rows, None]
                on = (
                    (px > r[None, :, 0])
                    & (px < r[None, :, 2])
                    & (py > r[None, :, 1])
                    & (py < r[None, :, 3])
                )
                hit = on * self.lane_foreign[rows] * self.meet[i]
                hit[:, ids] = 0.0
                total += float(hit.sum())
        return self.w["lane"] * total

    def _links_cost(self, ids) -> float:
        rows = (
            self.links_of[ids[0]]
            if len(ids) == 1
            else np.unique(np.concatenate([self.links_of[i] for i in ids]))
        )
        if not len(rows):
            return 0.0
        d = np.sqrt(((self.pads[self.la[rows]] - self.pads[self.lb[rows]]) ** 2).sum(1))
        return float(
            (self.lw[rows] * (d + self.w["over_limit"] * np.maximum(0, d - self.lmax[rows]))).sum()
        )

    def _rules_cost(self, ids) -> float:
        total = 0.0
        for k in sorted({k for i in ids for k in self.rules_of[i]}):
            broken = self.rules[k][2]()
            total += self.w["brief"] * (broken + 1.0) if broken > MET_MM else 0.0
        for n, i in enumerate(ids):
            if self.keeps[i]:
                short = self.keep[i] - _gaps(self.rects, self.rects[i])
                short[ids[:n]] = 0.0
                total += self.w["noise"] * float(short[short > 0].sum())
        if self.bridges:
            total += self.w["barrier"] * self._turned_round(ids)
            total += self.w["noise"] * self.across_pads.short(self, ids)
        return total

    def _turned_round(self, ids) -> float:
        """How much nearer the parts of one side of a barrier are to the pads a bridging part has
        for the other side than to those it has for theirs, in mm: 0 when it stands the right way
        round and each side keeps to its own half."""
        total, ends = 0.0, {i: _middles(self.pads, e) for i, e in self.bridges}
        mine = np.isin(np.arange(self.n), ids)
        middles = (self.rects[:, :2] + self.rects[:, 2:]) / 2
        for i, of in ends.items():
            others = [(k, o) for k, o in ends.items() if k != i and (mine[i] or mine[k])]
            for t, own in of.items():
                rows = (self.side_of == t) & (True if mine[i] else mine)
                there = [middles[rows], *(o[t][None] for _, o in others if t in o)]
                xy = np.concatenate(there)
                for u, foreign in of.items():
                    if u != t and len(xy):
                        near = np.hypot(*(xy - own).T) - np.hypot(*(xy - foreign).T)
                        total += float(near[near > 0].sum())
        return total

    def _local(self, ids) -> float:
        return self._bodies(ids) + self._lanes(ids) + self._links_cost(ids) + self._rules_cost(ids)

    def cost_of(self, ids) -> float:
        """The share of the cost that moving the parts ``ids`` can change."""
        nets = sorted({k for i in ids for k in self.of_part[i]})
        cost = self._local(ids) + sum(self.net_w[k] * self.net_len[k] for k in nets)
        if nets:
            rows = np.concatenate([np.arange(self.slot0[k], self.slot0[k + 1]) for k in nets])
            cost += self.w["crossing"] * _half(self.cross[rows], rows)
        return cost

    def try_move(
        self,
        poses: dict[int, tuple[float, float, float]],
        limit: float = math.inf,
        before: float | None = None,
    ):
        """Apply ``{part: (x, y, rot)}``; returns ``(change in cost, undo)``. A move that is
        already worse than ``limit`` part-way through is undone: ``(inf, None)``. ``before``: the
        parts' :meth:`cost_of`, when many moves from one place are tried."""
        ids = sorted(poses)
        nets = sorted({k for i in ids for k in self.of_part[i]})
        rows = (
            np.concatenate([np.arange(self.slot0[k], self.slot0[k + 1]) for k in nets])
            if nets
            else None
        )
        old_poses = [(i, self.at[i].copy(), self.rot[i]) for i in ids]
        old_lens = [self.net_len[k] for k in nets]
        if before is None:
            before = self.cost_of(ids)
        old_rows = self.cross[rows] if nets else None
        for i in ids:
            x, y, rot = poses[i]
            # a part that is held is where it was put, not at the nearest 0.01 mm
            self.at[i] = (x, y) if i in self.held else (round(x, 2), round(y, 2))
            self.rot[i] = rot
            self._refresh(i)
        after = self._bodies(ids)
        if after - before <= limit:
            after += self._links_cost(ids) + self._rules_cost(ids) + self._lanes(ids)
        if after - before > limit:
            self.undo((old_poses, None))
            return math.inf, None
        if not nets:
            return after - before, (old_poses, None)
        old_edges = self.edges[rows]
        for k in nets:
            self._mst(k)
        after += sum(self.net_w[k] * self.net_len[k] for k in nets)
        if after - before > limit:
            self.undo((old_poses, (nets, rows, old_edges, old_lens, None)))
            return math.inf, None
        new = self._cross_rows(rows)
        self.cross[rows] = new
        self.cross[:, rows] = new.T
        after += self.w["crossing"] * _half(new, rows)
        return after - before, (old_poses, (nets, rows, old_edges, old_lens, old_rows))

    def poses(self) -> dict[int, tuple[float, float, float]]:
        return {i: (*self.at[i].tolist(), self.rot[i]) for i in range(self.n)}

    def undo(self, token):
        poses, saved = token
        for i, at, rot in poses:
            self.at[i], self.rot[i] = at, rot
            self._refresh(i)
        if saved:
            nets, rows, edges, lens, cross = saved
            self.edges[rows] = edges
            for k, v in zip(nets, lens, strict=True):
                self.net_len[k] = v
            if cross is not None:
                self.cross[rows] = cross
                self.cross[:, rows] = cross.T

    # ── what the placement is like ────────────────────────────────────────
    def total(self) -> float:
        return (
            self._local(list(range(self.n)))
            + sum(w * v for w, v in zip(self.net_w, self.net_len, strict=True))
            + self.w["crossing"] * float(self.cross.sum()) / 2
        )

    def overlaps(self) -> list[tuple[str, str, float]]:
        out = []
        for i in range(self.n):
            depth = self._depths(i)
            out += [
                (self.parts[i].ref, self.parts[j].ref, round(float(depth[j]), 3))
                for j in range(i + 1, self.n)
                if self.meet[i, j] and depth[j] > 1e-6
            ]
        return out

    def off_board(self) -> list[str]:
        return [
            p.ref for i, p in enumerate(self.parts) if i not in self.held and self._off(i) > 0.03
        ]

    def gaps(
        self, i: int, count: int = 40, step: float = 0.5, but=()
    ) -> list[tuple[float, float, float]]:
        """The ``count`` poses nearest to part ``i`` where it fits between the others, those in
        ``but`` aside."""
        x0, y0, x1, y1 = self.problem.rect
        xs, ys = np.meshgrid(np.arange(x0, x1, step), np.arange(y0, y1, step))
        # where a move will put it
        xs, ys = xs.ravel().round(2), ys.ravel().round(2)
        found = []
        for rot in (0.0, 90.0, 180.0, 270.0):
            good = self.fits_at(i, rot, xs, ys, but)
            far = np.hypot(xs[good] - self.at[i, 0], ys[good] - self.at[i, 1]).round(3)
            rots = [rot] * len(far)
            found += zip(far.tolist(), xs[good].tolist(), ys[good].tolist(), rots, strict=True)
        return [p[1:] for p in sorted(found)[:count]]

    def fits_at(self, i: int, rot: float, xs, ys, but=()):
        """At which of the points part ``i``, turned ``rot``, is on the board and clear of every
        part, those in ``but`` aside."""
        fits = np.ones(len(xs), bool)
        for j in np.flatnonzero(self.meet[i]).tolist():
            if j not in but:
                fits &= self.apart(i, rot, xs, ys, j)
        x, y = xs[fits], ys[fits]
        _solids, _tails, *_bars, bounds, behind, copper = self._turn(i, rot)[3:]
        off = sum(self.forbidden[i].areas(x, y, r) for r in bounds.tolist())
        if self.lands_on[i] is not None and self.parts[i].tails:
            off = off + sum(self.lands_on[i].areas(x, y, r) for r in behind.tolist())
        good = off <= 0.03
        good[good] = self.edge.clear(x[good], y[good], copper)
        fits[fits] = good
        return fits

    def broken_rules(self) -> list[dict]:
        return [
            {"constraint": name, "met": bool(mm <= MET_MM), "broken_by_mm": round(float(mm), 2)}
            for _ids, name, fn in self.rules
            for mm in [fn()]
        ]

    def _box(self, i):
        """The box of part ``i``; of a fixed one, without the room a part to be placed gets."""
        p = self.parts[i]
        if p.drawn is None or p.ref not in self.brief.fixed:
            return self.rects[i]
        return p.drawn.box_at((*self.at[i].tolist(), self.rot[i]))

    def _outlines(self, i) -> list[Shape]:
        """All that part ``i`` takes of its own side, turned as it is."""
        p, at, rot = self.parts[i], self.at[i].tolist(), self.rot[i]
        if p.ref in self.brief.fixed:
            return standing(p, (*at, rot))
        return [Shape(corners_at(replace(p, box=one), at, rot)) for one in p.bounds]

    def keepout_rows(self, but=()) -> list[dict]:
        """One row for each keepout of the brief; ``but`` names parts taken as they are."""
        out = []
        for row in self.brief.keepouts:
            there = rect(_there(row["rect_mm"], self.problem))
            deep = max(
                (
                    -gap(one, there)
                    for i, p in enumerate(self.parts)
                    if p.ref not in but
                    for one in self._outlines(i)
                ),
                default=0.0,
            )
            deep = max(deep, 0.0)
            out.append(
                {
                    "constraint": keepout_name(row),
                    "met": bool(deep <= KEEPOUT_MET_MM),
                    "broken_by_mm": round(float(deep), 2),
                }
            )
        return out


class _Shapes:
    """The rectangles of every part in one array, so that all are tested at once."""

    def __init__(self, local):
        self.local = [rects or NOTHING for rects in local]
        self.start = np.cumsum([0] + [len(rects) for rects in self.local])[:-1]
        self.many = len(self.local) != sum(map(len, self.local))
        self.at = np.concatenate([np.array(rects, float) for rects in self.local])

    def turned(self, i, rot):
        """The shapes of part ``i``, turned; one with none keeps the box that is nowhere."""
        local = self.local[i]
        return np.array(local) if local is NOTHING else np.array([_turned(r, rot) for r in local])

    def put(self, i, rects):
        self.at[self.start[i] : self.start[i] + len(rects)] = rects

    def of(self, i):
        return self.at[self.start[i] : self.start[i] + len(self.local[i])]

    def reach(self, rects):
        """How deep the deepest of ``rects`` is in each part; less than 0: how far it is off."""
        deep = np.minimum(*_into(self.at, rects[0]))
        for one in rects[1:]:
            deep = np.maximum(deep, np.minimum(*_into(self.at, one)))
        return np.maximum.reduceat(deep, self.start) if self.many else deep


def _turned(box, rot: float):
    return np.array(turned(box, rot))


def _into(boxes, box):
    return (
        np.minimum(boxes[:, 2], box[2]) - np.maximum(boxes[:, 0], box[0]),
        np.minimum(boxes[:, 3], box[3]) - np.maximum(boxes[:, 1], box[1]),
    )


def _middles(pads, ends) -> dict:
    return {t: pads[rows].mean(0) for t, rows in ends.items()}


class _BridgePads:
    """The pads by which the relays, couplers and isolators of a barrier meet its sides. A part of
    the other side keeps off them, and so does another such part's pad: as far as the two sides of
    the part itself are from each other, for it cannot be better than that, and no more than
    :data:`ISOLATION_MM`."""

    def __init__(self, s: State):
        rows = [(i, t, r) for i, e in s.bridges for t, pads in e.items() for r in pads]
        self.part, self.side, self.row = (np.array(c) for c in zip(*rows, strict=True))
        pads = [s.parts[i].pads[r - s.pad0[i]] for i, _, r in rows]
        self.names = [f"{s.parts[i].ref}.{q.num}" for (i, _, _), q in zip(rows, pads, strict=True)]
        self.half = np.array([(q.w / 2, q.h / 2) for q in pads])
        #: Where the pads of one bridge for one side begin: each such end is charged once.
        ends = list(zip(self.part.tolist(), self.side.tolist(), strict=True))
        self.first = [k for k, e in enumerate(ends) if not k or e != ends[k - 1]]
        same, other = self.part[:, None] == self.part, self.side[:, None] != self.side
        at = np.array([(q.x, q.y) for q in pads])  # in the footprint: nothing stands anywhere yet
        lying = np.concatenate((at - self.half, at + self.half), 1)
        own = np.where(same & other, _box_gaps(lying, lying), ISOLATION_MM).min(1)
        for i, _ in s.bridges:
            own[self.part == i] = own[self.part == i].min()
        #: What each pad asks of the parts of the other sides, and of the pads of other bridges.
        self.of_parts = np.where(
            (s.side_of >= 0) & (s.side_of != self.side[:, None]), own[:, None], 0.0
        )
        self.of_pads = np.triu(np.where(~same & other, np.minimum(own[:, None], own), 0.0))

    def boxes(self, s: State):
        turn = np.radians([s.rot[i] for i in self.part])
        c, d = np.abs(np.cos(turn)), np.abs(np.sin(turn))
        w, h = self.half.T
        half = np.stack((w * c + h * d, w * d + h * c), 1)
        at = s.pads[self.row]
        return np.concatenate((at - half, at + half), 1)

    def short(self, s: State, ids) -> float:
        """What the pairs with one of the parts ``ids`` in them lack, in mm: of each part and each
        end of a bridge, and of each two ends, what the nearest pad lacks."""
        boxes, mine = self.boxes(s), np.isin(self.part[self.first], ids)
        if not mine.any():
            return float(self._worst(self.of_parts[:, ids] - _box_gaps(boxes, s.rects[ids])).sum())
        rows = mine[:, None] | np.isin(np.arange(s.n), ids)
        lack = self._worst(self.of_parts - _box_gaps(boxes, s.rects))
        both = self._worst(self._worst(self.of_pads - _box_gaps(boxes, boxes)).T)
        return float(lack[rows].sum() + both[mine[:, None] | mine].sum())

    def _worst(self, lack):
        return np.maximum(0.0, np.maximum.reduceat(lack, self.first))

    def pairs(self, s: State):
        """``(mm there are, mm asked for, one, other)`` of every pair."""
        boxes = self.boxes(s)
        refs = [p.ref for p in s.parts]
        for asked, there, names in (
            (self.of_parts, _box_gaps(boxes, s.rects), refs),
            (self.of_pads, _box_gaps(boxes, boxes), self.names),
        ):
            for a, b in np.argwhere(asked > 0):
                yield float(there[a, b]), float(asked[a, b]), names[b], self.names[a]


def _box_gaps(a, b):
    """The distance from each box of ``a`` to each of ``b``, 0 where they touch."""
    x = np.maximum(a[:, None, 0] - b[None, :, 2], b[None, :, 0] - a[:, None, 2])
    y = np.maximum(a[:, None, 1] - b[None, :, 3], b[None, :, 1] - a[:, None, 3])
    return np.hypot(np.maximum(x, 0.0), np.maximum(y, 0.0))


def isolation(s: State) -> dict | None:
    """Where the two sides of an isolation barrier come closest, for what is asked for there: from
    courtyard to courtyard, or to a pad (``K1.3``) of a part that bridges the barrier. It is a
    wish of the search and no rule, so a full or a fixed board can have less than it asks for.
    ``not_measured`` is there where two domains or more only meet connectors (:func:`unmeasured`):
    the connectors of each. ``joined`` is there where a coupler or a transformer is no barrier
    because other parts join its sides (:func:`joined_sides`). With no two sides to measure the
    rest is ``None``."""
    rest = s.barrier_notes
    pairs = [
        (_between(s.rects[s.index[a]], s.rects[s.index[b]]), ISOLATION_MM, a, b)
        for a, one in s.sides.items()
        for b, other in s.sides.items()
        if one < other
    ]
    if not pairs:
        return {**dict.fromkeys(("between", "mm", "wanted_mm", "met")), **rest} if rest else None
    if s.bridges:
        pairs += s.across_pads.pairs(s)
    mm, wanted, a, b = min(pairs, key=lambda p: (min(0.0, p[0] - p[1] + 0.1), *p))
    # the search stops a hair short of what it is asked for
    return {
        "between": [a, b],
        "mm": round(float(mm), 2),
        "wanted_mm": round(wanted, 2),
        "met": bool(mm >= wanted - 0.1),
        **rest,
    }


def _gaps(boxes, box):
    """The distance from ``box`` to each of ``boxes``, 0 where they touch."""
    x, y = _into(boxes, box)
    return np.hypot(np.minimum(x, 0.0), np.minimum(y, 0.0))


def _small_tree(pts) -> tuple[float, list]:
    """Prim's tree over a few points, in plain Python: numpy costs more than it saves here."""
    x0, y0 = pts[0]
    left = [
        (round(math.hypot(x - x0, y - y0), 4), n, x, y, x0, y0) for n, (x, y) in enumerate(pts[1:])
    ]
    total, rows = 0.0, []
    while left:
        d, n, x, y, fx, fy = min(left)
        total += d
        rows.append((fx, fy, x, y))
        out = []
        for row in left:
            if row[1] != n:
                e = round(math.hypot(row[2] - x, row[3] - y), 4)
                out.append((e, row[1], row[2], row[3], x, y) if e < row[0] else row)
        left = out
    return total, rows


def _half(rows_matrix, rows) -> float:
    """The sum over pairs touching ``rows``, a pair inside ``rows`` counted once."""
    return float(rows_matrix.sum()) - float(rows_matrix[:, rows].sum()) / 2


def _outside(r, box) -> float:
    return float(max(0.0, box[0] - r[0], box[1] - r[1], r[2] - box[2], r[3] - box[3]))


def _widest_gap(rects) -> float:
    """The largest gap on the shortest tree that joins the rectangles."""
    left, widest = dict(enumerate(rects[1:])), 0.0
    near = {k: _between(rects[0], r) for k, r in left.items()}
    while near:
        k = min(near, key=lambda n: (near[n], n))
        widest, r = max(widest, near.pop(k)), left.pop(k)
        near = {n: min(gap, _between(r, left[n])) for n, gap in near.items()}
    return widest


def _between(a, b) -> float:
    return math.hypot(
        max(0.0, a[0] - b[2], b[0] - a[2]),
        max(0.0, a[1] - b[3], b[1] - a[3]),
    )


def _there(rect, problem) -> tuple[float, float, float, float]:
    """A rectangle of the brief, on the page."""
    x, y = problem.rect[:2]
    return rect[0] + x, rect[1] + y, rect[2] + x, rect[3] + y
