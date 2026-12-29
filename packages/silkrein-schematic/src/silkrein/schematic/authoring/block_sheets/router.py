"""The shortest quiet way for a wire over the drawing grid, and what a drawn net costs in the same
price."""

from __future__ import annotations

import collections
import heapq
import itertools
import math

from ..rule_layout.counts import crossing
from ..rule_layout.emission import split_wire
from ..rule_layout.grid import G
from ..rule_layout.scene import Scene, box_hit
from .boxes import name_boxes
from .wiring import all_pins, on_wires

BEND, CROSS = 5, 9  # what a bend and a crossing cost, in grid steps
STEPS = 60000  # and how far the router looks
TURNS = 8  # what turning a part over or a chain straight has to save, in the same price


class Router:
    """The shortest quiet way over the grid between what is on the sheet."""

    def __init__(self, d, net):
        self.g, self.net = G, net
        sc = Scene(d)
        self.solid = (
            [(b, 0.3) for b in sc.bodies]
            + [(b, 0.15) for b in sc.texts]
            + [(b, -0.4 if g[0] == net else 0.4) for g in d.powers for b in d.glyph_boxes(*g)]
            + [(b, 0.1) for b in sc.crosses]
        )
        own = [d.label_box(*x) for x in d.labels if x[0] == net]
        self.solid += [(b, 0.1) for n, _at, _s, flag, b in name_boxes(d) if flag and n != net]
        self.solid = [(b, p) for b, p in self.solid if b not in own]
        self.points, self.level, self.upright = set(), {}, {}
        self.taken = set()  # edges that run on a foreign wire or pin
        for n, a, b in [*d.wires, *((n, a, b) for a, b, n in sc.stubs)]:
            if n == net and n is not None:
                continue
            (x0, x1), (y0, y1) = (sorted(v) for v in zip(self.of(a), self.of(b), strict=True))
            line = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
            self.points |= {line[0], line[-1]}
            for p in line[1:-1]:
                (self.level if y0 == y1 else self.upright)[p] = n
            self.taken |= {frozenset(e) for e in itertools.pairwise(line)}
        self.points |= {self.of(at) for at, n, _r, _o in sc.pins if n != net}
        self.points |= {self.of(at) for n, at, *_ in d.powers if n != net}
        xs = [v for b, _p in self.solid for v in (b[0], b[2])]
        ys = [v for b, _p in self.solid for v in (b[1], b[3])]
        self.box = (*self.of((min(xs) - 8, min(ys) - 8)), *self.of((max(xs) + 8, max(ys) + 8)))
        self.known = {}

    def of(self, p):
        return round(p[0] / self.g), round(p[1] / self.g)

    def mm(self, p):
        return round(p[0] * self.g, 4), round(p[1] * self.g, 4)

    def hit(self, p, q):
        k = frozenset((p, q))
        if k not in self.known:
            a, b = self.mm(p), self.mm(q)
            self.known[k] = k in self.taken or any(box_hit(a, b, bx, pad) for bx, pad in self.solid)
        return self.known[k]

    def way(self, start, goals, out=None):
        """``[point, ...]`` in mm from ``start`` (leaving along ``out``) to one of ``goals``."""
        start, goals = self.of(start), {self.of(p) for p in goals}
        if start in goals or not goals:
            return []
        gx0, gx1 = min(p[0] for p in goals), max(p[0] for p in goals)
        gy0, gy1 = min(p[1] for p in goals), max(p[1] for p in goals)

        def left(p):
            return max(gx0 - p[0], 0, p[0] - gx1) + max(gy0 - p[1], 0, p[1] - gy1)

        best, todo = {(start, out): (0, None)}, [(left(start), 0, start, out)]
        for _ in range(STEPS):
            if not todo:
                return None
            _f, cost, p, way = heapq.heappop(todo)
            if best[p, way][0] < cost:
                continue
            if p in goals:
                path, at = [p], (p, way)
                while at := best[at][1]:
                    path.append(at[0])
                return self._straight(path[::-1])
            for step in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if way and (step == (-way[0], -way[1]) or (p == start and out and step != out)):
                    continue
                q = (p[0] + step[0], p[1] + step[1])
                if not (self.box[0] <= q[0] <= self.box[2] and self.box[1] <= q[1] <= self.box[3]):
                    continue
                if q in self.points or self.hit(p, q):
                    continue
                across = self.upright if step[1] == 0 else self.level
                along = self.level if step[1] == 0 else self.upright
                if q in along or ((p in self.level or p in self.upright) and way != step):
                    continue  # no turn on a foreign wire
                more = cost + 1 + BEND * (way is not None and way != step) + CROSS * (q in across)
                if q in goals and q in across:
                    continue
                if more < best.get((q, step), (math.inf,))[0]:
                    best[q, step] = more, (p, way)
                    heapq.heappush(todo, (more + left(q), more, q, step))
        return None

    def _straight(self, path):
        keep = [
            path[0],
            *(
                q
                for p, q, r in zip(path, path[1:], path[2:], strict=False)
                if (q[0] - p[0], q[1] - p[1]) != (r[0] - q[0], r[1] - q[1])
            ),
            path[-1],
        ]
        return [self.mm(p) for p in keep]


def join_pins(d, net, pins, have=()) -> bool:
    """Wire these pins of the net to one another and to its wires (or to the points ``have``), one
    after the other."""
    todo = sorted(pins, key=lambda q: (q.at, q.ref, q.num))
    mine = {q.at for q in todo}
    have = set(have) or on_wires(d, net) or {q.at for q in all_pins(d) if q.net == net} - mine
    if not have:
        have = {todo.pop(0).at}
    while todo:
        router, ways = Router(d, net), []
        for q in todo:
            if q.at in have:
                ways = [(0, q, [])]
                break
            way = router.way(q.at, have, q.out)
            if way is None:
                return False
            ways.append((route_price([way]), q, way))
        _c, q, way = min(ways, key=lambda t: (t[0], t[1].at))
        todo.remove(q)
        for a, b in itertools.pairwise(way):
            d.wires.append((net, a, b))
        if way:
            d.wires = split_wire(d.wires, net, way[-1])
        have |= {p for p in on_wires(d, net) if not under_name(d, net, p)} | {q.at}
    return True


def under_name(d, net, p) -> bool:
    """No wire turns off under the name: it goes on from the end of it."""
    return any(
        n == net
        and p != at
        and p[1] == at[1]
        and d.label_box(n, at, s)[0] - 0.1 < p[0] < d.label_box(n, at, s)[2] + 0.1
        for n, at, s in d.labels
        if s in ("left", "right")
    )


def route_price(ways) -> float:
    """Length in grid steps and the price of the bends of these ways."""
    return sum(
        sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in itertools.pairwise(w)) / 1.27
        + BEND * max(0, len(w) - 2)
        for w in ways
    )


def net_cost(d, net) -> float:
    """Length, bends and crossings of the drawn net."""
    mine = [(a, b) for n, a, b in d.wires if n == net]
    ends = collections.defaultdict(list)
    for a, b in mine:
        ends[a].append(a[0] == b[0])
        ends[b].append(a[0] == b[0])
    bends = sum(len(v) == 2 and v[0] != v[1] for v in ends.values())
    over = sum(crossing(a, b, c, e) for a, b in mine for n, c, e in d.wires if n != net)
    return route_price([(a, b) for a, b in mine]) + BEND * bends + CROSS * over
