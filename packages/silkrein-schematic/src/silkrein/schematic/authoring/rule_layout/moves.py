"""The changes the search may try on one node: its pose, its names, the pin order of its box."""

from __future__ import annotations

import itertools
import re
from collections import defaultdict

from .oscillator_figure import ways
from .solver import Solver

NEAR = 2  # so few bypass capacitors stand at the pin they serve, never beside the chip
_FAMILY = re.compile(r"(.*?)(\d+)(\D*)")


def moves(sv: Solver, n, o):
    """The option sets one step from ``o`` for node ``n``."""
    kind = sv.m.nodes[n].kind
    if kind == "S":
        yield from _series(sv, n, o)
    elif kind == "V":
        yield from _hanging(sv, n, o)
    elif kind == "O":
        for flip, low in itertools.product((False, True), repeat=2):
            if (flip, low) != (o["flip"], o["low"]):
                yield {**o, "flip": flip, "low": low}
        yield from ({**o, "way": w} for w in ways(sv.m, sv.m.nodes[n].osc) if w != o["way"])
    elif kind == "D":
        yield from _device(sv, n, o)
        yield from _by_name(sv, n, o)
        if "plan" in o:
            for plan in _pin_orders(o["plan"]):
                yield {**o, "plan": plan}


def _series(sv, n, o):
    a, b = sv.m.nodes[n].nets
    for cap in "ABS":
        if cap != o.get("cap"):
            yield {**o, "cap": cap}
    yield {**o, "left": b if o["left"] == a else a}
    if sv.b.end(a) == sv.b.end(b) == "port" and (sv.m.kind[n] != "Y" or n in sv.upright):
        for pose in ("S", "Vd", "Vu"):
            if pose != o.get("pose", "S"):
                yield {**o, "pose": pose}
        if o.get("pose", "S") != "S":
            yield {**o, "loose": not o.get("loose")}


def _hanging(sv, n, o):
    yield {**o, "loose": not o.get("loose")}
    if n in sv.m.bridge.values():  # which side the tap of a bridge leg leaves on
        for side in (None, "L", "R"):
            if side != o.get("tap"):
                yield {**o, "tap": side}
    if sv.b.pullup(sv.m.nodes[n]):
        yield {**o, "wired": not o.get("wired")}


def _device(sv, n, o):
    m = sv.m
    pins = m.dev_pins(n)[0]
    if (n in m.conn or m.is_q(n)) and n not in m.turn and o.get("mir") in (None, "y"):
        yield {**o, "mir": None if o.get("mir") else "y"}
    side = defaultdict(int)  # (net, way) -> pins on it
    for _p, q, _t, _a, z in pins:
        if q and z[1] == 0:
            side[q, z] += 1
    for k in sorted({q for (q, _z), many in side.items() if many > 1 and sv.b.end(q) == "port"}):
        yield {**o, "low": tuple(sorted(set(o.get("low", ())) ^ {k}))}
    if any(q[0] == n and len(caps) > NEAR for q, caps in m.topbank.items()):
        for side_ in (None, "R", "L"):
            if side_ != o.get("bank"):
                yield {**o, "bank": side_}
    if any(z[1] and q and m.c(q) == "S" for _p, q, _t, _a, z in pins):
        yield {**o, "loose": not o.get("loose")}
    ends = [t[1][-1] for t in m.stack.get(n, {}).values() if m.c(t[1][-1]) == "S"]
    if len(ends) != len(set(ends)):
        for w in (None, "L", "R"):
            if w != o.get("wrap"):
                yield {**o, "wrap": w}


def _by_name(sv, n, o):
    """Take a net by its name instead of by wire. A tap, a feedback net, an output
    that the chip itself taps and a net one device keeps to itself are always wired; so is every
    pull-up pin."""
    m = sv.m
    level = {q for _p, q, _t, _a, z in m.dev_pins(n)[0] if z[1] == 0}
    for k in sorted(sv.node_nets(n)):
        if m.c(k) != "S" or k not in level or k in sv.tapped or (n, k) in m.taps:
            continue
        # while headers turn to their partner a new name would hide a wire that goes round its own
        if sv.fronts and (n, k) not in sv.labs:
            continue
        far = set(m.drv[k] | m.use[k]) | {r for r, *_ in m.ud[k]}
        hung = any(v.kind == "V" and k in (v.nets[0], v.nets[-1]) for v in m.nodes.values())
        if len(far) > 1 and (n in m.conn or not hung):
            yield {**o, "lab": tuple(sorted(set(o.get("lab", ())) ^ {k}))}


def _joined(groups):
    return list(itertools.chain.from_iterable(groups))


def _pin_orders(plan):
    """The same box with its pins in another order or at another pitch."""
    for s in "LR":
        k = plan.side[s]
        if (sorted_row := in_order(k)) != k:
            yield plan.changed(s, sorted_row)
        fam = [i for i in range(1, len(k)) if _same_family(k[i - 1][1], k[i][1])]
        if len(fam) > 1:  # D0 D1 D2 ... all at one other pitch
            for g in (0, 1, 2, 4):
                q = plan.spaced({(s, i): g for i in fam})
                if q.gaps != plan.gaps:
                    yield q
        grp = [list(g) for _n, g in itertools.groupby(k, key=lambda t: t[1] or t[0])]
        for i in range(len(grp) - 1):
            yield plan.changed(s, _joined([*grp[:i], grp[i + 1], grp[i], *grp[i + 2 :]]))
        for i in range(1, len(k)):
            if k[i][1] == k[i - 1][1]:
                continue
            for step in (2, 4, 6, -2):
                g = plan.gaps.get((s, i), 0) + step
                if 0 <= g <= 10:
                    yield plan.spaced({(s, i): g})


def _same_family(a, b):
    a, b = _FAMILY.fullmatch(a or ""), _FAMILY.fullmatch(b or "")
    return bool(a and b) and a.group(1, 3) == b.group(1, 3)


def in_order(row):
    """The same pins with D0 D1 D2 ... sorted among the places they hold."""
    fam = defaultdict(list)
    for i, (_p, n) in enumerate(row):
        if n and (q := _FAMILY.fullmatch(n)):
            fam[q[1], q[3]].append((int(q[2]), i))
    out = list(row)
    for v in fam.values():
        if len(v) > 2:
            for i, (_k, a) in zip(sorted(i for _k, i in v), sorted(v), strict=True):
                out[i] = row[a]
    return out


def as_partner(m, ref, plan, pose_of):
    """Orders of a box in which the pins that run to one other part stand in that part's pin
    order. ``pose_of(ref)`` is the other part's ``(mirror, plan)``."""
    for s in "LR":
        k = plan.side[s]
        grp = [list(g) for _n, g in itertools.groupby(k, key=lambda t: t[1] or t[0])]
        for r in m.dev:
            if r == ref:
                continue
            row = {}
            for _p, n, _t, at, o in m.dev_pins(r, *pose_of(r))[0]:
                if n and o[1] == 0:
                    row.setdefault(n, at[1])
            here = [i for i, g in enumerate(grp) if g[0][1] in row and m.c(g[0][1]) == "S"]
            want = sorted(here, key=lambda i, row=row: row[grp[i][0][1]])
            if len(here) > 2 and want != here:
                turned = list(grp)
                for i, j in zip(here, want, strict=True):
                    turned[i] = grp[j]
                yield plan.changed(s, _joined(turned))
