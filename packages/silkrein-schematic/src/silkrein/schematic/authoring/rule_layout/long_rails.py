"""A supply or a ground whose wire runs far across the sheet to the next group of parts gets a
symbol at each of the two instead (O2: "1 symbol at each group is fine").

The rail inside a group stays whole. Which parts are one group is what :mod:`.rail_groups` says,
and the caller asks the owner's rules before and after: a cut that breaks one is taken back, and
so is one after which the sheet has more faults.
"""

from __future__ import annotations

import itertools

from .connectivity import netcheck
from .grid import G, on_segment, point
from .loops import idle, wire_paths
from .own_ground import OwnGround, bypass

LONG = 20  # grid steps, 25.4 mm: from here on a wire between two groups is a symbol instead
_TURN = 4  # steps that a symbol lying on its side is worth less than an upright one
_STUBS = (1, 2, 3, 4, 5, 7)  # steps of wire a new symbol may stand away from its piece
_MOST = 8  # cuts of one net


def split_long_rails(d, m, scene, worse, long=LONG) -> bool:
    """Take the long wires between groups out, the longest first, and every wire that joins the
    grounds of two chips' capacitors. ``worse(d)`` gives numbers of which none may rise. True when
    one went."""
    done, marks = False, None  # what ``worse`` says of the sheet as it is
    nets = {n for n, *_ in d.powers if m.c(n) in ("P", "G")}
    for net in sorted(nets, key=lambda n: (m.c(n) == "G", n)):  # who shares a ground shows last
        rail = net, m.below(net), bypass(m)
        for _ in range(_MOST):
            shared = _shared(d, rail)
            runs = [(p, shared if size < long else None) for size, p in _runs(d, net)
                    if size >= long or shared]  # fmt: skip
            if runs and marks is None:
                marks = worse(d)
            now = next((n for r in runs if (n := _cut(d, scene, rail, r, (worse, marks)))), None)
            if now is None:
                break
            done, marks = True, now
    return done


def _pins(d, net):
    return {q.at: q for r in d.parts for q in d.pins(r) if q.net == net}


def _shared(d, rail):
    """How many pairs of capacitors that do not belong together a wire of this ground joins."""
    return sum(len(a) * len(b) for groups in OwnGround(d, rail[2]).mixed(rail[0])
               for a, b in itertools.combinations(groups, 2))  # fmt: skip


def _runs(d, net):
    """The runs of wire from one pin or fork of the net to the next, or to its symbol at the end:
    ``[(steps, [point, ...])]``, the longest first."""
    sized = [(sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in itertools.pairwise(p)) / G, p)
             for p in wire_paths(d, net)]  # fmt: skip
    return sorted(sized, key=lambda t: (-t[0], t[1]))


def _cut(d, scene, rail, run, marks):
    """Take one run out and see that each side has a symbol; as it was where that fails.
    ``rail``: the net, whether it is a supply under ground, and the capacitors of
    :class:`.own_ground.OwnGround`. ``run``: its points, and, for a short one, the number that
    :func:`_shared` has to come under. ``marks``: the function that says what speaks against the
    sheet, and what it says now. Gives what it says then, or ``None``."""
    net, (run, shared), (worse, was) = rail[0], run, marks
    joined, save = netcheck(d), (list(d.wires), list(d.powers))
    gone = {frozenset(w) for w in itertools.pairwise(run)}
    kept = [w for p in wire_paths(d, net) for w in itertools.pairwise(p)
            if frozenset(w) not in gone]  # fmt: skip
    d.wires = [w for w in d.wires if w[0] != net] + [(net, *w) for w in kept]
    d.powers = [g for g in d.powers if g[0] != net or g[1] not in run[1:-1]]
    sides = [_reach(kept, end) for end in (run[0], run[-1])]
    if run[-1] not in sides[0] and _symbols(d, scene, rail, sides, shared) and not idle(d, net):
        now, apart = worse(d), shared is None or _shared(d, rail) < shared
        if apart and netcheck(d) <= joined and all(a <= b for a, b in zip(now, was, strict=True)):
            return now
    d.wires, d.powers = save
    return None


