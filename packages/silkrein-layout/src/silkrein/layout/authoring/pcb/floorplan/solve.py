"""Find a floorplan: a fixed schedule of moves from a fixed seed, then a repair of what is left.

``variant`` picks one of several distinct floorplans of the same problem. No score separates good
placements reliably, so a caller that can route should route a few variants and keep the best.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace

import numpy as np

from ..footprint_geom import _rotate2
from . import channels
from .brief import EDGES, MET_MM, Brief, corners_at
from .cost import Forbidden, State, isolation
from .edges import RASTER, Edge
from .intents import SMALL_PINS, is_crystal
from .mounting import is_mounting_hole, to_corners
from .problem import edge_turns, facing_unknown, turns_over
from .tidy import line_up

T_START, T_END = 30.0, 0.15
#: Extra passes, each with overlap dearer, for a board still not legal after its repair.
PUSHES = 3
#: Fresh starts; the cheapest legal board is kept. One start in three or four ends in an
#: arrangement no small move leaves, and its cost says so (#1192).
STARTS = 4
#: Places looked at for a part that others have to make room for.
ROOM_TRIES = 300
#: Steps along the edge of an outline that is no rectangle.
TRACK_MM = 0.5
#: Less than one cell of the map off the board is on it.
ON_BOARD_MM2 = 0.03
#: Goes to an edge unless the brief says where: what a cable or a finger has to reach.
CONNECTORS = ("J", "P", "CN", "CON", "X", "SW", "BTN", "KEY")


@dataclass
class Solution:
    positions: dict[str, tuple[float, float]]
    rotations: dict[str, float]
    cost: float
    legal: bool
    report: dict = field(default_factory=dict)
    #: How many whole searches it took, and whether another was called for that it might not make
    searches: int = 1
    unfinished: bool = False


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
        corners=False,
    ):
        """``corners``: the mounting holes nobody said anything about go there first."""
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
        #: The mounting holes that stand in a corner, :mod:`.mounting`: no move is for them
        self.corners: set[int] = self._corners() if corners else set()
        #: parts on an edge only because connectors usually are: a rule may take them off it
        self.wish: set[int] = set()
        self.taken_off = 0
        if edge_parts == "connectors":
            told = {r for row in brief.regions for r in row["refs"]}
            for i, p in enumerate(problem.parts):
                loose = i not in held and i not in self.corners and p.ref not in told
                asked = i in self.edge
                plug = p.connector or (p.prefix in CONNECTORS and not is_crystal(p))
                if loose and plug and not asked:
                    self.edge[i] = EDGES
                    self.wish.add(i)
        self.turns = {i: edge_turns(problem.parts[i]) for i in self.edge}
        #: Those of them that may as well stand the other way round
        self.either = {i for i in self.edge if turns_over(problem.parts[i])}
        #: Where an edge part fits along an outline that is no rectangle, :meth:`_track`
        self.outline = None if _is_rectangle(problem) else _outline_only(problem)
        self.rim = Edge(replace(problem, cutouts=[])) if self.outline else None
        self.tracks: dict[tuple[int, str, bool], list[tuple[float, float]]] = {}
        if self.outline:
            for i in sorted(self.edge):
                good = tuple(e for e in self.edge[i] if self._track(i, e))
                if good:
                    self.edge[i] = good
                elif i in self.wish:
                    del self.edge[i]
                    self.wish.discard(i)
        self.inner = [
            i
            for i in range(s.n)
            if i not in held and i not in self.edge and i not in self.corners
        ]
        self.free = sorted([*self.inner, *self.edge])
        self.groups = self._groups()
        grouped = {i for g in self.groups for i in g.members}
        #: What moves by itself, and what moves with its channel (:mod:`.channels`)
        self.single = [i for i in self.inner if i not in grouped]
        self.loose_edge = sorted(i for i in self.edge if i not in grouped)
        self.hubs = [
            i for i in self.single if len({q.num for q in problem.parts[i].pads}) > SMALL_PINS
        ]
        self._companions()
        #: As many of the moves go to the channels as they have places to decide
        roles = sum(len(g.channels[0]) + 1 for g in self.groups)
        self.choices = roles + len(self.single) + len(self.loose_edge)
        self.share = roles / max(self.choices, 1)

    def _corners(self) -> set[int]:
        s = self.s
        told = {i for ids, _, _ in s.rules for i in ids} | s.held | self.edge.keys()
        holes = {i for i, p in enumerate(s.parts) if i not in told and is_mounting_hole(p)}
        return to_corners(s, holes)

    def _groups(self) -> list[channels.Group]:
        """The equal channels whose parts are all free to move. One with a part the brief has a
        word on is left to that; so is one with several edge parts, or with different edges."""
        s, out = self.s, []
        named = {i for ids, _, _ in s.rules for i in ids}
        for found in channels.find_channels(s.nl, s.links):
            rows = [[s.index[r] for r in ch] for ch in found]
            here = {i for ch in rows for i in ch}
            stuck = here & s.held or here & self.corners
            if stuck or here & named or any(s.parts[i].side != "F" for i in here):
                continue
            on_edge = [[i for i in ch if i in self.edge] for ch in rows]
            asked = {tuple(self.edge[i]) for ch in on_edge for i in ch}
            if any(on_edge) and (
                self.outline
                or len(asked) != 1
                or any(ch != [row[0]] for ch, row in zip(on_edge, rows, strict=True))
            ):
                continue
            out.append(channels.Group(rows, next(iter(asked), ())))
        return out

    def _companions(self):
        """Each small part follows the hub its strongest link names, through other small parts."""
        s, leader = self.s, {}
        ordered = sorted(s.links, key=lambda ln: (-ln.weight, ln.a, ln.b))
        for _ in range(3):
            for ln in ordered:
                a, b = s.index[ln.a[0]], s.index[ln.b[0]]
                for one, other in ((a, b), (b, a)):
                    if one in self.single and one not in self.hubs and one not in leader:
                        if other in self.hubs:
                            leader[one] = other
                        elif other in leader:
                            leader[one] = leader[other]
        for i in self.single:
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
            edge, t = self.rng.choice(self.edge[i]), self.rng.random()
            self.s.try_move(self._edge_pose(i, edge, t, self._any_way(i)))
        for g in self.groups:
            self.s.try_move(self._fresh(g))
        for i in self.single:
            if i not in led:
                self.s.try_move(
                    {i: (self.rng.uniform(x0, x1), self.rng.uniform(y0, y1), self.s.rot[i])}
                )
        for h, crew in self.crew.items():
            for i in crew[1:]:
                self.s.try_move({i: (*self.s.at[h].tolist(), self.s.rot[i])})

    def _any_way(self, i) -> bool:
        """Drawn: whether the edge part stands the other way round, if it can."""
        return i in self.either and self.rng.random() < 0.5

    def _edge_pose(self, i, edge, t, over=False):
        """``over``: turned by 180 degrees from the way :func:`.problem.edge_turns` has it."""
        x0, y0, x1, y1 = self.problem.rect
        turn = (self.turns[i][edge] + 180 * over) % 360
        if track := self.outline and self._track(i, edge, over):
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

    def _track(self, i, edge, over=False) -> list[tuple[float, float]]:
        """``(along, line)`` of every place at ``edge`` of an outline that is no rectangle: there
        the part is as far out as it goes with its whole courtyard on the board."""
        got = self.tracks.get((i, edge, over))
        if got is not None:
            return got
        x0, y0, x1, y1 = self.problem.rect
        _, box, *_, copper = self.s._turn(i, (self.turns[i][edge] + 180 * over) % 360)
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
        self.tracks[i, edge, over] = out
        return out

    def _where(self, i):
        """The edge an edge part is on, how far along it, how far it can go there, and whether
        it stands the other way round."""
        turn, at = self.s.rot[i], self.s.at[i]
        best = None
        for edge in self.edge[i]:
            over = self.turns[i][edge] != turn
            if over and (i not in self.either or (self.turns[i][edge] + 180) % 360 != turn):
                continue
            k = 0 if edge in ("top", "bottom") else 1
            if track := self.outline and self._track(i, edge, over):
                n = min(range(len(track)), key=lambda n: abs(track[n][0] - at[k]))
                off, t = abs(track[n][1] - at[1 - k]), n / max(len(track) - 1, 1)
                if best is None or off < best[0]:
                    best = (off, edge, float(t), track[-1][0] - track[0][0], over)
                continue
            a, b = (self._edge_pose(i, edge, t, over)[i] for t in (0.0, 1.0))
            t = (at[k] - a[k]) / (b[k] - a[k]) if b[k] != a[k] else 0.0
            off = abs(at[1 - k] - a[1 - k])
            if best is None or off < best[0]:
                best = (off, edge, float(t), abs(b[k] - a[k]), over)
        return best[1:] if best else (self.edge[i][0], 0.5, 1.0, False)

    def _move_edge(self, i, step):
        rng = self.rng
        edge, t, span, over = self._where(i)
        roll = rng.random()
        if roll < 0.2:
            return self._edge_pose(i, rng.choice(self.edge[i]), rng.random(), self._any_way(i))
        if roll < 0.35 and len(self.loose_edge) > 1:
            j = rng.choice(self.loose_edge)
            if j != i:
                e2, t2, _, over2 = self._where(j)
                if e2 in self.edge[i] and edge in self.edge[j]:
                    return {
                        **self._edge_pose(i, e2, t2, over),
                        **self._edge_pose(j, edge, t, over2),
                    }
        if i in self.either and roll > 0.85:
            return self._edge_pose(i, edge, t, not over)
        t = min(1.0, max(0.0, t + rng.gauss(0, step) / max(span, 1.0)))
        return self._edge_pose(i, edge, t, over)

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

    def _middle(self, i) -> tuple[float, float]:
        x0, y0, x1, y1 = self.s.rects[i].tolist()
        return (x0 + x1) / 2, (y0 + y1) / 2

    def _about(self, i, middle, turn):
        """The pose of part ``i`` turned ``turn`` with its middle there. Many a footprint has its
        origin at pin 1: turned about that, a relay lands a body's length away."""
        x0, y0, x1, y1 = self.s._turn(i, turn % 360)[1].tolist()
        return middle[0] - (x0 + x1) / 2, middle[1] - (y0 + y1) / 2, turn % 360

    def _move_inner(self, step):
        rng, s = self.rng, self.s
        i = rng.choice(self.single)
        roll = rng.random()
        anchor = self._anchor(i) if roll < 0.25 else None
        if anchor:
            return self._move_seat(i, anchor)
        x, y = s.at[i].tolist()
        if roll < 0.4:
            return {i: self._about(i, self._middle(i), s.rot[i] + rng.choice((90, 180, 270)))}
        if roll < 0.5:
            j = rng.choice(self.single)
            if j != i:
                a, b = self._middle(i), self._middle(j)
                return {i: self._about(i, b, s.rot[i]), j: self._about(j, a, s.rot[j])}
        return {i: (x + rng.gauss(0, step), y + rng.gauss(0, step), s.rot[i])}

    def _propose(self, frac, step):
        if self.groups and self.rng.random() < self.share:
            return self._move_group(self.rng.choice(self.groups), step)
        roll = self.rng.random()
        if self.loose_edge and (roll < 0.15 or not self.single):
            return self._move_edge(self.rng.choice(self.loose_edge), step)
        if self.hubs and roll < 0.15 + 0.3 * (1 - frac):
            return self._move_crew(step)
        if self.single:
            return self._move_inner(step)
        return self._move_group(self.rng.choice(self.groups), step)

    # ── channels, :mod:`.channels` ────────────────────────────────────────
    def _row_at(self, g, row, rel, edge, middle, pitch, over=False):
        """The group's poses with its anchors along ``edge`` at ``pitch``, their middle at
        ``middle`` (0 to 1) of the edge, or as near to it as the row fits."""
        ends = [self._edge_pose(row[0][0], edge, t, over)[row[0][0]] for t in (0.0, 1.0)]
        k = 0 if edge in ("top", "bottom") else 1
        lo, hi = ends[0][k], ends[1][k]
        n = len(row) - 1
        pitch = min(abs(pitch), (hi - lo) / max(n, 1))
        start = min(max(_lerp(lo, hi, middle) - pitch * n / 2, lo), hi - pitch * n)
        first = (start, ends[0][1]) if k == 0 else (ends[0][0], start)
        return channels.poses(row, rel, first, (pitch, 0.0) if k == 0 else (0.0, pitch), ends[0][2])

    def _fresh(self, g):
        """A start: the anchors evenly along an edge or across the board, their parts on them."""
        rng, (x0, y0, x1, y1) = self.rng, self.problem.rect
        row, n = list(g.channels), len(g.channels)
        rel = [(0.0, 0.0, 0.0)] * len(row[0])
        if g.edges:
            edge = rng.choice(g.edges)
            span = x1 - x0 if edge in ("top", "bottom") else y1 - y0
            return self._row_at(g, row, rel, edge, 0.5, span / n, self._any_way(row[0][0]))
        flat = (x1 - x0 > y1 - y0) == (rng.random() < 0.7)
        pitch = ((x1 - x0) / (n + 1), 0.0) if flat else (0.0, (y1 - y0) / (n + 1))
        first = (
            (x0 + pitch[0], rng.uniform(y0, y1)) if flat else (rng.uniform(x0, x1), y0 + pitch[1])
        )
        return channels.poses(row, rel, first, pitch, 0.0)

    def _move_group(self, g, step):
        rng, s = self.rng, self.s
        row, rel, pitch = channels.frame(s, g)
        turn, start = s.rot[row[0][0]], s.at[row[0][0]].tolist()
        roll = rng.random()
        if len(rel) > 1 and roll < 0.65:
            rel = self._move_role(row[rng.randrange(len(row))], rel, turn, step)
        elif roll < 0.72:
            if rng.random() < 0.5:
                row = row[::-1]
            else:
                a, b = rng.sample(range(len(row)), 2)
                row[a], row[b] = row[b], row[a]
        elif g.edges:
            return self._slide_row(g, row, rel, pitch, step)
        elif roll < 0.8:
            pitch = (pitch[1], pitch[0]) if rng.random() < 0.5 else (-pitch[0], -pitch[1])
            mid = (len(row) - 1) / 2
            old = channels.frame(s, g)[2]
            start = [start[k] + mid * (old[k] - pitch[k]) for k in (0, 1)]
        elif roll < 0.87:
            turn = (turn + rng.choice((90, 180, 270))) % 360
        elif roll < 0.93:
            k = 0 if abs(pitch[0]) > abs(pitch[1]) else 1
            more = rng.gauss(0, step / 2)
            pitch = (pitch[0] + more, 0.0) if k == 0 else (0.0, pitch[1] + more)
            start[k] -= more * (len(row) - 1) / 2
        else:
            start = [start[0] + rng.gauss(0, step), start[1] + rng.gauss(0, step)]
        return self._changed(channels.poses(row, rel, start, pitch, turn))

    def _changed(self, poses):
        """Those that are not where the part is already: a move is as dear as it has parts."""
        s = self.s
        out = {
            i: p
            for i, p in poses.items()
            if abs(p[0] - s.at[i, 0]) + abs(p[1] - s.at[i, 1]) > 1e-3 or p[2] != s.rot[i]
        }
        return out or poses

    def _slide_row(self, g, row, rel, pitch, step):
        """Along the edge, tighter or wider, or to another edge."""
        rng = self.rng
        edge, t0, span, over = self._where(row[0][0])
        middle = (t0 + self._where(row[-1][0])[1]) / 2
        pitch = max(map(abs, pitch))
        roll = rng.random()
        if roll < 0.2 and len(g.edges) > 1:
            return self._row_at(g, row, rel, rng.choice(g.edges), rng.random(), pitch, over)
        if row[0][0] in self.either and roll > 0.9:
            # the connectors alone: their parts stay where they are
            ends = [self._where(ch[0])[:2] for ch in row]
            turned = zip(row, ends, strict=True)
            return {
                i: p for ch, at in turned for i, p in self._edge_pose(ch[0], *at, not over).items()
            }
        if roll < 0.6:
            pitch += rng.gauss(0, step / 2)
        else:
            middle += rng.gauss(0, step) / max(span, 1.0)
        return self._row_at(g, row, rel, edge, min(1.0, max(0.0, middle)), pitch, over)

    def _offset(self, i, turn) -> tuple[float, float]:
        """From the origin of part ``i``, turned ``turn``, to its middle."""
        x0, y0, x1, y1 = self.s._turn(i, turn)[1].tolist()
        return (x0 + x1) / 2, (y0 + y1) / 2

    def _settle_groups(self, bad) -> None:
        """Mend the channels that do not fit without making them unalike: one role at a time goes
        to the best place there is for it in all of them."""
        s = self.s
        for g in self.groups:
            for _ in range(3):
                here = [
                    r
                    for r in range(1, len(g.channels[0]))
                    if any(ch[r] in bad for ch in g.channels)
                ]
                if not here:
                    break
                roles = sorted(here, key=lambda r: s.parts[g.channels[0][r]].area)
                settled = [self._settle_role(g, r) for r in roles]
                if not any(settled):
                    break
                bad = self._bad()

    def _settle_role(self, g, k) -> bool:
        s = self.s
        row, rel, pitch = channels.frame(s, g)
        turn, start = s.rot[row[0][0]], s.at[row[0][0]].tolist()
        i, (x, y, q) = row[0][k], rel[k]
        a = self._offset(i, q)
        best, pose = -1e-6, None
        for r in np.arange(0.0, 24.1, 0.75).tolist():
            for n in range(16 if r else 1):
                for q2 in (q, (q + 90) % 360, (q + 180) % 360, (q + 270) % 360):
                    b = self._offset(i, q2)
                    ang = n * math.pi / 8
                    new = (
                        x + a[0] - b[0] + r * math.cos(ang),
                        y + a[1] - b[1] + r * math.sin(ang),
                        q2,
                    )
                    all_of_them = channels.poses(
                        row, [*rel[:k], new, *rel[k + 1 :]], start, pitch, turn
                    )
                    delta, token = s.try_move({ch[k]: all_of_them[ch[k]] for ch in row}, best)
                    if token:
                        s.undo(token)
                    if delta < best:
                        best, pose = delta, {ch[k]: all_of_them[ch[k]] for ch in row}
        if pose:
            s.try_move(pose)
        return bool(pose)

    def _bad(self) -> set[int]:
        s = self.s
        return {s.index[r] for a, b, _ in s.overlaps() for r in (a, b)} | {
            s.index[r] for r in s.off_board()
        }

    def _move_role(self, channel, rel, turn, step):
        """A new place round the anchor for one part of the channel, or two parts change places."""
        rng, rel = self.rng, list(rel)
        k = rng.randrange(1, len(rel))
        x, y, q = rel[k]
        roll = rng.random()
        anchor = self._anchor(channel[k]) if roll < 0.25 else None
        if anchor:
            i = channel[k]
            wx, wy, wq = self._move_seat(i, anchor)[i]
            ax, ay = self.s.at[channel[0]].tolist()
            rel[k] = (*_rotate2(wx - ax, wy - ay, -turn), (wq - turn) % 360)
        elif roll < 0.4:
            q2 = (q + rng.choice((90, 180, 270))) % 360
            a, b = self._offset(channel[k], q), self._offset(channel[k], q2)
            rel[k] = (x + a[0] - b[0], y + a[1] - b[1], q2)
        elif roll < 0.5 and len(rel) > 2:
            j = rng.choice([n for n in range(1, len(rel)) if n != k])
            (u, v, p), a = rel[j], self._offset(channel[k], q)
            b = self._offset(channel[j], p)
            rel[k] = (u + b[0] - a[0], v + b[1] - a[1], q)
            rel[j] = (x + a[0] - b[0], y + a[1] - b[1], p)
        else:
            rel[k] = (x + rng.gauss(0, step), y + rng.gauss(0, step), q)
        return rel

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
            _, t, _, over = self._where(i)
            off = min(
                math.dist(self.s.at[i], self._edge_pose(i, e, t, over)[i][:2])
                for e in self.edge[i]
            )
            off = max(off, self._sticks_out(i))
            out.append(
                {
                    "constraint": f"edge: {ref} {edge}",
                    "met": off <= 0.05,
                    "broken_by_mm": round(off, 2),
                    # the row is about the place: which way round is right, nobody could say
                    **({"facing": "not known"} if facing_unknown(self.s.parts[i]) else {}),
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
        self.taken_off += len(gone)
        for i in gone:
            del self.edge[i]
            self.wish.discard(i)
        self.inner = sorted([*self.inner, *gone])
        self.groups = [g for g in self.groups if not set(g.members) & set(gone)]
        grouped = {i for g in self.groups for i in g.members}
        self.single = [i for i in self.inner if i not in grouped]
        self.loose_edge = sorted(i for i in self.edge if i not in grouped)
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
        if self.groups and (bad := self._bad()):
            self._settle_groups(bad)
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
            tries = [
                self._edge_pose(i, e, k / 40, over)[i]
                for over in ((False, True) if i in self.either else (False,))
                for e in self.edge[i]
                for k in range(41)
            ]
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


def _moves(run) -> int:
    return 1200 * max(run.choices, 10)


def _wrong(run, hold) -> tuple[int, int, int, float]:
    """What holes in the corners must not make worse: faults, too little room across an isolation
    barrier, connectors taken off their edge, and how many mm are missing in all."""
    broken = [row for row in run.rows(hold) if not row["met"]]
    faults = len(run.s.overlaps()) + len(run.s.off_board()) + len(broken)
    gap = isolation(run.s)
    by = sum(row.get("broken_by_mm") or 0.0 for row in broken)
    if close := gap is not None and gap["met"] is False:
        by += gap["wanted_mm"] - gap["mm"]
    return faults, int(close), run.taken_off, round(by, 1)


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
    starts: int = STARTS,
    again: bool = True,
) -> Solution:
    """One floorplan of ``problem`` under ``brief``. Raises :class:`BriefError` when the brief
    cannot hold. ``declared`` is ``{cap: "U3.5"}``; ``weights`` overrides :data:`cost.W` and may
    carry ``{"nets": {net: factor}}``; ``warm`` improves the poses the problem came with; ``hold``
    names parts that stay where the problem has them, taken as they are; ``starts`` is how many
    times the search begins afresh, the best of them being kept. Where the mounting holes do not
    work out in the corners there is a second search as long as the first; without ``again`` there
    is none, and the solution is the first one and ``unfinished`` (#1271)."""
    brief = brief if isinstance(brief, Brief) else Brief.from_dict(brief)
    brief.check(problem, hold)

    def best_start(corners):
        """The best start, and before it what is wrong with it: :func:`_wrong`."""
        best = None
        for again in range(1 if warm else starts):
            run = Annealer(
                problem,
                brief,
                declared=declared,
                weights=weights,
                variant=variant + again * 1000,
                edge_parts=edge_parts,
                hold=hold,
                corners=corners,
            )
            if corners and not run.corners:
                return None
            run.run(moves or _moves(run), warm=warm)
            wrong = _wrong(run, hold)
            # with holes in the corners all of it counts before the cost
            key = wrong if corners else wrong[:1], round(run.s.total(), 2)
            if best is None or key < best[0]:
                best = key, wrong, run
            if not run.free:
                break
        return best[1:]

    best = best_start(True) if edge_parts == "connectors" and not warm else None
    searches, amiss = 1, best is not None and any(best[0])
    if best is None or (amiss and again):
        # no hole to put there, or something does not work out with them there: as without them
        searches = 1 if best is None else 2
        plain = best_start(False)
        best = plain if best is None or plain[0] < best[0] else best
    run = best[1]
    s = run.s
    lined_up = line_up(s, set(run.single))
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
        "moves": moves or _moves(run),
        "variant": variant,
        "lined_up": lined_up,
        "edge_parts": {s.parts[i].ref: run._where(i)[0] for i in sorted(run.edge)},
        "corner_holes": sorted(s.parts[i].ref for i in run.corners),
        "channels": [
            {
                "parts": [[s.parts[i].ref for i in ch] for ch in g.channels],
                "alike": channels.alike(s, g),
            }
            for g in run.groups
        ],
        "overlaps": overlaps,
        "off_board": off,
        "constraints": rules,
        "links": limits,
        "isolation": isolation(s),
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
        searches,
        unfinished=amiss and not again,
    )
