"""Occupancy-aware corridor search for repositioning motifs (SR-419 / SR-401 / SR-402).

Extracted verbatim from ``compensation_network`` (SR-419) so ``fb_divider`` (SR-401)
— and the future ``multi_channel_repeat`` delegates (SR-402) — choose their pose
against the SAME occupancy pool instead of copying the search a second time.
This is SR-407-reason-2 all over again: two is a pattern, don't make it a copy.

WHAT THE POSE CAN ACTUALLY SEE
------------------------------
Templates run AFTER placement but BEFORE routing (``glue.py``), so the wires a
repositioned column would collide with **do not exist** at emit time — there is
nothing to query for them. What IS final is every part **body** and every
**pin**. So the pool is bodies + foreign pin tips + a **ray** along each foreign
pin's outward unit standing in for the stub Layer-1 will route out of it
(``_STUB_REACH``), and the pose is CHOSEN against that pool rather than computed
from the anchor pin's outward axis alone.

Two bugs from SR-419 that both measured as a clean no-op and nearly read as
"unfixable" — do not rediscover them:

  * the pool must exempt the anchor IC's **body** but keep its other **pins**
    (separate exemption sets); excluding the whole IC dropped its VIN pin, and
    VIN's stub is exactly what the column was crossing;
  * a dot at a pin is too weak a proxy for a ~15 mm stub — reserve a RAY along
    the pin's outward unit so the corridor search can see the run coming.

THE MOTIF-AGNOSTIC SEAM
-----------------------
The corridor search is motif-agnostic; only the per-candidate geometry (a
motif's own ``_plan``) is per-motif.

  * a **candidate** is a dict ``{node, tap_dir, tap_len, col_dir}`` from
    :func:`candidates`;
  * a **plan** is a dict ``{placed, wires, boxes}`` a motif's ``_plan`` builds
    from one candidate (``placed`` = ``{ref: (centre, rot)}``, ``wires`` =
    list[WireSeg], ``boxes`` = list of body bboxes to collision-test);
  * :func:`plan_collides` tests a plan's boxes and wires against the pool with
    the anchor pin (and same-net entries) exempt.
"""
from __future__ import annotations

import dataclasses

# Corridor search (SR-419). Tap lengths tried short-to-long; the pin keepout is
# the radius a foreign pin claims as a proxy for the stub Layer-1 will route.
_TAP_LENGTHS = (6.35, 8.89, 11.43, 13.97)
_PIN_KEEPOUT = 1.27
# How far a foreign pin's not-yet-routed stub is assumed to reach.
_STUB_REACH = 15.24   # 12 grid — measured span of the VIN run above


