"""Passes over a block the rule layout has drawn (#719), each from a note of the owner's critique
of stage B. A pass changes a drawing only where the engine's own ``Scene`` finds room; what it did
is counted in ``DONE``. Nets keep their pins: KiCad's netlist is compared after every run.

* ``names_not_buses``, ``short_stubs``: names at the pins in place of a bus and of long stubs;
* ``no_loose_names``: a name on a wire that touches no part is taken off;
* ``rail_symbols``: a supply that only a label would name gets its symbol;
* ``own_symbols``, ``symbols_at_their_pin``: no long wire to a supply or a ground, but one more symbol;
* ``straight_pulls``: a pull resistor whose wire turns back goes straight to its net's row;
* ``clear_of_names``: an upright wire close to a net name moves away from it;
* ``names_clear_of_ports``: a plain name that runs into the port of the next row stands further out;
* ``divider_notes``: a divider of a supply says what it gives.
"""
from __future__ import annotations

import collections
import copy
import itertools
import re

TAG = 2.286             # mm, the mark of an undriven input
LONG = 20               # grid steps from which a supply wire is worse than a second symbol
GUARD = re.compile("rotection|ESD")
DONE: collections.Counter = collections.Counter()
LAST: list = []         # the drawing as it went to the file
READERS: dict = {}      # net -> who measures it on another block or sheet: "U100 pin 16 (P0.27)"


def _pins(d):
    return [q for r in d.parts for q in d.pins(r)]


def _graph(d, net):
    """``{point: {neighbour point}}`` of the wires of a net, ended wherever something joins them."""
    from silkrein.schematic.authoring.rule_layout.emission import _split
    wires = [w for w in d.wires if w[0] == net]
    points = {p for _n, a, b in wires for p in (a, b)} | {q.at for q in _pins(d) if q.net == net}
    for p in sorted(points | {at for n, at, *_ in (*d.powers, *d.labels) if n == net}):
        wires = _split(wires, net, p)
    near = collections.defaultdict(set)
    for _n, a, b in wires:
        near[a].add(b)
        near[b].add(a)
    return near


def _reach(near, start):
    seen, todo = {start}, [start]
    while todo:
        new = near.get(todo.pop(), set()) - seen
        seen |= new
        todo += new
    return seen


def _rewired(d, net, near):
    """The wires with those of ``net`` as the graph has them, straight runs in one piece."""
    keep = {q.at for q in _pins(d) if q.net == net} | {at for n, at, *_ in (*d.powers, *d.labels) if n == net}
    near = {p: set(s) for p, s in near.items()}
    for p in sorted(near):
        if p in keep or len(near[p]) != 2:
            continue
        a, b = near[p]
        if a[0] == b[0] == p[0] or a[1] == b[1] == p[1]:
            near[a] = near[a] - {p} | {b}
            near[b] = near[b] - {p} | {a}
            near[p] = set()
    return [w for w in d.wires if w[0] != net] + sorted(
        (net, a, b) for a in near for b in near[a] if a < b)


def no_loose_names(d):
    """What is left where a stand-in for a port stood: wires and names that reach no part."""
    pins, on_bus = _pins(d), {n for ms, *_ in d.buses for n in ms}
    for net in sorted({n for n, *_ in (*d.wires, *d.labels)} - on_bus):
        near = _graph(d, net)
        fixed = {q.at for q in pins if q.net == net} | {at for n, at, *_ in d.powers if n == net}
        held = set().union(*(_reach(near, p) for p in fixed)) if fixed else set()
        loose = set(near) - held
        mine = [x for x in d.labels if x[0] == net]
        good = [x for x in mine if x[1] in held or any(_on(x[1], a, b) for a in held for b in near.get(a, ()))]
        if (loose or len(good) < len(mine)) and good:
            d.labels = [x for x in d.labels if x[0] != net] + good
            d.wires = _rewired(d, net, {p: s for p, s in near.items() if p in held})
            DONE["loose names taken off"] += len(mine) - len(good)


def _on(p, a, b):
    return min(a[0], b[0]) <= p[0] <= max(a[0], b[0]) and min(a[1], b[1]) <= p[1] <= max(a[1], b[1])


