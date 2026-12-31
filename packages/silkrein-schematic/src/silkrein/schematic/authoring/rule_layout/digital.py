"""Digital signals go by name once a sheet of wires is hard to follow (owner, 2026-12-29).

"If wiring is this complicated for digital traces between chips, it is preferred to use net labels."
"Wiring helps in the context of analog components." So a sheet keeps its wires as long as they can
be followed. Past that, the long and the much-crossed signals between chips and connectors get their
names at the pins, and so does the rest of a bundle of which half would. What makes a circuit work
stays wired: a signal on a transistor, a relay, an amplifier, a regulator, an optocoupler or a small
sensor is none of these.

The limits come from 20 sheets of 17 to 33 parts that the owner rated. The seven accepted ones have
0 to 8 crossings and at most 3 long wires; the six where names were asked for have 11 to 58
crossings and 4 to 9 long wires.

Where a short search already leaves a tangle, no long one makes a sheet of wires that can be
followed: the names are there from the start (:func:`at_once`), and the search has an easy sheet.

A signal that nobody named needs a name first. It gets that of the pin it is there for, with the
part: ``U2_RESET``. :class:`NamesWantedError` asks for it, and the sheet is read again.
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from dataclasses import replace

from .arrange import again, first, sheet_spec
from .cost import name_price
from .counts import crossing
from .net_use import is_auto_name
from .paint import draw_solution, tidy
from .sheet import Drawing
from .signal_names import behind, names_for, renamed, signals
from .split_nets import real

CROSSINGS = 10  # a sheet with so many is hard to follow
LONG_WIRES = 4  # and one with so many long wires between chips and connectors
LONG = 100.0  # millimetres of wire that make one long
NOT_SHORT = 50.0  # and on a sheet that goes by name anyway
CROSSED = 3  # wires that cross one, and it is hard to follow by itself
SHARE = 0.25  # of the effort of the first search goes into the one with names
ROUNDS = 3
#: Drawings of the short search, and the crossings it leaves on a sheet that stays hard to follow.
#: Of 111 open circuits 12 had 44 or more, and between 13 and 66 after the whole search. The next
#: one had 21.
SHORT = 600
TANGLED = 40


class NamesWantedError(Exception):
    """``nets``: the signals that are to go by name; ``names``: ``{net: name}`` for those of them
    that have none. A net of ``nets`` has its new name already. The sheet is read again, as one that
    goes by name (:mod:`.by_name`)."""

    def __init__(self, nets, names):
        super().__init__("signals without a name are to go by name")
        self.nets, self.names = renamed(nets, names), names


def short_search(task):
    """The arrangement a search of a second or two finds, ``None`` when there is no time."""
    return None if task.ended() else first(replace(task, max_evals=min(SHORT, task.max_evals)))


def at_once(task, best):
    """``(nets, names)`` as in :class:`NamesWantedError` for a sheet that a short search leaves in a
    tangle, the arrangement ``best``; nothing for any other."""
    if best is None:
        return frozenset(), {}
    wires, crossings = _wires(best)
    if crossings < TANGLED or task.stop.why:
        return frozenset(), {}
    nets = _to_name(best, wires, crossings, task.cut | best.m.at_pins)
    names = names_for(best.m, {n for n in nets if is_auto_name(real(n))})
    return renamed(nets, names), names


def by_name(task, best):
    """The arrangement with names for the digital signals that make the sheet ``best`` hard to
    follow; ``best`` itself where it is easy, or where the names do not make it easier."""
    for _round in range(ROUNDS):
        wires, crossings = _wires(best)
        nets = _to_name(best, wires, crossings, task.cut | best.m.at_pins)
        if not nets or task.ended():
            break
        fresh = {n for n in nets if is_auto_name(real(n))}
        if fresh or best.m.reading.alone is None:  # the first names change more than their wires
            raise NamesWantedError(best.named | nets, names_for(best.m, fresh))
        price = sum(name_price(best.m, n, r) for n in nets for r in signals(best.m)[n])
        got = again(task, best, best.named | nets, SHARE, -2 * price)
        if got is best:
            break
        best = got
    return best


def _to_name(a, wires, crossings, done):
    """The signals to name on this sheet, none where it is easy to follow. Those of ``done`` go by
    name already."""
    on = {n: rs for n, rs in signals(a.m).items()
          if n in wires and n not in a.named and real(n) not in done}
    named = a.m.reading.alone is not None
    long = {n for n in on if wires[n][0] > LONG}
    if named:  # its resistor may stand at either end
        half = behind(a.m, on)
        long = {n for n in on if wires[n][0] + wires.get(half.get(n), (0,))[0] > NOT_SHORT}
    if not named and crossings < CROSSINGS and len(long) < LONG_WIRES:
        return frozenset()
    hard = long | {n for n in on if wires[n][1] >= CROSSED}
    bundles = defaultdict(set)
    for n, rs in on.items():
        bundles[rs].add(n)
    for ns in bundles.values():
        if 2 * len(ns & hard) >= len(ns) and ns & hard:
            hard |= ns
    names = {k: names_for(a.m, {k}) for k in hard if is_auto_name(real(k))}
    return frozenset(hard - {k for k, said in names.items() if not said})


def _wires(a):
    """``({net: (millimetres, wires that cross it)}, crossings)`` of an arrangement."""
    long, crossed, total = defaultdict(float), defaultdict(int), 0
    for sv, s in zip(a.svs, a.sols, strict=True):
        d = Drawing(sheet_spec(a.m, a.sols), kinds=a.m.reading.kinds)
        draw_solution(d, sv, s, 0, 0, defaultdict(list))
        tidy(d)
        for n, p, q in d.wires:
            long[n] += abs(p[0] - q[0]) + abs(p[1] - q[1])
        for (n, *one), (k, *two) in itertools.combinations(d.wires, 2):
            if n != k and crossing(*one, *two):
                crossed[n] += 1
                crossed[k] += 1
                total += 1
    return {n: (w, crossed[n]) for n, w in long.items()}, total


def stay_named(m, named):
    """The digital signals among those that names join: only a short wire takes their place."""
    return {real(n) for n in signals(m) if real(n) in {real(k) for k in named}}
