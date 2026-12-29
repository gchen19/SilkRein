"""Nets drawn again so that they look alike, and the bar over an active-low name kept visible.

KiCad draws the bar of ``~{NAME}`` as high over its wire as the next pin's wire lies, so the names
of neighbours stand in steps."""

from __future__ import annotations

import math

from ..rule_layout.grid import G, drawn_width, on_segment, point
from ..rule_layout.scene import Scene
from .router import BEND, join_pins, net_cost
from .verdict import faults_of, worse
from .wiring import (
    all_pins,
    copied,
    is_rail,
    on_wires,
    piece_at,
    ports_of,
    reached,
    rewired,
    take_over,
    wire_graph,
)


def one_pattern(d, done):
    """A net that wanders is drawn again, with its name on the row of a pin. The names of its
    neighbours leave their loose ends first, for those stand in the way."""
    nets = sorted({n for n, *_ in d.wires if not is_rail(d, n)})
    wander = []
    chips = {q.net for q in all_pins(d) if len(d.pins(q.ref)) > 3}
    for net in (n for n in nets if n in chips):
        near = wire_graph(d, net)
        bends = sum(
            len(v) == 2 and len({p[0] for p in (k, *v)}) > 1 and len({p[1] for p in (k, *v)}) > 1
            for k, v in near.items()
        )
        if bends >= 3:
            wander.append(net)
    for net in wander:
        old, new = faults_of(d), copied(d)
        beside = [n for n in nets if n != net and any(_near(d, n, net))]
        for n in (net, *beside):
            _name_on_row(new, n)
        pins = [q for q in all_pins(new) if q.net == net]
        names = [x for x in new.labels if x[0] == net]
        new.wires, tips = [w for w in new.wires if w[0] != net], ()
        for q in list(pins):  # the wire goes on from the end of the name
            if len(names) == 1 and names[0][1][1] == q.at[1] and q.out[0] and names[0][1] != q.at:
                new.wires.append((net, q.at, names[0][1]))
                pins.remove(q)
                tips = (names[0][1],)
                break
        if not join_pins(new, net, pins, tips) or any(
            at not in on_wires(new, net) for _n, at, _s in names
        ):
            continue
        if (
            net_cost(new, net) < net_cost(d, net) - BEND
            and not worse(old, faults_of(new), crossings=1)
            and len(new.labels) == len(d.labels)
        ):
            take_over(d, new)
            done["wandering wires drawn again"] += 1


def _near(d, a, b):
    """Do two nets go to the same two parts? Then they should look alike."""
    one, two = (
        {q.ref for q in all_pins(d) if q.net == n and len(d.pins(q.ref)) > 2} for n in (a, b)
    )
    yield bool(one & two)


def _name_on_row(d, net):
    """The name stands on the level wire that leaves a pin, and its loose end goes."""
    here = [x for x in d.labels if x[0] == net]
    pins = [q for q in all_pins(d) if q.net == net]
    if len(here) != 1 or ports_of(d).get(net) or len(pins) < 2:
        return
    label = here[0]
    near = wire_graph(d, net)
    held = {q.at for q in pins} | {at for n, at, *_ in d.powers if n == net}
    if label[1] in held or len(near.get(label[1], ())) != 1:
        return
    wires, labels = list(d.wires), list(d.labels)
    at = label[1]
    while at not in held and len(near[at]) == 1:
        step = next(iter(near[at]))
        near[at].discard(step)
        near[step].discard(at)
        at = step
    d.labels.remove(label)
    d.wires = rewired(d, net, {p: s for p, s in near.items() if p in reached(near, pins[0].at)})
    size = math.ceil((drawn_width(net) + 0.6) / G) * G
    for q in sorted(pins, key=lambda q: -len(d.pins(q.ref))):
        if not q.out[0]:
            continue
        for k in (0, 1, 2):
            tip = point((q.at[0] + q.out[0] * (k * G + (size if q.out[0] > 0 else 0)), q.at[1]))
            spot = (net, tip, "left")
            on = on_wires(d, net)
            if tip in on and Scene(d).clear(d.label_box(*spot)):
                d.labels.append(spot)
                return
    d.wires, d.labels = wires, labels


