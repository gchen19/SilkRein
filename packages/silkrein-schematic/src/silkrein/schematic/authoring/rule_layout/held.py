"""A finished drawing with some parts put where somebody moved them by hand.

Everything else stays where it is. The wires that led to a moved part go, and so do the wires,
glyphs and names it now lies on. Then every net that fell apart is joined again: each loose
piece is wired to the nearest copper of its net, round the bodies and the foreign pins; far from
it, a supply or ground gets a glyph of its own, and a named net its name. A signal that no wire
can reach any more is joined by name too.
"""

from __future__ import annotations

import copy
import heapq
import itertools
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace

from silkrein.core.authoring.sch.net_roles import is_ground_net

from .connectivity import netcheck
from .counts import solid_body
from .grid import G, boxes_overlap, on_segment, point, segment_in_box
from .net_names import name_wire, unnamed
from .sheet import Drawing

_STEPS = {(1, 0): "right", (-1, 0): "left", (0, -1): "up", (0, 1): "down"}
_BEND, _CROSSING, _TEXT = 4, 12, 6  # what a wire costs besides its length, in grid steps
_NAMED = 24  # a wire that costs more is not drawn where a glyph or a name can stand
_ROOM = 12  # grid steps a wire may leave the drawing by
_CLEAR = 0.6  # millimetres a wire keeps from a body


class CannotHoldError(ValueError):
    """The moved parts cannot be wired where they stand."""