def build_occupancy(ctx, *, exclude_bodies: set, exclude_pins: set, own_pin):
    """Bodies + foreign pin tips (+ outward stub rays) as an :class:`Occupancy`.

    Wires are deliberately absent: at template time none have been routed. A
    foreign pin — and the ray leaving it — stands in for the stub Layer-1 will
    route. ``exclude_bodies`` drops those parts' *bodies* from the pool;
    ``exclude_pins`` drops those parts' *pins*; ``own_pin`` (the anchor pin the
    pose taps off) is dropped individually so the tap may start there."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ...sch.geometry import body_world_bbox, pin_outward_unit
    from ..occupancy import Occupancy

    pool = Occupancy()
    for ref, part in sorted(ctx.part_at.items()):
        if ref in exclude_bodies:
            continue
        lib = getattr(part, "symbol", None) or default_symbol_for(
            part.ref, getattr(part, "footprint", ""))
        try:
            pool.add(body_world_bbox(part, lib, ctx.catalog),
                     net=None, key=ref, kind="body")
        except Exception:
            continue
    for net in getattr(ctx.circuit, "nets", []) or []:
        for ref, pad in net.nodes:
            if (ref, str(pad)) == (own_pin[0], str(own_pin[1])):
                continue        # our own anchor pin — the tap starts there
            if ref in exclude_pins:
                continue
            xy = ctx.pin_world(ref, str(pad))
            if xy is None:
                continue
            r = _PIN_KEEPOUT
            pool.add((xy[0] - r, xy[1] - r, xy[0] + r, xy[1] + r),
                     net=net.name, key=(ref, str(pad)), kind="pin")
            # ...and the STUB that will leave it. A dot at the pin is not
            # enough: measured on the toy, the lethal was a column's tap
            # crossing a VIN wire running (144.78,96.52)->(160.02,96.52) —
            # 15mm of horizontal run whose only template-time evidence is
            # the pin it starts from. Reserve a ray along the pin's outward
            # unit so the corridor search can see it coming.
            try:
                px, py = pin_outward_unit(ctx.part_at.get(ref), str(pad),
                                          ctx.catalog)
            except Exception:
                continue
            if abs(px) >= abs(py):
                sx, sy = (_STUB_REACH if px >= 0 else -_STUB_REACH), 0.0
            else:
                sx, sy = 0.0, (_STUB_REACH if py >= 0 else -_STUB_REACH)
            pool.add_segment(xy, (xy[0] + sx, xy[1] + sy),
                             net=net.name, key=(ref, str(pad)), kind="stub")
    return pool


def candidates(node, outward):
    """Corridor candidates, most-preferred first.

    Preference order is DELIBERATE and deterministic:
      1. column runs DOWN (+Y) — keeps the GND glyph under the cap, which is
         the convention the power router expects;
      2. shorter taps before longer ones — a short leg is less to collide with;
      3. the pin's own outward axis before the perpendicular.
    """
    ux, uy = outward
    perp = ((0.0, 1.0), (0.0, -1.0)) if ux != 0.0 else ((1.0, 0.0), (-1.0, 0.0))
    cands = []
    for cdir in (perp[0], perp[1]):
        for tap in _TAP_LENGTHS:
            cands.append({"node": node, "tap_dir": (ux, uy),
                          "tap_len": tap, "col_dir": cdir})
    # Last resort: no lateral tap at all, column straight along outward.
    for tap in _TAP_LENGTHS:
        cands.append({"node": node, "tap_dir": (ux, uy),
                      "tap_len": tap, "col_dir": (ux, uy)})
    # Down-first, then short-tap-first — stable and independent of dict order.
    cands.sort(key=lambda c: (0 if c["col_dir"][1] > 0 else 1, c["tap_len"]))
    return cands


def plan_collides(plan, pool, net, own_pin) -> bool:
    """True if any of a plan's bodies/wires collides with the pool.

    The anchor pin (``own_pin``) is exempt (the tap starts there), and every
    entry on ``net`` is exempt (the pose *connects* to its own net)."""
    key = (own_pin[0], str(own_pin[1]))
    for bb in plan["boxes"]:
        if pool.collides(bb, net=net, exempt_key=key):
            return True
    for w in plan["wires"]:
        if w.a == w.b:
            continue
        if pool.segment_collides(w.a, w.b, net=w.net, exempt_key=key):
            return True
    return False


# A crossed foreign pin/stub is what becomes an inter_net_wire_crossing (lethal),
# so a wire crossing is weighted well above a body graze — one crossing must
# outrank any amount of sub-threshold body overlap when the poses are ranked.
_WIRE_CROSS_COST = 100.0


def plan_cost(plan, pool, net, own_pin) -> float:
    """A comparable badness score for a plan (0.0 == fully clear).

    Where :func:`plan_collides` is boolean, this ranks *how bad* a pose is so a
    motif can pick the LEAST-occupied corridor when no fully-clear one exists —
    the common case for a tall two-body divider column where the anchor pin is
    crowded. Body overlap is the area-weighted, tier-aware :meth:`Occupancy.cost`
    (a foreign body graze costs area×10, a wire graze area×0.2); each foreign
    pin/stub a wire crosses adds :data:`_WIRE_CROSS_COST` because that crossing
    is the lethal ``inter_net_wire_crossing`` the pose exists to avoid.

    A clear plan scores 0.0, so iterating candidates in preference order and
    keeping the strict minimum reproduces :func:`plan_collides`'s first-clear
    pick when a clear corridor exists, and degrades gracefully when none does."""
    key = (own_pin[0], str(own_pin[1]))
    cost = 0.0
    for bb in plan["boxes"]:
        cost += pool.cost(bb, net=net, exempt_key=key)
    for w in plan["wires"]:
        if w.a == w.b:
            continue
        cost += _WIRE_CROSS_COST * pool.segment_count(
            w.a, w.b, net=w.net, exempt_key=key)
    return cost


def orient(part, center, role_pad, target, rotations, catalog):
    """Place ``part`` at ``center`` with whichever rotation in ``rotations``
    puts ``role_pad`` nearest ``target``. Returns (rotation, role_pad_world).
    Pins resolved by role — orientation, not pad number, carries the intent."""
    from ...sch.geometry import pin_world_position
    best = None
    for rot in rotations:
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot)
        try:
            pw = pin_world_position(trial, role_pad, catalog)
        except Exception:
            continue
        d = (pw[0] - target[0]) ** 2 + (pw[1] - target[1]) ** 2
        if best is None or d < best[0]:
            best = (d, rot, pw)
    if best is None:
        return rotations[0], (center[0], center[1])
    return best[1], (best[2][0], best[2][1])


def pad_world(part, center, rot, pad, catalog):
    """World position of ``pad`` if ``part`` were placed at ``center``/``rot``."""
    from ...sch.geometry import pin_world_position
    try:
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot)
        pw = pin_world_position(trial, pad, catalog)
        return (pw[0], pw[1])
    except Exception:
        return None
