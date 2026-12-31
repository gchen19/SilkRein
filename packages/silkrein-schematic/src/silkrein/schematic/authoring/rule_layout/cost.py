"""The price of an arrangement. The search takes the cheapest."""

from __future__ import annotations

import itertools
import math
import re
from collections import defaultdict

import numpy as np

from .channels import unlike
from .elements import CLR, RAIL_H
from .facing import back_price, turned_back
from .flow import backwards, power_flow
from .grid import text_width
from .ladder import irregular
from .net_use import is_auto_name
from .oscillator_figure import twisted
from .pairs import lopsided
from .pin_parts import remote
from .shapes import askew, uneven
from .split_nets import HALF, real
from .values import PLUGS, _padkey, value_num

EPS = 1e-6
BEHIND = 3  # grid steps that a wire up the open back of a header stands further off
LEVEL = 4  # grid steps that a capacitor may stand higher or lower than the supply pin of its chip
ONE_ROW = 50  # crossings that two wires on one row cost: it would be a short
COST = {
    "cross": 16.0,
    "lead": 14.0,
    "under": 26.0,
    "spine": 14.0,
    "label": 30.0,
    "local": 48.0,
    "made_up": 400.0,  # by a name that nobody gave: such a signal stays a wire (O7)
    "passing": 70.0,  # the same on the way to a sheet without such names (:func:`.search.improve`)
    "wig": 3.0,
    "bend": 5.0,
    "vert": 0.35,
    "width": 0.4,
    "height": 0.3,
    "back": 14.0,
    "stretch": 0.5,
    "pose": 4.0,
    "mir": 10.0,
    "upended": 40.0,
    "flow": 5.0,
    "fb": 6.0,
    "outward": 24.0,  # the name of an output anywhere but behind the part that gives it (#1217)
    "gnd": 9.0,
    "sup": 7.0,
    "twin": 0.6,
    "hlen": 0.12,
    "mix": 15.0,
    "stack": 14.0,
    "twist": 24.0,
    "serve": 14.0,
    "next door": 6.0,  # a capacitor nearer to another chip than to its own (O4)
    "edge": 14.0,
    "level": 40.0,  # a power connector over or under a part it feeds or is fed by, not beside it
    "backwards": 64.0,  # a power connector that faces away from what it feeds or is fed by (O14)
}


def track_spread(sv, s, c):
    """([x of each track of channel c], width): 2 apart, and beside a bus room for the names
    on the wires that join it."""
    xs, x, post = [], 0.0, 0.0
    for k, n in enumerate(s.tracks.get(c, ())):
        pre = 0.0
        if n in sv.m.buses:
            w = max(text_width(q) for q in sv.m.buses[n]) + 3
            lt, rt = (
                any(s.els[i].tap.get((n, dy, q)) for i, dy in side)
                for side, q in zip(s.chan[c][n], "RL", strict=True)
            )
            pre, nxt = w if lt else 0.0, w if rt else 0.0
        else:
            nxt = 0.0
        x = math.ceil(x + max(pre, post) + (2 if k else 0))
        xs.append(x)
        post = nxt
    return xs, math.ceil(x + post)


def _ribbon(sv, pl, k):
    """D0 D1 D2 stand in that order and evenly spaced."""
    out, rows = 0.0, pl._rows(k)
    by = defaultdict(list)
    for (_p, n), y in zip(pl.side[k], rows, strict=False):
        if n and (q := re.fullmatch(r"(.*?)(\d+)(\D*)", n)) and sv.m.c(n) == "S":
            by[q[1], q[3]].append((int(q[2]), y))
    for v in by.values():
        if len(v) > 2:
            out += 12 * sum(
                1 for a, b in itertools.combinations(v, 2) if (a[0] > b[0]) != (a[1] > b[1])
            )
            ys = sorted(y for _i, y in v)
            step = [b - a for a, b in itertools.pairwise(ys)]
            out += 0.5 * (max(step) - min(step)) + 3 * (max(step) != min(step))
    return out


def _pin_order(sv, pl):
    """What the pin order of a box costs, term by term; the same in every arrangement."""
    known = sv.__dict__.setdefault("_pin_orders", {})
    if id(pl) not in known:
        out = []
        for k in "LR" if pl else ():
            v = [int(p) for p, _n in pl.side[k] if p.isdigit()]
            out += [0.3 * sum(1 for a, b in itertools.pairwise(v) if a > b), _ribbon(sv, pl, k)]
        known[id(pl)] = out, pl  # an id is only good while its owner lives
    return known[id(pl)][0]


