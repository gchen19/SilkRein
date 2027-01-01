"""Put a solved arrangement on the sheet, and tidy the wires and texts."""

from __future__ import annotations

import itertools
import math
from collections import defaultdict

from .builder import Builder
from .cost import track_spread
from .grid import on_segment, text_width
from .rails import groups
from .solver import Solution
from .split_nets import real


def draw_solution(d, sv, s: Solution, ox, oy, busy):
    """Put one solved set of nodes on the sheet with its corner at ``(ox, oy)``. The strokes of
    a bus go to ``busy``; :func:`.buses.draw_buses` joins them."""
    mm = Builder.mm
    s = _Placed(sv, s, ox, oy)
    for i, e in enumerate(s.els):
        if e.draw:
            e.draw(d, s.x[s.layer_of[i]], s.y[i])
    for a, c, dx, da, dc, n, _ms in s.links:
        X = s.x[s.layer_of[a]] + dx
        d.wire(n, mm(X, s.y[a] + da), mm(X, s.y[c] + dc))
    for c, nets in s.chan.items():
        track = s.tracks_at(c)
        for n in nets:
            if n in sv.m.buses:
                busy[n] += _bus_channel(d, s, c, n, track)
                continue
            rows = s.rows(c, n)
            if n in track:
                for r, xx, *_ in rows:
                    d.wire(n, mm(xx, r), mm(track[n], r))
                ys = [r for r, *_ in rows]
                d.wire(n, mm(track[n], min(ys)), mm(track[n], max(ys)))
            else:
                xs = [xx for _r, xx, *_ in rows]
                d.wire(n, mm(min(xs), rows[0][0]), mm(max(xs), rows[0][0]))


class _Placed:
    """A solution moved to its place on the sheet."""

    def __init__(self, sv, s, ox, oy):
        self.sv, self.s = sv, s
        self.els, self.links, self.layer_of, self.chan = s.els, s.links, s.layer_of, s.chan
        self.x, self.y = [v + ox for v in s.x], [v + oy for v in s.y]
        self.port = {}  # (element, net, dy, side of the element) -> x
        for i, e in enumerate(s.els):
            for n, side, dx, dy in e.ports:
                for q in side:
                    self.port[i, n, dy, q] = self.x[s.layer_of[i]] + dx

    def rows(self, c, n):
        """``[(row, x, side, net that joins a bus here)]`` of the ports of a net in channel
        ``c``; side 1 is a port on the left of the channel."""
        out = []
        for ports, sg, q in zip(self.chan[c][n], (1, -1), "RL", strict=True):
            for i, dy in ports:
                tap = self.els[i].tap.get((n, dy, q))
                out.append((self.y[i] + dy, self.port[i, n, dy, q], sg, tap))
        return out

    def tracks_at(self, c):
        """``{net: x of its track in channel c}``."""
        s = self.s
        left = self.x[c - 1] + s.ext[c - 1][1] if c > 0 else self.x[0] - s.ext[0][0]
        right = self.x[c] - s.ext[c][0] if c < s.L else left + 100
        off, w = track_spread(self.sv, s, c)
        if 0 < c < s.L:
            x0 = math.floor((left + right - w) / 2 + 0.5)
        else:
            x0 = math.ceil(left + 1) if c else math.floor(right - 1 - w)
        return {n: x0 + v for n, v in zip(s.tracks[c], off, strict=True)}