def _spots(d, net, points):
    """``[(cost, wire or None, glyph)]``: where a symbol of the net can stand at these points."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    ground, out = d.is_ground(net), []
    ways = {q.at: q.out for q in _pins(d) if q.net == net}
    up = 1 if ground else -1
    last = max(p[1] * up for p in points)
    for p in points:
        way = ways.get(p)
        inside = 0 if p[1] * up == last else 6      # a ground hangs from the lowest wire of its piece
        first = len(out)
        if way in (None, (0, up)):
            out.append((0 if way else 2, None, (net, p, 0)))
        for k in (2, 1, 3, 5, 7):
            if way is None or way == (0, up):
                q = point((p[0], p[1] + up * k * G))
                out.append((1 + k, (p, q), (net, q, 0)))
            if way and way[0]:
                q = point((p[0] + way[0] * k * G, p[1]))
                out.append((1 + k / 2, (p, q), (net, q, 0)))
        for side in ((way[0],) if way and way[0] else (-1, 1)):
            turn = (90 if side > 0 else 270) if ground else (270 if side > 0 else 90)
            out.append((4, None, (net, p, turn)))
        out[first:] = [(c + (inside if g[2] == 0 else 0), w, g) for c, w, g in out[first:]]
    return sorted(out, key=lambda t: (t[0], t[2][1]))


def _put(d, net, points, ports):
    """Give this piece of the net a symbol of its own, if there is room for one."""
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    for _cost, wire, glyph in _spots(d, net, sorted(points)):
        sc = Scene(d)
        if wire and not sc.free(net, *wire, touch=(wire[0],)):
            continue
        old = list(d.wires)
        if wire:
            d.wires = [*d.wires, (net, *wire)]
        names = [b for n, *_x, b in _name_boxes(d, ports) if n != net] + [b for _p, b in d.cross_boxes()]
        if Scene(d).glyph_ok(glyph) and not _in_wires(d, glyph) and not any(
                _over(b, x, -0.3) for b in d.glyph_boxes(*glyph) for x in names):
            d.powers = [*d.powers, glyph]
            return True
        d.wires = old
    return False


def _in_wires(d, glyph):
    """Does a wire run through the symbol, or right beside it? Its own point and lead may touch."""
    from silkrein.schematic.authoring.rule_layout.scene import _box_hit
    at = glyph[1]
    return any(_box_hit(a, b, bx, 0.3 if at not in (a, b) else -0.1) and not (n == glyph[0] and at in (a, b) and _outside(at, a, b, glyph, d))
               for n, a, b in d.wires for bx in d.glyph_boxes(*glyph))


def _outside(at, a, b, glyph, d):
    """Does the wire leave the symbol's point away from its drawing?"""
    x0, y0, x1, y1 = d.glyph_boxes(*glyph)[0]
    far = b if a == at else a
    mid = ((x0 + x1) / 2 - at[0], (y0 + y1) / 2 - at[1])
    return (far[0] - at[0]) * mid[0] + (far[1] - at[1]) * mid[1] <= 1e-6


def rail_symbols(d, rails, ports):
    """A supply drawn as a plain wire here and as a symbol elsewhere gets the symbol."""
    left = []
    for net in sorted({q.net for q in _pins(d)} & set(rails)):
        if any(n == net for n, *_ in d.powers):
            continue
        near, before = _graph(d, net), (list(d.wires), list(d.powers), list(d.labels))
        pins = {q.at for q in _pins(d) if q.net == net}
        done = all(_put(d, net, _reach(near, p), ports) for p in _one_each(near, pins))
        if not done:                    # no room on the wire: a symbol for each pin instead
            d.wires, d.powers = [w for w in before[0] if w[0] != net], list(before[1])
            done = all(_put(d, net, [p], ports) for p in sorted(pins))
        if done:
            d.labels = [x for x in d.labels if x[0] != net]
            DONE["rails named by a symbol"] += 1
        else:
            d.wires, d.powers, d.labels = before
            left.append(net)
    return left


def _one_each(near, points):
    out, seen = [], set()
    for p in sorted(points):
        if p not in seen:
            seen |= _reach(near, p)
            out.append(p)
    return out


def own_symbols(d, ports):
    """Take out long supply wires, one after the other, the longest first."""
    for net in sorted({n for n, *_ in d.powers}):
        for _ in range(8):
            if not any(_cut(d, net, chain, ports) for chain in _chains(d, net)):
                break
            DONE["long supply wires cut"] += 1


