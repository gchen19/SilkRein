"""Two shapes a reader knows at a glance: parts that are alike in one column with upright rails,
and a filter on one straight wire with its parts to ground below."""

from __future__ import annotations

import collections
import itertools
import math

from ..rule_layout.grid import G, drawn_width, point
from .boxes import extent
from .glyphs import put_symbol
from .moving import carried, stand_up
from .router import TURNS, join_pins, net_cost
from .verdict import faults_of, worse
from .wiring import all_pieces, copied, drop_piece, flood, is_rail, natural, piece_at, take_over

ALIKE = 4  # parts that are alike make an array


def arrays(d, done):
    """Parts that are alike and share their nets, as the LEDs of a matrix, stand in one column,
    and each shared net is one upright rail beside it."""
    by = collections.defaultdict(list)
    for r, p in sorted(d.parts.items(), key=lambda t: natural(t[0])):
        by[p.symbol].append(r)
    for _symbol, refs in sorted(by.items()):
        if len(refs) < ALIKE or d.buses:
            continue
        nets = {r: {q.num: q.net for q in d.pins(r)} for r in refs}
        shared = [
            n
            for n in nets[refs[0]]
            if nets[refs[0]][n] and all(nets[r].get(n) == nets[refs[0]][n] for r in refs)
        ]
        shared = [
            n
            for n in shared
            if not d.is_ground(nets[refs[0]][n])
            and not any(x[0] == nets[refs[0]][n] for x in d.powers)
        ]
        if len(shared) > 1 and len({nets[refs[0]][n] for n in shared}) == len(shared):
            new = _column(d, refs, shared, {n: nets[refs[0]][n] for n in shared})
            more = len(refs) * len(shared) * (len(shared) - 1) // 2 + 8
            if new is not None and not worse(faults_of(d), faults_of(new), crossings=more):
                take_over(d, new)
                done["arrays in a column"] += 1


