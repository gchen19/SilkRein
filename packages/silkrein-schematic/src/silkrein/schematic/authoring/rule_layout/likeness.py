"""Like channels: the same parts in the same roles at several pins of one chip, as the RC filters
between a header and an ADC, series resistors with their clamps, or pull-ups. A reader checks one
and expects the others to look the same (the owner, of the button filter and the analog filters:
"there's wonkiness").

The groups are found in the circuit, not by names. The search asks :class:`Alike` what a drawing
lacks, and :func:`in_step` where to start from: every channel a copy of one, in the order of the
pins. Its option ``even`` makes :mod:`.solver` set the channels at one pitch.
"""

from __future__ import annotations

import itertools
import math
from collections import defaultdict

from .channels import Channel, _signals, _taught, one_each
from .grid import G

MOST = 8  # channels of one group
_NEAR = 1.3  # millimetres that two like drawings may differ
_HANGS = 8.0  # grid rows from a pin to the middle of what hangs right at it
_DETOUR = 20.0  # what a like drawing of parts that only hang on their wires may cost more
_LEAN = 3.0  # grid rows that parts of like channels may stand higher or lower, to be read as alike
_WORTH = 40.0  # the price of each thing that is not alike, in the search for a like drawing


def figures(m, twins):
    """``[(Channel, ...)]`` of the groups, each in the order of its pins on the chip."""
    taken = {n for group in m.channels for c in group for n in c.nodes} | set(m.fb)
    out = []
    for kind in "SV":  # a part in the line leads its channel, else a hanging one is a channel
        for alike in twins:
            hubs = [h for h in alike if h not in taken and m.nodes[h].kind == kind]
            for same in _by_side(m, hubs):
                group = _grown(m, same, twins, taken)
                if len(group) > 1:
                    out.append(group)
                    taken |= {n for c in group for n in c.nodes}
    return out


def _by_side(m, hubs):
    """The hubs whose signals end at pins of one chip on one side of it, in the order of the pins.
    A header counts when there is no chip."""
    ends = defaultdict(dict)  # (is a header, device, side) -> hub -> row of its pin
    for r in m.dev:
        if m.is_q(r):
            continue
        for _p, n, _t, at, o in m.dev_pins(r)[0]:
            for h in hubs if n and m.c(n) == "S" and o[0] else ():
                if n in _signals(m, h):
                    ends[r in m.conn, r, o[0]].setdefault(h, at[1])
    left, out = set(hubs), []
    for key in sorted(ends, key=lambda k: (k[0], -len(ends[k]), k)):
        same = sorted((y, h) for h, y in ends[key].items() if h in left)
        if 1 < len(same) <= MOST and len({y for y, _h in same}) == len(same):
            out.append([h for _y, h in same])
            left -= set(out[-1])
    return out


def _grown(m, hubs, twins, taken):
    """The channels round the hubs: a part belongs to the one it shares a signal with."""
    own, parts = {h: _signals(m, h) for h in hubs}, {h: [] for h in hubs}
    if any(own[a] & own[b] for a, b in itertools.combinations(hubs, 2)):
        return ()
    grown = True
    while grown:
        grown = False
        mine = {*hubs, *itertools.chain(*parts.values())}
        for like in twins:
            if set(like) & (mine | taken) or m.nodes[like[0]].kind not in "SV":
                continue
            at = {x: [h for h in hubs if own[h] & _signals(m, x)] for x in like}
            at = {x: hs for x, hs in at.items() if hs}
            if not one_each(at, hubs):
                continue
            if any(len(hs) > 1 for hs in at.values()):
                return ()  # a part between two of the groups: they are no channels
            for x, (h,) in at.items():
                parts[h].append(x)
                own[h] |= _signals(m, x)
            grown = True
            break
    return tuple(Channel(h, tuple(parts[h])) for h in hubs)


def _shared(m, group):
    """The parts that every channel of the group has a pin at: the chip, the header."""
    nets = [_signals(m, c.hub) for c in group]
    return {r for r in m.dev
            if all(own & {n for _p, n, *_ in m.dev_pins(r)[0]} for own in nets)}  # fmt: skip


