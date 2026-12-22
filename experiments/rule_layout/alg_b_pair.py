"""Cross-coupled pairs (two transistors, each driving the other's base or gate through a part) are drawn as mirror images.

    mirrored(m, facing)            {node: layer}, {node: option changes} of the mirrored drawing, or None
    lopsided(m, facing, at, first) how far a drawing is from being its own mirror image, as cost
"""
from __future__ import annotations

import itertools


def _halves(m, facing):
    """[(a, b, part from a's output to b's input, part from b's output to a's input, base net of a, base net of b)]"""
    out = []
    for a, b in itertools.combinations(sorted(facing), 2):
        ins = {}
        for q in (a, b):
            ins[q] = next((n for _p, n, _t, _at, o in m.dev_pins(q)[0] if n and o[1] == 0 and m.c(n) == "S"), None)
        outs = {q: {n for _p, n, _t, _at, o in m.dev_pins(q)[0] if n and o[1] and m.c(n) == "S"} for q in (a, b)}
        part = {}
        for x, y in ((a, b), (b, a)):
            part[x] = next((r for r, n1, n2 in m.S if ins[y] in (n1, n2) and ({n1, n2} - {ins[y]}) & outs[x]), None)
        if None not in (ins[a], ins[b], part[a], part[b]):
            out.append((a, b, part[a], part[b], ins[a], ins[b]))
    return out


def mirrored(m, facing, names):
    """Outside the transistors, then the coupling parts, in the middle what hangs on the two inputs."""
    got = _halves(m, facing)
    if len(got) != 1:
        return None
    a, b, pa, pb, na, nb = got[0]
    rest = [n for n in names if n not in (a, b, pa, pb)]
    on_a = [n for n in rest if m.nodes[n].kind == "V" and na in m.nodes[n].nets]
    on_b = [n for n in rest if m.nodes[n].kind == "V" and nb in m.nodes[n].nets]
    row = [a, pa, *on_b, *on_a, pb, b]
    if set(row) != set(names):
        return None
    opt = {a: {"mir": "y", "loose": True}, b: {"mir": None, "loose": True}}
    for part, first in ((pa, None), (pb, na)):
        nets = m.nodes[part].nets
        opt[part] = {"left": first or next(n for n in nets if n != nb), "cap": "A"}
    return {n: float(i) for i, n in enumerate(row)}, opt


def lopsided(m, facing, at, first):
    out = 0.0
    for a, b, pa, pb, *_ in _halves(m, facing):
        if a not in at or b not in at:
            continue
        mid = at[a] + at[b]
        for v in m.twins:
            for x, y in itertools.combinations([n for n in v if n in at], 2):
                out += 12 * (at[x] + at[y] != mid) + min(12, 2 * abs(first.get(x, 0) - first.get(y, 0)))
    return out
