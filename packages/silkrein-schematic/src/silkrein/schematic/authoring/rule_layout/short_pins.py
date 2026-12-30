"""A supply or ground symbol at a pin that ends on the outline of its part, or inside it.

The pins of some small symbols have no length, and those of some connectors end inside the box.
A symbol right at such a pin lies on the part. A lead straight out of the pin takes it clear.
"""

from __future__ import annotations

from .grid import G, boxes_overlap, point

LONGEST = 6  # grid steps of the lead


def lead_out(d, counts) -> bool:
    """Give each such symbol the shortest lead that takes it off the part. ``counts(d)`` are the
    faults of the drawing by kind: a lead that brings another one is not drawn. True when one
    was."""
    done = False
    for glyph in list(d.powers):
        for q in _short_pins(d, glyph):
            done = _with_lead(d, glyph, q, counts) or done
            break
    return done


def _short_pins(d, glyph):
    """The pins the symbol stands at, or straight before, whose part it lies on."""
    net, at, _rot = glyph
    boxes = d.glyph_boxes(*glyph)
    return [q for r in d.parts if any(boxes_overlap(b, d.body(r)) for b in boxes)
            for q in d.pins(r) if q.net == net and _before(q, at)]


def _before(q, at):
    """Is the point the end of the pin, or on the lead straight out of it?"""
    way = at[0] - q.at[0], at[1] - q.at[1]
    ahead, aside = (way[0] * q.out[0] + way[1] * q.out[1], way[0] * q.out[1] + way[1] * q.out[0])
    return aside == 0 and 0 <= ahead <= LONGEST * G


def _with_lead(d, glyph, q, counts):
    net, at, rot = glyph
    before, powers, wires, local = counts(d), d.powers, d.wires, d.local
    for k in range(1, LONGEST + 1):
        end = point((at[0] + k * G * q.out[0], at[1] + k * G * q.out[1]))
        new = (net, end, rot)
        if any(boxes_overlap(b, d.body(q.ref)) for b in d.glyph_boxes(*new)):
            continue
        d.powers = [new if g == glyph else g for g in powers]
        d.wires = [*wires, (net, q.at, end)]  # from the pin: a lead of its own may cross its box
        d.local = {end if p == at else p for p in local}
        now = counts(d)
        if sum(now.values()) < sum(before.values()) and \
                all(n <= before.get(kind, 0) for kind, n in now.items()):
            return True
        d.powers, d.wires, d.local = powers, wires, local
    return False
