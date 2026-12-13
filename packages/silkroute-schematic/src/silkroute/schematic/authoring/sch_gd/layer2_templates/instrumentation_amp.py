"""instrumentation_amp motif — the three-op-amp in-amp (Tier-B lever).

Research note ``design/greenfield/motif_library/research/opamp_circuits.md``
Rank 9. The classic composite: **two non-inverting input buffers** (U1, U2)
whose ``−IN`` nodes are joined by a **single shared gain resistor Rg**, each with
its own feedback resistor to its own output, feeding a **Rank-5 four-resistor
difference stage** (U3). Gain ``1 + 2·Rf/Rg``.

This module owns the **recognizer** (``detect_instrumentation_amp``) — the strict
composite fingerprint that keys the Tier-B *arrangement* lever. The distinctive,
false-positive-proof signature is the **shared Rg spanning two op-amp ``−IN``
nodes**: no other corpus fixture has a 2-pin resistor whose two nets are each the
inverting-input net of a *different* op-amp gate. On top of that we require each
of those two gates to be a non-inverting buffer (``−IN`` = ``{Rg, Rf_i, gate}``,
``+IN`` = a live signal) and a third gate downstream fed by both buffer outputs —
the difference stage.

Pin roles are resolved by ``pin_name``/``pin_type`` (never hardcoded pad numbers);
the resolver is shared with ``opamp_difference`` / ``opamp_buffer``.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Optional

from ...sch.geometry import pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LabelGlyph, LocalLayout, PinRef, PowerSym, WireSeg
from .opamp_difference import _gate_roles, _is_gnd
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 1.27


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


@dataclass(frozen=True)
class InAmpMatch:
    """The recognized three-op-amp in-amp composite.

    ``buf_a`` / ``buf_b`` are the two input-buffer gate refs (A = the one whose
    ``+IN`` sorts first, for determinism); ``diff`` is the difference-stage gate;
    ``rg`` the shared gain resistor; ``rf_a`` / ``rf_b`` the per-buffer feedback
    resistors; ``bridge`` the difference stage's four bridge resistors
    (input+feedback on each side). ``roles`` maps each gate ref to its
    ``{in-, in+, out}`` pad dict."""
    buf_a: str
    buf_b: str
    diff: str
    rg: str
    rf_a: str
    rf_b: str
    bridge: tuple
    roles: dict


def _index(circuit):
    """(net_of[(ref,pad)], nodes_of[net], nets_of_ref[ref], pin_count[ref])."""
    net_of: dict = {}
    nodes_of: dict = {}
    nets_of_ref: dict = {}
    pin_count: dict = {}
    for net in getattr(circuit, "nets", []) or []:
        nodes_of[net.name] = list(net.nodes)
        for (r, p) in net.nodes:
            net_of[(r, str(p))] = net.name
            nets_of_ref.setdefault(r, set()).add(net.name)
            pin_count[r] = pin_count.get(r, 0) + 1
    return net_of, nodes_of, nets_of_ref, pin_count


def detect_instrumentation_amp(part_at, circuit, catalog) -> Optional[InAmpMatch]:
    """The three-op-amp in-amp composite, or ``None`` (strict).

    Fires only on ``{two non-inverting input buffers sharing one Rg between their
    −IN nodes + a difference stage fed by both buffer outputs}``. ``part_at`` is
    the ``ref -> PartSpec`` map."""
    net_of, nodes_of, nets_of_ref, pin_count = _index(circuit)

    # --- op-amp gates: ref -> {in-, in+, out} NETS (resolved by role) ---
    gate_nets: dict = {}
    gate_roles: dict = {}
    for ref, part in part_at.items():
        lib_id = _lib_id(part)
        unit = int(getattr(part, "unit", 1) or 1)
        roles = _gate_roles(catalog, lib_id, unit)
        if not all(k in roles for k in ("in-", "in+", "out")):
            continue
        inn = net_of.get((ref, roles["in-"]))
        inp = net_of.get((ref, roles["in+"]))
        outn = net_of.get((ref, roles["out"]))
        if inn is None or inp is None or outn is None:
            continue
        if outn == inn:
            continue  # a follower (OUT≡−IN) is not an in-amp input buffer
        gate_nets[ref] = {"in-": inn, "in+": inp, "out": outn}
        gate_roles[ref] = roles

    if len(gate_nets) < 3:
        return None

    def _is_r(ref) -> bool:
        return (str(getattr(part_at.get(ref), "symbol", "") or "")
                .startswith("Device:R") and pin_count.get(ref, 0) == 2)

    def _other_net(ref, net_name):
        others = [n for n in nets_of_ref.get(ref, ()) if n != net_name]
        return others[0] if len(others) == 1 else None

    def _feedback_r(gate) -> Optional[str]:
        """The 2-pin R bridging this gate's −IN to its OUT (its feedback)."""
        inn, outn = gate_nets[gate]["in-"], gate_nets[gate]["out"]
        for (r, _p) in nodes_of.get(inn, ()):
            if _is_r(r) and _other_net(r, inn) == outn:
                return r
        return None

    # --- the shared Rg: a 2-pin R whose two nets are the −IN of two DISTINCT
    #     gates. That single structural fact is the in-amp's fingerprint. ---
    inv_owner = {g["in-"]: ref for ref, g in gate_nets.items()}
    for rg in sorted(r for r in nets_of_ref if _is_r(r)):
        rnets = sorted(nets_of_ref.get(rg, ()))
        if len(rnets) != 2:
            continue
        ga, gb = inv_owner.get(rnets[0]), inv_owner.get(rnets[1])
        if ga is None or gb is None or ga == gb:
            continue

        # both must be non-inverting input buffers: +IN a live (non-power) signal,
        # and each has its own feedback resistor.
        if _is_gnd(gate_nets[ga]["in+"]) or _is_gnd(gate_nets[gb]["in+"]):
            continue
        rf_a, rf_b = _feedback_r(ga), _feedback_r(gb)
        if rf_a is None or rf_b is None or rf_a == rf_b:
            continue

        # --- the difference stage: a third gate whose −IN and +IN are each fed,
        #     through a 2-pin R, from the two buffer outputs (bridge R1/R3). ---
        oa, ob = gate_nets[ga]["out"], gate_nets[gb]["out"]
        for diff, g in gate_nets.items():
            if diff in (ga, gb):
                continue
            dn, dp = g["in-"], g["in+"]

            def _fed_from(dnet, src_out):
                for (r, _p) in nodes_of.get(dnet, ()):
                    if _is_r(r) and _other_net(r, dnet) == src_out:
                        return r
                return None

            # buffer outputs may land on either diff input (order-agnostic).
            r1 = _fed_from(dn, oa) or _fed_from(dp, oa)
            r3 = _fed_from(dp, ob) or _fed_from(dn, ob)
            if r1 is None or r3 is None or r1 == r3:
                continue
            # the diff stage's own feedback + reference resistors (4-R bridge).
            rf_d = _feedback_r(diff)
            if rf_d is None:
                continue

            a, b = sorted((ga, gb), key=lambda r: str(gate_nets[r]["in+"]))
            return InAmpMatch(
                buf_a=a, buf_b=b, diff=diff, rg=rg,
                rf_a=_feedback_r(a), rf_b=_feedback_r(b),
                bridge=(r1, r3, rf_d),
                roles={a: gate_roles[a], b: gate_roles[b], diff: gate_roles[diff]},
            )
    return None


