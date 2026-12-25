"""Headers that face their partner, so that the wires between them run straight.

A climb changes one thing at a time, and turning a header round alone costs a crossing for every
two of its wires: the order of the pins has to change in the same step, or the column. The ways
to stand listed here do all of it at once.
"""

from __future__ import annotations

import itertools
from collections import Counter, defaultdict

FEW = 2  # so many wires between a header and one other part are a bundle
BACK = 16.0  # the price of a wire that leaves a header away from everything it goes to
MORE = 48.0  # and, on top of its usual price, of a crossing that turning the headers adds
_FLIPS = {(False, False): None, (True, False): "y", (False, True): "x", (True, True): "xy"}


def _turned(mir, about, upended):
    """The mirror state ``mir``, also turned about or upended."""
    was = next(k for k, v in _FLIPS.items() if v == mir)
    return _FLIPS[was[0] != about, was[1] != upended]


def _level(m, ref, o):
    """``{net: (side, row)}`` of the signals on the left (-1) and right (1) pins of a part."""
    out = {}
    for _p, n, _t, at, way in m.dev_pins(ref, o.get("mir"), o.get("plan"))[0]:
        if n and way[0] and m.c(n) == "S":
            out.setdefault(n, (way[0], at[1]))
    return out


def partners(m, names):
    """``[(header, partner, [net])]``: every header with the part it shares most signals with, a
    chip before another header; the thickest bundle first."""
    on = defaultdict(set)
    for r in m.dev:
        if r in names:
            for n in _level(m, r, {"mir": m.mirror.get(r), "plan": m.plan.get(r)}):
                on[r].add(n)
    out = []
    for h in sorted(on):
        if h in m.conn and h not in m.turn:
            pairs = [(h, p, sorted(on[h] & on[p])) for p in sorted(on) if p != h]
            out += sorted(pairs, key=lambda t: (-len(t[2]), t[1] in m.conn))[:1]
    out = [t for t in out if len(t[2]) >= FEW]
    return sorted(out, key=lambda t: (-len(t[2]), t[:2]))


def astray(m, s, opt, bundle):
    """Does the header of this bundle turn its back on its partner?"""
    h, p, nets = bundle
    mine, far = _level(m, h, opt[h]), _level(m, p, opt[p])
    return any(
        mine[n][0] * (s.at[p] - s.at[h]) <= 0 or far[n][0] * (s.at[h] - s.at[p]) <= 0
        for n in nets
        if n in mine and n in far
    )


def turned_back(sv, s, opt):
    """The price of the wires that have to go round their own header, and of more crossings than
    ``sv.most``: wires that go round it one inside the other are no tangle."""
    out = MORE * max(0, s.cross - sv.most)
    for h in sv.names:
        if h in sv.m.conn:
            for n, (face, _y) in _level(sv.m, h, opt[h]).items():
                net = sv.m.busof.get(n, n)
                far = [
                    (s.at[r] - s.at[h]) * face
                    for r in sv.names
                    if r != h and net in sv.node_nets(r) and n not in opt[r].get("lab", ())
                ]
                wired = n not in opt[h].get("lab", ())
                out += BACK * bool(wired and far and max(far) <= 0)
    return out


def _boxed(m, p, plan, nets, side):
    """The box ``plan`` with ``nets`` together on one side in this order, or ``None`` when the
    convention wants one of its pins on the other side."""
    usual = m.reading.sides(p)
    other = {"L": "right", "R": "left"}[side]
    rows, moved = {k: list(plan.side[k]) for k in "LR"}, defaultdict(list)
    for k in "LR":
        for pad, n in plan.side[k]:
            if n in nets:
                if k != side and usual.get(pad) == other:
                    return None
                moved[n].append((pad, n))
    here = next((i for i, (_p, n) in enumerate(rows[side]) if n in nets), len(rows[side]))
    out = plan
    for k in "LR":
        row = [q for q in rows[k] if q[1] not in nets]
        if k == side:
            row[here:here] = itertools.chain.from_iterable(moved[n] for n in nets)
        if row != rows[k]:
            out = out.changed(k, row)
    return out


def _partner_ways(m, p, opt, nets, order):
    """``[(options, side)]``: how the partner may show the bundle on one side."""
    o = opt[p]
    if "plan" in o and p not in m.settled:
        plans = ((_boxed(m, p, o["plan"], order, k), sg) for k, sg in (("L", -1), ("R", 1)))
        return [({**o, "plan": q}, sg) for q, sg in plans if q]
    sides = Counter(sg for n, (sg, _y) in _level(m, p, o).items() if n in nets)
    if p in m.conn and p not in m.turn:
        sg = next(iter(sides))
        return [(o, sg), ({**o, "mir": _turned(o.get("mir"), True, False)}, -sg)]
    return [(o, sg) for sg, many in sorted(sides.items()) if 2 * many >= len(nets)]


def ways_to_face(m, lay, opt, bundle):
    """Two lists of ``(columns, options)`` in which the header stands beside its partner and faces
    it: with its pins in their order from the top, and upended."""
    h, p, nets = bundle
    mine = _level(m, h, opt[h])
    face = next(iter(mine.values()))[0]
    columns = sorted(set(lay.values()))
    for upended in (False, True):
        ways = []
        order = sorted((n for n in nets if n in mine), key=lambda n: mine[n][1], reverse=upended)
        for o, sg in _partner_ways(m, p, opt, nets, order):
            mir = _turned(opt[h].get("mir"), face == sg, upended)
            new = {**opt, p: o, h: {**opt[h], "mir": mir}}
            i = columns.index(lay[p]) + sg
            beside = [columns[i]] if 0 <= i < len(columns) else []
            ways += [({**lay, h: v}, new) for v in [lay[p] + sg * 0.25, *beside]]
        if ways:
            yield ways