def _bus_channel(d, s, c, n, track):
    """A bus in one channel: the wires that join it, their names and slanted entries. Returns
    the strokes of the bus itself."""
    mm, rows = Builder.mm, s.rows(c, n)
    if n not in track:
        xs = [xx for _r, xx, *_ in rows]
        return [(mm(min(xs), rows[0][0]), mm(max(xs), rows[0][0]))]
    tx = track[n]
    # rows on which another wire runs past the bus
    foreign = [
        r
        for k in s.chan[c]
        if k != n
        for r, _x, sg, _tap in s.rows(c, k)
        if k not in track or (track[k] - tx) * sg > 0
    ]

    def slant(r, t):
        """An entry that would end on another wire's row slants the other way."""
        return -t if r + 2 * t in foreign and r - 2 * t not in foreign else t

    turn = min(
        ((-1, -1), (-1, 1), (1, -1), (1, 1)), key=lambda v: _entry_cost(rows, foreign, slant, v)
    )
    strokes, ends = [], []
    for r, xx, sg, tap in rows:
        if not tap:
            strokes.append((mm(xx, r), mm(tx, r)))
            ends.append(r)
            continue
        end, t = mm(tx - 2 * sg, r), slant(r, turn[sg < 0])
        d.wire(tap, mm(xx, r), end)
        d.label(tap, end, "left" if sg > 0 else "right")
        d.bus_entry(end, (sg, t))
        ends.append(r + 2 * t)
    return [*strokes, (mm(tx, min(ends)), mm(tx, max(ends)))]


def _entry_cost(rows, foreign, slant, turn):
    """How bad it is to slant the entries on the left and on the right of a bus this way: other
    wires under the bus, two nets at one point, a straight line through the bus or a V."""
    at, points = defaultdict(set), (set(), set())
    for r, _x, sg, tap in rows:
        if tap:
            end = r + 2 * slant(r, turn[sg < 0])
            at[end].add(tap)
            points[sg < 0].add(end)
    ends = points[0] | points[1]
    if not ends:  # only the bus itself passes here, and it has no slant
        return 0
    hit = sum(1 for r in foreign if min(ends) <= r <= max(ends))
    meet = len(points[0] & points[1]) * (1 if turn[0] != turn[1] else 0.7)
    return 100 * hit + 4 * sum(len(q) - 1 for q in at.values()) + meet


def _merged(spans):
    """The spans of one line without overlap; two that meet are one."""
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def tidy(d):
    """Merge collinear pieces of a net so that no wire is drawn twice. A second pass changes
    nothing: four ends that meet stay four."""
    lines = defaultdict(list)
    for n, a, b in d.wires:
        if a[1] == b[1]:
            lines[n, "h", a[1]].append(sorted((a[0], b[0])))
        else:
            lines[n, "v", a[0]].append(sorted((a[1], b[1])))
    lines = {key: _merged(spans) for key, spans in lines.items()}

    def cross(n, k, c, a, b):
        return [
            w
            for (q, h, w), ivs in lines.items()
            if q == n and h != k and a < w < b and any(u < c < v for u, v in ivs)
        ]  # two runs of one net that cross meet in a junction

    d.wires = []
    for (n, k, c), spans in sorted(lines.items()):
        # a symbol or a name in the middle of a wire gets no junction: the wires end there
        marks = [at for m, at, *_ in d.powers + d.labels if m == n]
        for a, b in spans:
            i = 0 if k == "h" else 1
            cuts = sorted(
                {
                    a,
                    b,
                    *[q[i] for q in marks if abs(q[1 - i] - c) < 1e-6 and a < q[i] < b],
                    *cross(n, k, c, a, b),
                }
            )
            d.wire(n, *[(v, c) if k == "h" else (c, v) for v in cuts])


def drop_loose(d):
    """Take away a supply or ground symbol that stands alone, when others of the net do not."""
    ends = {(q.net, q.at) for r in d.placed for q in d.pins(r)}
    held = [
        g
        for g in d.powers
        if (real(g[0]), g[1]) in ends
        or any(n == g[0] and on_segment(g[1], a, b) for n, a, b in d.wires)
    ]
    kept = {g[0] for g in held}
    d.powers = [g for g in d.powers if g in held or g[0] not in kept]


