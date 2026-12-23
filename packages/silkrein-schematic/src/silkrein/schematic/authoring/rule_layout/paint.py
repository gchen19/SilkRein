"""Put a solved arrangement on the sheet, and tidy the wires and texts."""

from __future__ import annotations

import math
from collections import defaultdict

from .builder import Builder
from .cost import track_spread
from .grid import G, on_segment
from .scene import Scene
from .solver import Solution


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
    lines = {line: _merged(spans) for line, spans in lines.items()}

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
        if g[:2] in ends or any(n == g[0] and on_segment(g[1], a, b) for n, a, b in d.wires)
    ]
    kept = {g[0] for g in held}
    d.powers = [g for g in d.powers if g in held or g[0] not in kept]


def captions(d, m):
    """A long name over a chip was laid out without room of its own; when it lies on something
    it moves to a free corner."""
    for r in m.dev:
        if r not in m.strip and len(d.pins(r)) < 5:
            continue
        old = d.text[r]
        w = max(d.text_box(t, 0, 0, "left")[2] for t in (r + "A", d.parts[r].value))
        x0, y0, x1, y1 = d.body(r)
        rows = [q.at[1] for q in d.pins(r) if q.out[0]]
        if rows and not y0 < min(rows) <= max(rows) < y1:  # a symbol of leads only
            y0, y1 = min(y0, min(rows) - G), max(y1, max(rows) + G)
        spots = [(old[0][0], old[0][1], old[0][2])]
        spots += [
            (x, y, j)
            for y in (y0 - 3.05, y1 + 1.3)
            for x, j in ((x0, "left"), (x1, "right"), (x0 - 1.3, "right"), (x1 + 1.3, "left"))
        ]
        spots += [(x0 - 1.3, y1 - 2.4, "right"), (x1 + 1.3, y1 - 2.4, "left")]
        d.text[r] = ((-1e4, -1e4, "left"), (-1e4, -1e4, "left"))
        sc = Scene(d)
        for i, (x, y, j) in enumerate(spots):
            bx = (x, y - 0.8, x + w, y + 2.7) if j == "left" else (x - w, y - 0.8, x, y + 2.7)
            if sc.clear(bx, 0.1 if i == 0 else 0.4):
                d.text[r] = ((x, y, j), (x, y + (old[1][1] - old[0][1]), j))
                break
        else:
            d.text[r] = old


def draw_bank(d, m, b, x, y):
    """Bypass parts no drawn lane or pin claims: positive over ground over negative, one column
    per part pair."""
    mm = Builder.mm
    pos = defaultdict(list)
    neg = defaultdict(list)
    for c, a, z in m.bank:
        (neg if z in m.neg else pos)[z if z in m.neg else a].append((c, a, z))
    below = [q for v in neg.values() for q in v]
    columns = []  # (part over the middle line, part under it): they share the net between them
    for up in (q for v in pos.values() for q in v):
        down = next((q for q in below if q[1] == up[2]), None)
        if down:
            below.remove(down)
        columns.append((up, down))
    for up, down in [*columns, *((None, q) for q in below)]:
        w, X = 2.0, x + 4
        if up:
            c, a, _z = up
            el, half = b._vpart(c, a, True, not down)
            el.draw(d, X, y - half)
            w = max(w, el.xr)
        if down:
            c, a, _z = down
            alone = not up and m.c(a) != "G"
            el, half = b._vpart(c, a, alone, True)
            el.draw(d, X, y + half)
            w = max(w, el.xr)
            if not alone:
                d.wire(a, mm(X - 3, y), mm(X, y))
                d.power(a, mm(X - 3, y))
        x = math.ceil(X + w + 1)
