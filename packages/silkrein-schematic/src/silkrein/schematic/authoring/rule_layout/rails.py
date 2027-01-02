"""Supply and ground rails drawn as one straight wire with one symbol (O2)."""

from __future__ import annotations

import itertools
from collections import Counter, defaultdict

from ..part_identity.kinds import TRANSISTORS
from .connectivity import pieces, place
from .grid import G
from .own_ground import OwnGround
from .scene import Scene, _touch
from .values import CHIPS

WORTH = 50
SMALL = 80
FEW = 15
PAIR = 30
FEWEST = 3
LEAD = 46
SIDE = 12  # and beside a chip with a capacitor at its pin: none is led down past the chip
NOWHERE = ("", (-1, ""))  # the group of a symbol that no part is wired to; it sorts like the rest


def groups(spec):
    """{ref: group}: the spec's subsystem, or one group when it names fewer than two."""
    g = {str(p["ref"]): str(p.get("subsystem") or "") for p in spec["parts"]}
    return g if len(set(g.values())) > 1 else dict.fromkeys(g, "")


def _owners(d, group, nowhere=""):
    """{glyph: group of the parts wired to it}, by following the drawn wire."""
    par = {}

    def find(a):
        while par.setdefault(a, a) != a:
            a = par[a]
        return a

    pts = {q.at: r for r in d.parts for q in d.pins(r)}
    for n, a, b in d.wires:
        par[find(a)] = find(b)
        for p in [
            *pts,
            *[g[1] for g in d.powers],
            *[w[1] for w in d.wires if w[0] == n],
            *[w[2] for w in d.wires if w[0] == n],
        ]:
            if _touch(p, p, a, b):
                par[find(p)] = find(a)
    vote = defaultdict(Counter)
    for at, r in pts.items():
        vote[find(at)][group.get(r, nowhere)] += 1
    return {
        g: (vote[find(g[1])].most_common(1)[0][0] if vote[find(g[1])] else nowhere)
        for g in d.powers
    }, find


def rails(d, spec, plain=(), row=None, serves=None):
    """Join the symbols of each supply and ground of a block by a drawn rail where that is worth
    its wire. The nets of ``plain`` keep a symbol at each place. ``row`` says in which row of the
    page and in which copied figure a part stands: no rail leads from one to the next. ``serves``:
    the bypass capacitors, as :class:`.own_ground.OwnGround` takes them."""
    group = {r: (g, (row or {}).get(r, (0, ""))) for r, g in groups(spec).items()}
    nets = {g[0] for g in d.powers} - set(plain)
    for net in sorted(nets, key=lambda n: (not d.is_ground(n), n)):
        before = (list(d.wires), list(d.powers))
        for down in (True, False):
            for _ in range(12):
                own, find = _owners(d, group, NOWHERE)
                done = False
                for grp in sorted({own[g] for g in own if g[0] == net}):
                    done |= _one_rail(
                        d,
                        net,
                        down,
                        [
                            g
                            for g in d.powers
                            if own.get(g) == grp and g[0] == net and g[1] not in d.local
                        ],
                        find,
                        serves or {},
                    )
                if not done:
                    break
        watching = getattr(serves, "watching", ())
        if not d.is_ground(net) and _two_styles(d, net, group, before) \
                and not _wires_a_tap(d, net, before[0], watching):  # fmt: skip
            d.wires, d.powers = before
    while _join_two(d, group, plain, serves):
        pass
    _drop_spare(d, group)
    _drop_loose(d)


def _two_styles(d, net, group, before):
    """A supply drawn partly as a rail and partly as lone glyphs in one group, although a few
    glyphs would name every part of it. One net has one style: with `FEWEST` glyphs or fewer it
    is the glyphs, else the rail stays and the odd glyph with it."""
    old = [g for g in before[1] if g[0] == net]
    if not len([g for g in d.powers if g[0] == net]) < len(old) <= FEWEST:
        return False
    own, find = _owners(d, group, NOWHERE)
    joined = Counter(find(g[1]) for g in old)
    for g in d.powers:
        for h in d.powers:
            if (
                g[0] == h[0] == net
                and own[g] == own[h]
                and joined[find(g[1])] > 1
                and joined[find(h[1])] == 1
            ):
                return True
    return False


