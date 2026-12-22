"""opamp_difference motif — recognize-then-draw (motif-library sprint).

Difference / differential amplifier — the classic 4-resistor diff amp (research
note ``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 5). One
op-amp gate with TWO loaded inputs: the inverting node carries ``{R1(→IN−),
Rf(→OUT)}`` and the non-inverting node carries ``{R3(→IN+), R4(→ref/GND)}``. The
+IN R-divider (R3/R4) is the discriminator — it separates a difference amp from
the inverting amp (which grounds +IN directly, no R3/R4) and from the
non-inverting amp (which drives +IN straight from the signal, no input R on +IN).

Idiomatic drawing (research §2.5): the gate is mirrored vertically so −IN sits on
TOP; the two input resistors enter from the LEFT on the −IN / +IN rows; Rf is the
over-the-top feedback (OUT → −IN, a drawn ⊓ above the body); R4 drops from +IN
down to a GND glyph. The internal signal nodes (−IN/+IN) and the feedback net OUT
are WIRED (not labelled) and owned via ``handled_nets`` so Layer 1 never
label-routes them (the repo's W1 wire-vs-label fix). GND and the V± rails are
LEFT to the power-symbol router (never claimed); the motif only drops PWR_FLAGs so
ERC's ``power_pin_not_driven`` / ``pin_not_driven`` are satisfied.

Pin ROLES are resolved from the catalog's ``pin_name``/``pin_type`` — NEVER
hardcoded pad numbers (they differ per package). Reuses the role-resolver pattern
from ``opamp_buffer.py`` (the worked Rank-1 example).
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 1.27
_GND_NAMES = {"GND", "GNDA", "AGND", "DGND", "GNDD", "GNDPWR", "0"}


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


def _is_gnd(net: Optional[str]) -> bool:
    if not net:
        return False
    n = net.strip().upper()
    return n in _GND_NAMES or n.startswith("GND")


def _opamp_role(catalog, lib_id: str, pad: str) -> Optional[str]:
    """Resolve a pin's op-amp role from name+type — ``in-``/``in+``/``out``/
    ``vpos``/``vneg``/``nc`` or ``None``. Uniform across every stock op-amp
    package (the pin NUMBERS differ, the names/types don't)."""
    try:
        name = (catalog.pin_name(lib_id, pad) or "").strip()
        typ = catalog.pin_type(lib_id, pad)
    except Exception:
        return None
    if typ == "no_connect":
        return "nc"
    if typ == "output":
        return "out"
    if typ == "power_in":
        return "vpos" if "+" in name else "vneg"
    if typ == "input":
        if name == "-":
            return "in-"
        if name == "+":
            return "in+"
    return None


def _gate_roles(catalog, lib_id: str, unit: int) -> dict[str, str]:
    """``{role: pad}`` for the op-amp gate UNIT (the in-/in+/out triplet)."""
    roles: dict[str, str] = {}
    try:
        pads = catalog.pin_numbers(lib_id, unit)
    except Exception:
        return roles
    for pad in pads:
        r = _opamp_role(catalog, lib_id, pad)
        if r in ("in-", "in+", "out") and r not in roles:
            roles[r] = pad
    return roles


def _supply_pads(catalog, lib_id: str) -> dict[str, str]:
    """``{vpos: pad, vneg: pad}`` across ALL units (the shared supply)."""
    out: dict[str, str] = {}
    try:
        pads = catalog.pin_numbers(lib_id)
    except Exception:
        return out
    for pad in pads:
        r = _opamp_role(catalog, lib_id, pad)
        if r in ("vpos", "vneg") and r not in out:
            out[r] = pad
    return out


def _is_two_pin_passive(ctx: TemplateContext, ref: str, part_pads: dict[str, dict[str, str]]) -> bool:
    """A 2-pin ``Device:R`` (the diff amp's four resistors)."""
    sym = ctx.symbol_of(ref) if ctx.symbol_of else None
    if not sym or not str(sym).startswith("Device:R"):
        return False
    return len(part_pads.get(ref, {})) == 2


def _other_pad(part_pads: dict[str, str], pad: str) -> Optional[str]:
    for p in part_pads:
        if p != pad:
            return p
    return None


class OpampDifferencePrimitive:
    """4-resistor difference amp: R1/Rf on −IN, R3/R4 divider on +IN."""

    name = "opamp_difference"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        # If a difference stage is the output half of an instrumentation amp, its
        # R1/R3 far pins are DRIVEN by the two input buffers — flagging them (as the
        # standalone amp does for external inputs) would double-drive OA/OB (ERC
        # pin_to_pin). The InstrumentationAmpPrimitive owns that composite, so skip
        # that gate here (lazy import breaks the module cycle).
        skip = None
        try:
            from .instrumentation_amp import detect_instrumentation_amp
            _iam = detect_instrumentation_amp(ctx.part_at, ctx.circuit, ctx.catalog)
            skip = _iam.diff if _iam else None
        except Exception:
            skip = None
        return [m for m in detect_difference_matches(ctx)
                if m.member_refs[0] != skip]

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        return emit_difference_layout(match, ctx, flag_signal_inputs=True)


def detect_difference_matches(ctx: TemplateContext) -> list[Match]:
        nets = list(getattr(ctx.circuit, "nets", []) or [])
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        part_pads: dict[str, dict[str, str]] = {}   # ref -> {pad: net}
        for net in nets:
            nm = net.name
            nodes_of[nm] = [(r, str(p)) for (r, p) in net.nodes]
            for (r, p) in net.nodes:
                net_of[(r, str(p))] = nm
                part_pads.setdefault(r, {})[str(p)] = nm

        out: list[Match] = []
        for ref, part in ctx.part_at.items():
            lib_id = _lib_id(part)
            unit = int(getattr(part, "unit", 1) or 1)
            roles = _gate_roles(ctx.catalog, lib_id, unit)
            if not all(k in roles for k in ("in-", "in+", "out")):
                continue
            out_pad, inn_pad, inp_pad = roles["out"], roles["in-"], roles["in+"]
            out_net = net_of.get((ref, out_pad))
            inn_net = net_of.get((ref, inn_pad))
            inp_net = net_of.get((ref, inp_pad))
            if out_net is None or inn_net is None or inp_net is None:
                continue
            if out_net == inn_net:
                continue   # a buffer/short, not a difference amp

            # --- inverting node: exactly {gate.−IN, Rf(→OUT), R1(→signal)} ---
            inn_members = [(r, p) for (r, p) in nodes_of.get(inn_net, []) if r != ref]
            if len(inn_members) != 2:
                continue
            rf = rin = None
            for (r, p) in inn_members:
                if not _is_two_pin_passive(ctx, r, part_pads):
                    break
                opad = _other_pad(part_pads.get(r, {}), p)
                onet = part_pads.get(r, {}).get(opad) if opad else None
                if onet == out_net:
                    rf = (r, p, opad, onet)
                else:
                    rin = (r, p, opad, onet)
            if rf is None or rin is None:
                continue
            # R1's far side must be a real signal (not GND) — guards against a
            # non-inverting amp whose −IN second resistor (Rg) drops to GND.
            if _is_gnd(rin[3]):
                continue

            # --- non-inverting node: exactly {gate.+IN, R3(→signal), R4(→ref/GND)} ---
            inp_members = [(r, p) for (r, p) in nodes_of.get(inp_net, []) if r != ref]
            if len(inp_members) != 2:
                continue
            ps = []
            ok = True
            for (r, p) in inp_members:
                if not _is_two_pin_passive(ctx, r, part_pads):
                    ok = False
                    break
                opad = _other_pad(part_pads.get(r, {}), p)
                onet = part_pads.get(r, {}).get(opad) if opad else None
                ps.append((r, p, opad, onet))
            if not ok or len(ps) != 2:
                continue
            # #232: a +IN leg returning to the gate's own OUT is positive feedback
            # (a Howland current pump), not a difference amp. The pose would wire
            # that leg as a reference or input and leave the claimed OUT net open
            # at its far pad.
            if any(x[3] == out_net for x in ps):
                continue
            # one leg is the reference (→GND or a low-degree ref net), the other
            # the +IN signal series-R. Prefer GND for the reference leg.
            gnd_legs = [x for x in ps if _is_gnd(x[3])]
            if gnd_legs:
                r4 = gnd_legs[0]
                r3 = next(x for x in ps if x is not r4)
            else:
                # no GND on either leg → pick the lower-degree net as the reference
                def _deg(net):
                    return len(nodes_of.get(net, [])) if net else 0
                ps_sorted = sorted(ps, key=lambda x: _deg(x[3]))
                r4, r3 = ps_sorted[0], ps_sorted[1]
            # +IN signal leg must not be GND (a real differential second input).
            if _is_gnd(r3[3]):
                continue

            supply = _supply_pads(ctx.catalog, lib_id)
            vpos_net = net_of.get((ref, supply.get("vpos", "")), None)
            vneg_net = net_of.get((ref, supply.get("vneg", "")), None)

            def _cap_on(netname):
                """A Device:C bypassing ``netname`` → (cap_ref, rail_pad, gnd_pad)."""
                for (r, p) in nodes_of.get(netname, []):
                    if r == ref:
                        continue
                    sym = ctx.symbol_of(r) if ctx.symbol_of else None
                    if not sym or not str(sym).startswith("Device:C"):
                        continue
                    opad = _other_pad(part_pads.get(r, {}), p)
                    onet = part_pads.get(r, {}).get(opad) if opad else None
                    if _is_gnd(onet):
                        return (r, p, opad)
                return None

            out.append(Match(
                primitive_name="opamp_difference",
                anchor=PinRef(ref, out_pad),
                member_refs=(ref, rin[0], rf[0], r3[0], r4[0]),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inn_net": inn_net, "inp_net": inp_net,
                    # each: (ref, node_pad, far_pad, far_net)
                    "rin": rin, "rf": rf, "r3": r3, "r4": r4,
                    "vpos_pad": supply.get("vpos"), "vneg_pad": supply.get("vneg"),
                    "vpos_net": vpos_net, "vneg_net": vneg_net,
                    "cvp": _cap_on(vpos_net) if vpos_net else None,
                    "cvn": _cap_on(vneg_net) if vneg_net else None,
                },
            ))
        return out


