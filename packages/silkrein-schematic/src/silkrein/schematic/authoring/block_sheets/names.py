"""Net names of a block: at the pin and not at the end of a stub, clear of wires, ports and one
another."""

from __future__ import annotations

import collections

from ..rule_layout.emission import split_wire
from ..rule_layout.grid import G, drawn_width, on_segment, point
from ..rule_layout.scene import Scene
from .boxes import name_boxes, overlap, struck
from .moving import stretched
from .verdict import faults_of, worse, wrong_nets
from .wiring import (
    all_pins,
    copied,
    dangling,
    lies_on,
    on_wires,
    piece_at,
    ports_of,
    reached,
    rewired,
    take_over,
    trim,
    wire_graph,
)

TAG = 2.286  # mm, the mark of an undriven input


def no_loose_names(d, done):
    """What is left where a stand-in for a port stood: wires and names that reach no part."""
    pins, on_bus = all_pins(d), {n for ms, *_ in d.buses for n in ms}
    for net in sorted({n for n, *_ in (*d.wires, *d.labels)} - on_bus):
        near = wire_graph(d, net)
        fixed = {q.at for q in pins if q.net == net} | {at for n, at, *_ in d.powers if n == net}
        held = set().union(*(reached(near, p) for p in fixed)) if fixed else set()
        loose = set(near) - held
        mine = [x for x in d.labels if x[0] == net]
        good = [
            x
            for x in mine
            if x[1] in held or any(lies_on(x[1], a, b) for a in held for b in near.get(a, ()))
        ]
        if (loose or len(good) < len(mine)) and good:
            d.labels = [x for x in d.labels if x[0] != net] + good
            d.wires = rewired(d, net, {p: s for p, s in near.items() if p in held})
            done["loose names taken off"] += len(mine) - len(good)


def names_not_buses(d, done):
    """Every member of a bus has its name on its own wire already: the bus goes, the names stay."""
    if d.buses:
        done["buses replaced by names"] += len(d.buses)
        d.buses, d.bus_entries = [], []


def short_stubs(d, done):
    """A name on the straight wire of a single pin stands next to the pin; a port stands at it."""
    ports = ports_of(d)
    first = {n: i for i, (n, *_x) in reversed(list(enumerate(d.labels)))}
    for q in all_pins(d):
        near = wire_graph(d, q.net) if q.net and q.out[0] else {}
        reach = reached(near, q.at) if near.get(q.at) else set()
        if (
            not reach
            or any(p[1] != q.at[1] for p in reach)
            or any(
                k.net == q.net and k is not q and k.at in reach and (k.ref, k.num) != (q.ref, q.num)
                for k in all_pins(d)
            )
            or any(n == q.net and at in reach for n, at, *_x in d.powers)
        ):
            continue
        end = max(reach, key=lambda p: abs(p[0] - q.at[0]))
        here = [
            i for i, (n, at, _s) in enumerate(d.labels) if n == q.net and on_segment(at, q.at, end)
        ]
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
        d.labels[i] = (
            q.net,
            tip,
            ("right" if out > 0 else "left") if flag else ("left" if out > 0 else "right"),
        )
        if size:
            d.wires.append((q.net, q.at, tip))
        box = name_boxes(d)[i][-1]
        rest = Scene(d)
        rest.texts = [b for b in rest.texts if b != d.label_box(*d.labels[i])]
        others = [b for k, (*_x, b) in enumerate(name_boxes(d)) if k != i]
        if rest.clear(box) and not any(overlap(box, b) for b in others):
            done["names set at their pin"] += 1
        else:
            d.wires, d.labels = old


def clear_of_names(d, done, by=2.0):
    """An upright wire within ``by`` mm of the end of a net name of another net moves aside."""
    for net, at, side in list(d.labels):
        x0, y0, x1, y1 = d.label_box(net, at, side)
        mine = [q for q in all_pins(d) if q.net == net]
        if len(mine) == 1 and mine[0].out[0] and mine[0].at[1] == at[1]:
            # the writer hangs the mark of an undriven input on the open end
            ends = [p[0] for n, a, b in d.wires if n == net for p in (a, b)]
            if ends and mine[0].out[0] < 0:
                x0 = min(x0, min(ends) - TAG)
            elif ends:
                x1 = max(x1, max(ends) + TAG)
        for n, a, b in list(d.wires):
            if (
                n == net
                or a[0] != b[0]
                or not (min(a[1], b[1]) < y1 + 1 and y0 - 1 < max(a[1], b[1]))
            ):
                continue
            x, away = a[0], -1 if a[0] <= (x0 + x1) / 2 else 1
            gap = x0 - x if away < 0 else x - x1
            if not -0.4 <= gap < by:
                continue
            for k in (2, 3, *range(4, 24), 1):
                if _shift(d, Scene, n, x, point((x + away * k * G, 0))[0], a, b):
                    done["wires moved off a name"] += 1
                    break


