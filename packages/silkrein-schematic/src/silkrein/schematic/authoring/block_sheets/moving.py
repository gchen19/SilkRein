"""A part, or a group with its own wires, taken to another place or turned over."""

from __future__ import annotations

import itertools
import math
from dataclasses import replace

from ..rule_layout.grid import point
from ..rule_layout.scene import Scene
from .router import join_pins
from .wiring import copied, drop_piece, free_end, piece_at


def flipped(p, axis):
    """The pose of a part mirrored on the sheet: ``y`` left to right, ``x`` upside down."""
    rot, mirror = int(p.rotation_deg) % 360, p.mirror
    for a in axis:
        # KiCad mirrors the symbol first and turns it then, so the turn runs the other way
        if mirror is None:
            mirror, rot = a, (-rot) % 360
        elif mirror == a:
            mirror, rot = None, (-rot) % 360
        else:
            mirror, rot = None, (180 - rot) % 360
    return rot, mirror


def stand_up(d, ref, top, at) -> bool:
    """The two-pin part upright with its pin ``top`` at the point, its texts on the right."""
    for rot in (0, 180, 90, 270):
        d.place(ref, at, rot)
        q = next(q for q in d.pins(ref) if q.num == top)
        if q.out == (0, -1):
            x0, y0 = d.parts[ref].at_mm
            d.place(ref, (x0 + at[0] - q.at[0], y0 + at[1] - q.at[1]), rot)
            break
    else:
        return False
    d.text.pop(ref, None)
    q = next(q for q in d.pins(ref) if q.num == top)
    return math.dist(q.at, at) < 0.01


def roomy(d, ref, pad) -> bool:
    """Is there nothing but its own wires where the part, its texts and its ground symbol stand?"""
    pins = {q.at for q in d.pins(ref)}
    boxes = [
        d.body(ref),
        *((*p, *p) for p in pins),
        *(
            d.text_box(t, x, y, j)
            for t, (x, y, j) in zip((ref, d.parts[ref].value), d.captions(ref), strict=False)
        ),
    ]
    boxes += [d.glyph_boxes(*g)[0] for g in d.powers if g[1] in pins and d.is_ground(g[0])]
    top = min(p[1] for p in pins)
    box = (
        min(b[0] for b in boxes),
        top + 0.1 + pad,
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )
    bare = copied(d)
    bare.parts.pop(ref)
    bare.wires = [w for w in d.wires if w[1] not in pins and w[2] not in pins]
    bare.powers = [g for g in d.powers if g[1] not in pins]
    return Scene(bare).clear(box, pad)


def stretched(d, line, by, axis=0):
    """A copy with a strip of ``by`` mm put in at ``line``: what lies right of it moves right, and
    left of it to the left for a negative ``by``; ``axis=1``: below and above. Wires grow. Nothing
    when a part stands across the line."""
    bodies = {r: d.body(r) for r in d.parts}
    if any(b[axis] < line < b[axis + 2] for b in bodies.values()):
        return None
    shift = (0, by) if axis else (by, 0)

    def beyond(v):
        return v > line if by > 0 else v < line

    def to(p):
        return point((p[0] + shift[0], p[1] + shift[1])) if beyond(p[axis]) else p

    new = copied(d)
    new.wires = [(n, to(a), to(b)) for n, a, b in d.wires]
    new.labels = [(n, to(at), s) for n, at, s in d.labels]
    new.powers = [(n, to(at), r) for n, at, r in d.powers]
    new.notes = [(t, to(at)) for t, at in d.notes]
    for r, p in d.parts.items():
        if beyond(bodies[r][axis]):
            x, y = p.at_mm
            new.parts[r] = replace(p, at_mm=point((x + shift[0], y + shift[1])))
            if r in d.text:
                new.text[r] = tuple((c[0] + shift[0], c[1] + shift[1], *c[2:]) for c in d.text[r])
    return new


def carried(d, group, to, flip="", keep_text=False):
    """A copy with the parts of ``group``, and the wires, names and symbols only they use, put
    through ``to``; and the pins whose wire to the others is still to be drawn."""
    new, outer, inner = copied(d), [], {}
    for r in sorted(group):
        for q in d.pins(r):
            if not q.net:
                continue
            reach, on = piece_at(d, q.net, q.at)
            if {o.ref for o in on} <= group:
                inner[q.net, min(reach)] = reach
            else:
                outer.append(q)
    moved = []
    for (net, _at), reach in sorted(inner.items()):
        moved.append(
            (
                net,
                [w for w in d.wires if w[0] == net and w[1] in reach],
                [g for g in d.powers if g[0] == net and g[1] in reach],
                [x for x in d.labels if x[0] == net and x[1] in reach],
            )
        )
        drop_piece(new, net, reach)
    for q in outer:
        free_end(new, q, group)
    turned = {"left": "right", "right": "left"} if flip else {}
    for r in sorted(group):
        spots = {q.num: to(q.at) for q in d.pins(r)}
        p = d.parts[r]
        poses = (
            [(p.rotation_deg, p.mirror)]
            if not flip
            else [flipped(p, flip), *itertools.product((0, 90, 180, 270), (None, "x", "y"))]
        )
        for rot, mirror in poses:
            new.place(r, to(p.at_mm), rot, mirror)
            first = new.pins(r)[0]
            ex, ey = spots[first.num][0] - first.at[0], spots[first.num][1] - first.at[1]
            new.parts[r] = replace(
                new.parts[r], at_mm=point((new.parts[r].at_mm[0] + ex, new.parts[r].at_mm[1] + ey))
            )
            if all(math.dist(q.at, spots[q.num]) < 0.01 for q in new.pins(r)):
                break
        else:
            return None
        if keep_text or r in d.text or flip:
            new.text[r] = tuple((*to((c[0], c[1])), turned.get(c[2], c[2])) for c in d.captions(r))
    for net, wires, glyphs, names in moved:
        new.wires += [(net, *sorted((to(a), to(b)))) for _n, a, b in wires]
        new.powers += [
            (net, to(at), {90: 270, 270: 90}.get(t, t) if flip else t) for _n, at, t in glyphs
        ]
        new.labels += [(net, to(at), turned.get(s, s)) for _n, at, s in names]
    return new, outer


def join_loose(new, outer) -> bool:
    """Wire these pins, which lost their wires when their group moved, to their nets again."""
    for q in sorted(outer, key=lambda q: (q.net, q.ref, q.num)):
        end = next(o for o in new.pins(q.ref) if o.num == q.num)
        if not join_pins(new, q.net, [end]):
            return False
    return True
