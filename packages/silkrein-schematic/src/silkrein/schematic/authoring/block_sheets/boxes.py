"""What takes up room on a drawn block, and what runs into what."""

from __future__ import annotations

from ..rule_layout.grid import drawn_width, segment_in_box
from ..rule_layout.scene import box_hit
from ..rule_layout.sources import source_boxes
from .wiring import ports_of, reach_of


def overlap(a, b, by=0.15):  # by < 0: also when that near
    """Do two boxes share more than ``by``? A negative ``by`` also finds what is only that near."""
    return a[0] + by < b[2] and b[0] + by < a[2] and a[1] + by < b[3] and b[1] + by < a[3]


def name_boxes(d):
    """``[(net, point, side, is a flag with the port's shape, box)]``. A port says its name behind
    the point, in the row itself; a plain name stands over its wire."""
    out, done, ports = [], set(), ports_of(d)
    for net, at, side in d.labels:
        flag = bool(ports.get(net)) and net not in done
        done.add(net)
        box = d.label_box(net, at, side)
        if flag:
            w, (x, y) = drawn_width(net) + 2.2, at
            box = {
                "right": (x, y - 0.7, x + w, y + 0.7),
                "left": (x - w, y - 0.7, x, y + 0.7),
                "up": (x - 0.7, y - w, x + 0.7, y),
                "down": (x - 0.7, y, x + 0.7, y + w),
            }[side]
        out.append((net, at, side, flag, box))
    return out


def in_wires(d, glyph):
    """Does a wire run through the symbol, or right beside it? Its own point and lead may touch."""
    at = glyph[1]
    return any(
        box_hit(a, b, bx, 0.3 if at not in (a, b) else -0.1)
        and not (n == glyph[0] and at in (a, b) and _outside(at, a, b, glyph, d))
        for n, a, b in d.wires
        for bx in d.glyph_boxes(*glyph)
    )


def _outside(at, a, b, glyph, d):
    """Does the wire leave the symbol's point away from its drawing?"""
    x0, y0, x1, y1 = d.glyph_boxes(*glyph)[0]
    far = b if a == at else a
    mid = ((x0 + x1) / 2 - at[0], (y0 + y1) / 2 - at[1])
    return (far[0] - at[0]) * mid[0] + (far[1] - at[1]) * mid[1] <= 1e-6


def struck(d) -> list:
    """The ports whose name one of their own wires runs through: ``[place in the list of
    names]``."""
    return [
        i
        for i, (net, _at, _side, flag, (x0, y0, x1, y1)) in enumerate(name_boxes(d))
        if flag
        and any(
            n == net and segment_in_box(a, b, (x0 + 0.5, y0 + 0.2, x1 - 0.5, y1 - 0.2))
            for n, a, b in d.wires
        )
    ]


def sources_struck(d, by=0.3) -> list:
    """The nets that nothing drives and whose mark at the open wire end another wire or name runs
    through."""
    return sorted(
        net
        for net, (x0, y0, x1, y1) in source_boxes(d)
        if any(n != net and segment_in_box(a, b, (x0 - by, y0, x1 + by, y1)) for n, a, b in d.wires)
        or any(
            n != net and overlap(d.label_box(n, at, side), (x0, y0, x1, y1), 0.1)
            for n, at, side in d.labels
        )
    )


def extent(d, group):
    """What the parts of the group and their own wires, names and symbols cover."""
    boxes = [b for r in group for b in d.bodies(r).values()]
    boxes += [
        d.text_box(t, x, y, j)
        for r in group
        for t, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False)
    ]
    reach = reach_of(d, group)
    boxes += [(*p, *p) for p in reach] + [(*q.at, *q.at) for r in group for q in d.pins(r)]
    own = {(q.net, p) for r in group for q in d.pins(r) if q.net for p in reach}
    boxes += [b for g in d.powers if (g[0], g[1]) in own for b in d.glyph_boxes(*g)]
    boxes += [b for n, at, _s, _f, b in name_boxes(d) if (n, at) in own]
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )
