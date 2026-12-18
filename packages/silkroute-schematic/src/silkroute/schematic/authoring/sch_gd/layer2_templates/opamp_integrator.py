"""opamp_integrator motif — recognize-then-draw (motif-library sprint).

Op-amp integrator (research note
``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 7). An op-amp
gate whose INVERTING input is the virtual-ground node of an input resistor +
feedback CAPACITOR network: ``Rin`` carries a signal into ``−IN`` and a feedback
capacitor ``Cf`` feeds the OUTPUT back to that same ``−IN`` node, while ``+IN`` is
tied to a ground reference. Output ``Vout = −1/(Rin·Cf)·∫Vin``. A practical
("leaky") integrator adds a parallel DC-stabilizing resistor ``Rf`` across ``Cf``
(also OUT↔−IN) — this motif handles BOTH the pure ``{Cf}`` and leaky ``{Cf, Rf}``
feedback slots.

The discriminator vs ``opamp_inverting`` is the feedback element TYPE: the
inverting amp's feedback slot is a single resistor; the integrator's is a
CAPACITOR (optionally ∥ a resistor). The recognizers are complementary —
``opamp_inverting`` requires the −IN node to be EXACTLY two resistors, so it never
fires on an integrator (the Cf is not a resistor, and the leaky case has three
members); and this motif requires a feedback Cf, so it never fires on a plain
inverting amp.

Idiomatic drawing (matches ``opamp_inverting`` exactly): NO vertical mirror —
KiCad draws +IN-up / −IN-down, so −IN is the LOWER input and the feedback is
routed as a ``⊔`` of WIRES UNDER the body (the legs riding the far OUT/−IN
columns, the cross-run well below the V− bypass cap the decoupler re-snaps). The
feedback ``Cf`` (and optional parallel ``Rf``) sits on that run, OUT-side pad
toward OUT. ``Rin`` flows left→right into the −IN row; its far (signal) net is
left as an external label with a PWR_FLAG. The OUT and −IN (``NINV``) nets are
OWNED via ``handled_nets`` so Layer 1 never label-routes them (the W1 fix).

CRITICAL — supply handling is RAIL-AWARE. V± are resolved by role; the V− pin's
NET then decides the PWR_FLAG:
  * DUAL-RAIL — V− on a dedicated negative-rail net (non-ground): drop a PWR_FLAG
    on V− (its bypass cap is the decoupler's job).
  * SINGLE-RAIL — V− tied to a GROUND net: place NO PWR_FLAG on V−; the GND
    connection is a normal power-symbol route. Only V+ gets the PWR_FLAG.
Detect fires for BOTH (it never gates on a V− decap existing).

GND and the V± rails are NEVER claimed (left to the power-symbol router); only the
internal feedback nets are this motif's to wire. Pin ROLES are resolved from the
catalog's ``pin_name``/``pin_type`` — NEVER from pad numbers (they differ per
package). A ``Device:C`` is symmetric (pins 1/2): its OUT-vs-−IN pad roles are
resolved by net membership, exactly like ``opamp_inverting`` orients ``Rf``.
"""
from __future__ import annotations

from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from .opamp_buffer import _gate_roles, _supply_pads
from .opamp_inverting import (
    _far_net,
    _is_ground,
    _is_resistor,
    _mfb_second_feedback,
    _pad_on_net,
)
from .primitive import Match, Primitive, TemplateContext, register

_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})

# Feedback-run geometry tunables (swept during dev; baked to the values that keep
# the V− bypass cap's decoupler snap clear of the under-body feedback run).
_FB_DEPTH = 33.02     # mm below the body bottom for the feedback cross-run
_FB_XSHIFT = 0.0      # mm to shift the feedback element off the OUT/−IN midpoint


def _is_capacitor(part) -> bool:
    lib = _lib_id(part) or ""
    return lib in _C_SYMS or lib.endswith(":C") or lib.endswith(":C_Small")