def _wires_a_tap(d, net, before, watching):
    """Has a feedback pin a wire to its supply that it had not? It keeps that (O5)."""
    taps = [k for k in sorted(watching) if d.net_of.get(k) == net]
    pins = [(r, q.num) for r in d.parts for q in d.pins(r) if q.net == net] if taps else []

    def wired():
        piece = pieces(d)[0]
        return {t for t in taps if t in piece
                and any(k != t and piece[k] == piece[t] for k in pins)}  # fmt: skip

    now, wires = wired(), d.wires
    d.wires = before
    had = wired()
    d.wires = wires
    return bool(now - had)


def _join_two(d, group, plain, serves=None):
    """Two glyphs of one net, one above the other (two inputs that share a source): one upright
    wire between their leads and one glyph less, when that wire is short and touches nothing."""
    own, find = _owners(d, group, NOWHERE)
    sc, best, own_ground = Scene(d), None, OwnGround(d, serves or {})
    for g, h in itertools.combinations(sorted(d.powers), 2):
        (xa, ya), (xb, yb) = g[1], h[1]
        if (
            g[0] != h[0]
            or g[0] in plain
            or g[1] in d.local
            or h[1] in d.local
            or own[g] != own[h]
            or find(g[1]) == find(h[1])
            or ya == yb
            or not own_ground.one_group((g[1], h[1]))
        ):
            continue
        for x in sorted({xa, xb}):
            path = [(xa, ya), (x, ya), (x, yb), (xb, yb)]
            wire = (abs(xa - x) + abs(xb - x) + abs(ya - yb)) / G
            if (
                wire > PAIR
                or (best and wire >= best[0])
                or not all(
                    sc.free(g[0], a, b, (g, h), (g[1], h[1])) for a, b in itertools.pairwise(path)
                )
            ):
                continue
            old = d.wires
            d.wires = [*old, *[(g[0], a, b) for a, b in itertools.pairwise(path) if a != b]]
            stay = next((k for k in (g, h) if sc.glyph_ok(k, (g, h))), None)
            d.wires = old
            if stay:
                best = (wire, path, stay, h if stay is g else g)
    if best:
        _join(d, sc, best)
    return bool(best)


def _join(d, sc, best):
    """Draw what :func:`_join_two` found: the upright wire, and a level one from each glyph that
    does not stand on it. Where nothing but the end of a lead was under the glyph that goes, the
    lead ends at the new wire instead."""
    _wire, path, stay, gone = best
    net, end, x = stay[0], gone[1], path[1][0]
    on_pin = any(q[0] == end for q in sc.pins)
    if not on_pin:

        def cut(p, a, b):
            level = a[1] == b[1] and min(a[0], b[0]) <= x <= max(a[0], b[0])
            return (x, p[1]) if p == end and level else p

        d.wires = [(n, cut(a, a, b), cut(b, a, b)) if n == net else (n, a, b)
                   for n, a, b in d.wires]  # fmt: skip
        d.wires = [w for w in d.wires if w[1] != w[2]]
    held = on_pin or any(n == net and _touch(end, end, a, b) for n, a, b in d.wires)
    d.wire(net, *path[1:3])
    for p in (path[0], path[3]):
        if p[0] != x and (p != end or held):
            d.wire(net, p, (x, p[1]))
    d.powers.remove(gone)


def _drop_spare(d, group):
    """Two glyphs of one net on one wired piece: the later one goes."""
    _own, find = _owners(d, group, NOWHERE)
    seen, keep = set(), []
    for g in sorted(d.powers, key=lambda g: (g[0], g[2] % 360 != 0, g[1])):
        k = (g[0], find(g[1]))
        if k in seen:
            continue
        seen.add(k)
        keep.append(g)
    d.powers = [g for g in d.powers if g in keep]


def _drop_loose(d):
    """A symbol, or a named wire, that reaches no part goes: it joins nothing that its name does
    not join already, and KiCad calls it loose."""
    _on, find, _names = pieces(d)
    held = {q.at for r in d.parts for q in d.pins(r)} | {at for at, _way in d.bus_entries}
    held = {find(place(at)) for at in {*held, *d.ends}}
    d.wires = [w for w in d.wires if find(place(w[1])) in held]
    d.powers = [g for g in d.powers if find(place(g[1])) in held]
    d.labels = [n for n in d.labels if find(place(n[1])) in held]


