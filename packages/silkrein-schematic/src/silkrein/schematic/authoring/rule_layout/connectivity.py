"""The netlist of a drawing, read off its geometry alone.

This is the layout's own check before it hands a sheet out; KiCad's netlist export remains the
judge.
"""

from __future__ import annotations

_STEPS = 100  # per millimetre: KiCad joins what meets on one point and nothing beside it


def place(at):
    """A point as :func:`pieces` knows it."""
    return (round(at[0] * _STEPS), round(at[1] * _STEPS))


def pieces(d):
    """Connected copper of the drawing: {pin (ref, num): piece id}, {piece id: names on it}, by
    geometry only."""
    par = {}

    def find(a):
        par.setdefault(a, a)
        while par[a] != a:
            par[a] = par[par[a]]
            a = par[a]
        return a

    pts = {}
    for r in d.parts:
        for q in d.pins(r):
            pts.setdefault(place(q.at), []).append(("pin", r, q.num))
    names = [(place(at), n) for n, at, *_ in d.labels + d.powers]
    segs = [(place(a), place(b)) for _n, a, b in d.wires]
    ends = {q for sg in segs for q in sg}
    for a, b in segs:
        par[find(a)] = find(b)
        for q in [*pts, *[k for k, _ in names], *ends]:
            if min(a[0], b[0]) <= q[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= q[1] <= max(
                a[1], b[1]
            ):
                par[find(q)] = find(a)
    local = {(r, p): find(k) for k, v in pts.items() for _t, r, p in v}
    return local, find, names


def netcheck(d):
    """Nets of the spec that the drawing does not reproduce (own check on geometry; kicad-cli is
    the judge)."""
    local, find, names = pieces(d)
    par = {}

    def f2(a):
        while par.setdefault(a, a) != a:
            a = par[a]
        return a

    for k, n in names:
        par[f2(("p", find(k)))] = f2(("n", n))
    bad = set()
    owner = {}
    for (r, p), root in local.items():
        n = d.net_of.get((r, p))
        if n is None:
            continue
        g = f2(("p", root))
        if owner.setdefault(g, n) != n:
            bad |= {n, owner[g]}
    for n in set(d.net_of.values()):
        if len({f2(("p", root)) for k, root in local.items() if d.net_of.get(k) == n}) > 1:
            bad.add(n)
    return bad
