"""A bus for a bundle that ended up with names alone (O7).

The search draws a bus only between pins on the left and the right of the parts. A display or a
module with its pins along the bottom is then joined name by name, twenty times over. On the
finished sheet the bus can go to any side of a part, so such a bundle gets one here.
"""

from __future__ import annotations

import itertools
from collections import defaultdict

from .bus_names import name_buses
from .buses import BUS_MIN, natural, no_member
from .captions import captions
from .connectivity import netcheck
from .held import _prune
from .held_bus import _Bus
from .paint import tidy
from .rewire import _copy, _pieces, _pins, _worse, joined_by_name


def named_bundles(d, m):
    """``[(two parts, nets)]``: the bundles of :data:`.buses.BUS_MIN` or more signals between two
    chips or connectors that names join one by one, the largest first. Those are signals that
    somebody named (:func:`.buses.no_member`)."""
    pairs = defaultdict(list)
    for net in sorted(joined_by_name(d, m), key=natural):
        pins = _pins(d, net)
        for pair in itertools.combinations(sorted({q.ref for q in pins.values()} & set(m.dev)), 2):
            if any(m.is_q(r) for r in pair) or no_member(m, net):
                continue
            ends = [{p for p, q in pins.items() if q.ref == r} for r in pair]
            if not any(g & ends[0] and g & ends[1] for g in _pieces(d, net)):
                pairs[pair].append(net)
    big = [(pair, nets) for pair, nets in pairs.items() if len(nets) >= BUS_MIN]
    return sorted(big, key=lambda b: (-len(b[1]), b))


def bus_for_names(d, m):
    """Draw each such bundle as a bus where there is room for one; the nets that are on one now."""
    done, missed = set(), set()
    while bundle := next((b for b in named_bundles(d, m) if b[0] not in missed), None):
        pair, nets = bundle
        missed.add(pair)
        trial = _copy(d)
        if _drawn(trial, m, pair, nets) and not netcheck(trial) and not _worse(d, trial):
            d.wires, d.labels, d.text = trial.wires, trial.labels, trial.text
            d.buses, d.bus_entries = trial.buses, trial.bus_entries
            done |= set(nets)
    return done


def _first(d, net, tip, pins):
    """The first of the pins that a wire joins to this one on the same side of the part: one
    name is enough for them."""
    piece, mine = next(g for g in _pieces(d, net) if tip in g), pins[tip]
    return pins[min(p for p in piece & set(pins)
                    if (pins[p].ref, pins[p].out) == (mine.ref, mine.out))]  # fmt: skip


def _drawn(d, m, pair, nets):
    """Lead every pin of the bundle on the two parts to a new bus. False where one finds no
    way."""
    row = []
    for net in nets:
        pins = {p: q for p, q in _pins(d, net).items() if q.ref in pair}
        row += [q for p, q in pins.items() if q is _first(d, net, p, pins)]
        spots = {p for g in _pieces(d, net) if g & set(pins) for p in g}
        d.labels = [x for x in d.labels if x[0] != net or x[1] not in spots]
        _prune(d, net)
    line = _Bus(d, [], [], [d.body(r) for r in d.parts]).drawn(row)
    if not line or len(d.bus_entries) < len(row):
        return False
    tidy(d)
    d.buses.append((tuple(nets), line, None, "right"))
    name_buses(d)
    captions(d, m)
    return True
