"""Supply and ground glyphs of one functional group become one drawn, straight rail where that costs the reader nothing.

    rails(d, spec)            edits d.wires / d.powers in place

Criterion (owner rule O2, our reading). A glyph joins a rail only when all of this holds:
  * its lead runs in one straight vertical line from where the glyph sat to the rail (a glyph on a sideways pin may first
    step out by up to 4 grid units), and the rail itself is one straight horizontal line;
  * neither touches another net's wire, a part, a pin, a text or a glyph: a rail never adds a crossing;
  * the wire it adds is shorter than `WORTH` grid units per glyph it replaces (a rail round half the sheet is worse than
    two glyphs);
  * every part it joins is in one group (`subsystem` of the spec; a sheet with one subsystem is one group).
What cannot join keeps its own glyph beside its pin.
"""
from __future__ import annotations

import itertools
from collections import Counter, defaultdict

from kit import G, is_ground_net

WORTH, SMALL = 50, 80 # grid units of new wire that one glyph less is worth; the same on a small sheet (O2 is about those)
FEW = 15              # parts on a small sheet
PAIR = 30             # longest wire, grid units, that joins two glyphs which no level rail can join
FEWEST = 3            # glyphs of one supply up to which glyphs alone are the better style
LEAD = 46             # longest lead, grid units


def _box_hit(a, b, bx, pad=0.0):
    return (max(min(a[0], b[0]), bx[0] - pad) < min(max(a[0], b[0]), bx[2] + pad) - 1e-6 or
            a[0] == b[0] and bx[0] - pad + 1e-6 < a[0] < bx[2] + pad - 1e-6) and \
           (max(min(a[1], b[1]), bx[1] - pad) < min(max(a[1], b[1]), bx[3] + pad) - 1e-6 or
            a[1] == b[1] and bx[1] - pad + 1e-6 < a[1] < bx[3] + pad - 1e-6)


def _touch(a, b, c, e):
    """Do two axis-parallel segments share a point?"""
    return max(min(a[0], b[0]), min(c[0], e[0])) <= min(max(a[0], b[0]), max(c[0], e[0])) + 1e-6 and \
        max(min(a[1], b[1]), min(c[1], e[1])) <= min(max(a[1], b[1]), max(c[1], e[1])) + 1e-6


