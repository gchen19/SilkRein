"""The cheapest way for a new wire on a finished drawing."""

from __future__ import annotations

import copy
import heapq
import itertools
import math
from collections import defaultdict

from .counts import solid_body
from .grid import G, on_segment, point, segment_in_box
from .open_back import ROUND, open_backs

STEPS = {(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}
BEND, CROSSING, TEXT = 4, 12, 6  # what a wire costs besides its length, in grid steps
BEHIND = 2  # and for each step up the open back of a header
NAMED = 24  # a wire that costs more is not drawn where a glyph or a name can stand
_ROOM = 12  # grid steps a wire may leave the drawing by
_CLEAR = 0.6  # millimetres a wire keeps from a body


class CannotHoldError(ValueError):
    """The moved parts cannot be wired where they stand."""


def _wider(box, by):
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def _within(p, box, eps=0.01):
    """Is the point in the box or on its edge?"""
    return box[0] - eps <= p[0] <= box[2] + eps and box[1] - eps <= p[1] <= box[3] + eps


def inward(q):
    """One grid step from the tip of a pin towards its body."""
    return point((q.at[0] - q.out[0] * G, q.at[1] - q.out[1] * G))


def shaft(d, q):
    """The points of the grid on the drawn line of a pin, but for its tip. A wire over one of them
    reads as joined to the pin."""
    (x, y), end = d.lead(q)
    steps = round((abs(x - end[0]) + abs(y - end[1])) / G)
    return {point((x - q.out[0] * G * i, y - q.out[1] * G * i)) for i in range(1, steps + 1)}


def pieces(wires, marks, tips) -> list[set]:
    """The points of a net in groups that hang together by wire, or lie on one another."""
    out: list[tuple[set, list]] = []
    alone = [({p}, []) for p in sorted({*marks, *tips})]
    for start, legs_of in alone + [(set(w), [w]) for w in wires]:
        points, own, apart = start, legs_of, []
        for other, legs in out:
            touch = points & other or any(on_segment(p, *leg) for p in points for leg in legs) \
                or any(on_segment(p, *leg) for p in other for leg in own)  # fmt: skip
            if touch:
                points, own = points | other, own + legs
            else:
                apart.append((other, legs))
        out = [*apart, (points, own)]
    return [p for p, _legs in out]


def _grid(p):
    """The point in grid steps; a part off the grid cannot be wired."""
    x, y = p[0] / G, p[1] / G
    if abs(x - round(x)) > 0.01 or abs(y - round(y)) > 0.01:
        msg = "a moved part stands off the 1.27 mm grid"
        raise CannotHoldError(msg)
    return round(x), round(y)


class Ground:
    """What a wire of one net meets on its way, or, of the net "", a bus."""

    def __init__(self, d, net):
        pins = [q for r in d.parts for q in d.pins(r)]
        bodies = [(d.body(r), d.pins(r)) for r in d.parts]
        bodies += [(b, ()) for n, *g in d.powers if n != net for b in d.glyph_boxes(n, *g)[:1]]
        self.bodies = [solid_body(_wider(b, _CLEAR), qs) for b, qs in bodies]
        self.texts = [b for p in d.powers for b in d.glyph_boxes(*p)[1:]]
        self.texts += [d.label_box(*x) for x in d.labels] + [d.note_box(*n) for n in d.notes]
        self.texts += [box for _name, box in d.bus_labels()] + [b for _pin, b in d.cross_boxes()]
        self.foreign = [(a, b) for n, a, b in d.wires if n != net]
        self.foreign += [s for _members, points, *_ in d.buses for s in itertools.pairwise(points)]
        self.own = [(at, d.glyph_boxes(n, at, turn)[0])
                    for n, at, turn in d.powers if n == net]  # fmt: skip
        # where a wire of the net can neither end nor pass: a pin, and a name or a symbol of others
        self.pins = {q.at for q in pins if q.net != net}
        self.pins |= {at for n, at, *_ in (*d.labels, *d.powers) if n != net}
        self.leads = {frozenset((q.at, inward(q))) for q in pins}
        self.shafts = set().union(*(shaft(d, q) for q in pins))
        backs = open_backs(d, ROUND)
        self.backs = [((x0, min(rows)), (x1, max(rows))) for _r, x0, x1, rows in backs]
        self._solid, self._soft = _by_column(self.bodies), _by_column(self.texts)
        self._met = defaultdict(list)  # point of the grid -> the lines through it
        for line in self.foreign:
            for p in _on_grid(*line):
                self._met[p].append(line)
        self._known = {}

    def also(self, lines):
        """This ground with more ``lines`` on it that are foreign to the wire."""
        out = copy.copy(self)
        out.foreign, out._met, met = [*self.foreign, *lines], self._met.copy(), set()
        for line in lines:
            for p in _on_grid(*line):
                out._met[p] = [*out._met.get(p, ()), line]
                met.add(p)
        out._known = {(a, b): v for (a, b), v in self._known.items() if b not in met}
        return out

    def may_end(self, p):
        """Can the wire end or fork here? On a foreign line it would be joined to it."""
        return not self._met.get(p)

    def cost(self, a, b):
        """The price of the step from ``a`` to ``b``, ``None`` where no wire can go."""
        if (a, b) not in self._known:
            self._known[a, b] = self._cost(a, b)
        return self._known[a, b]

    def _cost(self, a, b):
        column = round(b[0] / G)
        if b in self.pins or b in self.shafts or frozenset((a, b)) in self.leads:
            return None
        if any(segment_in_box(a, b, box) for box in self._solid[column]):
            return None
        price = 1 + TEXT * any(segment_in_box(a, b, box) for box in self._soft[column])
        price += BEHIND * any(
            a[0] == b[0] and x0 < a[0] < x1 and y0 <= min(a[1], b[1]) and max(a[1], b[1]) <= y1
            for (x0, y0), (x1, y1) in self.backs)  # fmt: skip
        # it may end at a symbol of its own net, and had better not run through it or round it
        price += CROSSING * any(
            segment_in_box(a, b, box) or (at not in (a, b) and _within(a, box) and _within(b, box))
            for at, box in self.own)  # fmt: skip
        for c, e in self._met.get(b, ()):
            if b in (c, e) or on_segment(a, c, e):
                return None
            price += CROSSING
        return price


def _by_column(boxes):
    """``{column of the grid: the boxes a step to a point in it may enter}``."""
    out = defaultdict(list)
    for box in boxes:
        for x in range(math.floor(box[0] / G) - 1, math.ceil(box[2] / G) + 2):
            out[x].append(box)
    return out


def _on_grid(a, b, eps=1e-3):
    """The points of the grid on a level or upright line, which may itself lie beside it."""
    ranges = [
        range(math.ceil((min(v) - eps) / G), math.floor((max(v) + eps) / G) + 1)
        for v in zip(a, b, strict=True)
    ]
    return [point((x * G, y * G)) for x, y in itertools.product(*ranges)]


def grid_points(a, b):
    """The grid points of a level or upright line."""
    (x0, y0), (x1, y1) = sorted((_grid(a), _grid(b)))
    return {point((x * G, y * G)) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}


def route(d, ground, starts, goals, legs=(), most=math.inf):
    """``(points, cost)`` of the cheapest wire over the ``ground`` from one of ``starts``, ``{point:
    the way it leaves there or None}``, to one of ``goals`` or a point on ``legs``; ``([], 0)``
    without one that costs at ``most`` so much."""
    targets = {_grid(p) for p in set(goals).union(*(grid_points(a, b) for a, b in legs))}
    ends = [d.extent(), *((*p, *p) for p in starts)]
    x0, y0 = (min(e[i] for e in ends) / G - _ROOM for i in (0, 1))
    x1, y1 = (max(e[i] for e in ends) / G + _ROOM for i in (2, 3))
    count = itertools.count()
    heap, came = [], {}  # (point, way in) -> the one before it
    for p in sorted(filter(ground.may_end, starts)):
        heapq.heappush(heap, (0, next(count), _grid(p), starts[p], None))
    while heap and targets:
        cost, _n, at, way, before = heapq.heappop(heap)
        if cost > most:
            break
        if (at, way) in came:
            continue
        came[at, way] = before
        here = point((at[0] * G, at[1] * G))
        if at in targets and ground.may_end(here):
            return [point((x * G, y * G)) for x, y in _corners(_back(came, (at, way)))], cost
        for step in STEPS:
            if way and step == (-way[0], -way[1]):
                continue
            to = (at[0] + step[0], at[1] + step[1])
            if (to, step) in came or not (x0 <= to[0] <= x1 and y0 <= to[1] <= y1):
                continue
            price = ground.cost(here, point((to[0] * G, to[1] * G)))
            if price is not None:
                turn = BEND if way and step != way else 0
                heapq.heappush(heap, (cost + price + turn, next(count), to, step, (at, way)))
    return [], 0


def _back(came, state):
    """The points of the way that led to a state, from its start on."""
    out = []
    while state:
        out.append(state[0])
        state = came[state]
    return out[::-1]


def _corners(path):
    """The points where the path turns, with its two ends."""
    keep = [
        b
        for a, b, c in zip(path, path[1:], path[2:], strict=False)
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1])
    ]
    return [path[0], *keep, path[-1]]