# --- the arrangement lever: place the two input buffers + shared Rg -----------
# The difference stage (U3 + R1/R3/Rf/R4) is drawn by ``opamp_difference``; this
# primitive owns ONLY the two input buffers and the shared gain resistor, which no
# other primitive claims (``opamp_noninverting`` needs the −IN ground-leg on GND;
# ``opamp_buffer`` needs OUT≡−IN — the in-amp buffers are neither). Idiomatic
# 3-column drawing: the two buffers stacked on the LEFT as vertical mirror images —
# top buffer default (−IN at the bottom, feedback arced OVER the top), bottom buffer
# mirror-x (−IN at the top, feedback arced UNDER the bottom) — so their two −IN
# nodes FACE each other across a short central gap where ``Rg`` stands vertical. The
# outputs OA/OB exit right toward the difference stage (bridged by label, exactly as
# ``opamp_difference`` already flags R1/R3's far pins). The +IN signals INA/INB stub
# LEFT to a PWR_FLAG; each feedback's −IN return leg drops on the FAR left, clear of
# that flag, so nothing crosses the output rows (the default's two lethal
# inter_net_wire_crossings were the feedback Rs sitting to the RIGHT of each gate,
# wrapping the −IN net back across the output wire).
_R_HALF = 3.81          # Device:R pin half-length
_RG_SPAN = 20.32        # vertical gap between the two facing −IN nodes (holds Rg)
_FB_OFF = 15.24         # how far the feedback bar sits beyond the gate body
_LEG_X = 17.78          # feedback −IN return leg offset LEFT of the gate — clear of
#                         the +IN flag + glyph body so the leg never clips INA/INB


