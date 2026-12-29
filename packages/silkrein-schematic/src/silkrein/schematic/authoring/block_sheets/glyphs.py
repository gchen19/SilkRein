"""One more supply or ground symbol, where there is room for it."""

from __future__ import annotations

from ..rule_layout.grid import G, point
from ..rule_layout.scene import Scene
from .boxes import in_wires, name_boxes, overlap
from .wiring import all_pins


def _spots(d, net, points):
    """``[(cost, wire or None, glyph)]``: where a symbol of the net can stand at these points."""
    ground, out = d.is_ground(net), []
    ways = {q.at: q.out for q in all_pins(d) if q.net == net}
    up = 1 if ground else -1
    last = max(p[1] * up for p in points)
    for p in points:
        way = ways.get(p)
        inside = 0 if p[1] * up == last else 6  # a ground hangs from the lowest wire of its piece
        first = len(out)
        if way in (None, (0, up)):
            out.append((0 if way else 2, None, (net, p, 0)))
        for k in (2, 1, 3, 5, 7):
            if way is None or way == (0, up):
                q = point((p[0], p[1] + up * k * G))
                out.append((1 + k, (p, q), (net, q, 0)))
            if way and way[0]:
                q = point((p[0] + way[0] * k * G, p[1]))
                out.append((1 + k / 2, (p, q), (net, q, 0)))
        for side in (way[0],) if way and way[0] else (-1, 1):
            turn = (90 if side > 0 else 270) if ground else (270 if side > 0 else 90)
            out.append((4, None, (net, p, turn)))
            if way and way[0]:  # past the names of the rows beside it
                out += [
                    (12 + k, (p, q), (net, q, turn))
                    for k in (4, 7, 10, 14, 18)
                    for q in [point((p[0] + side * k * G, p[1]))]
                ]
        out[first:] = [(c + (inside if g[2] == 0 else 0), w, g) for c, w, g in out[first:]]
    return sorted(out, key=lambda t: (t[0], t[2][1]))


def put_symbol(d, net, points):
    """Give this piece of the net a symbol of its own, if there is room for one."""
    for _cost, wire, glyph in _spots(d, net, sorted(points)):
        sc = Scene(d)
        if wire and not sc.free(net, *wire, touch=(wire[0],)):
            continue
        old = list(d.wires)
        if wire:
            d.wires = [*d.wires, (net, *wire)]
        names = [b for n, *_x, b in name_boxes(d) if n != net] + [b for _p, b in d.cross_boxes()]
        if (
            Scene(d).glyph_ok(glyph)
            and not in_wires(d, glyph)
            and not any(overlap(b, x, -0.3) for b in d.glyph_boxes(*glyph) for x in names)
        ):
            d.powers = [*d.powers, glyph]
            return True
        d.wires = old
    return False
