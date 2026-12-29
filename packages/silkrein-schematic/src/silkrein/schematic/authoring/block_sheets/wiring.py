"""The wires of a drawn block as a graph: what hangs together with what, and how to take a piece
out.

A drawing keeps loose segments ``(net, point, point)``. The passes of this package ask for pieces
(what wires join, names and symbols left aside) and for points of a net. Every pass works on a
copy (:func:`copied`) and hands it over with :func:`take_over` when it is better."""

from __future__ import annotations

import collections
import copy
import re

from ..rule_layout.emission import split_wire
from ..rule_layout.grid import G, point
from ..rule_layout.outside import outside


def ports_of(d):
    """``{net: shape of its label, or None}`` for the signals of the block that go on elsewhere."""
    return outside(d.spec).ports


def all_pins(d):
    """Every drawn pin of the block."""
    return [q for r in d.parts for q in d.pins(r)]


def wire_graph(d, net):
    """``{point: {neighbour point}}`` of the wires of a net, ended wherever something joins them."""
    wires = [w for w in d.wires if w[0] == net]
    points = {p for _n, a, b in wires for p in (a, b)} | {q.at for q in all_pins(d) if q.net == net}
    for p in sorted(points | {at for n, at, *_ in (*d.powers, *d.labels) if n == net}):
        wires = split_wire(wires, net, p)
    near = collections.defaultdict(set)
    for _n, a, b in wires:
        near[a].add(b)
        near[b].add(a)
    return near


def reached(near, start):
    """The points of the graph ``near`` that wires join to ``start``, itself included."""
    seen, todo = {start}, [start]
    while todo:
        new = near.get(todo.pop(), set()) - seen
        seen |= new
        todo += new
    return seen


def rewired(d, net, near):
    """The wires with those of ``net`` as the graph has them, straight runs in one piece."""
    keep = {q.at for q in all_pins(d) if q.net == net} | {
        at for n, at, *_ in (*d.powers, *d.labels) if n == net
    }
    near = {p: set(s) for p, s in near.items()}
    for p in sorted(near):
        if p in keep or len(near[p]) != 2:
            continue
        a, b = near[p]
        if a[0] == b[0] == p[0] or a[1] == b[1] == p[1]:
            near[a] = near[a] - {p} | {b}
            near[b] = near[b] - {p} | {a}
            near[p] = set()
    return [w for w in d.wires if w[0] != net] + sorted(
        (net, a, b) for a in near for b in near[a] if a < b
    )


def lies_on(p, a, b):
    """Does ``p`` lie on the level or upright wire from ``a`` to ``b``?"""
    return min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])


def one_each(near, points):
    """One of the points for every piece of the graph that they stand on."""
    out, seen = [], set()
    for p in sorted(points):
        if p not in seen:
            seen |= reached(near, p)
            out.append(p)
    return out


def dangling(d, net):
    """Does a wire of the net end at a point that holds nothing?"""
    held = {q.at for q in all_pins(d) if q.net == net} | {
        at for n, at, *_ in (*d.powers, *d.labels) if n == net
    }
    return any(len(s) == 1 and p not in held for p, s in wire_graph(d, net).items())


def on_wires(d, net, reach=None):
    """Every grid point of the net's wires, with its pins and symbols."""
    out = set()
    for n, a, b in d.wires:
        if n == net and (reach is None or a in reach):
            k = round((abs(a[0] - b[0]) + abs(a[1] - b[1])) / G)
            out |= {
                point((a[0] + (b[0] - a[0]) * i / k, a[1] + (b[1] - a[1]) * i / k))
                for i in range(k + 1)
            }
    return out


def piece_at(d, net, at):
    """``(points, pins)`` of the wires of the net that hang together with this point."""
    reach = reached(wire_graph(d, net), at) | {at}
    return reach, [q for q in all_pins(d) if q.net == net and q.at in reach]


def drop_piece(d, net, reach):
    """Take off a piece of a net: its wires, symbols and names."""
    d.wires = [w for w in d.wires if w[0] != net or w[1] not in reach]
    d.powers = [g for g in d.powers if g[0] != net or g[1] not in reach]
    d.labels = [x for x in d.labels if x[0] != net or x[1] not in reach]


def named_in(d, net, reach):
    """Does the net have a name on one of these points?"""
    return any(n == net and at in reach for n, at, _s in d.labels)


def is_rail(d, net):
    """Does the block draw this net with a symbol?"""
    return bool(net) and any(n == net for n, *_ in d.powers)


def free_end(d, q, gone):
    """Take off the wire from where the pin was to the first point that others need."""
    near = wire_graph(d, q.net)
    held = {o.at for o in all_pins(d) if o.net == q.net and o.ref not in gone}
    held |= {at for n, at, *_ in (*d.powers, *d.labels) if n == q.net}
    at = q.at
    while at not in held and len(near[at]) == 1:
        step = next(iter(near[at]))
        near[at].discard(step)
        near[step].discard(at)
        at = step
    d.wires = rewired(d, q.net, near)


def copied(d):
    """A copy whose lists a pass may change."""
    d = copy.copy(d)
    d.wires, d.labels, d.powers, d.notes = (
        list(d.wires),
        list(d.labels),
        list(d.powers),
        list(d.notes),
    )
    d.parts, d.text = dict(d.parts), dict(d.text)
    return d


def take_over(d, new):
    """Make ``d`` what its changed copy is."""
    for k in ("wires", "labels", "powers", "notes", "parts", "text"):
        setattr(d, k, getattr(new, k))


def all_pieces(d) -> dict:
    """``{(net, first point): (points, [pins])}`` of the whole drawing."""
    by, out = collections.defaultdict(list), {}
    for q in all_pins(d):
        if q.net:
            by[q.net].append(q)
    for net, pins in by.items():
        near = wire_graph(d, net)
        left = pins
        while left:
            reach = reached(near, left[0].at) | {left[0].at}
            out[net, min(reach)] = reach, [q for q in left if q.at in reach]
            left = [q for q in left if q.at not in reach]
    return out


def flood(d, start, stop=(), pieces=None) -> set:
    """The parts that wires join to this one, not going through the pieces ``stop``."""
    pieces = {
        k: {q.ref for q in on} for k, (_r, on) in (pieces or all_pieces(d)).items() if k not in stop
    }
    seen, todo = {start}, [start]
    while todo:
        ref = todo.pop()
        for refs in pieces.values():
            if ref in refs:
                todo += refs - seen
                seen |= refs
    return seen


def trim(d, net):
    """Take off the ends of wires that hold neither a pin nor a name nor a symbol."""
    near = wire_graph(d, net)
    held = {q.at for q in all_pins(d) if q.net == net} | {
        at for n, at, *_ in (*d.powers, *d.labels) if n == net
    }
    todo = [p for p in near if len(near[p]) == 1 and p not in held]
    while todo:
        p = todo.pop()
        if p in held or len(near[p]) != 1:
            continue
        q = next(iter(near[p]))
        near[p].discard(q)
        near[q].discard(p)
        todo.append(q)
    d.wires = rewired(d, net, near)


def reach_of(d, group):
    """The points of the pieces that only parts of the group stand on."""
    return {
        p for reach, on in all_pieces(d).values() if {q.ref for q in on} <= group for p in reach
    }


def natural(text):
    """R2 before R10."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(text))]
