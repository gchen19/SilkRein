"""A sheet that goes by name: what follows once wires alone cannot be followed (owner, 2026-12-29).

Of the sheets that got names for their long digital wires the owner said: "arrange connectors in 1
area so a review can know of all connectors by viewing 1 section", "connectors can be in their own
space, and don't need to be wired together -e.g. the gnd and 3.3v", "wiring of digital pins to the
optocoupler can be removed and replaced with netlabel, and the actuation element block can be its
own motif". So on such a sheet

* every digital signal of a connector goes by name, however short its wire would be, and so does
  the signal between a controller and an optocoupler or a relay;
* a connector that no wire needs any more stands for itself, with supply symbols of its own;
* those connectors stand in one area, and so do the switches (:func:`areas`).

A sheet whose wires can be followed has none of this. ``Reading.alone`` tells the two apart: it is
``None`` there, and else the connectors that stand for themselves.
"""

from __future__ import annotations

import itertools

from .guards import clamps
from .net_use import is_auto_name
from .signal_names import isolators, names_for, renamed, signals
from .split_nets import real
from .values import PLUGS, natural


def on_names(reading, nets, names, model):
    """``(reading, nets)`` of the same spec as a sheet that goes by name, of which the signals
    ``nets`` do already. ``names``: the ones that some of them got for it. A part that looks like
    the header of another board is a connector there, when it can stand for itself like one."""
    sockets, given = frozenset(reading.sockets), reading
    while True:
        reading = given.with_names(names, alone=sockets)
        m = model(reading.source, reading)
        ends = {r for r in m.dev if m.d.kinds.get(r) in PLUGS} | isolators(m)
        more = {n for n, on in signals(m).items() if on & ends}
        called = names_for(m, {n for n in more if is_auto_name(real(n))})
        more = {n for n in more if real(n) in called or not is_auto_name(real(n))}
        alone = _alone(m, {real(n) for n in {*nets, *more, *m.at_pins, *reading.told}})
        if sockets <= alone:
            break
        sockets &= alone
    bare = {(r, str(p)) for (r, p), n in m.d.net_of.items() if r in alone and m.c(n) == "P"}
    return (reading.with_names(called, bare=bare, alone=alone),
            renamed(nets, called) | renamed(more, called))  # fmt: skip


def _alone(m, named):
    """The connectors that no wire joins to a chip or to another connector. One that a clamp
    protects has the clamp with it, and two-pin parts that hang on it go with it."""
    plugs, guards = {r for r in m.dev if m.d.kinds.get(r) in PLUGS}, clamps(m)
    reach = {r: set() for r in m.d.parts}  # parts that a signal wire joins
    for n, on in m.nodes_of.items():
        if m.c(n) == "S" and real(n) not in named:
            for (a, _p), (b, _q) in itertools.permutations(on, 2):
                reach[a].add(b)
    out = set()
    for r in plugs:
        seen, todo = {r}, [r]
        while todo:
            fresh = reach[todo.pop()] - seen
            seen |= fresh
            todo += fresh & {*m.two, *guards}
        if seen <= {r, *m.two, *guards}:
            out.add(r)
    return out


def of_connectors(m):
    """The signals of the connectors that stand for themselves: they keep their names."""
    alone = m.reading.alone or ()
    return {f(n) for (r, _p), n in m.d.net_of.items() if n and r in alone for f in (str, real)}


def areas(m, columns, room):
    """The ``columns`` of groups with the connectors that stand for themselves in columns next to
    each other, and so the switches: ``(connectors, switches, the other columns)``. As many stand
    one below the other as ``room(column, kind)`` allows."""
    if m.reading.alone is None:
        return [], [], columns
    guards = clamps(m)
    what = {}
    for k, c in enumerate(columns):
        parts = {r for s in c for n in s.at for r in n.strip("~^").split("+") if r in m.d.parts}
        big = {r for r in parts if r in m.dev or m.kind[r] == "SW"} - guards
        if big and big <= m.reading.alone:
            what[k] = "plug", min(map(natural, big))
        elif big and all(m.d.kinds.get(r) == "switch" for r in big):
            what[k] = "switch", min(map(natural, big))
    stacked = []
    for kind in ("plug", "switch"):
        mine = [columns[k] for k in sorted(what, key=what.get) if what[k][0] == kind]
        stacked.append(_stacked(mine, lambda c, kind=kind: room(c, kind)))
    return *stacked, [c for k, c in enumerate(columns) if k not in what]


def _stacked(columns, room):
    out = []
    for c in columns:
        if out and room([*out[-1], *c]):
            out[-1] = [*out[-1], *c]
        else:
            out.append([*c])
    return out
