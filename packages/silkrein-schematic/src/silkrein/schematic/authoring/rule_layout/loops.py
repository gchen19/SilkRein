"""Wires that lead nowhere: closed loops, and ends at which nothing stands."""

from __future__ import annotations

import itertools
from collections import defaultdict

from .grid import on_segment


def _marks(d, net):
    """The points of a net at which something stands: a pin, a symbol, a name, a bus entry."""
    out = {q.at for r in d.parts for q in d.pins(r) if q.net == net}
    out |= {at for n, at, *_ in (*d.powers, *d.labels) if n == net}
    return out | {at for at, _way in d.bus_entries} | set(d.ends)


def _strands(d, net, marks=None):
    """The wires of a net as strands between its marks, forks and ends:
    ``[(first point, last point, [(a, b)])]``. ``marks``: these points instead of all of them."""
    wires = [(a, b) for n, a, b in d.wires if n == net and a != b]
    marks = _marks(d, net) if marks is None else marks
    points = {p for w in wires for p in w} | marks
    near = defaultdict(set)
    for a, b in wires:
        on = sorted(p for p in points if on_segment(p, a, b))
        for p, q in itertools.pairwise(on):
            near[p].add(q)
            near[q].add(p)
    knots = {p for p in near if len(near[p]) != 2 or p in marks}
    out, seen = [], set()
    for start in [*sorted(knots), *sorted(near)]:  # a ring without a knot is found last
        for step in sorted(near[start]):
            path, at = [start], step
            while frozenset((path[-1], at)) not in seen:
                seen.add(frozenset((path[-1], at)))
                path.append(at)
                if at in knots or at == start:
                    break
                at = next(q for q in sorted(near[at]) if q != path[-2])
            if len(path) > 1:
                out.append((path[0], path[-1], list(itertools.pairwise(path))))
    return out, marks


def wire_paths(d, net):
    """The wires of a net as paths between its pins, forks and ends, past the names and symbols
    on the way: ``[[point, ...]]``."""
    pins = {q.at for r in d.parts for q in d.pins(r) if q.net == net} | set(d.ends)
    pins |= {at for at, _way in d.bus_entries}
    return [[p[0] for p in steps] + [steps[-1][1]] for *_e, steps in _strands(d, net, pins)[0]]


def way_between(d, net, start, end):
    """The wires of the net on the way from one of its points to another, as ``[(a, b)]``: the way
    with the fewest pieces, and none where only a name joins the two."""
    wires = [(a, b) for n, a, b in d.wires if n == net and a != b]
    points = {p for w in wires for p in w} | {start, end}
    near = defaultdict(set)
    for a, b in wires:
        for p, q in itertools.pairwise(sorted(p for p in points if on_segment(p, a, b))):
            near[p].add(q)
            near[q].add(p)
    came, todo = {start: None}, [start]
    for p in todo:
        for q in sorted(near[p] - set(came)):
            came[q] = p
            todo.append(q)
    out, p = [], end
    while came.get(p):
        out.append((came[p], p))
        p = came[p]
    return out[::-1]


def _length(strand):
    return sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in strand[2])


def _joined(strands, a, b):
    """Do the strands join the two points?"""
    seen, todo = {a}, [a]
    while todo:
        p = todo.pop()
        for u, v, _w in strands:
            for q in ({u, v} - seen) if p in (u, v) else ():
                seen.add(q)
                todo.append(q)
    return b in seen


def idle(d, net):
    """The strand of the net that joins nothing, or ``None``: the longest one of a closed loop, or
    one that ends in the open. A wire that runs on under the name written on it is none."""
    strands, marks = _strands(d, net)
    names = {at for n, at, *_ in d.labels if n == net}
    ends = defaultdict(int)
    for a, b, _w in strands:
        ends[a] += 1
        ends[b] += 1
    loops = [s for s in strands if _joined([t for t in strands if t is not s], s[0], s[1])]
    if loops:
        return max(loops, key=lambda s: (_length(s), s[:2]))
    dead = (
        s for s in strands for tip, foot in (s[:2], s[1::-1])
        if ends[tip] == 1 and tip not in marks and foot not in names
    )  # fmt: skip
    return next(dead, None)


def idle_nets(d):
    """The nets with such a strand."""
    return sorted(n for n in {n for n, *_ in d.wires} if idle(d, n))


def drop_idle(d):
    """Take those strands off the sheet."""
    for net in sorted({n for n, *_ in d.wires}):
        while strand := idle(d, net):
            gone = {frozenset(w) for w in strand[2]}
            rest = [w for s in _strands(d, net)[0] for w in s[2] if frozenset(w) not in gone]
            d.wires = [w for w in d.wires if w[0] != net] + [(net, *w) for w in rest]
