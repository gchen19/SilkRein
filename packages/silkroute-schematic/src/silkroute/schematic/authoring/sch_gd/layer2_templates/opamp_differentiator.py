"""opamp_differentiator motif — recognize-then-draw (motif-library sprint).

Op-amp differentiator (research note
``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 7) — the
**topological DUAL of the integrator**. An op-amp gate whose INVERTING input is
the virtual-ground node of a **series input CAPACITOR + feedback RESISTOR**
network: ``Cin`` carries a signal into ``−IN`` and a feedback resistor ``Rf``
feeds the OUTPUT back to that same ``−IN`` node, while ``+IN`` is tied to a
ground reference. Output ``Vout = −Rf·Cin·dVin/dt``. A *practical* differentiator
adds a small feedback capacitor ``Cf`` **IN PARALLEL** with ``Rf`` across the
*same* OUT↔−IN node pair (it rolls off the HF gain the ideal differentiator would
otherwise let run away) — this motif handles BOTH the pure ``{Rf}`` and practical
``{Rf, Cf}`` feedback slots.

THE discriminator vs ``opamp_integrator`` is the ELEMENT TYPES, swapped: the
integrator's −IN node is ``{Rin(series RESISTOR into −IN), Cf(feedback
CAPACITOR OUT↔−IN), [Rf]}`` — a series input *resistor* + a feedback *capacitor* —
while the differentiator's is ``{Cin(series CAPACITOR into −IN), Rf(feedback
RESISTOR OUT↔−IN), [Cf]}`` — a series input *capacitor* + a feedback *resistor*.
The recognizers are complementary:
  * ``opamp_integrator`` requires a feedback CAPACITOR and a series input
    RESISTOR; a differentiator's input is a cap (trips the integrator's
    "else → bail"), so the integrator never fires here.
  * ``transimpedance_amp`` requires a bare current-source (diode) input and
    NO series input element; the differentiator's series input cap trips the
    TIA's "else → bail" (and it has no diode), so the TIA never fires here.
  * this motif requires a series input CAPACITOR + a feedback RESISTOR, so it
    never fires on an integrator (input resistor → bail), a TIA (diode input →
    bail), or a plain inverting amp (input resistor → bail).

Idiomatic drawing (matches ``opamp_inverting`` / ``opamp_integrator`` /
``transimpedance_amp``): NO vertical mirror — KiCad draws +IN-up / −IN-down, so
the feedback rides a ``⊔`` of WIRES UNDER the body. The feedback geometry is the
TIA's ``Rf‖Cf`` **stacked parallel pair of rows**: ``Rf`` on the near row, ``Cf``
(when present) one row deeper, both spanning the SAME OUT/−IN vertical legs so
their glyphs and legs never overlap or cross. ``Cin`` flows left→right into the
−IN row (−IN-side pad toward −IN, signal pad on the left); its far (signal) net
is left as an external label with a PWR_FLAG. The OUT and −IN (``NINV``) nets are
OWNED via ``handled_nets`` so Layer 1 never label-routes them (the W1 fix).

Supply handling is RAIL-AWARE (identical to opamp_integrator / opamp_inverting):
V+ always gets a PWR_FLAG; V− gets one ONLY when it is a dedicated negative rail
(dual-rail). If V− is tied to a GROUND net (single-rail), leave it to the
power-symbol router. GND and the V± rails are NEVER claimed. Pin ROLES are
resolved from the catalog's ``pin_name``/``pin_type`` — NEVER from pad numbers
(they differ per package); the Rf/Cf/Cin OUT-vs-−IN pad roles are resolved by net
membership.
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


def _is_capacitor(part) -> bool:
    lib = _lib_id(part) or ""
    return lib in _C_SYMS or lib.endswith(":C") or lib.endswith(":C_Small")


class OpampDifferentiatorPrimitive:
    """Differentiator: Cin→−IN virtual ground, feedback Rf (∥ Cf) OUT→−IN drawn
    below the body as a stacked parallel pair (the integrator's dual)."""

    name = "opamp_differentiator"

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
            # OUT and −IN must be DISTINCT nets (a feedback element bridges them).
            if out_net == inn_net:
                continue
            # +IN at a GROUND reference — the same load-bearing guard the inverting
            # amp uses vs the non-inverting amp.
            if not _is_ground(inp_net):
                continue
            # The −IN virtual-ground node carries the feedback Rf (and optional ∥ Cf)
            # plus exactly one series input CAPACITOR Cin — and NOTHING else. Pure
            # differentiator => 2 members {Rf, Cin}; practical => 3 {Rf, Cf, Cin}.
            non_u = [(r, p) for (r, p) in nodes_of.get(inn_net, []) if r != ref]
            if len(non_u) not in (2, 3):
                continue
            rf_ref = rf_out_pad = rf_inn_pad = None
            cf_ref = cf_out_pad = cf_inn_pad = None
            cin_ref = cin_inn_pad = cin_in_pad = in_net = None
            ok = True
            for (r, p) in non_u:
                rp = ctx.part_at.get(r)
                if rp is None:
                    ok = False
                    break
                far = _far_net(r, inn_net, nodes_of)
                if _is_resistor(rp) and far == out_net:
                    if rf_ref is not None:      # two feedback R — not this motif
                        ok = False
                        break
                    rf_ref, rf_inn_pad = r, p
                    rf_out_pad = _pad_on_net(r, out_net, nodes_of)
                elif _is_capacitor(rp) and far == out_net:
                    if cf_ref is not None:      # two parallel feedback C — bail
                        ok = False
                        break
                    cf_ref, cf_inn_pad = r, p
                    cf_out_pad = _pad_on_net(r, out_net, nodes_of)
                elif _is_capacitor(rp) and far is not None \
                        and far not in (out_net, inn_net, inp_net) \
                        and not _is_ground(far):
                    if cin_ref is not None:     # two series input caps — ambiguous
                        ok = False
                        break
                    cin_ref, cin_inn_pad = r, p
                    cin_in_pad = _pad_on_net(r, far, nodes_of)
                    in_net = far
                else:
                    # a series input RESISTOR (that is the inverting/integrator amp),
                    # a diode (the TIA), or anything else lands here — NOT a
                    # differentiator.
                    ok = False
                    break
            # Differentiator signature: a feedback RESISTOR Rf (THE feedback
            # element) + a series input CAPACITOR Cin. Cf is optional.
            if not ok or rf_ref is None or cin_ref is None:
                continue
            # #198: an MFB band-/high-pass shows {Cin, Rf} at −IN too; its tell is
            # a second feedback element from Cin's far node to OUT.
            if _mfb_second_feedback(in_net, cin_ref, out_net, nodes_of):
                continue
            supply = _supply_pads(ctx.catalog, lib_id)
            vneg_pad = supply.get("vneg")
            vneg_net = net_of.get((ref, vneg_pad)) if vneg_pad else None
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=tuple(x for x in (ref, cin_ref, rf_ref, cf_ref) if x),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inn_net": inn_net, "inp_net": inp_net,
                    "rf_ref": rf_ref, "rf_out_pad": rf_out_pad, "rf_inn_pad": rf_inn_pad,
                    "cf_ref": cf_ref, "cf_out_pad": cf_out_pad, "cf_inn_pad": cf_inn_pad,
                    "cin_ref": cin_ref, "cin_inn_pad": cin_inn_pad,
                    "cin_in_pad": cin_in_pad, "in_net": in_net,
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

        def pw(p: str) -> Optional[tuple[float, float]]:
            try:
                xy = pin_world_position(part, p, catalog)
                return (xy[0], xy[1])
            except Exception:
                return None

        out_xy = pw(m["out_pad"])
        inn_xy = pw(m["inn_pad"])
        if out_xy is None or inn_xy is None:
            return LocalLayout()
        try:
            _bx0, _by0, _bx1, by1 = body_world_bbox(part, lib_id, catalog)
        except Exception:
            gx, gy = part.at_mm
            by1 = gy + 5.08

        ox, oy = out_xy
        ix, iy = inn_xy

        placed: dict[str, tuple[tuple[float, float], float]] = {
            ref: (part.at_mm, part.rotation_deg)
        }
        wires: list[WireSeg] = []

        # --- Rf‖Cf feedback pair, stacked parallel rows UNDER the body ---------
        # Reuses the TIA's geometry: the ⊔ rides a horizontal run well below the
        # body bottom (clear of the V− bypass cap the decoupler re-snaps). Rf on the
        # NEAR row; Cf, when present, one row deeper — both span the SAME OUT/−IN
        # node pair between two vertical legs riding EXACTLY on the OUT/−IN pin x
        # (the gate sits off the 1.27 grid, so snapping x would tilt the legs into
        # diagonals → crossings).
        rf_y = by1 + 22.86                          # 18 grid below the body bottom
        right_x = ox                                # vertical leg below OUT (exact)
        left_x = ix                                 # feedback centred on the −IN pin
        fb_x = (left_x + right_x) / 2.0             # feedback elements centred
        # The −IN-side vertical leg rides one Device:C span (7.62 mm) LEFT of the
        # −IN pin — exactly on Cin's −IN-side pad column — so the feedback leg and
        # the series-input cap share ONE clean vertical drop into −IN instead of
        # the leg riding on the pin and getting jogged sideways by the crossing-
        # relocate pass (the old two-segment dogleg). Rf/Cf element x is unchanged
        # (still centred on ``fb_x``); only the leg column moves.
        leg_x = ix - 7.62
        has_cf = bool(m.get("cf_ref"))
        cf_y = rf_y + 7.62                           # parallel Cf one row deeper

        # Vertical Device:R/C at rot 0 is pin1-top/pin2-bottom; rot 90 → pin1 LEFT /
        # pin2 RIGHT, rot 270 → pin1 RIGHT / pin2 LEFT. Orient each so its OUT-side
        # pad is on the RIGHT (toward OUT) and its −IN-side pad on the LEFT.
        rf_rot = 90.0 if m["rf_out_pad"] == "2" else 270.0
        placed[m["rf_ref"]] = ((fb_x, rf_y), rf_rot)
        rf_out_x = fb_x + 3.81                       # OUT-side pad world x (right)
        rf_inn_x = fb_x - 3.81                       # −IN-side pad world x (left)

        # OUT-side leg: OUT pin down the right column to the run(s).
        wires.append(WireSeg(a=(ox, oy), b=(right_x, rf_y), net=m["out_net"]))
        wires.append(WireSeg(a=(right_x, rf_y), b=(rf_out_x, rf_y), net=m["out_net"]))
        # −IN (NINV) side: Rf's −IN pad across to the shared left leg, UP to the −IN
        # row where Cin's −IN-side pad sits — they merge on the ``leg_x`` column and
        # Cin's own stub carries the node the last span into the −IN pin.
        wires.append(WireSeg(a=(rf_inn_x, rf_y), b=(leg_x, rf_y), net=m["inn_net"]))
        wires.append(WireSeg(a=(leg_x, rf_y), b=(leg_x, iy), net=m["inn_net"]))
        if has_cf:
            wires.append(WireSeg(a=(right_x, rf_y), b=(right_x, cf_y), net=m["out_net"]))
            wires.append(WireSeg(a=(leg_x, rf_y), b=(leg_x, cf_y), net=m["inn_net"]))
            cf_rot = 90.0 if m["cf_out_pad"] == "2" else 270.0
            placed[m["cf_ref"]] = ((fb_x, cf_y), cf_rot)
            cf_out_x = fb_x + 3.81
            cf_inn_x = fb_x - 3.81
            wires.append(WireSeg(a=(right_x, cf_y), b=(cf_out_x, cf_y), net=m["out_net"]))
            wires.append(WireSeg(a=(cf_inn_x, cf_y), b=(leg_x, cf_y), net=m["inn_net"]))

        # --- Input Cin, inline into the −IN row from the LEFT ------------------
        # The series input cap sits on the −IN row (exactly at −IN's y so its stub is
        # horizontal), −IN-side pad on the RIGHT (toward −IN), signal pad on the LEFT.
        # Its −IN stub joins −IN from the left while the feedback leg climbs in from
        # below — they meet AT the −IN pin (a junction, not an overlap).
        cin_ref = m["cin_ref"]
        cin_y = iy
        cin_x = ix - 11.43                           # 3 grid clear left of −IN
        # Orient so the −IN-side pad (cin_inn_pad) is on the RIGHT (nearest −IN).
        cin_rot = 270.0 if m["cin_inn_pad"] == "1" else 90.0
        placed[cin_ref] = ((cin_x, cin_y), cin_rot)
        cin_in_x = cin_x - 3.81                       # signal pad world x (left)
        cin_inn_x = cin_x + 3.81                       # −IN-side pad world x (right)
        wires.append(WireSeg(a=(cin_inn_x, cin_y), b=(ix, iy), net=m["inn_net"]))

        # --- PWR_FLAGs: V± supply pins (rail-aware) + the external signal input --
        # V+ always flagged; V− flagged ONLY when it is a dedicated negative rail.
        # If V− is tied to a GROUND net (single-rail), leave it to the power router.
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
        # V_IN signal input flag, at Cin's signal pad tip (no on-sheet driver).
        if m.get("in_net"):
            power_symbols.append(PowerSym(at=(cin_in_x, cin_y), net=m["in_net"],
                                          outward=(-1.0, 0.0), lib="power:PWR_FLAG"))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset({m["out_net"], m["inn_net"]}),
        )


_opamp_differentiator: Primitive = register(OpampDifferentiatorPrimitive())
