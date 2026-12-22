"""Lane arrangement for a feedback divider beside a fine-pitch pin column (SR-3138).

``fb_divider`` stands a two-resistor column on the FB pin's row. On a pin
column at 2.54 mm pitch the rows either side of FB carry their own two-pin
companions — a compensation resistor, a soft-start cap, a power-good pull-up —
and ``pin_anchor`` / the ``decoupler`` have already stood each of them
VERTICALLY, centred on its pin's row, a few millimetres out. A vertical part
centred on one row reaches across the rows either side of it, so:

  * tps7h4012: R3 (COMP) puts its COMP pin above the VSNS row and C9 (SS_TR)
    puts a pin just above it from the other side. Every VSNS tap either
    crosses COMP or stands the column on those two rows;
  * tps56a37: R4 (PG pull-up) stands outboard of the column, so the PG wire
    has to cross the column's R2 lead (SR-3140).

The arrangement here gives every row ONE lane:

  1. **Seats.** Each such companion is re-seated IN LINE on its own pin's row:
     horizontal, its pin-side pad facing the pin a short stub away, drawn with
     a straight wire. A seat stays inside its row, so the FB row is free.
  2. **Column.** The divider column then stands PAST the seats, on the first
     tap length — searched outward, well beyond ``pose_corridor``'s four —
     whose bodies, leads and captions are least in the way. The pool is LIVE:
     parts stand where motifs earlier in this pass put them
     (``ctx.placed_so_far``), pins and stub rays included, and it carries the
     wires they drew. Each seat reserves the room past its far pad for the
     glyph or label that will hang there, and the column reserves the room
     its own Reference / Value need on its outboard side.

A companion is only re-seated when it is a point-to-point part on the FB
pin's own edge, inside the column's reach, and already standing at its pin;
anything else stays where it is and stays in the pool. A seat that cannot be
placed clear is not taken.
"""
from __future__ import annotations

import dataclasses

from ..ir import WireSeg
from . import lane_open, pose_corridor

_GRID_MM = 1.27

#: Outward search: tap lengths from ``pose_corridor``'s first, one row pitch at
#: a time, out to this far.
_TAP_STEP = 2.54
_TAP_MAX = 45.72
#: A candidate under this cost is taken without looking further out: a graze
#: (a caption's corner on a glyph, a lead beside a wire) is not worth a longer
#: tap. One predicted crossing costs 100; a tenth of a square millimetre of
#: body overlap costs 1.
_CLEAR_ENOUGH = 1.0
#: Half the column's tip-to-tip height: R centres 7.62 either side of the FB
#: row, plus a resistor's pin-inclusive half length. A row inside this reach
#: is one the column's leads or bodies pass.
_COLUMN_REACH = 7.62 + 3.81
#: A companion counts as "standing at its pin" inside this window (along the
#: pin's outward axis / across it). ``pin_anchor`` seats 8.89 out; the
#: decoupler's snap 7.62.
_AT_PIN_ALONG = 15.24
_AT_PIN_ACROSS = 7.62
#: Pin tip to the seat's near pad: the shortest stub, and how far out a seat
#: may be pushed, one row pitch at a time, to stand past its neighbour's.
_SEAT_STUB = 2.54
_SEAT_STUB_MAX = 22.86
#: Pin-inclusive half length of a two-pin passive.
_HALF_LEN = 3.81
#: Room past a seat's far pad for a power glyph.
_GLYPH_ROOM = 7.62
#: How far a glyph-net pin's own glyph reaches from the pin.
_GLYPH_STUB = 2.54
#: Half height of the box reserved past a seat's far pad / for a caption line.
_ROW_HALF = 1.27
#: #443 A/B switch: a seat stands past the pin-name strip its edge will have
#: (:func:`side_strip`), not :data:`_SEAT_STUB` off its pin. ``False`` is the
#: pre-#443 seat.
STRIP_AWARE = True
#: #443: the gap between a lifted seat's side-by-side Reference and Value and
#: its centre line (:func:`_lifted_captions`).
_HINT_GAP = 0.3


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def with_poses(ctx, poses: dict):
    """``ctx`` with the parts in ``poses`` (``{ref: (xy, rot)}``) standing
    there, and ``pin_world`` reading those poses.

    ``ctx.pin_world`` is bound over the pre-pass placement, so patching
    ``part_at`` alone leaves a moved part's pins — and the stub rays the pool
    grows from them — at the old place. Returns ``ctx`` itself when nothing
    moves."""
    from ...sch.geometry import pin_world_position
    patched = dict(ctx.part_at)
    changed = False
    for ref, pose in (poses or {}).items():
        part = patched.get(ref)
        if part is None:
            continue
        try:
            (px, py), rot = pose
        except Exception:
            continue
        patched[ref] = dataclasses.replace(part, at_mm=(px, py), rotation_deg=rot)
        changed = True
    if not changed:
        return ctx

    def pin_world(ref: str, pad: str):
        part = patched.get(ref)
        if part is None:
            return None
        try:
            return pin_world_position(part, pad, ctx.catalog)
        except Exception:
            return None

    return dataclasses.replace(ctx, part_at=patched, pin_world=pin_world)


