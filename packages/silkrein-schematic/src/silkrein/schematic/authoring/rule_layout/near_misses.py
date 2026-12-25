"""Wires that are right and still read wrongly (#786): the wire of a resistor that runs past the
row it belongs to and turns back, and an upright wire so close to the end of a net name, or of the
source mark on an open input, that the two seem to touch.

Both are counted with the other faults of a drawing. What :func:`straight_pulls` and
:func:`off_the_names` can mend without adding a fault, they do. :func:`clear_of_their_wires` mends
a third: a ground or supply symbol that lies half on a wire of its own net.
"""

from __future__ import annotations

import itertools
import math

from .connectivity import netcheck
from .grid import G, on_segment, point, segment_in_box
from .loops import wire_paths
from .sources import source_boxes

NEAR = 2.0  # millimetres between the end of a name and a wire beside it
_LAID = 0.4  # a wire so far inside the box of a name is counted as one on the text
_LONGEST = 24  # grid steps that a wire may step aside
_TINY = 1e-6


# --- the wire of a resistor -----------------------------------------------------
def turned_back(d) -> list:
    """``[(net, reference)]`` of the resistors and the like that are wired this way."""
    return [(net, ref) for net, ref, *_way in _hooks(d)]


def _hooks(d):
    """``[(net, reference, [pin, corner, corner, end], path)]``: out from an upright pin, aside,
    and back to a row between the pin and the first corner. The path may go on from there."""
    pins = {(q.net, q.at): q for r in d.parts if len(d.pins(r)) == 2
            for q in d.pins(r) if q.net and q.out[1]}  # fmt: skip
    out = []
    for net in sorted({n for n, _at in pins}):
        for path in wire_paths(d, net):
            for way in (path, path[::-1]):
                q, bends = pins.get((net, way[0])), _corners(way)
                if q is None or len(bends) < 4:
                    continue
                (x, y), (xa, turn), (x1, _y), (_x, row) = bends[:4]
                if x == xa and x1 != x and 0 < (row - y) * q.out[1] < (turn - y) * q.out[1]:
                    out.append((net, q.ref, bends[:4], way))
    return out


def _corners(path):
    """The path without the points it goes straight through."""
    out = list(path[:1])
    for p, q in itertools.pairwise(path[1:]):
        if not (out[-1][0] == p[0] == q[0] or out[-1][1] == p[1] == q[1]):
            out.append(p)
    return [*out, path[-1]]


def straight_pulls(d, scene, worth) -> bool:
    """Wire such a part straight to its row. ``worth(d)`` counts the faults. True when a wire
    changed."""
    done = False
    for net, _ref, bends, path in _hooks(d):
        if any(n == net and _on(at, bends) for n, at, *_ in (*d.powers, *d.labels)):
            continue  # a name or a symbol stands on the way round
        pin, _a, (x1, _y), (_x, row) = bends
        save, was, joined = list(d.wires), worth(d), netcheck(d)
        rest = [p for p in wire_paths(d, net) if p not in (path, path[::-1])]
        rest.append(path[path.index((x1, row)):])
        d.wires = [w for w in d.wires if w[0] != net]
        d.wires += [(net, a, b) for p in rest for a, b in itertools.pairwise(p)]
        foot = (pin[0], row)
        touch = (pin, foot, (x1, row))
        sc = scene(d)
        if all(sc.free(net, a, b, touch=touch) or _runs(d, net, a, b)
               for a, b in ((pin, foot), ((x1, row), foot))):  # fmt: skip
            d.wire(net, pin, foot)
            d.wire(net, (x1, row), foot)
            if netcheck(d) <= joined and worth(d) < was:
                done = True
                continue
        d.wires = save
    return done


def _on(at, bends):
    """Does the point lie on the way from the pin round to the row, its end left out?"""
    return at != bends[-1] and any(on_segment(at, a, b) for a, b in itertools.pairwise(bends))


def _runs(d, net, a, b):
    """Does a wire of the net run from ``a`` to ``b`` already?"""
    return any(n == net and on_segment(a, p, q) and on_segment(b, p, q) for n, p, q in d.wires)


# --- a symbol on its own wire ---------------------------------------------------
def clear_of_their_wires(d, scene, worth) -> bool:
    """Lead the upright wire that runs through such a symbol through its foot, or move the symbol
    on to the wire: one stood a step inside the wire that joins the ground pins of a header. True
    when something moved."""
    done = False
    for i in range(len(d.powers)):
        net, at, _turn = d.powers[i]
        boxes = d.glyph_boxes(*d.powers[i])
        through = [w for w in d.wires if w[0] == net and at not in w[1:]
                   and any(segment_in_box(*w[1:], box) for box in boxes)]  # fmt: skip
        done = any(
            w[1][0] == w[2][0] != at[0] and _lead(d, scene, worth, w, _run(d, w), at[0])
            for w in through
        ) or bool(through and _slide_symbol(d, worth, i, boxes[0])) or done
    return done