def _craft(sv, s):
    """Small preferences between drawings of equal length: big current in a straight line,
    small bypass part nearest."""
    m, out = sv.m, 0.0
    if sv.power:
        rows = defaultdict(lambda: ([], []))
        for i, e in enumerate(s.els):
            nd = m.nodes.get(s.key[i][0])
            for n, _s, _dx, dy in e.ports:
                if n in sv.power and nd and (nd.kind == "D" or nd.name in sv.power[n]):
                    rows[n][nd.kind != "D"].append(s.y[i] + dy)
        out += sum(
            8 for dv, pt in rows.values() for r in pt if dv and min(abs(r - q) for q in dv) > 1e-6
        )
    tops = defaultdict(set)  # parts hung from one rail start near one height
    for i, _e in enumerate(s.els):
        nd = m.nodes.get(s.key[i][0])
        if (
            nd
            and nd.kind == "V"
            and s.key[i][1] == 0
            and m.c(nd.nets[0]) == "P"
            and sv.b.end(nd.nets[0]) != "port"
        ):
            tops[nd.nets[0]].add(s.y[i])
        elif nd and nd.kind == "D" and s.key[i][1] == 0:
            for _r, nets in m.stack.get(nd.ref, {}).values():
                if m.c(nets[-1]) == "P" and nets[-1] not in m.neg:
                    tops[nets[-1]].add(s.y[i])
    chips = [(s.at[r], r) for r in m.dev if r in s.at and r not in m.conn]
    for v in sv.names:  # a capacitor on a drawn rail does not stand behind some other chip
        nd = m.nodes[v]
        if (
            nd.kind == "V" and sv.b.end(nd.nets[-1]) == "port"
        ):  # a pull-up stands beside the chip, over its wire
            out += 6 * any(
                s.at.get(r) == s.at[v] and not m.is_q(r) and r not in m.conn
                for r in m.drv[nd.nets[-1]] | m.use[nd.nets[-1]]
            )
        for j, r in (
            (s.at[r], r)
            for r in (m.lane_dev.get(nd.nets[0], ()) if nd.kind == "V" else ())
            if m.kind[r] in PLUGS and r in s.at
        ):
            face = next(
                (
                    o[0]
                    for _p, n, _t, _a, o in m.dev_pins(r, s.opt[r].get("mir"))[0]
                    if n == nd.nets[0] and o[0]
                ),
                0,
            )
            out += 22 * ((s.at[v] - j) * face < 0)  # nor behind the connector that feeds it
        if nd.kind == "V" and nd.nets[0] in m.lane and v not in m.byname:
            own = {r for r in m.lane_dev[nd.nets[0]] if r in s.at}
            if own:
                near = min((abs(s.at[r] - s.at[v]), s.at[r]) for r in own)[1]
                lo, hi = sorted((near, s.at[v]))
                out += 12 * sum(1 for j, r in chips if r not in own and lo <= j <= hi)
    banks = {
        s.opt[r].get("bank") for r, _n in m.topbank if r in s.at
    }  # all chips wear their capacitors alike
    out += 6 * (None in banks and len(banks) > 1) + 1 * ({"L", "R"} <= banks)
    like = defaultdict(list)  # R1 R2 R3 into one node: top to bottom
    for r in sv.names:
        if m.nodes[r].kind == "S":
            for n in m.nodes[r].nets:
                like[n, s.at[r], m.kind[r], m.d.parts[r].value].append(
                    (_padkey(r), s.y[s.key.index((r, 0))])
                )
    out += 1.5 * sum(
        1 for v in like.values() for a, b in itertools.combinations(sorted(v), 2) if a[1] > b[1]
    )
    for v in tops.values():  # near enough for one drawn bar (`draw_rails` lifts 14 rows)
        h = max(v) - min(v)
        out += 0.1 * h + min(7, 0.8 * max(0, h - 14))
    for r in sv.names:
        for more in _pin_order(sv, s.opt[r].get("plan")):
            out += more
    for n in sorted(m.lane):
        vs = [
            v
            for v in sv.names
            if m.nodes[v].kind == "V"
            and m.nodes[v].nets[0] == n
            and v not in m.byname
            and len(m.nodes[v].refs) == 1
            and m.kind[m.nodes[v].refs[0]] == "C"
        ]
        dev = [s.at[r] for r in m.lane_dev[n] if r in s.at and r not in m.conn]
        if dev:
            c = sum(dev) / len(dev)
            lamps = [
                s.at[v]
                for v in sv.names
                if m.nodes[v].kind == "V"
                and n in m.nodes[v].nets
                and any(m.kind[r] == "LED" for r in m.nodes[v].refs)
            ]
            out += 3 * sum(
                1 for v in vs for j in lamps if min(c, s.at[v]) < j < max(c, s.at[v])
            )  # the capacitor first, then the lamp
            for a, b in itertools.combinations(vs, 2):
                va, vb = (value_num(m.d.parts[v].value) for v in (a, b))
                if va != vb and (abs(s.at[a] - c) < abs(s.at[b] - c)) != (va < vb):
                    out += 2.5
                out += 0.05 * (va == vb and (s.at[a] < s.at[b]) != (_padkey(a) < _padkey(b)))
    return out


