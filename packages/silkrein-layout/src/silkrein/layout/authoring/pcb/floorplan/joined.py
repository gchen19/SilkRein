"""The isolating parts that are no barrier on this board, and what joins their two sides (#1206).

A coupler or a transformer keeps two parts of a circuit apart only while nothing else joins them.
One capacitor from the primary's supply to the secondary's ground, or one connector with pins on
both, and the placer sees no barrier. That may be meant, so nothing is placed in another way: the
part is named, with what joins its sides.

It is named where capacitors, bleeders and at most one other part join them. Where several do, as
on a board whose optocoupler has the same supply and ground on both sides, no barrier is meant.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations, pairwise

from .intents import (
    CONNECTORS,
    RELAYS,
    Netlist,
    barrier_nets,
    is_transformer,
    passes_none,
    says_it_isolates,
)
from .problem import _natural


def joined_sides(nl: Netlist) -> list[dict]:
    """``{"part": "T1", "by": ["C9"]}`` for each coupler, isolator and transformer whose sides
    other parts join. A ``T1`` that nothing calls a transformer may be a choke, and is there only
    with one that is known, joined by the same parts."""
    parts = nl.problem.parts
    sure = {p.ref for p in parts if says_it_isolates(nl, p)}
    if not sure:
        return []
    found = _Search(nl, sure | {p.ref for p in parts if is_transformer(p)}).run()
    known = [by for r, by in found.items() if by and r in sure]
    return [{"part": r, "by": found[r]} for r in sorted(found, key=_natural) if found[r] in known]


class _Search:
    def __init__(self, nl: Netlist, named: set[str]):
        parts = nl.problem.parts
        self.nl, self.left, self.found = nl, sorted(named), {}
        self.nets = {p.ref: sorted({q.net for q in p.pads if q.net}) for p in parts}
        self.bridges, self.find = barrier_nets(nl)
        self.caps = [
            p.ref
            for p in sorted(parts, key=lambda p: _natural(p.ref))
            if passes_none(p) and p.ref not in self.bridges and len(self.nets[p.ref]) == 2
        ]
        plugs = {n for p in parts if p.prefix in CONNECTORS for n in self.nets[p.ref]}
        #: A winding or an LED has its side of the circuit round one of these.
        self.ends = nl.ground | nl.supply | plugs

    def run(self) -> dict[str, list[str]]:
        # few pins and no ground: an optocoupler of an unknown number, or an LM317
        known = {r for r in self.bridges if not self._unsure(r)}
        for bridges in (self.bridges, known):
            self._look(bridges)
        # one other part is to blame only where the placer sees nothing left to keep apart
        self.left = [r for r in self.left if len({self.find(n) for n in self.nets[r]}) < 2]
        for r in sorted(self.nets, key=_natural):
            if self.left and len(self.nets[r]) > 1 and r not in {*known, *self.caps}:
                self._look(known, r)
        return self.found

    def _unsure(self, ref) -> bool:
        part = self.nl.problem.by_ref[ref]
        told = part.prefix in RELAYS or is_transformer(part) or says_it_isolates(self.nl, part)
        return not told and not self.nl.ground & set(self.nets[ref])

    def _look(self, bridges, one=None):
        """Name the parts whose sides are apart without the capacitors, and without ``one``."""
        root = {n: n for n in self.nl.nets}

        def find(n):
            while root[n] != n:
                n = root[n]
            return n

        for r, nets in self.nets.items():
            if r != one and r not in bridges and r not in self.caps:
                for a, b in pairwise(nets):
                    root[find(a)] = find(b)
        # what hangs on capacitors alone, such as the end of a resonant winding, is on the side
        # that the first of them leads to
        ends = {find(n) for n in self.ends if n in root}
        for a, b in (map(find, self.nets[c]) for c in self.caps):
            if a != b and not (a in ends and b in ends):
                root[a if b in ends else b] = b if b in ends else a
        links = [(c, *map(find, self.nets[c])) for c in self.caps]
        for r in self.left:
            # both ends of a winding, or of an LED, are on a side; a single net is none
            on = Counter(map(find, self.nets[r]))
            sides = sorted(s for s, n in on.items() if s in ends and n > 1)
            by = {c for a, b in combinations(sides, 2) for c in _across(links, a, b)}
            if by or (one and len(sides) > 1):
                self.found[r] = [*([one] if one else []), *sorted(by, key=_natural)]
            elif len(sides) > 1:
                self.found[r] = []  # apart as it is: no other part is to blame
        self.left = [r for r in self.left if r not in self.found]


def _across(links, one, other) -> list[str]:
    """The capacitors on the way from one side to the other, by way of a third (a chassis) too."""

    def reached(start, never):
        seen, more = {start}, True
        while more:
            new = {b for _, a, b in links if a in seen} | {a for _, a, b in links if b in seen}
            new -= seen | {never}
            seen, more = seen | new, bool(new)
        return seen

    here, there = reached(one, other), reached(other, one)
    return [
        c
        for c, a, b in links
        if a != b and ((a in here and b in there) or (b in here and a in there))
    ]