def _pin_rows(s, devices):
    """``{signal: [rows of its pins at these parts]}`` in an arrangement."""
    out = defaultdict(list)
    for i, k in enumerate(s.key):
        if k[0] in devices:
            for n, _side, _dx, dy in s.els[i].ports:
                out[n].append(s.y[i] + dy)
    return out


# --- in the search
class Alike:
    """The wish that one group is drawn alike."""

    def __init__(self, group):
        self.group = group
        self.nodes = {n for c in group for n in c.nodes}

    def worth(self, m, s):
        """What the drawing may cost more than the present ``s`` for it: parts that only hang on
        their wires are easily read one by one, so they do not get a detour, and channels of
        hanging parts that differ in their widths alone are read as alike already. A channel in
        the line has no limit."""
        first = self.group[0]
        if m.nodes[first.hub].kind == "S":
            return math.inf
        if not first.parts:
            return _DETOUR
        return 0.0 if self._only_wider(m, s) else math.inf

    def _only_wider(self, m, s):
        """Has every channel the same parts, turned alike, in the same order at the same heights,
        all on one side of the chip or the header?"""
        bodies, _feet = self._rows(s)
        first, hosts = self.group[0], [s.at[r] for r in _shared(m, self.group) if r in s.at]
        for c in self.group:
            columns = [s.at[n] for n in c.nodes]
            if any(min(columns) < x < max(columns) for x in hosts):
                return False
            for x, y in zip(first.nodes, c.nodes, strict=True):
                a, b = s.at[x] - s.at[first.hub], s.at[y] - s.at[c.hub]
                lean = (bodies[y] - bodies[c.hub]) - (bodies[x] - bodies[first.hub])
                if (a > 0) - (a < 0) != (b > 0) - (b < 0) or abs(lean) > _LEAN \
                        or _turned_apart(m, s, x, y):
                    return False
        return True

    def _rows(self, s):
        """``{node: row of its body}``, ``{node: [rows of what else it draws]}``"""
        bodies, feet = {}, defaultdict(list)
        for i, k in enumerate(s.key):
            if k[0] in self.nodes and s.els[i].draw and not s.els[i].row:
                bodies.setdefault(k[0], s.y[i])
            elif k[0] in self.nodes:
                feet[k[0]].append(s.y[i])
        return bodies, feet

    def miss(self, m, s):
        """How much of the arrangement ``s`` is not alike; 0 when all of it is."""
        bodies, feet = self._rows(s)
        first, out = self.group[0], 0.0
        for c in self.group:
            for x, y in zip(first.nodes, c.nodes, strict=True):
                out += _turned_apart(m, s, x, y)
        if not (first.parts or m.nodes[first.hub].kind == "S"):
            return out + self._strays(m, s, bodies)
        for c in self.group:
            for x, y in zip(first.nodes, c.nodes, strict=True):
                out += s.at[y] - s.at[c.hub] != s.at[x] - s.at[first.hub]
                out += abs((bodies[y] - bodies[c.hub]) - (bodies[x] - bodies[first.hub])) > 1
                out += any(abs((f - bodies[y]) - (g - bodies[x])) > 1
                           for f, g in zip(feet[y], feet[x], strict=False))  # fmt: skip
        across, down = ([where[b.hub] - where[a.hub] for a, b in itertools.pairwise(self.group)]
                        for where in (s.at, bodies))  # fmt: skip
        out += len({(v > 0) - (v < 0) for v in across}) > 1
        return out + len(down) - max(sum(0 <= v - low <= 1 for v in down) for low in down)

    def _strays(self, m, s, bodies):
        """Parts that only hang on their pins are alike in a level row, in a column of one pitch,
        and where each hangs right at its own pin; else those that do not."""
        rows = [bodies[c.hub] for c in self.group]
        steps = {b - a for a, b in itertools.pairwise(rows)}
        column = len({s.at[c.hub] for c in self.group}) == 1 and max(steps) - min(steps) <= 1
        if column or max(rows) - min(rows) <= 1:
            return 0
        far, pins = 0, _pin_rows(s, _shared(m, self.group))
        for c in self.group:
            at = [pins[n] for n in _signals(m, c.hub) if n in pins]
            far += not any(abs(bodies[c.hub] - y) <= _HANGS for v in at for y in v)
        return far

    def price(self, m, s):
        return _WORTH * self.miss(m, s)

    def starts(self, m, lay, opt):
        return in_step(m, self.group, lay, opt)