def live_ctx(ctx):
    """``ctx`` with every part where motifs earlier in this pass stood it
    (``ctx.placed_so_far``), pins included."""
    return with_poses(ctx, getattr(ctx, "placed_so_far", None) or {})


def tap_lengths() -> tuple:
    """The outward tap family, shortest first."""
    out, t = [], pose_corridor._TAP_LENGTHS[0]
    while t <= _TAP_MAX + 1e-6:
        out.append(round(t, 2))
        t += _TAP_STEP
    return tuple(out)


def _snap_up(v: float) -> float:
    """``v`` rounded up to the row pitch."""
    import math
    return math.ceil(v / _TAP_STEP - 1e-9) * _TAP_STEP


def _text_w(text: str) -> float:
    """The scorer's text box width, as ``inboard_column_reach_mm`` takes it."""
    return len(str(text)) * 1.27 * 0.85 + 0.3


def _companions(m, ctx, node, ux, along_max: float = _AT_PIN_ALONG) -> list:
    """Two-pin parts standing at a pin of the FB pin's edge: ``[(ref,
    near_pad, far_pad, far_net, ic_pad, tip_xy, net, whole, tail)]`` nearest
    row first (``tail``: :func:`_tail`).

    Two kinds qualify. A POINT-TO-POINT part: the net on its pin-side pad is
    that pad and ONE pin of the regulator, nothing else (``whole`` — the
    seat's wire completes the net). And a BYPASS CAP the decoupler stood
    there: one pad on a net of the regulator's that has other members too,
    the other on a glyph net; its seat's wire joins it to the nearest pin and
    the rest of the net is still the router's (``whole`` False). Any other
    net with a third member is a divider or a bus, and seating one end of it
    in a lane would strand the rest."""
    from ...sch.geometry import pin_outward_unit
    ic = m["ic_ref"]
    own = {m["r_top"], m["r_bot"], m.get("c_ff"), ic}
    pin_count: dict = {}
    pads_of: dict = {}
    for net in getattr(ctx.circuit, "nets", []) or []:
        for ref, pad in net.nodes:
            pin_count[ref] = pin_count.get(ref, 0) + 1
            pads_of.setdefault(ref, []).append((str(pad), net.name))
    icpart = ctx.part_at.get(ic)
    posed = getattr(ctx, "placed_so_far", None) or {}
    best: dict = {}
    for net in getattr(ctx.circuit, "nets", []) or []:
        nodes = [(r, str(p)) for r, p in net.nodes]
        ic_pads = [p for r, p in nodes if r == ic]
        if not ic_pads or _glyph_net(net.name):
            continue
        whole = len(nodes) == 2
        for ref, near_pad in nodes:
            if ref in own or pin_count.get(ref) != 2 or ref not in ctx.part_at:
                continue
            far = [(p, n) for p, n in pads_of[ref] if p != near_pad]
            if len(far) != 1:
                continue
            if not whole and not (ref in posed and ref.startswith("C")
                                  and _glyph_net(far[0][1])):
                continue
            px, py = ctx.part_at[ref].at_mm
            for ic_pad in ic_pads:
                tip = ctx.pin_world(ic, ic_pad)
                if tip is None:
                    continue
                try:
                    ox, oy = pin_outward_unit(icpart, ic_pad, ctx.catalog)
                except Exception:
                    continue
                if abs(ox) < abs(oy) or (1.0 if ox >= 0 else -1.0) != ux:
                    continue                # another edge of the regulator
                along = ux * (px - tip[0])
                if not (0.0 < along <= along_max
                        and abs(py - tip[1]) <= _AT_PIN_ACROSS):
                    continue                # not standing at its pin
                d = abs(px - tip[0]) + abs(py - tip[1])
                cand = (d, (ref, near_pad, far[0][0], far[0][1], ic_pad,
                            (_snap(tip[0]), _snap(tip[1])), net.name, whole,
                            _tail(ctx, ref, far[0][1], pads_of, pin_count, own)))
                if ref not in best or cand[0] < best[ref][0]:
                    best[ref] = cand
    out = [c for _d, c in best.values()]
    out.sort(key=lambda c: (abs(c[5][1] - node[1]), c[5][1], c[0]))
    return out