def _column(d, refs, shared, nets):
    """The drawing with these parts in a column, their shared nets as rails; nothing when they do
    not fit one."""
    refs = sorted(
        refs,
        key=lambda r: natural(next((q.net for q in d.pins(r) if q.net and q.num not in shared), r)),
    )
    pose = collections.Counter(
        (d.parts[r].rotation_deg, d.parts[r].mirror)
        for r in refs
        if {q.out for q in d.pins(r) if q.num in shared} in ({(1, 0)}, {(-1, 0)})
    )
    own = {q.net for r in refs for q in d.pins(r) if q.net and q.num not in shared}
    many = collections.Counter(q.net for r in d.parts for q in d.pins(r) if q.net in own)
    if not pose or any(v > 1 for v in many.values()):
        return None
    (rot, mirror), _n = pose.most_common(1)[0]
    way = next(
        q.out[0]
        for r in refs
        if (d.parts[r].rotation_deg, d.parts[r].mirror) == (rot, mirror)
        for q in d.pins(r)
        if q.num in shared
    )
    stop = {
        (n, min(reach)) for (n, _a), (reach, _on) in all_pieces(d).items() if n in nets.values()
    }
    groups, seen = [], set(refs)
    for r in sorted(d.parts, key=natural):
        if r not in seen:
            group = flood(d, r, stop)
            if group & set(refs) or len(group) > 8:
                return None
            groups.append(group)
            seen |= group
    new = copied(d)
    for n in nets.values():  # the shared nets are drawn anew
        new.wires = [w for w in new.wires if w[0] != n]
        new.labels = [x for x in new.labels if x[0] != n]
    named = {x[0] for x in d.labels}
    for r in refs:
        for q in d.pins(r):
            if q.net and q.num not in shared:
                drop_piece(new, q.net, piece_at(new, q.net, q.at)[0])
    box, x0, y0 = d.body(refs[0]), *d.parts[refs[0]].at_mm
    tall = max(box[3] - box[1], box[2] - box[0])
    step = (math.ceil(tall / G / 2) * 2 + 4) * G  # two lines of text between two parts
    others = copied(new)
    for r in refs:
        others.parts.pop(r)
    rows, ends = {n: [] for n in shared}, []
    for i, r in enumerate(refs):
        new.place(r, point((x0, y0 + i * step)), rot, mirror)
        new.text.pop(r, None)
        for q in new.pins(r):
            if q.num in shared:
                rows[q.num].append(q.at)
            elif q.net:
                wide = math.ceil(drawn_width(q.net) / G) + 1
                tip = point((q.at[0] + q.out[0] * wide * G, q.at[1]))
                new.wires.append((q.net, *sorted((q.at, tip))))
                new.labels.append((q.net, tip, "left" if q.out[0] > 0 else "right"))
        ends.append(new.body(r))
    order = sorted(shared, key=lambda n: rows[n][0][1])
    place = {nets[n]: k for k, n in enumerate(order)}  # what drives the first rail stands first
    groups.sort(
        key=lambda g: min(
            (place[q.net] for r in g for q in d.pins(r) if q.net in place), default=len(order)
        )
    )
    top = (
        math.floor(min(b[1] for b in ends) / G) * G
    )  # a body may end between two lines of the grid
    rail = {}
    for j, n in enumerate(order):
        x = rows[n][0][0] + way * (4 + 4 * j) * G
        rail[n] = x
        high = (
            point((x, top - (1 + 2 * (len(order) - j)) * G))
            if nets[n] in named
            else (x, rows[n][0][1])
        )
        stops = [high, *((x, p[1]) for p in rows[n])]
        new.wires += [(nets[n], point(a), point(b)) for a, b in itertools.pairwise(stops) if a != b]
        new.wires += [(nets[n], *sorted((p, point((x, p[1]))))) for p in rows[n]]
        if nets[n] in named:
            new.labels.append((nets[n], high, "right" if way > 0 else "left"))
    return _beside(
        new,
        groups,
        set(nets.values()),
        max(rail.values()) if way > 0 else min(rail.values()),
        way,
        top,
    )


def _beside(new, groups, shared, edge, way, top):
    """The other parts of the block, each group as it was drawn, one below the other beside the
    rails."""
    y = top
    for group in groups:
        x0, y0, x1, y1 = extent(new, group)
        ex = edge + way * 10 * G - (x0 if way > 0 else x1)
        ey = y - y0
        ex, ey = round(ex / G) * G, round(ey / G) * G

        def to(p, ex=ex, ey=ey):
            return point((p[0] + ex, p[1] + ey))

        got = carried(new, group, to, keep_text=True)
        if got is None:
            return None
        moved = got[0]
        new.wires, new.labels, new.powers, new.parts, new.text = (
            moved.wires,
            moved.labels,
            moved.powers,
            moved.parts,
            moved.text,
        )
        y += y1 - y0 + 6 * G
    for group in groups:
        for r in sorted(group):
            for q in new.pins(r):
                if q.net in shared and not join_pins(new, q.net, [q]):
                    return None
    return new


def chained(d, done):
    """A block that is one chain (a filter between a chip and an antenna) stands on one straight
    wire: its name at the left, the parts to ground below their place on it, the part it leads to
    at its end."""
    way = None if d.buses else _chain(d)
    new = way and _in_line(d, *way)
    if not new or worse(faults_of(d), faults_of(new)):
        return
    if (
        sum(net_cost(d, n) - net_cost(new, n) for n in {w[0] for w in (*d.wires, *new.wires)})
        > TURNS
    ):
        take_over(d, new)
        done["chains on a straight wire"] += 1