def hold(d: Drawing, poses: Mapping[str, tuple]) -> Drawing:
    """A copy of ``d`` with ``{ref: ((x, y), rotation, mirror)}`` as given. Raises
    :class:`CannotHoldError` when a part cannot be wired there."""
    out = copy.copy(d)
    for name in ("wires", "labels", "powers", "regions"):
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
    if in_bus := sorted(broken & {n for members, *_ in out.buses for n in members}):
        msg = f"{', '.join(in_bus)} runs in a bus"
        raise CannotHoldError(msg)
    for net in sorted(broken):
        _prune(out, net)
        _join(out, net, net in glyphs or is_ground_net(net), net in named)
    if wrong := netcheck(out):
        msg = f"{', '.join(sorted(map(str, wrong)))} cannot be wired to the moved parts"
        raise CannotHoldError(msg)
    out.named -= set(told)
    for net in unnamed(out, told):
        name_wire(out, net)
    return out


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
    leads = [(q.at, _inward(q)) for q in pins]
    hit = set()

    def free(net, a, b):
        return not (
            any(segment_in_box(a, b, box) for box in bodies)
            or any(q.net != net and on_segment(q.at, a, b) for q in pins)
            or any(on_segment(p, a, b) and on_segment(q, a, b) for p, q in leads)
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


def _wider(box, by):
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def _inward(q):
    """One grid step from the tip of a pin towards its body."""
    return point((q.at[0] - q.out[0] * G, q.at[1] - q.out[1] * G))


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
        lost = {p for g in _pieces(wires, marks, tips) if not g & tips for p in g}
        if not bare and not lost:
            return
        gone = set(bare) | {w for w in wires if w[0] in lost}
        d.wires = [(n, a, b) for n, a, b in d.wires if n != net or (a, b) not in gone]
        d.labels = [x for x in d.labels if x[0] != net or x[1] not in lost]
        d.powers = [x for x in d.powers if x[0] != net or x[1] not in lost]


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


def _pieces(wires, marks, tips) -> list[set]:
    """The points of a net in groups that hang together by wire, or lie on one another."""
    out: list[tuple[set, list]] = []
    alone = [({p}, []) for p in sorted({*marks, *tips})]
    for start, legs_of in alone + [(set(w), [w]) for w in wires]:
        points, own, apart = start, legs_of, []
        for other, legs in out:
            touch = points & other or any(on_segment(p, *leg) for p in points for leg in legs) \
                or any(on_segment(p, *leg) for p in other for leg in own)  # fmt: skip
            if touch:
                points, own = points | other, own + legs
            else:
                apart.append((other, legs))
        out = [*apart, (points, own)]
    return [p for p, _legs in out]


# --- joining a net again ------------------------------------------------------


def _join(d, net, glyph, named):
    """Wire the loose pieces of ``net`` together, or give a piece the ``glyph`` of the net or its
    name, where the net has one (``named``)."""
    pins = {q.at: q for r in d.parts for q in d.pins(r) if q.net == net}
    for _try in range(2 * len(pins) + 1):
        marks = _marks(d, net)
        found = _pieces([(a, b) for n, a, b in d.wires if n == net], marks, set(pins))
        bare = sorted((g for g in found if not g & marks), key=lambda g: (len(g), min(g)))
        if not bare or (len(found) < 2 and not (glyph or named)):
            return
        piece, goals = bare[0], {p for g in found if g is not bare[0] for p in g}
        way, cost = _route(d, net, piece, goals, pins)
        if way and (cost <= _NAMED or not (glyph or named)):
            d.wire(net, *way)
            continue
        here = [pins[p] for p in sorted(piece & set(pins))]
        if (glyph or named) and _mark(d, here, glyph):
            continue
        if not way and not (glyph or named):
            named = True
            continue
        if not way:
            msg = f"no way for a wire of {net} from {here[0].ref}"
            raise CannotHoldError(msg)
        d.wire(net, *way)


def _mark(d, pins, glyph) -> bool:
    """Give a loose piece its own glyph or name, off the first of its pins with room for one; with
    no room off any of them the name goes on the tip of a pin."""
    for pin in pins:
        ground = _Ground(d, pin.net)
        step = point((pin.at[0] + G * pin.out[0], pin.at[1] + G * pin.out[1]))
        end = point((pin.at[0] + 2 * G * pin.out[0], pin.at[1] + 2 * G * pin.out[1]))
        costs = [ground.cost(pin.at, step), ground.cost(step, end)]
        if None in costs or max(costs) >= _CROSSING:
            continue
        side, rot = _STEPS[pin.out], 180 if pin.out == _against(pin.net) else 0
        boxes = d.glyph_boxes(pin.net, end, rot) if glyph else [d.label_box(pin.net, end, side)]
        if any(boxes_overlap(b, body) for b in boxes for body in ground.bodies):
            continue
        d.wire(pin.net, pin.at, end)
        if glyph:
            d.power(pin.net, end, rot)
        else:
            d.label(pin.net, end, side)
        return True
    if glyph or not pins:
        return False
    pin = pins[0]
    ground = _Ground(d, pin.net)
    solid = [*ground.bodies, *ground.texts]

    def hidden(side):
        box = d.label_box(pin.net, pin.at, side)
        return sum(boxes_overlap(box, b) for b in solid)

    d.label(pin.net, pin.at, min(("left", "right"), key=hidden))
    return True


def _against(net):
    """The way a glyph of the net does not point."""
    return (0, -1) if is_ground_net(net) else (0, 1)


def _grid(p):
    """The point in grid steps; a part off the grid cannot be wired."""
    x, y = p[0] / G, p[1] / G
    if abs(x - round(x)) > 0.01 or abs(y - round(y)) > 0.01:
        msg = "a moved part stands off the 1.27 mm grid"
        raise CannotHoldError(msg)
    return round(x), round(y)


class _Ground:
    """What a wire of one net meets on its way."""

    def __init__(self, d, net):
        pins = [q for r in d.parts for q in d.pins(r)]
        bodies = [(d.body(r), d.pins(r)) for r in d.parts]
        bodies += [(b, ()) for n, *g in d.powers if n != net for b in d.glyph_boxes(n, *g)[:1]]
        self.bodies = [solid_body(_wider(b, _CLEAR), qs) for b, qs in bodies]
        self.texts = [b for p in d.powers for b in d.glyph_boxes(*p)[1:]]
        self.texts += [d.label_box(*x) for x in d.labels] + [d.note_box(*n) for n in d.notes]
        self.foreign = [(a, b) for n, a, b in d.wires if n != net]
        self.pins = {q.at for q in pins if q.net != net}
        self.leads = [(q.at, _inward(q)) for q in pins]

    def cost(self, a, b):
        """The price of the step from ``a`` to ``b``, ``None`` where no wire can go."""
        if any(segment_in_box(a, b, box) for box in self.bodies) or b in self.pins:
            return None
        if any(on_segment(a, *w) and on_segment(b, *w) for w in self.leads):
            return None
        price = 1 + _TEXT * any(segment_in_box(a, b, box) for box in self.texts)
        for c, e in self.foreign:
            if on_segment(b, c, e):
                if b in (c, e) or on_segment(a, c, e):
                    return None
                price += _CROSSING
        return price


def _route(d, net, piece, goals, pins):
    """``(points, cost)`` of the cheapest wire from a piece of a net to one of ``goals``;
    ``([], 0)`` without one."""
    ground = _Ground(d, net)
    targets = set(goals)
    for n, a, b in d.wires:
        if n == net and a in goals:
            (x0, y0), (x1, y1) = sorted((_grid(a), _grid(b)))
            targets |= {point((x * G, y * G)) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}
    x0, y0, x1, y1 = d.extent()
    room = _ROOM * G
    count = itertools.count()
    heap, seen = [], set()
    for p in sorted(piece):
        way = pins[p].out if p in pins else None
        heapq.heappush(heap, (0, next(count), _grid(p), way, (_grid(p),)))
    while heap and targets:
        cost, _n, at, way, path = heapq.heappop(heap)
        if (at, way) in seen:
            continue
        seen.add((at, way))
        here = point((at[0] * G, at[1] * G))
        if here in targets:
            return [point((x * G, y * G)) for x, y in _corners(path)], cost
        for step in _STEPS:
            if way and step == (-way[0], -way[1]):
                continue
            to = (at[0] + step[0], at[1] + step[1])
            there = point((to[0] * G, to[1] * G))
            if not (x0 - room <= there[0] <= x1 + room and y0 - room <= there[1] <= y1 + room):
                continue
            price = ground.cost(here, there)
            if price is not None:
                turn = _BEND if way and step != way else 0
                heapq.heappush(heap, (cost + price + turn, next(count), to, step, (*path, to)))
    return [], 0


def _corners(path):
    """The points where the path turns, with its two ends."""
    keep = [
        b
        for a, b, c in zip(path, path[1:], path[2:], strict=False)
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1])
    ]
    return [path[0], *keep, path[-1]]
