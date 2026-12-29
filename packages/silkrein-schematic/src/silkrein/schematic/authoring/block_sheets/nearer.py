"""Small parts wired to the pin that only a name joined them to, and wires without detours."""

from __future__ import annotations

import collections
import itertools
import re

from ..rule_layout.emission import split_wire
from ..rule_layout.grid import G, point
from ..rule_layout.scene import Scene
from .moving import carried, roomy
from .router import join_pins, net_cost, route_price, under_name
from .verdict import faults_of, worse
from .wiring import (
    all_pieces,
    copied,
    flood,
    free_end,
    natural,
    on_wires,
    piece_at,
    ports_of,
    reach_of,
    take_over,
    trim,
    wire_graph,
)

TAIL, BENT = 40, 18  # a wire to a name: too long when straight, and when it bends twice
DETOUR = 8  # steps of wire and bends a part must lose to be moved


def brought_near(d, done):
    """A small part that only a name joins to a pin of the block goes to that pin and is wired to
    it."""
    ports = ports_of(d)
    rails = {n for n, *_ in d.powers}
    names = collections.Counter(n for n, *_ in d.labels)
    for net in sorted({n for n, k in names.items() if k > 1} - rails):
        for _ in range(4):
            pieces = all_pieces(d)
            mine = [(on, reach) for (n, _a), (reach, on) in sorted(pieces.items()) if n == net]
            if len(mine) < 2:
                break
            home = max(mine, key=lambda t: max(len(d.pins(q.ref)) for q in t[0]))
            loose = []
            for on, reach in mine:
                group = flood(d, on[0].ref, (), pieces)
                if (
                    on is not home[0]
                    and len(group) < 4
                    and all(len(d.pins(r)) == 2 for r in group)
                    and not any(x[0] != net and x[1] in reach_of(d, group) for x in d.labels)
                ):
                    loose.append((len(group), min(reach), group, on, reach))
            old, best = faults_of(d), None
            for _n, _p, group, on, reach in sorted(loose, key=lambda t: t[:2]):
                bare = _without_name(d, net, reach)
                start = on[0]
                goals = sorted(home[1])
                spots = []
                for gx, gy in goals:
                    for dx, dy in itertools.product(range(-24, 26, 2), range(-10, 26, 2)):
                        spots.append((abs(dx) + abs(dy), point((gx + dx * G, gy + dy * G))))
                tried = 0
                for _c, spot in sorted(set(spots)):
                    ex, ey = spot[0] - start.at[0], spot[1] - start.at[1]
                    got = carried(
                        bare,
                        group,
                        lambda p, ex=ex, ey=ey: point((p[0] + ex, p[1] + ey)),
                        keep_text=True,
                    )
                    if got is None or not all(roomy(got[0], r, 0.6) for r in group):
                        continue
                    new = got[0]
                    before = len(new.wires)
                    end = next(o for o in new.pins(start.ref) if o.num == start.num)
                    if not join_pins(new, net, [end], on_wires(new, net, home[1]) | set(home[1])):
                        continue
                    price = route_price([(a, b) for _n2, a, b in new.wires[before - 1 :]])
                    named = _one_name(new, net, bool(ports.get(net)) or net in ports)
                    if (best is None or price < best[0]) and not worse(old, faults_of(named)):
                        best = price, named
                    tried += 1
                    if tried > 24:
                        break
                if best:
                    break
            if best is None:
                break
            take_over(d, best[1])
            done["small parts wired to their pin"] += 1


def _without_name(d, net, reach):
    """The drawing without the name of one piece and the wire that only led to it."""
    new = copied(d)
    new.labels = [x for x in new.labels if x[0] != net or x[1] not in reach]
    trim(new, net)
    return new


def _one_name(d, net, wanted):
    """Once wires join all pins of the net, one name is enough, and an unnamed net needs none."""
    mine = [on for (n, _a), (_r, on) in all_pieces(d).items() if n == net]
    if len(mine) > 1 or wanted or not net.startswith("Net-("):
        return d
    new = copied(d)
    new.labels = [x for x in new.labels if x[0] != net]
    trim(new, net)
    return new