def _shape(sv, s):
    """Length of the horizontal runs, blocks of one kind at one height, and functional
    groups that do not mix."""
    m, out = sv.m, 0.0
    span = defaultdict(list)
    for i, e in enumerate(s.els):
        for n, _sd, dx, _dy in e.ports:
            span[n].append(s.x[s.layer_of[i]] + dx)
    out += COST["hlen"] * sum(max(v) - min(v) for v in span.values())
    out += sum(w * abs(s.x[s.at[a]] - s.x[s.at[b]] - _to_pins(m, s, a, b)) for a, b, w in sv.serve)
    out += 8 * sum(
        1 for a, b, _w in sv.serve if b in sv.upright and s.at[a] == s.at[b]
    )  # load parts stand beside the crystal
    ends = {}
    for i, k in enumerate(s.key):  # two strings one over the other read as one string
        if k[0] in m.nodes and m.nodes[k[0]].kind == "V":
            a, b = ends.get(k[0], (s.y[i], s.y[i]))
            e = s.els[i]
            ends[k[0]] = (
                min(a, s.y[i] - (0 if e.row else e.up)),
                max(b, s.y[i] + (0 if e.row else e.dn)),
            )
    for a, b in itertools.permutations(ends, 2):
        if (
            s.at[a] == s.at[b]
            and -1 < ends[b][0] - ends[a][1] < 5
            and sv.b.end(m.nodes[a].nets[-1]) == "port" == sv.b.end(m.nodes[b].nets[0])
        ):
            out += COST["stack"]
    for r in sv.upright:  # one load capacitor on each side of the crystal
        if r in s.at:
            side = [s.at[a] < s.at[r] for a, b, _w in sv.serve if b == r and s.at[a] != s.at[r]]
            out += 8 * (len(side) == 2 and side[0] == side[1])
    out += COST["spine"] * sum(
        max(0, sum(1 for c in s.tracks if b in s.tracks[c]) - 1) for b in m.buses
    )  # one straight bus
    reach = {}  # a signal that has to pass a whole chip or transistor it does not join
    for n in sv.names:
        for k in sv.node_nets(n):
            if m.c(k) == "S":
                lo, hi = reach.get(k, (s.at[n], s.at[n]))
                reach[k] = (min(lo, s.at[n]), max(hi, s.at[n]))
    for r in sv.names:
        if m.nodes[r].kind == "D" and r not in m.conn:
            mine = sv.node_nets(r)
            out += COST["under"] * sum(
                1 for k, (lo, hi) in reach.items() if lo < s.at[r] < hi and k not in mine
            )
    first = {}
    for i, k in enumerate(s.key):
        if k[0] in m.nodes and s.els[i].draw and not s.els[i].row:
            first.setdefault(k[0], s.y[i])
    out += sum(_beside_its_own(m, s, a, b, w, first) for a, b, w in sv.serve
               if a in m.byname and a in first and b in first)  # fmt: skip
    for pair in m.twins:
        for a, b in itertools.combinations([n for n in pair if n in first and n in s.at], 2):
            if s.at[a] != s.at[b]:
                out += (
                    COST["twin"]
                    * (3 if m.nodes[a].kind == "D" and m.is_q(a) else 1)
                    * min(12, abs(first[a] - first[b]))
                )
    out += lopsided(m, sv.facing, s.at, first) if sv.facing else 0
    out += uneven(m, m.pairs, s) + askew(m, s) + unlike(m, s) + irregular(m, s) + remote(m, s)
    if len(m.sections) > 1:
        box = {}
        for i, e in enumerate(s.els):
            g = m.section.get(s.key[i][0])
            if g and e.draw and not e.row:
                x, y = s.x[s.layer_of[i]], s.y[i]
                b = (x - e.xl, y - e.up, x + e.xr, y + e.dn)
                box.setdefault(g, []).append(b)
        hull = {
            g: (
                min(b[0] for b in v),
                min(b[1] for b in v),
                max(b[2] for b in v),
                max(b[3] for b in v),
            )
            for g, v in box.items()
        }
        for g, h in hull.items():
            if len(m.sections[g]) > 1:
                out += COST["mix"] * sum(
                    1
                    for k, v in box.items()
                    if k != g
                    for b in v
                    if b[0] < h[2] + 1 and h[0] < b[2] + 1 and b[1] < h[3] + 1 and h[1] < b[3] + 1
                )
    return out


