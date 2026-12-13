"""mosfet_high_side_switch motif — recognize-then-draw (motif-library sprint).

The high-side inversion of ``mosfet_low_side_switch`` (research note
``design/greenfield/motif_library/research/bjt_mosfet_stages.md`` §2): a
**standalone** high-side P-MOSFET / PNP switch. A logic-level gate-drive net (a
port / label, NOT a >=3-pin IC pin) drives the transistor through a gate series
resistor ``Rg``; an optional pull-**up** ``Rpu`` (gate -> the source rail) holds
the P-FET off when the driver is hi-Z; the transistor switches a **grounded**
load (a resistor / LED / coil) from a ``+V`` rail — so the load stays referenced
to GND — with the **source on the rail** and the **drain on the load**.

This is the standalone Tier-A case (the research note assigns the
MCU-*pin*-adjacent case to ``lane_arbiter``). The motif is kept disjoint from
``lane_arbiter`` by the gate guard (the driver side of ``Rg`` must NOT reach a
>=3-pin IC), and disjoint from ``mosfet_low_side_switch`` by the defining
**source-on-rail** test: the low-side detector requires source==GND, so the two
never co-fire on the same transistor.

Idiomatic drawing (research note §0.3 / §2 — the INVERSION of §1): transistor
body VERTICAL, **source UP** toward the ``+V`` rail, **drain DOWN** to the
grounded load, gate from the side through ``Rg`` (the body is flipped source-up,
which for a ``Device:Q_PMOS`` lands the gate pin on the RIGHT), the pull-up
``Rpu`` rising from the gate node toward the rail. Getting source-up wrong reads
as a broken low-side switch (research note §2 risk), so the source pad's rail
membership is the single source of truth for the flip.

Terminals are resolved by NET ROLE (source->+V rail, drain->load->GND,
gate<-Rg), NEVER by a hardcoded pad string (research note §0.2: this install's
``Device:Q_PMOS`` uses LETTER pads ``G/S/D``). GND and the ``+V`` rail are left
to the power-symbol router (never claimed in ``handled_nets``, per
``decoupler.py``); only the internal signal nets GATE + DRAIN are wired here.

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism.
"""
from __future__ import annotations

from dataclasses import replace

from ...sch.geometry import pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _is_transistor_ref, _lib_id
from ..ir import LocalLayout, PinRef, WireSeg
from ..layer1_geometry.orient import _orient_two_pin
from .primitive import Match, Primitive, TemplateContext, register


def _is_gnd(net_name: str) -> bool:
    if not power_symbol_for(net_name):
        return False
    u = net_name.upper()
    return "GND" in u or "VSS" in u or "VEE" in u


def _is_rail(net_name: str) -> bool:
    """A +V supply rail: backed by a power symbol but NOT a GND/VSS/VEE rail."""
    return bool(power_symbol_for(net_name)) and not _is_gnd(net_name)


def _net_index(circuit):
    """(pin_counts, nets_of): ref → #pin-appearances, ref → [nets touching it]."""
    pin_counts: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
            if r not in seen:
                seen.add(r)
                nets_of.setdefault(r, []).append(net)
    return pin_counts, nets_of


def _pads_of(circuit, ref) -> dict:
    """{pad: net_name} for every pad of ``ref`` (one net per pad)."""
    out: dict = {}
    for net in circuit.nets:
        for r, p in net.nodes:
            if r == ref:
                out[str(p)] = net.name
    return out