def short_tails(d, done):
    """The name of a net does not stand at the end of a long wire that carries nothing else."""
    rails = {n for n, *_ in d.powers}
    for net, at, side in sorted(d.labels):
        if net in rails or side not in ("left", "right"):
            continue
        near = wire_graph(d, net)
        held = {q.at for r in d.parts for q in d.pins(r) if q.net == net}
        if len(near.get(at, ())) != 1 or at in held:
            continue
        run = [at, next(iter(near[at]))]
        while run[-1] not in held and len(near[run[-1]]) == 2:
            run.append(next(p for p in near[run[-1]] if p != run[-2]))
        size = sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in itertools.pairwise(run)) / G
        bends = sum(
            (a[0] == b[0]) != (b[0] == c[0]) for a, b, c in zip(run, run[1:], run[2:], strict=False)
        )
        if size < TAIL and not (bends > 1 and size > BENT):
            continue
        bare = copied(d)
        bare.labels.remove((net, at, side))
        trim(bare, net)
        points = set(wire_graph(bare, net)) | held
        old, was, best = faults_of(d), net_cost(d, net), None
        for p, way, k in itertools.product(sorted(points), (-1, 1), range(7)):
            new, tip = copied(bare), point((p[0] + way * k * G, p[1]))
            if k:
                new.wires.append((net, *sorted((p, tip))))
            new.labels.append((net, tip, "right" if way > 0 else "left"))
            now = net_cost(new, net) + k
            if (
                (best is None or now < best[0])
                and now < was - BENT
                and not worse(old, faults_of(new))
            ):
                best = now, new
        if best:
            take_over(d, best[1])
            done["names brought to their wire"] += 1


def off_detours(d, done):
    """A small part between a signal and a supply or ground hangs on the straight wire of the
    signal, not at the end of a wire of its own that goes round other parts."""
    for ref in sorted(d.parts, key=natural):
        pins = d.pins(ref)
        if len(pins) != 2 or not re.match("capacitor|resistor", str(d.kinds.get(ref))):
            continue
        foot = [
            q
            for q in pins
            if any(g[:2] == (q.net, q.at) for g in d.powers)
            and len(piece_at(d, q.net, q.at)[1]) == 1
        ]
        if len(foot) != 1:
            continue
        head = next(q for q in pins if q is not foot[0])
        if not head.net or any(g[0] == head.net for g in d.powers):
            continue
        old, cost = faults_of(d), net_cost(d, head.net)
        for new in _hangings(d, ref, head, foot[0]):
            if net_cost(new, head.net) <= cost - DETOUR and not worse(old, faults_of(new)):
                take_over(d, new)
                done["parts taken off a detour"] += 1
                break


def _hangings(d, ref, head, foot):
    """The drawing with the part at each place of the level wires it could hang on or stand on,
    the middle of a long wire first."""
    bare = copied(d)
    free_end(bare, head, {ref})
    bare.powers = [g for g in bare.powers if g[:2] != (foot.net, foot.at)]
    bare.parts.pop(ref)
    bare.text.pop(ref, None)
    down = d.is_ground(foot.net)
    runs = [
        (n, a, b)
        for n, a, b in bare.wires
        if n == head.net and a[1] == b[1] and abs(a[0] - b[0]) > 3 * G
    ]
    for _n, a, b in sorted(runs, key=lambda w: (-abs(w[1][0] - w[2][0]), w)):
        x0, x1 = sorted((a[0], b[0]))
        mid = (x0 + x1) / 2
        for k in sorted(
            range(1, round((x1 - x0) / G)), key=lambda k, x0=x0, mid=mid: abs(x0 + k * G - mid)
        ):
            at = point((x0 + k * G, a[1]))
            if under_name(bare, head.net, at):
                continue
            new = copied(bare)
            new.parts[ref] = d.parts[ref]
            for rot in (0, 180, 90, 270):
                new.place(ref, at, rot)
                q = next(q for q in new.pins(ref) if q.num == head.num)
                if q.out == ((0, -1) if down else (0, 1)):
                    c = new.parts[ref].at_mm
                    new.place(ref, (c[0] + at[0] - q.at[0], c[1] + at[1] - q.at[1]), rot)
                    break
            end = next(q for q in new.pins(ref) if q.num == foot.num).at
            glyph = (foot.net, end, 0)
            boxes = [
                new.body(ref),
                *new.glyph_boxes(*glyph),
                *(
                    new.text_box(t, x, y, j)
                    for t, (x, y, j) in zip(
                        (ref, new.parts[ref].value), new.captions(ref), strict=False
                    )
                ),
            ]
            room = Scene(bare)
            if all(room.clear(b, 0.3) for b in boxes):
                new.powers.append(glyph)
                new.wires = split_wire(new.wires, head.net, at)
                yield new