def symbols_at_their_pin(d, ports):
    """A symbol that serves one or two pins over long wires of its own comes to each pin."""
    from silkrein.schematic.authoring.rule_layout.grid import G
    for net in sorted({n for n, *_ in d.powers}):
        near = _graph(d, net)
        for pin in sorted({q.at for q in _pins(d) if q.net == net and near.get(q.at)}):
            reach = _reach(near, pin)
            size = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a in reach for b in near[a]) / 2 / G
            own = [g for g in d.powers if g[0] == net and g[1] in reach]
            pins = sorted({q.at for q in _pins(d) if q.net == net and q.at in reach})
            if len(pins) > 2 or size < (8 if len(pins) == 1 else LONG) or len(own) != 1 or any(n == net and at in reach for n, at, *_ in d.labels):
                continue
            before = list(d.wires), list(d.powers)
            d.wires = [w for w in d.wires if w[0] != net or w[1] not in reach]
            d.powers = [g for g in d.powers if g is not own[0]]
            if all(_put(d, net, [p], ports) for p in pins):
                near = _graph(d, net)
                DONE["symbols brought to their pin"] += 1
            else:
                d.wires, d.powers = before


def _chains(d, net):
    """The runs of wire between two pins or dots that are long; a bend counts against one."""
    from silkrein.schematic.authoring.rule_layout.grid import G
    near = _graph(d, net)
    fixed = {q.at for q in _pins(d) if q.net == net}        # a symbol on the way ends no run
    nodes = {p for p in near if p in fixed or len(near[p]) != 2}
    out = []
    for a in sorted(nodes):
        for step in sorted(near[a]):
            run = [a, step]
            while run[-1] not in nodes:
                run.append(next(p for p in near[run[-1]] if p != run[-2]))
            if run[-1] < a:
                continue
            bends = sum((p[0] == q[0]) != (q[0] == r[0]) for p, q, r in zip(run, run[1:], run[2:]))
            length = sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in itertools.pairwise(run)) / G
            if length >= (LONG if bends else LONG + 2):
                out.append((length, run))
    return [run for _l, run in sorted(out, reverse=True)]


def _cut(d, net, run, ports):
    near = _graph(d, net)
    for a, b in itertools.pairwise(run):
        near[a].discard(b)
        near[b].discard(a)
    sides = [_reach(near, run[0]), _reach(near, run[-1])]
    if run[-1] in sides[0]:
        return False                    # a ring: the rest still joins both ends
    pins = {q.at for q in _pins(d) if q.net == net}
    own = {at for n, at, *_ in d.powers if n == net}
    if not all(s & pins for s in sides) or _parts_a_row(d, net, *sides):
        return False
    before = list(d.wires), list(d.powers)
    d.powers = [g for g in d.powers if g[0] != net or g[1] not in run[1:-1]]
    d.wires = _rewired(d, net, near)
    # an end that nothing holds any more goes too
    if all(s & own or _put(d, net, s, ports) for s in sides) and not _dangling(d, net):
        return True
    d.wires, d.powers = before
    return False


def _parts_a_row(d, net, *sides) -> bool:
    """Would the cut leave two pins that stand side by side on a part with a symbol each? One pin with a
    symbol of its own beside ten that share one looks as if it were another supply (the owner, 2026-12-26)."""
    a, b = ([(r, q) for r in d.parts for q in d.pins(r) if q.net == net and q.at in side] for side in sides)
    return any(r == s and p.out == q.out and abs(p.at[0] - q.at[0]) + abs(p.at[1] - q.at[1]) < 2.6
               for r, p in a for s, q in b)


def _dangling(d, net):
    held = {q.at for q in _pins(d) if q.net == net} | {at for n, at, *_ in (*d.powers, *d.labels) if n == net}
    return any(len(s) == 1 and p not in held for p, s in _graph(d, net).items())


