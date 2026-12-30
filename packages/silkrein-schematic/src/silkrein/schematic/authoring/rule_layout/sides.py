"""On which side of its box each pin of a chip stands, and in which order.

The convention of the part's kind comes first (:data:`..part_identity.CONVENTIONS`). A pin it does
not place stands where its signal comes from or goes to, seen from the parts on its net. A signal
of which nobody knows either stays where the part's own symbol has it, in that order.
"""

from __future__ import annotations

import re
from collections import defaultdict

from silkrein.schematic.authoring.sch_gd.ic_symbol_synth import classify_pin_net

from ..part_identity.kinds import is_strip
from .box import BoxPlan
from .values import REGULATORS, _padkey

_LETTER = {"left": "L", "right": "R", "up": "U", "down": "D"}
# a net with several pins stands where the first of these stands
_FIRST = ("ground", "negative_supply", "output", "supply", "switch", "bootstrap", "feedback")
_LEAD = {"supply": 0, "output": 0, "feedback": 2, "control": 2, "enable": 2}  # VIN before its EN
_GIVES = {"output", "switch", "bootstrap", "status"}
_GUESS = 0.7  # below this a role comes from the net's name alone, and the neighbours know better
_INPUT = re.compile(r"P?A?VIN|VBUS|VSYS|VBAT|BAT")
_BOOT = re.compile(r"V?B(OO|S)T|HB|BTST")
_SWITCH = re.compile(r"SW|LX|PH")


def plan_sides(m, ref) -> BoxPlan:
    """The box of one chip."""
    return _Sides(m, ref).plan()


