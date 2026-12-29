"""Copies of one figure: driver stages, and chains of one chip (owner, 2026-12-29).

Of a sheet with four pump drivers hung on one long supply wire: "Best to copy a motif structure of
the LED and transistor and use for each pump actuator." So from :data:`COPIES` equal stages round
a transistor on, each stands for itself: with its own supply symbols, and with the name of the
signal that a controller drives it with. Two of them stay wired as before.

Of nine LED chips drawn as a staircase: the wire "can be bent so that all component form a straight
line". So the chips of a chain stand level, and their wires get the bend.
"""

from __future__ import annotations

from collections import defaultdict

from .equal_boxes import equals
from .net_use import is_auto_name
from .signal_names import LOGIC, names_for
from .split_nets import real
from .values import PLUGS, REGULATORS

COPIES = 3  # stages or links from which on the figure is copied


def stages(m):
    """The groups of equal stages, each a tuple of :class:`.channels.Channel`."""
    return [group for group in m.channels if len(group) >= COPIES]


def _nets(m, ref):
    return {n for (r, _p), n in m.d.net_of.items() if r == ref and n}


def _parts(m, group):
    """Every part of the stages, what hangs on their pins included."""
    out = {r for c in group for x in c.nodes for r in x.split("+") if r in m.d.parts}
    todo = [r for r in out if m.is_q(r) or r in m.two]
    while todo:
        own = {n for n in _nets(m, todo.pop()) if m.c(n) == "S"}
        more = {r for r in m.two if _nets(m, r) & own} - out
        out |= more
        todo += more
    return out


def _hung(m, parts):
    """These two-pin parts, and those in line with them: an indicator behind its resistor."""
    out, todo = set(parts), list(parts)
    while todo:
        own = {n for n in _nets(m, todo.pop()) if m.c(n) == "S"}
        more = {q for n in own if {q for q, _p in m.nodes_of[n]} <= {*m.two, *parts}
                for q, _p in m.nodes_of[n]} - out  # fmt: skip
        out |= more
        todo += more
    return out


def stage_of(m):
    """``{part: (group, number)}`` of the parts of the copied stages."""
    out = {}
    for k, group in enumerate(stages(m)):
        for i, one in enumerate(group):
            out |= dict.fromkeys(_parts(m, [one]), (k, i))
    return out


def _cascade(m):
    """``{(regulator, pad)}``: the pins of a cascade of regulators that take the supply another one
    of them gives."""
    given = defaultdict(set)
    for r in m.conv & {r for r in m.dev if m.reading.kind(r) in REGULATORS}:
        for p, n, _t, _a, o in m.dev_pins(r)[0]:
            if n and m.c(n) == "P" and (m.reading.gives(r, p) or o == (1, 0)):
                given[r].add(n)
    if len(given) < COPIES:
        return set()
    return {(r, str(p)) for r in given for (q, p), n in m.d.net_of.items()
            if q == r and n not in given[r] and any(n in given[k] for k in given)}  # fmt: skip


def as_copies(m):
    """What the reading has to know of the figures: ``(names for the signals nobody named, all the
    signals that go by name, the supply pins that no rail leads to)``. The signals are those that a
    controller drives a stage with, the bits of a ladder, and its output to a connector ("schematic
    writers often copy the motif and connect with netlabel")."""
    signals, bare = m.ladder_bits | ladder_outputs(m), _cascade(m)
    for group in stages(m):
        mine = _parts(m, group)
        for (r, p), n in m.d.net_of.items():
            if r not in mine or not n:
                continue
            others = {q for q, _p in m.nodes_of[n]} - mine
            if m.c(n) == "P":
                bare.add((r, str(p)))
            elif m.c(n) == "S" and others and all(m.d.kinds.get(q) in LOGIC for q in others):
                signals.add(n)
    names = names_for(m, {n for n in signals if is_auto_name(real(n))})
    told = {names.get(real(n), real(n)) for n in signals
            if real(n) in names or not is_auto_name(real(n))}  # fmt: skip
    return names, told, bare


def ladder_outputs(m):
    """The nets where a ladder ends at a connector."""
    plugs = {r for r in m.dev if m.d.kinds.get(r) in PLUGS}
    return {taps[-1] for taps in m.ladders if {r for r, _p in m.nodes_of[taps[-1]]} & plugs}


def blocks(m):
    """``{part: figure}``: each stage and each chip of a chain has its supplies for itself, and so
    has each regulator of a cascade, with what hangs on its output, and each connector that
    stands for itself, with what hangs on its signals."""
    out = {r: f"stage {at}" for r, at in stage_of(m).items()}
    out |= {r: f"link {r}" for row in m.chains for r in row}
    for r in {r for r, _p in m.reading.bare if r in m.conv}:
        gives = {n for _p, n, _t, _a, o in m.dev_pins(r)[0] if n and m.c(n) == "P" and o == (1, 0)}
        hung = {q for n in gives for q, _p in m.nodes_of[n] if q in m.two}
        out |= dict.fromkeys(_hung(m, hung), f"supply {r}")
        out[r] = f"supply {r}"
    for r in sorted(m.reading.alone or ()):
        out |= dict.fromkeys(_hung(m, {r}), f"connector {r}")
    return out


def chains(m):
    """``[[ref, ...]]``: equal chips of which each one's signal goes straight to the next, in that
    order."""
    out = []
    for group in equals(m.d.parts, m.dev):
        after, before = {}, defaultdict(set)
        for n, on in m.nodes_of.items():
            refs = [r for r, _p in on]
            if m.c(n) != "S" or len(refs) != 2 or not set(refs) <= set(group):
                continue
            ways = {r: o[0] for r in refs for _p, k, _t, _a, o in m.dev_pins(r)[0] if k == n}
            a, b = sorted(refs, key=lambda r: -ways.get(r, 0))
            if ways.get(a) == 1 and ways.get(b) == -1:
                after[a] = b
                before[b].add(a)
        for first in sorted(set(after) - set(before)):
            row = [first]
            while (following := after.get(row[-1])) and following not in row:
                row.append(following)
            if len(row) >= COPIES:
                out.append(row)
    return out