def bars_shown(d, done):
    """KiCad draws the bar of ``~{NAME}`` as high over its wire as the next pin row lies: a wire
    there hides it, and the signal reads the wrong way round. Such a name moves along its own
    wire; one at the end of a stub goes past the end of the wire above (the owner's choice,
    2026-12-25). From the top row down, for a name that has moved out has a longer wire over the
    next one."""
    ports = ports_of(d)
    for lab in sorted(d.labels, key=lambda x: (x[1][1], x[1][0], x[0])):
        net, _at, side = lab
        if (
            not net.startswith("~{")
            or ports.get(net)
            or side not in ("left", "right")
            or not _hidden(d, *lab)
        ):
            continue
        old = faults_of(d)
        for way, moves in (("bars shown", _slid), ("names staggered", _staggered)):
            new = next((got for got in moves(d, lab) if not worse(old, faults_of(got))), None)
            if new:
                take_over(d, new)
                done[way] += 1
                break
        else:
            done["bars still hidden"] += 1


def _hidden(d, net, at, side) -> bool:
    """Does a wire of the row above lie on the bar of this name?"""
    x0, _y0, x1, _y1 = d.label_box(net, at, side)
    y = at[1] - 2.54
    return any(
        n != net
        and a[1] == b[1]
        and abs(a[1] - y) < 0.4
        and min(a[0], b[0]) < x1 - 0.5
        and max(a[0], b[0]) > x0 + 0.5
        for n, a, b in d.wires
    )


def _slid(d, lab):
    """The name elsewhere on its own wires, the nearest place first."""
    net, at, _side = lab
    if not any(
        (on_segment(at, a, b) and at not in (a, b)) or sum(at in w[1:] for w in d.wires) > 1
        for n, a, b in d.wires
        if n == net
    ):
        return  # it stands at the end of its wire
    spots, w = [], drawn_width(net)
    for n, a, b in d.wires:
        if n == net and a[1] == b[1]:
            x0, x1 = sorted((a[0], b[0]))
            spots += [
                (net, point((x0 + k * G, a[1])), "right") for k in range(1, int((x1 - x0 - w) / G))
            ]
    bare = copied(d)
    bare.labels.remove(lab)
    sc = Scene(bare)
    for spot in sorted(spots, key=lambda s: abs(s[1][0] - at[0]) + abs(s[1][1] - at[1])):
        if not _hidden(d, *spot) and sc.clear(d.label_box(*spot), 0.2):
            new = copied(bare)
            new.labels.append(spot)
            yield new


def _staggered(d, lab, most=40):
    """The stub of a name made longer, step by step, until the bar is clear of the wire above."""
    net, at, _side = lab
    pins = [q for q in piece_at(d, net, at)[1] if q.at[1] == at[1] and q.out[0]]
    ends = [w for w in d.wires if w[0] == net and at in w[1:]]
    if len(pins) != 1 or len(ends) > 1 or (at[0] - pins[0].at[0]) * pins[0].out[0] < 0:
        return
    way = pins[0].out[0]
    bare = copied(d)
    bare.labels.remove(lab)
    sc = Scene(bare)
    for k in range(1, most):
        tip = point((at[0] + way * k * G, at[1]))
        spot = (net, tip, "left" if way > 0 else "right")  # the text runs back over its wire
        if not sc.free(net, at, tip, touch=(at,)):
            return
        if _hidden(d, *spot) or not sc.clear(d.label_box(*spot), 0.0):
            continue
        new = copied(bare)
        new.wires.append((net, *sorted((at, tip))))
        new.labels.append(spot)
        new.wires = rewired(new, net, wire_graph(new, net))
        yield new
