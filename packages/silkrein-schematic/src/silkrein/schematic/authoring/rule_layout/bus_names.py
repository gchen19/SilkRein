"""The name of a bus, put on it once everything else on the sheet has its place."""

from __future__ import annotations

import itertools

from .buses import walk
from .grid import G, boxes_overlap, drawn_width, on_segment, segment_in_box
from .scene import Scene

ENDS, ALONG, TAIL = 30, 50, 70  # the middle of a level stroke is best, a tail comes last
FAR = 14  # grid steps a tail may be long


def name_buses(d):
    """Put the name of each bus that has none yet where nothing else is: over a level stroke, over
    an end, along an upright stroke, or at the end of a tail that lengthens the bus."""
    for i, (members, points, named, _side) in enumerate(d.buses):
        if named:
            continue
        strokes = [tuple(sorted(s)) for s in itertools.pairwise(points)]
        text, sc = d.bus_name(members), Scene(d)
        spots = _spots(strokes, drawn_width(text))
        found = next((s for s in spots if _free(d, sc, text, s)), None)
        found = found or min(spots, key=lambda s: _hidden(d, sc, text, s))
        _cost, at, side, foot = found
        longer = walk([*strokes, tuple(sorted((foot, at)))]) if foot != at else points
        d.buses[i] = (members, tuple(longer), at, side)


def _spots(strokes, wide):
    """``[(cost, point, side the text runs to, where the tail leaves the bus)]``, the best
    first. Without a tail the last one is the point itself."""
    out = []
    for a, b in strokes:
        if a[1] == b[1]:
            n = int((b[0] - a[0] - wide) / G)
            for k in range(n + 1):
                at = (round(a[0] + k * G, 4), a[1])
                out.append((abs(k - n / 2), at, "right", at))
            continue
        for k in range(int((b[1] - a[1] - wide) / G) + 1):
            at = (a[0], round(b[1] - k * G, 4))
            out.append((ALONG + 0.1 * k, at, "up", at))
        for k in range(FAR):
            cost = TAIL + 4 * k if k else ENDS
            for more, end, sg in ((0, a, -1), (2, b, 1)):
                at = (end[0], round(end[1] + sg * k * G, 4))
                out += [(cost + more, at, "right", end), (cost + more + 1, at, "left", end)]
    return sorted(out)


def _free(d, sc, text, spot):
    """Is there room for the name, and for the tail that leads to it?"""
    _cost, at, side, foot = spot
    if any(on_segment(at, a, b) for _n, a, b in d.wires):  # KiCad would join the two
        return False
    if foot != at:
        y0, y1 = sorted((foot[1], at[1]))
        off = 0.3 if at[1] > foot[1] else -0.3
        if not sc.clear((at[0] - 0.3, y0 + off, at[0] + 0.3, y1 + off)):
            return False
    return sc.clear(d.label_box(text, at, side))


def _hidden(d, sc, text, spot):
    """How much lies under the name, where no place is free: only without a tail."""
    cost, at, side, foot = spot
    box = d.label_box(text, at, side)
    under = [*sc.units, *sc.texts, *sc.numbers]
    under += [b for g in d.powers for b in d.glyph_boxes(*g)]
    lines = [w[1:] for w in d.wires] + [s[:2] for s in sc.stubs]
    hits = sum(boxes_overlap(box, b) for b in under)
    hits += sum(segment_in_box(*w, box) for w in lines)
    joins = any(on_segment(at, *w) for w in lines)  # KiCad would join the wire to the bus
    return foot != at, joins, hits, cost
