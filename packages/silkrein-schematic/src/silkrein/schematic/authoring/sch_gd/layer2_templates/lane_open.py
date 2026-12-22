"""Open a lane for a posed wire: step the two-pin part that stands across it off the row (SR-3166).

``fb_lane`` chooses the divider's tap against the parts as they stand. When
every tap runs through a neighbour — a bypass cap the decoupler centred on the
FB row, a pull-up the placer left across it — the least-bad tap was drawn
through that part: a wire through a body on regulator_with_fb_and_indicator
(C4) and tps56a37 (R4) in the lever-alone frame. Nothing moved the part,
because moving parts until the wire fits is what a dense layout never does.

:func:`open_tap_lane` is the room-making step: each two-pin part the chosen
tap crosses is stepped ACROSS the row, a row pitch at a time and no further
than :data:`REACH_MM`, until the pad facing the row leaves the room that hangs
on it (a glyph, or a stub) and its body stands clear of everything else. The
caller re-seats and re-searches around the opened lane and keeps the result
only when it is cheaper than the tap it had.

A part is left alone when a wire already drawn this pass ends on one of its
pads (moving it would strand the wire), when it is one of the motif's own or a
seat, and when no step within reach is clear.
"""
from __future__ import annotations

#: A/B switch. ``False`` restores ``fb_lane.arrange`` as it was.
ENABLED = True
#: Row pitch a part is stepped by, and how far it may go: the bound on the room
#: this step may take (six rows).
STEP_MM = 2.54
REACH_MM = 15.24
_EPS = 1e-6


def _two_pin_pads(ctx) -> dict:
    """``{ref: [(pad, net), (pad, net)]}`` for every two-pin part."""
    pads: dict = {}
    for net in getattr(ctx.circuit, "nets", []) or []:
        for ref, pad in net.nodes:
            pads.setdefault(ref, []).append((str(pad), net.name))
    return {r: p for r, p in pads.items() if len(p) == 2}


def _wired(ctx, pts) -> bool:
    """A wire drawn earlier in this pass ends on one of ``pts``."""
    keys = {(round(p[0], 3), round(p[1], 3)) for p in pts}
    for w in getattr(ctx, "wires_so_far", None) or ():
        for end in (w.a, w.b):
            if (round(end[0], 3), round(end[1], 3)) in keys:
                return True
    return False


def tap_spans(plan, row_y: float) -> list:
    """The x spans of ``plan``'s wires that run along the row ``row_y``."""
    return [(min(w.a[0], w.b[0]), max(w.a[0], w.b[0])) for w in plan.get("wires", ())
            if abs(w.a[1] - row_y) <= _EPS and abs(w.b[1] - row_y) <= _EPS
            and abs(w.a[0] - w.b[0]) > _EPS]


def straddlers(prim, ctx, spans, row_y: float, exclude) -> list:
    """Two-pin parts standing across the row inside one of ``spans``:
    ``[(ref, [(pad_xy, net), (pad_xy, net)])]``, by ref."""
    out = []
    for ref, pads in sorted(_two_pin_pads(ctx).items()):
        part = ctx.part_at.get(ref)
        if part is None or ref in exclude:
            continue
        world = [(ctx.pin_world(ref, pad), net) for pad, net in pads]
        if any(xy is None for xy, _n in world):
            continue
        body = prim._body(part, part.at_mm, part.rotation_deg, ctx)
        xs = [xy[0] for xy, _n in world] + ([body[0], body[2]] if body else [])
        ys = [xy[1] for xy, _n in world] + ([body[1], body[3]] if body else [])
        if not (min(ys) - _EPS <= row_y <= max(ys) + _EPS):
            continue
        if not any(min(xs) < x1 - _EPS and max(xs) > x0 + _EPS for x0, x1 in spans):
            continue
        out.append((ref, world))
    return out


def _step_off(prim, ctx, ref, world, row_y: float, need, pool):
    """The nearest pose of ``ref`` clear of the row, or ``None``: stepped across
    it (either side, nearer first) until the pad facing the row is ``need(net)``
    away and the body and the pad-to-pad span collide with nothing in ``pool``."""
    part = ctx.part_at[ref]
    px, py = part.at_mm
    ys = [xy[1] for xy, _n in world]
    xs = [xy[0] for xy, _n in world]
    trials = []
    for side in (1.0, -1.0):
        facing = min(world, key=lambda t: side * t[0][1])
        room = need(facing[1])
        gap = side * (facing[0][1] - row_y)
        k = 1
        while k * STEP_MM <= REACH_MM + _EPS:
            if gap + k * STEP_MM >= room - _EPS:
                trials.append((k, -side, side))
                break
            k += 1
    for first, _tie, side in sorted(trials):
        k = first
        while k * STEP_MM <= REACH_MM + _EPS:
            dy = side * k * STEP_MM
            centre = (px, round(py + dy, 4))
            body = prim._body(part, centre, part.rotation_deg, ctx)
            span = (min(xs) - 1.27, min(ys) + dy, max(xs) + 1.27, max(ys) + dy)
            if body is not None and not pool.collides(body) \
                    and not pool.collides(span, kinds=frozenset({"body"})):
                return (centre, part.rotation_deg)
            k += 1
    return None


def open_tap_lane(prim, ctx, plan, row_y: float, exclude, need, pool_for) -> dict:
    """``{ref: (xy, rot)}`` — the parts ``plan``'s tap crosses, stepped off the
    row. ``pool_for(ref)`` is the occupancy with ``ref`` taken out; ``need(net)``
    the room a pad on ``net`` needs between it and the row. Empty when the tap
    crosses nothing that may move."""
    if not ENABLED:
        return {}
    out: dict = {}
    for ref, world in straddlers(prim, ctx, tap_spans(plan, row_y), row_y, exclude):
        if _wired(ctx, [xy for xy, _n in world]):
            continue
        pose = _step_off(prim, ctx, ref, world, row_y, need, pool_for(ref))
        if pose is not None:
            out[ref] = pose
    return out