def _tail(ctx, ref: str, far_net: str, pads_of: dict, pin_count: dict, own: set):
    """The part that ends a companion's series pair: ``(ref, near_pad,
    far_pad)`` when ``far_net`` is ``ref``'s far pad and ONE pad of another
    two-pin part whose other pad is on a glyph net — a compensation R with its
    C to ground. ``None`` otherwise. The pair is seated together: the tail
    hangs from the seat's far pad."""
    members = [(r, p) for r, pads in pads_of.items() for p, n in pads if n == far_net]
    if len(members) != 2 or _glyph_net(far_net):
        return None
    other = [(r, p) for r, p in members if r != ref]
    if len(other) != 1:
        return None
    tref, tpad = other[0]
    if tref in own or pin_count.get(tref) != 2 or tref not in ctx.part_at:
        return None
    tfar = [(p, n) for p, n in pads_of[tref] if p != tpad]
    if len(tfar) != 1 or not _glyph_net(tfar[0][1]):
        return None
    return (tref, tpad, tfar[0][0])


def _glyph_net(net: str | None) -> bool:
    """A net the power router closes with a glyph at each pin."""
    from silkroute.core.authoring.sch.net_roles import is_ground_net

    from ...sch.power_symbols import power_symbol_for
    return bool(net) and bool(power_symbol_for(net) or is_ground_net(net))


def _clip_ray(ray: tuple, tip: tuple) -> tuple:
    """``ray`` cut back to ``_GLYPH_STUB`` from the pin whose keepout box is
    ``tip``. ``pose_corridor`` reserves 15.24 mm for every pin's stub; a pin
    on a glyph net gets a glyph beside it and nothing further."""
    cx, cy = (tip[0] + tip[2]) / 2.0, (tip[1] + tip[3]) / 2.0
    r = _GLYPH_STUB
    return (max(ray[0], cx - r), max(ray[1], cy - r),
            min(ray[2], cx + r), min(ray[3], cy + r))


def _far_room(far_net: str) -> float:
    """Room past a seat's far pad for what will hang there: a power glyph, or
    a net label on a short stub."""
    from silkroute.core.authoring.sch.net_roles import is_power_net
    if _glyph_net(far_net) or is_power_net(far_net):
        return _GLYPH_ROOM
    return _SEAT_STUB + _text_w(far_net)


def _seat(prim, comp, ctx, ux, stub: float, fb_y: float):
    """One companion's in-line seat ``stub`` past its pin: ``(poses, wires,
    boxes, nets)`` — the seat (and its tail), the wires that join them, the
    boxes they occupy (bodies, and the room past the last pad), the nets those
    wires complete — or ``None`` when the part cannot be seated on the row.

    A tail hangs from the seat's far pad, away from the FB row, glyph pad
    last. Above the FB row that would stand a cap ground-up, so a pair there
    is not seated."""
    ref, near_pad, far_pad, far_net, _ic_pad, tip, net, whole, tail = comp
    part = ctx.part_at[ref]
    centre = (_snap(tip[0] + ux * (stub + _HALF_LEN)), tip[1])
    rot, near_w = pose_corridor.orient(part, centre, near_pad, tip,
                                       (90.0, 270.0), ctx.catalog)
    far_w = pose_corridor.pad_world(part, centre, rot, far_pad, ctx.catalog)
    if far_w is None or abs(near_w[1] - tip[1]) > 1e-6 or abs(far_w[1] - tip[1]) > 1e-6:
        return None                         # pads not on the row at 90 / 270
    if ux * (far_w[0] - near_w[0]) <= 0:
        return None
    body = prim._body(part, centre, rot, ctx)
    if body is None:
        return None
    # Pad to pad: a neighbour must not stand between the body and its far pad.
    body = (min(body[0], near_w[0], far_w[0]), body[1],
            max(body[2], near_w[0], far_w[0]), body[3])
    poses = {ref: (centre, rot)}
    wires = [WireSeg(a=tip, b=(near_w[0], near_w[1]), net=net)]
    nets = {net} if whole else set()
    if tail is None:
        room_end = far_w[0] + ux * _far_room(far_net)
        room = (min(far_w[0], room_end), tip[1] - _ROW_HALF,
                max(far_w[0], room_end), tip[1] + _ROW_HALF)
        return poses, wires, [body, room], nets
    hung = _hang_tail(tail, ctx, far_w, far_net) if tip[1] > fb_y else None
    if hung is None:
        return None
    poses.update(hung[0])
    wires.append(hung[1])
    nets.add(far_net)
    return poses, wires, [body, hung[2]], nets


