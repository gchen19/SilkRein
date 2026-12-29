"""A finished drawing with some parts put where somebody moved them by hand.

Everything else stays where it is. The wires that led to a moved part go, and so do the wires,
glyphs and names it now lies on. Then every net that fell apart is joined again: each loose
piece is wired to the nearest copper of its net, round the bodies and the foreign pins; far from
it, a supply or ground gets a glyph of its own, and a named net its name. A signal that no wire
can reach any more is joined by name too. The wires to a bus are drawn anew by :mod:`.held_bus`.
"""

from __future__ import annotations

import copy
import itertools
import math
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace

from .bus_names import name_buses
from .connectivity import netcheck
from .counts import solid_body
from .grid import G, boxes_overlap, on_segment, point, segment_in_box
from .held_bus import tap_again
from .held_ways import CROSSING, NAMED, STEPS, CannotHoldError, Ground, inward, pieces, route, shaft
from .net_names import name_wire, unnamed
from .sheet import Drawing


def hold(d: Drawing, poses: Mapping[str, tuple]) -> Drawing:
    """A copy of ``d`` with ``{ref: ((x, y), rotation, mirror)}`` as given. Raises
    :class:`CannotHoldError` when a part cannot be wired there."""
    out = copy.copy(d)
    for name in ("wires", "labels", "powers", "regions", "buses", "bus_entries"):
        setattr(out, name, list(getattr(d, name)))
    out.parts, out.text, out.named = dict(d.parts), dict(d.text), set(d.named)
    moved, broken = [], set()
    for ref, (at, rot, mirror) in sorted(poses.items()):
        old = out.parts[ref]
        new = replace(old, at_mm=point(at), rotation_deg=int(rot), mirror=mirror)
        if new == old:
            continue
        before = out.body(ref)
        out.parts[ref] = new
        _carry_text(out, ref, old, new)
        _widen(out, before, out.body(ref))
        broken |= {q.net for q in out.pins(ref) if q.net}
        moved.append(ref)
    named, glyphs = {n for n, *_ in out.labels} - out.named, {n for n, *_ in out.powers}
    broken |= _make_room(out, moved)
    told = sorted(broken & out.named)  # a name that joins nothing: off, and on the new wire again
    out.labels = [x for x in out.labels if x[0] not in told]
    for net in sorted(broken):
        _prune(out, net)
    tap_again(out, moved)
    for net in sorted(broken):
        _join(out, net, net in glyphs or out.is_ground(net), net in named)
    name_buses(out)
    if wrong := netcheck(out):
        msg = f"{', '.join(sorted(map(str, wrong)))} cannot be wired to the moved parts"
        raise CannotHoldError(msg)
    out.named -= set(told)
    for net in unnamed(out, told):
        name_wire(out, net)
    for net in sorted(broken):
        _drop_stump(out, net)
    if wrong := joined_to_a_bus(out):
        msg = f"{', '.join(wrong)} would end on a bus"
        raise CannotHoldError(msg)
    return out


def joined_to_a_bus(d) -> list[str]:
    """The nets with the end of a wire, a name or a symbol on the line of a bus: KiCad calls that
    an error, and :func:`.connectivity.netcheck`, which knows no buses, does not see it."""
    ends = [(n, p) for n, a, b in d.wires for p in (a, b)]
    ends += [(n, at) for n, at, *_ in (*d.labels, *d.powers)]
    return sorted({n for n, at in ends if d.on_bus(at)})


def _carry_text(d, ref, old, new):
    """The captions of a part that was only shifted go with it; a turned part gets new ones."""
    caps = d.text.pop(ref, None)
    if caps and (old.rotation_deg, old.mirror) == (new.rotation_deg, new.mirror):
        dx, dy = (b - a for a, b in zip(old.at_mm, new.at_mm, strict=True))
        d.text[ref] = tuple((*point((x + dx, y + dy)), j) for x, y, j in caps)


def _widen(d, before, after):
    """An outline that held the part holds it again, unless it would then cut another one."""
    for i, (title, (x0, y0, x1, y1)) in enumerate(d.regions):
        if not (x0 <= before[0] and y0 <= before[1] and x1 >= before[2] and y1 >= before[3]):
            continue
        box = (min(x0, after[0] - 5.08), min(y0, after[1] - 5.08),
               max(x1, after[2] + 7.62), max(y1, after[3] + 5.08))  # fmt: skip
        others = [d.body(r) for r in d.parts] + [b for t, b in d.regions if t != title]
        inside = [b for b in others if boxes_overlap(b, (x0, y0, x1, y1))]
        if all(b in inside or b == after or not boxes_overlap(b, box) for b in others):
            d.regions[i] = (title, tuple(round(round(v / G) * G, 4) for v in box))


