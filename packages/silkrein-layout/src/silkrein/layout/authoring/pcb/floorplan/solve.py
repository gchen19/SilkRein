"""Find a floorplan: a fixed schedule of moves from a fixed seed, then a repair of what is left.

``variant`` picks one of several distinct floorplans of the same problem. No score separates good
placements reliably, so a caller that can route should route a few variants and keep the best.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace

import numpy as np

from .brief import EDGES, MET_MM, Brief, corners_at
from .cost import Forbidden, State
from .edges import RASTER, Edge
from .intents import SMALL_PINS, is_crystal
from .problem import edge_turns
from .tidy import line_up

T_START, T_END = 30.0, 0.15
#: Extra passes, each with overlap dearer, for a board still not legal after its repair.
PUSHES = 3
#: Fresh starts for a board that did not come out legal: a crowded one may the second time.
TRIES = 2
#: Places looked at for a part that others have to make room for.
ROOM_TRIES = 300
#: Steps along the edge of an outline that is no rectangle.
TRACK_MM = 0.5
#: Less than one cell of the map off the board is on it.
ON_BOARD_MM2 = 0.03
CONNECTORS = ("J", "P", "CN", "CON", "X")


@dataclass
class Solution:
    positions: dict[str, tuple[float, float]]
    rotations: dict[str, float]
    cost: float
    legal: bool
    report: dict = field(default_factory=dict)


class Annealer:
    def __init__(
        self,
        problem,
        brief,
        *,
        declared=None,
        weights=None,
        variant=0,
        edge_parts="connectors",
        hold=(),
    ):
        self.s = State(problem, brief, declared, weights, hold)
        self.rng = random.Random(1000 + variant)
        self.problem, self.brief = problem, brief
        s = self.s
        x, y = problem.rect[:2]
        for ref, f in brief.fixed.items():
            i = s.index[ref]
            turn = float(f.get("rotation_deg", s.rot[i])) % 360
            s.try_move({i: (f["at_mm"][0] + x, f["at_mm"][1] + y, turn)})
        held = s.held
        self.edge: dict[int, tuple[str, ...]] = {
            s.index[r]: EDGES if e == "any" else (e,) for r, e in brief.edges.items()
        }
        #: parts on an edge only because connectors usually are: a rule may take them off it
        self.wish: set[int] = set()
        if edge_parts == "connectors":
            told = {r for row in brief.regions for r in row["refs"]}
            for i, p in enumerate(problem.parts):
                loose = i not in held and p.ref not in told
                asked = i in self.edge
                if loose and p.prefix in CONNECTORS and not is_crystal(p) and not asked:
                    self.edge[i] = EDGES
                    self.wish.add(i)
        self.turns = {i: edge_turns(problem.parts[i]) for i in self.edge}
        #: Where an edge part fits along an outline that is no rectangle, :meth:`_track`
        self.outline = None if _is_rectangle(problem) else _outline_only(problem)
        self.rim = Edge(replace(problem, cutouts=[])) if self.outline else None
        self.tracks: dict[tuple[int, str], list[tuple[float, float]]] = {}
        if self.outline:
            for i in sorted(self.edge):
                good = tuple(e for e in self.edge[i] if self._track(i, e))
                if good:
                    self.edge[i] = good
                elif i in self.wish:
                    del self.edge[i]
                    self.wish.discard(i)
        self.inner = [i for i in range(s.n) if i not in held and i not in self.edge]
        self.free = sorted([*self.inner, *self.edge])
        self.hubs = [
            i for i in self.inner if len({q.num for q in problem.parts[i].pads}) > SMALL_PINS
        ]
        self._companions()

    def _companions(self):
        """Each small part follows the hub its strongest link names, through other small parts."""
        s, leader = self.s, {}
        ordered = sorted(s.links, key=lambda ln: (-ln.weight, ln.a, ln.b))
        for _ in range(3):
            for ln in ordered:
                a, b = s.index[ln.a[0]], s.index[ln.b[0]]
                for one, other in ((a, b), (b, a)):
                    if one in self.inner and one not in self.hubs and one not in leader:
                        if other in self.hubs:
                            leader[one] = other
                        elif other in leader:
                            leader[one] = leader[other]
        for i in self.inner:
            if i not in leader and i not in self.hubs:
                # no link: the hub on this part's smallest signal net
                near = [
                    (len(nl_nets), h)
                    for name, nl_nets in s.nl.nets.items()
                    if name not in s.nl.ground and any(s.index[r] == i for r, _ in nl_nets)
                    for h in sorted({s.index[r] for r, _ in nl_nets})
                    if h in self.hubs
                ]
                if near and min(near)[0] <= 6:
                    leader[i] = min(near)[1]
        self.crew = {h: [h, *sorted(i for i, u in leader.items() if u == h)] for h in self.hubs}

    # ── moves ─────────────────────────────────────────────────────────────
    def _spread(self):
        """Start: hubs and loose parts on a coarse grid in a drawn order, crews at their hub."""
        x0, y0, x1, y1 = self.problem.rect
        led = {i for c in self.crew.values() for i in c[1:]}
        for i in sorted(self.edge):
            self.s.try_move(self._edge_pose(i, self.rng.choice(self.edge[i]), self.rng.random()))
        for i in self.inner:
            if i not in led:
                self.s.try_move(
                    {i: (self.rng.uniform(x0, x1), self.rng.uniform(y0, y1), self.s.rot[i])}
                )
        for h, crew in self.crew.items():
            for i in crew[1:]:
                self.s.try_move({i: (*self.s.at[h].tolist(), self.s.rot[i])})

    def _edge_pose(self, i, edge, t):
        x0, y0, x1, y1 = self.problem.rect
        turn = self.turns[i][edge]
        if track := self.outline and self._track(i, edge):
            along, line = track[round(t * (len(track) - 1))]
            return {i: (along, line, turn) if edge in ("top", "bottom") else (line, along, turn)}
        _, box, *_ = self.s._turn(i, turn)
        c = max(self.problem.edge_clearance, 0.25)
        # a move is rounded to 0.01 mm: here to the side of the board
        lo = _up(x0 + c - box[0]), _up(y0 + c - box[1])
        hi = _down(x1 - c - box[2]), _down(y1 - c - box[3])
        if edge in ("top", "bottom"):
            return {i: (_lerp(lo[0], hi[0], t), lo[1] if edge == "top" else hi[1], turn)}
        return {i: (lo[0] if edge == "left" else hi[0], _lerp(lo[1], hi[1], t), turn)}

    def _track(self, i, edge) -> list[tuple[float, float]]:
        """``(along, line)`` of every place at ``edge`` of an outline that is no rectangle: there
        the part is as far out as it goes with its whole courtyard on the board."""
        got = self.tracks.get((i, edge))
        if got is not None:
            return got
        x0, y0, x1, y1 = self.problem.rect
        _, box, *_, copper = self.s._turn(i, self.turns[i][edge])
        flat, first = edge in ("top", "bottom"), edge in ("left", "top")
        lo, hi = (x0 - box[0], y0 - box[1]), (x1 - box[2], y1 - box[3])
        k = 0 if flat else 1
        out = []
        for along in np.arange(lo[k], hi[k] + 1e-6, TRACK_MM).round(2).tolist():
            for deep in np.arange(0, hi[1 - k] - lo[1 - k] + 1e-6, RASTER).tolist():
                # as it will be when the part is moved there
                line = _up(lo[1 - k] + deep) if first else _down(hi[1 - k] - deep)
                x, y = (along, line) if flat else (line, along)
                at = np.array([x, y, x, y])
                if self.outline.area(box + at) <= ON_BOARD_MM2 and not self.rim.off(copper + at):
                    out.append((along, line))
                    break
        self.tracks[i, edge] = out
        return out

    def _where(self, i):
        """The edge an edge part is on, and how far along it."""
        turn, at = self.s.rot[i], self.s.at[i]
        best = None
        for edge in self.edge[i]:
            if self.turns[i][edge] != turn:
                continue
            k = 0 if edge in ("top", "bottom") else 1
            if track := self.outline and self._track(i, edge):
                n = min(range(len(track)), key=lambda n: abs(track[n][0] - at[k]))
                off, t = abs(track[n][1] - at[1 - k]), n / max(len(track) - 1, 1)
                if best is None or off < best[0]:
                    best = (off, edge, float(t), track[-1][0] - track[0][0])
                continue
            a, b = self._edge_pose(i, edge, 0.0)[i], self._edge_pose(i, edge, 1.0)[i]
            t = (at[k] - a[k]) / (b[k] - a[k]) if b[k] != a[k] else 0.0
            off = abs(at[1 - k] - a[1 - k])
            if best is None or off < best[0]:
                best = (off, edge, float(t), abs(b[k] - a[k]))
        return best[1:] if best else (self.edge[i][0], 0.5, 1.0)

    def _move_edge(self, i, step):
        rng = self.rng
        edge, t, span = self._where(i)
        roll = rng.random()
        if roll < 0.2:
            return self._edge_pose(i, rng.choice(self.edge[i]), rng.random())
        if roll < 0.35 and len(self.edge) > 1:
            j = rng.choice(sorted(self.edge))
            if j != i:
                e2, t2, _ = self._where(j)
                if e2 in self.edge[i] and edge in self.edge[j]:
                    return {**self._edge_pose(i, e2, t2), **self._edge_pose(j, edge, t)}
        return self._edge_pose(i, edge, min(1.0, max(0.0, t + rng.gauss(0, step) / max(span, 1.0))))

    def _move_crew(self, step):
        rng, s = self.rng, self.s
        h = rng.choice(self.hubs)
        crew, (hx, hy) = self.crew[h], s.at[h].tolist()
        roll = rng.random()
        if roll < 0.35:
            q = rng.choice((90, 180, 270))
            c, k = round(math.cos(math.radians(q))), round(math.sin(math.radians(q)))
            out = {}
            for i in crew:
                dx, dy = s.at[i, 0] - hx, s.at[i, 1] - hy
                out[i] = (hx + dx * c + dy * k, hy - dx * k + dy * c, (s.rot[i] + q) % 360)
            return out
        if roll < 0.5 and len(self.hubs) > 1:
            g = rng.choice(self.hubs)
            if g != h:
                dx, dy = (s.at[g] - s.at[h]).tolist()
                return {
                    **{i: (s.at[i, 0] + dx, s.at[i, 1] + dy, s.rot[i]) for i in crew},
                    **{i: (s.at[i, 0] - dx, s.at[i, 1] - dy, s.rot[i]) for i in self.crew[g]},
                }
        dx, dy = rng.gauss(0, step), rng.gauss(0, step)
        return {i: (s.at[i, 0] + dx, s.at[i, 1] + dy, s.rot[i]) for i in crew}

    def _anchor(self, i):
        """``(my pad row, the pad row to sit by, reach in mm)``: a link of the part, or a neighbour
        on one of its nets."""
        rng, s = self.rng, self.s
        rows, nets = s.links_of[i], s.of_part[i]
        if len(rows) and (not nets or rng.random() < 0.6):
            k = int(rows[int(rng.random() * len(rows))])
            mine, other = (
                (s.la[k], s.lb[k]) if s.index[s.links[k].a[0]] == i else (s.lb[k], s.la[k])
            )
            return int(mine), int(other), 3.0
        if not nets:
            return None
        pads = s.net_pads[rng.choice(nets)].tolist()
        ours = [p for p in pads if s.pad0[i] <= p < s.pad0[i + 1]]
        theirs = [p for p in pads if not s.pad0[i] <= p < s.pad0[i + 1]]
        return (rng.choice(ours), rng.choice(theirs), 6.0) if theirs else None

    def _move_seat(self, i, anchor):
        """Put the part's pad beside the pad it goes with, on any side, any way round."""
        rng, s = self.rng, self.s
        mine, other, reach = anchor
        turn = rng.choice((0.0, 90.0, 180.0, 270.0))
        off = s._turn(i, turn)[0][mine - s.pad0[i]]
        tx, ty = s.pads[other].tolist()
        ang, r = rng.uniform(0, 2 * math.pi), rng.uniform(0.8, reach)
        return {i: (tx + r * math.cos(ang) - off[0], ty + r * math.sin(ang) - off[1], turn)}

    def _move_inner(self, step):
        rng, s = self.rng, self.s
        i = rng.choice(self.inner)
        roll = rng.random()
        anchor = self._anchor(i) if roll < 0.25 else None
        if anchor:
            return self._move_seat(i, anchor)
        x, y = s.at[i].tolist()
        if roll < 0.4:
            return {i: (x, y, (s.rot[i] + rng.choice((90, 180, 270))) % 360)}
        if roll < 0.5:
            j = rng.choice(self.inner)
            if j != i:
                return {i: (*s.at[j].tolist(), s.rot[i]), j: (x, y, s.rot[j])}
        return {i: (x + rng.gauss(0, step), y + rng.gauss(0, step), s.rot[i])}

    def _propose(self, frac, step):
        roll = self.rng.random()
        if self.edge and roll < 0.15:
            return self._move_edge(self.rng.choice(sorted(self.edge)), step)
        if self.hubs and roll < 0.15 + 0.3 * (1 - frac):
            return self._move_crew(step)
        return (
            self._move_inner(step)
            if self.inner
            else self._move_edge(self.rng.choice(sorted(self.edge)), step)
        )

    def rows(self, hold=()) -> list[dict]:
        """Every constraint of the brief, met or by how much it is not."""
        return [*self.pinned_rows(), *self.s.keepout_rows(but=hold), *self.s.broken_rules()]

    def pinned_rows(self) -> list[dict]:
        """One row for each ``fixed`` part and each edge the brief names."""
        x, y = self.problem.rect[:2]
        out = []
        for ref, f in self.brief.fixed.items():
            i = self.s.index[ref]
            part, at = self.s.parts[i], self.s.at[i].tolist()
            turn = float(f.get("rotation_deg", self.s.rot[i]))
            want = corners_at(part, (f["at_mm"][0] + x, f["at_mm"][1] + y), turn)
            off = max(map(math.dist, corners_at(part, at, self.s.rot[i]), want))
            out.append(
                {"constraint": f"fixed: {ref}", "met": off <= 0.01, "broken_by_mm": round(off, 2)}
            )
        for ref, edge in self.brief.edges.items():
            i = self.s.index[ref]
            off = min(
                math.dist(self.s.at[i], self._edge_pose(i, e, self._where(i)[1])[i][:2])
                for e in self.edge[i]
            )
            off = max(off, self._sticks_out(i))
            out.append(
                {
                    "constraint": f"edge: {ref} {edge}",
                    "met": off <= 0.05,
                    "broken_by_mm": round(off, 2),
                }
            )
        return out

    def _sticks_out(self, i) -> float:
        """How far the part is over the edge of the board, 0 when it is on it."""
        x0, y0, x1, y1 = self.problem.rect
        r = self.s.rects[i].tolist()
        over = max(0.0, x0 - r[0], y0 - r[1], r[2] - x1, r[3] - y1)
        off = self.outline.area(r) if self.outline else 0.0
        return max(over, math.sqrt(off) if off > ON_BOARD_MM2 else 0.0)

    def _let_go(self, why) -> bool:
        """Take off the edge the connectors that are there by habit and for which it does not
        work out: they are parts like any other from here."""
        gone = sorted(i for i in self.wish if why(i))
        for i in gone:
            del self.edge[i]
            self.wish.discard(i)
        self.inner = sorted([*self.inner, *gone])
        return bool(gone)

    def _breaks_a_rule(self, i) -> bool:
        return any(self.s.rules[k][2]() > MET_MM for k in self.s.rules_of[i])

    # ── the run ───────────────────────────────────────────────────────────
    def run(self, moves: int, *, warm: bool = False) -> None:
        if not self.free:
            return
        if not warm:
            self._spread()
        weights = dict(self.s.w)
        self._anneal(moves, T_START / 10 if warm else T_START)
        self._repair()
        if self._let_go(self._breaks_a_rule):
            self._anneal(moves // 2, T_START / 5)
            self._repair()
        for push in range(PUSHES):
            if self._legal() or self._make_room(moves // 4):
                return
            # a full board: overlap costs more, and each pass starts hotter, so that more gives way
            self.s.w["overlap"] *= 3
            self.s.w["off_board"] *= 3
            self._anneal(moves // 4 * (push + 1), T_START / (10, 5, 2)[push])
            self._repair()
        bad = {r for a, b, _ in self.s.overlaps() for r in (a, b)} | set(self.s.off_board())
        if self._let_go(lambda i: self.s.parts[i].ref in bad):
            # no edge has room for it, and by now everything is packed round it: start again
            self.s.w.update(weights)
            self.run(moves)

    def _anneal(self, moves: int, t0: float) -> None:
        s, rng = self.s, self.rng
        x0, y0, x1, y1 = self.problem.rect
        span = max(x1 - x0, y1 - y0)
        for n in range(moves):
            # the cooling is the same whatever the start: a low start skips the hot part
            temp = t0 * (T_END / t0) ** (n / moves)
            frac = math.log(T_START / temp) / math.log(T_START / T_END)
            step = max(0.15, span / 4 * (0.01**frac))
            # the draw comes first, so a hopeless move stops early
            limit = -temp * math.log(1.0 - rng.random())
            delta, token = s.try_move(self._propose(frac, step), limit)
            if token and delta > limit:
                s.undo(token)

    def _legal(self) -> bool:
        return not (self.s.overlaps() or self.s.off_board())

    def _make_room(self, moves: int) -> bool:
        """Put each part that has no legal place where it fits between the parts at least as big,
        and then the smaller ones it lands on, the biggest first, in the same way. A search of
        single moves cannot: whatever a big part moves onto first costs more than it gains.
        Leaves everything as it was, and returns ``False``, when that does not make it legal or
        breaks a rule that was kept."""
        s = self.s
        start, broken = s.poses(), self._broken()
        order = sorted(self.inner, key=lambda i: (-s.parts[i].area, i))
        for n, i in enumerate(order):
            smaller = set(order[n + 1 :])
            if self._fits(i, smaller):
                continue
            tries = s.gaps(i, 10**6, but=smaller) or self._give_way(i, order[:n], smaller)
            if not tries:
                break
            s.try_move({i: self._by_cost(i, _some(tries))[0]})
        if self._legal() and self._broken() <= broken:
            made = s.poses()
            self._anneal(moves, T_START / 10)
            self._repair()
            if not (self._legal() and self._broken() <= broken):
                s.try_move(made)
            return True
        s.try_move(start)
        return False

    def _broken(self) -> set[int]:
        return {k for k, rule in enumerate(self.s.rules) if rule[2]() > MET_MM}

    def _by_cost(self, i, tries) -> list[tuple[float, float, float]]:
        out = []
        for p in tries:
            delta, token = self.s.try_move({i: p})
            self.s.undo(token)
            out.append((delta, p))
        return [p for _, p in sorted(out)]

    def _give_way(self, i, bigger, smaller) -> list[tuple[float, float, float]]:
        """Move one of the ``bigger`` parts to the cheapest place that leaves one for part ``i``;
        returns the places it leaves."""
        s = self.s
        for j in reversed(bigger):
            places = s.gaps(i, 10**6, but={j, *smaller})
            if not places:
                continue
            there = (*s.at[j].tolist(), s.rot[j])
            for p in self._by_cost(j, _some(s.gaps(j, 10**6, but={i, *smaller}))):
                s.try_move({j: p})
                if left := self._clear_of(j, i, places):
                    return left
            s.try_move({j: there})
        return []

    def _clear_of(self, j, i, places) -> list[tuple[float, float, float]]:
        out = []
        for rot in (0.0, 90.0, 180.0, 270.0):
            at = [p for p in places if p[2] == rot]
            if at:
                xs, ys = np.array(at)[:, :2].T
                free = self.s.apart(i, rot, xs, ys, j)
                out += [p for p, ok in zip(at, free.tolist(), strict=True) if ok]
        return out

    def _fits(self, i, but) -> bool:
        s = self.s
        met = np.flatnonzero(s.meet[i] & (s._depths(i) > 1e-6)).tolist()
        return s._off(i) <= ON_BOARD_MM2 and all(j in but for j in met)

    def _repair(self):
        """Move every part that still overlaps or sticks out to the cheapest legal place nearby."""
        s = self.s
        moves, seen = 0, {}
        for _round in range(4):
            bad = {r for a, b, _ in s.overlaps() for r in (a, b)} | set(s.off_board())
            ids = sorted(
                (s.index[r] for r in bad if s.index[r] in self.free),
                key=lambda i: (s.parts[i].area, i),
            )
            if not ids:
                return
            for i in ids:
                if seen.get(i) == moves:
                    continue  # nothing has moved since it found no better place
                if self._settle(i):
                    moves += 1
                else:
                    seen[i] = moves

    def _settle(self, i) -> bool:
        """Whether it found a better place for part ``i``, and moved it there."""
        s = self.s
        x0, y0, x1, y1 = self.problem.rect
        x, y, rot = *s.at[i].tolist(), s.rot[i]
        best, pose = -1e-6, None
        if i in self.edge:
            tries = [self._edge_pose(i, e, k / 40)[i] for e in self.edge[i] for k in range(41)]
        else:
            tries = [
                (
                    x + r * math.cos(a * math.pi / 8),
                    y + r * math.sin(a * math.pi / 8),
                    (rot + q) % 360,
                )
                for r in np.arange(0.25, 12.1, 0.25).tolist()
                for a in range(16)
                for q in (0, 90)
            ]
            # leaving the board costs the same however far, so it must not be on offer
            tries = [p for p in tries if x0 <= p[0] <= x1 and y0 <= p[1] <= y1] + s.gaps(i)
        before = s.cost_of([i])
        for p in tries:
            delta, token = s.try_move({i: p}, best, before)
            if token:
                s.undo(token)
            if delta < best:
                best, pose = delta, p
        if pose:
            s.try_move({i: pose})
        return pose is not None


def _some(tries) -> list:
    """The nearest third of ``ROOM_TRIES``, and the rest from everywhere else."""
    near = ROOM_TRIES // 3
    rest = tries[near:]
    return tries[:near] + rest[:: len(rest) // (ROOM_TRIES - near) + 1]


def _up(mm: float) -> float:
    return math.ceil(round(mm * 100, 4)) / 100


def _down(mm: float) -> float:
    return math.floor(round(mm * 100, 4)) / 100


def _is_rectangle(problem) -> bool:
    x0, y0, x1, y1 = problem.rect
    pts = problem.outline
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, [*pts[1:], pts[0]], strict=True))
    return abs(abs(area) / 2 - (x1 - x0) * (y1 - y0)) < 1e-6


def _outline_only(problem) -> Forbidden:
    """What is not board, holes and keepouts apart: those are for the cost to steer clear of."""
    return Forbidden(replace(problem, cutouts=[], keepouts=[]))


def _lerp(a, b, t):
    return a + (b - a) * t


def solve(
    problem,
    brief: Brief | dict | None = None,
    *,
    declared=None,
    weights=None,
    variant: int = 0,
    moves: int | None = None,
    edge_parts: str = "connectors",
    warm: bool = False,
    hold=(),
) -> Solution:
    """One floorplan of ``problem`` under ``brief``. Raises :class:`BriefError` when the brief
    cannot hold. ``declared`` is ``{cap: "U3.5"}``; ``weights`` overrides :data:`cost.W` and may
    carry ``{"nets": {net: factor}}``; ``warm`` improves the poses the problem came with; ``hold``
    names parts that stay where the problem has them, taken as they are."""
    brief = brief if isinstance(brief, Brief) else Brief.from_dict(brief)
    brief.check(problem, hold)
    best = None
    for again in range(1 if warm else TRIES):
        run = Annealer(
            problem,
            brief,
            declared=declared,
            weights=weights,
            variant=variant + again * 1000,
            edge_parts=edge_parts,
            hold=hold,
        )
        moves = moves or 1200 * max(len(run.free), 10)
        run.run(moves, warm=warm)
        faults = len(run.s.overlaps()) + len(run.s.off_board())
        faults += sum(not row["met"] for row in run.rows(hold))
        if best is None or faults < best[0]:
            best = faults, run
        if not faults or not run.free:
            break
    run = best[1]
    s = run.s
    lined_up = line_up(s, set(run.inner))
    overlaps, off = s.overlaps(), s.off_board()
    rules = run.rows(hold)
    limits = [
        {
            "part": ln.a[0],
            "pin": f"{ln.b[0]}.{s.parts[s.index[ln.b[0]]].pads[ln.b[1]].num}",
            "kind": ln.kind,
            "mm": round(float(math.dist(s.pads[s.la[k]], s.pads[s.lb[k]])), 2),
            "limit_mm": ln.limit_mm,
        }
        for k, ln in enumerate(s.links)
    ]
    report = {
        "moves": moves,
        "variant": variant,
        "lined_up": lined_up,
        "overlaps": overlaps,
        "off_board": off,
        "constraints": rules,
        "links": limits,
        "links_over_limit": sum(bool(r["limit_mm"] and r["mm"] > r["limit_mm"]) for r in limits),
        "ratsnest_mm": round(sum(s.net_len), 1),
        "crossings": int((s.cross > 0).sum() // 2),
    }
    return Solution(
        {
            p.ref: (round(float(s.at[i, 0]), 6), round(float(s.at[i, 1]), 6))
            for i, p in enumerate(s.parts)
        },
        {p.ref: float(s.rot[i]) for i, p in enumerate(s.parts)},
        round(s.total(), 2),
        not overlaps and not off and all(r["met"] for r in rules),
        report,
    )
