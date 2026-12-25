"""The capacitors of supply pins on the underside of a chip.

Nothing hangs from such a pin: the row under a chip is where its wires leave. So the capacitor
takes its rail by the symbol, like the pin does, and stands in the free space nearest to the pin.
It is placed on the drawn sheet, so it moves nothing else.
"""

from __future__ import annotations

import math

from .grid import G

NEAR = 2  # so many capacitors of one rail stand there; more go into the rail bank, side by side
REACH = 40  # grid steps from the pin that are searched
DAYLIGHT = 0.8  # millimetres to whatever stands there


def chip_over(m, rail):
    """The one chip that takes this rail, when all it has on it are pins on its underside."""
    on = {r for r, *_ in m.ud[rail] + m.lr[rail] if r not in m.conn}
    ways = {way for r, way, _t in m.ud[rail] + m.lr[rail] if r in on}
    if len(on) != 1 or ways != {"D"} or any(m.is_amp(r) or m.is_q(r) for r in on):
        return None
    return min(on)


def place_under(d, m, b, scene):
    """Draw the capacitors of ``m.under``, ``{capacitor: (chip, rail)}``."""
    for cap, (chip, rail) in m.under.items():
        el, half = b._vpart(cap, rail, True, True)
        pin = min(q.at for q in d.pins(chip) if q.net == rail and q.out == (0, 1))
        el.draw(d, *_spot(d, scene(d), el, half, (round(pin[0] / G), round(pin[1] / G))))


def _spot(d, sc, el, half, pin):
    """``(x, y)`` in grid steps of the free place whose upper end is nearest to the pin, one
    below the pin before one above; right of the sheet when there is none in reach."""
    far = range(-REACH, REACH + 1)
    near = sorted((abs(dx) + abs(dy), dy < 0, abs(dx), dx, dy) for dx in far for dy in far
                  if abs(dx) + abs(dy) <= REACH)  # fmt: skip
    for *_rank, dx, dy in near:
        x, y = pin[0] + dx, pin[1] + dy + half
        box = (x - el.xl, y - el.up, x + el.xr, y + el.dn)
        if sc.clear([v * G for v in box], DAYLIGHT):
            return x, y
    return math.ceil(d.extent()[2] / G + el.xl) + 2, pin[1]