# --- what a moved part lies on ------------------------------------------------


def _make_room(d, moved) -> set[str]:
    """Take off the wires, glyphs and names under the moved parts; their nets."""
    bodies = [solid_body(d.body(r), d.pins(r)) for r in moved]
    pins = [q for r in moved for q in d.pins(r)]
    leads = [(q.at, inward(q)) for q in pins]
    shafts = set().union(*(shaft(d, q) for q in pins))
    hit = set()

    def free(net, a, b):
        return not (
            any(segment_in_box(a, b, box) for box in bodies)
            or any(q.net != net and on_segment(q.at, a, b) for q in pins)
            or any(on_segment(p, a, b) and on_segment(q, a, b) for p, q in leads)
            or any(on_segment(p, a, b) for p in shafts)
        )

    for net in {n for n, *_ in d.wires}:
        if not all(free(n, a, b) for n, a, b in d.wires if n == net):
            _cut(d, net, {q.at for r in d.parts for q in d.pins(r) if q.net == net})
    keep = [w for w in d.wires if free(*w)]
    hit |= {w[0] for w in d.wires if w not in keep}
    d.wires = keep
    for name, boxes in (("powers", d.glyph_boxes), ("labels", lambda *x: [d.label_box(*x)])):
        marks = getattr(d, name)
        stay = [
            m for m in marks if not any(boxes_overlap(b, box) for b in boxes(*m) for box in bodies)
        ]
        hit |= {m[0] for m in marks if m not in stay}
        setattr(d, name, stay)
    return hit


# --- what is left of a net ----------------------------------------------------


def _prune(d, net):
    """Take off the wires, glyphs and names of ``net`` that no longer lead to a pin."""
    tips = {q.at for r in d.parts for q in d.pins(r) if q.net == net}
    _cut(d, net, tips)
    while True:
        wires = [(a, b) for n, a, b in d.wires if n == net]
        marks = _marks(d, net)
        ends = Counter(p for w in wires for p in w)
        bare = [
            w for w in wires for p in w
            if ends[p] == 1 and p not in tips | marks
            and not any(on_segment(p, *v) for v in wires if v != w)
        ]  # fmt: skip
        lost = {p for g in pieces(wires, marks, tips) if not g & tips for p in g}
        if not bare and not lost:
            return
        gone = set(bare) | {w for w in wires if w[0] in lost}
        d.wires = [(n, a, b) for n, a, b in d.wires if n != net or (a, b) not in gone]
        d.labels = [x for x in d.labels if x[0] != net or x[1] not in lost]
        d.powers = [x for x in d.powers if x[0] != net or x[1] not in lost]


def _drop_stump(d, net):
    """Take off a wire that led to the old place of a pin and ends at the name of the net, which
    wires join without it. The name goes on one of those wires, or all stays as it is."""
    tips = {q.at for r in d.parts for q in d.pins(r) if q.net == net}
    wires = [(a, b) for n, a, b in d.wires if n == net]
    ends = Counter(p for w in wires for p in w)
    stumps = {at for n, at, _s in d.labels if n == net and ends[at] == 1 and at not in tips
              and at not in {e[0] for e in d.bus_entries}}  # fmt: skip
    glyphs = {at for n, at, _r in d.powers if n == net}
    if not stumps or len(tips) < 2 or len(pieces(wires, glyphs, tips)) > 1:
        return
    before = d.wires, d.labels, set(d.named)
    d.labels = [x for x in d.labels if x[0] != net or x[1] not in stumps]
    _prune(d, net)
    if not any(n == net for n, *_ in d.labels) and not name_wire(d, net):
        d.wires, d.labels, d.named = before


def _marks(d, net):
    """Where a glyph or a name of the net stands."""
    return {at for n, at, _s in (*d.labels, *d.powers) if n == net}


def _cut(d, net, tips):
    """Cut the wires of a net wherever something of the net meets them."""
    own = [(a, b) for n, a, b in d.wires if n == net]
    points = tips | {p for w in own for p in w} | _marks(d, net)
    rest = [w for w in d.wires if w[0] != net]
    for a, b in own:
        stops = sorted({a, b} | {p for p in points if on_segment(p, a, b)})
        rest += [(net, p, q) for p, q in itertools.pairwise(stops)]
    d.wires = rest


# --- joining a net again ------------------------------------------------------


