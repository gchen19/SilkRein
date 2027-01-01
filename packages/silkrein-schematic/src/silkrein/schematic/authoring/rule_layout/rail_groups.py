"""Symbols of one supply or ground that stand where one drawn rail belongs (O2).

A rail may be in several pieces when each is a group of parts with the rail's own symbol on it.
Two pieces are one group, and want one rail, when a reader would see them as one. That is so when
one straight level wire would join two of their pins, below them for a ground and above them for a
supply, with a short straight lead from each pin, over no part and nothing of another net, and

* a drawn wire of another net joins the two parts, as the supply does with two capacitors, or
* they are close, and wires join both to one third part, as the two capacitors of a regulator, or
* they are close, and stand in one row, their pins at one height, or
* one is a capacitor and the other a chip right beside it.

Two pins next to each other on one part are one group too when a wire fits along their ends. Two
chips or connectors are two groups, however they are joined, and so are parts of two subsystems of
the spec, and the bypass capacitors of two chips (:mod:`.own_ground`).
"""

from __future__ import annotations

import itertools
from collections import defaultdict

from .counts import solid_body
from .grid import G, segment_in_box
from .own_ground import OwnGround, bypass
from .rails import groups
from .scene import _touch, box_hit
from .values import CHIPS

WIDE = 40  # grid steps such a rail is long at most: 50.8 mm
CLOSE = 20  # and between parts that no wire joins directly
BESIDE = 10  # and from a capacitor to the pin of a chip it stands at
LEAD = 12  # a lead to it, 15.24 mm: a capacitor above a chip is not led down past the chip
CAPACITORS = {"capacitor", "polarized_capacitor"}
_LOWER = 6  # steps the rail may lie beyond the pin that reaches out furthest
_ASIDE = 3  # steps a wire from a pin on the side of a part goes out before it turns


def one_rail(s, net, skip=()):
    """``[[pin, pin, ...]]``: of each such group one pin at every symbol. ``s`` is the sheet of
    :mod:`.rules`; the parts of ``skip`` keep a symbol of their own."""
    pins = [q for q in s.on[net] if q.ref not in skip]
    if s.pieces_of(pins) < 2:
        return []
    block, wired, way = groups(s.m.source), _wired(s, net), _Way(s, net)
    big = {r for r in s.m.dev if not s.m.is_q(r)}  # chips and connectors
    own_ground = OwnGround(s.d, bypass(s.m))
    group = {s.wire_of(q): [q] for q in pins}
    for p, q in itertools.combinations(pins, 2):
        a, b = group[s.wire_of(p)], group[s.wire_of(q)]
        if a is b or block.get(p.ref) != block.get(q.ref):
            continue
        if not own_ground.one_group((p.at, q.at)):
            continue
        if p.ref == q.ref:
            one = way.beside(p, q)
        elif {p.ref, q.ref} <= big:
            one = False
        else:
            near = way.in_row(p, q) or wired[p.ref] & wired[q.ref]
            wide = WIDE if q.ref in wired[p.ref] else CLOSE if near else way.at_a_chip(p, q)
            one = wide and way.along(p, q, wide)
        if one:
            a += b
            group |= {k: a for k, g in group.items() if g is b}
    return [g for g in {id(g): g for g in group.values()}.values() if len(g) > 1]


def _wired(s, net):
    """``{part: the parts that a drawn wire of another net joins to it}``, itself among them."""
    on = defaultdict(set)
    for name, pins in s.on.items():
        for q in pins if name != net else ():
            on[s.wire_of(q)].add(q.ref)
    out = {r: {r} for r in s.d.parts}
    for refs in on.values():
        for r in refs:
            out[r] |= refs
    return out


def _steps(length):
    """A length in grid steps, a whole number where it is one."""
    return round(abs(length) / G, 3)


class _Way:
    """Whether a straight wire of one net fits between two pins."""

    def __init__(self, s, net):
        d = s.d
        self.d, self.down = d, 1 if s.m.c(net) == "G" else -1
        self.bodies = [solid_body(d.body(r), d.pins(r)) for r in d.parts]
        self.lines = [w[1:] for w in d.wires if w[0] != net]
        self.lines += [d.lead(q) for r in d.parts for q in d.pins(r) if q.net != net]
        self.lines += [s for _m, pts, *_ in d.buses for s in itertools.pairwise(pts)]
        self.boxes = [b for g in d.powers if g[0] != net for b in d.glyph_boxes(*g)]
        self.boxes += [d.label_box(*x) for x in d.labels if x[0] != net]

    def _free(self, *points):
        """Is nothing of another net, and no part, on the way over these points?"""
        for a, b in itertools.pairwise(points):
            low, high = tuple(map(min, a, b)), tuple(map(max, a, b))
            if a != b and (
                any(segment_in_box(low, high, body) for body in self.bodies)
                or any(_touch(a, b, *line) for line in self.lines)
                or any(box_hit(a, b, box) for box in self.boxes)
            ):
                return False
        return True

    def _feet(self, q):
        """Where a lead towards the rail can start: at the pin that points there, or a few steps
        beside one on the side of a part."""
        if q.out == (0, self.down):
            return [q.at]
        x, y = q.at
        return [(round(x + q.out[0] * k * G, 4), y) for k in range(1, _ASIDE + 1) if q.out[0]]

    def in_row(self, p, q):
        """Do two pins point at the rail from one height?"""
        return p.out == q.out == (0, self.down) and p.at[1] == q.at[1]

    def at_a_chip(self, p, q):
        """How far one may be from the other when they are a capacitor and a chip; nothing for
        others."""
        kinds = {self.d.kinds.get(k.ref) for k in (p, q)}
        return BESIDE if kinds & CAPACITORS and kinds & CHIPS else 0

    def along(self, p, q, wide):
        """Would one straight level rail, no longer than ``wide``, join the pins of two parts? One
        of them at least points at it."""
        if p.out[0] and q.out[0]:
            return False
        for a, b in itertools.product(self._feet(p), self._feet(q)):
            far = self.down * max(self.down * a[1], self.down * b[1])
            for y in (round(far + self.down * k * G, 4) for k in range(_LOWER + 1)):
                leads = abs(y - a[1]), abs(y - b[1])
                if _steps(a[0] - b[0]) <= wide and _steps(max(leads)) <= LEAD \
                        and self._free(p.at, a, (a[0], y), (b[0], y), b, q.at):  # fmt: skip
                    return True
        return False

    def beside(self, p, q):
        """Do two pins of one part stand next to each other, with room for a wire between them?"""
        i = 1 if p.out[0] else 0
        low, high = sorted((p.at[i], q.at[i]))
        if p.out != q.out or any(
            k.out == p.out and low < k.at[i] < high for k in self.d.pins(p.ref)
        ):
            return False
        ends = [[tuple(v + o * k * G for v, o in zip(t.at, t.out, strict=True)) for t in (p, q)]
                for k in range(_ASIDE)]  # fmt: skip
        return any(a[1 - i] == b[1 - i] and self._free(p.at, a, b, q.at) for a, b in ends)