class Scene:
    """What is on the sheet besides the glyphs that may move."""

    def __init__(self, d, flagged=False):
        self.d = d
        self.bodies = {r: d.body(r) for r in d.parts}
        self.pins = [(q.at, q.net, q.ref, q.out) for r in d.parts for q in d.pins(r)]
        self.stubs = []                                              # drawn pin lines: tip to body
        for at, net, r, _o in self.pins:
            bx = self.bodies[r]
            self.stubs.append((at, (min(max(at[0], bx[0]), bx[2]), min(max(at[1], bx[1]), bx[3])), net))
        for q in (q for r in d.parts for q in d.pins(r)):             # the cross of an open pin stands one step out, clear of a long number
            if q.net is None and len(q.num) > 1 and q.type != "no_connect" and not flagged:
                self.stubs.append(((q.at[0] + q.out[0] * 1.5 * G, q.at[1] + q.out[1] * 1.5 * G), q.at, None))
        self.texts = [d.text_box(s, x, y, j) for r in d.parts for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r))]
        self.texts += [d.label_box(n, at, s) for n, at, s in d.labels] + [d.note_box(t, at) for t, at in d.notes]

    def free(self, net, a, b, moving=(), touch=(), mine=None):
        """May a new wire of `net` run from a to b? `moving` glyphs are ignored; `touch`: points where it may meet its own net;
        `mine(point)`: that point is on copper this wire joins anyway."""
        if a == b:
            return True
        if any(_box_hit(a, b, bx, .1) for bx in self.bodies.values()) or any(_box_hit(a, b, bx, .2) for bx in self.texts):
            return False
        for c, e, n in self.stubs:
            if _touch(a, b, c, e) and not (n == net and (c in (a, b) or c in touch or mine and _touch(c, c, a, b) and mine(c))):
                return False
        for n, c, e in self.d.wires:
            if _touch(a, b, c, e):
                if n != net:
                    return False
                if (a[0] == b[0]) != (c[0] == e[0]) and not any(p in (a, b, *touch) for p in (c, e)) and \
                        not any(_touch(p, p, c, e) for p in (a, b)) and \
                        not (mine and any(_touch(p, p, a, b) and mine(p) for p in (c, e))):
                    return False
        if any(_touch(a, b, p, q) for _m, pts, *_ in self.d.buses for p, q in zip(pts, pts[1:])):
            return False
        return not any(_box_hit(a, b, bx, .4) for g in self.d.powers if g not in moving for bx in self.d.glyph_boxes(*g))

    def clear(self, bx, pad=0.0):
        """Is this rectangle empty: no part, text, wire, pin, glyph or bus in it? (`d` may have grown since: read it again.)"""
        d = self.d
        x0, y0, x1, y1 = bx[0] - pad, bx[1] - pad, bx[2] + pad, bx[3] + pad
        over = lambda o: x0 < o[2] and o[0] < x1 and y0 < o[3] and o[1] < y1
        lines = [(a, b) for _n, a, b in d.wires] + [(a, b) for a, b, _n in self.stubs] + \
            [q for _m, pts, *_ in d.buses for q in zip(pts, pts[1:])] + [(p, (p[0] + v[0], p[1] + v[1])) for p, v in d.bus_entries]
        flat = lambda a, b: (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]) + 1e-6, max(a[1], b[1]) + 1e-6)
        return not (any(over(o) for o in self.bodies.values()) or any(over(o) for o in self.texts) or
                    any(over(flat(a, b)) for a, b in lines) or any(over(d.note_box(*n)) for n in d.notes) or
                    any(over(o) for g in d.powers for o in d.glyph_boxes(*g)))

    def glyph_ok(self, g, moving=()):
        """Room for glyph `g`: nothing under it, and daylight to other nets' wires."""
        d = self.d
        bs = d.glyph_boxes(*g)
        over = lambda x, y: x[0] < y[2] - .1 and y[0] < x[2] - .1 and x[1] < y[3] - .1 and y[1] < x[3] - .1
        for bx in bs:
            if any(over(bx, o) for o in [*self.bodies.values(), *self.texts]):
                return False
            if any(over(bx, o) for h in d.powers if h not in moving and h != g for o in d.glyph_boxes(*h)):
                return False
        x0, y0, x1, y1 = bs[0]
        for n, a, b in d.wires:
            if n != g[0] and _box_hit(a, b, (x0 - .9, y0 - .9, x1 + .9, y1 + .9)):
                return False
            if n == g[0] and any(_box_hit(a, b, (bx[0] + .4, bx[1] + .4, bx[2] - .4, bx[3] - .4)) for bx in bs):
                return False
        return all(not _box_hit(c, e, bx) for c, e, n in self.stubs for bx in bs)


def groups(spec):
    """{ref: group}: the spec's subsystem, or one group when it names fewer than two."""
    g = {str(p["ref"]): str(p.get("subsystem") or "") for p in spec["parts"]}
    return g if len(set(g.values())) > 1 else dict.fromkeys(g, "")


def _owners(d, group):
    """{glyph: group of the parts wired to it}, by following the drawn wire."""
    par = {}

    def find(a):
        while par.setdefault(a, a) != a:
            a = par[a]
        return a
    pts = {q.at: r for r in d.parts for q in d.pins(r)}
    for n, a, b in d.wires:
        par[find(a)] = find(b)
        for p in [*pts, *[g[1] for g in d.powers], *[w[1] for w in d.wires if w[0] == n], *[w[2] for w in d.wires if w[0] == n]]:
            if _touch(p, p, a, b):
                par[find(p)] = find(a)
    vote = defaultdict(Counter)
    for at, r in pts.items():
        vote[find(at)][group.get(r, "")] += 1
    return {g: (vote[find(g[1])].most_common(1)[0][0] if vote[find(g[1])] else "") for g in d.powers}, find