def _rail_ends(sv, s):
    """What stands between each ground end and a rail under the sheet, and between each
    supply end and one over it."""
    lay, over = (
        defaultdict(list),
        0,
    )  # layer -> [(row, x0, x1, element)] horizontal wires that are really used
    for i, dy, dx, side in s.horiz:
        if dx is None or side:
            lay[s.layer_of[i]].append(
                (
                    s.y[i] + dy,
                    -99 if dx is None or "L" in side else dx,
                    99 if dx is None or "R" in side else dx,
                    i,
                )
            )
    face = defaultdict(set)  # layer -> rows on which a signal wire comes in from the next layer
    for i, dy, dx, side in s.horiz:
        if dx is not None and side:
            face[s.layer_of[i] + (1 if side == "R" else -1)].add(s.y[i] + dy)
    ends = defaultdict(list)  # "" = ground, or the supply net -> [blocked?] one entry per element
    for j, ly in enumerate(s.order):
        box = [
            (i, s.y[i] - e.up, s.y[i] + e.dn, x0, x1)
            for i in ly
            if (e := s.els[i]).draw and not e.row
            for x0, x1 in e.cols or [(-e.xl, e.xr)]
        ]
        over += sum(
            1
            for k, t, b, x0, x1 in box
            if s.els[k].cols
            for r, a, c, i in lay[j]
            if i != k and t + RAIL_H - 0.5 < r < b and a < x1 and x0 < c
        )  # a wire through the row of parts
        for i in ly:
            e = s.els[i]
            over += sum(
                0.07 for _x, y0 in e.gnd if e.up + e.dn < 20 and s.y[i] + y0 in face[j]
            )  # a ground bar there reads as that wire going on
            for n, pts, sg in ([("", e.gnd, 1)] if e.gnd else []) + [
                (n, [(x, y)], -1) for n, x, y in e.sup
            ]:
                hit = False
                for x, y0 in pts:
                    y = s.y[i] + y0
                    hit = (
                        hit
                        or any(sg * (r - y) > 0.1 and a < x < b for r, a, b, _i in lay[j])
                        or any(
                            k != i
                            and x0 - 0.4 < x < x1 + 0.4
                            and (t > y - 1 if sg > 0 else b < y + 1)
                            for k, t, b, x0, x1 in box
                        )
                    )
                ends[n].append(hit)
    return 60 * over + sum(
        COST["sup" if n else "gnd"] * sum(v) for n, v in ends.items() if len(v) > 1
    )


LOOP = 4  # O3: a wire across the feedback of an amplifier costs as much as this many others


def _channel(s, m, nets, apart=False):
    """One channel between two columns: ``(tracks from left to right, crossings, bends, upright
    length)``."""
    bends, vert, loops = 0.0, 0.0, m.loops
    info = {}  # net -> (rows on the left, rows on the right, top, bottom)
    for n, (lt, rt) in nets.items():
        lr, rr = sorted({s.y[i] + dy for i, dy in lt}), sorted({s.y[i] + dy for i, dy in rt})
        lo, hi = min(lr + rr), max(lr + rr)
        info[n] = (lr, rr, lo, hi)
        if lo != hi:
            bends += COST["wig"] / COST["bend"] * (2 if n in m.lane else 1)
            bends += sum(1 for e in (lo, hi) if e not in lr or e not in rr)
            vert += hi - lo
    wig = [n for n in info if info[n][2] != info[n][3]]
    cross = sum(
        (3 if k in m.buses else 1) * (LOOP if loops & {k, n} else 1)
        for n in info
        if info[n][2] == info[n][3]
        for k in wig
        if info[k][2] < info[n][2] < info[k][3]
    )
    if not wig:
        return (), cross, bends, vert
    if len(wig) > 5:
        more, tracks = _many_tracks(info, wig, loops, apart)
        return tracks, cross + more, bends, vert
    pc = {
        (a, b): _track_pair(info[a], info[b]) * (LOOP if loops & {a, b} else 1)
        for a in wig
        for b in wig
        if a != b
    }
    more, tracks = min(
        (sum(pc[q] for q in itertools.combinations(p, 2)), p)
        for p in itertools.permutations(sorted(wig))
    )
    return tracks, cross + more, bends, vert


