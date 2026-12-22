"""Draw the wire for ``connect_pins`` (SR-2583).

``schematic_edit._route_pins`` reconnects a MOVED pin to the exact point it left,
so it may run its last leg along the net's own wire. A new connection has no
such point to return to: it should stop at the FIRST copper of the target net it
meets and join there with a junction dot. Measured on ``solar_charger``
(R38.1 → R16.2): the un-trimmed route laid 24 mm of wire on top of the wire
already hanging from R16.2, and ``remove_part`` could no longer tell which of
the two was its own.

Same router, same cleanliness rules (``_route_defect``: clear of bodies, on
grid, leaves the pin outward, no loop, no touching or crossing another net).
"""
from __future__ import annotations

import itertools

from .schematic_edit import _bodies, _junction, _route_defect, _wire
from .schematic_edit_model import NetModel, Pin, Sheet, fnum, on_interior, q

_XY = tuple[float, float]
_EPS = 1e-6


def _contact(p: _XY, r: _XY, u: _XY, v: _XY) -> _XY | None:
    """The point of segment ``p→r`` nearest ``p`` that lies on wire ``u–v``
    (both axis-aligned), or ``None``."""
    horiz_s, horiz_w = abs(p[1] - r[1]) < _EPS, abs(u[1] - v[1]) < _EPS
    vert_s, vert_w = abs(p[0] - r[0]) < _EPS, abs(u[0] - v[0]) < _EPS

    def within(c, a, b):
        return min(a, b) - _EPS <= c <= max(a, b) + _EPS

    if horiz_s and vert_w and not horiz_w:
        pt = (u[0], p[1])
        return pt if within(pt[0], p[0], r[0]) and within(pt[1], u[1], v[1]) else None
    if vert_s and horiz_w and not vert_w:
        pt = (p[0], u[1])
        return pt if within(pt[1], p[1], r[1]) and within(pt[0], u[0], v[0]) else None
    axis = 0 if horiz_s and horiz_w else 1 if vert_s and vert_w else None
    if axis is None or abs(p[1 - axis] - u[1 - axis]) > _EPS:
        return None
    lo, hi = max(min(p[axis], r[axis]), min(u[axis], v[axis])), \
        min(max(p[axis], r[axis]), max(u[axis], v[axis]))
    if lo > hi + _EPS:
        return None
    c = lo if abs(lo - p[axis]) <= abs(hi - p[axis]) else hi
    return (c, p[1]) if axis == 0 else (p[0], c)


def _trim(pts: list[_XY], model: NetModel, net) -> list[_XY]:
    """Cut the route at the first point that already belongs to ``net``."""
    copper = [(a, b) for _w, a, b in model.wires if model.net(a) == net]
    points = [lst[0].pt for lst in model.anchors.values()
              if model.net(lst[0].pt) == net and any(a.kind != "no_connect" for a in lst)]
    out = [pts[0]]
    for i, (p, r) in enumerate(itertools.pairwise(pts)):
        hits = [c for u, v in copper if (c := _contact(p, r, u, v)) is not None]
        hits += [pt for pt in points if q(pt) == q(r) or on_interior(pt, p, r)]
        hits = [c for c in hits if not (i == 0 and q(c) == q(p))]
        if hits:
            first = min(hits, key=lambda c: abs(c[0] - p[0]) + abs(c[1] - p[1]))
            if q(first) != q(out[-1]):
                out.append(first)
            return out
        out.append(r)
    return out


def route_wire(sheet: Sheet, pin: Pin, target: _XY) -> tuple[list[list], dict, str | None]:
    """``(new_nodes, info, why_not)`` for a wire from ``pin`` to the net at
    ``target``. ``why_not`` names the cleanliness rule a route broke; nothing is
    drawn then."""
    from .authoring.sch_gd.layer1_geometry.maze_router import MazeRouter, maze_obstacles

    model = NetModel(sheet)
    net = model.net(target)
    own = {net, model.net(pin.world)}
    segs = [(a, b, net if model.net(a) in own else model.net(a)) for _w, a, b in model.wires]
    tips = [(a.pt, a.pin.outward if a.pin else None)
            for lst in model.anchors.values() for a in lst
            if a.kind in ("pin", "glyph", "label") and model.net(a.pt) not in own
            and q(a.pt) not in (q(target), q(pin.world))]
    obstacles = maze_obstacles(
        _bodies(sheet.tree), [t for t, _o in tips],
        {(round(t[0], 3), round(t[1], 3)): o for t, o in tips if o is not None})
    r = MazeRouter(cross_cost=60.0).route(pin.world, target, obstacles, foreign_segs=segs,
                                          net=net, esc_a=pin.outward)
    pts = list(r.points)
    manhattan = abs(target[0] - pin.world[0]) + abs(target[1] - pin.world[1])
    why = _route_defect(r, pts, pin, manhattan, segs, net)
    if why:
        return [], {}, why
    pts = _trim(pts, model, net)
    end = pts[-1]
    nodes = [_wire(a, b) for a, b in itertools.pairwise(pts) if q(a) != q(b)]
    info = {"points": [[fnum(x), fnum(y)] for x, y in pts], "junctions": []}
    for pt in (end, pin.world):
        meeting = len(model.wire_ends.get(q(pt), [])) + 1 + sum(
            1 for a in model.anchors.get(q(pt), []) if a.kind == "pin")
        mid = any(on_interior(pt, a, b) for _w, a, b in model.wires)
        if (meeting >= 3 or mid) and not any(
                a.kind == "junction" for a in model.anchors.get(q(pt), [])):
            nodes.append(_junction(pt))
            info["junctions"].append([fnum(pt[0]), fnum(pt[1])])
    return nodes, info, None


__all__ = ["route_wire"]