def draw_bank(d, m, b, x, y):
    """Bypass parts no drawn lane or pin claims, close together as one group (#1217): positive over
    ground over negative, one column per part pair. The parts on one supply stand side by side
    under one symbol; :func:`.rails.rails` draws the ground under them. Those of another block of
    the spec stand further off, with symbols of their own."""
    mm, block = Builder.mm, groups(m.source)
    left, last, bars = x + 2, None, defaultdict(list)  # (block, supply) -> upper ends of its parts
    columns = sorted(_columns(m), key=lambda c: block.get((c[0] or c[1])[0], ""))
    barred = _barred(m, columns, block)
    for up, down in columns:
        own = block.get((up or down)[0], "")
        left, last = left + (4 if last not in (None, own) else 0), own
        lone, room, els = up is None and m.c(down[1]) != "G", [2.0 if down else 0.0], []
        if up:
            c, a, z = up
            first = c not in barred or not bars[own, a]  # the name of the supply stands over it
            room += [_half_name(m, n) for n in ((a,) if first else ()) + (() if down else (z,))]
            el, half = b._vpart(c, a, c not in barred, not down)
            els.append((el, y - half))
        if down:
            c, a, z = down
            room += [_half_name(m, n) for n in ((a, z) if lone else (z,))]
            el, half = b._vpart(c, a, lone, True)
            els.append((el, y + half))
        X = left + math.ceil(max(*room, *(el.xl for el, _at in els)))
        for el, at in els:
            el.draw(d, X, at)
        if up and up[0] in barred:
            bars[own, up[1]].append((X, *_upper_end(b, *up[:2], y)))
        if down and not lone:
            d.wire(down[1], mm(X - 3, y), mm(X, y))
            d.power(down[1], mm(X - 3, y))
        left = math.ceil(X + max(2.0, *room, *(el.xr for el, _at in els)) + 1)
    for (_own, net), ends in bars.items():
        bar = min(top - away for _x, top, away in ends)
        for X, top, _away in ends:
            if top != bar:
                d.wire(net, mm(X, top), mm(X, bar))
        for (x0, *_), (x1, *_) in itertools.pairwise(ends):
            d.wire(net, mm(x0, bar), mm(x1, bar))
        d.power(net, mm(ends[0][0], bar))


def _columns(m):
    """``[(part over the middle line, part under it)]`` of the bank: the two share the net between
    them, and either may be missing."""
    pos, neg = defaultdict(list), defaultdict(list)
    for c, a, z in m.bank:
        (neg if z in m.neg else pos)[z if z in m.neg else a].append((c, a, z))
    below, out = [q for v in neg.values() for q in v], []
    block = groups(m.source)
    for up in (q for v in pos.values() for q in v):
        down = next((q for q in below if q[1] == up[2] and block.get(q[0]) == block.get(up[0])),
                    None)  # fmt: skip
        if down:
            below.remove(down)
        out.append((up, down))
    # one between two supplies has a pin in the row of the grounds: it goes last, past their wire
    return out + [(None, q) for q in sorted(below, key=lambda q: m.c(q[1]) != "G")]


def _half_name(m, net):
    """How far the name at a supply symbol reaches to either side; the one of a ground is small."""
    return text_width(net) / 2 if m.c(net) == "P" else m.half_ground(net)


def _upper_end(b, ref, net, y):
    """``(row of the upper pin, steps that a bar stands over it)`` of a part whose lower pin is on
    row ``y``: one step where the symbol is drawn up to its pins."""
    p = b.m.p2[ref]
    half, box = p.pose(p.pins[p.nets.index(net)], True)[2:]
    return y - 2 * half, 1 if -box[1] > half - 0.8 else 0


def _barred(m, columns, block):
    """The upper capacitors that share the wire to one symbol: two and more on one supply in one
    block, whose chip is the same or not known. A ground on top has its symbol beside the part."""
    by = defaultdict(list)
    for up, _down in columns:
        if up and m.c(up[1]) == "P":
            by[block.get(up[0]), up[1]].append(up[0])
    return {c for caps in by.values() for c in caps
            if len(caps) > 1 and len({m.serves.get(k) for k in caps}) == 1}  # fmt: skip
