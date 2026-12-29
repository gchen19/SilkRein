"""Supply and ground symbols: one more symbol in place of a long wire, at the pin it is for, clear
of wires."""

from __future__ import annotations

import itertools

from ..rule_layout.grid import G, point
from ..rule_layout.outside import outside
from ..rule_layout.scene import Scene
from .boxes import in_wires, overlap
from .glyphs import put_symbol
from .verdict import faults_of, worse
from .wiring import (
    all_pins,
    copied,
    dangling,
    one_each,
    piece_at,
    reached,
    rewired,
    take_over,
    trim,
    wire_graph,
)

LONG = 20  # grid steps from which a supply wire is worse than a second symbol
ROOM = 1.2  # mm between a symbol that points sideways and the body of a part


def rail_symbols(d, done):
    """A supply drawn as a plain wire here and as a symbol elsewhere gets the symbol."""
    for net in sorted({q.net for q in all_pins(d)} & outside(d.spec).rails):
        if any(n == net for n, *_ in d.powers):
            continue
        near, before = wire_graph(d, net), (list(d.wires), list(d.powers), list(d.labels))
        pins = {q.at for q in all_pins(d) if q.net == net}
        placed = all(put_symbol(d, net, reached(near, p)) for p in one_each(near, pins))
        if not placed:  # no room on the wire: a symbol for each pin instead
            d.wires, d.powers = [w for w in before[0] if w[0] != net], list(before[1])
            placed = all(put_symbol(d, net, [p]) for p in sorted(pins))
        if placed:
            d.labels = [x for x in d.labels if x[0] != net]
            done["rails named by a symbol"] += 1
        else:
            d.wires, d.powers, d.labels = before


def own_symbols(d, done):
    """Take out long supply wires, one after the other, the longest first."""
    for net in sorted({n for n, *_ in d.powers}):
        for _ in range(8):
            if not any(cut_run(d, net, chain) for chain in long_runs(d, net)):
                break
            done["long supply wires cut"] += 1


def symbols_at_their_pin(d, done):
    """A symbol that serves one or two pins over long wires of its own comes to each pin."""
    for net in sorted({n for n, *_ in d.powers}):
        near = wire_graph(d, net)
        for pin in sorted({q.at for q in all_pins(d) if q.net == net and near.get(q.at)}):
            reach = reached(near, pin)
            size = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a in reach for b in near[a]) / 2 / G
            own = [g for g in d.powers if g[0] == net and g[1] in reach]
            pins = sorted({q.at for q in all_pins(d) if q.net == net and q.at in reach})
            if (
                len(pins) > 2
                or size < (8 if len(pins) == 1 else LONG)
                or len(own) != 1
                or any(n == net and at in reach for n, at, *_ in d.labels)
            ):
                continue
            before = list(d.wires), list(d.powers)
            d.wires = [w for w in d.wires if w[0] != net or w[1] not in reach]
            d.powers = [g for g in d.powers if g is not own[0]]
            if all(put_symbol(d, net, [p]) for p in pins):
                near = wire_graph(d, net)
                done["symbols brought to their pin"] += 1
            else:
                d.wires, d.powers = before


def long_runs(d, net):
    """The runs of wire between two pins or dots that are long; a bend counts against one."""
    near = wire_graph(d, net)
    fixed = {q.at for q in all_pins(d) if q.net == net}  # a symbol on the way ends no run
    nodes = {p for p in near if p in fixed or len(near[p]) != 2}
    out = []
    for a in sorted(nodes):
        for step in sorted(near[a]):
            run = [a, step]
            while run[-1] not in nodes:
                run.append(next(p for p in near[run[-1]] if p != run[-2]))
            if run[-1] < a:
                continue
            bends = sum(
                (p[0] == q[0]) != (q[0] == r[0])
                for p, q, r in zip(run, run[1:], run[2:], strict=False)
            )
            length = (
                sum(abs(p[0] - q[0]) + abs(p[1] - q[1]) for p, q in itertools.pairwise(run)) / G
            )
            if length >= (LONG if bends else LONG + 2):
                out.append((length, run))
    return [run for _l, run in sorted(out, reverse=True)]


def cut_run(d, net, run):
    """Take the run out when each side keeps a symbol or finds room for one; True when it went."""
    near = wire_graph(d, net)
    for a, b in itertools.pairwise(run):
        near[a].discard(b)
        near[b].discard(a)
    sides = [reached(near, run[0]), reached(near, run[-1])]
    if run[-1] in sides[0]:
        return False  # a ring: the rest still joins both ends
    pins = {q.at for q in all_pins(d) if q.net == net}
    own = {at for n, at, *_ in d.powers if n == net}
    if not all(s & pins for s in sides) or _parts_a_row(d, net, *sides) or _bank(d, net, run):
        return False
    before = list(d.wires), list(d.powers)
    d.powers = [g for g in d.powers if g[0] != net or g[1] not in run[1:-1]]
    d.wires = rewired(d, net, near)
    # an end that nothing holds any more goes too
    if all(s & own or put_symbol(d, net, s) for s in sides) and not dangling(d, net):
        return True
    d.wires, d.powers = before
    return False


