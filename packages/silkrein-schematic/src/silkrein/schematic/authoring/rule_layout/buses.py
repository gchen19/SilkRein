"""Buses (O7): which signals travel together, and the thick line with its name.

Like signals that somebody named have their names at their pins (owner, 2026-12-25), and so has a
bundle of unlike names where its wires are a tangle (:mod:`.tangles`). A bus is for signals
without a name, where more than two connectors share them."""

from __future__ import annotations

import itertools
import re
from collections import defaultdict

from .guards import wired_whole
from .net_use import is_auto_name
from .pulls import APART
from .split_nets import real
from .values import PLUGS, natural

BUS_MIN = 8  # O7: so many like signals between two parts have their names there; fewer are wires
SHARED_MIN = 5  # so many signals without a name, where more than two connectors share them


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


def no_member(m, net):
    """Is this net none of a bundle? One that ends on a ground pin: the return of a load is no
    signal of one, whatever the author calls it. And one whose name KiCad made up, for that says
    nothing at a pin. But where more than two connectors share such a net, as on boards that pass
    whole headers on, the wires alone cross each other everywhere, and the owner wants a bus."""
    if is_auto_name(real(net)) and _plugs_on(m, net) <= 2:
        return True
    return any(m.reading.role(*node) == "ground" for node in m.nodes_of[net])


def _plugs_on(m, net):
    """How many connectors are on this net, or on the whole of which it is one half. One of two rows
    counts as well, though it has pins on both sides as a chip has (it is not in ``m.conn``)."""
    halves = (ns for n, ns in m.nodes_of.items() if real(n) == real(net))
    return sum(m.d.kinds.get(r) in PLUGS for r in {r for ns in halves for r, _p in ns})


def _between(m):
    """``{net: parts}`` of the signals that may run together: every pin on them is on the left or
    the right of a chip or a connector, and :func:`no_member` says of none that it is out."""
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
        if n.endswith(APART) or no_member(m, n):  # joined by name, or out
            continue
        if c == "S" and not m.d.is_ground(n) and n not in hung and sides[n] == {0}:
            ends[n] = {r for r, _p in m.nodes_of[n] if r in m.dev and not m.is_q(r)}
    return ends


def loose_bundles(m):
    """The bundles that are no family: so many nets that all run between the same parts, however
    unlike the names are that the author gave them."""
    named = {n for n in _between(m) if not is_auto_name(real(n))}
    return _bundles(m, BUS_MIN, named - {n for ns in families(m) for n in ns})


def shared_bundles(m):
    """The bundles that get a bus: :data:`SHARED_MIN` or more nets that nobody named, that the same
    parts share and more than two connectors among them."""
    return _bundles(m, SHARED_MIN, {n for n in _between(m) if is_auto_name(real(n))})


def named_at_pins(m):
    """The signals that have their names at their pins, and no wire from part to part: those of the
    families, and the others that run between the same parts as some of them where that makes a
    bundle. A header with half of its rows by name and half by wire is harder to read."""
    like = {n for ns in families(m) for n in ns}
    along = _bundles(m, BUS_MIN, {n for n in _between(m) if not is_auto_name(real(n))})
    out = {n for ns in (like, *(b for b in along if like & set(b))) for n in ns}
    return {real(n) for n in out} - wired_whole(m, out)


def own_names(m):
    """``{net: the parts with a name of their own at each pin}`` of :func:`named_at_pins`: the chips
    and connectors on it but for a clamp and the connector it protects, which a wire joins."""
    out = defaultdict(set)
    for n, pins in m.nodes_of.items():
        if real(n) in m.at_pins:
            wired = {r for r, _p in m.guards.get(n, ())}
            out[real(n)] |= {r for r, _p in pins if r in m.dev} - wired
    return dict(out)


def _bundles(m, least, nets):
    by = defaultdict(set)
    for n, rs in _between(m).items():
        if len(rs) > 1 and n in nets:
            by[frozenset(rs)].add(n)
    big = [sorted(ns, key=natural) for ns in by.values() if len(ns) >= least]
    return sorted(big, key=lambda ns: (-len(ns), ns))


def families(m):
    """The like-named signals that run side by side between two parts: ``[[net, ...]]``."""
    ends = {n: rs for n, rs in _between(m).items() if not is_auto_name(real(n))}
    pairs = defaultdict(set)
    for n, rs in ends.items():
        for ab in itertools.combinations(sorted(rs), 2):
            pairs[ab].add(n)
    out, taken = [], set()
    for _ab, ns in sorted(pairs.items(), key=lambda t: (-len(t[1]), t[0])):
        for like in _like(ns):
            fam = sorted(like - taken, key=natural)
            if len(fam) >= BUS_MIN:
                out.append(fam)
                taken |= set(fam)
    return out


def walk(segs):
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


def draw_buses(d, segs, m):
    """Join the strokes of each bus to one line. :func:`.bus_names.name_buses` names it when the
    rest of the sheet is drawn."""
    for name in sorted(segs):
        strokes = [tuple(sorted((a, b))) for a, b in segs[name] if a != b]
        members = tuple(dict.fromkeys(map(real, m.buses[name])))
        d.buses.append((members, tuple(walk(strokes)), None, "right"))
