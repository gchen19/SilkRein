"""Nets that run through a part."""

from __future__ import annotations

import copy

from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net

from .board_names import longest_run
from .sheet import Drawing
from .values import CHIPS, PLUGS

HALF = "\u200b"  # ends the name of the second half of a net that passes through a part


_SUPPLY = {"power_in", "power_out"}


def real(net):
    """The name that both halves of a split net have on the sheet."""
    return net.rstrip(HALF)


def halves(spec, boxes, kinds):
    """A net with pins on the left and on the right side of one chip (an ESD array the line runs
    through) is laid out as two nets, before and after the part; both halves carry the net's
    name. Otherwise one of them has to loop round the part. Not a net with a supply pin on it: that
    one gets symbols or a rail, whatever it is called."""
    spec = copy.deepcopy(spec)
    d = Drawing(copy.deepcopy(spec))
    two = {r for r in d.parts if len(d.pins(r)) == 2}
    more = []
    for n in spec["nets"]:
        name, nn = n["name"], [(r, str(p)) for r, p in n["nodes"]]
        if is_ground_net(name) or is_power_net(name) or len({r for r, _p in nn}) < 3:
            continue
        if any(q.net == name and q.type in _SUPPLY for r in d.parts for q in d.pins(r)):
            continue
        for r in sorted({r for r, _p in nn} - two - set(boxes)):
            if kinds.get(r) not in CHIPS | {"diode"}:
                continue
            side = {q.num: q.out[0] for q in d.pins(r) if q.net == name}
            if set(side.values()) != {1, -1}:
                continue
            before = {q for q in nn if q[0] not in two and kinds.get(q[0]) in PLUGS} | {
                q for q in nn if q[0] == r and side[q[1]] < 0
            }
            for q in nn:
                if q[0] in two and any(
                    d.net_of.get((q[0], k.num)) != name
                    and is_ground_net(k.net or "") | is_power_net(k.net or "")
                    for k in d.pins(q[0])
                ):
                    before.add(q)  # a pull or shunt part stays before it
            after = [q for q in nn if q not in before]
            if len(before) > 1 and after:
                n["nodes"] = [list(q) for q in nn if q in before]
                more.append({**n, "name": name + HALF, "nodes": [list(q) for q in after]})
            break
    spec["nets"] += more
    return spec


def name_halves(d, sc):
    """Both halves of a split net get their real name; a half that shows none yet gets it on its
    longest free level run."""
    split = {n for n, *_ in d.wires + d.labels + d.powers if n.endswith(HALF)}
    for h in sorted(split):
        for n in (real(h), h):
            if any(k == n for k, *_ in d.labels + d.powers):
                continue
            if at := longest_run(d, sc(d), n, real(h)):
                d.label(n, *at)
    d.wires = [(real(n), a, b) for n, a, b in d.wires]
    d.labels = [(real(n), at, sd) for n, at, sd in d.labels]
    d.powers = [(real(n), at, rot) for n, at, rot in d.powers]
