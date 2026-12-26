"""Shapes a reader knows as one figure: a bridge, and two like amplifiers joined by a resistor."""

from __future__ import annotations

import itertools
import re
from collections import defaultdict

from .values import AMPLIFIERS


def _feeds(m, n, conn_pin):
    """Sort key: small for the pair of nets that excites a bridge, large for the pair that is
    read."""
    u = n.upper()
    named = (
        0
        if re.search(r"EXC|DRV|DRIVE|SUPPLY|^[VE][+-]?$|^V(EX|S|D)|^E[+-]", u)
        else 2
        if re.search(r"SIG|SENS|OUT|TAP|^S[+-]", u)
        else 1
    )
    read = any(t == "input" for t in m.types[n])
    return named + 2 * read, conn_pin.get(n, 99)


def bridges(m, S, seqs):
    """Find the four-arm bridges and stand their arms as two strings. Returns what is left of the
    lying parts, and all strings."""
    edges = {r: frozenset((a, b)) for r, a, b in S if a != b}
    near = defaultdict(set)
    for r, e in edges.items():
        for n in e:
            near[n].add(r)
    pin = {}
    for r in m.conn:
        for p, n, *_ in m.dev_pins(r)[0]:
            if n:
                pin[n] = min(pin.get(n, 99), int(p) if str(p).isdigit() else 99)
    m.bridge = {}
    beside = {n: {q for r in rs for q in edges[r]} - {n} for n, rs in near.items()}
    for a, c in itertools.combinations(sorted(near), 2):
        for b, d in itertools.combinations(sorted((beside[a] & beside[c]) - {a, c}), 2):
            arm = {}
            for x, y in ((a, b), (b, c), (c, d), (d, a)):
                arm[x, y] = [r for r, e in edges.items() if e == {x, y}]
            if any(len(v) != 1 for v in arm.values()) or any(
                r in m.bridge for v in arm.values() for r in v
            ):
                continue
            refs = {v[0] for v in arm.values()}
            if len({m.kind[r] for r in refs}) > 1:
                continue
            pairs = sorted(
                ((a, c), (b, d)),
                key=lambda p: (
                    sum(_feeds(m, n, pin)[0] for n in p),
                    sum(_feeds(m, n, pin)[1] for n in p),
                    p,
                ),
            )
            top, bot = sorted(
                pairs[0],
                key=lambda n: (bool(re.search(r"(-|_?N|LO|NEG)$", n.upper())), pin.get(n, 99), n),
            )
            taps = sorted(
                pairs[1], key=lambda n: (pin.get(n, 99), bool(re.search(r"(-|_?N)$", n.upper())), n)
            )

            def one(x, y, edges=edges, refs=refs):
                return next(r for r in refs if edges[r] == {x, y})

            for t in taps:
                s = ([one(top, t), one(t, bot)], [top, t, bot])
                seqs = [*seqs, s]
                m.bridge |= dict.fromkeys(s[0], "+".join(s[0]))
            S = [q for q in S if q[0] not in refs]
            edges = {r: e for r, e in edges.items() if r not in refs}
    return S, seqs


def half_bridges(m):
    """``[(upper, lower)]`` of the transistor pairs of an H or three-phase bridge, two or more: a
    reader wants them as an H, and the columns of this layout do not give that."""
    top, foot = {}, {}
    for r in m.upright:
        for _p, n, _t, _at, o in m.dev_pins(r, m.mirror[r])[0]:
            if n and o[1] and m.c(n) == "S":
                (top if o[1] < 0 else foot)[r] = n
    halves = [(a, b) for a in sorted(foot) for b in sorted(top) if a != b and foot[a] == top[b]]
    return halves if len({n for a, _b in halves for n in [foot[a]]}) > 1 else []


