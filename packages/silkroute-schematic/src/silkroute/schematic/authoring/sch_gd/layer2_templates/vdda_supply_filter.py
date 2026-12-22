"""vdda_supply_filter motif (SR-388) — the analog-rail feed + VREF filter.

Recognizes the digital rail feeding an MCU's analog rail through a series
element (ferrite bead / L / R — **including 0 Ω**, which is structurally
invisible so value is never gated), with shunt caps on the far (analog)
side; plus the caps-only degenerate forms (RP2040's bare 100 nF on
ADC_AVDD; the ST VREF+ 100 nF + 1 µF pair). Anchored on the SR-385
``analog_supply`` / ``vref`` pin roles — the one fact none of the generic
filter recognizers can know. No pin names ⇒ silent (DON'T-FIRE).

ARBITRATION (SR-388 demanded this be resolved explicitly — measured):
  * ``rc_lowpass`` declines the 10R/0R form structurally: its guard (a)
    requires the series R's far net be NON-power, and the feed side is a
    rail by construction.
  * ``t_filter`` needs two series elements; ``ferrite_bead_pi`` needs a
    shunt cap on EACH side — the vdda topology has caps only downstream.
  * ``por_rc`` WOULD fire on a 1-cap R-fed form (rail→R→node→C→GND with a
    >2-pin consumer is exactly its shape); it now declines any node whose
    members carry an ``analog_supply``/``vref`` role (role-gated guard in
    por_rc.py — corpus-inert by the SR-386 byte-safety argument).
  * ``lc_output_filter`` (series L + exactly one shunt C) would collide on
    a 1-cap L-fed form. Its file is under active churn in PR SR-420, so the
    role-decline guard there is DEFERRED until SR-420 lands; the shipped
    fixtures use the canonical two-cap pair (AN4488), which it declines on
    cap count. Mutual silence + a registration-order swap test pin what
    ships.

STRICT membership on the analog net: {the anchor part's role-carrying
pin(s), 1..N 2-pin shunt caps to GND, ≤1 series 2-pin element whose far
net is a rail (glyph-table or net_roles-broad) and not GND/self} —
anything else declines. The feed rail's own membership is NOT constrained
(a real VDD carries the whole board).

Canonical pose (SR-388): series element horizontal on the run — rail stub on
the far side for the power router's glyph — with the shunt caps hanging
below their junctions, GND stubs to the router. Degenerate/VREF forms are
the caps alone. Claims only the analog net — never the feed rail, never
GND. Vertical entry pins decline to generic. Sibling anchors on one part
get the SR-393 bottom-nearest column stagger.

BOUNDED DROP (SR-3045). The caps hang below the anchor's lowest pin tip, so
the columns run clear of every stub leaving that edge. On an 8-pin part
that is 15–18 mm; on an 81-ball MCU it was a 115 mm column (ufbga81: C7 /
C8 drawn 115 mm under VDDA, the ferrite wherever the run ended). When that
drop would exceed ``_MAX_DROP`` the pose is instead CHOSEN against the
occupancy pool, the way ``fb_divider`` / ``compensation_network`` choose
theirs (``pose_corridor``): the run leaves the pin until the cap columns
stand past the neighbouring pins' stub rays, the caps hang ``_SHORT_DROP``,
and the first offset that crosses no foreign pin, stub, body or drawn wire
is taken. A drop within ``_MAX_DROP`` keeps the pose above unchanged, so
the short-column carriers are byte-identical.

A LOOSE PART IN THE WAY STEPS OFF (#55). When no offset is clear only because
the generic placer seated a resistor or an inductor in front of the analog pin
(bga100 R6, bga216 R5, both boot straps), the search runs again without the loose two-pin parts, and
the pose asks for its room (``LocalLayout.reserved``, SR-3000): the place stage
then moves them off it, and ``boot_strap``, which registers after this motif for
that reason, stands its resistors clear of it. A part a motif has placed, a capacitor (the decap spread
moves those by its own rule) and anything with more pins still block. Neither
search offers a pose inside a box another motif reserved, which would only be
withdrawn.

No such offset either ⇒ the long column is KEPT, not declined (a connector in the
way: ufbga81 J4). Measured, declining there trades the columns' LETHAL
crossings for generic-placement residue (ufbga81 eyeball HARD 10 → 15) and
sends VDDA by label.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LocalLayout, PinRef, WireSeg
from . import pose_corridor
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_gnd
from .primitive import Match, Primitive, TemplateContext, register
from .reserved import enters_reserved

_GRID_MM = 1.27

#: SR-3045 — the longest cap drop (run to cap centre) the pin-column-clearing pose
#: may take; past it the pose is chosen against the occupancy pool instead.
_MAX_DROP = 22.86
#: The drop of a pool-chosen pose: the template's own minimum.
_SHORT_DROP = 15.24
#: How far along the run the series element's analog-side pin may land.
_MAX_RUN = 45.72
#: The pitch of the cap columns along the run, and of the offsets tried.
_COL_PITCH = 7.62
_OFFSET_STEP = 2.54

#: Series feed elements: bead (the _OTHER_PASSIVE_SYMS set), plain L, or R.
_SERIES_SYMS = frozenset({"Device:L", "Device:L_Small"}) | _OTHER_PASSIVE_SYMS | _R_SYMS


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _is_railish(net_name: str, power_symbol_for) -> bool:
    """The feed side: a glyph-table rail OR a net_roles-broad supply
    (VIN/VSYS-class rails have no stock glyph but are still rails)."""
    from silkroute.core.authoring.sch.net_roles import is_power_net
    if power_symbol_for(net_name) is not None and not _is_gnd(net_name, power_symbol_for):
        return True
    return is_power_net(net_name)


class VddaSupplyFilterPrimitive:
    """Analog-supply / VREF filter: [rail → series →] node → caps → GND."""

    name = "vdda_supply_filter"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from silkroute.core.authoring.sch.pin_roles import pin_roles as pin_roles_of

        from ...sch.power_symbols import power_symbol_for

        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        parts_by_ref = {p.ref: p for p in getattr(circuit, "parts", [])}
        if not nets or not parts_by_ref:
            return []

        sym_of = {r: (ctx.symbol_of(r) or "") for r in parts_by_ref}
        net_nodes: dict[str, list[tuple[str, str]]] = {}
        pin_count: dict[str, int] = {}
        for net in nets:
            net_nodes[net.name] = list(net.nodes)
            for ref, _pad in net.nodes:
                pin_count[ref] = pin_count.get(ref, 0) + 1

        def kind(ref: str) -> Optional[str]:
            s = sym_of.get(ref, "")
            if s in _C_SYMS:
                return "C"
            if s in _SERIES_SYMS:
                return "Z"
            if s in _SW_SYMS:
                return "SW"
            return None

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        out: list[Match] = []
        claimed: set[str] = set()
        seen_nets: set[str] = set()
        for aref in sorted(parts_by_ref):
            sym = sym_of.get(aref, "")
            if not sym or kind(aref) is not None:
                continue
            try:
                pads = ctx.catalog.pin_numbers(sym)
            except Exception:
                continue
            for pad in pads:
                roles = pin_roles_of(ctx.catalog, sym, pad)
                role = ("vref" if "vref" in roles
                        else "analog_supply" if "analog_supply" in roles else None)
                if role is None:
                    continue
                snet = next(
                    (n for n, nodes in net_nodes.items()
                     if any(r == aref and p == pad for r, p in nodes)), None)
                if snet is None or snet in seen_nets or power_symbol_for(snet):
                    continue
                seen_nets.add(snet)

                caps: list[str] = []
                z_ref = None
                ok = True
                anchor_pads = [pad]
                for mref, mpad in net_nodes[snet]:
                    if mref == aref:
                        if mpad != pad:
                            # A second pin of the anchor part is fine only if
                            # it also carries an analog role (VDDA+VREF+ tied).
                            mroles = pin_roles_of(ctx.catalog, sym, mpad)
                            if "analog_supply" in mroles or "vref" in mroles:
                                anchor_pads.append(mpad)
                            else:
                                ok = False
                        continue
                    k = kind(mref)
                    if k == "C" and is_2pin(mref):
                        caps.append(mref)
                    elif k == "Z" and is_2pin(mref) and z_ref is None:
                        z_ref = mref
                    else:
                        ok = False
                caps = sorted(set(caps))
                if not ok or not caps or any(c in claimed for c in caps) \
                        or (z_ref is not None and z_ref in claimed):
                    continue

                cap_meta = []
                for cref in caps:
                    cnets = nets_of(cref)
                    if len(cnets) != 2 or snet not in cnets:
                        ok = False
                        break
                    far = next((n for n in cnets if n != snet), None)
                    if far is None or not _is_gnd(far, power_symbol_for):
                        ok = False
                        break
                    cap_meta.append({
                        "ref": cref,
                        "sig_pad": next(p for r, p in net_nodes[snet] if r == cref),
                        "gnd_pad": next(p for r, p in net_nodes[far] if r == cref),
                    })
                if not ok:
                    continue

                z_meta = None
                if z_ref is not None:
                    znets = nets_of(z_ref)
                    if len(znets) != 2 or snet not in znets:
                        continue
                    zfar = next((n for n in znets if n != snet), None)
                    if zfar is None or zfar == snet \
                            or _is_gnd(zfar, power_symbol_for) \
                            or not _is_railish(zfar, power_symbol_for):
                        continue    # the feed must come FROM a rail
                    z_meta = {
                        "ref": z_ref,
                        "sig_pad": next(p for r, p in net_nodes[snet] if r == z_ref),
                        "rail_pad": next(p for r, p in net_nodes[zfar] if r == z_ref),
                        "rail_net": zfar,
                    }

                claimed.update(caps)
                if z_ref is not None:
                    claimed.add(z_ref)
                out.append(Match(
                    primitive_name=self.name,
                    anchor=PinRef(aref, pad),
                    member_refs=tuple(caps) + ((z_ref,) if z_ref else ()),
                    meta={
                        "net": snet, "caps": cap_meta, "z": z_meta,
                        "role": role,
                        "variant": "filtered" if z_ref else "degenerate",
                        "anchor_ref": aref, "anchor_pad": pad,
                        "anchor_pads": anchor_pads,
                    },
                ))

        # SR-393 bottom-nearest column stagger for sibling anchors on one part.
        per_anchor: dict[str, list[Match]] = {}
        for match in out:
            per_anchor.setdefault(match.meta["anchor_ref"], []).append(match)
        for aref, group in per_anchor.items():
            def _pin_y(mt: Match) -> tuple:
                w = ctx.pin_world(mt.meta["anchor_ref"], mt.meta["anchor_pad"])
                return ((-w[1]) if w is not None else 0.0, mt.meta["anchor_pad"])
            for col, mt in enumerate(sorted(group, key=_pin_y)):
                mt.meta["column_index"] = col
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        aref, apad = m["anchor_ref"], m["anchor_pad"]
        node = ctx.pin_world(aref, apad)
        if node is None:
            return LocalLayout()
        from ...sch.geometry import pin_outward_unit
        cons = ctx.part_at.get(aref)
        try:
            ox, oy = pin_outward_unit(cons, apad, ctx.catalog)
        except Exception:
            ox, oy = -1.0, 0.0
        if abs(ox) < abs(oy):
            return LocalLayout()     # vertical entry pin: generic fallback
        ox = 1.0 if ox >= 0 else -1.0

        nx, ny = _snap(node[0]), _snap(node[1])
        c_drop = 15.24
        try:
            tips = [ctx.pin_world(aref, str(p))
                    for p in ctx.catalog.pin_numbers(cons.symbol)]
            tips = [t for t in tips if t is not None]
            if tips:
                c_drop = max(c_drop, (max(t[1] for t in tips) + 7.62) - ny)
        except Exception:
            pass

        col = m.get("column_index", 0)
        plan, reserved = None, ()
        if c_drop > _MAX_DROP:
            plan = _bounded_plan(m, ctx, (nx, ny), ox)
            loose = _loose_parts(m, ctx) if plan is None else frozenset()
            if loose:
                plan = _bounded_plan(m, ctx, (nx, ny), ox, loose=loose)
                reserved = () if plan is None else (_room(plan, ctx),)
        if plan is None:
            # the pin-column-clearing pose; the SR-393 zigzag between sibling
            # anchors rides on the drop
            plan = _plan(m, ctx, (nx, ny), ox, _COL_PITCH + col * _COL_PITCH,
                         c_drop + (col % 2) * _COL_PITCH)
        if plan is None:
            return LocalLayout()
        placed, wires = plan
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset({m["net"]}),
            reserved=reserved,
        )


def _plan(m: dict, ctx: TemplateContext, node: tuple, ox: float, a0: float,
          c_drop: float):
    """The pose for one run offset and cap drop: ``(placed, wires)``, or None
    when a member is missing or a pad will not resolve.

    The first cap junction sits ``a0`` along the run from the anchor pin
    ``node``, each further cap one column pitch on, every cap hanging
    ``c_drop`` below its junction; the series element (if any) lies on the
    run past the last junction."""
    nx, ny = node
    snet = m["net"]
    placed: dict = {}
    wires: list[WireSeg] = []
    a = a0
    last_j = (nx, ny)
    for cm in m["caps"]:
        cpart = ctx.part_at.get(cm["ref"])
        if cpart is None:
            return None
        jx = _snap(nx + ox * a)
        best = _orient(cpart, (jx, _snap(ny + c_drop)), cm["sig_pad"],
                       (jx, ny), (0.0, 180.0), ctx)
        if best is None:
            return None
        placed[cm["ref"]] = ((jx, _snap(ny + c_drop)), best[1])
        wires.append(WireSeg(a=last_j, b=(jx, ny), net=snet))
        wires.append(WireSeg(a=(jx, ny), b=(best[2][0], best[2][1]), net=snet))
        last_j = (jx, ny)
        a += _COL_PITCH

    if m.get("z"):
        zm = m["z"]
        zpart = ctx.part_at.get(zm["ref"])
        if zpart is None:
            return None
        z_sig_x = _snap(nx + ox * a)
        z_cx = _snap(nx + ox * (a + 3.81))
        best = _orient(zpart, (z_cx, ny), zm["sig_pad"],
                       (z_sig_x, ny), (90.0, 270.0), ctx)
        if best is None:
            return None
        placed[zm["ref"]] = ((z_cx, ny), best[1])
        wires.append(WireSeg(a=last_j, b=(best[2][0], best[2][1]), net=snet))
    return placed, wires


def _orient(part, center, role_pad, target, rotations, ctx: TemplateContext):
    """``part`` at ``center`` under whichever of ``rotations`` puts ``role_pad``
    nearest ``target``: ``(distance², rotation, pad_world)``, or None."""
    from ...sch.geometry import pin_world_position
    best = None
    for rot in rotations:
        trial = dataclasses.replace(part, at_mm=center, rotation_deg=rot)
        try:
            pw = pin_world_position(trial, role_pad, ctx.catalog)
        except Exception:
            continue
        d = (pw[0] - target[0]) ** 2 + (pw[1] - target[1]) ** 2
        if best is None or d < best[0]:
            best = (d, rot, pw)
    return best


def _loose_parts(m: dict, ctx: TemplateContext) -> frozenset:
    """The two-pin parts the place stage moves off a reserved box (#55): not the
    filter's own, not one a motif has placed, not a capacitor."""
    own = {c["ref"] for c in m["caps"]} | ({m["z"]["ref"]} if m.get("z") else set())
    out = set()
    for ref in ctx.part_at:
        sym = ctx.symbol_of(ref)
        if ref in own or ref in ctx.placed_so_far or not sym or sym in _C_SYMS:
            continue
        try:
            if len(ctx.catalog.pin_numbers(sym)) <= 2:
                out.add(ref)
        except Exception:
            continue
    return frozenset(out)


def _room(plan: tuple, ctx: TemplateContext) -> tuple:
    """The box ``plan`` draws in, with a caption line's room round it."""
    from ...sch.geometry import body_world_bbox
    placed, wires = plan
    xs = [p[0] for w in wires for p in (w.a, w.b)]
    ys = [p[1] for w in wires for p in (w.a, w.b)]
    for ref, (centre, rot) in placed.items():
        bb = body_world_bbox(dataclasses.replace(ctx.part_at[ref], at_mm=centre, rotation_deg=rot),
                             ctx.symbol_of(ref), ctx.catalog)
        xs += [bb[0], bb[2]]
        ys += [bb[1], bb[3]]
    return (min(xs) - _GRID_MM, min(ys) - _GRID_MM, max(xs) + _GRID_MM, max(ys) + _GRID_MM)


def _bounded_plan(m: dict, ctx: TemplateContext, node: tuple, ox: float,
                  loose: frozenset = frozenset()):
    """SR-3045: the short-drop pose chosen against the occupancy pool, or None.

    Tried nearest the pin first: the run offset grows by ``_OFFSET_STEP`` until
    the series element's analog pin would pass ``_MAX_RUN``. The first offset
    whose caps, series element and wires touch nothing foreign is taken; None
    when there is none, and the caller keeps the long column. ``loose`` parts
    are not in the pool (#55)."""
    members = {c["ref"] for c in m["caps"]}
    if m.get("z"):
        members.add(m["z"]["ref"])
    own_pin = (m["anchor_ref"], m["anchor_pad"])
    pool = _pool(ctx, members | loose, own_pin)
    a0 = _COL_PITCH
    last = _MAX_RUN - _COL_PITCH * len(m["caps"])
    while a0 <= last + 1e-6:
        plan = _plan(m, ctx, node, ox, a0, _SHORT_DROP)
        if plan is None:
            return None
        if (_is_clear(plan, pool, ctx, m["net"], own_pin)
                and not enters_reserved(LocalLayout(placed_parts=plan[0], wires=plan[1]), ctx)):
            return plan
        a0 += _OFFSET_STEP
    return None


def _pool(ctx: TemplateContext, members: set, own_pin: tuple):
    """Bodies, foreign pins and their stub rays (``pose_corridor``), read at
    the positions motifs earlier in this pass chose, plus the wires they drew.

    The anchor part's body is exempt (the run starts at its edge) but its other
    pins stay: their stubs are what the cap columns must stand clear of."""
    moved = getattr(ctx, "placed_so_far", None) or {}
    pool_ctx = ctx
    if moved:
        patched = dict(ctx.part_at)
        for ref, ((px, py), rot) in moved.items():
            if ref in patched:
                patched[ref] = dataclasses.replace(
                    patched[ref], at_mm=(px, py), rotation_deg=rot)
        pool_ctx = dataclasses.replace(ctx, part_at=patched)
    pool = pose_corridor.build_occupancy(
        pool_ctx, exclude_bodies=members | {own_pin[0]}, exclude_pins=members,
        own_pin=own_pin)
    for w in getattr(ctx, "wires_so_far", None) or ():
        if w.a != w.b:
            pool.add_segment(w.a, w.b, net=w.net, kind="wire")
    return pool


def _is_clear(plan: tuple, pool, ctx: TemplateContext, snet: str,
              own_pin: tuple) -> bool:
    """True when no member body and no wire of ``plan`` touches a pool entry
    of another net (the anchor pin's own stub ray is the run, and exempt)."""
    from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

    from ...sch.geometry import body_world_bbox
    placed, wires = plan
    key = (own_pin[0], str(own_pin[1]))
    for ref, (centre, rot) in placed.items():
        part = ctx.part_at[ref]
        lib = getattr(part, "symbol", None) or default_symbol_for(
            part.ref, getattr(part, "footprint", ""))
        trial = dataclasses.replace(part, at_mm=centre, rotation_deg=rot)
        try:
            bb = body_world_bbox(trial, lib, ctx.catalog)
        except Exception:
            return False
        if pool.collides(bb, net=snet, exempt_key=key):
            return False
    return not any(
        w.a != w.b and pool.segment_collides(w.a, w.b, net=w.net, exempt_key=key)
        for w in wires)


_vdda_supply_filter: Primitive = register(VddaSupplyFilterPrimitive())