def _slide_symbol(d, worth, i, box):
    """Move the symbol the way it points, along the wires of its net."""
    net, at, turn = d.powers[i]
    was, joined = worth(d), netcheck(d)
    far = [(a + b) / 2 - p for a, b, p in zip(box[:2], box[2:], at, strict=True)]
    way = [0 if abs(v) < G / 2 else math.copysign(G, v) for v in far]
    for k in range(1, 5):
        to = point((at[0] + way[0] * k, at[1] + way[1] * k))
        if not any(n == net and on_segment(to, a, b) for n, a, b in d.wires):
            break
        d.powers[i] = (net, to, turn)
        if netcheck(d) <= joined and worth(d) < was:
            return True
    d.powers[i] = (net, at, turn)
    return False


# --- beside a name --------------------------------------------------------------
def beside_names(d) -> list:
    """``[(net of the name, net of the wire)]``"""
    return [(net, wire[0]) for net, _label, wire, _way in _close_ones(d)]


def _close_ones(d):
    """``[(net of the name, its label or None for a source mark, wire, side it is on)]``"""
    said = [(lb[0], lb, d.label_box(*lb)) for lb in d.labels if lb[2] in ("left", "right")]
    said += [(n, None, box) for n, box in source_boxes(d)]
    out = []
    for net, label, (x0, y0, x1, y1) in said:
        for wire in d.wires:
            n, a, b = wire
            if n == net or a[0] != b[0] or max(a[1], b[1]) <= y0 or min(a[1], b[1]) >= y1:
                continue
            way = -1 if a[0] < (x0 + x1) / 2 else 1
            if -_LAID <= (x0 - a[0] if way < 0 else a[0] - x1) < NEAR - _TINY:
                out.append((net, label, wire, way))
    return out


def off_the_names(d, scene, worth) -> bool:
    """Move the name along its own wire, else the wire aside. True when something moved."""
    done, tried = False, set()
    while todo := [c for c in _close_ones(d) if (c[1], c[2]) not in tried]:
        _net, label, wire, way = todo[0]
        tried.add((label, wire))
        moved = _slide(d, worth, label, way) or _step_aside(d, scene, worth, wire, way)
        done = moved or done
    return done


def _slide(d, worth, label, way):
    """Put the name further along the level run it stands on."""
    if label is None:
        return False
    net, (x, y), side = label
    was, i = worth(d), d.labels.index(label)
    for k in range(1, 9):
        at = point((x - way * k * G, y))
        if not any(n == net and on_segment(at, a, b) and a[1] == b[1] for n, a, b in d.wires):
            break
        d.labels[i] = (net, at, side)
        if not any(n != net and on_segment(at, a, b) for n, a, b in d.wires) and worth(d) < was:
            return True
    d.labels[i] = label
    return False


def _step_aside(d, scene, worth, wire, way):
    """Move the whole upright run of the wire, away from the name first."""
    x, run = wire[1][0], _run(d, wire)
    return any(_lead(d, scene, worth, wire, run, point((x + way * k * G, 0))[0])
               for k in (2, 3, 4, 5, 6, 1, *range(7, _LONGEST)))  # fmt: skip


def _lead(d, scene, worth, wire, run, to):
    """Move the upright ``run`` of the wire to the place ``to``, if that mends more than it harms."""
    if run is None:
        return False
    net, save, was, joined = wire[0], list(d.wires), worth(d), netcheck(d)
    moved = [(n, *((to if n == net and p in run else p[0], p[1]) for p in (a, b)))
             for n, a, b in save]  # fmt: skip
    fresh = [w for w in moved if w not in save and w[1] != w[2]]
    d.wires = [w for w in save if w in moved]
    here = [p for p in d.powers if (p[0], p[1][0]) == (net, to)]  # it may touch these
    touch = tuple(p for w in fresh for p in w[1:])
    sc = scene(d)
    if all(sc.free(net, a, b, here, touch) for _n, a, b in fresh):
        d.wires = [w for w in moved if w[1] != w[2]]
        if netcheck(d) <= joined and worth(d) < was:
            return True
    d.wires = save
    return False


def _run(d, wire):
    """The corners of the upright run that a wire is part of, or ``None`` where something stands
    on it that would have to move as well."""
    net, a, b = wire
    held = {q.at for r in d.parts for q in d.pins(r)} | set(d.ends)
    held |= {at for _n, at, *_ in (*d.powers, *d.labels)}
    mine = [w for w in d.wires if w[0] == net]
    run, todo = {a, b}, [a, b]
    while todo:
        p = todo.pop()
        for _n, c, e in mine:
            if c[0] == e[0] == a[0] and on_segment(p, c, e):
                new = {c, e} - run
                run |= new
                todo += new
    lo, hi = min(y for _x, y in run), max(y for _x, y in run)
    if any(at[0] == a[0] and lo <= at[1] <= hi for at in held) or any(d.on_bus(p) for p in run):
        return None
    for _n, c, e in mine:  # a level wire that passes or ends on the run between its corners
        for p in (c, e):
            if p not in run and p[0] == a[0] and lo < p[1] < hi:
                run.add(p)
        if c[1] == e[1] and min(c[0], e[0]) < a[0] < max(c[0], e[0]) and lo <= c[1] <= hi:
            return None
    return run
