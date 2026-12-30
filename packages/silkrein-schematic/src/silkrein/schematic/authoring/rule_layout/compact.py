"""Long wires with nothing on them are made short: what is behind them moves up (owner, 2026-12-29).

Of a sheet that goes by name the owner said: "can be made more compact now - no need for long wire
to R3, or long I2C2 wires". Such a wire is long because something in another row is wide: a bank of
capacitors over the pin, a crystal beside it. So the sheet is not laid out again. A strip as high as
the page and some steps wide is cut out of it, and all that is right of it moves left. The strip may
step aside between two rows. It passes through the bare middle of long wires, and through no part,
text, symbol, upright wire or short wire, nor between like parts that stand one below the other. In
every row of the sheet the order of things then stays as it was, so no wire crosses another one that
it did not cross before.
"""

from __future__ import annotations

import math
from collections import defaultdict
from itertools import pairwise

import numpy as np

from .connectivity import netcheck
from .copies import stage_of
from .grid import G, point

LONG = 24  # grid steps: a wire over so much of nothing is worth a cut
SHORT = 14  # and through one of less no strip passes: the steps of a row of parts stay even
LEFT_OVER = 8  # what stays of a wire at least
AIR = 4  # grid steps between what the cut brings side by side
COLUMN = 12  # and between like parts of one x, one below the other, that stay a column


def compact(d, m, scene, worse, enough=lambda: False) -> bool:
    """Take such strips out of the sheet, for its longest wire first. ``worse(d)`` gives numbers of
    which none may rise. The sheet is whole after every strip, so it ends as soon as ``enough()``
    says so. True when something moved."""
    moved, tried, marks = False, set(), None  # what ``worse`` says of the sheet as it is
    while not enough() and (todo := [w for w in _long_wires(d) if w[1:] not in tried]):
        length, net, (x, y) = todo[0]
        strip = _Sheet(d, m, scene).strip(x, y, length)
        if strip and marks is None:
            marks = worse(d)
        now = _cut(d, *strip, worse, marks) if strip else None
        if now is None:
            tried.add((net, (x, y)))
        else:
            moved, marks = True, now
    return moved


def _long_wires(d):
    """``[(length, net, left end)]`` in grid steps, the longest first."""
    out = [(round(abs(a[0] - b[0]) / G), n, min(a, b)) for n, a, b in d.wires if a[1] == b[1]]
    return sorted((w for w in out if w[0] >= LONG), key=lambda w: (-w[0], w[1], w[2]))


def _row(y):
    """The rows are half a grid step high: every other one has the wires on it."""
    return round(2 * y / G)


class _Sheet:
    """Where a strip may pass: ``free[row, column]``, a column being one grid step wide."""

    def __init__(self, d, m, scene):
        s = scene(d)
        solid = [*s.bodies, *s.units, *s.texts, *s.numbers, *s.sources, *s.crosses,
                 *(b for g in d.powers for b in d.glyph_boxes(*g)),
                 *_figures(d, m), *_columns(d)]  # fmt: skip
        lines = [(a, b) for a, b, _n in s.stubs] + [(a, b) for _n, a, b in d.wires]
        lines += [(p, q) for _ms, pts, *_ in d.buses for p, q in pairwise(pts)]
        lines += [(p, (p[0] + v[0], p[1] + v[1])) for p, v in d.bus_entries]
        wires = []
        for a, b in lines:
            (x0, y0), (x1, y1) = map(min, a, b), map(max, a, b)
            if y0 == y1 and x1 - x0 >= SHORT * G:
                wires.append((x0, x1, y0))
            else:
                solid.append((x0, y0, x1, y1))
        xs, ys = [v for b in solid for v in b[::2]], [v for b in solid for v in b[1::2]]
        self.left, self.top = math.floor(min(xs) / G) - 1, _row(min(ys)) - 3
        shape = _row(max(ys)) + 4 - self.top, math.ceil(max(xs) / G) + AIR + 2 - self.left
        self.free = np.ones(shape, dtype=bool)
        for x0, y0, x1, y1 in solid:
            r0, r1 = math.floor(2 * y0 / G + 1e-6), math.ceil(2 * y1 / G - 1e-6)
            self._fill(x0, x1 + AIR * G, r0, r1)
        for x0, x1, y in wires:
            half = LEFT_OVER / 2 * G
            self._fill(x0, x0 + half, _row(y), _row(y))
            self._fill(x1 - half, x1, _row(y), _row(y))

    def _fill(self, x0, x1, r0, r1):
        lo, hi = math.floor(x0 / G + 1e-6) - self.left, math.ceil(x1 / G - 1e-6) - self.left
        self.free[max(0, r0 - self.top):r1 + 1 - self.top, max(0, lo):max(hi, lo + 1)] = False

    def strip(self, x, y, length):
        """``(its width, {row: its left edge})`` in grid steps of the widest strip through this
        wire, or None."""
        row, first = _row(y) - self.top, round(x / G) - self.left
        span = slice(first, first + length)
        low, high, best = 1, length - LEFT_OVER, None
        while low <= high:
            wide = (low + high) // 2
            path = self._path(wide, row, span)
            if path is None:
                high = wide - 1
            else:
                best, low = (wide, path), wide + 1
        if best is None:
            return None
        wide, path = best
        return wide, {r + self.top: c + self.left for r, c in enumerate(path)}

    def _path(self, wide, row, span):
        """The left edge of a strip in each row, with as few steps aside as can be."""
        total = np.cumsum(np.pad(self.free, ((0, 0), (1, 0))), axis=1, dtype=int)
        fits = total[:, wide:] - total[:, :-wide] == wide
        fits[row, :span.start] = False
        fits[row, span.stop - wide + 1:] = False
        if not fits.any(axis=1).all():
            return None
        cost, came = np.zeros(fits.shape[1]), []
        for r, fit in enumerate(fits):
            cost, source = np.where(fit, cost, np.inf), np.arange(len(cost))
            if (r + self.top) % 2:  # between two rows of wires
                cost, source = self._aside(cost, r, wide)
            came.append(source)
        if not np.isfinite(cost).any():
            return None
        at, path = int(np.argmin(cost)), []
        for back in reversed(came):
            path.append(at)
            at = int(back[at])
        return path[::-1]

    def _aside(self, cost, r, wide):
        """The least cost of every place after a step along the row ``r`` between two rows of
        wires, and the place it comes from. All that the strip sweeps over is free."""
        out, came = cost.copy(), np.arange(len(cost))
        edges = np.flatnonzero(np.diff(np.pad(self.free[r].astype(int), 1)))
        for lo, hi in zip(edges[::2], edges[1::2] - wide + 1, strict=True):
            if hi - lo < 2 or not np.isfinite(cost[lo:hi]).any():
                continue
            here = np.arange(lo, hi)
            for order in (slice(None), slice(None, None, -1)):
                way = here[order]
                value = cost[way] - (way if order.step is None else -way)
                best = np.minimum.accumulate(value)
                new = np.r_[True, value[1:] < best[:-1]]
                source = way[np.maximum.accumulate(np.where(new, np.arange(len(way)), 0))]
                total = cost[source] + abs(way - source) + 1.0 * (way != source)
                better = total < out[way]
                out[way[better]], came[way[better]] = total[better], source[better]
        return out, came


