"""Where the emitter hangs a PWR_FLAG on a finished drawing."""

from __future__ import annotations

from dataclasses import dataclass

from .grid import G, on_segment, point, segment_in_box
from .scene import Scene
from .sheet import Drawing
from .values import AMPLIFIERS, PLUGS

_TAG = (2.286, 0.762)  # length and half the height of a source symbol
# What a place costs: the node of the net's own symbol (dearer than any other place in reach),
# a grid step away from the nearest symbol, a place so near that the two marks read as one, and a
# stub that makes four ways meet.
_SHARED, _FAR, _TIGHT, _CROSS = 20.0, 0.2, 0.5, 6.0
_WAYS = {0: (0, -1), 90: (-1, 0), 180: (0, 1), 270: (1, 0)}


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
    points = {p for p in points if not d.on_bus(p)}
    down = d.is_ground(net) or any(g[2] % 360 == 180 for g in glyphs)
    return _Net(net, wires, level, nodes, 180 if down else 0, points, chips, reads)


def _numbers(d):
    """Boxes of the pin numbers: over a level pin, left of an upright one."""
    out = []
    for r in d.parts:
        pins = d.pins(r)
        for q in pins if len(pins) > 2 else ():
            (x, y), e = d.lead(q)
            level = (min(x, e[0]), y - 1.7, max(x, e[0]), y - 0.1)
            out.append(level if q.out[0] else (x - 1.7, min(y, e[1]), x - 0.1, max(y, e[1])))
    return out


def _branches(n, p):
    """How many ways lead off the point: the wires there and the symbols that stand on it."""
    ways = {
        ((o[0] > p[0]) - (o[0] < p[0]), (o[1] > p[1]) - (o[1] < p[1]))
        for a, b in n.wires if on_segment(p, a, b) for o in (a, b) if o != p
    }
    return len(ways) + (p in n.nodes)


def _walk(n, q):
    """What the way from the net's nearest symbol to the flag costs."""
    if not n.nodes or q in n.nodes:
        return 0.0
    far = min(abs(q[0] - g[0]) + abs(q[1] - g[1]) for g in n.nodes) / G
    return _FAR * far + _TIGHT * (far < 2.5)


def _place_cost(d, n, p, k):
    """How good the point is, before the direction: a clear end of a drawn rail, then a point
    along it, near the net's own symbol. The node of that symbol is another mark's place: a
    flag stands on a stub ``k`` beside it, or right on it when the net has no room elsewhere."""
    ways = {(o[0] > p[0]) - (o[0] < p[0]) for w in n.level if p in w for o in w if o != p}
    through = any(on_segment(p, a, b) and p not in (a, b) for a, b in n.level)
    shared = p in n.nodes and not k
    rail = 1.2 if len(ways) == 1 and not through else 2.4
    at = _SHARED if shared else 0 if p in n.nodes else rail
    crowded = p not in n.nodes and any(
        abs(p[0] - c[0]) < 5 * G and abs(p[1] - c[1]) < 5 * G for c in n.chips
    )
    at += 0.3 * (p in d.local) + 1.5 * crowded
    at += _CROSS * (bool(k) and _branches(n, p) > 2)
    # it is no mark on a signal input; there even the symbol's own node is the better place
    read = any(abs(p[0] - c[0]) + abs(p[1] - c[1]) < 6 * G for c in n.reads)
    return at + (2 * _SHARED if n.nodes and not shared else 5) * read


def _touching(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _tip_box(q, ux, uy):
    """The part of a flag beyond its pin."""
    x = sorted((q[0] + ux * 1.3, q[0] + ux * 2.6)) if ux else (q[0] - 1.05, q[0] + 1.05)
    y = sorted((q[1] + uy * 1.3, q[1] + uy * 2.6)) if uy else (q[1] - 1.05, q[1] + 1.05)
    return (x[0], y[0], x[1], y[1])


def flag_box(at, rot):
    """The drawn diamond of a flag that is on the sheet."""
    return _tip_box(at, *_WAYS[rot])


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
    if k and any(segment_in_box(p, q, o) for g in held for o in d.glyph_boxes(*g)):
        return False  # the stub may start at a lying symbol, but not run through it or its name
    if k and not sc.free(n.name, p, q, held, (p,)):
        return False
    return not _on_outline(d, bx)


def flag_spot(d: Drawing, net, sc: Scene):
    """``(point on the net, end of the stub, rotation)`` of a PWR_FLAG, or None. The end is the
    point itself when there is no stub. On its own piece of the net, near the net's symbol; on
    the symbol's node only when there is no room elsewhere (#915)."""
    n, digits, best = _look_at(d, net), _numbers(d), None
    for p in sorted(n.points):
        at = {k: _place_cost(d, n, p, k) for k in (0, 2)}  # with a stub or without
        for rot, (dx, dy) in _WAYS.items():
            for k in (0, 2, 3, 4) if not dy else (0,):
                q = point((p[0] + dx * k * G, p[1]))
                turn = n.want if k else rot
                ux, uy = (0, 1 if turn else -1) if k else (dx, dy)
                cost = at[min(k, 2)] + _walk(n, q) + (3 if k else 0)
                cost += 0.4 if ux else 0 if turn == n.want else 1.5
                if best and cost >= best[0]:
                    continue
                if _room(d, sc, n, digits, (p, q, k, ux, uy)):
                    best = (cost, p, q, turn if k else rot)
    return best[1:] if best else None


def tag_spot(d: Drawing, net, sc: Scene):
    """``(point on the net, end of the stub, rotation)`` of a small source symbol between two rows
    of wires, for a net with no open end and no room for a flag; or None."""
    n, digits = _look_at(d, net), _numbers(d)
    level = [w for w in n.level if abs(w[0][0] - w[1][0]) > 2 * G]
    points = {p for p in n.points for a, b in level if on_segment(p, a, b) and p not in (a, b)}
    for p in sorted(points):
        for dy in (-G, G):
            q = point((p[0], p[1] + dy))
            for rot, x0 in ((0, q[0] - _TAG[0]), (180, q[0])):
                bx = (x0, q[1] - _TAG[1], x0 + _TAG[0], q[1] + _TAG[1])
                busy = any(_touching(bx, o) for o in digits) or _on_outline(d, bx)
                if not busy and sc.clear(bx, 0.2) and sc.free(net, p, q, [], (p,)):
                    return p, q, rot
    return None
