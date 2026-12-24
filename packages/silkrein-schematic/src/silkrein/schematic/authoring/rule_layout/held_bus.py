"""The wires to a bus when somebody moved a part on it by hand.

Each side of the moved part with signals of the bus gets its wires, names and slanted entries anew,
on a stretch of bus of its own, and the stretches are joined round what is in the way. Where that
costs more than names do, the pins get names alone. A bus that leads from no pin to another goes,
and the names on the wires join them.
"""

from __future__ import annotations

import itertools
import math
from collections import Counter, defaultdict

from .buses import walk
from .grid import G, boxes_overlap, on_segment, point, segment_in_box, text_width
from .held_ways import BEND, NAMED, STEPS, TEXT, Ground, grid_points, pieces, route
from .paint import _merged

_NEAR = 3  # grid steps from a pin to its entry at least
_SPARE = 14  # and so many more than its name needs at most
_SHORT = 2 * TEXT  # of a wire that is a step too short for its name
_COVERED = 3  # steps the whole row goes further out for a name that lies on nothing
_ROUTES = 4  # places for which the way to the rest of the bus is sought
_BACK = {"left": "right", "right": "left", "up": "down", "down": "up"}


def tap_again(d, moved):
    """Draw the buses of ``d`` again that lead to a part of ``moved`` or lie under one."""
    bodies, before = [d.body(r) for r in moved], list(d.buses)
    bodies += [_strip(*d.lead(q)) for r in moved for q in d.pins(r)]
    for bus in before:
        members, points, at, side = bus
        strokes = list(itertools.pairwise(points))
        mine = [e for e in d.bus_entries if any(on_segment(_foot(e), *s) for s in strokes)]
        pins = [q for r in moved for q in d.pins(r) if q.net in members]
        for q in pins:
            _let_go(d, q, {e[0] for e in mine})
        marks = {spot for n, spot, _s in d.labels if n in members}
        live = [e for e in mine if e[0] in marks and not _under(_foot(e), e[0], bodies)]
        name = d.label_box(d.bus_name(members), at, side)
        clear = not any(_under(*s, bodies) for s in strokes) \
            and not any(boxes_overlap(name, b) for b in bodies)  # fmt: skip
        if live == mine and clear and not pins:
            continue
        i = d.buses.index(bus)
        d.buses.pop(i)
        d.bus_entries = [e for e in d.bus_entries if e not in mine]
        if line := _Bus(d, live, strokes, bodies).drawn(pins):
            d.buses.insert(i, (members, line, None, "right"))


def _let_go(d, pin, entries):
    """Take off the old wire to the bus when the pin, moved along it, still lies on it."""
    own = [(a, b) for n, a, b in d.wires if n == pin.net]
    piece = next(g for g in pieces(own, (), {pin.at}) if pin.at in g)
    if piece & entries:
        d.wires = [w for w in d.wires if w[0] != pin.net or w[1] not in piece]
        d.labels = [x for x in d.labels if x[0] != pin.net or x[1] not in piece]


def _foot(entry):
    """Where an entry meets its bus."""
    (x, y), (dx, dy) = entry
    return point((x + dx, y + dy))


