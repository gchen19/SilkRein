"""Whose bypass capacitors may share one wire of a supply or a ground (O2, O4).

A row of bypass capacitors with one ground wire under it reads as the capacitors of one part. So
two capacitors share a wire where one supply wire leads to both, or where one chip has both, as the
regulator has the capacitor at its input and the one at its output. A supply that leads to one chip
only has the capacitors of that chip. The capacitors of two chips have symbols of their own (owner,
2026-12-30: "strange decap cascade for U9 U10 wherein GND is oddly shared between the two
components"), and none takes a wire to the supply pin of the chip next door. Capacitors of one
supply that no chip is known for are a group as well, and so are all that no wire joins to anything
(the bank of :func:`.paint.draw_bank`), whatever their supplies (owner, 2026-12-31: they "could be a
separate decap structure"). On a sheet that goes by name the ground wire of a chip with its
capacitor leads to no pin of another chip either; a smaller one keeps its drawn ground under all of
them.
"""

from __future__ import annotations

from collections import defaultdict
from typing import NamedTuple

from .connectivity import pieces, place
from .values import CHIPS

SHARED = "share a ground wire and serve no one chip"  # what the check of O4 says of such a wire


class _Cap(NamedTuple):
    """A capacitor, or a chip that stands for its pins on this piece of a rail."""

    ref: str
    net: str  # its supply, "" for a chip; "=bank" for a capacitor of the bank
    wire: tuple  # the piece of wire its supply end is on, or the chip
    chips: frozenset  # those it belongs to; the chip itself

    def beside(self, other):
        """Do the two belong together?"""
        if self.wire == other.wire:
            return True
        if self.chips or other.chips:
            return bool(self.chips & other.chips)
        return self.net == other.net


class OwnGround:
    """What each capacitor of ``serves``, ``{capacitor: its chip or None}``, is wired to in the
    drawing as it is now, the supply pins of the chips, and the ground pins of each chip that is in
    it as ``{chip: chip}``."""

    def __init__(self, d, serves):
        _on, find, _names = pieces(d)
        self._find, self._at = find, defaultdict(list)  # piece of a rail -> [_Cap]
        self._grounds = {}  # those of a ground -> its net
        chips, only = defaultdict(set), defaultdict(set)  # piece, and net -> the chips on it
        watching, bank = getattr(serves, "watching", ()), getattr(serves, "bank", ())
        for r in d.parts if serves else ():
            for q in d.pins(r) if d.kinds.get(r) in CHIPS else ():
                if q.net and not d.is_ground(q.net):
                    only[q.net].add(r)
                    if (r, q.num) not in watching:
                        chips[find(place(q.at))].add(r)
        for wire, on in sorted(chips.items()):
            self._at[wire] += [_Cap(r, "", (r,), frozenset({r})) for r in sorted(on)]
        for c, who in sorted(serves.items()):
            ends = [q for q in d.pins(c) if q.net]
            foot = [q for q in ends if d.is_ground(q.net)]
            live = [q for q in ends if not d.is_ground(q.net)]
            if c == who:  # a chip
                for ground in {find(place(q.at)) for q in foot}:
                    self._at[ground].append(_Cap(c, "", (c,), frozenset({c})))
            elif len(foot) == len(live) == 1:
                wire, ground = (find(place(q.at)) for q in (live[0], foot[0]))
                near = chips[wire] | {who} - {None}
                if not near and len(only[live[0].net]) == 1:
                    near = only[live[0].net]
                net = "=bank" if c in bank else live[0].net
                cap = _Cap(c, net, wire, frozenset(near))
                self._at[wire].append(cap)
                self._at[ground].append(cap)
                self._grounds[ground] = foot[0].net

    def one_group(self, points):
        """May one wire join these places of a rail? The capacitors on it have to belong together,
        directly or over one between them. A wire that has two groups already takes one more of
        either."""
        on = [self._at[k] for k in {*map(self._piece, points)}]
        return _count(on) <= max((len(_groups(caps)) for caps in on), default=0)

    def alone(self, points):
        """Would one wire over these places have one group only?"""
        return _count([self._at[k] for k in {*map(self._piece, points)}]) < 2

    def mixed(self, net=None):
        """Each ground wire, of this net or of any, that joins the capacitors of two groups or
        more: ``[[[capacitor, ...], ...], ...]``."""
        on = [_groups(self._at[k]) for k, n in self._grounds.items() if net in (None, n)]
        return sorted(sorted(sorted(c.ref for c in g) for g in gs) for gs in on if len(gs) > 1)

    def _piece(self, point):
        return self._find(place(point))


def _count(pieces_):
    return len(_groups([c for caps in pieces_ for c in caps]))


def _groups(caps):
    """The capacitors in groups that belong together. Chips alone are one group."""
    if all(c.ref in c.chips for c in caps):
        return [caps] if caps else []
    out = []
    for cap in caps:
        mine = [g for g in out if any(cap.beside(c) for c in g)]
        out = [g for g in out if g not in mine] + [[cap, *(c for g in mine for c in g)]]
    return out


class Bypass(dict):
    """``{capacitor: the chip it is known or taken to serve, or None}``. ``watching``: the ``(chip,
    pad)`` that only watch a supply. The feedback pin of a regulator is no load of its output, so
    the wire to it may be the one of the capacitors there (O5; owner, 2026-12-31: "feedback of 5V
    is preferred"). ``bank``: the capacitors that no wire joins to anything. ``at_pin``: those that lie at the
    supply pin of an amplifier."""

    watching = frozenset()
    bank = frozenset()
    at_pin = frozenset()


def bypass(m):
    """The :class:`Bypass` of the capacitors that are there for a supply. On a sheet that goes by
    name each chip stands for its own ground pins."""
    out = Bypass({c: m.serves.get(c) for c in m.d.parts if m.reading.capacitor_role(c)})
    out.watching = frozenset(q for q, net in m.d.net_of.items()
                             if m.reading.role(*q) == "feedback" and not m.d.is_ground(net))
    out.bank = frozenset(c for c, *_ in m.bank)
    out.at_pin = frozenset(getattr(m, "pincap", {}).values())
    if m.reading.alone is not None:
        out.update({c: c for c in m.d.parts if m.d.kinds.get(c) in CHIPS})
    return out
