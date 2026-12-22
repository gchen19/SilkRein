"""transimpedance_amp motif — recognize-then-draw (motif-library sprint).

Transimpedance amplifier / photodiode front-end (research note
``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 6). An op-amp
wired as a current-to-voltage converter: a **current-source input** (a photodiode
/ sensor) drives the INVERTING input DIRECTLY — with **no series input resistor** —
and a **feedback resistor Rf** bridges OUT↔−IN (the transimpedance element,
``Vout = −I·Rf``), optionally with a small **feedback capacitor Cf IN PARALLEL**
with Rf across the *same* OUT↔−IN node pair (the compensation cap that cancels the
diode-capacitance pole). ``+IN`` sits at a GROUND reference.

THE discriminator vs ``opamp_inverting`` is the input element: the inverting amp's
−IN node is EXACTLY ``{Rin, Rf}`` — two resistors, a *series input resistor* — while
the TIA's −IN node is ``{Rf, [Cf], sensor}`` with the current source (a diode) landing
straight on −IN and **no Rin**. This recognizer bails the moment it sees a series
input resistor on −IN (that is an inverting/summing amp, owned elsewhere), and
``opamp_inverting`` / ``opamp_integrator`` in turn never fire here (the former needs
−IN == two resistors; the latter needs a series input *resistor* — the TIA has a
diode, so both fall through).

Idiomatic drawing (matches ``opamp_inverting`` / ``opamp_integrator``): NO vertical
mirror — KiCad draws +IN-up / −IN-down, so the feedback rides a ``⊔`` of WIRES UNDER
the body. The **novel geometry** is the ``Rf‖Cf`` pair: two 2-pin parts on the
*same* node pair, laid as a **stacked parallel pair of rows** (Rf on the near row,
Cf one row deeper), each spanning between the OUT and −IN vertical legs so their
glyphs and legs never overlap or cross. The photodiode flows left→right into the
−IN row (cathode toward −IN, anode toward its GND return). The OUT and −IN
(``NINV``) nets are OWNED via ``handled_nets`` so Layer 1 never label-routes them
(the W1 fix). ``+IN``'s ground reference, the photodiode's GND return, the V± rails
and the bypass caps are LEFT to the power-symbol router / decoupler.

Pin ROLES are resolved from the catalog's ``pin_name``/``pin_type`` — NEVER from pad
numbers (they differ per package). The Rf/Cf OUT-vs-−IN pads and the diode
cathode-vs-anode pads are resolved by net membership + geometry, never hardcoded.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ...sch.geometry import pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from .opamp_buffer import _gate_roles, _supply_pads
from .opamp_inverting import _far_net, _is_ground, _is_resistor, _pad_on_net
from .primitive import Match, Primitive, TemplateContext, register

_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})


def _is_capacitor(part) -> bool:
    lib = _lib_id(part) or ""
    return lib in _C_SYMS or lib.endswith(":C") or lib.endswith(":C_Small")


def _is_current_input(part) -> bool:
    """A diode-family current source (photodiode / sensor) — the TIA's bare-current
    input element. Distinctive: no other −IN member on the corpus is a diode."""
    lib = (_lib_id(part) or "").upper()
    return (lib.startswith("DEVICE:D")
            or lib.endswith(":D") or lib.endswith(":D_PHOTO")
            or "PHOTO" in lib or "DIODE" in lib)


class TransimpedanceAmpPrimitive:
    """TIA: photodiode current → −IN, Rf (∥ optional Cf) feedback OUT→−IN drawn
    below the body as a stacked parallel pair."""

    name = "transimpedance_amp"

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
            # The −IN virtual-ground node must be {Rf, [Cf], current-source} and
            # NOTHING else. NO series input resistor (that is the inverting amp).
            non_u = [(r, p) for (r, p) in nodes_of.get(inn_net, []) if r != ref]
            if not (2 <= len(non_u) <= 3):
                continue
            rf_ref = rf_out_pad = rf_inn_pad = None
            cf_ref = cf_out_pad = cf_inn_pad = None
            in_ref = in_inn_pad = in_far_pad = in_net = None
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
                elif _is_current_input(rp):
                    if in_ref is not None:      # two current sources — ambiguous
                        ok = False
                        break
                    in_ref, in_inn_pad = r, p
                    in_far_pad = _pad_on_net(r, far, nodes_of) if far else None
                    in_net = far
                else:
                    # a series input RESISTOR (Rin) or anything else lands here —
                    # NOT a transimpedance amp (that is inverting/summing).
                    ok = False
                    break
            # TIA signature: a feedback resistor Rf (THE transimpedance element) +
            # a bare current-source input, and NO series input resistor. Cf optional.
            if not ok or rf_ref is None or in_ref is None:
                continue
            supply = _supply_pads(ctx.catalog, lib_id)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=tuple(x for x in (ref, in_ref, rf_ref, cf_ref) if x),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inn_net": inn_net, "inp_net": inp_net,
                    "rf_ref": rf_ref, "rf_out_pad": rf_out_pad, "rf_inn_pad": rf_inn_pad,
                    "cf_ref": cf_ref, "cf_out_pad": cf_out_pad, "cf_inn_pad": cf_inn_pad,
                    "in_ref": in_ref, "in_inn_pad": in_inn_pad,
                    "in_far_pad": in_far_pad, "in_net": in_net,
                    "vpos_pad": supply.get("vpos"), "vneg_pad": supply.get("vneg"),
                    "vpos_net": net_of.get((ref, supply.get("vpos", "")), None),
                    "vneg_net": net_of.get((ref, supply.get("vneg", "")), None),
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
            from ...sch.geometry import body_world_bbox
            _bx0, _by0, _bx1, by1 = body_world_bbox(part, _lib_id(part), catalog)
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
        # The ⊔ rides a horizontal run well below the body bottom (clear of the V−
        # bypass cap the decoupler re-snaps). Rf sits on the NEAR row; Cf, when
        # present, one row deeper — both span the SAME OUT/−IN node pair between the
        # two vertical legs riding EXACTLY on the OUT/−IN pin x (the gate sits off the
        # 1.27 grid, so snapping x would tilt the legs into diagonals → crossings).
        rf_y = by1 + 22.86                         # 18 grid below the body bottom
        right_x = ox                               # vertical leg below OUT (exact)
        left_x = ix                                # vertical leg below −IN (exact)
        fb_x = (left_x + right_x) / 2.0            # feedback elements centred
        has_cf = bool(m.get("cf_ref"))
        cf_y = rf_y + 7.62                          # parallel Cf one row deeper

        # Vertical Device:R/C at rot 0 is pin1-top/pin2-bottom; rot 90 → pin1 LEFT /
        # pin2 RIGHT, rot 270 → pin1 RIGHT / pin2 LEFT. Orient each so its OUT-side
        # pad is on the RIGHT (toward OUT) and its −IN-side pad on the LEFT.
        rf_rot = 90.0 if m["rf_out_pad"] == "2" else 270.0
        placed[m["rf_ref"]] = ((fb_x, rf_y), rf_rot)
        rf_out_x = fb_x + 3.81                      # OUT-side pad world x (right)
        rf_inn_x = fb_x - 3.81                      # −IN-side pad world x (left)

        # OUT-side leg: OUT pin down the right column to the run(s).
        wires.append(WireSeg(a=(ox, oy), b=(right_x, rf_y), net=m["out_net"]))
        wires.append(WireSeg(a=(right_x, rf_y), b=(rf_out_x, rf_y), net=m["out_net"]))
        # −IN (NINV) side: Rf's −IN pad across to the left leg, up to −IN.
        wires.append(WireSeg(a=(rf_inn_x, rf_y), b=(left_x, rf_y), net=m["inn_net"]))
        wires.append(WireSeg(a=(left_x, rf_y), b=(ix, iy), net=m["inn_net"]))
        if has_cf:
            wires.append(WireSeg(a=(right_x, rf_y), b=(right_x, cf_y), net=m["out_net"]))
            wires.append(WireSeg(a=(left_x, rf_y), b=(left_x, cf_y), net=m["inn_net"]))
            cf_rot = 90.0 if m["cf_out_pad"] == "2" else 270.0
            placed[m["cf_ref"]] = ((fb_x, cf_y), cf_rot)
            cf_out_x = fb_x + 3.81
            cf_inn_x = fb_x - 3.81
            wires.append(WireSeg(a=(right_x, cf_y), b=(cf_out_x, cf_y), net=m["out_net"]))
            wires.append(WireSeg(a=(cf_inn_x, cf_y), b=(left_x, cf_y), net=m["inn_net"]))

        # --- Input photodiode, inline into the −IN row from the LEFT -----------
        # The current source sits on the −IN row (exactly at −IN's y so its stub is
        # horizontal), cathode-side pad on the RIGHT (toward −IN), far (GND-return)
        # pad on the LEFT. Its cathode stub joins −IN from the left while the feedback
        # leg climbs in from below — they meet AT the −IN pin (a junction). The GND
        # return is left UNCLAIMED (the power-symbol router stubs it).
        in_ref = m["in_ref"]
        in_y = iy
        in_x = ix - 11.43                           # 3 grid clear left of −IN
        # Orient so the −IN-side pad (in_inn_pad) is on the RIGHT (nearest −IN).
        in_rot = 270.0 if m["in_inn_pad"] == "1" else 90.0
        placed[in_ref] = ((in_x, in_y), in_rot)
        in_inn_x = in_x + 3.81                       # −IN-side pad world x (right)
        wires.append(WireSeg(a=(in_inn_x, in_y), b=(ix, iy), net=m["inn_net"]))

        # --- PWR_FLAGs: V± supply pins (rail-aware) ----------------------------
        # V+ always flagged; V− flagged ONLY when it is a dedicated negative rail. If
        # V− is tied to a GROUND net (single-rail), leave it to the power router.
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

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset({m["out_net"], m["inn_net"]}),
        )


_transimpedance_amp: Primitive = register(TransimpedanceAmpPrimitive())
