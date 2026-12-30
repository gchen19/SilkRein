"""Where the crosses on the open pins stand."""

from __future__ import annotations

import re

from .grid import CROSS, G, boxes_overlap, point
from .scene import Scene

_NC_PIN = re.compile(r'\(pin no_connect \w+(.*?)\(number "([^"]*)"', re.DOTALL)
_HIDDEN = re.compile(r"\(hide yes\)|\bhide\b")
_TOUCH = 0.1  # millimetres
_NEAR = -0.2  # the box of a name is a little higher than its letters


def cross_spots(d):
    """``[(part, pin, where its cross stands)]``. Where the cross would touch the number of its own
    pin or of the next one it stands one step further out on a short wire, when there is room.
    Pins on one point have one cross."""
    sc, out, seen = Scene(d, True), [], set()
    for r in d.parts:
        for q in d.pins(r):
            if q.net is not None or q.type == "no_connect" or q.at in seen:
                continue
            seen.add(q.at)
            (x, y), (ox, oy) = q.at, q.out
            to = point((x + ox * G, y + oy * G))
            x0, x1 = sorted((x + ox * 0.1, to[0] + ox * CROSS))
            y0, y1 = sorted((y + oy * 0.1, to[1] + oy * CROSS))
            room = (x0, y0 - CROSS, x1, y1 + CROSS) if oy == 0 else (x0 - CROSS, y0, x1 + CROSS, y1)
            near = len(q.num) > 1 or any(boxes_overlap(_box(q.at), n, _TOUCH) for n in sc.numbers)
            out.append((r, q, to if near and sc.clear(room, _NEAR) else q.at))
    return out


def plain_crosses(d):
    """The same for the open pins that their symbol calls "not connected": the mark KiCad draws
    there by itself is a quarter of the size of a cross. The pins a symbol hides stay without."""
    shown = {s: _shown_nc(d.cat.block(s)) for s in {p.symbol for p in d.parts.values()}}
    return [
        (r, q, q.at)
        for r, part in d.parts.items()
        for q in d.pins(r)
        if q.net is None and q.type == "no_connect" and q.num in shown[part.symbol]
    ]


def _shown_nc(block) -> set[str]:
    """The numbers of the pins of type ``no_connect`` that the symbol does not hide."""
    found = _NC_PIN.findall(block)
    return {num for body, num in found if not _HIDDEN.search(body.split("(name")[0])}


def _box(at):
    (x, y) = at
    return x - CROSS, y - CROSS, x + CROSS, y + CROSS


def crosses(d):
    """``[(ref.pad, drawn box)]`` of the crosses where they stand."""
    return [(f"{r}.{q.num}", _box(at)) for r, q, at in cross_spots(d)]