class InstrumentationAmpPrimitive:
    """Three-op-amp in-amp: two input buffers + shared Rg (the difference stage is
    owned by ``opamp_difference``). Strict — fires only via
    ``detect_instrumentation_amp`` (byte-identical elsewhere on the corpus)."""

    name = "instrumentation_amp"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        match = detect_instrumentation_amp(ctx.part_at, ctx.circuit, ctx.catalog)
        if match is None:
            return []
        net_of, _nodes, _nets_of, _pc = _index(ctx.circuit)

        def gate_meta(g):
            r = match.roles[g]
            return {
                "inn_pad": r["in-"], "inp_pad": r["in+"], "out_pad": r["out"],
                "inn_net": net_of.get((g, r["in-"])),
                "inp_net": net_of.get((g, r["in+"])),
                "out_net": net_of.get((g, r["out"])),
            }

        return [Match(
            primitive_name=self.name,
            anchor=PinRef(match.buf_a, match.roles[match.buf_a]["out"]),
            member_refs=(match.buf_a, match.buf_b, match.rg,
                         match.rf_a, match.rf_b),
            meta={
                "buf_a": match.buf_a, "buf_b": match.buf_b, "rg": match.rg,
                "diff": match.diff,
                "rf_a": match.rf_a, "rf_b": match.rf_b,
                "a": gate_meta(match.buf_a), "b": gate_meta(match.buf_b),
            },
        )]

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        cat = ctx.catalog
        buf_a, buf_b, rg = m["buf_a"], m["buf_b"], m["rg"]
        pa = ctx.part_at.get(buf_a)
        pb = ctx.part_at.get(buf_b)
        prg = ctx.part_at.get(rg)
        if pa is None or pb is None or prg is None:
            return LocalLayout()
        ax, ay = pa.at_mm

        placed: dict[str, tuple[tuple[float, float], float]] = {}
        wires: list[WireSeg] = []
        psyms: list[PowerSym] = []
        labels: list[LabelGlyph] = []
        mirror: dict[str, str] = {}
        handled: set[str] = set()

        # buf_a: TOP, default orientation, feedback arced OVER the top (side=-1).
        a_inn = self._buffer(ctx, buf_a, m["a"], m["rf_a"], (ax, ay), None,
                             side=-1.0, placed=placed, wires=wires,
                             psyms=psyms, labels=labels, handled=handled)
        # buf_b: BOTTOM, mirror-x so its −IN faces UP; feedback arced UNDER (side=+1).
        # Position it so buf_b.−IN sits _RG_SPAN below buf_a.−IN, same x column.
        by = _snap(ay + 5.08 + _RG_SPAN)
        b_inn = self._buffer(ctx, buf_b, m["b"], m["rf_b"], (ax, by), "x",
                             side=+1.0, placed=placed, wires=wires,
                             psyms=psyms, labels=labels, handled=handled)
        mirror[buf_b] = "x"

        # Rg: vertical, centered between the two facing −IN nodes.
        rg_x = _snap(a_inn[0])
        rg_cy = _snap((a_inn[1] + b_inn[1]) / 2.0)
        # orient so the pad on buf_a's −IN net (NA) is on TOP (nearest a_inn)
        rg_na_pad = self._rf_node_pad(ctx, rg, m["a"]["inn_net"])
        rg_nb_pad = self._other_pad(ctx, rg, rg_na_pad)
        rg_rot, rg_top = self._orient_pad(prg, (rg_x, rg_cy), rg_na_pad,
                                          (rg_x, a_inn[1]), cat)
        placed[rg] = ((rg_x, rg_cy), rg_rot)
        rg_bot = self._pin_at(prg, (rg_x, rg_cy), rg_rot, rg_nb_pad, cat)
        na, nb = m["a"]["inn_net"], m["b"]["inn_net"]
        # NA: buf_a.−IN → Rg top ; NB: Rg bottom → buf_b.−IN (both straight vertical)
        wires.append(WireSeg(a=a_inn, b=rg_top, net=na))
        wires.append(WireSeg(a=rg_bot, b=b_inn, net=nb))
        handled.add(na)
        handled.add(nb)

        # V± supply rail: drive the shared V+/V− with ONE PWR_FLAG each on buf_a's
        # supply pins (opamp_difference leaves V± to the rail router, which strands
        # the buffers once we re-place them — ERC power_pin_not_driven). The rail
        # router labels every supply pin by name, so one flag per rail drives all.
        from .opamp_difference import _supply_pads
        net_of, _n, _nr, _pc = _index(ctx.circuit)
        sup = _supply_pads(cat, _lib_id(pa))
        pa0 = dataclasses.replace(pa, at_mm=(ax, ay), rotation_deg=0.0, mirror=None)
        for role in ("vpos", "vneg"):
            pad = sup.get(role)
            vnet = net_of.get((buf_a, str(pad))) if pad else None
            if not pad or not vnet:
                continue
            try:
                tip = pin_world_position(pa0, str(pad), cat)
                ow = pin_outward_unit(pa0, str(pad), cat)
            except Exception:
                continue
            try:
                cat.ensure("power:PWR_FLAG")
            except Exception:
                pass
            psyms.append(PowerSym(at=(tip[0], tip[1]), net=vnet, outward=ow,
                                  lib="power:PWR_FLAG"))

        # Difference stage: emitted by the shared opamp_difference layout, but with
        # its R1/R3 signal-input flags SUPPRESSED — the buffer outputs OA/OB already
        # drive those nets (flagging them → ERC pin_to_pin double-drive). Left
        # unclaimed so the router bridges OA/OB from the buffers to R1/R3.
        from .opamp_difference import detect_difference_matches, emit_difference_layout
        diff_ref = m["diff"]
        diff_m = next((mm for mm in detect_difference_matches(ctx)
                       if mm.member_refs[0] == diff_ref), None)
        if diff_m is not None:
            dl = emit_difference_layout(diff_m, ctx, flag_signal_inputs=False)
            placed.update(dl.placed_parts)
            wires.extend(dl.wires)
            psyms.extend(dl.power_symbols)
            labels.extend(dl.labels)
            mirror.update(dl.placed_mirror)
            handled |= set(dl.handled_nets)

        return LocalLayout(
            placed_parts=placed, wires=wires, labels=labels, power_symbols=psyms,
            placed_mirror=mirror, handled_nets=frozenset(handled),
        )

    # -- one input buffer: gate + feedback R + +IN flag; returns the −IN world xy --
    def _buffer(self, ctx, ref, meta, rf_ref, center, mir, *, side,
                placed, wires, psyms, labels, handled) -> tuple[float, float]:
        cat = ctx.catalog
        part = dataclasses.replace(ctx.part_at[ref], at_mm=center,
                                   rotation_deg=0.0, mirror=mir)
        placed[ref] = (center, 0.0)

        def pw(p, pad):
            try:
                return pin_world_position(p, str(pad), cat)
            except Exception:
                return None

        inn = pw(part, meta["inn_pad"])
        inp = pw(part, meta["inp_pad"])
        out = pw(part, meta["out_pad"])
        if inn is None or inp is None or out is None:
            return center
        out_net, inn_net = meta["out_net"], meta["inn_net"]

        # feedback bar sits _FB_OFF beyond the gate body on the OUTWARD side (side<0
        # = above the top buffer, side>0 = below the bottom buffer).
        y_fb = _snap(center[1] + side * (5.08 + _FB_OFF))
        rf = ctx.part_at[rf_ref]
        # Rf horizontal: node pad (−IN side) LEFT, far pad (OUT side) RIGHT.
        rf_node = self._rf_node_pad(ctx, rf_ref, inn_net)
        rf_far = self._other_pad(ctx, rf_ref, rf_node)
        rf_rot, node_xy = self._orient_pad(rf, (center[0], y_fb), rf_node,
                                           (center[0] - _R_HALF, y_fb), cat)
        placed[rf_ref] = ((center[0], y_fb), rf_rot)
        far_xy = self._pin_at(rf, (center[0], y_fb), rf_rot, rf_far, cat)

        # OUT → up/down to the feedback row → across to Rf.far  (net OA/OB). The OUT
        # node is left UNCLAIMED so the router bridges OA/OB to the difference stage's
        # R1/R3 (which are no longer flagged, so nothing pierces).
        wires.append(WireSeg(a=out, b=(out[0], y_fb), net=out_net))
        wires.append(WireSeg(a=(out[0], y_fb), b=far_xy, net=out_net))
        # Rf.node → far-left leg → back into −IN  (net NA/NB, claimed)
        leg_x = _snap(center[0] - _LEG_X)
        wires.append(WireSeg(a=node_xy, b=(leg_x, y_fb), net=inn_net))
        wires.append(WireSeg(a=(leg_x, y_fb), b=(leg_x, inn[1]), net=inn_net))
        wires.append(WireSeg(a=(leg_x, inn[1]), b=inn, net=inn_net))

        # +IN signal (INA/INB): the external INPUT port. A named net LABEL (not a
        # PWR_FLAG) — it names the boundary net and reads as a port; the expected
        # isolated_pin_label warning is the accepted external-interface signal. A
        # PWR_FLAG here names nothing (the net loses its identity → ERC
        # pin_not_connected) and its glyph gets pierced. Claimed so Layer 1 doesn't
        # re-label it onto the gate's "+" pin text.
        try:
            ow = pin_outward_unit(part, str(meta["inp_pad"]), cat)
        except Exception:
            ow = (-1.0, 0.0)
        inp_net = meta["inp_net"]
        if inp_net:
            # +IN is the external INPUT port INA/INB: a named LABEL on the pin (the
            # expected isolated_pin_label) + a PWR_FLAG driver so ERC sees it driven
            # (pin_not_driven). The flag sits AT the pin with NO hand-drawn stub —
            # exactly like opamp_difference's R1/R3 signal flags — and the power
            # placer stubs it outward cleanly (a hand stub gets dragged through the
            # relocated glyph body: wire_through_own_power_body).
            labels.append(LabelGlyph(at=inp, net=inp_net, is_port=True))
            try:
                cat.ensure("power:PWR_FLAG")
            except Exception:
                pass
            psyms.append(PowerSym(at=inp, net=inp_net, outward=ow,
                                  lib="power:PWR_FLAG"))
            handled.add(inp_net)
        return inn

    # -- helpers -------------------------------------------------------------
    def _rf_node_pad(self, ctx, rf_ref, inn_net) -> str:
        """The Rf pad on the −IN net."""
        for net in ctx.circuit.nets:
            if net.name == inn_net:
                for (r, p) in net.nodes:
                    if r == rf_ref:
                        return str(p)
        return "1"

    def _other_pad(self, ctx, rf_ref, pad) -> str:
        for net in ctx.circuit.nets:
            for (r, p) in net.nodes:
                if r == rf_ref and str(p) != str(pad):
                    return str(p)
        return "2"

    @staticmethod
    def _pin_at(part, center, rot, pad, cat) -> tuple[float, float]:
        trial = dataclasses.replace(part, at_mm=center, rotation_deg=rot)
        try:
            pw = pin_world_position(trial, str(pad), cat)
            return (pw[0], pw[1])
        except Exception:
            return center

    @staticmethod
    def _orient_pad(part, center, pad, target, cat):
        """Place ``part`` at ``center`` with whichever rotation in (0,90,180,270)
        puts the SPECIFIC ``pad`` nearest ``target``. Returns (rotation,
        pad_world) — intent carried by orientation, not pad number."""
        best = None
        for rot in (0.0, 90.0, 180.0, 270.0):
            trial = dataclasses.replace(part, at_mm=center, rotation_deg=rot)
            try:
                pw = pin_world_position(trial, str(pad), cat)
            except Exception:
                continue
            d = (pw[0] - target[0]) ** 2 + (pw[1] - target[1]) ** 2
            if best is None or d < best[0]:
                best = (d, rot, (pw[0], pw[1]))
        if best is None:
            return 0.0, center
        return best[1], best[2]


_instrumentation_amp: Primitive = register(InstrumentationAmpPrimitive())