def _chain(d):
    """``(nets, parts between them, {net: parts to ground}, the part at the end)``, or nothing."""
    steps, feet, last, on = {}, collections.defaultdict(list), [], collections.defaultdict(list)
    for r in sorted(d.parts, key=natural):
        pins = d.pins(r)
        nets = [q.net for q in pins if q.net and not d.is_ground(q.net)]
        if any(is_rail(d, n) for n in nets) or not nets:
            return None
        if len(pins) == 2 and len(set(nets)) == 2:
            steps[r] = nets
            for n in nets:
                on[n].append(r)
        elif len(pins) == 2 and len(nets) == 1 and all(q.net for q in pins):
            feet[nets[0]].append(r)
        else:
            last.append((r, nets))
    ends = [n for n, refs in on.items() if len(refs) == 1]
    named = {x[0] for x in d.labels}
    if (
        len(steps) < 2
        or not feet
        or len(ends) != 2
        or len(last) != 1
        or len(last[0][1]) != 1
        or last[0][1][0] not in ends
    ):
        return None
    goal = last[0][1][0]
    path, parts = [next(n for n in ends if n != goal)], []
    while path[-1] != goal:
        r = next((r for r in on[path[-1]] if r not in parts), None)
        if r is None:
            return None
        parts.append(r)
        path.append(next(n for n in steps[r] if n != path[-1]))
    if len(parts) < len(steps) or set(feet) - set(path) or named != {path[0]}:
        return None
    return path, parts, feet, last[0][0]


def _in_line(d, path, parts, feet, last):
    """The drawing of a chain on one straight wire: ``parts`` lie on it between the nets of
    ``path``, ``feet`` hang from it to ground, ``last`` is the part at its end."""
    new = copied(d)
    new.wires, new.labels, new.powers, new.text = [], [], [], {}
    x, y = (round(v / G) * G for v in extent(d, set(d.parts))[:2])
    at = [point((x, y))]
    new.labels.append((path[0], at[0], "right"))
    x += (math.ceil(drawn_width(path[0]) / G) + 1) * G
    for i, net in enumerate(path):
        for r in feet.get(net, ()):
            top = next(q for q in new.pins(r) if q.net == net)
            x += 0 if len(at) == 1 and not i else 3 * G
            if not stand_up(new, r, top.num, point((x, y))):
                return None
            at.append(point((x, y)))
            foot = next(q for q in new.pins(r) if q.num != top.num)
            new.powers.append((foot.net, foot.at, 0))
            x += (
                math.ceil(max(drawn_width(r), drawn_width(str(d.parts[r].value or ""))) / G) * G
            )  # its texts
        if i < len(parts):
            x += 0 if len(at) == 1 else 3 * G
            far = _lying(new, parts[i], net, point((x, y)))
            if far is None:
                return None
            at.append(point((x, y)))
        else:
            q = next(q for q in new.pins(last) if q.net == net)
            if q.out == (1, 0):
                return None
            x += 4 * G
            tip = point((x, y - 2 * G * q.out[1]))
            home = new.parts[last].at_mm
            new.place(
                last,
                point((home[0] + tip[0] - q.at[0], home[1] + tip[1] - q.at[1])),
                new.parts[last].rotation_deg,
                new.parts[last].mirror,
            )
            at += [point((x, y)), tip]
        new.wires += [(net, *sorted(w)) for w in itertools.pairwise(at) if w[0] != w[1]]
        if i < len(parts):
            at, x = [far], far[0]
    for q in new.pins(last):
        if q.net and d.is_ground(q.net) and not put_symbol(new, q.net, [q.at]):
            return None
    return new


def _lying(d, ref, net, at):
    """Lay a part with two pins down with its pin on ``net`` at this point, looking left; where
    the other pin is."""
    for turn in (0, 90, 180, 270):
        d.place(ref, d.parts[ref].at_mm, turn, None)
        q = next(q for q in d.pins(ref) if q.net == net)
        if q.out == (-1, 0):
            home = d.parts[ref].at_mm
            d.place(ref, point((home[0] + at[0] - q.at[0], home[1] + at[1] - q.at[1])), turn, None)
            return next(q.at for q in d.pins(ref) if q.net != net)
    return None