def straight_pulls(d):
    """A resistor whose wire runs past the row of its net and turns back is wired to the row."""
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    for q in [q for r in d.parts if len(d.pins(r)) == 2 for q in d.pins(r)]:
        if not q.net or q.out[0] or any(n == q.net for n, *_ in d.powers):
            continue
        near = _graph(d, q.net)
        run = [q.at]
        while len(near[run[-1]] - set(run[-2:-1])) == 1 and len(run) < 4:
            run.append(next(iter(near[run[-1]] - set(run[-2:-1]))))
        if len(run) != 4:
            continue
        (x, y), (xa, y2), (x1, yb), (x2, row) = run
        if not (x == xa and y2 == yb and x1 == x2 and x1 != x and (row - y) * q.out[1] > 0
                and (y2 - row) * q.out[1] > 0):
            continue
        old, way = (list(d.wires), list(d.labels)), 1 if x > x1 else -1
        for a, b in itertools.pairwise(run):
            near[a].discard(b)
            near[b].discard(a)
        d.wires = _rewired(d, q.net, near)
        end = (x1, row)                         # as far as the row goes already
        while ahead := [p for p in near[end] if p[1] == row and (p[0] - end[0]) * way > 0]:
            end = ahead[0]
        fresh = [(q.at, (x, row))] + ([(end, (x, row))] if (x - end[0]) * way > 0 else [])
        sc = Scene(d)
        if all(sc.free(q.net, a, b, touch=(q.at, end, (x, row))) for a, b in fresh):
            d.wires += [(q.net, a, b) for a, b in fresh]
            if not _dangling(d, q.net):
                DONE["pull resistors wired straight"] += 1
                continue
        d.wires, d.labels = old


def clear_of_names(d, by=2.0):
    """An upright wire within ``by`` mm of the end of a net name of another net moves aside."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    for net, at, side in list(d.labels):
        x0, y0, x1, y1 = d.label_box(net, at, side)
        mine = [q for q in _pins(d) if q.net == net]
        if len(mine) == 1 and mine[0].out[0] and mine[0].at[1] == at[1]:
            # the writer hangs the mark of an undriven input on the open end
            ends = [p[0] for n, a, b in d.wires if n == net for p in (a, b)]
            if ends and mine[0].out[0] < 0:
                x0 = min(x0, min(ends) - TAG)
            elif ends:
                x1 = max(x1, max(ends) + TAG)
        for n, a, b in list(d.wires):
            if n == net or a[0] != b[0] or not (min(a[1], b[1]) < y1 + 1 and y0 - 1 < max(a[1], b[1])):
                continue
            x, away = a[0], -1 if a[0] <= (x0 + x1) / 2 else 1
            gap = x0 - x if away < 0 else x - x1
            if not -0.4 <= gap < by:
                continue
            for k in (2, 3, *range(4, 24), 1):
                if _shift(d, Scene, n, x, point((x + away * k * G, 0))[0], a, b):
                    DONE["wires moved off a name"] += 1
                    break


def _shift(d, scene, net, x, to, a, b):
    """Move the whole upright run through ``a`` and ``b`` from ``x`` to ``to``."""
    near = _graph(d, net)
    run, todo = {a}, [a]
    while todo:
        new = {p for p in near[todo.pop()] if p[0] == x} - run
        run |= new
        todo += new
    held = {q.at for q in _pins(d)} | {at for _n, at, *_ in (*d.powers, *d.labels)}
    if run & held or b not in run:
        return False
    old = list(d.wires)
    moved = [((to if p in run else p[0], p[1]), (to if q in run else q[0], q[1]))
             for p in near for q in near[p] if p < q]
    fresh = [(p, q) for p, q in moved if p != q and (p not in near or q not in near)]
    d.wires = [w for w in old if w[0] != net]
    sc, ends = scene(d), tuple(e for w in fresh for e in w)
    # a pin of the net itself may lie on a level piece
    if len({frozenset(w) for w in fresh}) == len(fresh) and all(
            sc.free(net, p, q, touch=ends) for p, q in fresh):
        d.wires += [(net, p, q) for p, q in moved if p != q]
        if not _dangling(d, net) and not wrong_nets(d):
            return True
    d.wires = old
    return False


def wrong_nets(d) -> set:
    """The nets that do not come out as the circuit has them, by the engine's own check."""
    from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
    return netcheck(d)


def _sound(step, d, *more):
    """Do one step of the tidying, and take it back when a net is not what it was: a wire that ends up
    on the point of another name joins two nets, and no look at boxes and texts sees that."""
    before = {k: copy.copy(getattr(d, k)) for k in ("wires", "labels", "powers", "notes", "parts", "text")}
    wrong = wrong_nets(d)
    got = step(d, *more)
    if wrong_nets(d) - wrong:
        for k, v in before.items():
            setattr(d, k, v)
        DONE[f"given up: {step.__name__}"] += 1
        return None
    return got