def _hang_tail(tail, ctx, far_w, far_net: str):
    """A series pair's tail hung below the seat's far pad ``far_w``: ``(pose,
    wire, box)`` — where it stands, the lead that joins it, and the box it
    occupies (its body, its captions either side, its glyph below) — or
    ``None`` when its pads do not land on the column."""
    tref, tnear, tfar = tail
    tpart = ctx.part_at[tref]
    knee = (far_w[0], _snap(far_w[1] + _SEAT_STUB))
    tcentre = (far_w[0], _snap(knee[1] + _HALF_LEN))
    trot, tnear_w = pose_corridor.orient(tpart, tcentre, tnear, knee,
                                         (0.0, 180.0), ctx.catalog)
    tfar_w = pose_corridor.pad_world(tpart, tcentre, trot, tfar, ctx.catalog)
    if (tfar_w is None or abs(tnear_w[0] - knee[0]) > 1e-6
            or abs(tnear_w[1] - knee[1]) > 1e-6 or tfar_w[1] <= tnear_w[1]):
        return None
    box = (far_w[0] - _HALF_LEN, far_w[1] + _ROW_HALF,
           far_w[0] + _HALF_LEN, tfar_w[1] + _GLYPH_ROOM)
    return ({tref: (tcentre, trot)},
            WireSeg(a=(far_w[0], far_w[1]), b=knee, net=far_net), box)


def _pool(ctx, own: set, seated: dict, own_pin: tuple, seat_pins: set):
    """The live pool: bodies, foreign pins and their stub rays at the poses
    this pass has chosen so far, the wires it drew, and — for each seat — its
    body and the room past its far pad. A seat's own pins and the regulator
    pin it serves are left out: where that row is occupied is known exactly.
    A glyph-net pin's stub ray is cut back to the glyph (:func:`_clip_ray`),
    and so is each pad of a cap an earlier motif of this pass posed: the
    decoupler's caps end in a glyph or a label at the pad, not in a run.
    ``ctx`` is the live one (:func:`live_ctx`)."""
    pool = pose_corridor.build_occupancy(
        ctx, exclude_bodies=own | set(seated) | {own_pin[0]},
        exclude_pins=own | set(seated), own_pin=own_pin)
    items = [it for it in pool.items if it[2] not in seat_pins]
    tips = {it[2]: it[0] for it in items if it[3] == "pin"}
    pool.clear()
    posed = getattr(ctx, "placed_so_far", None) or {}
    for bb, net, key, kind in items:
        short = kind == "stub" and key in tips and (
            _glyph_net(net) or (key[0] in posed and str(key[0]).startswith("C")))
        pool.add(_clip_ray(bb, tips[key]) if short else bb, net=net, key=key, kind=kind)
    for w in getattr(ctx, "wires_so_far", None) or ():
        if w.a != w.b:
            pool.add_segment(w.a, w.b, net=w.net, kind="wire")
    return pool


def side_strip(m, ctx, ux, comps: list) -> tuple | None:
    """#443 — the pin-name strip the regulator's FB edge will have, predicted
    here, before any name is drawn (``sch.pin_label_strip.predicted_strip``):
    ``(depth, lo, hi)`` or ``None``.

    Every pin of the edge on a net is counted as named — a glyph on a glyph
    net, a label otherwise — except the ones this emission wires itself: the
    FB pin (the tap) and a pin whose net a seat's wire completes (``whole``).
    Which of the others the build later wires instead of naming is not known
    yet, so they count. ``ctx`` is the live one."""
    from ...sch.geometry import pin_outward_unit
    from ...sch.pin_label_strip import predicted_strip
    ic = m["ic_ref"]
    icpart = ctx.part_at.get(ic)
    if icpart is None:
        return None
    wired = {m["ic_pad"]} | {c[4] for c in comps if c[7]}
    named = []
    for net in getattr(ctx.circuit, "nets", []) or []:
        for ref, pad in net.nodes:
            if ref != ic or str(pad) in wired:
                continue
            tip = ctx.pin_world(ic, str(pad))
            try:
                ox, oy = pin_outward_unit(icpart, str(pad), ctx.catalog)
            except (KeyError, LookupError, TypeError, ValueError, AttributeError):
                ox, oy = 0.0, 0.0           # unknown: not on this edge
            if tip is None or abs(ox) <= abs(oy) or (1.0 if ox >= 0 else -1.0) != ux:
                continue
            named.append((tip[1], net.name, _glyph_net(net.name)))
    return predicted_strip(named)