def _many_tracks(info, wig, loops, apart=False):
    """``(crossings, order)`` of more tracks than all orders can be tried for. The price of each
    pair is that of :func:`_track_pair`, for all pairs at once. The order is a quick guess, which
    does for the search; a sheet to keep has its wires ``apart``."""
    n = len(wig)
    left, right = (
        np.array([(i, r) for i, k in enumerate(wig) for r in info[k][side]]).reshape(-1, 2)
        for side in (0, 1)
    )
    lo, hi = (np.array([info[k][j] for k in wig]) for j in (2, 3))

    def met(rows):
        """How often a wire at one of the rows runs into each track."""
        at = rows[:, 1:]
        k = ((lo < at) & (at < hi)) + 5 * ((at == lo) | (at == hi))
        out = np.zeros((n, n), dtype=int)
        np.add.at(out, rows[:, 0].astype(int), k)
        return out

    cost = met(right) + met(left).T
    a, b = np.nonzero(right[:, 1:] == left[:, 1])  # two wires on one row
    np.add.at(cost, (right[a, 0].astype(int), left[b, 0].astype(int)), ONE_ROW)
    if loops:
        mine = np.array([k in loops for k in wig])
        cost = np.where(mine[:, None] | mine, LOOP, 1) * cost
    np.fill_diagonal(cost, 0)
    lean = (cost.sum(1) - cost.sum(0)).tolist()
    order = sorted(range(n), key=lean.__getitem__)
    more = int(np.triu(cost[np.ix_(order, order)], 1).sum())
    if apart and more >= ONE_ROW:
        better = _apart(cost.tolist(), order)
        less = int(np.triu(cost[np.ix_(better, better)], 1).sum())
        if less < more:
            more, order = less, better
    return more, tuple(wig[i] for i in order)


