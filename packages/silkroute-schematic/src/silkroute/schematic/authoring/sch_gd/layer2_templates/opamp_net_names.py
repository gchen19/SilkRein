"""#557 — where an op-amp network's net names stand.

Measured on the owner's three redraws (13 names): eleven lie flat, text pointing away
from the drawing, and two stand on a long level run. In order of preference:

1. **On a column.** A net with a vertical wire carries its name straight on it,
   pointing sideways: nothing is added and the text never lies along its own wire.
2. **At the end of a short lead**, one pitch out sideways from a node, or up / down
   from a level run and then sideways.
3. **Upright on a level run.**

A name takes the first spot whose footprint is clear of bodies, captions, rail glyphs,
other names and every wire but the one it stands on. A net with no clear spot is left
to the naming pass, as any wired net is.
"""
from __future__ import annotations

import itertools

P = 2.54
_EPS = 1e-6
#: What each kind of spot costs, in mm of lead: the order of preference.
_LEAD, _RISE, _UPRIGHT = 3.0, 12.0, 25.0
#: Against the side a name should be on: an input's left, an output's right.
_WRONG_SIDE = 8.0
#: Wire kept free on either side of a name standing on it.
_END = 1.27
#: Kept free round a name: the step that turns it into a flag prices a graze, and
#: draws a second flag elsewhere sooner than pay for one.
_AIR = 0.6


def _overlap(a, b) -> bool:
    return (a[0] < b[2] - _EPS and b[0] < a[2] - _EPS
            and a[1] < b[3] - _EPS and b[1] < a[3] - _EPS)


def _box(a, b) -> tuple:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))


def _trim(box, at) -> tuple:
    """``box`` less the point it is anchored on, so the wire it ends on is not a hit."""
    x0, y0, x1, y1 = box
    if x1 - x0 > y1 - y0:
        return (x0 + 0.3, y0, x1, y1) if at[0] - x0 < x1 - at[0] else (x0, y0, x1 - 0.3, y1)
    return (x0, y0 + 0.3, x1, y1) if at[1] - y0 < y1 - at[1] else (x0, y0, x1, y1 - 0.3)


def _steps(a: float, b: float) -> list:
    lo, hi = min(a, b), max(a, b)
    n = int((hi - lo) / P + _EPS)
    return sorted({round(lo + P * k, 4) for k in range(n + 1)} | {round(hi, 4)})


class Namer:
    """Places names one net at a time against what is drawn (``boxes`` taken so far)."""

    def __init__(self, wires: list, boxes: list, pins: dict, net_of: dict):
        self.wires, self.boxes = list(wires), list(boxes)
        self.pins = [(net_of.get(k), xy) for k, xy in pins.items()]

    def _spots(self, net: str, lone):
        """``(cost, anchor, direction, lead points)`` for every spot of ``net``."""
        mine = [(a, b) for n, a, b in self.wires if n == net]
        if lone is not None:                        # one pin: out along its axis
            xy, out = lone
            end = (round(xy[0] + out[0] * P, 4), round(xy[1] + out[1] * P, 4))
            yield 0.0, end, out, (xy, end)
            return
        for a, b in mine:
            if abs(a[0] - b[0]) < _EPS:
                for y in _steps(a[1], b[1]):
                    for s in (-1, 1):
                        yield 0.0, (a[0], y), (s, 0), ()
            else:
                for x in _steps(a[0], b[0]):
                    for s in (-1, 1):
                        yield from self._rises((x, a[1]), s)
                    if min(abs(x - a[0]), abs(x - b[0])) >= _END - _EPS:
                        for v in (-1, 1):
                            yield _UPRIGHT, (x, a[1]), (0, v), ()
        for node in {p for seg in mine for p in seg}:
            for s in (-1, 1):
                end = (round(node[0] + s * P, 4), node[1])
                yield _LEAD, end, (s, 0), (node, end)

    @staticmethod
    def _rises(at, s: int):
        for v, k in itertools.product((-1, 1), (2, 3)):
            top = (at[0], round(at[1] + v * k * P, 4))
            yield _RISE + k, top, (s, 0), (at, top)

    def place(self, net: str, side: int, lone=None):
        """``(anchor, rotation, justify, [lead segments])``, or ``None``. ``side``: -1
        for a name that belongs on the left, +1 on the right, 0 either; ``lone``: the
        ``(tip, outward)`` of the only pin of a net with one."""
        def cost(spot) -> tuple:                    # of equals, the outermost and highest
            c, at, way, _lead = spot
            return (c + (_WRONG_SIDE if side and way[0] == -side else 0.0),
                    -at[0] if side > 0 else at[0], at[1], way)

        spots = sorted(self._spots(net, lone), key=cost)
        got = next(((s, box) for air in (_AIR, 0.0) for s in spots
                    if (box := self._clear(net, *s[1:], air)) is not None), None)
        if got is None:
            return None
        (_c, at, way, lead), box = got
        self.boxes.append(box)
        legs = [lead] if lead else []
        self.wires += [(net, a, b) for a, b in legs]
        rot, just = {(-1, 0): (180, "right"), (1, 0): (0, "left"),
                     (0, -1): (90, "left"), (0, 1): (270, "right")}[way]
        return at, rot, just, legs

    def _clear(self, net: str, at, way, lead, air: float):
        """The footprint of the name at ``at``, or ``None`` when something is there."""
        from ..layer1_geometry.wire_label import _label_bbox
        rot, just = {(-1, 0): (180, "right"), (1, 0): (0, "left"),
                     (0, -1): (90, "left"), (0, 1): (270, "right")}[way]
        full = tuple(_label_bbox(net, at, rot, just, hex_nets=(net,)))
        box = _trim(full, at)
        if any(_overlap(_grown((box[:2], box[2:]), air), b) for b in self.boxes):
            return None
        for n, a, b in self.wires:
            x0, y0, x1, y1 = _box(a, b)
            thin = (x0 - 0.1, y0 - 0.1, x1 + 0.1, y1 + 0.1)
            if _overlap(box, thin):
                return None
            if lead and n != net and _overlap(_grown(lead, 0.6), thin):
                return None
        if lead:
            slim = _grown(lead, 0.1)
            if any(_overlap(slim, b) for b in self.boxes):
                return None
            if any(n != net and _overlap(slim, _grown((xy, xy), 0.1)) for n, xy in self.pins):
                return None
        return box


def _grown(seg, by: float) -> tuple:
    x0, y0, x1, y1 = _box(*seg)
    return (x0 - by, y0 - by, x1 + by, y1 + by)
