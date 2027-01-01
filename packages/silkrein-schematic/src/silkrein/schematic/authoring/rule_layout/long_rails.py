"""A supply or a ground whose wire runs far across the sheet to the next group of parts gets a
symbol at each of the two instead (O2: "1 symbol at each group is fine").

The rail inside a group stays whole. Which parts are one group is what :mod:`.rail_groups` says,
and the caller asks the owner's rules before and after: a cut that breaks one is taken back, and
so is one after which the sheet has more faults.
"""

from __future__ import annotations

import itertools

from .connectivity import netcheck
from .grid import G, boxes_overlap, on_segment, point
from .loops import idle, wire_paths
from .own_ground import OwnGround, bypass
from .scene import box_hit

LONG = 20  # grid steps, 25.4 mm: from here on a wire between two groups is a symbol instead
_TURN = 4  # steps that a symbol lying on its side is worth less than an upright one
_STUBS = (1, 2, 3, 4, 5, 7)  # steps of wire a new symbol may stand away from its piece
_MOST = 8  # cuts of one net
_OFF = 0.6  # mm between a wire with its dots and the number of a pin


def split_long_rails(d, m, scene, worse, long=LONG) -> bool:
    """Take the long wires between groups out, the longest first, and every wire that joins the
    grounds of two chips' capacitors. ``worse(d)`` gives numbers of which none may rise. True when
    one went.

    What is long is measured before a bar comes up to its parts, which makes the wire to the next
    group shorter as well. Then those cuts get a try that go only with a bar that came up."""
    done, marks = False, None  # what ``worse`` says of the sheet as it is
    nets = {n for n, *_ in d.powers if m.c(n) in ("P", "G")}
    for net in sorted(nets, key=lambda n: (m.c(n) == "G", n)):  # who shares a ground shows last
        rail, ends = (net, m.below(net), bypass(m)), []
        for lift in (False, True):
            if lift and ends:
                marks = _lifted(d, scene, rail, ends, (worse, marks))
            for _ in range(_MOST):
                shared = _shared(d, rail)
                runs = [(p, shared if size < long else None) for size, p in _runs(d, net)
                        if size >= long or shared]  # fmt: skip
                if runs and marks is None:
                    marks = worse(d)
                now, run = next(((n, r[0]) for r in runs
                                 if (n := _cut(d, scene, rail, r, (worse, marks), lift))),
                                (None, None))  # fmt: skip
                if now is None:
                    break
                done, marks = True, now
                ends += [run[0], run[-1]]
    return done


def _lifted(d, scene, rail, ends, marks):
    """Bring the bars of the pieces with these ``ends`` up to their parts, each where nothing gets
    worse by it. Gives what speaks against the sheet then."""
    worse, was = marks
    for end in ends:
        save = list(d.wires), list(d.powers)
        _draw_in(d, scene, rail, _reach([w[1:] for w in d.wires if w[0] == rail[0]], end))
        if (d.wires, d.powers) != save:
            now = worse(d)
            if all(a <= b for a, b in zip(now, was, strict=True)):
                was = now
            else:
                d.wires, d.powers = save
    return was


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


def _cut(d, scene, rail, run, marks, lift=False):
    """Take one run out and see that each side has a symbol; as it was where that fails.
    ``rail``: the net, whether it is a supply under ground, and the capacitors of
    :class:`.own_ground.OwnGround`. ``run``: its points, and, for a short one, the number that
    :func:`_shared` has to come under. ``marks``: the function that says what speaks against the
    sheet, and what it says now. With ``lift`` the bars of both sides come up to their parts. Gives
    what it says then, or ``None``."""
    net, (run, shared), (worse, was) = rail[0], run, marks
    joined, save, tried = netcheck(d), (list(d.wires), list(d.powers)), None
    gone = {frozenset(w) for w in itertools.pairwise(run)}
    kept = [w for p in wire_paths(d, net) for w in itertools.pairwise(p)
            if frozenset(w) not in gone]  # fmt: skip
    sides = [_reach(kept, end) for end in (run[0], run[-1])]
    if run[-1] in sides[0] or _taps_off(d, rail, sides):
        return None
    for easy in (True, False):  # the place with most room for a symbol, and then the nearest one
        d.wires = [w for w in save[0] if w[0] != net] + [(net, *w) for w in kept]
        d.powers = [g for g in save[1] if g[0] != net or g[1] not in run[1:-1]]
        if _symbols(d, scene, rail, sides, (shared, easy)) and not idle(d, net):
            for end in (run[0], run[-1]) if lift else ():  # its symbol may have a wire by now
                _draw_in(d, scene, rail, _reach([w[1:] for w in d.wires if w[0] == net], end))
            if tried != (d.wires, d.powers):
                tried = list(d.wires), list(d.powers)
                now, apart = worse(d), shared is None or _shared(d, rail) < shared
                if apart and netcheck(d) <= joined \
                        and all(a <= b for a, b in zip(now, was, strict=True)):  # fmt: skip
                    return now
    d.wires, d.powers = save
    return None