def _figures(d, m):
    """The boxes round the copied stages: their columns stay one below the other."""
    boxes = defaultdict(list)
    for r, (group, _number) in stage_of(m).items():
        if r in d.parts:
            boxes[group].append(d.body(r))
    return [(min(b[0] for b in on), min(b[1] for b in on), max(b[2] for b in on),
             max(b[3] for b in on)) for on in boxes.values()]  # fmt: skip


def _columns(d):
    """The boxes round each two like parts that stand one below the other, turned the same way."""
    alike = defaultdict(list)
    for r in d.placed:
        p = d.parts[r]
        alike[d.kinds.get(r), p.rotation_deg, p.mirror, p.at_mm[0]].append(d.body(r))
    return [(min(a[0], b[0]), a[1], max(a[2], b[2]), b[3])
            for on in alike.values()
            for a, b in pairwise(sorted(on, key=lambda b: b[1]))
            if b[1] - a[3] <= COLUMN * G]  # fmt: skip


def _cut(d, wide, path, worse, was):
    """Move what is right of the strip, and say what ``worse`` gives then. ``None``, and nothing
    moved, when that is more than it ``was``."""
    save = (d.wires, d.powers, d.labels, dict(d.parts), dict(d.text), d.notes, d.local, d.buses,
            d.bus_entries)  # fmt: skip
    joined = netcheck(d)
    first, last = min(path), max(path)

    def by(p):
        edge = path[min(max(_row(p[1]), first), last)]
        return wide * G if p[0] / G > edge + wide / 2 else 0.0

    def go(p):
        return point((p[0] - by(p), p[1]))

    for r in d.placed:
        p = d.parts[r]
        x0, y0, x1, y1 = d.body(r)
        if step := by(((x0 + x1) / 2, (y0 + y1) / 2)):
            texts = d.text.get(r)
            d.place(r, (p.at_mm[0] - step, p.at_mm[1]), p.rotation_deg, p.mirror)
            if texts:
                d.text[r] = tuple((*point((x - step, y)), j) for x, y, j in texts)
    d.wires = [(n, go(a), go(b)) for n, a, b in d.wires]
    d.local = {go(p) for p in d.local}
    d.powers = [(n, go(at), rot) for n, at, rot in d.powers]
    d.labels = [(n, go(at), side) for n, at, side in d.labels]
    d.notes = [(t, go(at)) for t, at in d.notes]
    d.buses = [(ms, tuple(map(go, pts)), at and go(at), *rest) for ms, pts, at, *rest in d.buses]
    d.bus_entries = [(go(at), way) for at, way in d.bus_entries]
    if netcheck(d) <= joined:
        now = worse(d)
        if all(a <= b for a, b in zip(now, was, strict=True)):
            return now
    (d.wires, d.powers, d.labels, d.parts, d.text, d.notes, d.local, d.buses, d.bus_entries) = save
    return None