def _apart(cost, order):
    """The order without two wires on one row, or with as few as there must be: the order by
    :func:`_many_tracks` does not look at that. From the left, the next track is the first one that
    shares no row with those after it; then each moves to where it costs least."""
    left, order = list(order), []
    while left:
        a = min(left, key=lambda a: sum(cost[a][b] // ONE_ROW for b in left if b != a))
        left.remove(a)
        order.append(a)
    moved = True
    while moved:
        moved = False
        for a in tuple(order):
            at, rest = order.index(a), [b for b in order if b != a]
            price = sum(cost[a][b] for b in rest)  # with the track left of all others
            prices = [price]
            for b in rest:
                price += cost[b][a] - cost[a][b]
                prices.append(price)
            best = min(range(len(prices)), key=lambda i: (prices[i], abs(i - at)))
            if prices[best] < prices[at]:
                order, moved = [*rest[:best], a, *rest[best:]], True
    return order


def _track_pair(a, b):
    """What it costs to have the track of net ``a`` left of the track of ``b``."""
    _la, ra, a0, a1 = a
    lb, _rb, b0, b1 = b
    k = sum(1 for r in ra if b0 < r < b1) + sum(1 for r in lb if a0 < r < a1)
    k += ONE_ROW * sum(1 for r in ra if r in lb)  # two wires on one row
    return k + 5 * (sum(1 for r in ra if r in (b0, b1)) + sum(1 for r in lb if r in (a0, a1)))


def _inside(s, loops):
    """Wires that cross a lead inside a column, and how far the leads are longer than need be."""
    leads, slack, cross = defaultdict(list), 0.0, 0
    for a, c, dx, da, dc, n, ms in s.links:
        leads[s.layer_of[a]].append((dx, s.y[a] + da, s.y[c] + dc, LOOP if n in loops else 1))
        least = ms if ms is not None else s.els[a].dn + s.els[c].up + CLR
        slack += max(0, s.y[c] - s.y[a] - least)
    for i, dy, dx, side in s.horiz:
        r = s.y[i] + dy
        cross += sum(
            w
            for x, y0, y1, w in leads[s.layer_of[i]]
            if y0 < r < y1 and (dx is None or ("L" in side and x < dx) or ("R" in side and x > dx))
        )
    return cross, slack


def _name_room(s, j):
    """How far column ``j`` has to be from the one before it, for the name of a header to clear
    what stands beside it there."""
    out = 0.0
    for a, b in itertools.product(s.order[j - 1], s.order[j]):
        one, two = s.els[a], s.els[b]
        ends = [(0, one.xr, -one.up, one.dn)], [(-two.xl, 0, -two.up, two.dn)]
        for (_x0, right, up0, dn0), (left, _x1, up1, dn1) in [
            *itertools.product([one.name] if one.name else [], [*ends[1], two.name or ends[1][0]]),
            *itertools.product(ends[0], [two.name] if two.name else []),
        ]:
            if s.y[a] + up0 < s.y[b] + dn1 and s.y[b] + up1 < s.y[a] + dn0:
                out = max(out, right - left + 1)
    return out


def set_columns(sv, s, behind=()):
    """The x of every column and the box of the drawing. ``behind``: each ``(column, side)`` where
    a wire runs up the open back of a header, which gets more room."""
    m = sv.m
    sec = m.section if len(m.sections) > 1 else {}
    held = [{sec.get(s.key[i][0]) for i in ly} - {None, ""} for ly in s.order]
    s.ext = [
        (max((s.els[i].xl for i in ly), default=0), max((s.els[i].xr for i in ly), default=0))
        for ly in s.order
    ]
    for j, side in behind:
        s.ext[j] = tuple(v + BEHIND * (k == side) for k, v in enumerate(s.ext[j]))
    x, heads = math.ceil(s.ext[0][0]), set(m.conn)
    s.x = [float(x)]
    for j in range(1, s.L):
        gap = 2.0
        if s.chan.get(j):
            gap = 1.0 + sv.wide + (2 + track_spread(sv, s, j)[1] if s.tracks.get(j) else 0)
        # room for the name of a split net
        names = [text_width(n[:-1]) for n in s.chan.get(j, ()) if n.endswith(HALF)]
        # and for the names of the wires between two headers, clear of the pin numbers
        names += [
            text_width(n) + 1 for n in s.chan.get(j, ()) if {r for r, _p in m.nodes_of[n]} <= heads
        ]
        gap += max(names, default=-2) + 2
        # an outline runs between two groups of parts
        gap += 4 if held[j - 1] and held[j] and held[j - 1] != held[j] else 0
        x = math.ceil(x + max(s.ext[j - 1][1] + gap + s.ext[j][0], _name_room(s, j)) - EPS)
        s.x.append(float(x))
    top = min(y - e.up for y, e in zip(s.y, s.els, strict=True))
    bot = max(y + e.dn for y, e in zip(s.y, s.els, strict=True))
    s.box = (0.0, top, s.x[-1] + s.ext[-1][1], bot)


def made_up(net):
    """Did nobody but KiCad name this net, or the net that this is one half of?"""
    return is_auto_name(real(net))


def name_price(m, net, part, lenient=False):
    """What it costs to join ``net`` by its name at one part, whoever proposes it: the search for a
    single part, or :mod:`.tangles` for a whole net. A ``lenient`` search only passes by a name that
    KiCad made up."""
    if made_up(net):
        return COST["passing" if lenient else "made_up"]
    return COST["label" if part in m.conn else "local"]


def _poses(sv, opt):
    """What the options of the nodes cost by themselves."""
    m, cost = sv.m, 0.0
    for n in sv.names:
        nd, o = m.nodes[n], opt[n]
        lying = o.get("pose", "S") == "S"
        if nd.kind == "S":
            cost += lying and o.get("cap", "A") != "A"
            if n not in m.fb and o["left"] != m.left[n]:
                cost += COST["back"] * (1 if m.pot[nd.nets[0]] != m.pot[nd.nets[1]] else 0.3)
            if not lying:
                free = n in m.fb or n in sv.upright
                cost += COST["pose"] * (9 if sv.loop(n) else 0 if free else 3)
            elif n in sv.upright:
                cost += COST["pose"] * 2
        elif nd.kind == "O":
            cost += COST["twist"] * twisted(m, nd.osc, o, opt.get(nd.osc.chip, {}))
        elif nd.kind == "D":
            # the wire runs straight into the first pin
            cost += sum(1.5 if m.c(k) == "P" else 0.2 for k in o.get("low", ()))
            if n not in sv.facing and o.get("mir") != m.mirror.get(n):
                cost += COST["mir"]
            if n in m.conn and "x" in (o.get("mir") or ""):  # its pin 1 stands at the bottom
                cost += COST["upended"]
            cost += sum(name_price(m, k, n, sv.lenient) for k in o.get("lab", ()))
    return cost


def _against_flow(sv, s, opt):
    """Hanging parts belong between what drives their net and what reads it; a loop part beside
    its device."""
    m, cost = sv.m, 0.0
    for n in sv.names:
        nd = m.nodes[n]
        if nd.kind == "V":
            for k in sorted({nd.nets[0], nd.nets[-1]}):
                if sv.b.end(k) != "port":
                    continue
                src = [s.at[r] for r in m.drv[k] if r in s.at]
                dst = [s.at[r] for r in m.use[k] if r in s.at]
                cost += COST["flow"] * bool(src and s.at[n] < min(src))
                cost += COST["flow"] * bool(dst and s.at[n] > max(dst))
            who = m.serves.get(n)
            if who in s.at and who not in m.conn:
                off, side = s.at[n] - s.at[who], _supply_side(m, who, nd.nets[0], opt[who])
                if n in m.byname:  # at the pin, not over the chip
                    cost += COST["serve"] * (off * side <= 0 if side else not off)
                else:
                    cost += COST["serve"] * (off * (side or -1) < 0)
        elif nd.kind == "S" and n in m.fb and opt[n].get("pose", "S") == "S":
            dev = m.fb[n][2]
            if dev in s.at:
                away = min(2, abs(s.at[n] - s.at[dev]))
                cost += COST["fb"] * away * (2 if sv.loop(n) else 1)
    return cost + COST["outward"] * len(inward(sv, s.at)) * sv.outward


def inward(sv, at):
    """The open ends of outputs that do not stand behind the part that gives the output."""
    m, out = sv.m, []
    for n in sv.names:
        nd = m.nodes[n]
        if nd.kind == "T" and nd.side == "R":
            src = [at[r] for r in m.drv[nd.net] if r in at]
            out += [n] if src and at[n] <= max(src) else []
    return out


def _supply_side(m, chip, net, opt):
    """On which side of a chip its bypass capacitor belongs, 1 for the right: behind the chip that
    makes the rail, else where the pins of the rail are. 0 when they are on both or on top."""
    if chip in m.drv[net]:
        return 1
    pins = m.dev_pins(chip, opt.get("mir"), opt.get("plan"))[0]
    ways = {o[0] for _p, n, _t, _at, o in pins if n == net}
    return ways.pop() if len(ways) == 1 else 0


def _beside_its_own(m, s, cap, chip, worth, first):
    """What it costs that a capacitor that takes its supply by symbol stands above or below the
    supply pins of its chip, beyond what a short rail makes good, and that it is nearer to those of
    another chip, one over or under it. ``first``: the height of each part."""
    net = m.nodes[cap].nets[0]
    x, y = s.x[s.at[cap]], first[cap] - s.els[s.key.index((cap, 0))].up + RAIL_H

    def away(u):
        """``(across, up or down)`` to the nearest pin of the chip on that supply."""
        opt = s.opt[u]
        pins = m.dev_pins(u, opt.get("mir"), opt.get("plan"))[0]
        return min(((abs(x - s.x[s.at[u]] - at[0]), abs(y - first[u] - at[1]))
                    for _p, n, _t, at, _o in pins if n == net), key=sum, default=None)  # fmt: skip

    own = away(chip)
    if own is None:
        return 0
    others = (away(u) for u in m.lane_dev[net] if u != chip and u in first and u not in m.conn)
    nearer = any(sum(o) < sum(own) for o in others if o)
    return worth * max(0, own[1] - LEVEL) + COST["next door"] * nearer


def _to_pins(m, s, cap, chip):
    """How far right of the middle line of its column a chip has the side at which a capacitor
    stands that takes its supply by symbol. 0 for every other pair of parts: a wire joins them."""
    if cap not in m.byname:
        return 0
    body = s.els[s.key.index((chip, 0))]
    side = _supply_side(m, chip, m.nodes[cap].nets[0], s.opt[chip])
    return (0, body.xr, -body.xl)[side]


def price(sv, s, opt):
    """Give the solution its tracks, its columns and its cost."""
    m = sv.m
    cross, bends, vert, s.tracks, s.clash = 0, 0.0, 0.0, {}, False
    for c, nets in s.chan.items():
        s.tracks[c], more, turns, tall = _channel(s, m, nets, sv.apart)
        s.clash |= more >= ONE_ROW
        cross, bends, vert = cross + more, bends + turns, vert + tall
    inner, slack = _inside(s, m.loops)
    set_columns(sv, s)
    s.cross = cross + inner
    _x0, top, wide, bot = s.box
    s.cost = (
        COST["cross"] * cross
        + COST["lead"] * inner
        + COST["bend"] * bends
        + COST["vert"] * (vert + COST["stretch"] * slack)
        + COST["width"] * wide
        + COST["height"] * (bot - top)
        + _poses(sv, opt)
        + path_cost(m, s, sv.b.pullup)
        + _craft(sv, s)
        + _rail_ends(sv, s)
        + _shape(sv, s)
        + _against_flow(sv, s, opt)
        + (turned_back(sv, s, opt) if sv.fronts else 0)
        + (back_price(sv, s, opt) if sv.backs else 0)
        + sum(w.price(m, s) for w in sv.wishes)
    )


def path_cost(m, s, pullup):
    """How far the power path is from one straight line: supply, chip, inductor, output."""
    out = 0.0

    def role(r, p):
        return m.reading.role(r, p)

    for r in m.conv:
        if r not in s.at:
            continue
        pins = m.dev_pins(r, s.opt[r].get("mir"), s.opt[r].get("plan"))[0]
        left = [(at[1], p, n) for p, n, _t, at, o in pins if o[0] < 0 and n]
        right = [(at[1], p, n) for p, n, _t, at, o in pins if o[0] > 0 and n]
        fed = [y for y, p, n in left if role(r, p) == "supply" and n in m.lane]
        coil = [
            y
            for y, _p, n in right
            if any(m.kind[q] == "L" for q, _k in m.nodes_of[n] if q in m.two)
        ]
        gives = coil or [y for y, _p, n in right if n in m.lane]
        if fed and r in m.strip:
            out += 3 * (min(fed) > min(y for y, *_ in left))
            out += 2 * bool(gives and min(fed) != min(gives))
        for q, a, b in m.S:  # an inductor from the switch pin to the output lies in the line
            if q in s.at and m.kind[q] in ("L", "FB", "F"):
                for x, y in ((a, b), (b, a)):
                    if (
                        s.opt[q].get("pose", "S") != "S"
                        and r in m.drv[x]
                        and any(n == x for _y, _p, n in right)
                        and y in m.lane
                        and not any(n == y and role(r, p) != "feedback" for _y, p, n in left)
                    ):
                        out += 16
                    elif (
                        r in m.drv[x] and any(n == x for _y, _p, n in right) and y in m.lane
                    ):  # what hangs on the output hangs from that line
                        line = s.y[s.key.index((q, 0))]
                        out += 4 * sum(
                            1
                            for v in s.at
                            if v in m.nodes
                            and m.nodes[v].kind == "V"
                            and m.nodes[v].nets[0] == y
                            and not (pullup(m.nodes[v]) and not s.opt[v].get("wired"))
                            and s.y[s.key.index((v, 0))] != line
                        )
    out += _supply_ends(m, s) + _catch_diodes(m, s)
    for n in s.at:  # a part on a drawn rail that takes the rail by name: two styles
        if n in m.nodes and pullup(m.nodes[n]) and not s.opt[n].get("wired"):
            out += 9
    return out


def _supply_ends(m, s):
    """The connector power comes in through stands before all else, the one it leaves through
    behind."""
    out = 0.0
    for r in m.conn:
        flow = r in s.at and power_flow(m, r)
        if not flow:
            continue
        way = -1 if flow == "input" else 1
        beyond = [n for n, at in s.at.items() if (at - s.at[r]) * way > 0]
        drawn = [n for n in beyond if n in m.nodes and m.nodes[n].kind != "T"]
        out += sum(COST["edge"] if n in m.dev and n not in m.conn else 3 for n in drawn)
        out += COST["level"] * sum(at == s.at[r] and n not in m.conn and _fed_by(m, r, n)
                                   for n, at in s.at.items())  # fmt: skip
        out += COST["backwards"] * backwards(m, r, s.opt[r].get("mir"))
    return out


def _fed_by(m, r, n):
    """Is part ``n`` on a net of connector ``r`` other than ground?"""
    refs = set(getattr(m.nodes[n], "refs", None) or [n]) if n in m.nodes else set()
    return any(m.c(k) != "G" and any(q in refs for q, _p in m.nodes_of[k])
               for _p, k, *_ in m.dev_pins(r)[0] if k)  # fmt: skip


def _catch_diodes(m, s):
    """The diode from a switch node to ground stands between the switch and the coil."""
    out = 0.0
    for v in s.at:
        nd = m.nodes.get(v)
        if not nd or nd.kind != "V" or m.c(nd.nets[-1]) != "G" or m.kind[nd.refs[0]] != "D":
            continue
        n = nd.nets[0]
        coils = [s.at[q] for q, a, b in m.S if n in (a, b) and m.kind[q] == "L" and q in s.at]
        chips = [s.at[r] for r in m.drv[n] if r in s.at]
        if coils and chips:
            lo, hi = sorted((min(chips), min(coils)))
            out += 14 * (not lo <= s.at[v] <= hi) + max(0, s.at[v] - hi, lo - s.at[v])
    return out