def _one_rail(d, net, down, pool, find, serves):
    """Best single rail over these glyphs; True when it was drawn."""
    face = 0 if d.is_ground(net) == down else 180  # rotation of a glyph that hangs off this rail
    pool = [g for g in pool if g[2] % 360 in (face, 90, 270)]
    if len(pool) < 2 or not any(g[2] % 360 == face for g in pool):
        return False
    sc, sg, best = Scene(d), 1 if down else -1, None
    one_group = OwnGround(d, serves).one_group
    rows = {round(g[1][1] / G) for g in pool if g[2] % 360 == face}
    edge = max(rows) if down else min(rows)
    ys = {r + sg * k for r in rows for k in range(5)} | {edge + sg * k for k in range(5, 13)}
    for y in [round(k * G, 4) for k in sorted(ys)]:
        feet = _beside(d, net, y, _feet(sc, net, y, sg, face, pool), find, serves)
        for row in _runs(sc, net, y, feet, pool, find, one_group):
            run = row
            while len(run) > 1:
                gain = len({find(f[1][1]) for f in run}) - 1
                score = gain * (SMALL if len(d.parts) <= FEW else WORTH) - _length(run)
                score -= _alike(d, net, y, run[0][0], run[-1][0])
                if (gain and score > 0 and (best is None or score > best[0] + 1e-6)
                        and one_group([f[1][1] for f in run])):  # fmt: skip
                    spot = _spot(sc, net, y, run, face, pool)
                    if spot is not None:
                        best = (score, y, list(run), spot)
                # a far end that costs more than it is worth may stay out
                run = run[1:] if run[1][0] - run[0][0] >= run[-1][0] - run[-2][0] else run[:-1]
    if best is None:
        return False
    _score, y, run, spot = best
    gone = [f[1] for f in run]
    d.powers = [g for g in d.powers if g not in gone]
    run = _straight_pins(d, sc, net, y, run, find)
    for _x, _g, path in run:
        d.wire(net, *path)
    d.wire(net, *[(f[0], y) for f in run])
    if spot[0] not in [f[0] for f in run]:  # the bar it hung from is gone
        spot = _spot(sc, net, y, run, face, pool) or (run[0][0], y)
    d.powers.append((net, spot, face))
    return True


def _feet(sc, net, y, sg, face, pool):
    """``[(x, glyph, [lead points])]`` of the glyphs that can reach a rail at height ``y``. A
    glyph that lies on its side first steps away from its pin."""
    out = []
    for g in pool:
        (x0, y0), lying = g[1], g[2] % 360 != face
        far = sg * (y - y0)
        if far < -1e-6 or far > LEAD * G or (lying and far < 2 * G):
            continue
        step = {90: 1, 270: -1}.get(g[2] % 360, 0) * (1 if sc.d.is_ground(net) else -1)
        for k in range(5 if lying else 1):
            x = round(x0 + step * k * G, 4)
            path = [(x0, y0), (x, y0), (x, y)]
            if all(sc.free(net, a, b, pool, (g[1],)) for a, b in itertools.pairwise(path)):
                out.append((x, g, path))
                break
    return sorted(out, key=lambda f: (f[0], abs(f[1][1][1] - y)))


def _beside(d, net, y, feet, find, serves):
    """Without the ones far below or above, where the symbol of an amplifier with a capacitor
    lying at its supply pin (#1217) is among them: the symbol stands high there."""
    high = {find(q.at) for r in getattr(serves, "at_pin", ()) for q in d.pins(r) if q.net == net}
    if not any(find(f[1][1]) in high for f in feet):
        return feet
    return [f for f in feet if abs(f[1][1][1] - y) <= SIDE * G]


def _runs(sc, net, y, feet, pool, find, one_group):
    """The feet in groups that one straight wire can join, and may: see :mod:`.own_ground`."""
    runs = [[]]
    for f in feet:
        if runs[-1]:
            last = runs[-1][-1]
            if f[0] == last[0]:
                continue
            roots, ends = {find(last[1][1]), find(f[1][1])}, (f[1][1], last[1][1])

            def mine(p, roots=roots):
                return find(p) in roots

            if not sc.free(net, (last[0], y), (f[0], y), pool, ends, mine):
                runs.append([])
            elif not one_group([k[1][1] for k in (*runs[-1], f)]):
                near = list(runs[-1])  # those before it that do belong to it
                while near and not one_group([k[1][1] for k in (*near, f)]):
                    near.pop(0)
                runs.append(near)
        runs[-1].append(f)
    return runs


def _length(run):
    """Wire of a rail and its leads, in grid units."""
    leads = sum(
        abs(p[0] - q[0]) + abs(p[1] - q[1]) for f in run for p, q in itertools.pairwise(f[2])
    )
    return (run[-1][0] - run[0][0] + leads) / G


