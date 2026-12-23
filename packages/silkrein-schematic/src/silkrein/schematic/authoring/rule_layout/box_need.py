"""Which of the spec's own symbols are redrawn as a box: those whose pin names cannot be read,
those whose pins stand against the flow of the drawing, and those drawn off its grid."""

from __future__ import annotations

import itertools
import re

from silkrein.core.authoring.sch.net_roles import is_power_net

from .grid import snap

_LAMPS = ("led", "diode")
_NEAR = 0.005  # millimetres; the connectivity check reads positions to 0.01
_NEAR = 0.005  # millimetres; the connectivity check reads positions to 0.01


def off_grid(d, r):
    """The wired pads of a part that no wire on the drawing grid can reach: a symbol drawn in
    another pitch. Empty for a two-pin part and for one of several units, which are no box."""
    d.place(r, (0, 0))
    pins = d.pins(r)
    if len(pins) < 3 or d.cat.is_multi_unit(d.parts[r].symbol):
        return []
    return [q.num for q in pins if q.net and any(abs(v - snap(v)) > _NEAR for v in q.at)]


def cramped(d, r, block):
    """Pin names hidden, or the names of two sides meeting inside the body."""
    d.place(r, (0, 0))
    pins = d.pins(r)
    if len(pins) < 3:
        return False
    if re.search(r"\(pin_names[^)]*(\([^)]*\)\s*)*\(?hide", block[:400]):
        return True
    x0, y0, x1, y1 = d.body(r)
    box = []
    for q in pins:
        w = len(q.name if q.name != "~" else "") * 1.2
        x, y = min(max(q.at[0], x0), x1), min(max(q.at[1], y0), y1)
        if w and q.out[1] == 0:
            box.append(
                (x + 1, y - 0.7, x + 1 + w, y + 0.7)
                if q.out[0] < 0
                else (x - 1 - w, y - 0.7, x - 1, y + 0.7)
            )
        elif w:
            box.append(
                (x - 0.7, y + 1, x + 0.7, y + 1 + w)
                if q.out[1] < 0
                else (x - 0.7, y - 1 - w, x + 0.7, y - 1)
            )
    return any(
        a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]
        for a, b in itertools.combinations(box, 2)
    )


def awkward(d, ref, reading):
    """The pins of a two-sided project symbol stand in package order, and that order fights the
    drawing: one net leaves on both sides, or the chip is fed from the right, or what it feeds
    leaves on the left. Such a chip is drawn as a functional box."""
    pins = [q for q in d.pins(ref) if q.net and q.type != "no_connect"]
    side = {}

    def role(q):
        return reading.role(ref, q.num)

    for q in pins:
        side.setdefault(q.net, set()).add(q.out[0])
    if any({1, -1} <= s for n, s in side.items() if not d.is_ground(n)):
        return True
    fed = {q.out[0] for q in pins if role(q) == "supply" and is_power_net(q.net) and q.out[0]}
    two = {r for r in d.parts if len(d.pins(r)) == 2}

    def far(q):
        return [
            (r, k.net)
            for (r, _p), n in d.net_of.items()
            if n == q.net and r in two
            for k in d.pins(r)
            if k.net != q.net
        ]

    def lamp(q):
        return any(
            d.kinds.get(r) in _LAMPS
            or any(d.kinds.get(r2) in _LAMPS for (r2, _p), n in d.net_of.items() if n == k)
            for r, k in far(q)
            if k
        )

    gives = {
        q.out[0]
        for q in pins
        if q.out[0]
        and (
            (role(q) in ("output", "switch") and is_power_net(q.net))
            or role(q) == "switch"
            or (role(q) not in ("ground", "supply") and lamp(q))
        )
    }
    return fed == {1} or gives == {-1}
