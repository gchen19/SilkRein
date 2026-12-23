"""Buses (O7): which signals travel together, and the thick line with its name."""

from __future__ import annotations

import itertools
import re
from collections import defaultdict

from silkrein.core.authoring.sch.net_roles import is_ground_net

from .grid import CHAR_W, G

BUS_MIN = 8  # O7: so many like signals between two parts make a bus; fewer stay wires


_PAIR = re.compile(r"(.*?)(_?DP|_?DM|_?DN|[+-]|_P|_N)$", re.IGNORECASE)


def _like(names):
    halves, by = defaultdict(set), defaultdict(set)
    for x in names:
        if p := _PAIR.match(x):
            halves[p[1].upper()].add(p[2].upper())
    for x in names:
        if (p := _PAIR.match(x)) and len(halves[p[1].upper()]) > 1:
            continue
        if q := re.fullmatch(r"(.*?)(\d+)(\D*)", x):
            by[q[1], q[3]].add(x)
        if q := re.match(r"([A-Za-z][A-Za-z0-9]*)[_.](?=.)", x):
            by[q[1] + "_",].add(x)
    return sorted((s for s in by.values() if len(s) >= BUS_MIN), key=lambda s: (-len(s), sorted(s)))


def _natural(x):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", x)]


def _between(m):
    """``{net: parts}`` of the signals that may run in a bus: every pin on them is on the left or
    the right of a chip or a connector."""
    hung = {n for v in m.nodes.values() if v.kind == "V" for n in v.nets} | {
        n for st in m.stack.values() for _r, ns in st.values() for n in ns
    }
    sides = defaultdict(set)
    for r in m.dev:
        for _p, n, _t, _a, o in m.dev_pins(r)[0]:
            if n:
                sides[n].add(o[1])
    ends = {}
    for n, c in m.cls.items():
        if c == "S" and not is_ground_net(n) and n not in hung and sides[n] == {0}:
            ends[n] = {r for r, _p in m.nodes_of[n] if r in m.dev and not m.is_q(r)}
    return ends


def loose_bundles(m):
    """The bundles that are no family: so many nets that all run between the same parts, whatever
    they are called."""
    by = defaultdict(set)
    for n, rs in _between(m).items():
        if len(rs) > 1 and n not in getattr(m, "busof", ()):
            by[frozenset(rs)].add(n)
    big = [sorted(ns, key=_natural) for ns in by.values() if len(ns) >= BUS_MIN]
    return sorted(big, key=lambda ns: (-len(ns), ns))


def families(m):
    """The signals that run side by side between two parts: ``{"=" + first name: [nets]}``."""
    ends = _between(m)
    pairs = defaultdict(set)
    for n, rs in ends.items():
        for ab in itertools.combinations(sorted(rs), 2):
            pairs[ab].add(n)
    out, taken = {}, set()
    for _ab, ns in sorted(pairs.items(), key=lambda t: (-len(t[1]), t[0])):
        for like in _like(ns):
            fam = sorted(like - taken, key=_natural)
            if len(fam) >= BUS_MIN:
                out["=" + fam[0]] = fam
                taken |= set(fam)
    return out


def _walk(segs):
    """One polyline over all the strokes; a branch is walked out and back."""
    pts = {p for s in segs for p in s}
    near = defaultdict(set)
    for a, b in segs:
        i = 0 if a[1] == b[1] else 1
        on = sorted(
            {p for p in pts if p[1 - i] == a[1 - i] and min(a[i], b[i]) <= p[i] <= max(a[i], b[i])}
        )
        for p, q in itertools.pairwise(on):
            near[p].add(q)
            near[q].add(p)
    ends = sorted(p for p in near if len(near[p]) == 1) or sorted(near)

    def far(p):
        seen, best = {p}, [p]
        todo = [[p]]
        while todo:
            w = todo.pop()
            best = max(best, w, key=len)
            for q in sorted(near[w[-1]]):
                if q not in seen:
                    seen.add(q)
                    todo.append([*w, q])
        return best

    main = far(ends[0])
    left = set(near) - set(main)
    out, on_main = [], set(main)

    def branch(p, back):
        for q in sorted(near[p]):
            if q in left and q != back:
                left.discard(q)
                out.append(q)
                branch(q, p)
                out.append(p)

    for p in main:
        out.append(p)
        if p in on_main:
            branch(p, None)
    return [p for i, p in enumerate(out) if not i or p != out[i - 1]]


def draw_buses(d, segs, m, scene):
    """Join the strokes of each bus to one line and put its name where there is room."""
    for name in sorted(segs):
        members = m.buses[name]
        ss = [tuple(sorted((a, b))) for a, b in segs[name] if a != b]
        text = d.bus_name(members)
        w = len(text) * CHAR_W
        d.bus(members, *_walk(ss))
        sc = scene(d)
        spots = []
        for a, b in ss:
            if a[1] == b[1]:  # on a level stroke, near its middle
                n = int((b[0] - a[0] - w) / G)
                spots += [(abs(k - n / 2), (round(a[0] + k * G, 4), a[1])) for k in range(n + 1)]
            else:  # at an end, on a short tail when the end itself is not free
                spots += [
                    (30 + 40 * (k > 0) + 4 * k, (a[0], round(a[1] - k * G, 4))) for k in range(6)
                ]
                spots += [
                    (32 + 40 * (k > 0) + 4 * k, (b[0], round(b[1] + k * G, 4))) for k in range(6)
                ]
        ends = {p for s in ss for p in s}
        best = None
        for _c, at in sorted(spots):
            tail = min(((abs(p[1] - at[1]), p) for p in ends if p[0] == at[0]), default=(0, at))
            if any(
                a[1] == b[1] == at[1] and min(a[0], b[0]) <= at[0] <= max(a[0], b[0]) for a, b in ss
            ):
                tail = (0, at)
            y0, y1 = sorted((tail[1][1], at[1]))
            if tail[0] > 0.1 and not sc.clear(
                (at[0] - 0.3, y0 + 0.3, at[0] + 0.3, y1 + 0.3)
                if at[1] > tail[1][1]
                else (at[0] - 0.3, y0 - 0.3, at[0] + 0.3, y1 - 0.3)
            ):
                continue
            for side in ("right", "left"):
                bx = d.label_box(text, at, side)
                if sc.clear(bx):
                    best = (at, side, tail)
                    break
            if best:
                break
        if best and best[2][0] > 0.1:
            d.buses[-1] = (
                d.buses[-1][0],
                tuple(_walk([*ss, tuple(sorted((best[2][1], best[0])))])),
            )
        ms, pts, *_ = d.buses[-1]
        d.buses[-1] = (ms, pts, *(best[:2] if best else (ss[0][0], "right")))