def _taps_off(d, rail, sides):
    """Would the feedback pin of a regulator lose its wire to the supply it watches? It keeps that,
    however long (O5)."""
    pins, watching = _pins(d, rail[0]), getattr(rail[2], "watching", ())
    on = [[q for at, q in pins.items() if at in side] for side in sides]
    return any(qs and all((q.ref, q.num) in watching for q in qs) for qs in on)


def _draw_in(d, scene, rail, side):
    """Bring the bar of a piece up to its parts, where it lay further out for the sake of what the
    cut took off it: the leads to it get shorter and nothing else moves. It keeps off the numbers
    of the pins and off the level wires of its own net."""
    net, down = rail[0], 1 if rail[1] or d.is_ground(rail[0]) else -1
    mine = [w for w in d.wires if w[0] == net and w[1] in side]
    low = max((y * down for w in mine for _x, y in w[1:]), default=0) * down
    bar = [w for w in mine if w[1][1] == w[2][1] == low]
    leads = [w for w in mine if w not in bar and low in (w[1][1], w[2][1])]
    glyphs = [g for g in d.powers if g[0] == net and g[1] in side and g[1][1] == low]
    feet = {w[1][0]: w[1] if w[2][1] == low else w[2] for w in leads}
    held = {*feet, *(g[1][0] for g in glyphs)}
    if not feet or not {x for w in bar for x, _y in w[1:]} <= held \
            or any(at in side and at[1] == low for at in _pins(d, net)):  # fmt: skip
        return
    save = list(d.wires), list(d.powers)
    d.wires = [w for w in d.wires if w not in bar and w not in leads]
    d.powers = [g for g in d.powers if g not in glyphs]
    first, clear = max(y * down for _x, y in feet.values()), scene(d)
    at = _pins(d, net)
    numbers = [b for r in {at[p].ref for p in feet.values() if p in at} for b in d.number_boxes(r)]
    others = [w for w in d.wires if w[0] == net and w[1][1] == w[2][1]]
    for k in range(round((low * down - first) / G)):
        y = point((0, (first + k * G) * down))[1]
        new = [(net, at, (x, y)) for x, at in feet.items() if at[1] != y]
        level = [(net, (a[0], y), (b[0], y)) for _n, a, b in bar]
        touch = {p for w in (*new, *level) for p in w[1:]}
        moved = [(net, (g[1][0], y), g[2]) for g in glyphs]
        if all(clear.free(net, a, b, touch=touch) for _n, a, b in level) \
                and not any(_close(w, o) for w in level for o in others) \
                and not any(box_hit(*w[1:], b, _OFF) for w in level for b in numbers) \
                and all(clear.glyph_ok(g) for g in moved):  # fmt: skip
            d.wires += new + level
            d.powers += moved
            return
    d.wires, d.powers = save


def _close(one, two):
    """Do two level wires run side by side, a step apart or less?"""
    (_n, a, b), (_m, c, e) = one, two
    return abs(a[1] - c[1]) < 1.5 * G and \
        max(min(a[0], b[0]), min(c[0], e[0])) < min(max(a[0], b[0]), max(c[0], e[0]))  # fmt: skip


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


def _symbols(d, scene, rail, sides, how):
    """Give each side a symbol, where it has none. A side with no pin on it goes, symbol and all.
    ``how``: first not None where the cut is there to part two groups of capacitors, then whether
    a place with room comes before a near one."""
    net, (shared, easy) = rail[0], how
    pins = _pins(d, net)
    for side in sides:
        mine = [g for g in d.powers if g[0] == net and g[1] in side]
        if not side & set(pins):
            d.powers = [g for g in d.powers if g not in mine]
            d.wires = [w for w in d.wires if w[0] != net or w[1] not in side]
        elif not mine and not (_to_the_row(d, scene, rail, side, pins, shared is not None)
                               or _put(d, scene, rail, side, pins, easy)):  # fmt: skip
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


def _put(d, scene, rail, side, pins, easy=True):
    """Hang a symbol on this piece of the net, at the nearest place that is free: with ``easy``
    first of all one where it is not :func:`_squeezed`."""
    best = None
    for _cost, wire, glyph in _places(d, *rail[:2], side, pins):
        if wire and not scene(d).free(rail[0], *wire, touch=(wire[0],)):
            continue
        save = list(d.wires)
        if wire:
            d.wires.append((rail[0], *wire))
        sc = scene(d)
        if sc.glyph_ok(glyph):
            tight = _squeezed(d, sc, glyph) if easy else 0
            if best is None or tight < best[0]:
                best = tight, list(d.wires), glyph
        d.wires = save
        if best and not best[0]:
            break
    if best:
        d.wires = best[1]
        d.powers.append(best[2])
    return bool(best)


def _squeezed(d, sc, glyph):
    """What crowds a symbol that has room: the cross of an open pin, a wire of its own net beside
    the one it stands on, and the wire of another at its name."""
    net, at, _turn = glyph
    body, *name = d.glyph_boxes(*glyph)
    own = [w[1:] for w in d.wires if w[0] == net and not on_segment(at, *w[1:])]
    return sum((
        any(boxes_overlap(a, b) for a in (body, *name) for b in sc.crosses),
        any(box_hit(*w, a, 0.1) for w in own for a in (body, *name)),
        any(box_hit(*w[1:], a) for w in d.wires if w[0] != net for a in name),
    ))  # fmt: skip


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
