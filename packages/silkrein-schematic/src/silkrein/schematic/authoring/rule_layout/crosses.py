"""Where the crosses on the open pins stand."""

from __future__ import annotations

from .grid import G, boxes_overlap, point
from .scene import Scene

_HALF = (0.7, 0.7)  # half the drawn cross, with its line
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
            x0, x1 = sorted((x + ox * 0.1, to[0] + ox * 0.7))
            y0, y1 = sorted((y + oy * 0.1, to[1] + oy * 0.7))
            room = (x0, y0 - 0.7, x1, y1 + 0.7) if oy == 0 else (x0 - 0.7, y0, x1 + 0.7, y1)
            near = len(q.num) > 1 or any(boxes_overlap(_box(q.at), n, _TOUCH) for n in sc.numbers)
            out.append((r, q, to if near and sc.clear(room, _NEAR) else q.at))
    return out


def _box(at):
    (x, y), (w, h) = at, _HALF
    return x - w, y - h, x + w, y + h


def crosses(d):
    """``[(ref.pad, drawn box)]`` of the crosses where they stand."""
    return [(f"{r}.{q.num}", _box(at)) for r, q, at in cross_spots(d)]