class _Sides:
    """The choice of the sides, net by net: all pins on one net stand together."""

    def __init__(self, m, ref):
        self.m, self.ref, self.pads = m, ref, m.boxes[ref]
        self.net = {p: m.d.net_of.get((ref, p)) for p in self.pads}
        self.mine = sorted({n for n in self.net.values() if n})
        self.does = {p: m.reading.role(ref, p) for p in self.pads}
        self.pin_role = defaultdict(set)  # net -> what its pins do
        for p, does in self.does.items():
            self.pin_role[self.net[p]].add(does)
        self.role = {n: self._net_role(n) for n in self.mine}
        self.inputs = {n for n in self.mine if _INPUT.match(n.upper())}
        self.side, self.shared = {}, {}
        self.after = {}  # net -> the net right above it
        self.why = {}  # net -> why it is not where the convention wants its pins
        self.own = {}  # net nothing places -> (side, height) in the symbol the spec names

    def plan(self):
        """Side by side, then row by row."""
        self._convention()
        placed = set(self.side)
        self._boost()
        self._supplies()
        self._signals()
        self._strung(placed)
        self._talk(placed)
        for n in self.mine:  # where the signal is known to come in or go out
            way = self.m.flow.get((self.ref, n)) if self.m.cls[n] == "S" else None
            if n in self.after:
                continue
            if way and (n not in placed or self.pin_role[n] & {"input", "output"}):
                self.side[n] = "L" if way == "in" else "R"
                self.why[n] = "the spec says which way the signal goes"
        self._clocks()
        return self._box()

    def _net_role(self, n):
        """What the net is to this chip: what its pins do beats what the net is called."""
        role, does = classify_pin_net(n), self.pin_role[n]
        if self.m.cls[n] == "P" and "output" in does:
            return "out"
        if role == "out" and does <= {"supply", "control", "enable"}:
            role = "supply"
        return "out" if role in ("other", "supply") and "OUT" in n.upper() else role

    def _two_pin(self, n):
        """The two-pin parts on a net."""
        return [r for r, _p in self.m.nodes_of[n] if r in self.m.two]

    def _far(self, n):
        """Nets one two-pin part away."""
        return {self.m.other(r, n) for r in self._two_pin(n)}

    # --- the sides
    def _convention(self):
        """The pins whose role is known stand where the kind of the part wants them."""
        reading, found = self.m.reading, defaultdict(dict)
        for p, way in reading.sides(self.ref).items():
            known = self.does[p] and reading.pin(self.ref, p).confidence >= _GUESS
            if self.net.get(p) and known:
                found[self.net[p]][self.does[p]] = _LETTER[way]
        for n, ways in found.items():
            first = min(ways, key=lambda does: _FIRST.index(does) if does in _FIRST else 99)
            self.side[n] = ways[first]
        for n in self.mine:
            if n in self.m.neg:
                self.side[n] = "D"
            elif self.side.get(n) == "U" and self.m.filtered(n):
                self.side[n] = "L"  # O9: the pin faces its filter, and the wire is drawn
                self.why[n] = "it faces the filter of its supply"

    def _boost(self):
        """The switch node of a boost converter is fed from the input: it faces its inductor."""
        for n in self.mine:
            if self.role[n] == "out" and any(
                self.m.kind[r] == "L" and self.m.other(r, n) in self.inputs
                for r in self._two_pin(n)
            ):
                self.side[n] = "L"
                self.why[n] = "it faces the inductor that feeds it"

    def _supplies(self):
        """The rails whose pins nobody names. Power runs through a regulator from the left."""
        regulator = self.m.reading.parts[self.ref].kind in REGULATORS
        for n in [n for n in self.mine if n not in self.side]:
            if self.role[n] == "ground":
                self.side[n] = "D"
            elif self.role[n] == "supply" and self.m.cls[n] == "P":
                self.side[n] = "L" if regulator else "U"
            elif self.role[n] == "out":
                self.side[n] = "R"

    def _signals(self):
        m = self.m
        for n in [n for n in self.mine if n not in self.side]:
            gives = self.pin_role[n] & _GIVES or any(self._leads_out(k) for k in self._far(n))
            if not gives and (kept := self._own_place(n)):
                self.own[n] = kept
            self.side[n] = "R" if gives else kept[0] if n in self.own else "L"
            if m.cls[n] == "S" and any(m.kind[q] == "LED" for q in self._run(n)):
                self.side[n] = "R"  # an indicator hangs on the output side

    def _own_place(self, n):
        """Where the symbol of the spec has the first pin of a signal that nothing places: no pin
        says what it does, and it runs to connectors alone. ``None`` for any other signal, for a
        header strip, whose order says nothing of the chip, and where the spec names no symbol:
        the one guessed for the part may lack the pin."""
        m = self.m
        symbol = next((p.get("symbol") for p in m.d.spec["parts"] if p["ref"] == self.ref), None)
        if m.cls[n] != "S" or self.pin_role[n] - {None} or self._two_pin(n) or self._peers(n) \
                or not symbol or is_strip(symbol):  # fmt: skip
            return None
        pins = m.d.pins(self.ref)
        middle = sum(q.at[0] for q in pins) / len(pins)
        first = min((q for q in pins if q.net == n), key=lambda q: _padkey(q.num), default=None)
        if first is None:
            return None
        return "R" if (first.out[0] or first.at[0] - middle) > 0 else "L", first.at[1]

    def _leads_out(self, n):
        """Is this the supply that the chip gives?"""
        if n in self.inputs or self.m.c(n) != "P":
            return False
        return (
            self.side.get(n) == "R"
            or classify_pin_net(n) == "out"
            or any(
                self.m.kind[r] == "L" and self.side.get(self.m.other(r, n)) == "R"
                for r in self._two_pin(n)
            )
        )

    def _run(self, n):
        """The two-pin parts strung on a net through private nets."""
        m = self.m
        out, todo = [], [(r, n) for r in self._two_pin(n)]
        while todo:
            r, k = todo.pop()
            if r in out:
                continue
            out.append(r)
            far = m.other(r, k)
            if far and m.cls[far] == "S" and len(m.nodes_of[far]) == 2:
                todo += [(q, far) for q in self._two_pin(far) if q != r]
        return out

    def _strung(self, placed):
        """A part strung between two pins of this chip: both pins on one side."""
        m, side = self.m, self.side
        for r in m.two:
            a, b = m.p2[r].nets
            if a not in side or b not in side or not m.cls[a] == m.cls[b] == "S":
                continue
            for n, k in ((a, b), (b, a)):
                may = self.role[n] != "out" or "bootstrap" in self.pin_role[n]
                fed = m.kind[r] == "L" and not self.pin_role[n] & _GIVES
                if self._only_strung(r, n) and may and (fed or n not in placed):
                    side[n] = side[k]
                    if n in placed:
                        self.why[n] = "it faces the inductor that feeds it"
            alone = len(m.nodes_of[a]) == len(m.nodes_of[b]) == 2
            if m.kind[r] in ("C", "L") and side[a] == side[b] and side[a] in "LR" \
                    and (alone or m.kind[r] == "L") and not {a, b} & {*self.after}:  # fmt: skip
                first, second = sorted((a, b), key=self._rank)
                self.after[second] = first  # its two pins stand together

    def _only_strung(self, r, n):
        """Does the net lead from the part to this chip alone; past an inductor there may be
        capacitors too?"""
        rest = {q for q, _p in self.m.nodes_of[n]} - {r, self.ref}
        return not rest or (self.m.kind[r] == "L" and all(self.m.kind[q] == "C" for q in rest))

    def _peers(self, n):
        """The other chips on a signal, directly or behind one series part."""
        m = self.m
        nets = [n, *(k for k in self._far(n) if m.cls.get(k) == "S")]
        on = {r for k in nets for r, _p in m.nodes_of[k]}
        return sorted(r for r in on if r in m.dev and r != self.ref and r not in m.conn)

    def _talk(self, placed):
        """Two chips talk across the gap between them, the bigger one on the left; the pins of
        that one say in which order."""
        m = self.m

        def size(r):
            on = [n for (q, _p), n in m.d.net_of.items() if q == r and m.cls[n] == "S"]
            return (-len(on), r)

        for n in [n for n in self.mine if m.cls[n] == "S" and n not in placed]:
            peers = self._peers(n)
            if len(peers) != 1:
                continue
            q = peers[0]
            if q in m.strip:
                big = min(self.ref, q, key=size)
                self.side[n] = "R" if big == self.ref else "L"
                pads = [p for (r, p), k in m.d.net_of.items() if k == n and r == big]
                self.shared[n] = min((int(p) if p.isdigit() else 99 for p in pads), default=99)
            else:
                ways = {o for _p, k, _t, _a, o in m.dev_pins(q)[0] if k == n}
                if ways & {(1, 0), (-1, 0)}:
                    self.side[n] = "L" if (1, 0) in ways else "R"

    def _clocks(self):
        """The two pins of a crystal stand together: ``self.after`` puts one under the other."""
        for osc in self.m.osc.values():
            if osc.chip != self.ref:
                continue
            a, b = sorted(osc.pins, key=self._rank)
            if self.side[a] != self.side[b]:
                self.side[a] = self.side[b] = "L"
                self.why[a] = self.why[b] = "its crystal stands between two neighbour pins"
            self.after[b] = a

    # --- the order
    def _pull(self, n):
        """-1 for a signal that only pulls up, 1 for a net that hangs to ground, else 0."""
        far = {self.m.cls.get(k) for k in self._far(n)}
        return 1 if "G" in far else -1 if "P" in far and self.m.cls[n] == "S" else 0

    def _rank(self, n):
        """Place of a net on its side, from the top."""
        if n in self.shared:
            return (2.5, f"{self.shared[n]:03d}")
        if self.own.get(n, " ")[0] == self.side[n]:  # below the signals that are known
            return (2.8 if self.side[n] == "L" else 5.5, f"{self.own[n][1] + 1000:09.3f}")
        if self.side[n] == "L":
            if n in self.inputs:
                return (0, n)
            return ({"out": 1, "supply": 4}.get(self.role[n], 2 + self._pull(n)), n)
        u, does = n.upper(), self.pin_role[n]
        boot, switch = _BOOT.match(u) or "bootstrap" in does, _SWITCH.match(u) or "switch" in does
        if boot or switch:
            return (1 if boot else 2, n)
        rest = 3 if self.m.cls[n] == "P" else 4 if self.role[n] == "out" else 5
        return (0 if self._pull(n) < 0 else rest, n)

    def _strays(self, usual):
        """Note why a pin is not on its usual side."""
        for p in self.pads:
            n, side = self.net[p], _LETTER.get(usual.get(p))
            if n is None or side in (None, self.side[n]):
                continue
            why = self.why.get(n)
            if self.m.reading.pin(self.ref, p).confidence < _GUESS or not self.does[p]:
                why = "only the name of its net says what it does"
            elif not why and sum(k == n for k in self.net.values()) > 1:
                why = "it is tied to a pin that comes first"
            if why:
                self.m.strays[self.ref, p] = why

    def _box(self):
        reading, usual = self.m.reading, self.m.reading.sides(self.ref)
        names = {p: name for p in self.pads if (name := reading.name(self.ref, p))}
        lay = {s: [] for s in "LRUD"}
        below = {a: b for b, a in self.after.items()}
        order = [n for n in sorted(self.mine, key=self._rank) if n not in self.after]
        for n in [k for first in order for k in (first, below.get(first)) if k]:
            s = self.side[n]
            pads = [p for p in self.pads if self.net[p] == n]
            if s in "LR":
                pads.sort(key=lambda p: (_LEAD.get(self.does[p], 1), _padkey(p)))
            else:
                pads.sort(key=_padkey)
            lay[s] += [(p, n) for p in pads]
        self._strays(usual)
        bare = not any(self.net.values())
        for p in self.pads:  # a named pin without a net is shown, with its cross, below the others
            if self.net[p] is None and (bare or (names.get(p) and self.does[p] != "nc")):
                side = _LETTER.get(usual.get(p), "")
                if side not in ("L", "R"):
                    side = "R" if len(lay["R"]) < len(lay["L"]) else "L"
                lay[side].append((p, None))
        value = self.m.d.parts[self.ref].value
        return BoxPlan(self.ref, value, self.pads, *(lay[s] for s in "LRUD"), names=names,
                       types=reading.types.get(self.ref))  # fmt: skip