def _shift(d, scene, net, x, to, a, b):
    """Move the whole upright run through ``a`` and ``b`` from ``x`` to ``to``."""
    near = wire_graph(d, net)
    run, todo = {a}, [a]
    while todo:
        new = {p for p in near[todo.pop()] if p[0] == x} - run
        run |= new
        todo += new
    held = {q.at for q in all_pins(d)} | {at for _n, at, *_ in (*d.powers, *d.labels)}
    if run & held or b not in run:
        return False
    old = list(d.wires)
    moved = [
        ((to if p in run else p[0], p[1]), (to if q in run else q[0], q[1]))
        for p in near
        for q in near[p]
        if p < q
    ]
    fresh = [(p, q) for p, q in moved if p != q and (p not in near or q not in near)]
    d.wires = [w for w in old if w[0] != net]
    sc, ends = scene(d), tuple(e for w in fresh for e in w)
    # a pin of the net itself may lie on a level piece
    if len({frozenset(w) for w in fresh}) == len(fresh) and all(
        sc.free(net, p, q, touch=ends) for p, q in fresh
    ):
        d.wires += [(net, p, q) for p, q in moved if p != q]
        if not dangling(d, net) and not wrong_nets(d):
            return True
    d.wires = old
    return False


def names_clear_of_ports(d, done):
    """A plain name whose text runs into the port in the row above stands further out; where
    something stands in its way there, the parts beside the chip make room."""
    _clear_names(d, done)
    for net in [n for n, _hit, _pin in _on_a_port(d)]:
        now = {n: pin for n, _hit, pin in _on_a_port(d)}
        if net not in now:
            continue
        out = now[net].out[0]
        new = stretched(copied(d), now[net].at[0] + out * 0.5 * G, 10 * G)
        if new is None:
            continue
        for step in (short_stubs, _clear_names):
            step(new, done)
        if len(_on_a_port(new)) < len(now) and not worse(faults_of(d), faults_of(new)):
            take_over(d, new)
            done["room made for a name"] += 1


def _on_a_port(d) -> list:
    """``[(net, the ports its name runs into, its pin)]``."""
    boxes, out = name_boxes(d), []
    for i, (net, at, side, flag, box) in enumerate(boxes):
        if flag or side not in ("left", "right"):
            continue
        hit = [b for k, (*_x, f, b) in enumerate(boxes) if k != i and f and overlap(box, b)]
        pin = next((q for q in all_pins(d) if q.net == net and q.at[1] == at[1] and q.out[0]), None)
        if hit and pin is not None:
            out.append((net, hit, pin))
    return out


def _clear_names(d, done):
    """Take a plain name that runs into a port out along its row, as far as it needs."""
    for i, (net, at, side, flag, box) in enumerate(name_boxes(d)):
        if flag or side not in ("left", "right"):
            continue
        hit = [b for k, (*_x, f, b) in enumerate(name_boxes(d)) if k != i and f and overlap(box, b)]
        pin = next((q for q in all_pins(d) if q.net == net and q.at[1] == at[1] and q.out[0]), None)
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
            done["names moved clear of a port"] += 1
        else:
            d.labels[i] = old


def names_not_loops(d, done):
    """A named wire that goes round a part to join two of its own sides says its name at each of
    the pins instead."""
    pins = [q for q in all_pins(d) if q.net and q.out[0]]
    for net in sorted({n for n, *_ in d.labels}):
        own = [q for q in all_pins(d) if q.net == net]
        if len(own) < 2 or len({q.ref for q in own}) > 1 or len({q.out for q in own}) < 2:
            continue
        run = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for n, a, b in d.wires if n == net)
        straight = max(abs(a.at[0] - b.at[0]) + abs(a.at[1] - b.at[1]) for a in own for b in own)
        round_it = any(piece_at(d, net, q.at)[1] != [q] for q in own) and run > 2 * straight
        if not round_it or any(q not in pins for q in own) or any(g[0] == net for g in d.powers):
            continue
        for first in own:  # the pin that has the port
            new = copied(d)
            new.wires = [w for w in d.wires if w[0] != net]
            new.labels = [x for x in d.labels if x[0] != net]
            for q in sorted(own, key=lambda q, f=first: q is not f):
                _named_at(new, q, flag=q is first and bool(ports_of(d).get(net)))
            _clear_names(new, collections.Counter())  # the port may stand on the name below it
            if not worse(faults_of(d), faults_of(new)):
                take_over(d, new)
                done["names in place of a loop"] += 1
                break