def _name_boxes(d, ports):
    """``[(net, point, side, is a flag with the port's shape, box)]``. A port says its name behind the
    point, in the row itself; a plain name stands over its wire."""
    from silkrein.schematic.authoring.rule_layout.grid import drawn_width
    out, done = [], set()
    for net, at, side in d.labels:
        flag = bool(ports.get(net)) and net not in done
        done.add(net)
        box = d.label_box(net, at, side)
        if flag:
            w, (x, y) = drawn_width(net) + 2.2, at
            box = {"right": (x, y - 0.7, x + w, y + 0.7), "left": (x - w, y - 0.7, x, y + 0.7),
                   "up": (x - 0.7, y - w, x + 0.7, y), "down": (x - 0.7, y, x + 0.7, y + w)}[side]
        out.append((net, at, side, flag, box))
    return out


def _over(a, b, by=0.15):           # by < 0: also when that near
    return a[0] + by < b[2] and b[0] + by < a[2] and a[1] + by < b[3] and b[1] + by < a[3]


def names_not_buses(d):
    """Every member of a bus has its name on its own wire already: the bus goes, the names stay."""
    if d.buses:
        DONE["buses replaced by names"] += len(d.buses)
        d.buses, d.bus_entries = [], []


def short_stubs(d, ports):
    """A name on the straight wire of a single pin stands next to the pin; a port stands at it."""
    from silkrein.schematic.authoring.rule_layout.grid import G, drawn_width, on_segment
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    first = {n: i for i, (n, *_x) in reversed(list(enumerate(d.labels)))}
    for q in _pins(d):
        near = _graph(d, q.net) if q.net and q.out[0] else {}
        reach = _reach(near, q.at) if near.get(q.at) else set()
        if not reach or any(p[1] != q.at[1] for p in reach) or any(
                k.net == q.net and k is not q and k.at in reach and (k.ref, k.num) != (q.ref, q.num) for k in _pins(d)) \
                or any(n == q.net and at in reach for n, at, *_x in d.powers):
            continue
        end = max(reach, key=lambda p: abs(p[0] - q.at[0]))
        here = [i for i, (n, at, _s) in enumerate(d.labels) if n == q.net and on_segment(at, q.at, end)]
        if len(here) != 1:
            continue
        i, out = here[0], q.out[0]
        old = list(d.wires), list(d.labels)
        flag = bool(ports.get(q.net)) and first.get(q.net) == i
        size = 0 if flag else -(-(drawn_width(q.net) + 0.6) // G) * G
        if not flag and size >= abs(end[0] - q.at[0]) - 1e-6:
            continue
        tip = (round(q.at[0] + out * size, 4), q.at[1])
        d.wires = [w for w in d.wires if w[0] != q.net or not (w[1] in reach or w[2] in reach)]
        d.labels[i] = (q.net, tip, ("right" if out > 0 else "left") if flag else ("left" if out > 0 else "right"))
        if size:
            d.wires.append((q.net, q.at, tip))
        box = _name_boxes(d, ports)[i][-1]
        rest = Scene(d)
        rest.texts = [b for b in rest.texts if b != d.label_box(*d.labels[i])]
        others = [b for k, (*_x, b) in enumerate(_name_boxes(d, ports)) if k != i]
        if rest.clear(box) and not any(_over(box, b) for b in others):
            DONE["names set at their pin"] += 1
        else:
            d.wires, d.labels = old


def names_clear_of_ports(d, ports):
    """A plain name whose text runs into the port in the row above stands further out."""
    from silkrein.schematic.authoring.rule_layout.grid import G, point
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    for i, (net, at, side, flag, box) in enumerate(_name_boxes(d, ports)):
        if flag or side not in ("left", "right"):
            continue
        hit = [b for k, (*_x, f, b) in enumerate(_name_boxes(d, ports)) if k != i and f and _over(box, b)]
        pin = next((q for q in _pins(d) if q.net == net and q.at[1] == at[1] and q.out[0]), None)
        if not hit or pin is None:
            continue
        out = pin.out[0]
        need = max((b[2] - box[0]) if out > 0 else (box[2] - b[0]) for b in hit) + 0.4
        step = -(-need // G) * G * out
        new, text = point((at[0] + step, at[1])), point((box[0] + step, 0))[0]
        tip = point((max(new[0], text + box[2] - box[0]) if out > 0 else min(new[0], text), at[1]))
        ends = {p for n, a, b in d.wires if n == net for p in (a, b)}
        end = (max if out > 0 else min)({p for p in ends if p[1] == at[1]} | {pin.at})
        tip = (round(-(-abs(tip[0] - end[0]) // G) * G * out + end[0], 4), at[1])
        old = d.labels[i]
        d.labels[i] = (net, new, side)
        rest = Scene(d)
        rest.texts = [b for b in rest.texts if b != d.label_box(net, new, side)]
        if rest.free(net, end, tip, touch=(end,)) and rest.clear(d.label_box(net, new, side)):
            d.wires = [*d.wires, (net, end, tip)]
            DONE["names moved clear of a port"] += 1
        else:
            d.labels[i] = old


def text_faults(d, ports):
    """Texts that run into one another on the finished block: the check the owner asked for."""
    boxes = [(n, b) for n, _at, _s, _f, b in _name_boxes(d, ports)]
    for r in d.parts:
        for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False):
            boxes.append((s, d.text_box(s, x, y, j)))
    boxes += [(g[0], b) for g in d.powers for b in d.glyph_boxes(*g)[1:]]
    boxes += [(t, d.note_box(t, at)) for t, at in d.notes]
    found = {f"{a} / {b}" for (a, x), (b, y) in itertools.combinations(boxes, 2) if _over(x, y)}
    return sorted(found | {f"{a} / open pin {p}" for a, x in boxes for p, y in d.cross_boxes() if _over(x, y)})


def divider_notes(d):
    """``VDIV = 0.68 VBAT`` beside the name of a net between two resistors, supply to ground."""
    from silkrein.schematic.authoring.rule_layout.grid import G
    from silkrein.schematic.authoring.rule_layout.scene import Scene
    from silkrein.schematic.authoring.rule_layout.values import value_num
    ends = {r: [q.net for q in d.pins(r)] for r in d.parts if d.kinds.get(r) == "resistor"}
    for net, at, _side in list(d.labels):
        mine = {r: next(iter({*ns} - {net}), None) for r, ns in ends.items() if net in ns}
        top = [(r, n) for r, n in mine.items() if n and d.is_supply(n)]
        low = [r for r, n in mine.items() if n and d.is_ground(n)]
        if len(mine) != 2 or len(top) != 1 or len(low) != 1:
            continue
        a, b = (value_num(d.parts[r].value) for r in (top[0][0], low[0]))
        if not a or not b or any(t.startswith(net) for t, _at in d.notes):
            continue
        text = f"{net} = {b / (a + b):.2g} x {top[0][1]}" + (f"\nread by {READERS[net]}" if READERS.get(net) else "")
        x, y = at
        for dx, dy in itertools.product((0, -4, 4, -12, 8), (3, 4, -4, -5, 6, -7)):
            spot = (x + dx * G, y + dy * G)
            if Scene(d).clear(d.note_box(text, spot), 0.4):
                d.note(text, spot)
                DONE["divider notes"] += 1
                break


def tidy(d, rails=(), ports=()):
    """A tidied copy, and the rails that still need a label."""
    from motifs import motifs
    d = copy.copy(d)
    d.wires, d.labels, d.powers, d.notes = list(d.wires), list(d.labels), list(d.powers), list(d.notes)
    d.parts, d.text = dict(d.parts), dict(d.text)
    ports = dict(ports)
    _sound(names_not_buses, d)
    _sound(no_loose_names, d)
    for _ in range(3):                  # a name may find room once its neighbour has moved
        _sound(short_stubs, d, ports)
    left = _sound(rail_symbols, d, rails, ports)
    if left is None:
        left = sorted({q.net for q in _pins(d)} & set(rails) - {n for n, *_ in d.powers})
    _sound(own_symbols, d, ports)
    _sound(symbols_at_their_pin, d, ports)
    _sound(straight_pulls, d)
    _sound(clear_of_names, d)
    _sound(names_clear_of_ports, d, ports)
    motifs(d, [r for r, p in d.parts.items() if GUARD.search(p.symbol)], ports, DONE)
    divider_notes(d)
    LAST.append(d)
    return d, left
