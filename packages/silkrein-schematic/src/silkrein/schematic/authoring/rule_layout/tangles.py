"""Wires that no arrangement keeps apart: first one thick line for a bundle, then names.

Names are the last means. A name spares a wire only when every end of the net has it, so a net
is named as a whole, and a bundle of nets between the same parts together. Each name has a high
price: it is taken where a wire goes a long way round or crosses many others, and an ordinary
small sheet keeps its wires. A pull-up of such a net stays wired to one of its pins (:mod:`.pulls`).
"""

from __future__ import annotations

import itertools
from collections import defaultdict

from .arrange import again, first, sheet_spec
from .buses import loose_bundles
from .cost import name_price
from .grid import G
from .net_use import is_auto_name
from .paint import draw_solution, tidy
from .sheet import Drawing

CROSS = 16.0  # what one crossing burdens a wire with, as in the search
LONGER = 0.35  # and one step of the way round
HEAVY = 160.0  # a wire with less burden than this is never named
SHEET = 400.0  # nor any wire of a sheet whose wires have less than this together
BUS_GAIN = 60.0  # a bus with names that are not alike has to spare so much
SHARE = 0.1  # of the effort of the first search goes into each further one
APART = 2  # grid steps from one name to the next
ROUNDS = 8
MISSES = 3  # bundles that may fail before the search for names ends


def untangle(task):
    """The best arrangement: with wires, with a bus for a bundle, and with names. Every search
    ends when ``task.stop`` says so, and none starts after that; ``task`` knows the best one all
    the while, and the one that is being searched for."""
    settled = task.found.settled
    best = first(task)
    if task.stop.why or settled:
        return best
    if loose_bundles(best.m) and _load(best) >= SHEET and not task.ended():
        best = again(task, best, best.named, True, SHARE, BUS_GAIN)
    missed = set()
    for _round in range(ROUNDS):
        load = _load(best, detail=True)
        if sum(load.values()) < SHEET or task.ended():
            break
        bundles = _bundles(best, load)
        bundle = next((k for k in bundles if k not in missed), None)
        if bundle is None or len(missed) >= MISSES:
            break
        more = bundles[bundle]
        price = sum(name_price(best.m, n, r) for n in more for r in _parts(best.m, n))
        got = again(task, best, best.named | more, best.loose, SHARE, price)
        if got is best:
            missed.add(bundle)
        best = got
    return best


def _parts(m, net):
    return {r for r, _p in m.nodes_of[net]}


def _bundles(a, load):
    """``{parts: nets}`` of the heavy nets that run between the same chips and connectors, the
    heaviest bundle first. A net has no room for its name where pins stand closer than names, a
    feedback is always wired (O5), and a name that nobody gave joins nothing but the pin of a
    connector to the rest, as in :func:`.split_nets.halves`."""
    by, never = defaultdict(set), _close(a.m) | _feedback(a.m) | _nameless(a.m)
    for n, w in load.items():
        if w >= HEAVY and a.m.c(n) == "S" and n not in a.m.busof and n not in never:
            by[frozenset(_parts(a.m, n) & set(a.m.dev))].add(n)
    by = {k: v for k, v in by.items() if len(k) > 1}
    order = sorted(by, key=lambda k: (-sum(load[n] for n in by[k]), sorted(k)))
    return {k: frozenset(by[k]) for k in order}


def _feedback(m):
    """The signals on a feedback pin, and those of the parts that close a loop."""
    pins = {n for n, on in m.nodes_of.items() if any(m.reading.role(*q) == "feedback" for q in on)}
    taps = {n for _part, n in m.taps}
    return pins | taps | {n for loop in m.fb.values() for n in loop[:2]}


def _nameless(m):
    """The nets with a made-up name and no connector on them."""
    return {n for n in m.nodes_of if is_auto_name(n) and not _parts(m, n) & set(m.conn)}


def _close(m):
    """The signals with a pin so close to that of another one that two names would overlap."""
    out = set()
    for r in m.dev:
        rows = defaultdict(list)
        for _p, n, _t, at, way in m.dev_pins(r)[0]:
            if n and m.c(n) == "S":
                rows[way].append((at[bool(way[0])], n))
        for row in rows.values():
            for (x, n), (y, k) in itertools.pairwise(sorted(row)):
                if n != k and y - x < APART:
                    out |= {n, k}
    return out


def _load(a, detail=False):
    """The burden of the wires: their crossings, and how much longer they are than the shortest
    way between their pins. By net with ``detail``, else for the whole sheet."""
    out = defaultdict(float)
    for sv, s in zip(a.svs, a.sols, strict=True):
        d = Drawing(sheet_spec(a.m, a.sols), kinds=a.m.reading.kinds)
        draw_solution(d, sv, s, 0, 0, defaultdict(list))
        tidy(d)
        for (n, a0, a1), (k, b0, b1) in itertools.combinations(d.wires, 2):
            if n != k and _cross(a0, a1, b0, b1):
                out[n] += CROSS
                out[k] += CROSS
        long = defaultdict(float)
        for n, p, q in d.wires:
            long[n] += (abs(p[0] - q[0]) + abs(p[1] - q[1])) / G
        ends = defaultdict(list)
        for r in sorted(d.placed):
            for q in d.pins(r):
                ends[q.net].append(q.at)
        for n, w in long.items():
            out[n] += LONGER * max(0.0, w - _tree(ends[n]) / G)
    return dict(out) if detail else sum(out.values())


def _cross(a, b, c, e):
    if (a[0] == b[0]) == (c[0] == e[0]):
        return False
    (v0, v1), (h0, h1) = ((a, b), (c, e)) if a[0] == b[0] else ((c, e), (a, b))
    return (
        min(h0[0], h1[0]) <= v0[0] <= max(h0[0], h1[0])
        and min(v0[1], v1[1]) <= h0[1] <= max(v0[1], v1[1])
    )


def _tree(points):
    """Length of the shortest tree over the points, along the grid."""
    rest, total = list(points[1:]), 0.0
    near = {p: _apart(p, points[0]) for p in rest}
    while near:
        p = min(near, key=lambda q: (near[q], q))
        total += near.pop(p)
        near = {q: min(w, _apart(p, q)) for q, w in near.items()}
    return total


def _apart(p, q):
    return abs(p[0] - q[0]) + abs(p[1] - q[1])