def emit_difference_layout(match: Match, ctx: TemplateContext, *,
                           flag_signal_inputs: bool = True) -> LocalLayout:
    """Place a 4-resistor difference stage (R1/Rf on −IN, R3/R4 on +IN) around its
    gate and wire the internal −IN/+IN/OUT nodes. ``flag_signal_inputs`` drops a
    PWR_FLAG on R1/R3's far (signal) pads — True for the standalone amp (external
    inputs), False when an upstream stage already DRIVES those nets (the
    instrumentation-amp buffers → OA/OB, else ERC pin_to_pin double-drive)."""
    ref = match.member_refs[0]
    part = ctx.part_at.get(ref)
    if part is None:
        return LocalLayout()
    m = match.meta
    catalog = ctx.catalog
    lib_id = _lib_id(part)
    if True:

        # Mirror the gate vertically so −IN is on TOP (feedback arcs over the body)
        # and the +IN divider hangs below. The pipeline applies this mirror to
        # ctx.part_at immediately, so the decoupler snaps the V± bypass caps to the
        # mirrored supply pins.
        mpart = dataclasses.replace(part, mirror="x")

        def pw(p, pad: str) -> Optional[tuple[float, float]]:
            try:
                return pin_world_position(p, pad, catalog)
            except Exception:
                return None

        out_xy = pw(mpart, m["out_pad"])
        inn_xy = pw(mpart, m["inn_pad"])
        inp_xy = pw(mpart, m["inp_pad"])
        if out_xy is None or inn_xy is None or inp_xy is None:
            return LocalLayout()
        try:
            bx0, by0, bx1, by1 = body_world_bbox(mpart, lib_id, catalog)
        except Exception:
            ax, ay = part.at_mm
            bx0, by0, bx1, by1 = ax - 5.08, ay - 5.08, ax + 5.08, ay + 5.08

        placed: dict[str, tuple[tuple[float, float], float]] = {
            ref: (part.at_mm, part.rotation_deg),
        }
        wires: list[WireSeg] = []
        power_symbols: list[PowerSym] = []

        def place_horiz(rref: str, node_pad: str, cx: float, cy: float):
            """Place a Device:R horizontal with ``node_pad`` toward the gate
            (right). Returns ``{pad: world}``."""
            best = None
            for rot in (90.0, 270.0):
                rp = dataclasses.replace(ctx.part_at[rref], at_mm=(cx, cy),
                                         rotation_deg=rot, mirror=None)
                np_xy = pw(rp, node_pad)
                op = _node_other(rref, node_pad)
                op_xy = pw(rp, op) if op else None
                if np_xy is None or op_xy is None:
                    continue
                if np_xy[0] >= op_xy[0]:   # node pad on the right (gate side)
                    best = (rot, rp)
                    break
                best = best or (rot, rp)
            rot, rp = best
            placed[rref] = ((cx, cy), rot)
            return {p: pw(rp, p) for p in ctx_part_pads(rref)}

        def place_vert(rref: str, node_pad: str, cx: float, cy: float):
            """Place a Device:R vertical with ``node_pad`` on TOP (toward +IN)."""
            best = None
            for rot in (0.0, 180.0):
                rp = dataclasses.replace(ctx.part_at[rref], at_mm=(cx, cy),
                                         rotation_deg=rot, mirror=None)
                np_xy = pw(rp, node_pad)
                op = _node_other(rref, node_pad)
                op_xy = pw(rp, op) if op else None
                if np_xy is None or op_xy is None:
                    continue
                if np_xy[1] <= op_xy[1]:   # node pad on top (smaller y)
                    best = (rot, rp)
                    break
                best = best or (rot, rp)
            rot, rp = best
            placed[rref] = ((cx, cy), rot)
            return {p: pw(rp, p) for p in ctx_part_pads(rref)}

        # build a per-ref pad list from the match legs (we stored node/far pads)
        leg_pads: dict[str, tuple[str, str]] = {}
        for key in ("rin", "rf", "r3", "r4"):
            rref, node_pad, far_pad, _far = m[key]
            leg_pads[rref] = (node_pad, far_pad)

        def ctx_part_pads(rref: str):
            return leg_pads[rref]

        def _node_other(rref: str, node_pad: str):
            a, b = leg_pads[rref]
            return b if node_pad == a else a

        # ---- input resistors entering from the LEFT ---------------------------
        cx_in = _snap(inn_xy[0] - 12.70)
        r1ref, r1_node, r1_far = (m["rin"][0], m["rin"][1], m["rin"][2])
        r3ref, r3_node, r3_far = (m["r3"][0], m["r3"][1], m["r3"][2])
        r1p = place_horiz(r1ref, r1_node, cx_in, inn_xy[1])
        r3p = place_horiz(r3ref, r3_node, cx_in, inp_xy[1])
        # R1.node → −IN  (straight, same row)
        wires.append(WireSeg(a=r1p[r1_node], b=inn_xy, net=m["inn_net"]))
        # R3.node → +IN  (straight, same row)
        wires.append(WireSeg(a=r3p[r3_node], b=inp_xy, net=m["inp_net"]))

        # ---- feedback Rf over the top of the (mirrored) body ------------------
        # The mirror flips V− to the TOP, so the decoupler stubs the Cvn bypass cap
        # straight UP from the V− pin (≈ body-top − 8 mm). Route the feedback ⊓
        # WELL ABOVE that cap zone so the Rf body and the OUT traverse clear it.
        rfref, rf_node, rf_far = (m["rf"][0], m["rf"][1], m["rf"][2])
        y_fb = _snap(by0 - 16.51)
        cx_fb = _snap((bx0 + bx1) / 2.0)
        rfp = place_horiz(rfref, rf_far, cx_fb, y_fb)   # OUT pad toward the right
        rf_node_xy = rfp[rf_node]
        rf_far_xy = rfp[rf_far]
        # OUT pin → up → Rf.OUT pad
        wires.append(WireSeg(a=out_xy, b=(out_xy[0], y_fb), net=m["out_net"]))
        wires.append(WireSeg(a=(out_xy[0], y_fb), b=rf_far_xy, net=m["out_net"]))
        # Rf.−IN pad → left → down into −IN tip (clear of the body, x < body left)
        wires.append(WireSeg(a=rf_node_xy, b=(inn_xy[0], y_fb), net=m["inn_net"]))
        wires.append(WireSeg(a=(inn_xy[0], y_fb), b=inn_xy, net=m["inn_net"]))

        # ---- +IN reference resistor R4 dropping to GND ------------------------
        # The mirror puts V+ on the BOTTOM, so the decoupler stubs Cvp straight DOWN
        # from the V+ pin (center column). Offset R4 well to the LEFT (under +IN) so
        # its GND pad lands >18 mm from Cvp's GND pad — keeping the two GND pads in
        # SEPARATE rail-router groups (``_RAIL_MERGE_MM``) so each gets its own
        # per-pin GND glyph instead of a bus that would cross the V+ stub.
        r4ref, r4_node, r4_far = (m["r4"][0], m["r4"][1], m["r4"][2])
        cx_r4 = _snap(inp_xy[0] - 10.16)
        cy_r4 = _snap(inp_xy[1] + 11.43)
        r4p = place_vert(r4ref, r4_node, cx_r4, cy_r4)
        r4_node_xy = r4p[r4_node]
        # +IN tip → left → down into R4.node (L, clear of the V+ cap column)
        wires.append(WireSeg(a=inp_xy, b=(cx_r4, inp_xy[1]), net=m["inp_net"]))
        wires.append(WireSeg(a=(cx_r4, inp_xy[1]), b=r4_node_xy, net=m["inp_net"]))
        # R4's far pad is GND — NOT claimed here: the power-symbol router drops the
        # GND glyph (per-pin, connect-by-name). R4 is pushed >18 mm from the V+
        # bypass cap Cvp's GND pad so the rail router keeps them as SEPARATE
        # singleton groups (no GND bus snaking across the V+ stub → no crossing).

        try:
            catalog.ensure("power:PWR_FLAG")
        except Exception:
            pass
        handled = {m["inn_net"], m["inp_net"], m["out_net"]}

        # signal inputs (external interface — flagged so ERC sees them driven).
        # Suppressed when an upstream stage drives them (in-amp buffers → OA/OB).
        for leg_key, far_net in ((("rin", m["rin"][3]), ("r3", m["r3"][3]))
                                 if flag_signal_inputs else ()):
            rref, node_pad, far_pad, _ = m[leg_key]
            rot = placed[rref][1]
            cx, cy = placed[rref][0]
            rp = dataclasses.replace(ctx.part_at[rref], at_mm=(cx, cy),
                                     rotation_deg=rot, mirror=None)
            tip = pw(rp, far_pad)
            if tip is None or not far_net:
                continue
            try:
                ow = pin_outward_unit(rp, far_pad, catalog)
            except Exception:
                ow = (-1.0, 0.0)
            power_symbols.append(PowerSym(at=tip, net=far_net, outward=ow,
                                          lib="power:PWR_FLAG"))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            placed_mirror={ref: "x"},
            handled_nets=frozenset(handled),
        )


_opamp_difference: Primitive = register(OpampDifferencePrimitive())
