"""A wire that steps aside by one grid step and goes on the same way is drawn straight (O20).

What hangs on the wire on one side of the step moves by the height of the step: the level runs,
the parts whose pins are on them, and the symbols and names. Leads across the shift grow or
shrink. A move that would add a fault to the drawing is taken back.
"""

from __future__ import annotations

import itertools

from .connectivity import netcheck
from .counts import metrics
from .grid import on_segment, point, segment_in_box

_AIR = 0.6  # millimetres between a wire and the outline of a part
STEP = 2.0  # millimetres: a longer step is a turn that a reader follows


def straighten(d) -> bool:
    """Take the small steps out of the wires. True when something moved."""
    moved, tried = False, set()
    while todo := [k for k in _steps(d) if k not in tried]:
        tried.add(todo[0])
        moved = _take_out(d, todo[0]) or moved
    return moved


def _steps(d):
    """``[(net, end, other end)]`` of the short pieces between two runs that go on the same way,
    with nothing else at their ends."""
    busy = {q.at for r in d.parts for q in d.pins(r)} | {g[1] for g in d.powers}
    busy |= {lb[1] for lb in d.labels}
    out = []
    for net, a, b in _pieces(d):
        across = 0 if a[1] == b[1] else 1  # the axis of the step
        if not 0 < abs(a[across] - b[across]) <= STEP or {a, b} & busy or d.on_bus(a):
            continue
        ways = [_goes_on(d, net, p, 1 - across) for p in (a, b)]
        if sorted(ways) == [-1, 1] and not all(_goes_past(d, net, p, (a, b)) for p in (a, b)):
            out.append((net, *sorted((a, b))))
    return sorted(set(out))


def _pieces(d):
    """The wires, each cut where another one of its net ends on it."""
    for net, a, b in d.wires:
        cuts = {p for n, *ends in d.wires if n == net for p in ends if on_segment(p, a, b)}
        for p, q in itertools.pairwise(sorted(cuts)):
            yield net, p, q


def _goes_on(d, net, p, axis):
    """The way the only wire along ``axis`` leaves an end of the step: -1 or 1, else 0."""
    on = [(a, b) for n, a, b in d.wires
          if n == net and a[1 - axis] == b[1 - axis] == p[1 - axis]
          and on_segment(p, a, b)]  # fmt: skip
    if len(on) != 1 or p not in on[0]:
        return 0
    far = on[0][1] if on[0][0] == p else on[0][0]
    return (far[axis] > p[axis]) - (far[axis] < p[axis])


def _goes_past(d, net, p, step):
    """Does a wire in line with the step go on beyond this end of it?"""
    q = step[1] if step[0] == p else step[0]
    beyond = (2 * p[0] - q[0], 2 * p[1] - q[1])
    return any(_toward(p, b if a == p else a, beyond) if p in (a, b)
               else on_segment(p, a, b) and on_segment(q, a, b)
               for n, a, b in d.wires if n == net)  # fmt: skip


def _toward(p, far, beyond):
    return (far[0] - p[0]) * (beyond[0] - p[0]) + (far[1] - p[1]) * (beyond[1] - p[1]) > 0


def _take_out(d, step):
    """Move the lighter side of the step, else the other. False when neither may move."""
    net, a, b = step
    axis = 0 if a[1] == b[1] else 1
    sides = [(side, p, q) for p, q in ((a, b), (b, a)) if (side := _side(d, net, p, q, axis))]
    for (points, parts), p, q in sorted(sides, key=lambda s: (len(s[0][1]), sorted(s[0][1]), s[1])):
        if _shift(d, points, parts, axis, q[axis] - p[axis], len(_steps(d))):
            return True
    return False


def _side(d, net, p, other, axis):
    """``(points, parts)`` that move along ``axis`` when the end ``p`` of the step does, or ``None``
    when the other end would move as well or a bus is on them."""
    points, parts, todo = set(), set(), [(net, p)]
    while todo:
        n, at = todo.pop()
        if (n, at) in points:
            continue
        points.add((n, at))
        if (n, at) == (net, other) or d.on_bus(at) or n in _on_buses(d):
            return None
        for k, a, b in d.wires:
            if k == n and {a, b} != {p, other} and a[axis] == b[axis] and on_segment(at, a, b):
                run = [q for w in d.wires if w[0] == n for q in w[1:] if on_segment(q, a, b)]
                run += [q.at for r in d.parts for q in d.pins(r)
                        if q.net == n and on_segment(q.at, a, b)]  # fmt: skip
                run += [t[1] for t in (*d.powers, *d.labels)
                        if t[0] == n and on_segment(t[1], a, b)]  # fmt: skip
                todo += [(n, q) for q in run]
        for r in d.parts:
            if r not in parts and any(q.at == at and q.net == n for q in d.pins(r)):
                parts.add(r)
                todo += [(q.net, q.at) for q in d.pins(r) if q.net]
    return points, parts


def _on_buses(d):
    return {n for members, *_ in d.buses for n in members}


def _close(d):
    """How many wires run along the outline of a part, or through it."""
    boxes = [(x0 - _AIR, y0 - _AIR, x1 + _AIR, y1 + _AIR)
             for r in d.parts if len(d.pins(r)) > 2 for x0, y0, x1, y1 in [d.body(r)]]  # fmt: skip
    return sum(segment_in_box(a, b, box) for _n, a, b in d.wires for box in boxes)


def _shift(d, points, parts, axis, by, before):
    """Move them. False, and nothing moved, when the drawing got worse or no straighter."""
    save = (list(d.wires), list(d.powers), list(d.labels), dict(d.parts), dict(d.text),
            list(d.notes), set(d.local))  # fmt: skip
    was, joined, close = sum(metrics(d)["counts"].values()), netcheck(d), _close(d)

    def move(p):
        return point((p[0] + by, p[1]) if axis == 0 else (p[0], p[1] + by))

    def go(n, p):
        return move(p) if (n, p) in points else p

    texts = {r: d.captions(r) for r in parts}
    d.wires = [(n, go(n, a), go(n, b)) for n, a, b in d.wires]
    d.wires = [w for w in d.wires if w[1] != w[2]]
    d.local = {move(p) if any((n, p) in points for n, *_ in d.powers) else p for p in d.local}
    d.powers = [(n, go(n, at), rot) for n, at, rot in d.powers]
    d.labels = [(n, go(n, at), side) for n, at, side in d.labels]
    for r in parts:
        p = d.parts[r]
        d.place(r, move(p.at_mm), p.rotation_deg, p.mirror)
        d.text[r] = tuple((*move((x, y)), j) for x, y, j in texts[r])
    d.notes = [(t, move(at) if t.split(":")[0] in parts else at) for t, at in d.notes]
    worse = sum(metrics(d)["counts"].values()) > was or not netcheck(d) <= joined \
        or _close(d) > close
    if worse or len(_steps(d)) >= before:
        d.wires, d.powers, d.labels, d.parts, d.text, d.notes, d.local = save
        return False
    return True
