"""The last word on where the reference and the value of every part stand.

The builder puts them where a reader looks first. When every wire, name and symbol is on the
sheet, a text that lies on something moves: both texts together to a free place at their part,
or one of them alone. A text that lies on nothing stays.
"""

from __future__ import annotations

from .counts import TOUCH_NUMBER, metrics
from .grid import G, boxes_overlap
from .scene import Scene

FAULTS = ("text_on_text", "text_on_body", "text_on_pin", "text_on_cross", "wire_on_text",
          "glyph_on_text", "source_on_body", "name_on_glyph", "text_on_number",
          "wire_on_name")  # fmt: skip
_ROW = 1.85  # from the reference down to the value, millimetres
_CLEAR = 0.7  # by so much a text goes up to keep off the numbers of the pins below it
_OFF = (-1e4, -1e4, "left")  # nowhere on the sheet
_TOUCH = -0.1  # a text and its neighbour may meet by so much, as in `counts.metrics`
_LONE = 1.5
_PADS = (0.4, 0.1)  # daylight round a moved text: first the comfortable one
_ROUNDS = 3


def text_faults(faults) -> int:
    """How many collisions of a text the counts hold."""
    return len(text_fault_list(faults))


def text_fault_list(faults) -> list:
    """Which texts collide, and with what: ``[(kind, text, the other)]``."""
    return sorted((k, *pair) for k in FAULTS for pair in faults.get(k, ()))


def crowded(d) -> set[str]:
    """The parts whose own texts are in a collision."""
    faults, out = metrics(d), set()
    for pair in (p for k in FAULTS for p in faults.get(k, ())):
        out |= {r for t in pair for r in [str(t).partition(":")[0]] if r in d.parts and ":" in t}
    return out


def captions(d, m):
    """Move every text that lies on something to a free place at its part."""
    for _round in range(_ROUNDS):
        if not [r for r in d.parts if r in d.placed and _settle(d, m, r)]:
            break


def _settle(d, m, ref):
    """Find the texts of one part a place; ``True`` when one of them moved."""
    old, texts = d.captions(ref), _texts(d, ref)
    d.text[ref] = (_OFF, _OFF)
    here = _Place(d, ref, texts)
    # a name over a chip was laid out with daylight round it; beside a small part it stands close
    touch = 0.1 if ref in m.strip or len(d.pins(ref)) > 4 else _TOUCH
    bad = [i for i in (0, 1) if here.lies(i, old[i], touch)]
    new = (_together(here, bad) or _apart(here, old, bad)) if bad else None
    d.text[ref] = new or old
    return new is not None


def _together(here, bad):
    """A place for the reference with the value right under it."""
    for pad in _PADS:
        for own in (True, False):
            for x, y, j in here.blocks():
                both = (x, y, j), (x, y + _ROW, j)
                if all(here.free(i, both[i], pad, own) for i in (0, 1)):
                    return both
    return None


def _apart(here, old, bad):
    """A place for each text that collides; the other one stays."""
    new = list(old)
    for i in bad:
        spots = ((s, pad, own) for own in (True, False) for pad in _PADS for s in here.lines())
        free = (s for s, pad, own in spots
                if here.free(i, s, pad, own, own) and not here.meets(i, s, new[1 - i]))  # fmt: skip
        new[i] = next(free, old[i])
    return tuple(new) if tuple(new) != tuple(old) else None


def _texts(d, ref):
    """What is written at a part: a package of several units also shows the letter of one. The
    name of a gate's own body (``U1B``) has it already."""
    unit = "A" if ref not in d.units and d.cat.is_multi_unit(d.parts[ref].symbol) else ""
    return ref + unit, d.parts[ref].value or ""


class _Place:
    """The surroundings of one part while its texts are off the sheet."""

    def __init__(self, d, ref, texts):
        self.d, self.ref, self.texts, self.scene = d, ref, texts, Scene(d)
        self.body, self.pins = d.body(ref), d.pins(ref)
        self.others = [b for r in d.parts if r != ref for b in d.bodies(r).values()]

    def box(self, i, spot):
        """The drawn box of text ``i`` at a place."""
        return self.d.text_box(self.texts[i], *spot)

    def lies(self, i, spot, pad):
        """Is there something under the text? A small part keeps its texts so close that they may
        touch the number of a pin."""
        box, scene = self.box(i, spot), self.scene
        if pad >= 0 or not self.texts[i]:
            return bool(self.texts[i]) and not scene.clear(box, pad)
        numbers, scene.numbers = scene.numbers, []
        hit = not scene.clear(box, pad)
        scene.numbers = numbers
        return hit or any(boxes_overlap(box, n, TOUCH_NUMBER) for n in numbers)

    def free(self, i, spot, pad, own=False, lone=False):
        """Is there room for the text, and does it stand nearer its part than another one? A text
        that stands alone also keeps off the texts of other parts: it could be one of theirs."""
        if not self.texts[i]:
            return True
        box = self.box(i, spot)
        if not self.scene.clear(box, pad):
            return False
        near = _gap(box, self.body)
        return not own or (all(_gap(box, b) > near for b in self.others)
                           and not (lone and any(_gap(box, t) < _LONE for t in self.scene.texts)))

    def meets(self, i, spot, other):
        """Would the two texts of the part lie on one another?"""
        a, b = self.box(i, spot), self.box(1 - i, other)
        return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

    def blocks(self):
        """Places for both texts, the usual ones first: ``(x, y of the reference, justify)``."""
        x0, y0, x1, y1 = self.body
        cy, over, under = (y0 + y1 - _ROW) / 2, y0 - 1.2 - _ROW, y1 + 1.3
        steps = [0.0, *[s * k * G for k in (1, 2, 3) for s in (-1, 1)]]
        beside = [(x1 + 1.14, "left"), (x0 - 1.14, "right")]
        if len(self.pins) == 2 and self.pins[0].out[0]:  # a lying part: over or under it
            rows = [(v, y) for v in steps for y in (over, under)] + [(0.0, over - _CLEAR)]
            return [((x0 + x1) / 2 + v, y, "") for v, y in rows]
        if len(self.pins) <= 4:  # beside it, higher or lower when the middle is taken
            out = [(x, cy + v, j) for v in steps for x, j in beside]
            return out + self._corners(over, under)
        return self._corners(over, under) + [
            (x, y, j) for y in (y1 - 2.4, cy, y0 + 0.8) for x, j in reversed(beside)
        ]

    def _corners(self, over, under):
        """Over the part, then under it, last a little higher: flush with its sides and at its
        upright pins, then further out on the left and the right."""
        x0, _y0, x1, _y1 = self.body
        ends = [(x0, "left"), (x1, "right"), (x0 - 1.3, "right"), (x1 + 1.3, "left")]
        ends += [(x + s, j) for x in sorted({q.at[0] for q in self.pins if q.out[1]})
                 for s, j in ((0.9, "left"), (-0.9, "right"))]  # fmt: skip
        return [(x, y, j) for y in (over, under, over - _CLEAR) for x, j in ends]

    def lines(self):
        """Places for one text, those within the width of the part first."""
        x0, y0, x1, _y1 = self.body

        def out(spot):
            return not x0 <= spot[0] <= x1

        for x, y, j in sorted(self.blocks(), key=out):
            rows = (y, y + _ROW)
            for row in rows if y > y0 else rows[::-1]:  # the line next to the part first
                yield x, row, j


def _gap(a, b):
    """How far apart two boxes are."""
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return dx + dy
