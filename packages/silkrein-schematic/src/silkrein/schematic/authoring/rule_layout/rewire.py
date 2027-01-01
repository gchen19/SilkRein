"""Wires in the place of names, once every part has its place.

The search gives a net its name where a wire is dear between two columns. On the finished sheet
there is often free ground for that wire all the same, and the owner prefers it to a name. So
every net that names alone join is tried once more: each loose piece gets the cheapest wire to the
rest of its net, round the bodies, the pins and the texts. The names go when all of the net is
wired; a net that stays in pieces keeps its names, but its pull-ups are wired to one of its pins
(O6), and pins that look at each other are wired straight. Nets that names join together, between
the same chips and connectors, are wired together or not at all: half a bundle by name is harder
to read than either. The bundles that have their names at the pins (O7) stay so.
"""

from __future__ import annotations

import copy
import itertools
from collections import defaultdict

from .board_names import longest_run, name_board_nets
from .buses import BUS_MIN, no_member
from .by_name import of_connectors
from .captions import captions, text_faults
from .connectivity import netcheck
from .counts import crossing, metrics
from .grid import G
from .held import _prune
from .held_ways import CROSSING, CannotHoldError, Ground, grid_points, pieces, route
from .loops import drop_idle
from .open_back import ROUND, behind_headers
from .paint import tidy
from .pulls import pulls
from .scene import Scene
from .split_nets import HALF, real
from .values import natural

CROSSED = 2  # other wires that the new wires of one bundle may cross together
STRAIGHT = 3  # and a wire straight from pin to pin alone
LONG = 90  # grid steps it may be long
SHORT = 30  # and in the place of a name that spares the reader a wire
MORE = 60  # and by so much it may cost more than the straight way
BESIDE = 6  # wires that one may cross whose bundle is wired without it, however long it is
_HARD = ("body_overlap", "wire_on_foreign_pin", "wire_through_body", "glyph_on_body")


def wire_named(d, m, short=frozenset()):
    """Wire what the names on the sheet join where a wire costs little; the nets that are in one
    piece now. The nets of ``short`` have their names for the reader's sake (:mod:`.digital`): only
    a short wire that crosses nothing takes their place."""
    done = set()
    for nets, beside in _bundles(d, m):
        trial = _copy(d)
        told = short & set(nets)
        if not _all_joined(trial, nets, beside) or not all(_is_short(trial, n) for n in told):
            trial = _copy(d)
            wired = [_pulled(trial, m, n) | (n not in told and _facing(trial, n)) for n in nets]
            if not any(wired):
                continue
        if _settled(trial, m, nets) and not _worse(d, trial):
            d.wires, d.labels, d.text = trial.wires, trial.labels, trial.text
            done |= {n for n in nets if len(_pieces(d, n)) < 2}
    return done


def _copy(d):
    out = copy.copy(d)
    out.wires, out.labels, out.text = list(d.wires), list(d.labels), dict(d.text)
    out.buses, out.bus_entries = list(d.buses), list(d.bus_entries)
    return out


def _settled(d, m, nets):
    """Tidy the sheet after new wires; ``False`` when a net came out wrong."""
    tidy(d)
    drop_idle(d)
    tidy(d)
    if any(len(_pieces(d, n)) < 2 for n in nets):
        name_board_nets(d, m, Scene)
    _name_outputs(d, m, nets)
    captions(d, m)
    return not netcheck(d)


def _name_outputs(d, m, nets):
    """An output that nothing here reads keeps its name, also where a wire joined its pins."""
    for net in nets:
        if "~" + net in m.nodes and not any(x[0] == net for x in d.labels) \
                and (at := longest_run(d, Scene(d), net, net)):  # fmt: skip
            d.label(net, *at)


def _worse(before, after):
    """Is there a fault on the sheet now that was not there?"""
    if len(behind_headers(after, ROUND)) > len(behind_headers(before, ROUND)):
        return True
    old, new = metrics(before), metrics(after)
    return text_faults(new) > text_faults(old) or any(
        len(new.get(k, ())) > len(old.get(k, ())) for k in _HARD)  # fmt: skip


# --- which nets ---------------------------------------------------------------


def in_pieces(d, nets):
    """Those of these nets that no wire holds together."""
    return {n for n in nets if len(_pieces(d, n)) > 1}


def joined_by_name(d, m):
    """The signals that names alone join. A net that runs through a part keeps the names on both
    sides of it, and one on a bus or with a symbol is no question of names."""
    shown = {n for n, *_ in d.powers} | {n for ns, *_ in d.buses for n in ns}
    shown |= {real(n) for n in m.nodes_of if n.endswith(HALF)}
    nets = {n for n in d.net_of.values() if m.c(n) == "S"} - shown
    return in_pieces(d, nets)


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


