"""opamp_summing motif — recognize-then-draw (motif-library sprint).

Inverting **summing** amplifier / adder (research note
``design/greenfield/motif_library/research/opamp_circuits.md`` Rank 4 — the direct
generalization of the inverting amp). An op-amp gate whose INVERTING input is the
virtual-ground node of an ``N+1``-resistor network: ``N ≥ 2`` input resistors
``Rin1..RinN`` each carry a distinct signal net into ``−IN``, while a single
``Rf`` feeds the OUTPUT back to that same ``−IN`` node; ``+IN`` is tied to a ground
reference. Output ``= −Rf·Σ(Vi / Rini)``.

This is the ``N ≥ 2`` case of ``opamp_inverting`` (which fires only when the −IN
node carries EXACTLY two members ``{Rf, Rin}``, i.e. ``N == 1``). The two
recognizers are complementary by member-count: this one requires the −IN node's
non-U members to total ``≥ 3`` (one ``Rf`` plus ``≥ 2`` input resistors), so it
never fires on the single-input inverting amp and vice-versa.

Idiomatic drawing (matches ``opamp_inverting``): KiCad's default gate orientation
puts +IN on top / −IN on the bottom — NO mirror. The feedback ``Rf`` is drawn as a
``⊔`` of WIRES on a run BELOW the body (OUT down, across through Rf, back up to
−IN), owned via ``handled_nets`` so Layer 1 never label-routes it (the repo's W1
wire-vs-label win). The input resistors **stack vertically on the left** — the
fan-in column is this motif's visual signature — each on its own row, all centred
so their −IN-side pads land on a shared vertical bus that carries ``−IN`` up into
the gate's inverting pin. Each input's far (signal) net gets a ``PWR_FLAG`` (no
on-sheet driver), exactly like ``opamp_inverting``'s ``V_IN`` flag.

**Rail-aware supply** (user-mandated): V+ and V- are resolved by ROLE, then the
V- pin's NET decides the supply style. DUAL-RAIL — V- on a dedicated negative-rail
net (its own decap) — drops a ``PWR_FLAG`` on V- just like the siblings.
SINGLE-RAIL — V- tied to a GROUND net (no V- decap) — places **NO** ``PWR_FLAG``
on V-, leaving that pin to the power-symbol router as a normal GND connection.
Detection fires for BOTH styles (it never gates on a V- decap existing).

Pin ROLES are resolved from the catalog's ``pin_name``/``pin_type`` — NEVER from
pad numbers. GND and the V± rails are NEVER claimed (only OUT + −IN are owned).
"""
from __future__ import annotations

from typing import Optional

from ...sch.geometry import body_world_bbox, pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LocalLayout, PinRef, PowerSym, WireSeg
from .opamp_buffer import _gate_roles, _supply_pads
from .opamp_inverting import _far_net, _is_ground, _is_resistor, _pad_on_net
from .primitive import Match, Primitive, TemplateContext, register

# Vertical pitch between stacked input-resistor rows. Wide enough to clear each
# horizontal resistor's Ref (above) + Value (below) captions AND the next row's
# signal PWR_FLAG (research §Rank-4 flags the caption-pitch risk: 7.62 is too tight
# once the value text hangs below the body, so use 10 grid).
_ROW_PITCH = 12.7