def _past_strip(comps: list, strip) -> frozenset:
    """The companions whose seat :func:`_strip_stub` lifts past ``strip``."""
    return frozenset(c[0] for c in comps if _strip_stub(strip, c[5][1]))


def _strip_stub(strip, row: float) -> float:
    """The shortest stub that stands a seat on ``row`` clear of ``strip``: its
    near pad past the strip's depth, on the row pitch. ``0`` when the row is
    outside the strip's span or there is no strip. Only the span itself: a
    row-pitch or plate-height margin was measured (#443) and moved two more
    sheets into a crossing or a wire through a lead."""
    if strip is None or not (strip[1] <= row <= strip[2]):
        return 0.0
    return _snap_up(strip[0])


def _take_seats(prim, m, ctx, comps: list, node, ux, own: set, own_pin: tuple,
                strip=None):
    """Seat each companion that fits, nearest row first. Returns
    ``(seated, wires, nets, joined, pool)``: the poses, the straight wires,
    the nets those wires complete, the regulator pins a bypass cap's wire
    joined on a net it does not complete, and the pool with the seats
    standing in it.

    Rows 2.54 mm apart are closer than two bodies are tall, so a seat that
    does not fit beside its neighbour's is tried further out along its own
    row, past the neighbour's body and far-pad room. A companion left without
    a seat stays where it stood, and a seat that would stand on it is given
    back. ``ctx`` is the live one."""
    ic = m["ic_ref"]

    def refs_of(cs) -> set:
        return {c[0] for c in cs} | {c[8][0] for c in cs if c[8]}

    def stand(pool, got) -> None:
        _poses, wires, boxes, _nets = got
        for i, bb in enumerate(boxes):
            pool.add(bb, net=None, key=("seat", i), kind="body")
        for w in wires:
            pool.add_segment(w.a, w.b, net=w.net, kind="wire")

    chosen: dict = {}                       # ref -> (comp, seat)
    waiting = list(comps)
    while True:
        chosen.clear()
        base = _pool(ctx, own, dict.fromkeys(refs_of(waiting)), own_pin,
                     {(ic, c[4]) for c in waiting})
        for comp in waiting:
            net, whole = comp[6], comp[7]
            # A bypass cap's wire carries the net's label at the pin: room for it.
            stub = _SEAT_STUB if whole else _snap_up(_SEAT_STUB + _text_w(net))
            # #443: past the edge's pin-name strip, so neither the seat nor its
            # captions read as one of the regulator's pin names. The whole lane
            # pattern moves out by one lift, so a bypass cap still stands past a
            # point-to-point seat two rows away (one stub for all stood R4 over C7
            # on tps7h4012 and put R4's Value on C7's plates), and the search
            # keeps its reach past where the strip starts it.
            lift = max(0.0, _strip_stub(strip, comp[5][1]) - _SEAT_STUB)
            stub += lift
            while stub <= _SEAT_STUB_MAX + lift + 1e-6:
                got = _seat(prim, comp, ctx, ux, stub, node[1])
                if got is None:
                    break
                if not (any(base.collides(bb) for bb in got[2])
                        or any(base.segment_collides(w.a, w.b, net=w.net)
                               for w in got[1])):
                    chosen[comp[0]] = (comp, got)
                    stand(base, got)
                    break
                stub += _TAP_STEP
        if len(chosen) == len(waiting):
            break
        # Whoever found no seat goes back into the pool where it stands; the
        # others are seated again around it.
        waiting = [c for c in waiting if c[0] in chosen]
    seated: dict = {}
    wires: list = []
    nets: set = set()
    for _comp, got in chosen.values():
        seated.update(got[0])
        wires.extend(got[1])
        nets |= got[3]
    pool = _pool(ctx, own, seated, own_pin,
                 {(ic, comp[4]) for comp, _g in chosen.values()})
    for _comp, got in chosen.values():
        stand(pool, got)
    joined = frozenset((ic, comp[4]) for comp, _g in chosen.values() if not comp[7])
    return seated, wires, nets, joined, pool


