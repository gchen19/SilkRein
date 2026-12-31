"""Nets that run through a part."""

from __future__ import annotations

import copy

from .board_names import longest_run
from .net_use import is_auto_name
from .sheet import Drawing
from .values import CHIPS, PLUGS

HALF = "\u200b"  # ends the name of the second half of a net that passes through a part


_SUPPLY = {"power_in", "power_out"}


def real(net):
    """The name that both halves of a split net have on the sheet."""
    return net.rstrip(HALF)


def piece(net, name, nodes):
    """``net`` cut to these ``nodes``, under ``name``. A pin that drives or reads it is named where
    the pin is. The other leg of its pair is not: two pieces with one partner contradict each other
    (#1157), nothing here reads it, and the spec was checked before it was cut."""
    pins = {f"{r}/{p}" for r, p in nodes}
    out = {k: v for k, v in net.items() if k not in ("diff_pair_with", "driver", "consumers")}
    if str(net.get("driver")) in pins:
        out["driver"] = net["driver"]
    if read := [c for c in net.get("consumers") or () if str(c) in pins]:
        out["consumers"] = read
    return {**out, "name": name, "nodes": [list(q) for q in nodes]}


def halves(spec, boxes, kinds, taps=()):
    """A net with pins on the left and on the right side of one chip (an ESD array the line runs
    through) is laid out as two nets, before and after the part; both halves carry the net's
    name. Otherwise one of them has to loop round the part. Not a net with a supply pin on it: that
    one gets symbols or a rail, whatever it is called. Where no connector is on the net no
    line runs through, as at the threshold and the trigger of a timer: a net that nobody named is
    then drawn in one piece. Nor does it at a chip that taps its own output (``taps``, of
    :mod:`.own_taps`): the net turns back there, and that turn is a wire."""
    spec = copy.deepcopy(spec)
    d = Drawing(copy.deepcopy(spec))
    two = {r for r in d.parts if len(d.pins(r)) == 2}
    nets, more = [], []
    for n in spec["nets"]:
        nets.append(n)
        name, nn = n["name"], [(r, str(p)) for r, p in n["nodes"]]
        if d.is_ground(name) or d.is_supply(name) or len({r for r, _p in nn}) < 3:
            continue
        if any(q.net == name and q.type in _SUPPLY for r in d.parts for q in d.pins(r)):
            continue
        for r in sorted({r for r, _p in nn} - two - set(boxes)):
            if kinds.get(r) not in CHIPS | {"diode"} or (r, name) in taps:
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
                    and (d.is_ground(k.net or "") or d.is_supply(k.net or ""))
                    for k in d.pins(q[0])
                ):
                    before.add(q)  # a pull or shunt part stays before it
            if is_auto_name(name) and not any(kinds.get(q[0]) in PLUGS for q in before):
                break
            after = [q for q in nn if q not in before]
            if len(before) > 1 and after:
                nets[-1] = piece(n, name, [q for q in nn if q in before])
                more.append(piece(n, name + HALF, after))
            break
    spec["nets"] = nets + more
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
