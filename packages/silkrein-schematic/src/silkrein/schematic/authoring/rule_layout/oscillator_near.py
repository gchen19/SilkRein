"""A crystal moves along its two level wires towards its chip, as far as there is room.

The solver puts whole columns side by side, and the crystal shares one with wider parts. Here
only the figure moves: its wires stay on their rows and grow shorter, so no net changes.
"""

from __future__ import annotations

import copy

from .counts import metrics
from .grid import G
from .scene import Scene

_PIN = 2  # free rows before a pin of the chip, and before a turn or a joint of the wire
_TURN = 1
_PAD = 0.6  # millimetres between the figure and anything else
_EPS = 1e-6


def draw_near(d, m):
    """Move every crystal that stands beside its chip."""
    for ref in sorted(m.osc):
        osc = m.osc[ref]
        if any(n == net for n, *_ in d.labels for net in osc.nets):
            continue  # joined by name: there is no wire to move along
        box = _hull(d, osc)
        rows = [_row(d, osc, arm, box) for arm in osc.arms]
        if None in rows or rows[0][1] != rows[1][1]:
            continue
        sg = rows[0][1]
        room = min(length for _y, _sg, length in rows)
        was = sum(metrics(d)["counts"].values())
        for steps in range(int(room / G + _EPS), 0, -1):
            new = _moved(d, osc, box, round(sg * steps * G, 4))
            if new and _free(new, osc) and sum(metrics(new)["counts"].values()) <= was:
                d.__dict__.update(new.__dict__)
                break


def _texts(d, osc):
    return [
        d.text_box(s, x, y, j)
        for r in osc.refs
        for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=True)
    ]


def _symbols(d, osc, box=None):
    """The ground symbols of the figure: those that stay beside their part, inside ``box``."""
    own = [g for g in d.powers if g[0] == osc.ground and g[1] in d.local]
    return [g for g in own if box is None or _inside(box, g[1])]


def _hull(d, osc):
    """The box round the parts and the texts of the figure."""
    boxes = [d.body(r) for r in osc.refs] + _texts(d, osc)
    boxes += [(*q.at, *q.at) for r in osc.refs for q in d.pins(r)]
    x0, x1 = min(b[0] for b in boxes), max(b[2] for b in boxes)
    y0, y1 = min(b[1] for b in boxes), max(b[3] for b in boxes)
    far = [g[1] for g in d.powers if g[1] in d.local and g[0] == osc.ground
           and x0 - 3 * G <= g[1][0] <= x1 + 3 * G and y0 <= g[1][1] <= y1]  # fmt: skip
    xs = [x0, x1, *(x for x, _y in far)]
    return min(xs), y0, max(xs), y1


def _inside(box, p):
    return (box[0] - _EPS <= p[0] <= box[2] + _EPS) and (box[1] - _EPS <= p[1] <= box[3] + _EPS)


def _row(d, osc, arm, box):
    """``(row, direction, free length)`` of the wire that leaves the figure on one side, or
    ``None`` when there is not exactly one."""
    out = []
    ws = [(a, b) for n, a, b in d.wires if n == arm.net]
    for a, b in ws:
        for p, q in ((a, b), (b, a)):
            if a[1] == b[1] and _inside(box, p) and not _inside(box, q):
                out.append((p, q))
    if len(out) != 1:
        return None
    (_p, q), sg = out[0], 1 if out[0][1][0] > out[0][0][0] else -1
    y, edge, end = q[1], box[2] if sg > 0 else box[0], q
    # pieces of one straight wire read as one
    while more := [r for a, b in ws for e, r in ((a, b), (b, a))
                   if e == end and r[1] == y and (r[0] - end[0]) * sg > 0]:  # fmt: skip
        if len([1 for a, b in ws if end in (a, b)]) != 2:
            break
        end = more[0]
    pin = any(k.at == end for k in d.pins(osc.chip))
    stop = (end[0] - edge) * sg - (_PIN if pin else _TURN) * G
    for a, b in ws:  # another wire of the net that meets the row on the way
        if a[0] == b[0] and min(a[1], b[1]) - _EPS <= y <= max(a[1], b[1]) + _EPS:
            away = (a[0] - edge) * sg
            if away > 0:
                stop = min(stop, away - _TURN * G)
    return y, sg, stop


def _moved(d, osc, box, dx):
    """A copy of the drawing with the figure ``dx`` further; ``None`` when a wire would turn
    slanted."""
    nets = {osc.ground, *(n for a in osc.arms for n in (a.net, a.node))}
    new = copy.copy(d)
    new.parts, new.text = dict(d.parts), dict(d.text)
    new.powers, new.local, new.wires = list(d.powers), set(d.local), []

    def move(p):
        return (round(p[0] + dx, 4), p[1])

    for r in osc.refs:
        p = d.parts[r]
        new.place(r, (p.at_mm[0] + dx, p.at_mm[1]), p.rotation_deg, p.mirror)
        new.text[r] = tuple((x + dx, y, j) for x, y, j in d.captions(r))
    for g in _symbols(d, osc, box):
        new.powers[new.powers.index(g)] = (g[0], move(g[1]), g[2])
        new.local = new.local - {g[1]} | {move(g[1])}
    for n, *ends in d.wires:
        a, b = (move(p) if n in nets and _inside(box, p) else p for p in ends)
        if a[0] != b[0] and a[1] != b[1]:
            return None
        if a != b:
            new.wires.append((n, a, b))
    return new


def _free(d, osc):
    """Is there room for the moved figure among everything that is not part of it?"""
    mine = {n for a in osc.arms for n in (a.net, a.node)}
    glyphs = _symbols(d, osc, _hull(d, osc))
    boxes = [d.body(r) for r in osc.refs] + _texts(d, osc)
    boxes += [b for g in glyphs for b in d.glyph_boxes(*g)]
    x0, x1 = min(b[0] for b in boxes), max(b[2] for b in boxes)
    ys = [q.at[1] for r in osc.refs for q in d.pins(r)]
    rest = copy.copy(d)
    rest.parts = {r: p for r, p in d.parts.items() if r not in osc.refs}
    rest.powers = [g for g in d.powers if g not in glyphs]
    rest.wires = [(n, a, b) for n, a, b in d.wires if n not in mine and not (
        n == osc.ground and all(x0 - 2 * G <= p[0] <= x1 + 2 * G and min(ys) <= p[1] <= max(ys)
                                for p in (a, b)))]  # fmt: skip
    boxes.append((min(b[0] for b in boxes), min(ys), max(b[2] for b in boxes), max(ys)))
    scene = Scene(rest)
    return all(scene.clear(b, _PAD) for b in boxes)