def _bank(d, net, run) -> bool:
    """Is this the wire between two capacitors that stand side by side in one bank? One of them
    with a symbol of its own looks as if it were for something else (the owner, 2026-12-26)."""
    if len({p[1] for p in run}) > 1:
        return False
    ends = [
        {
            r
            for r in d.parts
            if "capacitor" in str(d.kinds.get(r))
            and any(q.net == net and q.at == at for q in d.pins(r))
        }
        for at in (run[0], run[-1])
    ]
    return all(ends)


def _parts_a_row(d, net, *sides) -> bool:
    """Would the cut leave two pins that stand side by side on a part with a symbol each? One pin
    with a symbol of its own beside ten that share one looks as if it were another supply (the
    owner, 2026-12-26)."""
    a, b = (
        [(r, q) for r in d.parts for q in d.pins(r) if q.net == net and q.at in side]
        for side in sides
    )
    return any(
        r == s and p.out == q.out and abs(p.at[0] - q.at[0]) + abs(p.at[1] - q.at[1]) < 2.6
        for r, p in a
        for s, q in b
    )


def straight_pulls(d, done):
    """A resistor whose wire runs past the row of its net and turns back is wired to the row."""
    for q in [q for r in d.parts if len(d.pins(r)) == 2 for q in d.pins(r)]:
        if not q.net or q.out[0] or any(n == q.net for n, *_ in d.powers):
            continue
        near = wire_graph(d, q.net)
        run = [q.at]
        while len(near[run[-1]] - set(run[-2:-1])) == 1 and len(run) < 4:
            run.append(next(iter(near[run[-1]] - set(run[-2:-1]))))
        if len(run) != 4:
            continue
        (x, y), (xa, y2), (x1, yb), (x2, row) = run
        if not (
            x == xa
            and y2 == yb
            and x1 == x2
            and x1 != x
            and (row - y) * q.out[1] > 0
            and (y2 - row) * q.out[1] > 0
        ):
            continue
        old, way = (list(d.wires), list(d.labels)), 1 if x > x1 else -1
        for a, b in itertools.pairwise(run):
            near[a].discard(b)
            near[b].discard(a)
        d.wires = rewired(d, q.net, near)
        end = (x1, row)  # as far as the row goes already
        while ahead := [p for p in near[end] if p[1] == row and (p[0] - end[0]) * way > 0]:
            end = ahead[0]
        fresh = [(q.at, (x, row))] + ([(end, (x, row))] if (x - end[0]) * way > 0 else [])
        sc = Scene(d)
        if all(sc.free(q.net, a, b, touch=(q.at, end, (x, row))) for a, b in fresh):
            d.wires += [(q.net, a, b) for a, b in fresh]
            if not dangling(d, q.net):
                done["pull resistors wired straight"] += 1
                continue
        d.wires, d.labels = old


def symbols_off_wires(d, done):
    """A supply symbol does not lie on a wire of its own net."""
    for g in sorted(d.powers):
        if not in_wires(d, g):
            continue
        old = list(d.wires), list(d.powers)
        d.powers.remove(g)
        reach, _on = piece_at(d, g[0], g[1])
        if any(x[0] == g[0] and x[1] in reach for x in d.powers):
            continue  # the piece has another one
        if put_symbol(d, g[0], sorted(reach)):
            trim(d, g[0])
            done["symbols off a wire"] += 1
        else:
            d.wires, d.powers = old


def symbols_apart(d, done):
    """A supply symbol that points sideways stands clear of the part it belongs to."""

    def close(d, g):
        return any(
            overlap(x, b, -ROOM)
            for x in d.glyph_boxes(*g)
            for r in d.parts
            for b in d.bodies(r).values()
        )

    for g in sorted(d.powers):
        if not g[2] % 180 or not close(d, g):
            continue
        old = faults_of(d)
        ways = [(k, way) for k in (1, 2, 3) for way in ((0, -1), (0, 1), (1, 0), (-1, 0))]
        for k, way in ways:
            new, to = copied(d), point((g[1][0] + way[0] * k * G, g[1][1] + way[1] * k * G))
            glyph = (g[0], to, g[2])
            new.powers = [x for x in new.powers if x != g]
            off = (
                g[1][0] + way[0] * 0.3,
                g[1][1] + way[1] * 0.3,
            )  # the pin may lie on the edge of the body
            if not Scene(new).free(g[0], off, to, touch=(g[1],), mine=lambda _p: True):
                continue
            new.wires = [*new.wires, (g[0], *sorted((g[1], to)))]
            if (
                close(new, glyph)
                or not Scene(new).glyph_ok(glyph)
                or in_wires(new, glyph)
                or any(
                    overlap(x, b, -0.3) for x in new.glyph_boxes(*glyph) for b in Scene(new).numbers
                )
            ):
                continue
            new.powers = [*new.powers, glyph]
            if not worse(old, faults_of(new)):
                take_over(d, new)
                done["symbols given room at a part"] += 1
                break