def _lifts(prim, m, ctx, node, ux, own: set) -> dict:
    """Vertical two-pin parts an earlier motif of this pass stood ACROSS the
    FB row beside the pin column, moved along the column until they clear it:
    ``{ref: (xy, rot)}``.

    The decoupler centres a bypass cap on the row of the pin it serves, and a
    vertical cap reaches 3.81 mm either way: beside a pin one row from FB its
    far pad lands past the FB row, and the tap would run through its lead.
    Such a cap is not a lane seat (its net has other members, so no straight
    wire completes it); it steps away from the FB row, one row pitch at a
    time, until the pad facing the row leaves room for what hangs on it. A
    part with no clear step stays where it is. ``ctx`` is the live one."""
    ic = m["ic_ref"]
    nets_of: dict = {}
    for net in getattr(ctx.circuit, "nets", []) or []:
        for ref, pad in net.nodes:
            nets_of.setdefault(ref, []).append((str(pad), net.name))
    out: dict = {}
    for ref in sorted(getattr(ctx, "placed_so_far", None) or {}):
        part = ctx.part_at.get(ref)
        if part is None or ref in own or ref == ic or len(nets_of.get(ref, ())) != 2:
            continue
        (px, py) = part.at_mm
        along = ux * (px - node[0])
        if not (0.0 < along <= _AT_PIN_ALONG) or abs(py - node[1]) < 1e-6:
            continue
        pads = [(ctx.pin_world(ref, pad), net) for pad, net in nets_of[ref]]
        if any(xy is None or abs(xy[0] - px) > 1e-6 for xy, _n in pads):
            continue                        # not a vertical part
        side = 1.0 if py > node[1] else -1.0
        facing = min(pads, key=lambda t: side * t[0][1])
        need = _GLYPH_ROOM if _glyph_net(facing[1]) else _SEAT_STUB
        gap = side * (facing[0][1] - node[1])
        if gap >= need - 1e-6:
            continue                        # already clear of the row
        pool = _pool(ctx, own | {ref}, {}, (ic, m["ic_pad"]), set())
        step = _TAP_STEP
        while step <= _COLUMN_REACH + 1e-6:
            if gap + step >= need - 1e-6:
                centre = (px, _snap(py + side * step))
                body = prim._body(part, centre, part.rotation_deg, ctx)
                span = (px - _ROW_HALF, centre[1] - _HALF_LEN,
                        px + _ROW_HALF, centre[1] + _HALF_LEN)
                if body is not None and not pool.collides(body) \
                        and not pool.collides(span, kinds=frozenset({"body"})):
                    out[ref] = (centre, part.rotation_deg)
                    break
            step += _TAP_STEP
    return out


def _lifted_captions(prim, seated: dict, comps: list, ctx, node, pool, lifted) -> dict:
    """#443 — caption anchors for the seats in ``lifted`` (stood past the pin-name
    strip) that :func:`_seat_captions` does not hint: Reference and Value side
    by side on one line, ``R4 100k``, off the body on the side away from the FB
    row, when that line is clear.

    Lifted, a seat no longer has the pin column beside it to spill a caption
    into, and the selector's frame (fields drawn along the part) then wrote
    tps7h4012's ``100k`` on the plates of C7, seated two rows down in the same
    column — a HARD there, so the ``fb_divider`` lever was declined. Side by
    side, not stacked: stacked, the two drawn along the part overlap each other
    in that frame. The boxes taken are added to ``pool``."""
    hints: dict = {}
    for comp in comps:
        ref, tip = comp[0], comp[5]
        if (ref not in seated or ref not in lifted
                or abs(abs(tip[1] - node[1]) - _TAP_STEP) <= 1e-6):
            continue
        part = ctx.part_at[ref]
        centre, rot = seated[ref]
        body = prim._body(part, centre, rot, ctx)
        if body is None:
            continue
        out = 1.0 if tip[1] > node[1] else -1.0
        dy = out * ((body[3] - body[1]) / 2.0 + 1.0 + 0.75)
        rw, vw = _text_w(ref), _text_w(getattr(part, "value", "") or "")
        y0, y1 = centre[1] + dy - 0.75, centre[1] + dy + 0.75
        boxes = [(centre[0] - _HINT_GAP - rw, y0, centre[0] - _HINT_GAP, y1),
                 (centre[0] + _HINT_GAP, y0, centre[0] + _HINT_GAP + vw, y1)]
        if any(pool.collides(bb) for bb in boxes):
            continue
        hints[ref] = ((-_HINT_GAP, dy, "right"), (_HINT_GAP, dy, "left"))
        for bb in boxes:
            pool.add(bb, net=None, key=("caption", ref), kind="body")
    return hints


