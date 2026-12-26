"""What is on the sheet already, and whether something new may go there."""

from __future__ import annotations

import itertools

from .clock import check
from .grid import G, boxes_overlap
from .sources import source_boxes
from .symbol_texts import symbol_texts


def _box_hit(a, b, bx, pad=0.0):
    return (
        max(min(a[0], b[0]), bx[0] - pad) < min(max(a[0], b[0]), bx[2] + pad) - 1e-6
        or (a[0] == b[0] and bx[0] - pad + 1e-6 < a[0] < bx[2] + pad - 1e-6)
    ) and (
        max(min(a[1], b[1]), bx[1] - pad) < min(max(a[1], b[1]), bx[3] + pad) - 1e-6
        or (a[1] == b[1] and bx[1] - pad + 1e-6 < a[1] < bx[3] + pad - 1e-6)
    )


def _touch(a, b, c, e):
    """Do two axis-parallel segments share a point?"""
    # asked millions of times on a big sheet: no calls, and out at the first axis apart
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = a, b, c, e
    if x0 > x1:
        x0, x1 = x1, x0
    if x2 > x3:
        x2, x3 = x3, x2
    if x0 > x3 + 1e-6 or x2 > x1 + 1e-6:
        return False
    if y0 > y1:
        y0, y1 = y1, y0
    if y2 > y3:
        y2, y3 = y3, y2
    return y0 <= y3 + 1e-6 and y2 <= y1 + 1e-6


def _meets_wire(net, a, b, wire, touch, mine):
    """Does the wire touch a foreign wire, or cross one of its own net where no dot is meant?"""
    n, c, e = wire
    if not _touch(a, b, c, e):
        return False
    if n != net:
        return True
    return (
        (a[0] == b[0]) != (c[0] == e[0])
        and not any(p in (a, b, *touch) for p in (c, e))
        and not any(_touch(p, p, c, e) for p in (a, b))
        and not (mine and any(_touch(p, p, a, b) and mine(p) for p in (c, e)))
    )