def rails(d, spec):
    group = groups(spec)
    for net in sorted({g[0] for g in d.powers}, key=lambda n: (not is_ground_net(n), n)):
        before = (list(d.wires), list(d.powers))
        for down in (True, False):
            for _ in range(12):
                own, find = _owners(d, group)
                done = False
                for grp in sorted({own[g] for g in own if g[0] == net}):
                    done |= _one_rail(d, net, down, [g for g in d.powers if own.get(g) == grp and g[0] == net and g[1] not in d.local], find)
                if not done:
                    break
        if not is_ground_net(net) and _two_styles(d, net, group, before):
            d.wires, d.powers = before
    while _join_two(d, group):
        pass
    _drop_spare(d, group)


def _two_styles(d, net, group, before):
    """A supply drawn partly as a rail and partly as lone glyphs in one group, although a few glyphs would name every part of it.
    One net has one style: with `FEWEST` glyphs or fewer it is the glyphs, else the rail stays and the odd glyph with it."""
    old = [g for g in before[1] if g[0] == net]
    if not len([g for g in d.powers if g[0] == net]) < len(old) <= FEWEST:
        return False
    own, find = _owners(d, group)
    joined = Counter(find(g[1]) for g in old)
    for g in d.powers:
        for h in d.powers:
            if g[0] == h[0] == net and own[g] == own[h] and joined[find(g[1])] > 1 and joined[find(h[1])] == 1:
                return True
    return False


def _join_two(d, group):
    """Two glyphs of one net, one above the other (two inputs that share a source): one upright wire between their leads and
    one glyph less, when that wire is short and touches nothing."""
    own, find = _owners(d, group)
    sc, best = Scene(d), None
    for g, h in itertools.combinations(sorted(d.powers), 2):
        (xa, ya), (xb, yb) = g[1], h[1]
        if g[0] != h[0] or g[1] in d.local or h[1] in d.local or own[g] != own[h] or find(g[1]) == find(h[1]) or ya == yb:
            continue
        for x in sorted({xa, xb}):
            path = [(xa, ya), (x, ya), (x, yb), (xb, yb)]
            wire = (abs(xa - x) + abs(xb - x) + abs(ya - yb)) / G
            if wire > PAIR or best and wire >= best[0] or not all(sc.free(g[0], a, b, (g, h), (g[1], h[1])) for a, b in zip(path, path[1:])):
                continue
            old = d.wires
            d.wires = [*old, *[(g[0], a, b) for a, b in zip(path, path[1:]) if a != b]]
            stay = next((k for k in (g, h) if sc.glyph_ok(k, (g, h))), None)
            d.wires = old
            if stay:
                best = (wire, path, stay, h if stay is g else g)
    if best:
        net, end, x = best[2][0], best[3][1], best[1][1][0]
        if not any(q[0] == end for q in sc.pins):                    # the lead of the glyph that goes ends at the new wire
            d.wires = [(n, *((x, p[1]) if n == net and p == end and a[1] == b[1] and min(a[0], b[0]) <= x <= max(a[0], b[0]) else p
                             for p in (a, b))) for n, a, b in d.wires]
            d.wires = [w for w in d.wires if w[1] != w[2]]
        d.wire(net, *[p for p in best[1][1:3]])
        for p in (best[1][0], best[1][3]):
            if p != end and p[0] != x:
                d.wire(net, p, (x, p[1]))
        d.powers.remove(best[3])
    return bool(best)