def _reach(wires, start):
    """Every point that the wires join to this one, itself among them."""
    seen, todo = {start}, [start]
    while todo:
        p = todo.pop()
        for a, b in wires:
            if on_segment(p, a, b):
                new = {a, b} - seen
                seen |= new
                todo += new
    return seen


def _symbols(d, scene, rail, sides, shared):
    """Give each side a symbol, where it has none. A side with no pin on it goes, symbol and all.
    ``shared``: not None where the cut is there to part two groups of capacitors."""
    net = rail[0]
    pins = _pins(d, net)
    for side in sides:
        mine = [g for g in d.powers if g[0] == net and g[1] in side]
        if not side & set(pins):
            d.powers = [g for g in d.powers if g not in mine]
            d.wires = [w for w in d.wires if w[0] != net or w[1] not in side]
        elif not mine and not (_to_the_row(d, scene, rail, side, pins, shared is not None)
                               or _put(d, scene, rail, side, pins)):  # fmt: skip
            return False
    return True


def _to_the_row(d, scene, rail, side, pins, apart):
    """Join this piece to the next part in its row, whose pin points the same way from the same
    height: two capacitors side by side are one group, and want one rail, but not those of two
    chips. ``apart``: nor any wire that has those of two chips already."""
    net, down = rail[0], 1 if rail[1] or d.is_ground(rail[0]) else -1
    row = [(abs(a[0] - b[0]), a, b) for a, b in itertools.product(sorted(side), sorted(pins))
           if a in pins and b not in side and a[1] == b[1]
           and pins[a].out == pins[b].out == (0, down)]  # fmt: skip
    own_ground = OwnGround(d, rail[2])
    may = own_ground.alone if apart else own_ground.one_group
    for wide, a, b in sorted(row):
        if wide >= LONG * G:
            break
        if not may((a, b)):
            continue
        for k in range(3):
            ends = [point((x, a[1] + down * k * G)) for x in (a[0], b[0])]
            wires = [w for w in ((a, ends[0]), ends, (ends[1], b)) if w[0] != w[1]]
            sc, here = scene(d), [g for g in d.powers if g[0] == net]
            if all(sc.free(net, *w, here, (a, b, *ends)) for w in wires):
                d.wires += [(net, *w) for w in wires]
                return True
    return False


def _put(d, scene, rail, side, pins):
    """Hang a symbol on this piece of the net, at the best place that has room."""
    for _cost, wire, glyph in _places(d, *rail[:2], side, pins):
        if wire and not scene(d).free(rail[0], *wire, touch=(wire[0],)):
            continue
        save = list(d.wires)
        if wire:
            d.wires.append((rail[0], *wire))
        if scene(d).glyph_ok(glyph):
            d.powers.append(glyph)
            return True
        d.wires = save
    return False


def _places(d, net, below, side, pins):
    """``[(cost, wire to it or None, symbol)]``. A ground hangs from the lowest wire of its piece
    and a supply stands on the highest one; a pin on the side of a part gets a short level wire."""
    down, stands = 1 if below or d.is_ground(net) else -1, 180 if below else 0
    edge = max(y * down for _x, y in side)
    out = []
    for x, y in sorted(side):
        q = pins.get((x, y))
        way = q.out if q else None
        off = (edge - y * down) / G
        if way in (None, (0, down)):
            out.append((off, None, (net, (x, y), stands)))
            for k in _STUBS:
                at = point((x, y + down * k * G))
                out.append((off + k, ((x, y), at), (net, at, stands)))
        if way and way[0]:
            for k in _STUBS:
                at = point((x + way[0] * k * G, y))
                out.append((off + k, ((x, y), at), (net, at, stands)))
            turn = 90 if (way[0] > 0) == d.is_ground(net) else 270
            out.append((off + _TURN, None, (net, (x, y), turn)))
    return sorted(out, key=lambda t: (t[0], t[2]))