class Scene:
    """What is on the sheet besides the glyphs that may move."""

    def __init__(self, d, flagged=False):
        check()
        self.d = d
        self.bodies = [d.body(r) for r in d.parts]  # no new wire or glyph between two units
        self.units = [b for r in d.parts for b in d.bodies(r).values()]  # a text may go there
        self.pins = [(q.at, q.net, q.ref, q.out) for r in d.parts for q in d.pins(r)]
        # drawn pin lines: tip to body
        self.stubs = [(*d.lead(q), q.net) for r in d.parts for q in d.pins(r)]
        for q in (
            q for r in d.parts for q in d.pins(r)
        ):  # the cross of an open pin stands one step out, clear of a long number
            if q.net is None and len(q.num) > 1 and q.type != "no_connect" and not flagged:
                self.stubs.append(
                    ((q.at[0] + q.out[0] * 1.5 * G, q.at[1] + q.out[1] * 1.5 * G), q.at, None)
                )
        self.texts = [
            d.text_box(s, x, y, j)
            for r in d.parts
            for s, (x, y, j) in zip((r, d.parts[r].value), d.captions(r), strict=False)
        ]
        self.texts += [d.label_box(n, at, s) for n, at, s in d.labels] + [
            d.note_box(t, at) for t, at in d.notes
        ]
        self.texts += [b for _n, b in d.bus_labels()]
        self.texts += [b for r in d.parts for _t, b in symbol_texts(d, r)]

        self.numbers = [b for r in d.parts for b in d.number_boxes(r)]
        self.sources = [b for _n, b in source_boxes(d)]
        self.crosses = [] if flagged else [b for _p, b in d.cross_boxes()]

    def free(self, net, a, b, moving=(), touch=(), mine=None):
        """May a new wire of ``net`` run from ``a`` to ``b``? ``moving`` glyphs are ignored;
        ``touch``: points where it may meet its own net; ``mine(point)``: that point is on copper
        this wire joins anyway."""
        check()
        if a == b:
            return True
        solid = [(bx, 0.1) for bx in self.bodies] + [(bx, 0.2) for bx in self.texts]
        solid += [
            (bx, 0.4) for g in self.d.powers if g not in moving for bx in self.d.glyph_boxes(*g)
        ]
        strokes = (s for _m, pts, *_ in self.d.buses for s in itertools.pairwise(pts))
        return not (
            any(_box_hit(a, b, bx, pad) for bx, pad in solid)
            or any(self._meets_pin(net, a, b, s, touch, mine) for s in self.stubs)
            or any(_meets_wire(net, a, b, w, touch, mine) for w in self.d.wires)
            or any(_touch(a, b, p, q) for p, q in strokes)
        )

    @staticmethod
    def _meets_pin(net, a, b, stub, touch, mine):
        """Does the wire run into a pin line where it may not?"""
        c, e, n = stub
        if not _touch(a, b, c, e):
            return False
        joins = c in (a, b) or c in touch or (mine and _touch(c, c, a, b) and mine(c))
        return not (n == net and joins)

    def clear(self, bx, pad=0.0):
        """Is this rectangle empty: no part, text, wire, pin, glyph or bus in it? (`d` may have
        grown since: read it again.)"""
        d = self.d
        x0, y0, x1, y1 = bx[0] - pad, bx[1] - pad, bx[2] + pad, bx[3] + pad

        def over(o):
            return x0 < o[2] and o[0] < x1 and y0 < o[3] and o[1] < y1

        lines = (
            [(a, b) for _n, a, b in d.wires]
            + [(a, b) for a, b, _n in self.stubs]
            + [q for _m, pts, *_ in d.buses for q in itertools.pairwise(pts)]
            + [(p, (p[0] + v[0], p[1] + v[1])) for p, v in d.bus_entries]
        )

        def crossed(a, b):
            return (
                (x0 < a[0] + 1e-6 or x0 < b[0] + 1e-6)
                and (a[0] < x1 or b[0] < x1)
                and (y0 < a[1] + 1e-6 or y0 < b[1] + 1e-6)
                and (a[1] < y1 or b[1] < y1)
            )

        return not (
            any(over(o) for o in self.units)
            or any(over(o) for o in self.texts)
            or any(over(o) for o in self.numbers)
            or any(over(o) for o in self.sources)
            or any(boxes_overlap(bx, o) for o in self.crosses)
            or any(crossed(a, b) for a, b in lines)
            or any(over(d.note_box(*n)) for n in d.notes)
            or any(over(o) for g in d.powers for o in d.glyph_boxes(*g))
        )

    def glyph_ok(self, g, moving=()):
        """Room for glyph `g`: nothing under it, and daylight to other nets' wires."""
        d = self.d
        bs = d.glyph_boxes(*g)

        def over(x, y):
            return (
                x[0] < y[2] - 0.1 and y[0] < x[2] - 0.1 and x[1] < y[3] - 0.1 and y[1] < x[3] - 0.1
            )

        x0, y0, x1, y1 = bs[0]
        off = (x0 - 0.3, y0 - 0.3, x1 + 0.3, y1 + 0.3)  # the tip of the symbol touches no part
        if any(over(off, o) for o in self.bodies):
            return False
        for bx in bs:
            if any(over(bx, o) for o in [*self.bodies, *self.texts]):
                return False
            if any(
                over(bx, o)
                for h in d.powers
                if h not in moving and h != g
                for o in d.glyph_boxes(*h)
            ):
                return False
        for n, a, b in d.wires:
            if n != g[0] and _box_hit(a, b, (x0 - 0.9, y0 - 0.9, x1 + 0.9, y1 + 0.9)):
                return False
            if n == g[0] and any(
                _box_hit(a, b, (bx[0] + 0.4, bx[1] + 0.4, bx[2] - 0.4, bx[3] - 0.4)) for bx in bs
            ):
                return False
        return all(not _box_hit(c, e, bx) for c, e, n in self.stubs for bx in bs)