def _drop_spare(d, group):
    """Two glyphs of one net on one wired piece: the later one goes."""
    _own, find = _owners(d, group)
    seen, keep = set(), []
    for g in sorted(d.powers, key=lambda g: (g[0], g[2] % 360 != 0, g[1])):
        k = (g[0], find(g[1]))
        if k in seen:
            continue
        seen.add(k)
        keep.append(g)
    d.powers = [g for g in d.powers if g in keep]


def _one_rail(d, net, down, pool, find):
    """Best single rail over these glyphs; True when it was drawn."""
    gnd = is_ground_net(net)
    face = 0 if gnd == down else 180                                 # rotation of a glyph that hangs off this rail
    sg = 1 if down else -1
    pool = [g for g in pool if g[2] % 360 in (face, 90, 270)]
    if len(pool) < 2 or not any(g[2] % 360 == face for g in pool):
        return False
    sc = Scene(d)
    rows = sorted({round(g[1][1] / G) for g in pool if g[2] % 360 == face})
    ys = {r + sg * k for r in rows for k in (0, 1, 2, 3, 4)}
    edge = max(rows) if down else min(rows)
    ys |= {edge + sg * k for k in range(5, 13)}
    best = None
    for yk in sorted(ys):
        y = round(yk * G, 4)
        feet = []                                                    # (x, glyph, [lead points])
        for g in pool:
            (x0, y0), side = g[1], g[2] % 360 != face
            if sg * (y - y0) < -1e-6 or sg * (y - y0) > LEAD * G or side and abs(y - y0) < 2 * G:
                continue
            out = {90: 1, 270: -1}.get(g[2] % 360, 0) * (1 if gnd else -1)
            for k in range(5 if side else 1):
                x = round(x0 + out * k * G, 4)
                path = [(x0, y0), (x, y0), (x, y)]
                if all(sc.free(net, a, b, pool, (g[1],)) for a, b in zip(path, path[1:])):
                    feet.append((x, g, path))
                    break
        feet.sort(key=lambda f: (f[0], abs(f[1][1][1] - y)))
        run, runs = [], []
        for f in feet:
            roots = {find(run[-1][1][1]), find(f[1][1])} if run else set()
            mine = lambda p, roots=roots: find(p) in roots
            if run and (f[0] == run[-1][0] or not sc.free(net, (run[-1][0], y), (f[0], y), pool, (f[1][1], run[-1][1][1]), mine)):
                if f[0] == run[-1][0]:
                    continue
                runs.append(run)
                run = []
            run.append(f)
        for row in [*runs, run]:
            run = row
            while len(run) > 1:
                pieces = len({find(f[1][1]) for f in run})
                gain = pieces - 1
                wire = (run[-1][0] - run[0][0] + sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for f in run for p, q in zip(f[2], f[2][1:]))) / G
                score = gain * (SMALL if len(d.parts) <= FEW else WORTH) - wire
                score -= _alike(d, net, y, run[0][0], run[-1][0])
                if gain and score > 0 and (best is None or score > best[0] + 1e-6):
                    spot = _spot(sc, net, y, run, face, pool)
                    if spot is not None:
                        best = (score, y, list(run), spot)
                # a far end that costs more than it is worth may stay out
                ends = [(run[1][0] - run[0][0], 0), (run[-1][0] - run[-2][0], -1)]
                run = run[1:] if max(ends)[1] == 0 else run[:-1]
    if best is None:
        return False
    _sc, y, run, spot = best
    gone = [f[1] for f in run]
    d.powers = [g for g in d.powers if g not in gone]
    run = _straight_pins(d, sc, net, y, run, find)
    for _x, _g, path in run:
        d.wire(net, *path)
    d.wire(net, *[(f[0], y) for f in run])
    if spot[0] not in [f[0] for f in run]:                           # the bar it hung from is gone
        spot = _spot(sc, net, y, run, face, pool) or (run[0][0], y)
    d.powers.append((net, spot, face))
    return True