def _named_at(d, pin, *, flag):
    """The name of the net at the pin: a port right at it, a plain name on a wire of its length."""
    size, out = 0 if flag else -(-(drawn_width(pin.net) + 0.6) // G) * G, pin.out[0]
    tip = point((pin.at[0] + out * size, pin.at[1]))
    if size:
        d.wires.append((pin.net, *sorted((pin.at, tip))))
    d.labels.append((pin.net, tip, "right" if (out > 0) == flag else "left"))


def upright_names_clear(d, done):
    """What stands on a name that runs up or down from its pin moves away from the chip, with
    everything beyond it."""
    for net in sorted({n for n, _at, side, *_ in name_boxes(d) if side in ("up", "down")}):
        for _n, at, side, _flag, box in [x for x in name_boxes(d) if x[0] == net]:
            if side not in ("up", "down"):
                continue
            solid = [b for g in d.powers for b in d.glyph_boxes(*g)]
            solid += [d.body(r) for r in d.parts if d.body(r)[1] > at[1] or d.body(r)[3] < at[1]]
            hit = [b for b in solid if overlap(box, b)]
            if not hit:
                continue
            up = side == "up"
            need = max(b[3] for b in hit) - box[1] if up else box[3] - min(b[1] for b in hit)
            for more in (2, 1, 4):
                by = (need // G + more) * G
                new = stretched(d, at[1] + (-G if up else G) / 2, -by if up else by, axis=1)
                if new is not None and not worse(faults_of(d), faults_of(new)):
                    take_over(d, new)
                    done["room made for a name"] += 1
                    break


def even_stubs(d, done):
    """Plain names in neighbouring rows on one side of a part end at one line when they nearly
    do."""
    rows, boxes = collections.defaultdict(list), name_boxes(d)
    held = {(q.net, q.at) for q in all_pins(d)} | {(n, at) for n, at, *_ in d.powers}
    for q in all_pins(d):
        reach = piece_at(d, q.net, q.at)[0] if q.net and q.out[0] else {q.at}
        here = [i for i, (n, at, *_x) in enumerate(boxes) if n == q.net and at in reach]
        alone = not any((q.net, p) in held for p in reach - {q.at})
        level = len(reach) > 1 and all(p[1] == q.at[1] for p in reach)
        if alone and level and len(here) == 1 and not boxes[here[0]][3]:
            end = max((p[0] for p in reach), key=lambda x, q=q: abs(x - q.at[0]))
            rows[q.ref, q.out].append((q.at[1], here[0], q, end))
    for (_ref, out), found in rows.items():
        found.sort(key=lambda f: f[:2])
        run = []
        for one in [*found, None]:
            if one and (not run or one[0] - run[-1][0] < 2.6):
                run.append(one)
                continue
            _evened(d, done, run, out[0])
            run = [one]


def _evened(d, done, run, out) -> None:
    """The names of the run at the end of the longest of their wires."""
    ends = [end for *_x, end in run]
    if not 0 < max(ends) - min(ends) <= 2 * G:
        return
    new, far = copied(d), max(ends) if out > 0 else min(ends)
    for y, i, q, _end in run:
        reach = piece_at(d, q.net, q.at)[0]
        new.wires = [w for w in new.wires if w[0] != q.net or w[1] not in reach]
        new.wires.append((q.net, *sorted((q.at, (far, y)))))
        new.labels[i] = (q.net, (far, y), "left" if out > 0 else "right")
    if not worse(faults_of(d), faults_of(new)):
        take_over(d, new)
        done["names brought to one line"] += 1


def said_once(d, done):
    """One wire with its name twice in the same row, side by side, says it once."""
    kept = []
    for net, at, side in d.labels:  # the first name of a net is its port: it stays
        near = [p for n, p, _s in kept if n == net and p[1] == at[1] and abs(p[0] - at[0]) < 12]
        if near and any(p in piece_at(d, net, at)[0] for p in near):
            done["names said twice taken off"] += 1
        else:
            kept.append((net, at, side))
    gone = {x[0] for x in d.labels if x not in kept}
    d.labels = kept
    for net in sorted(gone):
        trim(d, net)


def ports_off_wires(d, done):
    """Such a name goes to the end of the wire, or to a short wire that leaves it."""
    for net in [d.labels[i][0] for i in struck(d)]:
        i = next(k for k, x in enumerate(d.labels) if x[0] == net)
        old, was = faults_of(d), d.labels[i][1]
        away = {"right": (1, 0), "left": (-1, 0), "up": (0, -1), "down": (0, 1)}
        ways = sorted(
            (
                (abs(p[0] - was[0]) + abs(p[1] - was[1])) / G
                + 3 * k
                + (12 if side in ("up", "down") else 0),
                k,
                p,
                side,
            )
            for p in on_wires(d, net)
            for side in away
            for k in (0, 1, 2, 4)
        )
        for _price, k, p, side in ways:
            tip = point((p[0] + away[side][0] * k * G, p[1] + away[side][1] * k * G))
            new = copied(d)
            new.labels[i] = (net, tip, side)
            if k:
                if not Scene(d).free(net, p, tip, touch=(p,)):
                    continue
                new.wires = [*split_wire(new.wires, net, p), (net, *sorted((p, tip)))]
            box = name_boxes(new)[i][-1]
            inner = {
                "right": (box[0] + 0.3, *box[1:]),
                "left": (*box[:2], box[2] - 0.3, box[3]),
                "up": (*box[:3], box[3] - 0.3),
                "down": (box[0], box[1] + 0.3, *box[2:]),
            }[side]
            bare = copied(new)
            bare.labels.pop(i)
            if Scene(bare).clear(inner, 0.1) and not worse(old, faults_of(new)):
                take_over(d, new)
                done["port names taken off their wire"] += 1
                break
