"""Parts, and small groups of them, that look away from what they are wired to are turned over."""

from __future__ import annotations

import itertools
import math
from dataclasses import replace

from ..rule_layout.grid import G, point, snap
from .boxes import overlap
from .glyphs import put_symbol
from .moving import carried, flipped, join_loose
from .router import TURNS, join_pins, net_cost
from .verdict import faults_of, worse
from .wiring import (
    all_pieces,
    copied,
    drop_piece,
    flood,
    free_end,
    is_rail,
    named_in,
    piece_at,
    take_over,
)


def mirrored(d, done):
    """A small part turned over, with what hangs on it alone, when its wires get shorter by it."""
    for ref in sorted(d.parts):
        pins = [q for q in d.pins(ref) if q.net]
        kind = d.kinds.get(ref) or ""
        pair = kind == "diode" and len(pins) == 3
        if not (pair or (kind in ("oscillator", "crystal") and len({q.net for q in pins}) > 2)):
            continue
        if any(
            r != ref
            and (o.symbol, o.rotation_deg, o.mirror)
            == (d.parts[ref].symbol, d.parts[ref].rotation_deg, d.parts[ref].mirror)
            for r, o in d.parts.items()
        ):
            continue  # a row of parts that stand alike stays alike
        old, best = faults_of(d), None
        was = _look(d, ref, pair)
        for axis, dx in itertools.product(
            ("x", "y", "xy") if pair else ("y",),
            (0, 4, 8, 12, 16, 20, -4, -8, -12) if pair else (0, 4, -4),
        ):
            if dx and axis == "x":
                continue
            new = _turned(d, ref, axis, pair, dx)
            if new is None:
                continue
            now = _look(new, ref, pair) + abs(dx) / 2 + 10 * _tight(new, ref)
            if now < was - 3 and (best is None or now < best[0]) and not worse(old, faults_of(new)):
                best = now, new
        if best:
            take_over(d, best[1])
            done["parts turned over"] += 1


def _tight(d, ref) -> bool:
    """Would its texts read as one with those of the part beside it?"""
    boxes = {
        r: [
            d.text_box(t, x, y, j)
            for t, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False)
        ]
        for r in d.parts
    }
    return any(
        overlap(a, b, -1.5) for r in d.parts if r != ref for b in boxes[r] for a in boxes[ref]
    )


def _look(d, ref, pair):
    """What the wires of the part cost, a supply at a pin that points down, and a wired pin that
    looks away from its chip."""
    pins = [q for q in d.pins(ref) if q.net]
    down = any(q.out == (0, 1) and not d.is_ground(q.net) and is_rail(d, q.net) for q in pins)
    away = 0
    for q in pins:
        chips = [o for o in piece_at(d, q.net, q.at)[1] if o.ref != ref and len(d.pins(o.ref)) > 3]
        away += bool(chips) and all((o.at[0] - q.at[0]) * q.out[0] < 0 for o in chips)
    return (
        sum(net_cost(d, n) for n in {q.net for q in pins})
        + 20 * (pair and down)
        + 40 * (pair and away)
    )