def amp_pairs(m):
    """``[(a, b, joining part, {part at a: like part at b})]`` of like amplifiers with a common gain
    resistor."""
    out = []
    amps = [r for r in m.dev if r not in m.strip and r not in m.conn and m.kind[r] in AMPLIFIERS]
    for a, b in itertools.combinations(sorted(amps), 2):
        if m.d.parts[a].symbol != m.d.parts[b].symbol:
            continue
        num = {
            r: {n: m.d.slot(r, p) for p, n, _t, _a, o in m.dev_pins(r)[0] if n and o[1] == 0}
            for r in (a, b)
        }
        link = [
            (r, x, y)
            for r, x, y in m.S
            if m.c(x) == m.c(y) == "S"
            and (
                (x in num[a] and num[b].get(y) == num[a][x])
                or (y in num[a] and num[b].get(x) == num[a][y])
            )
        ]
        link = [
            q
            for q in link
            if q[1] != q[2] and "input" in m.types[q[1]] and "input" in m.types[q[2]]
        ]
        if len(link) != 1:
            continue
        mate = {}
        for r, x, y in m.S:  # parts at like pins, going outwards two steps
            for q, u, v in m.S:
                if r != q and r != link[0][0] != q and m.kind[r] == m.kind[q]:
                    na, nb = (
                        {num[a].get(x), num[a].get(y)} - {None},
                        {num[b].get(u), num[b].get(v)} - {None},
                    )
                    if (
                        na
                        and na == nb
                        and not {num[b].get(x), num[b].get(y)} - {None}
                        and not {num[a].get(u), num[a].get(v)} - {None}
                    ):
                        mate[r] = q
        out.append((a, b, link[0][0], mate))
    return out


def stacked(m, pair, lay, opt):
    """The start state with the two amplifiers in one layer, the joining part upright before
    them, like parts in one layer."""
    a, b, link, mate = pair
    lay, opt = dict(lay), {n: dict(o) for n, o in opt.items()}
    base = max(lay[a], lay[b])
    for n in lay:  # make room
        if lay[n] >= base and n not in (a, b):
            lay[n] += 2
    lay[a] = lay[b] = base + 1.0
    lay[link] = base
    opt[link] = {**opt[link], "pose": "Vd"}
    for r, q in mate.items():
        if r in m.fb and q in m.fb:
            lay[r] = lay[q] = base + 1.0
        else:
            lay[r] = lay[q] = max(lay[r], lay[q])
        opt[r] = {k: v for k, v in opt[r].items() if k != "pose"}
        opt[q] = {k: v for k, v in opt[q].items() if k != "pose"}
    return lay, opt


def uneven(m, pairs, s):
    """The price of an amplifier pair whose halves do not match."""
    out, first = 0.0, {}
    for i, k in enumerate(s.key):
        if k[0] in m.nodes and s.els[i].draw and not s.els[i].row:
            first.setdefault(k[0], s.y[i])
    for a, b, link, mate in pairs:
        if a not in s.at or b not in s.at:
            continue
        out += (
            3 * (first[a] > first[b])
            + 30 * (s.at[a] != s.at[b])
            + 10 * (s.opt[link].get("pose", "S") == "S")
        )
        for r, q in mate.items():
            if r in s.at and q in s.at:
                out += 6 * (s.at[r] - s.at[a] != s.at[q] - s.at[b]) + 6 * (
                    s.opt[r].get("pose", "S") != s.opt[q].get("pose", "S")
                )
                out += min(8, abs((first[r] - first[a]) - (first[q] - first[b])))
    return out


def askew(m, s):
    """A bridge with a leg out of line, something between its legs, or its header behind it."""
    out, first = 0.0, {}
    legs = sorted({v for v in m.bridge.values() if v in s.at})
    if len(legs) < 2:
        return 0.0
    for i, k in enumerate(s.key):
        first.setdefault(k[0], s.y[i])
    for a, b in itertools.combinations(legs, 2):
        if m.nodes[a].nets[0] != m.nodes[b].nets[0]:
            continue
        lo, hi = sorted((s.at[a], s.at[b]))
        out += (
            10 * (first[a] != first[b])
            + 40 * (lo == hi)
            + 30 * sum(1 for r in m.dev if r in s.at and lo <= s.at[r] <= hi)
        )
        out += 12 * sum(1 for r in m.conn if r in s.at and s.at[r] > hi)
        out += 4 * ((s.at[a], a) > (s.at[b], b)) if m.nodes[a].refs < m.nodes[b].refs else 0
    return out