def _alike(d, net, y, x0, x1):
    """What a level bar at this height would be mistaken for: the going-on of another net's wire
    on the same line, or the partner of a bar of the other polarity right beside it."""
    out = 0
    for n, a, b in d.wires:
        if n == net or a[1] != b[1]:
            continue
        lo, hi = sorted((a[0], b[0]))
        if abs(a[1] - y) < 0.1 and max(lo - x1, x0 - hi) < 20 * G:
            g0, g1 = (x1, lo) if lo > x1 else (hi, x0)  # nothing drawn between the two ends?
            between = (
                [(p, q) for m, p, q in d.wires if m not in (n, net)]
                + [s for _m, pts, *_ in d.buses for s in itertools.pairwise(pts)]
                + [(b[:2], b[2:]) for b in (d.body(r) for r in d.parts)]
            )
            if not any(
                min(p[1], q[1]) <= y <= max(p[1], q[1])
                and min(p[0], q[0]) < g1
                and max(p[0], q[0]) > g0
                and p[1] != q[1]
                for p, q in between
            ):
                out = max(out, 15)
        elif (
            abs(a[1] - y) < 4.5 * G
            and min(hi, x1) - max(lo, x0) > 10 * G
            and d.is_ground(n) != d.is_ground(net)
            and any(g[0] == n for g in d.powers)
        ):
            out = max(out, 10)
    return out


def _straight_pins(d, sc, net, y, run, find):
    """Two or three pins of one part that shared a short bar drop to the rail one by one,
    without the bar, where the rail can be as long as the bar was."""
    out, joined = [], {find(f[1][1]) for f in run}
    for x, g, path in run:
        root = find(g[1])
        pins = [q for q in sc.pins if q[1] == net and find(q[0]) == root]
        bar = [w for w in d.wires if w[0] == net and find(w[1]) == root]
        if (
            2 <= len(pins) <= 3
            and len({(q[2], q[3], q[0][1]) for q in pins}) == 1
            and pins[0][3][0] == 0
            and bar
        ):
            rest = [w for w in d.wires if w not in bar]
            keep, d.wires = d.wires, rest
            ends = [(f([x, *[q[0][0] for q in pins]]), y) for f in (min, max)]
            if sc.free(net, *ends, [g], (), lambda p: find(p) in joined) and all(
                sc.free(net, q[0], (q[0][0], y), [g], (q[0],)) for q in pins
            ):
                out += [(q[0][0], g, [q[0], (q[0][0], y)]) for q in pins]
                continue
            d.wires = keep
        out.append((x, g, path))
    return sorted(out, key=lambda f: f[0])


def _reaches_chip(sc, net, at):
    """Is the point wired to a sideways output pin of a chip (the part of an output rail that
    carries the current)?"""
    seen, todo = {at}, [at]
    ws = [(a, b) for n, a, b in sc.d.wires if n == net]
    while todo:
        p = todo.pop()
        for a, b in ws:
            if _touch(p, p, a, b):
                for q in {a, b, *[v for w in ws for v in w if _touch(v, v, a, b)]} - seen:
                    seen.add(q)
                    todo.append(q)
    return any(
        q[1] == net and q[0] in seen and sc.d.kinds.get(q[2]) in CHIPS and q[3] == (1, 0)
        for q in sc.pins
    )


def _spot(sc, net, y, run, face, pool):
    """Where the rail's one glyph sits: ground near the middle, a supply at its left end (where
    the eye enters)."""
    xs = [f[0] for f in run]
    mid = (xs[0] + xs[-1]) / 2
    moving = [f[1] for f in run]
    old = sc.d.wires
    sc.d.wires = old + [(net, f[2][-2], f[2][-1]) for f in run if f[2][-2] != f[2][-1]]
    try:
        chips = {
            q[0][0]
            for q in sc.pins
            if q[1] == net and q[3][0] == 0 and sc.d.kinds.get(q[2]) in CHIPS | TRANSISTORS
        }
        fed = {
            f[0] for f in run if not sc.d.is_ground(net) and _reaches_chip(sc, net, f[1][1])
        }  # on the line the chip itself feeds
        for x in sorted(
            xs,
            key=lambda v: (
                (min([99, *[abs(v - c) for c in chips]]) > 2.6, abs(v - mid))
                if sc.d.is_ground(net)
                else (v not in fed, v)
            ),
        ):
            if sc.glyph_ok((net, (x, y), face), moving):
                return (x, y)
    finally:
        sc.d.wires = old
    return None
