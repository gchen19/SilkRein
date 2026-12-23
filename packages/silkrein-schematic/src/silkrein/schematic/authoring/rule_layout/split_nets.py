"""Nets that run through a part."""

from __future__ import annotations

import copy

from silkrein.core.authoring.sch.net_roles import is_ground_net, is_power_net

from .grid import CHAR_W, G
from .sheet import Drawing
from .values import CHIPS, PLUGS

HALF = "\u200b"  # ends the name of the second half of a net that passes through a part


def halves(spec, boxes, kinds):
    """A net with pins on the left and on the right side of one chip (an ESD array the line runs
    through) is laid out as two nets, before and after the part; both halves carry the net's
    name. Otherwise one of them has to loop round the part."""
    spec = copy.deepcopy(spec)
    d = Drawing(copy.deepcopy(spec))
    two = {r for r in d.parts if len(d.pins(r)) == 2}
    more = []
    for n in spec["nets"]:
        name, nn = n["name"], [(r, str(p)) for r, p in n["nodes"]]
        if is_ground_net(name) or is_power_net(name) or len({r for r, _p in nn}) < 3:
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
    split = {n for n, *_ in d.wires + d.labels if n.endswith(HALF)}
    for h in sorted(split):
        real = h[:-1]
        for n in (real, h):
            if any(k == n for k, *_ in d.labels):
                continue
            best = None
            for k, a, b in d.wires:
                if k == n and a[1] == b[1]:
                    x0, x1 = sorted((a[0], b[0]))
                    w = len(real) * CHAR_W
                    for i in range(int((x1 - x0) / G) + 1):
                        at = (round(x0 + i * G, 4), a[1])
                        for side, over in (("right", at[0] + w - x1), ("left", x0 - at[0] + w)):
                            free = sc(d).clear(d.label_box(real, at, side))
                            c = (
                                not free,
                                max(0, over),
                                abs(at[0] - (x0 + x1 + (w if side == "left" else -w)) / 2),
                                side,
                            )
                            if best is None or c < best[0]:
                                best = (c, at, side)
            if best:
                d.label(n, best[1], best[2])
    d.wires = [(n.rstrip(HALF), a, b) for n, a, b in d.wires]
    d.labels = [(n.rstrip(HALF), at, sd) for n, at, sd in d.labels]