def _seat_captions(prim, seated: dict, comps: list, ctx, node, pool) -> dict:
    """Caption anchors (``LocalLayout.annotation_hints``) for a seat on the row
    NEXT to the FB row: Reference and Value stacked on its far side, when that
    side is clear.

    A horizontal part wears its captions above and below. One row from the
    tap, the near side is the tap itself, and the serializer's search — which
    has no stacked slot — put C2's Reference along its own ground lead on
    tps56a37. Any other seat is left to that search, which measured better
    than a blanket hint wherever the neighbourhood is not the motif's own
    (SR-1211). The boxes taken are added to ``pool``."""
    hints: dict = {}
    for comp in comps:
        ref, tip = comp[0], comp[5]
        if ref not in seated or abs(abs(tip[1] - node[1]) - _TAP_STEP) > 1e-6:
            continue
        part = ctx.part_at[ref]
        centre, rot = seated[ref]
        body = prim._body(part, centre, rot, ctx)
        if body is None:
            continue
        out = 1.0 if tip[1] > node[1] else -1.0
        half = (body[3] - body[1]) / 2.0
        near, far = half + 1.0, half + 1.0 + 2.2
        texts = (ref, getattr(part, "value", "") or "")
        # Reference above Value, whichever side the pair stands on.
        dys = (out * far, out * near) if out < 0 else (out * near, out * far)
        boxes = [(centre[0] - _text_w(t) / 2.0, centre[1] + dy - 0.75,
                  centre[0] + _text_w(t) / 2.0, centre[1] + dy + 0.75)
                 for t, dy in zip(texts, dys, strict=True)]
        if any(pool.collides(bb) for bb in boxes):
            continue
        hints[ref] = ((0.0, dys[0], ""), (0.0, dys[1], ""))
        for bb in boxes:
            pool.add(bb, net=None, key=("caption", ref), kind="body")
    return hints


def _caption_boxes(prim, plan, m, ctx, ux) -> list:
    """The room each column member's Reference and Value need: two text lines
    outboard of its body. The column's inboard side is the regulator and the
    lanes, so its captions go outboard."""
    from ...sch.text_layout import PROP_CLEARANCE
    out = []
    for ref, (centre, rot) in plan["placed"].items():
        part = ctx.part_at.get(ref)
        if part is None:
            continue
        body = prim._body(part, centre, rot, ctx)
        if body is None:
            continue
        width = max(_text_w(ref), _text_w(getattr(part, "value", "") or ""))
        edge = body[2] if ux > 0 else body[0]
        x0, x1 = sorted((edge + ux * PROP_CLEARANCE * 0.25,
                         edge + ux * (PROP_CLEARANCE * 0.25 + width)))
        out.append((x0, centre[1] - 2 * _ROW_HALF, x1, centre[1] + 2 * _ROW_HALF))
    return out


def _search(prim, m, ctx, rtp, rbp, pool, ux, node):
    """``(plan, cost)`` — the first column candidate of the outward family
    (column toward GND below before above, shorter tap first) that is clear
    enough against ``pool``, else the least-cost one; ``(None, None)`` when no
    candidate can be built."""
    fb_net, own_pin = m["fb_net"], (m["ic_ref"], m["ic_pad"])
    best, best_cost = None, None
    for cdir in ((0.0, 1.0), (0.0, -1.0)):
        for tap in tap_lengths():
            cand = {"node": node, "tap_dir": (ux, 0.0), "tap_len": tap,
                    "col_dir": cdir}
            plan = prim._plan(cand, m, ctx, rtp, rbp)
            if plan is None:
                continue
            priced = dict(plan, boxes=list(plan["boxes"])
                          + _caption_boxes(prim, plan, m, ctx, ux))
            cost = pose_corridor.plan_cost(priced, pool, fb_net, own_pin)
            if best_cost is None or cost < best_cost:
                best, best_cost = plan, cost
            if cost < _CLEAR_ENOUGH:
                return plan, cost
    return best, best_cost


