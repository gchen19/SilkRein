"""Where the emitter hangs a PWR_FLAG or a source symbol on a finished drawing."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from silkrein.core.authoring.sch.net_roles import is_ground_net

from .grid import G, on_segment, point
from .scene import Scene
from .sheet import Drawing
from .values import AMPLIFIERS, PLUGS

_WAYS = {0: (0, -1), 90: (-1, 0), 180: (0, 1), 270: (1, 0)}


def source_spot(d: Drawing, net):
    """Open wire end of a net, where what feeds it would come in: ``(point, rotation)``."""
    ends = defaultdict(list)
    wires = [(a, b) for n, a, b in d.wires if n == net]
    for a, b in wires:
        ends[a].append(b)
        ends[b].append(a)
    busy = {q.at for r in d.parts for q in d.pins(r)}
    for p, qs in sorted(ends.items()):
        lone = len(qs) == 1 and p not in busy and qs[0][1] == p[1]
        if lone and not any(on_segment(p, a, b) and p not in (a, b) for a, b in wires):
            return p, 0 if qs[0][0] > p[0] else 180
    return None


@dataclass
class _Net:
    """What of one net is on the sheet."""

    name: str
    wires: list
    level: list  # the level wires
    nodes: set  # where its supply symbols sit
    want: int  # the way its symbols point
    points: set  # where a flag may join it
    chips: list  # its pins at a chip or a connector
    reads: set  # its pins that are signal inputs of an amplifier


def _look_at(d, net):
    wires = [(a, b) for n, a, b in d.wires if n == net]
    level = [(a, b) for a, b in wires if a[1] == b[1]]
    glyphs = [g for g in d.powers if g[0] == net]
    nodes = {g[1] for g in glyphs}
    count = {r: len(d.pins(r)) for r in d.parts}
    pins = [(q.at, q.out, q.ref) for r in d.parts for q in d.pins(r) if q.net == net]
    points = nodes | {
        point((min(a[0], b[0]) + i * G, a[1]))
        for a, b in level
        for i in range(round(abs(a[0] - b[0]) / G) + 1)
    }
    points |= {q for w in wires for q in w} | {at for at, out, _r in pins if out[0] == 0}
    chips = [at for at, _o, r in pins if count[r] > 2]
    chips += [at for at, o, r in pins if o[0] and d.kinds.get(r) in PLUGS]
    reads = {at for at, out, r in pins if out[0] and count[r] > 2 and d.kinds.get(r) in AMPLIFIERS}
    down = is_ground_net(net) or any(g[2] % 360 == 180 for g in glyphs)
    return _Net(net, wires, level, nodes, 180 if down else 0, points, chips, reads)


def _numbers(d):
    """Boxes of the pin numbers: over a level pin, left of an upright one."""
    out = []
    for r in d.parts:
        b, pins = d.body(r), d.pins(r)
        for q in pins if len(pins) > 2 else ():
            (x, y), e = q.at, (min(max(q.at[0], b[0]), b[2]), min(max(q.at[1], b[1]), b[3]))
            if (x - e[0]) * q.out[0] + (y - e[1]) * q.out[1] < G / 2:  # no body, only leads
                e = (x - 2 * G * q.out[0], y - 2 * G * q.out[1])
            level = (min(x, e[0]), y - 1.7, max(x, e[0]), y - 0.1)
            out.append(level if q.out[0] else (x - 1.7, min(y, e[1]), x - 0.1, max(y, e[1])))
    return out


def _place_cost(d, n, p):
    """How good the point is, before the direction: best on the node of the net's own symbol,
    then at an end of a drawn rail away from the pins of a chip, then along the rail."""
    far = min([abs(p[0] - g[0]) + abs(p[1] - g[1]) for g in n.nodes] or [20.0]) / G
    ways = {(o[0] > p[0]) - (o[0] < p[0]) for w in n.level if p in w for o in w if o != p}
    through = any(on_segment(p, a, b) and p not in (a, b) for a, b in n.level)
    at = 0 if p in n.nodes else 1.2 if len(ways) == 1 and not through else 2.4
    crowded = p not in n.nodes and any(
        abs(p[0] - c[0]) < 5 * G and abs(p[1] - c[1]) < 5 * G for c in n.chips
    )
    at += 0.02 * far + 0.3 * (p in d.local) + 1.5 * crowded
    # it is no mark on a signal input
    return at + 5 * any(abs(p[0] - c[0]) + abs(p[1] - c[1]) < 6 * G for c in n.reads)


def _touching(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _tip_box(q, ux, uy):
    """The part of a flag beyond its pin."""
    x = sorted((q[0] + ux * 1.3, q[0] + ux * 2.6)) if ux else (q[0] - 1.05, q[0] + 1.05)
    y = sorted((q[1] + uy * 1.3, q[1] + uy * 2.6)) if uy else (q[1] - 1.05, q[1] + 1.05)
    return (x[0], y[0], x[1], y[1])


def _wire_there(n, p, q, k, ux, uy):
    """Does a wire leave the node on the side the flag would take?"""
    for w in n.wires:
        if (not k and p in w) or (q != p and q in w):
            for o in w:
                if ((o[0] - q[0]) * ux > 1e-6 and o[1] == q[1]) or (
                    (o[1] - q[1]) * uy > 1e-6 and o[0] == q[0]
                ):
                    return True
    return False


def _on_outline(d, bx):
    return any(
        bx[0] - 0.5 < v < bx[2] + 0.5 and bx[1] < o[3] and o[1] < bx[3]
        for _t, o in d.regions
        for v in (o[0], o[2])
    ) or any(
        bx[1] - 0.5 < v < bx[3] + 0.5 and bx[0] < o[2] and o[0] < bx[2]
        for _t, o in d.regions
        for v in (o[1], o[3])
    )


def _room(d, sc, n, digits, spot):
    """Is there room for the flag that ``spot`` describes?"""
    p, q, k, ux, uy = spot
    if _wire_there(n, p, q, k, ux, uy):
        return False
    bx = _tip_box(q, ux, uy)
    held = [g for g in d.powers if g[1] == p]
    every = d.powers
    d.powers = [g for g in every if g not in held]  # the symbols on the node itself may stay
    free = sc.clear(bx, 0.2 if ux else 0.3)
    d.powers = [*d.powers, *held]
    if not free or any(_touching(bx, o) for o in digits):
        return False
    if any(_touching(bx, o) for g in held if not ux or g[2] % 180 for o in d.glyph_boxes(*g)):
        return False
    if k and not sc.free(n.name, p, q, held, (p,)):
        return False
    return not _on_outline(d, bx)


def flag_spot(d: Drawing, net, sc: Scene):
    """``(point on the net, end of the stub, rotation)`` of a PWR_FLAG, or None. The end is the
    point itself when there is no stub. Best on the node of the net's own symbol, pointing
    sideways (one node, one dot); last on a short stub of its own."""
    n, digits, best = _look_at(d, net), _numbers(d), None
    for p in sorted(n.points):
        at = _place_cost(d, n, p)
        for rot, (dx, dy) in _WAYS.items():
            for k in (0, 2, 3, 4) if not dy else (0,):
                q = point((p[0] + dx * k * G, p[1]))
                turn = n.want if k else rot
                ux, uy = (0, 1 if turn else -1) if k else (dx, dy)
                cost = at + (3 if k else 0) + (0.4 if ux else 0 if turn == n.want else 1.5)
                if best and cost >= best[0]:
                    continue
                if _room(d, sc, n, digits, (p, q, k, ux, uy)):
                    best = (cost, p, q, turn if k else rot)
    return best[1:] if best else _on_wire(d, n, digits)


def _on_wire(d, n, digits):
    """Between close parallel wires a flag has room only on its own wire: it lies there, near
    the middle of the longest level run, as ``flag_spot`` returns it."""
    sc = Scene(d)
    for a, b in sorted(n.level, key=lambda w: (-abs(w[0][0] - w[1][0]), w)):
        (x0, y), steps = min(a, b), round(abs(a[0] - b[0]) / G)
        for i in sorted(range(1, steps - 2), key=lambda i: (abs(i - steps / 2), i)):
            p = point((x0 + i * G, y))
            bx = _tip_box(p, 1, 0)
            if _clear_of_others(sc, n, bx) and not any(_touching(bx, o) for o in digits):
                return p, p, 270
    return None


def _clear_of_others(sc, n, bx):
    """Is the box empty but for the net's own wires?"""
    held, sc.d.wires = sc.d.wires, [w for w in sc.d.wires if w[0] != n.name]
    free = sc.clear(bx, 0.1)
    sc.d.wires = held
    return free