class OpampSummingPrimitive:
    """Inverting summing amp: N≥2 input Rs fan into the −IN virtual ground, Rf back."""

    name = "opamp_summing"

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
            # NOT a buffer: OUT and −IN must be DISTINCT nets (passives sit in the
            # feedback + input slots). The buffer (OUT≡−IN) is owned by opamp_buffer.
            if out_net == inn_net:
                continue
            # +IN must be at a GROUND reference (the inverting-family guard vs the
            # non-inverting amp, whose +IN carries the SIGNAL).
            if not _is_ground(inp_net):
                continue
            # The virtual-ground −IN node must carry ≥3 non-U members: one Rf plus
            # ≥2 input resistors. EXACTLY 2 members is the single-input inverting amp
            # (owned by opamp_inverting) — this count split keeps the two
            # recognizers complementary.
            non_u = [(r, p) for (r, p) in nodes_of.get(inn_net, []) if r != ref]
            if len(non_u) < 3:
                continue
            # Resolve Rf (the one resistor closing back to OUT) and the input
            # resistors (each to a DISTINCT non-ground signal net). Every member
            # must be a plain Device:R; any member that fits neither slot rejects.
            rf_ref = rf_inn_pad = rf_out_pad = None
            inputs: list[dict] = []
            seen_in_nets: set[str] = set()
            ok = True
            for (r, p) in non_u:
                rp = ctx.part_at.get(r)
                if rp is None or not _is_resistor(rp):
                    ok = False
                    break
                far = _far_net(r, inn_net, nodes_of)
                if far == out_net:
                    if rf_ref is not None:      # two feedback Rs → not a summing amp
                        ok = False
                        break
                    rf_ref, rf_inn_pad = r, p
                    rf_out_pad = _pad_on_net(r, out_net, nodes_of)
                elif (far is not None and far not in (out_net, inn_net, inp_net)
                      and not _is_ground(far) and far not in seen_in_nets):
                    seen_in_nets.add(far)
                    inputs.append({
                        "ref": r, "inn_pad": p,
                        "in_pad": _pad_on_net(r, far, nodes_of), "in_net": far,
                    })
                else:
                    ok = False                  # ground / shared / dangling member
                    break
            if not ok or rf_ref is None or len(inputs) < 2:
                continue
            supply = _supply_pads(ctx.catalog, lib_id)
            input_refs = tuple(d["ref"] for d in inputs)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(ref, out_pad),
                member_refs=(ref, rf_ref, *input_refs),
                meta={
                    "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                    "out_net": out_net, "inn_net": inn_net, "inp_net": inp_net,
                    "rf_ref": rf_ref, "rf_inn_pad": rf_inn_pad,
                    "rf_out_pad": rf_out_pad,
                    "inputs": inputs,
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
        lib_id = _lib_id(part)

        # NO vertical mirror — KiCad draws +IN-up / −IN-down, so −IN is the LOWER
        # input. The feedback ⊔ routes BELOW the body (clear of the V− bypass cap
        # the decoupler re-snaps), and the input column fans DOWN-LEFT, away from the
        # upper +IN pin and its GND glyph (exactly the opamp_inverting geometry).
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
        power_symbols: list[PowerSym] = []

        # --- Feedback Rf, drawn as a ⊔ UNDER the body (opamp_inverting pattern) ---
        bot_y = by1 + 22.86                        # 18 grid below the body bottom
        right_x = ox                               # vertical below OUT (exact)
        left_x = ix                                # vertical below −IN (exact)
        rf_x = (left_x + right_x) / 2.0            # Rf centred on the run
        # Vertical Device:R: rot 90 → pin1 LEFT / pin2 RIGHT; rot 270 → pin1 RIGHT /
        # pin2 LEFT. Orient so the OUT-side pad is on the RIGHT (toward OUT).
        rf_rot = 90.0 if m["rf_out_pad"] == "2" else 270.0
        placed[m["rf_ref"]] = ((rf_x, bot_y), rf_rot)
        rf_out_x = rf_x + 3.81                      # OUT pad world x (right)
        rf_inn_x = rf_x - 3.81                      # −IN pad world x (left)
        wires.append(WireSeg(a=(ox, oy), b=(right_x, bot_y), net=m["out_net"]))
        wires.append(WireSeg(a=(right_x, bot_y), b=(rf_out_x, bot_y), net=m["out_net"]))
        wires.append(WireSeg(a=(rf_inn_x, bot_y), b=(left_x, bot_y), net=m["inn_net"]))
        wires.append(WireSeg(a=(left_x, bot_y), b=(ix, iy), net=m["inn_net"]))

        # --- Input resistor column, fanned DOWN-LEFT into the −IN row -------------
        # Each input R is horizontal (rot 90/270) with its −IN-side pad on the RIGHT,
        # all centred at the same x so those right pads land on a shared vertical bus
        # one row apart. The bus carries −IN up to the row of the inverting pin, then
        # crosses right into −IN; the feedback leg climbs into the same −IN pin from
        # below (a junction at the pin, never an overlap).
        inputs = m["inputs"]
        bus_x = ix - 7.62                           # 6 grid left of −IN
        rin_cx = bus_x - 3.81                       # input-R centre x (right pad on bus)
        rin_sig_x = bus_x - 7.62                    # signal-side pad world x (left)
        ys: list[float] = []
        for k, d in enumerate(inputs):
            ry = iy + k * _ROW_PITCH                # row 0 inline at −IN, then downward
            ys.append(ry)
            rin_rot = 270.0 if d["inn_pad"] == "1" else 90.0
            placed[d["ref"]] = ((rin_cx, ry), rin_rot)
            # Each input's far (signal) net — external, no on-sheet driver.
            if d.get("in_net"):
                power_symbols.append(PowerSym(at=(rin_sig_x, ry), net=d["in_net"],
                                              outward=(-1.0, 0.0),
                                              lib="power:PWR_FLAG"))
        # The −IN bus: vertical down the column of right pads, then into −IN.
        if ys:
            y_lo, y_hi = min(ys), max(ys)
            if y_hi > y_lo:
                wires.append(WireSeg(a=(bus_x, y_lo), b=(bus_x, y_hi),
                                     net=m["inn_net"]))
            wires.append(WireSeg(a=(bus_x, iy), b=(ix, iy), net=m["inn_net"]))

        # --- PWR_FLAGs: V± supply pins (rail-aware) ------------------------------
        try:
            catalog.ensure("power:PWR_FLAG")
        except Exception:
            pass
        for pad_key, net_key in (("vpos_pad", "vpos_net"), ("vneg_pad", "vneg_net")):
            pad = m.get(pad_key)
            net = m.get(net_key)
            if not pad or not net:
                continue
            # SINGLE-RAIL: V- tied to a ground net → no V- decap, no PWR_FLAG. Leave
            # the pin to the power-symbol router (it gets a normal GND glyph). Only
            # V+ is flagged. DUAL-RAIL: V- on a real negative rail → flag it.
            if net_key == "vneg_net" and _is_ground(net):
                continue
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


_opamp_summing: Primitive = register(OpampSummingPrimitive())