def _turned(d, ref, axis, pair, dx=0):
    """The drawing with ``ref`` mirrored and what hangs on it alone wired again, ``dx`` further
    along; nothing when that does not work out. ``pair``: a diode pair, whose neighbours stay
    where they are."""
    new, pins = copied(d), [q for q in d.pins(ref) if q.net]
    group, outer = {ref}, []
    for q in pins:
        reach, on = piece_at(d, q.net, q.at)
        others = {o.ref for o in on} - {ref}
        if (
            others
            and not pair
            and is_rail(d, q.net)
            and all(len(d.pins(o)) == 2 for o in others)
            and not named_in(d, q.net, reach)
        ):
            group |= others
        elif others or named_in(d, q.net, reach):
            outer.append(q)
    for r in group - {ref}:  # a satellite touches nothing but the group
        for q in d.pins(r):
            if not q.net or {o.ref for o in piece_at(d, q.net, q.at)[1]} - group:
                return None
    x0, x1 = (
        min(q.at[0] for r in group for q in d.pins(r)),
        max(q.at[0] for r in group for q in d.pins(r)),
    )
    cx = snap((x0 + x1) / 2)
    ys = [q.at[1] for q in d.pins(ref)]
    cy = snap(max(set(ys), key=ys.count))

    def to(p):
        return point(
            (
                (2 * cx - p[0] if "y" in axis else p[0]) + dx * G,
                2 * cy - p[1] if "x" in axis else p[1],
            )
        )

    moved, kept = [], {id(q) for q in outer}
    for net in sorted({q.net for r in group for q in d.pins(r) if q.net}):
        for q in [q for r in sorted(group) for q in d.pins(r) if q.net == net]:
            if any(o.net == net and id(o) in kept for o in outer):
                continue
            reach, _on = piece_at(new, net, q.at)
            moved.append(
                (
                    net,
                    [w for w in new.wires if w[0] == net and w[1] in reach],
                    [g for g in new.powers if g[0] == net and g[1] in reach],
                )
            )
            drop_piece(new, net, reach)
    for r in group:
        spots = {q.num: to(q.at) for q in d.pins(r)}
        rot, mirror = flipped(d.parts[r], axis)
        for rt, mr in ((rot, mirror), *itertools.product((0, 90, 180, 270), (None, "x", "y"))):
            new.place(r, to(d.parts[r].at_mm), rt, mr)
            first = new.pins(r)[0]
            ex, ey = spots[first.num][0] - first.at[0], spots[first.num][1] - first.at[1]
            new.parts[r] = replace(
                new.parts[r], at_mm=point((new.parts[r].at_mm[0] + ex, new.parts[r].at_mm[1] + ey))
            )
            if all(math.dist(q.at, spots[q.num]) < 0.01 for q in new.pins(r)):
                break
        else:
            return None
        turned = {"left": "right", "right": "left"}
        words = tuple(
            (*to(c), turned.get(c[2], c[2]) if "y" in axis else c[2]) for c in d.captions(r)
        )
        new.text.pop(r, None)
        if not pair:
            new.text[r] = words
        if r == ref and pair and "x" in axis:  # pin 3 is where the texts stood
            bx = new.body(r)
            new.text[r] = (
                ((bx[0] + bx[2]) / 2, bx[3] + 1.5, ""),
                ((bx[0] + bx[2]) / 2, bx[3] + 3.4, ""),
            )
    if pair:
        for net, _w, _g in moved:  # a symbol for each pin, where there is room now
            for q in [q for q in new.pins(ref) if q.net == net]:
                if not put_symbol(new, net, [q.at]):
                    return None
    else:
        for net, wires, glyphs in moved:
            new.wires += [(net, *sorted((to(a), to(b)))) for _n, a, b in wires]
            new.powers += [(net, to(at), {90: 270, 270: 90}.get(r, r)) for _n, at, r in glyphs]
    for q in outer:  # the way to the others is drawn again
        end = next(o for o in new.pins(ref) if o.num == q.num)
        if (end.at, end.out) == (q.at, q.out):
            continue
        free_end(new, q, {ref})
        if not join_pins(new, q.net, [end]):
            return None
        if named_in(d, q.net, piece_at(d, q.net, q.at)[0]) and not named_in(
            new, q.net, piece_at(new, q.net, end.at)[0]
        ):
            return None
    return new


def mirrored_groups(d, done):
    """A part, or a small chain of parts, that looks away from what it goes to is mirrored at the
    point where it is wired on."""
    for _ in range(6):
        pieces, found = all_pieces(d), []
        for (net, at), (_reach, on) in sorted(pieces.items()):
            if any(n == net for n, *_ in d.powers) or len(on) < 2:
                continue
            for r in sorted({q.ref for q in on if len(d.pins(q.ref)) == 2}):
                group = flood(d, r, {(net, at)}, pieces)
                others = {q.ref for q in on} - {r}
                found.append(frozenset(group if not group & others else {r}))
        best, old = None, faults_of(d)
        for group in sorted(set(found), key=sorted):
            if len(group) > 6 or any(len(d.pins(r)) > 2 for r in group):
                continue
            nets = {q.net for r in group for q in d.pins(r) if q.net}
            was = sum(net_cost(d, n) for n in nets)
            xs = [q.at[0] for r in group for q in d.pins(r)]
            if was < TURNS or max(xs) - min(xs) < 0.1:
                continue
            cx = snap((min(xs) + max(xs)) / 2)
            got = carried(d, set(group), lambda p, cx=cx: point((2 * cx - p[0], p[1])), "y")
            if got is None or not got[1] or not join_loose(*got):
                continue
            now = sum(net_cost(got[0], n) for n in nets)
            if (
                now < was - TURNS
                and (best is None or now - was < best[0])
                and not worse(old, faults_of(got[0]))
            ):
                best = now - was, got[0]
        if best is None:
            return
        take_over(d, best[1])
        done["parts mirrored"] += 1
