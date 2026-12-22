"""SR-3659: wire back a pin a lock re-pose leaves behind on a stacked pin tip.

``gd_bridge._gd_apply_lock_pins`` moves a preserved part by dragging every wire end,
label and power glyph anchored on each OLD pad tip onto the NEW one, guarded only by
net. When another part's pin of the SAME net sat on that tip — the placer stacks a
connector on its decoupling cap, pin on pin — everything that connected the two goes
with the moved part and the pin that stayed is left with nothing. On oos_reroute, C1
moved off J1 took the ``+5V`` and ``GND`` glyphs with it and J1 emitted unwired:
both nets split.

:func:`stacked_pins` records those pin pairs before the re-pose, and
:func:`stitch_stacked_pins` draws a wire from each left-behind pin to its partner's
new tip after it: an L (or an L through a point one pitch out of the pin) that
enters no body, rakes no stub and touches no other net's pin or wire, chosen by
:func:`lock_wire_square._legs_for`; when none is clear, the straight run the drag
itself would have left. ``gd_bridge._gd_repair_reposed_wires`` and the rake reroute
run after it, so a run they find dirty is still redrawn.
"""

from __future__ import annotations

from .lock_wire_square import _leg_clear, _legs_for, _obstacles, _wires_clear

_NEAR = 0.4                 # the drag's own "anchored on this tip" tolerance


def _tips(part, catalog) -> dict:
    from ..sch_gd._util import _lib_id
    from .geometry import pin_world_position

    return {str(pad): pin_world_position(part, str(pad), catalog)
            for pad in catalog.pin_numbers(_lib_id(part))}


def _safe_tips(part, catalog) -> dict:
    try:
        return _tips(part, catalog)
    except (KeyError, ValueError, AttributeError, TypeError, IndexError):
        return {}                         # an unresolvable symbol stacks with nothing


def _near(a, b) -> bool:
    return abs(a[0] - b[0]) < _NEAR and abs(a[1] - b[1]) < _NEAR


def stacked_pins(res, circuit, refs) -> list[tuple[str, str, str, str, str]]:
    """``(ref, pad, other_ref, other_pad, net)`` for every pin of a part in ``refs``
    whose tip another part's pin of the same spec net shares. Read before the
    re-pose."""
    refs = {r for r in refs if r in res.parts}
    if not refs:
        return []
    pad_net = {(str(r), str(p)): n.name for n in circuit.nets for r, p in n.nodes}
    tips = {ref: _safe_tips(part, res.catalog) for ref, part in res.parts.items()}
    out = []
    for ref in sorted(refs):
        for pad, xy in tips[ref].items():
            net = pad_net.get((ref, pad))
            if net is None:
                continue
            out.extend((ref, pad, other, opad, net)
                       for other in sorted(tips) if other != ref
                       for opad, oxy in tips[other].items()
                       if pad_net.get((other, opad)) == net and _near(xy, oxy))
    return out


def stitch_stacked_pins(res, stacked, moved, net_pins=None) -> int:
    """Wire each pin of ``stacked`` the re-pose of ``moved`` separated from its
    partner back to it (see the module docstring). Returns the number of pins
    stitched."""
    from ..sch_gd.ir import WireSeg

    moved = set(moved)
    stacked = [s for s in stacked if s[0] in moved]
    if not stacked:
        return 0
    geometry, n, obstacles, done = res.geometry, 0, None, set()
    for ref, pad, other, opad, net in stacked:
        if (other, opad) in done:
            continue
        new = _safe_tips(res.parts[ref], res.catalog).get(pad)
        stay = _safe_tips(res.parts[other], res.catalog).get(opad)
        if new is None or stay is None or _near(new, stay):
            continue                      # still stacked: nothing was separated
        if obstacles is None:
            obstacles = _obstacles(res)
        boxes, tips = obstacles
        mine = (net_pins or {}).get(net, ())
        own = {k for k, (r, p, _u) in tips.items() if (r, p) in mine}
        own |= {(round(new[0], 3), round(new[1], 3)), (round(stay[0], 3), round(stay[1], 3))}
        axis = tips.get((round(new[0], 3), round(new[1], 3)), ("", "", (1.0, 0.0)))[2]
        wires = [(w.a, w.b, w.net) for w in geometry.wires]
        legs = _legs_for(stay, new, axis,
                         lambda p, q, b=boxes, t=tips, o=own, ws=wires, nn=net:
                         _leg_clear(p, q, b, t, o) and _wires_clear(p, q, nn, ws))
        geometry.wires.extend(WireSeg(a=a, b=b, net=net) for a, b in legs or [(stay, new)])
        done.add((other, opad))
        n += 1
    return n
