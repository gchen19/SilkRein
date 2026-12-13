"""SR-3663: move another net's wire off a pin a lock re-pose landed on it.

A hand move can put a part's pin exactly on another net's wire: on
mcu_reset_supervisor, C1 moved 10.16 mm up sets its GND pin on the corner where the
NRST run turned down to C1.1, and the user's own file already netlists C1.2 into
NRST. ``gd_bridge._gd_apply_lock_pins`` honours the move, the drag keeps every wire
attached, and the rebuild carries the short: GND and NRST one net, refused under
``strict_net_merge`` (4 of the 8 SR-3663 census merges).

The rebuild redraws the wires anyway, so the wire is what gives way. For every pin
of a re-posed part whose tip sits on an END of a wire of another spec net (a pin
mid-run joins nothing in KiCad) — :func:`reroute_off_moved_pins` picks the nearest
grid point ``P`` on one of the wires through the tip that keeps a pitch from every
other net's pin and wire and lies in no body, cuts that wire back to ``P``, and
redraws every other wire through the tip from ``P`` to its far end with
:func:`lock_wire_square._legs_for` (an L, or an L to a point one pitch out of a pin,
that enters no body, rakes no stub and touches no other net). A label of the net on
the tip moves to ``P``. When no ``P`` gives clear legs to every far end nothing
changes, and the net-merge check still refuses the build.
"""

from __future__ import annotations

from .lock_wire_square import (
    _EPS,
    _GRID,
    _leg_clear,
    _legs_for,
    _obstacles,
    _ortho,
    _seg_dist,
    _wires_clear,
)

_AT = 0.01                       # a wire end ON a tip (KiCad's hair, files at 1e-4)
_REACH = 8                       # grid points tried along each wire from the tip


def _same(a, b) -> bool:
    return abs(a[0] - b[0]) < _AT and abs(a[1] - b[1]) < _AT


def _far(w, tip):
    return w.b if _same(w.a, tip) else w.a


def _candidates(tip, wires):
    """``(P, keeper)`` grid points along each wire through ``tip``, nearest first."""
    out = []
    for w in wires:
        far = _far(w, tip)
        if not _ortho(tip, far):
            continue
        dx, dy = far[0] - tip[0], far[1] - tip[1]
        length = abs(dx) + abs(dy)
        ux, uy = dx / length, dy / length
        for k in range(1, _REACH + 1):
            d = k * _GRID
            if d > length + _EPS:
                break
            p = (round(tip[0] + ux * d, 4), round(tip[1] + uy * d, 4))
            out.append((d, p, w))
    out.sort(key=lambda t: t[0])
    return [(p, w) for _d, p, w in out]


def _spot_clear(p, net, boxes, tips, own, wires) -> bool:
    if not _leg_clear(p, p, boxes, tips, own):
        return False                      # on a pin stub (mcu_reset: C1.2's own)
    if any(x0 - _EPS <= p[0] <= x1 + _EPS and y0 - _EPS <= p[1] <= y1 + _EPS
           for x0, y0, x1, y1 in boxes):
        return False
    if any(k not in own and max(abs(p[0] - k[0]), abs(p[1] - k[1])) < _GRID - _EPS
           for k in tips):
        return False
    return all(n2 == net or _seg_dist(p, a, b) >= _GRID - _EPS for a, b, n2 in wires)


def _axis_into(far, tip, tips):
    hit = tips.get((round(far[0], 3), round(far[1], 3)))
    if hit is not None:
        return hit[2]
    dx, dy = tip[0] - far[0], tip[1] - far[1]
    n = abs(dx) + abs(dy)
    return (dx / n, dy / n) if n > _EPS else (1.0, 0.0)


def _straight_safe(a, b, net, tips, own, wires) -> bool:
    """True when the straight run ``a``-``b`` (slanted or not) touches no other
    net: no foreign pin tip on it, no foreign wire end on it, and neither end on
    a foreign wire — crossing a wire mid-run joins nothing in KiCad."""
    if any(k not in own and _seg_dist(k, a, b) < _AT for k in tips):
        return False
    for c, d, n2 in wires:
        if n2 != net and (_seg_dist(c, a, b) < _AT or _seg_dist(d, a, b) < _AT
                          or _seg_dist(a, c, d) < _AT or _seg_dist(b, c, d) < _AT):
            return False
    return True