def _turned_apart(m, s, x, y):
    """In how many ways that a reader sees the parts ``x`` and ``y`` stand differently."""
    a, b = _taught(m, x, y, s.opt[x]), s.opt[y]
    return sum(a.get(k) != b.get(k) for k in ("left", "cap", "wired")) + (
        a.get("pose", "S") != b.get("pose", "S"))


def in_step(m, group, lay, opt):
    """Arrangements in which every channel is a copy of one of them, one under the other in the
    same columns."""
    seen = set()
    for model in group:
        how = {n: dict(o) for n, o in opt.items()}
        at = dict(lay)
        for c in group:
            for x, y in zip(model.nodes, c.nodes, strict=True):
                at[y] = lay[x]
                how[y] = _taught(m, x, y, opt[x])
                if m.nodes[y].kind == "S":
                    how[y].pop("pose", None)  # it lies: the wire runs straight through it
                    how[y].pop("loose", None)
            how[c.hub]["even"] = True
        key = str(sorted((n, at[n], str(sorted(map(str, how[n].items())))) for c in group
                         for n in c.nodes))  # fmt: skip
        if key not in seen:
            seen.add(key)
            yield at, how


# --- on the finished sheet
def drawn_alike(m, d):
    """``[(refs of the hubs, drawn alike?)]`` of every group on a drawing."""
    out = []
    for group in m.figures:
        shapes = [_shape(m, d, c) for c in group]
        at = [q[1] for q in shapes]
        same = all(_same(shapes[0][0], q[0]) for q in shapes[1:])
        if group[0].parts or m.nodes[group[0].hub].kind == "S":
            same = same and _even(at)
        else:
            same = same and (_even(at) or max(y for _x, y in at) - min(y for _x, y in at) <= _NEAR
                             or all(_at_its_pin(m, d, c, _shared(m, group))
                                    for c in group))  # fmt: skip
        out.append((tuple(_refs(m, c.hub)[0] for c in group), same))
    return out


def _at_its_pin(m, d, channel, devices):
    """Does the part hang at the height of a pin of its own signal at one of these parts?"""
    nets, y = _signals(m, channel.hub), d.parts[_refs(m, channel.hub)[0]].at_mm[1]
    return any(abs(q.at[1] - y) <= _HANGS * G for r in sorted(devices) for q in d.pins(r)
               if q.net in nets and q.out[0])  # fmt: skip


def _refs(m, node):
    nd = m.nodes[node]
    return nd.refs if nd.kind == "V" else [nd.ref]


def _shape(m, d, channel):
    """``([(place beside the first part, turn)], place of the first part)``"""
    refs = [r for n in channel.nodes for r in _refs(m, n)]
    x0, y0 = d.parts[refs[0]].at_mm
    out = [(d.parts[r].at_mm[0] - x0, d.parts[r].at_mm[1] - y0,
            [q.out for q in sorted(d.pins(r), key=lambda q: q.num)]) for r in refs]  # fmt: skip
    return out, (x0, y0)


def _same(a, b):
    return all(abs(p[0] - q[0]) <= _NEAR and abs(p[1] - q[1]) <= _NEAR and p[2] == q[2]
               for p, q in zip(a, b, strict=True))  # fmt: skip


def _even(at):
    """One pitch, in one column or going the same way."""
    dx, dy = ([b[i] - a[i] for a, b in itertools.pairwise(at)] for i in (0, 1))
    across = all(abs(v) <= _NEAR for v in dx) or all(v > 0 for v in dx) or all(v < 0 for v in dx)
    return across and max(dy) - min(dy) <= _NEAR