class MosfetHighSideSwitchPrimitive:
    """Standalone high-side P-MOSFET/PNP switch drawn in the canonical vertical
    arrangement INVERTED from the low-side stage (source up to the rail, drain
    down to the grounded load, gate from the side through Rg, optional pull-up
    rising to the rail)."""

    name = "mosfet_high_side_switch"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        parts = ctx.part_at
        pin_counts, nets_of = _net_index(circuit)
        out: list[Match] = []

        for q in sorted(parts):
            if not _is_transistor_ref(q, parts) or pin_counts.get(q, 0) != 3:
                continue
            qpads = _pads_of(circuit, q)
            if len(qpads) != 3:
                continue

            # --- source: the pad on a +V rail (this is what makes it high-side,
            #     and is the clean separator from the low-side switch whose
            #     source sits on GND — research note §2 disambiguation).
            source_pad = next((p for p, n in qpads.items() if _is_rail(n)), None)
            if source_pad is None:
                continue
            rail_net = qpads[source_pad]

            # --- gate: pin-type 'input' if the symbol exposes it, else the
            #     non-source pad whose net carries the gate series R.
            lib = _lib_id(parts[q])
            gate_pad = None
            for p in qpads:
                if p == source_pad:
                    continue
                try:
                    if (ctx.catalog.pin_type(lib, p) or "").lower() == "input":
                        gate_pad = p
                        break
                except Exception:
                    pass

            # Resolve the gate series R (Rg) on the gate net, plus optional Rpu.
            def _gate_drive_on(net_name):
                """(rg_ref, gate_drv_net, rpu_ref) for ``net_name`` as the gate
                net, or None. Rg = a 2-pin R whose OTHER net carries NO >=3-pin
                IC (the standalone guard that excludes the lane_arbiter MCU-pin
                case) and is NOT a +V rail. Rpu = an optional 2-pin R from the
                gate net UP to a +V rail (the pull-up that parks the P-FET off)."""
                members = {r for net in circuit.nets if net.name == net_name
                           for (r, _p) in net.nodes if r != q}
                rs = sorted(r for r in members
                            if r.startswith("R") and pin_counts.get(r, 0) == 2)
                rg = rpu = drv = None
                for r in rs:
                    other = [n for n in nets_of.get(r, []) if n.name != net_name]
                    if len(other) != 1:
                        continue
                    onet = other[0]
                    if _is_rail(onet.name):
                        rpu = r
                        continue
                    # driver side must not reach a >=3-pin IC (standalone).
                    has_ic = any(pin_counts.get(rr, 0) >= 3 and rr in parts
                                 and not _is_transistor_ref(rr, parts)
                                 for (rr, _p) in onet.nodes if rr != r)
                    if has_ic:
                        return None
                    if rg is None:
                        rg, drv = r, onet.name
                if rg is None:
                    return None
                return rg, drv, rpu

            gate_info = None
            if gate_pad is not None:
                gate_info = _gate_drive_on(qpads[gate_pad])
            else:
                # fall back: the non-source pad that resolves a gate drive.
                for p in qpads:
                    if p == source_pad:
                        continue
                    gi = _gate_drive_on(qpads[p])
                    if gi is not None:
                        gate_pad, gate_info = p, gi
                        break
            if gate_pad is None or gate_info is None:
                continue
            rg_ref, gate_drv_net, rpu_ref = gate_info

            # --- drain: the remaining pad. Must reach GND through a 2-pin load
            #     (the grounded switched element). The drain net itself is a
            #     plain signal node (not a power rail).
            drain_pad = next((p for p in qpads
                              if p not in (source_pad, gate_pad)), None)
            if drain_pad is None:
                continue
            drain_net = qpads[drain_pad]
            if _is_gnd(drain_net) or power_symbol_for(drain_net):
                continue
            drain_members = {r for net in circuit.nets if net.name == drain_net
                             for (r, _p) in net.nodes if r != q}
            load_ref = gnd_net = None
            for r in sorted(drain_members):
                if pin_counts.get(r, 0) != 2 or r not in parts:
                    continue
                other = [n for n in nets_of.get(r, []) if n.name != drain_net]
                if len(other) != 1:
                    continue
                onet = other[0]
                # the grounded load's far side must be GND (load referenced to GND).
                if not _is_gnd(onet.name):
                    continue
                load_ref = r
                gnd_net = onet.name
            if load_ref is None or gnd_net is None:
                continue

            # SR-1149: the DRAIN net is claimed in ``handled_nets``, i.e. this
            # template promises to draw ALL of it. That promise only holds when
            # the net is the switch's own internal switch->load node. The guard
            # above rejects a rail by NAME (``power_symbol_for``), which a
            # CUSTOM-named switched rail walks straight past: on pic_programmer
            # the drain net is ``pic_sockets_VCC_PIC`` — a switched VCC feeding
            # 10 refs across the sheet. The template owns 4 of them, claims the
            # net anyway, and draws unrouted trunks to parts it knows nothing
            # about; they pierce the SUPP40 socket 3x and the PIC body once
            # (4 LETHAL wire_through_body). Decline on COVERAGE instead of on
            # the name — same discipline as fb_divider's multi_channel decline.
            # The net then falls to the generic router, which HAS the body
            # obstacle machinery this template does not.
            if drain_members - {load_ref}:
                continue

            members = [q, rg_ref, load_ref]
            if rpu_ref:
                members.append(rpu_ref)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(q, gate_pad),
                member_refs=tuple(members),
                meta={
                    "q": q, "gate_pad": gate_pad, "drain_pad": drain_pad,
                    "source_pad": source_pad, "gate_net": qpads[gate_pad],
                    "drain_net": drain_net, "rail_net": rail_net,
                    "gnd_net": gnd_net, "gate_drv_net": gate_drv_net,
                    "rg": rg_ref, "rpu": rpu_ref, "load": load_ref,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        cat = ctx.catalog
        parts = ctx.part_at
        m = match.meta
        q = m["q"]
        qpart = parts.get(q)
        if qpart is None:
            return LocalLayout()
        qx, qy = qpart.at_mm

        # Canonical high-side transistor: source UP (to the rail), drain DOWN (to
        # the load), gate from the side. The low-side stage draws Q_NMOS at rot 0
        # (drain up); the high-side INVERSION needs source up — pick whichever
        # rotation in {0,180} puts the source pad ABOVE the drain pad (smaller y),
        # resolved by geometry so it holds for any transistor symbol.
        q_rot = 0.0
        best_dy = None
        for rot in (0.0, 180.0):
            cand = replace(qpart, at_mm=(qx, qy), rotation_deg=rot)
            try:
                s = pin_world_position(cand, m["source_pad"], cat)
                d = pin_world_position(cand, m["drain_pad"], cat)
            except Exception:
                continue
            dy = d[1] - s[1]  # >0 ⇒ source above drain (source up)
            if best_dy is None or dy > best_dy:
                best_dy, q_rot = dy, rot

        q0 = replace(qpart, at_mm=(qx, qy), rotation_deg=q_rot)
        try:
            gtip = pin_world_position(q0, m["gate_pad"], cat)
            dtip = pin_world_position(q0, m["drain_pad"], cat)
        except Exception:
            return LocalLayout()

        placed: dict = {q: ((qx, qy), q_rot)}
        wires: list[WireSeg] = []

        def _pad_on(ref, net_name):
            for p in ("1", "2"):
                for net in ctx.circuit.nets:
                    if net.name == net_name and any(
                            r == ref and str(pp) == p for r, pp in net.nodes):
                        return p
            # generic resolve (covers non-1/2 pads)
            for net in ctx.circuit.nets:
                if net.name == net_name:
                    for r, pp in net.nodes:
                        if r == ref:
                            return str(pp)
            return None

        def _place_vertical(ref, down_net, up_net, cx, cy):
            """Place a 2-pin part vertical at (cx,cy) with its ``down_net`` pad at
            the bottom; return (down_xy, up_xy)."""
            part = parts[ref]
            down_pad = _pad_on(ref, down_net)
            rot = _orient_two_pin(part, cat, down_pad, (0.0, 1.0))
            cand = replace(part, at_mm=(cx, cy), rotation_deg=rot)
            up_pad = _pad_on(ref, up_net)
            down_xy = pin_world_position(cand, down_pad, cat)
            up_xy = pin_world_position(cand, up_pad, cat)
            placed[ref] = ((cx, cy), rot)
            return down_xy, up_xy

        # --- LOAD: vertical BELOW the drain, DRAIN pad up, GND pad down.
        load = m["load"]
        lx = dtip[0]
        ly = dtip[1] + 7.62
        l_down, l_up = _place_vertical(load, m["gnd_net"], m["drain_net"], lx, ly)
        # DRAIN: Q drain tip down to the load's top pad.
        wires.append(WireSeg(a=(dtip[0], dtip[1]), b=(l_up[0], l_up[1]),
                             net=m["drain_net"]))

        # --- Rg: horizontal on the GATE side (the flipped P-FET puts the gate pin
        #     OUTWARD; place Rg one pitch beyond it), Rg's GATE pad facing the Q.
        rg = m["rg"]
        gate_dir = 1.0 if gtip[0] >= qx else -1.0  # which side the gate sits on
        rgx, rgy = gtip[0] + gate_dir * 7.62, gtip[1]
        rg_part = parts[rg]
        rg_gate_pad = _pad_on(rg, m["gate_net"])
        rg_rot = _orient_two_pin(rg_part, cat, rg_gate_pad, (-gate_dir, 0.0))
        rg_cand = replace(rg_part, at_mm=(rgx, rgy), rotation_deg=rg_rot)
        rg_gate_xy = pin_world_position(rg_cand, rg_gate_pad, cat)
        placed[rg] = ((rgx, rgy), rg_rot)
        # GATE: Rg gate pad to the transistor gate tip.
        wires.append(WireSeg(a=(rg_gate_xy[0], rg_gate_xy[1]),
                             b=(gtip[0], gtip[1]), net=m["gate_net"]))

        # --- Rpu: vertical pull-up RISING from the Rg→gate junction toward the
        #     rail, GATE pad down, +V pad up. Its rail pin is lifted well ABOVE
        #     the source's so the power-symbol router gives the source and the
        #     pull-up each its own clean +V glyph (the INVERSION of the low-side
        #     "two separate GND glyphs" idiom). A shallower lift leaves the two
        #     +V pins close enough that the rail-router merges them onto one bus
        #     that can cross the gate stub; _RPU_LIFT_MM clears the merge band.
        _RPU_LIFT_MM = 19.05
        rpu = m["rpu"]
        if rpu:
            px, py = rg_gate_xy[0], gtip[1] - _RPU_LIFT_MM
            _rpu_down, rpu_dn = _place_vertical(rpu, m["gate_net"], m["rail_net"],
                                                px, py)
            # GATE: rise straight up from the Rg→gate junction to Rpu's bottom pad.
            wires.append(WireSeg(a=(rg_gate_xy[0], rg_gate_xy[1]),
                                 b=(_rpu_down[0], _rpu_down[1]), net=m["gate_net"]))

        # Only the internal signal nets are fully wired here; GND, the +V rail,
        # and the GATE_DRV port are left to the power-symbol / port routers.
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset({m["gate_net"], m["drain_net"]}),
        )


_mosfet_high_side_switch: Primitive = register(MosfetHighSideSwitchPrimitive())
