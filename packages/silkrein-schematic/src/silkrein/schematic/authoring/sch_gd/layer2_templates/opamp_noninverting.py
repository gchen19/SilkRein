"""opamp_noninverting motif — recognize-then-draw (motif-library sprint).

Non-inverting op-amp amplifier (research note
``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 3 — gain
``1 + Rf/Rg``). An op-amp gate whose SIGNAL drives the NON-inverting (+IN) input
directly, with the gain divider hanging on the inverting (−IN) node: a feedback
resistor ``Rf`` from OUT → −IN and a ground-leg resistor ``Rg`` from −IN → GND.

Disambiguation (the recognizer is strict so it never steals an adjacent motif):
  * vs ``opamp_buffer`` — the buffer SHORTS OUT≡−IN with NO passive in the
    feedback slot (the ``Rg→∞`` degenerate). We require a real ``Rf`` bridging
    OUT↔−IN *and* a real ``Rg`` from −IN to GND, so a buffer never matches here.
  * vs the inverting amp — there the signal enters via a series ``Rin`` into −IN
    and +IN sits at GND/reference. We require the SIGNAL on +IN (a non-power
    signal net) and the −IN ground-leg resistor to land on GND, so an inverting
    stage (whose −IN series-R comes from a signal net, +IN at GND) never matches.

Idiomatic drawing: KiCad draws the gate +IN-up / −IN-down by default, so to get
the textbook "feedback above the body" the emitter VERTICALLY MIRRORS the gate
(``placed_mirror="x"``) — −IN rises to the top-left, +IN drops to the bottom-left
carrying the signal, OUT stays on the right. ``Rf`` is then a short ⊓ wire drawn
ABOVE the body from OUT up-and-over to −IN; ``Rg`` drops from the −IN node down to
a GND power symbol (left of the +IN signal column so it never crosses it). The
feedback nets (``OUT`` and the −IN divider node) are claimed in ``handled_nets``
so Layer 1 never label-routes them (the repo's W1 wire-vs-label fix).

Pin ROLES are resolved from the catalog's ``pin_name``/``pin_type`` — NEVER
hardcoded pad numbers (they differ per package). GND and the V± rails are LEFT to
the power-symbol router (never claimed); only the internal feedback divider nets
are this motif's to wire. The shared V± supply unit + bypass caps are emitted by
the multi-unit pipeline + the decoupler primitive on the (now-mirrored) gate.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _is_ground, _lib_id
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from ..signal_cap import net_has_sheet_driver
from .opamp_buffer import _gate_roles, _supply_pads
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 1.27
_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


class OpampNoninvertingPrimitive:
    """Non-inverting op-amp amp: signal on +IN, Rf(OUT↔−IN) + Rg(−IN↔GND)."""

    name = "opamp_noninverting"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from ...sch.power_symbols import power_symbol_for

        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        if not nets:
            return []

        # (ref, pad) -> net; net -> nodes; per-ref pin count; ref -> set(nets).
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        pin_count: dict[str, int] = {}
        nets_of_ref: dict[str, set[str]] = {}
        for net in nets:
            nodes_of[net.name] = list(net.nodes)
            for (r, p) in net.nodes:
                net_of[(r, str(p))] = net.name
                pin_count[r] = pin_count.get(r, 0) + 1
                nets_of_ref.setdefault(r, set()).add(net.name)

        def is_gnd(nm: str) -> bool:
            return nm.strip().upper() == "GND" or power_symbol_for(nm) == "power:GND"

        def is_power(nm: str) -> bool:
            return power_symbol_for(nm) is not None

        def is_r(ref: str) -> bool:
            return (ctx.symbol_of(ref) or "") in _R_SYMS and pin_count.get(ref, 0) == 2

        out: list[Match] = []
        for ref, part in ctx.part_at.items():
            lib_id = _lib_id(part)
            unit = int(getattr(part, "unit", 1) or 1)
            roles = _gate_roles(ctx.catalog, lib_id, unit)
            if not all(k in roles for k in ("in-", "in+", "out")):
                continue  # not an op-amp gate
            out_pad, inn_pad, inp_pad = roles["out"], roles["in-"], roles["in+"]
            out_net = net_of.get((ref, out_pad))
            inn_net = net_of.get((ref, inn_pad))
            inp_net = net_of.get((ref, inp_pad))
            if out_net is None or inn_net is None or inp_net is None:
                continue
            # Buffer guard: a follower shorts OUT≡−IN. A non-inverting amp does not.
            if out_net == inn_net:
                continue
            # Signal must drive +IN: a plain non-power, non-GND net (the inverting
            # amp grounds +IN, so requiring a signal net there excludes it).
            if is_power(inp_net) or is_gnd(inp_net):
                continue
            # The −IN divider node carries EXACTLY {U.−IN, Rf, Rg} and nothing else
            # (a series Rin from a signal net would be the inverting amp).
            inn_members = nodes_of.get(inn_net, [])
            r_on_inn = {r for (r, _p) in inn_members if r != ref and is_r(r)}
            non_r_extra = [r for (r, _p) in inn_members if r != ref and not is_r(r)]
            if non_r_extra or len(r_on_inn) != 2:
                continue
            # Rf = the −IN resistor that ALSO touches OUT; Rg = the one to GND.
            rf_ref = rg_ref = None
            for rr in r_on_inn:
                others = nets_of_ref.get(rr, set()) - {inn_net}
                if len(others) != 1:
                    continue
                far_net = next(iter(others))
                if far_net == out_net:
                    rf_ref = rr
                elif is_gnd(far_net):
                    rg_ref = rr
            if rf_ref is None or rg_ref is None or rf_ref == rg_ref:
                continue
            # Resolve Rf / Rg pads by NET ROLE (never pad number).
            rf_inn_pad = next((p for (r, p) in inn_members if r == rf_ref), None)
            rf_out_pad = next((p for (r, p) in nodes_of.get(out_net, [])
                               if r == rf_ref), None)
            rg_inn_pad = next((p for (r, p) in inn_members if r == rg_ref), None)
            rg_gnd_net = next(n for n in (nets_of_ref.get(rg_ref, set()) - {inn_net}))
            rg_gnd_pad = next((p for (r, p) in nodes_of.get(rg_gnd_net, [])
                               if r == rg_ref), None)
            if None in (rf_inn_pad, rf_out_pad, rg_inn_pad, rg_gnd_pad):
                continue

            supply = _supply_pads(ctx.catalog, lib_id)
            # An on-sheet driver (an RC filter's R) means +IN is no interface input:
            # Layer 1 draws the net, and no PWR_FLAG stands in for a driver.
            in_driven = net_has_sheet_driver(nodes_of.get(inp_net, []), ctx.part_at,
                                             ctx.catalog, skip=((ref, inp_pad),))
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=(ref, rf_ref, rg_ref),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inn_net": inn_net, "in_net": inp_net,
                    "in_driven": in_driven,
                    "rf_ref": rf_ref, "rf_inn_pad": rf_inn_pad, "rf_out_pad": rf_out_pad,
                    "rg_ref": rg_ref, "rg_inn_pad": rg_inn_pad, "rg_gnd_pad": rg_gnd_pad,
                    "vpos_pad": supply.get("vpos"), "vneg_pad": supply.get("vneg"),
                    "vpos_net": net_of.get((ref, supply.get("vpos", "")), None),
                    "vneg_net": net_of.get((ref, supply.get("vneg", "")), None),
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        ref = match.member_refs[0]
        part = ctx.part_at.get(ref)
        m = match.meta
        rf = ctx.part_at.get(m["rf_ref"])
        rg = ctx.part_at.get(m["rg_ref"])
        if part is None or rf is None or rg is None:
            return LocalLayout()
        catalog = ctx.catalog
        lib_id = _lib_id(part)

        # NO vertical mirror. KiCad draws +IN-up / −IN-down by default, and the
        # opamp_buffer worked example documents *why* a gate mirror is the wrong
        # tool here: it flips the V± supply unit too, so the decoupler then snaps
        # the bypass caps to the flipped pins and the cap-fan de-collision shoves
        # them PAST the critical-attach radius (measured: Cvp/Cvn 21.9 mm from U1,
        # two ``critical_attach_far`` softs) and crowds the signal flag onto a pin.
        # So we keep the default orientation and route the feedback UNDER the body
        # (a ⊔, exactly like the buffer) — the bottom is title-free, and the ⊔
        # brackets the lower bypass cap instead of trapping it inside the loop.
        gate = part

        def pw(p: str) -> Optional[tuple[float, float]]:
            try:
                return pin_world_position(gate, p, catalog)
            except Exception:
                return None

        out_xy = pw(m["out_pad"])
        inn_xy = pw(m["inn_pad"])
        if out_xy is None or inn_xy is None:
            return LocalLayout()
        try:
            bx0, by0, bx1, by1 = body_world_bbox(gate, lib_id, catalog)
        except Exception:
            ax, ay = part.at_mm
            bx0, by0, bx1, by1 = ax - 5.08, ay - 5.08, ax + 5.08, ay + 5.08

        ox, oy = out_xy
        ix, iy = inn_xy  # −IN tip (bottom-left, default orientation)
        out_net, inn_net = m["out_net"], m["inn_net"]

        # --- Rg: vertical, directly below −IN; the −IN node drops to GND. --------
        # Nothing sits below −IN (+IN is the upper input), so Rg drops straight
        # down on the −IN column — clear of the centred V± pin column to its right.
        rg_x = _snap(ix)
        rg_cy = _snap(iy + 6.35)
        rg_rot, (rg_in_wx, rg_in_wy) = self._orient(
            rg, (rg_x, rg_cy), m["rg_inn_pad"], (rg_x, iy), (0.0, 180.0), catalog)

        # --- Rf: horizontal, in a ⊔ UNDER the body; OUT → −IN feedback wire. -----
        # Drop the ⊔ floor below the lower bypass cap (≈14 mm under the V− pin) so
        # the feedback bar brackets the cap rather than crossing its drop wire.
        bot_y = _snap(by1 + 27.94)
        lx = _snap(ix - 8.89)                  # left bracket, clear of the Rg column
        rf_cx = _snap((lx + ox) / 2.0)
        rf_rot, (rf_in_wx, rf_in_wy) = self._orient(
            rf, (rf_cx, bot_y), m["rf_inn_pad"], (lx, bot_y), (90.0, 270.0), catalog)
        rf_out_w = self._pin_at(rf, (rf_cx, bot_y), rf_rot, m["rf_out_pad"], catalog)

        wires = [
            # VOUT: OUT down to the ⊔ floor, across to Rf's OUT pad.
            WireSeg(a=(ox, oy), b=(ox, bot_y), net=out_net),
            WireSeg(a=(ox, bot_y), b=(rf_out_w[0], rf_out_w[1]), net=out_net),
            # NINV: Rf's −IN pad up-and-over the left bracket to the −IN node.
            WireSeg(a=(rf_in_wx, rf_in_wy), b=(lx, bot_y), net=inn_net),
            WireSeg(a=(lx, bot_y), b=(lx, iy), net=inn_net),
            WireSeg(a=(lx, iy), b=(ix, iy), net=inn_net),
            # NINV: −IN node straight down into Rg's top pad.
            WireSeg(a=(ix, iy), b=(rg_in_wx, rg_in_wy), net=inn_net),
        ]
        # Rg's GND pad is LEFT to the power-symbol router (never claim GND).

        # --- PWR_FLAGs: V± supply pins + the +IN signal (no on-sheet driver). ----
        try:
            catalog.ensure("power:PWR_FLAG")
        except Exception:
            pass
        power_symbols = []
        for pad_key, net_key in (("vpos_pad", "vpos_net"), ("vneg_pad", "vneg_net")):
            pad = m.get(pad_key)
            net = m.get(net_key)
            if not pad or not net:
                continue
            if _is_ground(net):
                # SINGLE-RAIL (SR-106): a GND-tied V- is a normal ground
                # connection — the power-symbol router drops its GND glyph;
                # a PWR_FLAG here would double-claim the net. Mirrors the
                # rail-aware sprint motifs (opamp_summing et al.).
                continue
            tip = pw(pad)
            if tip is None:
                continue
            try:
                ow = pin_outward_unit(gate, pad, catalog)
            except Exception:
                ow = (0.0, 1.0)
            power_symbols.append(PowerSym(at=tip, net=net, outward=ow,
                                          lib="power:PWR_FLAG"))
        inp_tip = pw(m["inp_pad"])
        in_net = None if m.get("in_driven") else m.get("in_net")
        if inp_tip is not None and in_net:
            try:
                ow = pin_outward_unit(gate, m["inp_pad"], catalog)
            except Exception:
                ow = (-1.0, 0.0)
            # Stub the signal out a couple of grids before flagging it, so the
            # PWR_FLAG glyph clears the gate's "+" pin-name text (label_over_pin_text).
            stub = (_snap(inp_tip[0] + ow[0] * 3.81), _snap(inp_tip[1] + ow[1] * 3.81))
            wires.append(WireSeg(a=inp_tip, b=stub, net=in_net))
            power_symbols.append(PowerSym(at=stub, net=in_net, outward=ow,
                                          lib="power:PWR_FLAG"))

        # Claim the input net too: its driver is the flag we just stubbed out, so
        # Layer 1 must not ALSO drop its own label back on the +IN pin (a second
        # 'VIN' over the gate's "+" pin text = label_over_pin_text).
        handled = {out_net, inn_net}
        if in_net:
            handled.add(in_net)
        return LocalLayout(
            placed_parts={
                ref: (part.at_mm, part.rotation_deg),
                m["rf_ref"]: ((rf_cx, bot_y), rf_rot),
                m["rg_ref"]: ((rg_x, rg_cy), rg_rot),
            },
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset(handled),
        )

    @staticmethod
    def _pin_at(part, center, rot, pad, catalog) -> tuple[float, float]:
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot)
        try:
            pw = pin_world_position(trial, pad, catalog)
            return (pw[0], pw[1])
        except Exception:
            return center

    @staticmethod
    def _orient(part, center, role_pad, target, rotations, catalog):
        """Place ``part`` at ``center`` with whichever rotation in ``rotations``
        puts ``role_pad`` nearest ``target``. Returns (rotation, role_pad_world).
        Intent carried by orientation, not pad number (rc_lowpass pattern)."""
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
                best = (d, rot, (pw[0], pw[1]))
        if best is None:
            return rotations[0], center
        return best[1], best[2]


_opamp_noninverting: Primitive = register(OpampNoninvertingPrimitive())