def _legs_from(p, far, net, ctx, drawn, *, straight):
    """Clear legs from ``p`` to ``far``; with ``straight``, else the straight run
    when it touches no other net (the drag's own fallback)."""
    boxes, tips, mine, rest, tip = ctx
    ends = mine | {(round(far[0], 3), round(far[1], 3))}
    legs = _legs_for(p, far, _axis_into(far, tip, tips),
                     lambda a, b: _leg_clear(a, b, boxes, tips, ends)
                     and _wires_clear(a, b, net, rest + drawn))
    if legs is None and straight and _straight_safe(p, far, net, tips, ends, rest + drawn):
        legs = [(p, far)]
    return legs


def _plan(tip, net, through, wires, boxes, tips, own):
    """The first ``(P, keeper, {id(wire): legs})`` that frees ``tip``, or ``None``:
    clear legs from the nearest spot that has them, else — opamp_buffer's Cvn,
    whose other pin a hand move set inside the op-amp's outline — the straight
    run from the nearest spot, as the drag would have left it, provided it
    touches no other net."""
    skip = {id(w) for w in through}
    rest = [(w.a, w.b, w.net) for w in wires if id(w) not in skip]
    spots = [(p, keeper) for p, keeper in _candidates(tip, through)
             if _spot_clear(p, net, boxes, tips, own, rest)]
    for straight in (False, True):
        for p, keeper in spots:
            ctx = (boxes, tips, own | {(round(p[0], 3), round(p[1], 3))}, rest, tip)
            drawn = [(_far(keeper, tip), p, net)]
            legs_of = {}
            for w in through:
                if w is keeper:
                    continue
                legs = _legs_from(p, _far(w, tip), net, ctx, drawn, straight=straight)
                if legs is None:
                    break
                legs_of[id(w)] = legs
                drawn += [(a, b, net) for a, b in legs]
            else:
                return p, keeper, legs_of
    return None


def _free_tip(res, tip, net, net_pins) -> bool:
    from dataclasses import replace

    geometry = res.geometry
    through = [w for w in geometry.wires
               if w.net == net and (_same(w.a, tip) or _same(w.b, tip))]
    if not through:
        return False
    boxes, tips = _obstacles(res)
    mine = net_pins.get(net, ())
    own = {k for k, (r, p, _u) in tips.items() if (r, p) in mine}
    plan = _plan(tip, net, through, geometry.wires, boxes, tips, own)
    if plan is None:
        return False
    p, keeper, legs_of = plan
    keeper.a, keeper.b = _far(keeper, tip), p
    for w in through:
        legs = legs_of.get(id(w))
        if legs is None:
            continue
        w.a, w.b = legs[0]
        geometry.wires.extend(replace(w, a=a, b=b) for a, b in legs[1:])
    for lab in geometry.labels:
        if lab.net == net and _same(lab.at, tip):
            lab.at = p
    return True


def reroute_off_moved_pins(res, moved, net_pins=None) -> int:
    """Move every wire of another spec net off each pin tip of a part in ``moved``
    (see the module docstring). Returns the number of tips freed."""
    if not moved or not net_pins:
        return 0
    from .lock_pin_stitch import _safe_tips

    pad_net = {pin: net for net, pins in net_pins.items() for pin in pins}
    spec = set(net_pins)
    n = 0
    for ref in sorted(set(moved)):
        part = res.parts.get(ref)
        if part is None:
            continue
        for pad, xy in _safe_tips(part, res.catalog).items():
            mine = pad_net.get((ref, pad))
            if mine is None:
                continue
            tip = (xy[0], xy[1])
            # A pin joins a wire only at the wire's END — one mid-run is not
            # connected in KiCad, and splitting the run there would connect it.
            foreign = sorted({w.net for w in res.geometry.wires
                              if w.net in spec and w.net != mine
                              and (_same(tip, w.a) or _same(tip, w.b))})
            if len(foreign) == 1:
                n += _free_tip(res, tip, foreign[0], net_pins)
    return n