def arrange(prim, m, ctx, node, ux) -> dict | None:
    """Seat the FB pin's row neighbours in their lanes and choose the column
    past them. Returns ``{"placed", "wires", "nets", "pins", "captions"}`` — the
    column and the seats, their wires, the nets beyond FB those wires
    complete, the regulator pins a bypass cap's wire joined on a net left to
    the router, and the caption anchors of :func:`_seat_captions` — or
    ``None`` when no column candidate can be built at all.

    The column is the first candidate of the outward family (column toward
    GND below before above, shorter tap first) that is clear enough
    (``_CLEAR_ENOUGH``), else the least-cost one; cost as
    ``pose_corridor.plan_cost`` with the caption room counted like a body."""
    ic_ref, ic_pad = m["ic_ref"], m["ic_pad"]
    cff = m.get("c_ff")
    own = {m["r_top"], m["r_bot"]} | ({cff} if cff else set())
    own_pin = (ic_ref, ic_pad)
    lctx = live_ctx(ctx)
    comps = _companions(m, lctx, node, ux)
    lifted = _lifts(prim, m, lctx, node, ux, own | {c[0] for c in comps}
                    | {c[8][0] for c in comps if c[8]})
    lctx = with_poses(lctx, lifted)
    strip = side_strip(m, lctx, ux, comps) if STRIP_AWARE else None
    seated, seat_wires, seat_nets, joined, pool = _take_seats(
        prim, m, lctx, comps, node, ux, own, own_pin, strip)
    past = _past_strip(comps, strip)
    hints = _seat_captions(prim, seated, comps, lctx, node, pool)
    hints.update(_lifted_captions(prim, seated, comps, lctx, node, pool, past))
    rtp, rbp = ctx.part_at[m["r_top"]], ctx.part_at[m["r_bot"]]
    best, best_cost = _search(prim, m, ctx, rtp, rbp, pool, ux, node)
    # SR-3166: the least-bad tap still runs through something. Open its lane —
    # seat or step the two-pin part it crosses off the row — and search again.
    if best is not None and best_cost >= _CLEAR_ENOUGH:
        sctx = with_poses(lctx, seated)       # the seats stand where they were taken
        crossed = {r for r, _w in lane_open.straddlers(
            prim, sctx, lane_open.tap_spans(best, node[1]), node[1],
            own | set(seated) | {ic_ref})}
        # A point-to-point part of this edge the tap crosses is a companion that
        # stood past the at-pin window: it gets a lane seat like the others.
        far = [c for c in _companions(m, lctx, node, ux, along_max=_TAP_MAX)
               if c[0] in crossed and c[7] and c[0] not in {k[0] for k in comps}]
        opened = lane_open.open_tap_lane(
            prim, sctx, best, node[1],
            own | set(seated) | {ic_ref} | {c[0] for c in far},
            lambda net: _GLYPH_ROOM if _glyph_net(net) else _SEAT_STUB,
            lambda ref: _pool(sctx, own | {ref}, {}, own_pin, set()))
        if opened or far:
            octx = with_poses(lctx, opened)
            # A far companion joining re-seats the row's companions together (two
            # parts standing in each other's lanes seat only as a pair); with
            # none, the seats stay the ones it had.
            ocomps = ([c for c in comps if c[0] not in opened] + far if far
                      else [c for c in comps if c[0] in seated])
            again = _take_seats(prim, m, octx, ocomps, node, ux, own, own_pin, strip)
            obest, ocost = _search(prim, m, ctx, rtp, rbp, again[4], ux, node)
            if obest is not None and ocost < best_cost:
                best, best_cost = obest, ocost
                seated, seat_wires, seat_nets, joined, pool = again
                hints = _seat_captions(prim, seated, ocomps, octx, node, pool)
                hints.update(_lifted_captions(prim, seated, ocomps, octx, node, pool,
                                              past))
                lifted = {**lifted, **opened}
    if best is None:
        return None
    placed = dict(best["placed"])
    placed.update(lifted)
    placed.update(seated)
    return {"placed": placed, "wires": list(best["wires"]) + seat_wires,
            "nets": seat_nets, "pins": joined, "captions": hints}


def posed_refs(engaged) -> frozenset:
    """Every part the ``fb_divider`` emission owns — the column and the seats
    — read off the pass's ``engaged`` records. Each is drawn with a wire to a
    pad at the pose it was given, so nothing downstream may turn or move it
    without that wire (the orient gate's rotations, the cap movers)."""
    return frozenset(r for e in engaged or () if e.get("template") == "fb_divider"
                     for r in e.get("owns_refs", ()))


def hold_seated_caps(cap_refs: list, engaged, lane_owned: set) -> list:
    """``cap_refs`` without the caps the ``fb_divider`` emission owns (read off
    the pass's ``engaged`` records); those join ``lane_owned`` instead.

    A seated cap is drawn with a wire to its pin. The decap spread, the
    pin-field eviction and the legibility refine move a cap without that
    wire, so they must leave it where it sits — ``lane_owned`` is the set all
    three already respect. No seated cap ⇒ both are returned untouched."""
    held = posed_refs(engaged) & set(cap_refs)
    if not held:
        return cap_refs
    lane_owned |= held
    return [r for r in cap_refs if r not in held]