def _bundles(d, m):
    """``[(nets that names alone join, is most of their bundle wired?)]``, those between the
    same parts together, a single net first. The turn of a chain is always worth its wire."""
    named, wired = defaultdict(list), defaultdict(int)
    loose = joined_by_name(d, m)
    stay = m.at_pins | {n for _pair, ns in named_bundles(d, m) for n in ns}
    stay |= of_connectors(m)
    for n in sorted({n for n in d.net_of.values() if m.c(n) == "S"} - stay):
        ends = frozenset(r for r, _p in m.nodes_of[n] if r in m.dev)
        if n in loose:
            named[ends].append(n)
        else:
            wired[ends] += 1
    order = sorted(named, key=lambda k: (len(named[k]), named[k]))
    return [(named[k], (len(k) > 1 and wired[k] > len(named[k])) or m.reading.folds >= {*named[k]})
            for k in order]  # fmt: skip


def _pins(d, net):
    return {q.at: q for r in d.parts for q in d.pins(r) if q.net == net}


def _pieces(d, net):
    """The points of the net in pieces that wires join, those with a pin."""
    tips = set(_pins(d, net))
    found = pieces([(a, b) for n, a, b in d.wires if n == net], (), tips)
    return [g for g in found if g & tips]


# --- the wires ----------------------------------------------------------------


def _all_joined(d, nets, beside):
    """Take the names of the nets off and wire all of them. False when that costs too much."""
    before = sum(len(_crossed(d, n)) for n in nets)
    most = BESIDE if beside else CROSSED
    return all(
        _joined(d, n, beside) and sum(len(_crossed(d, k)) for k in nets) - before <= most
        for n in nets
    )


def _crossed(d, net):
    """The wires that those of the net cross."""
    own = [(a, b) for n, a, b in d.wires if n == net]
    return [n for n, a, b in d.wires if n != net for leg in own if crossing(*leg, a, b)]


def _joined(d, net, beside):
    d.labels = [x for x in d.labels if x[0] != net]
    _prune(d, net)
    while len(found := _pieces(d, net)) > 1:
        near = min(found, key=lambda g: (len(g), min(g)))
        way = _way(d, net, near, [g for g in found if g is not near], beside)
        if not way:
            return False
        d.wire(net, *way)
    return True


def _is_short(d, net):
    """Is the wire of the net short, and does it cross no other?"""
    long = sum(_apart(a, b) for n, a, b in d.wires if n == net)
    return long <= SHORT * G and not _crossed(d, net)


def _pulled(d, m, net):
    """Wire each pull-up and pull-down that only a name joins to ``net`` to one of its pins; the
    name that stood there goes, for the wire leads to another one."""
    done = False
    for ref in sorted(r for r, n in pulls(m).items() if real(n) == net):
        tips = {q.at for q in d.pins(ref) if q.net == net}
        devs = {q.at for q in _pins(d, net).values() if q.ref in m.dev}
        found = _pieces(d, net)
        mine = next(g for g in found if g & tips)
        others = [g for g in found if g & devs]
        if mine & devs or not others:
            continue
        before = d.wires, d.labels
        d.labels = [x for x in d.labels if x[0] != net or x[1] not in mine]
        d.wires = [w for w in d.wires if w[0] != net or w[1] not in mine]
        kept = [w for w in before[0] if w[0] == net and w[1] in mine]
        # its own wires stay where it hangs together with other parts
        if len({q.ref for p, q in _pins(d, net).items() if p in mine}) > 1:
            d.wires += kept
        mine = next(g for g in _pieces(d, net) if g & tips)
        way, had = _way(d, net, mine, others, False), len(_crossed(d, net))
        if way:
            d.wire(net, *way)
        if way and len(_crossed(d, net)) - had <= CROSSED:
            done = True
        else:
            d.wires, d.labels = before
    return done


def _facing(d, net):
    """Wire the names of the net that look at each other in one row straight, also over a few other
    wires. One of the two names stays, for the net has more pieces."""
    done = False
    mine = [x for x in d.labels if x[0] == net]
    right, left = ([x for x in mine if x[2] == way] for way in ("right", "left"))
    for one, two in itertools.product(sorted(right), sorted(left)):
        (x0, y0), (x1, y1) = one[1], two[1]
        if y0 != y1 or x0 >= x1 or two not in d.labels:
            continue
        ground = Ground(d, net)
        steps = itertools.pairwise(sorted(grid_points(one[1], two[1])))
        if ground.may_end(two[1]) and None not in [ground.cost(a, b) for a, b in steps]:
            before = len(_crossed(d, net))
            d.wire(net, one[1], two[1])
            if len(_crossed(d, net)) - before > STRAIGHT:
                d.wires.pop()
                continue
            d.labels.remove(two)
            done = True
    return done


def _way(d, net, piece, others, beside):
    """The points of the cheapest wire from a piece of the net to one of the ``others``; none when
    it is too long or too dear."""
    goals, pins = {p for g in others for p in g}, _pins(d, net)
    legs = [(a, b) for n, a, b in d.wires if n == net and a in goals]
    straight = min(_apart(p, q) for p in piece for q in goals) / G
    starts = {p: pins[p].out if p in pins else None for p in piece}
    most = straight + MORE + (CROSSING * BESIDE if beside else 0)
    try:
        way, _cost = route(d, Ground(d, net), starts, goals, legs, most)
    except CannotHoldError:  # a pin beside the grid
        return []
    return way if beside or sum(_apart(*s) for s in itertools.pairwise(way)) <= LONG * G else []


def _apart(p, q):
    return abs(p[0] - q[0]) + abs(p[1] - q[1])