def _strip(a, b, by=0.1):
    """The line of a pin as a narrow box."""
    (x0, x1), (y0, y1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
    return x0 - by, y0 - by, x1 + by, y1 + by


def _under(a, b, bodies):
    box = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
    return any(segment_in_box(box[:2], box[2:], body) for body in bodies)


class _Bus:
    """One bus while it is drawn again: its ``entries``, and its line as ``steps`` of the grid."""

    def __init__(self, d, entries, strokes, bodies):
        self.d, self.entries = d, list(entries)
        self.steps = {s for a, b in strokes for s in _steps(a, b) if not _under(*s, bodies)}
        self._prune()

    def drawn(self, pins):
        """The points of the line with the wires of ``pins`` on it; empty without a bus."""
        sides = defaultdict(list)
        for q in pins:
            sides[q.ref, q.out].append(q)
        for (_ref, out), row in sorted(sides.items()):
            self._tap(row, out)
        taps = Counter(n for n, at, _s in self.d.labels if at in {e[0] for e in self.entries})
        if max(taps.values(), default=0) < 2 or not self._join():
            return ()
        self.d.bus_entries += self.entries
        return tuple(walk(_strokes(self.steps)))

    def _prune(self):
        """Take off what leads to no entry."""
        feet = set(map(_foot, self.entries))
        while True:
            ends = Counter(p for s in self.steps for p in s)
            bare = {s for s in self.steps for p in s if ends[p] == 1 and p not in feet}
            if not bare:
                break
            self.steps -= bare
        alone = [g for g in pieces(self.steps, (), ()) if not g & feet]  # a ring
        self.steps = {s for s in self.steps if not any(s[0] in g for g in alone)}

    def _join(self):
        """Join the stretches to one line. False where no way is free."""
        feet = set(map(_foot, self.entries))
        while len(parts := pieces(self.steps, (), feet)) > 1:
            near = min(parts, key=lambda g: (len(g), min(g)))
            rest = {p for g in parts if g is not near for p in g}
            way, _cost = route(self.d, Ground(self.d, ""), dict.fromkeys(near), rest)
            if not way:
                return False
            self._add(way)
        return True

    def _add(self, way):
        self.steps |= {s for a, b in itertools.pairwise(way) for s in _steps(a, b)}

    # --- one side of a part
    def _tap(self, row, out):
        """Lead the pins of a ``row``, which all point ``out``, to the bus. They stay as they are
        where names cost less."""
        places = sorted(self._places(row, out), key=lambda p: p[:2])
        goals, best, most = {p for s in self.steps for p in s}, None, NAMED * len(row)
        ground = Ground(self.d, "")  # the ways of the bus itself
        for least, _k, cost, taps, line in places[:_ROUTES]:
            if least > most:
                break
            way, more = [], 0
            if goals:
                own = ground.also([(q.at, e[0]) for q, e in taps])
                way, more = route(self.d, own, dict.fromkeys(line), goals, most=most - cost)
            if way or not goals:
                best, most = (taps, line, way), cost + more - 1
        if best is None:
            return
        taps, line, way = best
        for q, entry in taps:
            self.d.wire(q.net, q.at, entry[0])
            self.d.label(q.net, entry[0], _BACK[STEPS[out]])
            self.entries.append(entry)
        self._add((min(line), max(line)))
        self._add(way)

    def _places(self, row, out):
        """``(least cost, steps to the entries, cost here, [(pin, entry)], points of the line)``
        for each place where the bus may run past the pins."""
        d, i = self.d, 0 if out[0] else 1  # the axis the wires go along
        grounds = {n: Ground(d, n).also(self.steps) for n in {q.net for q in row}}
        grounds[""] = Ground(d, "")
        far = max(q.at[i] * out[i] for q in row)
        need = math.ceil(max(text_width(q.net) for q in row)) + 1
        for k, slant in itertools.product(range(_NEAR, need + _SPARE + 1), (1, -1)):
            x = (far + k * G) * out[i]
            way = tuple(2 * G * (out[j] if j == i else slant) for j in (0, 1))
            taps = [(q, (point((x, q.at[1]) if i == 0 else (q.at[0], x)), way)) for q in row]
            feet = [_foot(e) for _q, e in taps]
            line = grid_points(min(feet), max(feet))
            cost = self._price(grounds, taps, out, line)
            if cost is not None:
                cost += abs(k - need) if k >= need else _SHORT * (need - k) * len(row)
                yield cost + self._away(line, i), k, cost, taps, line

    def _price(self, grounds, taps, out, line):
        """What these wires and this stretch of bus lie on or cross, ``None`` where they cannot
        go."""
        d, cost, blank = self.d, 0, grounds[""]
        ends = [min(line), max(line), *(_foot(e) for _q, e in taps)]
        if not all(blank.may_end(p) and p not in blank.pins for p in ends) \
                or not all(grounds[q.net].may_end(e[0]) for q, e in taps):
            return None
        legs = [(q.net, *s) for q, e in taps for s in _steps(q.at, e[0], out)]
        legs += [("", *s) for s in itertools.pairwise(sorted(line))]
        for net, a, b in legs:
            price = grounds[net].cost(a, b)
            if price is None:
                return None
            cost += price - 1
        for q, e in taps:
            box = d.label_box(q.net, e[0], _BACK[STEPS[out]])
            hits = sum(boxes_overlap(box, b) for b in blank.texts)
            hits += sum(segment_in_box(*w, box) for w in blank.foreign)
            cost += max(TEXT, _COVERED * len(taps)) * hits
        return cost

    def _away(self, line, i):
        """The least the way from this stretch to the rest of the bus costs."""
        (a, b), j = (min(line), max(line)), 1 - i
        return min((
            round((abs(p[i] - a[i]) + max(0, a[j] - p[j], p[j] - b[j])) / G)
            + BEND * (p[i] != a[i])
            for s in self.steps for p in s
        ), default=0)  # fmt: skip


def _steps(a, b, way=None):
    """The steps of the grid on a line; from ``a`` on when they go ``way``, else sorted."""
    on = sorted(grid_points(a, b), reverse=way is not None and sum(way) < 0)
    return list(itertools.pairwise(on))


def _strokes(steps):
    """The longest level and upright strokes over the steps, cut where two of them meet."""
    lines, ways = defaultdict(list), defaultdict(set)
    for a, b in steps:
        i = 0 if a[1] == b[1] else 1
        lines[i, a[1 - i]].append(sorted((a[i], b[i])))
        ways[a].add(i)
        ways[b].add(i)
    out = []
    for (i, at), spans in sorted(lines.items()):
        knots = {p[i] for p, both in ways.items() if len(both) > 1 and p[1 - i] == at}
        for lo, hi in _merged(spans):
            on = sorted({lo, hi, *(v for v in knots if lo < v < hi)})
            ends = [(v, at) if i == 0 else (at, v) for v in on]
            out += itertools.pairwise(ends)
    return out
