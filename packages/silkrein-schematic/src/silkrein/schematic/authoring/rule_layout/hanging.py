"""Grounds hang down and supplies stand up, also at a pin on the wrong side of a chip.

A symbol with a ground pin on its top would carry a ground upside-down there. A short lead to the
side gives it room to hang; where nothing is free it stays as it is.
"""

from __future__ import annotations

import itertools

from silkrein.core.authoring.sch.net_roles import is_ground_net

from .grid import G, on_segment
from .scene import Scene

FAR = 8  # grid steps a symbol may move to the side
RISE = 2  # and away from the chip
ROOM = 0.5  # mm between the symbol and what stands beside it


def hang(d, neg=()):
    """Turn every ground that points up and every supply that points down, but for the negative
    ones of ``neg`` and a supply at pins that call it ground."""
    ground = {q.net for r in d.placed for q in d.pins(r) if q.net and is_ground_net(q.name or "")}
    for g in sorted(g for g in d.powers if g[2] % 360 == 180 and g[0] not in neg):
        if g[0] in ground and not is_ground_net(g[0]):
            continue
        if found := _way(d, g):
            path, end = found
            d.powers[d.powers.index(g)] = (g[0], end, 0)
            d.wire(g[0], *path)
            d.local.discard(g[1])


def _way(d, g):
    """``(new wire, where the symbol goes)``: the shortest that is free."""
    net, (x, y), _rot = g
    out = -G if is_ground_net(net) else G
    ways = [
        (abs(k) + 3 * up, k < 0, up, k)
        for up in range(RISE + 1)
        for k in range(-FAR, FAR + 1)
        if abs(k) > 1
    ]
    sc = Scene(d)
    solid = [*sc.bodies.values(), *sc.texts, *sc.numbers]
    for _cost, _left, up, k in sorted(ways):
        path = [(x, y), (x, round(y + out * up, 4)), (round(x + k * G, 4), round(y + out * up, 4))]
        end = path[-1]
        legs = [(a, b) for a, b in itertools.pairwise(path) if a != b]
        if _drawn(d, net, legs[-1]):
            legs = legs[:-1]
        if not all(sc.free(net, a, b, (g,), ((x, y),)) for a, b in legs):
            continue
        new = (net, end, 0)
        if sc.glyph_ok(new, (g,)) and not any(
            _near(a, b) for a in d.glyph_boxes(*new) for b in solid
        ):
            return path, end
    return None


def _near(a, b):
    """Is there less than ``ROOM`` between two boxes?"""
    return a[0] < b[2] + ROOM and b[0] < a[2] + ROOM and a[1] < b[3] + ROOM and b[1] < a[3] + ROOM


def _drawn(d, net, leg):
    """Does a wire of the net run there already?"""
    return any(n == net and on_segment(leg[0], a, b) and on_segment(leg[1], a, b)
               for n, a, b in d.wires)  # fmt: skip