def _join(d, net, glyph, named):
    """Wire the loose pieces of ``net`` together, or give a piece the ``glyph`` of the net or its
    name, where the net has one (``named``)."""
    pins = {q.at: q for r in d.parts for q in d.pins(r) if q.net == net}
    own = d.own.get(net, ())
    alone = {p for p, q in pins.items() if q.ref in own}
    for _try in range(2 * len(pins) + 1):
        marks = _marks(d, net)
        found = pieces([(a, b) for n, a, b in d.wires if n == net], marks, set(pins))
        bare = sorted((g for g in found if not g & marks), key=lambda g: (len(g), min(g)))
        if not bare or (len(found) < 2 and not (glyph or named)):
            return
        piece = bare[0]
        here = [pins[p] for p in sorted(piece & set(pins))]
        if piece & alone and _mark(d, here, glyph=False):  # no wire from part to part (O7)
            continue
        rest = [g for g in found if g is not piece]
        rest = [g for g in rest if not g & alone] or rest
        goals = {p for g in rest for p in g}
        if glyph or named:
            most = math.inf if own else NAMED  # a clamp or a pull-up is wired however far it is
            if way := _route(d, net, piece, goals, pins, most):
                d.wire(net, *way)
                continue
            if _mark(d, here, glyph):
                continue
        if way := _route(d, net, piece, goals, pins):
            d.wire(net, *way)
        elif glyph and here:  # it may lie on something there
            d.power(net, here[0].at, _turns(d, here[0])[0])
        elif not named:
            named = True
        else:
            msg = f"no way for a wire of {net}"
            raise CannotHoldError(msg)


def _mark(d, pins, glyph) -> bool:
    """Give a loose piece its own glyph or name, off the first of its pins with room for one; a
    glyph also further out, clear of the one on the next pin. With no room off any of them the name
    goes on the tip of a pin."""
    for pin, far in itertools.product(pins, (2, 4, 6) if glyph else (2,)):
        ground = Ground(d, pin.net)
        steps = [point((pin.at[0] + k * G * pin.out[0], pin.at[1] + k * G * pin.out[1]))
                 for k in range(far + 1)]  # fmt: skip
        end = steps[-1]
        costs = [ground.cost(*leg) for leg in itertools.pairwise(steps)]
        if None in costs or max(costs) >= CROSSING:
            continue
        side = STEPS[pin.out]
        ways = {t: d.glyph_boxes(pin.net, end, t) for t in _turns(d, pin)} if glyph \
            else {0: [d.label_box(pin.net, end, side)]}  # fmt: skip
        near = [*ground.texts, *_ways_out(d, pin)]
        ways = {t: _lies_on(boxes, near) for t, boxes in ways.items()
                if not _lies_on(boxes, ground.bodies)}  # fmt: skip
        if not ways:
            continue
        d.wire(pin.net, pin.at, end)
        if glyph:
            d.power(pin.net, end, min(ways, key=ways.get))
        else:
            d.label(pin.net, end, side)
        return True
    if glyph or not pins:
        return False
    pin = pins[0]
    ground = Ground(d, pin.net)
    solid = [*ground.bodies, *ground.texts]

    def hidden(side):
        box = d.label_box(pin.net, pin.at, side)
        return sum(boxes_overlap(box, b) for b in solid)

    d.label(pin.net, pin.at, min(("left", "right"), key=hidden))
    return True


def _ways_out(d, pin):
    """The first steps off the other pins of a part, where their wires will go."""
    out = []
    for q in d.pins(pin.ref):
        if q.net and q.at != pin.at:
            ends = [sorted((v, v + 2 * G * o)) for v, o in zip(q.at, q.out, strict=True)]
            (x0, x1), (y0, y1) = ends
            out.append((x0, y0 - 0.1, x1, y1 + 0.1) if q.out[0] else (x0 - 0.1, y0, x1 + 0.1, y1))
    return out


def _lies_on(boxes, others):
    return sum(boxes_overlap(b, o) for b in boxes for o in others)


def _turns(d, pin):
    """The rotations of a glyph off the pin, the best one first: as it hangs or stands, or lying
    as the pin does."""
    down = d.is_ground(pin.net)
    upright = 180 if pin.out == ((0, -1) if down else (0, 1)) else 0
    lying = {(1, 0): 90, (-1, 0): 270}.get(pin.out)
    return [upright] if lying is None else [upright, lying if down else (lying + 180) % 360]


def _route(d, net, piece, goals, pins, most=math.inf):
    """The points of the cheapest wire from a piece of a net to one of ``goals``; none without
    one that costs at ``most`` so much."""
    legs = [(a, b) for n, a, b in d.wires if n == net and a in goals]
    starts = {p: pins[p].out if p in pins else None for p in piece}
    return route(d, Ground(d, net), starts, goals, legs, most)[0]