def _alike(d, net, y, x0, x1):
    """What a level bar at this height would be mistaken for: the going-on of another net's wire on the same line, or the partner of
    a bar of the other polarity right beside it."""
    out = 0
    for n, a, b in d.wires:
        if n == net or a[1] != b[1]:
            continue
        lo, hi = sorted((a[0], b[0]))
        if abs(a[1] - y) < .1 and max(lo - x1, x0 - hi) < 20 * G:
            g0, g1 = (x1, lo) if lo > x1 else (hi, x0)                # nothing drawn between the two ends?
            between = [(p, q) for m, p, q in d.wires if m not in (n, net)] + [s for _m, pts, *_ in d.buses for s in zip(pts, pts[1:])] + \
                [(b[:2], b[2:]) for b in (d.body(r) for r in d.parts)]
            if not any(min(p[1], q[1]) <= y <= max(p[1], q[1]) and min(p[0], q[0]) < g1 and max(p[0], q[0]) > g0 and p[1] != q[1] for p, q in between):
                out = max(out, 15)
        elif abs(a[1] - y) < 4.5 * G and min(hi, x1) - max(lo, x0) > 10 * G and is_ground_net(n) != is_ground_net(net) and any(g[0] == n for g in d.powers):
            out = max(out, 10)
    return out


def _straight_pins(d, sc, net, y, run, find):
    """Two or three pins of one part that shared a short bar drop to the rail one by one, without the bar."""
    out = []
    for x, g, path in run:
        root = find(g[1])
        pins = [q for q in sc.pins if q[1] == net and find(q[0]) == root]
        bar = [w for w in d.wires if w[0] == net and find(w[1]) == root]
        if 2 <= len(pins) <= 3 and len({(q[2], q[3], q[0][1]) for q in pins}) == 1 and pins[0][3][0] == 0 and bar:
            rest = [w for w in d.wires if w not in bar]
            keep, d.wires = d.wires, rest
            if all(sc.free(net, q[0], (q[0][0], y), [g], (q[0],)) for q in pins):
                out += [(q[0][0], g, [q[0], (q[0][0], y)]) for q in pins]
                continue
            d.wires = keep
        out.append((x, g, path))
    return sorted(out, key=lambda f: f[0])


def _reaches_chip(sc, net, at):
    """Is the point wired to a sideways output pin of a chip (the part of an output rail that carries the current)?"""
    seen, todo = {at}, [at]
    ws = [(a, b) for n, a, b in sc.d.wires if n == net]
    while todo:
        p = todo.pop()
        for a, b in ws:
            if _touch(p, p, a, b):
                for q in {a, b, *[v for w in ws for v in w if _touch(v, v, a, b)]} - seen:
                    seen.add(q)
                    todo.append(q)
    return any(q[1] == net and q[0] in seen and q[2][0] in "UI" and q[3] == (1, 0) for q in sc.pins)


def _spot(sc, net, y, run, face, pool):
    """Where the rail's one glyph sits: ground near the middle, a supply at its left end (where the eye enters)."""
    xs = [f[0] for f in run]
    mid = (xs[0] + xs[-1]) / 2
    moving = [f[1] for f in run]
    old = sc.d.wires
    sc.d.wires = old + [(net, f[2][-2], f[2][-1]) for f in run if f[2][-2] != f[2][-1]]
    try:
        chips = {q[0][0] for q in sc.pins if q[1] == net and q[3][0] == 0 and q[2][0] in "UIQ"} | {q[0][0] for q in sc.pins if q[1] == net and q[3][1] and q[2][0] == "Q"}
        fed = {f[0] for f in run if not is_ground_net(net) and _reaches_chip(sc, net, f[1][1])}      # on the line the chip itself feeds
        for x in sorted(xs, key=lambda v: (min([99, *[abs(v - c) for c in chips]]) > 2.6, abs(v - mid)) if is_ground_net(net) else (v not in fed, v)):
            if sc.glyph_ok((net, (x, y), face), moving):
                return (x, y)
    finally:
        sc.d.wires = old
    return None