class OpampIntegratorPrimitive:
    """Integrator: Rin→−IN virtual ground, feedback Cf (∥ Rf) OUT→−IN drawn below."""

    name = "opamp_integrator"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        for net in nets:
            nm = net.name
            nodes_of[nm] = [(r, str(p)) for (r, p) in net.nodes]
            for (r, p) in net.nodes:
                net_of[(r, str(p))] = nm

        out: list[Match] = []
        for ref, part in ctx.part_at.items():
            lib_id = _lib_id(part)
            unit = int(getattr(part, "unit", 1) or 1)
            roles = _gate_roles(ctx.catalog, lib_id, unit)
            if not all(k in roles for k in ("in-", "in+", "out")):
                continue   # not an op-amp gate
            out_pad, inn_pad, inp_pad = roles["out"], roles["in-"], roles["in+"]
            out_net = net_of.get((ref, out_pad))
            inn_net = net_of.get((ref, inn_pad))
            inp_net = net_of.get((ref, inp_pad))
            if out_net is None or inn_net is None or inp_net is None:
                continue
            # OUT and −IN must be DISTINCT nets (a feedback element sits between).
            if out_net == inn_net:
                continue
            # +IN must be at a GROUND reference — same load-bearing guard vs the
            # non-inverting amp that opamp_inverting uses.
            if not _is_ground(inp_net):
                continue
            # The −IN virtual-ground node carries the feedback Cf (and optional ∥ Rf)
            # plus exactly one input Rin — and NOTHING else. Pure integrator => 2
            # members {Cf, Rin}; leaky integrator => 3 members {Cf, Rf, Rin}.
            non_u = [(r, p) for (r, p) in nodes_of.get(inn_net, []) if r != ref]
            if len(non_u) not in (2, 3):
                continue
            cf_ref = cf_out_pad = cf_inn_pad = None
            rf_ref = rf_out_pad = rf_inn_pad = None
            rin_ref = rin_inn_pad = rin_in_pad = in_net = None
            ok = True
            for (r, p) in non_u:
                rp = ctx.part_at.get(r)
                if rp is None:
                    ok = False
                    break
                far = _far_net(r, inn_net, nodes_of)
                if _is_capacitor(rp) and far == out_net:
                    if cf_ref is not None:   # two feedback caps — not this motif
                        ok = False
                        break
                    cf_ref, cf_inn_pad = r, p
                    cf_out_pad = _pad_on_net(r, out_net, nodes_of)
                elif _is_resistor(rp) and far == out_net:
                    if rf_ref is not None:   # two parallel feedback R — bail
                        ok = False
                        break
                    rf_ref, rf_inn_pad = r, p
                    rf_out_pad = _pad_on_net(r, out_net, nodes_of)
                elif _is_resistor(rp) and far is not None \
                        and far not in (out_net, inn_net, inp_net) \
                        and not _is_ground(far):
                    if rin_ref is not None:   # two input R — a summing topology
                        ok = False
                        break
                    rin_ref, rin_inn_pad = r, p
                    rin_in_pad = _pad_on_net(r, far, nodes_of)
                    in_net = far
                else:
                    ok = False
                    break
            # The integrator signature: a feedback CAPACITOR (THE discriminator vs
            # opamp_inverting) plus exactly one input resistor. Rf is optional.
            if not ok or cf_ref is None or rin_ref is None:
                continue
            # #198: an MFB low-pass shows {Rin, Cf} at −IN too; its tell is a
            # second feedback element from Rin's far node to OUT. Not an integrator.
            if _mfb_second_feedback(in_net, rin_ref, out_net, nodes_of):
                continue
            supply = _supply_pads(ctx.catalog, lib_id)
            vneg_pad = supply.get("vneg")
            vneg_net = net_of.get((ref, vneg_pad)) if vneg_pad else None
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=tuple(x for x in (ref, rin_ref, cf_ref, rf_ref) if x),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inn_net": inn_net, "inp_net": inp_net,
                    "cf_ref": cf_ref, "cf_out_pad": cf_out_pad, "cf_inn_pad": cf_inn_pad,
                    "rf_ref": rf_ref, "rf_out_pad": rf_out_pad, "rf_inn_pad": rf_inn_pad,
                    "rin_ref": rin_ref, "rin_inn_pad": rin_inn_pad,
                    "rin_in_pad": rin_in_pad, "in_net": in_net,
                    "vpos_pad": supply.get("vpos"), "vneg_pad": vneg_pad,
                    "vpos_net": net_of.get((ref, supply.get("vpos", "")), None),
                    "vneg_net": vneg_net,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        ref = match.member_refs[0]
        part = ctx.part_at.get(ref)
        if part is None:
            return LocalLayout()
        m = match.meta
        catalog = ctx.catalog
        lib_id = _lib_id(part)

        # NO vertical mirror — same rationale as opamp_inverting: KiCad draws
        # +IN-up / −IN-down, so the feedback ⊔ rides UNDER the body, keeping the V−
        # bypass cap (which the shared decoupler always re-snaps) in its clean
        # downward snap clear of the feedback wires.
        def pw(p: str) -> Optional[tuple[float, float]]:
            try:
                return pin_world_position(part, p, catalog)
            except Exception:
                return None

        out_xy = pw(m["out_pad"])
        inn_xy = pw(m["inn_pad"])
        if out_xy is None or inn_xy is None:
            return LocalLayout()
        try:
            bx0, by0, bx1, by1 = body_world_bbox(part, lib_id, catalog)
        except Exception:
            gx, gy = part.at_mm
            bx0, by0, bx1, by1 = gx - 5.08, gy - 5.08, gx + 5.08, gy + 5.08

        ox, oy = out_xy
        ix, iy = inn_xy

        placed: dict[str, tuple[tuple[float, float], float]] = {
            ref: (part.at_mm, part.rotation_deg)
        }
        wires: list[WireSeg] = []

        # --- Feedback Cf (∥ optional Rf), drawn as a ⊔ UNDER the body ----------
        # The ⊔ rides a horizontal run well below the body bottom (clear of the V−
        # bypass cap on the downward V− stub). The legs ride EXACTLY on the OUT/−IN
        # pin x (the gate sits off the 1.27 grid; snapping x would tilt the legs into
        # diagonals → crossings).
        bot_y = by1 + _FB_DEPTH                    # below the body bottom
        right_x = ox                              # vertical below OUT (exact)
        left_x = ix                               # vertical below −IN (exact)
        fb_x = (left_x + right_x) / 2.0 + _FB_XSHIFT  # feedback element on the run
        has_rf = bool(m.get("rf_ref"))
        rf_y = bot_y + 7.62                        # parallel Rf one row deeper

        # Vertical Device:C/R at rot 0 is pin1-top/pin2-bottom; rot 90 → pin1 LEFT /
        # pin2 RIGHT, rot 270 → pin1 RIGHT / pin2 LEFT. Orient so the OUT-side pad is
        # on the RIGHT (toward OUT), the −IN pad on the LEFT — neither leg crosses.
        cf_rot = 90.0 if m["cf_out_pad"] == "2" else 270.0
        placed[m["cf_ref"]] = ((fb_x, bot_y), cf_rot)
        cf_out_x = fb_x + 3.81                     # OUT-side pad world x (right)
        cf_inn_x = fb_x - 3.81                     # −IN-side pad world x (left)

        # OUT-side leg: OUT pin down the right column to the run(s).
        leg_bot = rf_y if has_rf else bot_y
        wires.append(WireSeg(a=(ox, oy), b=(right_x, bot_y), net=m["out_net"]))
        if has_rf:
            wires.append(WireSeg(a=(right_x, bot_y), b=(right_x, rf_y), net=m["out_net"]))
        wires.append(WireSeg(a=(right_x, bot_y), b=(cf_out_x, bot_y), net=m["out_net"]))
        # NINV (−IN) side: Cf's −IN pad across to the left column, up to −IN.
        wires.append(WireSeg(a=(cf_inn_x, bot_y), b=(left_x, bot_y), net=m["inn_net"]))
        wires.append(WireSeg(a=(left_x, bot_y), b=(ix, iy), net=m["inn_net"]))
        if has_rf:
            wires.append(WireSeg(a=(left_x, bot_y), b=(left_x, rf_y), net=m["inn_net"]))
            rf_rot = 90.0 if m["rf_out_pad"] == "2" else 270.0
            placed[m["rf_ref"]] = ((fb_x, rf_y), rf_rot)
            rf_out_x = fb_x + 3.81
            rf_inn_x = fb_x - 3.81
            wires.append(WireSeg(a=(right_x, rf_y), b=(rf_out_x, rf_y), net=m["out_net"]))
            wires.append(WireSeg(a=(rf_inn_x, rf_y), b=(left_x, rf_y), net=m["inn_net"]))

        # --- Input Rin, inline into the −IN row from the LEFT ------------------
        # Rin sits on the −IN row (exactly at −IN's y so its stub is horizontal),
        # −IN-side pad on the RIGHT (toward −IN), signal pad on the LEFT. The Rin stub
        # joins −IN from the left while the feedback leg climbs in from below — they
        # meet AT the −IN pin (a junction, not an overlap).
        rin_y = iy
        rin_x = ix - 11.43                         # 3 grid clear left of −IN
        rin_rot = 270.0 if m["rin_inn_pad"] == "1" else 90.0
        placed[m["rin_ref"]] = ((rin_x, rin_y), rin_rot)
        rin_in_x = rin_x - 3.81                    # signal pad world x (left)
        rin_inn_x = rin_x + 3.81                   # −IN-side pad world x (right)
        wires.append(WireSeg(a=(rin_inn_x, rin_y), b=(ix, iy), net=m["inn_net"]))

        # --- PWR_FLAGs: V± supply pins + the external signal input ------------
        # RAIL-AWARE: V+ always flagged. V− flagged ONLY when it is a dedicated
        # negative rail (dual-rail). If V− is tied to a GROUND net (single-rail
        # supply), leave it to the power-symbol router — no PWR_FLAG on a GND pin.
        try:
            catalog.ensure("power:PWR_FLAG")
        except Exception:
            pass
        power_symbols: list[PowerSym] = []
        for pad_key, net_key in (("vpos_pad", "vpos_net"), ("vneg_pad", "vneg_net")):
            pad = m.get(pad_key)
            net = m.get(net_key)
            if not pad or not net:
                continue
            if net_key == "vneg_net" and _is_ground(net):
                continue   # single-rail: V− is GND, leave to the power router
            tip = pw(pad)
            if tip is None:
                continue
            try:
                ow = pin_outward_unit(part, pad, catalog)
            except Exception:
                ow = (0.0, 1.0)
            power_symbols.append(PowerSym(at=tip, net=net, outward=ow,
                                          lib="power:PWR_FLAG"))
        # V_IN signal input flag, at Rin's signal pad tip (no on-sheet driver).
        if m.get("in_net"):
            power_symbols.append(PowerSym(at=(rin_in_x, rin_y), net=m["in_net"],
                                          outward=(-1.0, 0.0), lib="power:PWR_FLAG"))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset({m["out_net"], m["inn_net"]}),
        )


_opamp_integrator: Primitive = register(OpampIntegratorPrimitive())
