"""window_comparator motif — recognize-then-draw (motif-library sprint).

Dual-comparator WINDOW DETECTOR (research note
``design/greenfield/motif_library/research/comparator_reference_bias.md`` motif
#5, the composite). TWO comparator gates whose OUTPUTS are tied together
(open-drain wired-OR) report whether a sensed signal ``VIN`` sits inside a window
bounded by an UPPER and a LOWER threshold. The thresholds are the two interior
taps of a 3-resistor bias string from a reference rail down to GND
(``VREF -> R_top -> THR_HI -> R_mid -> THR_LO -> R_bot -> GND``). ``VIN`` drives
ONE input of EACH comparator; the OTHER input of each is a different tap of the
string. The tied OUTs carry a single shared pull-up ``Rpu`` to ``VCC`` (mandatory
for the open-drain output, which can only sink) — the in/out-of-window flag.

Idiomatic drawing (research §5): the bias string as a vertical column on the
LEFT, the two comparator triangles STACKED (the upper-threshold gate on top, the
lower-threshold gate below) in KiCad's default ``+IN``-up / ``−IN``-down pose,
``VIN`` entering from the left, the two OUTs merging on the right into one pull-up
node::

        VREF (PWR_FLAG)        VCC (router)
         |                      |
        [R_top]               [Rpu]
         +--- THR_HI --->-IN  U1  \\
        [R_mid]              +IN  /  >---+--- FLAG
         +--- THR_LO --->+IN  U2  \\     |
        [R_bot]              -IN  /  >---+
         |                  (VIN to U1.+IN and U2.-IN, router-labelled)
        GND (router)

**Multi-unit note.** A dual comparator's two gates are units 1 & 2 of one
``Comparator:LM393`` *ref*; but the sch_gd serializer emits a multi-unit part's
extra units COINCIDENT with the primary (``sch/emit.py`` ``extra_units``), so the
two GATE triangles of a single ref cannot be separated additively. This motif
therefore recognizes the research note's equivalent **two-single-comparator**
variant — two comparator-gate refs — each of which still exercises the shared
V± SUPPLY unit (unit 3) via ``extra_units``, exactly like the op-amp family.

**Single-rail vs dual-rail supply** (the op-amp family rule). The comparator
supply is V+/V−. Resolve by role, then look at the V− pin's NET: if V− is a
dedicated negative rail (an unrecognised, non-ground net) it gets a ``PWR_FLAG``;
if V− is tied to GND (the common single-supply case) it gets NO ``PWR_FLAG`` —
it IS ground, left to the power-symbol router. The decisive test is
``power_symbol_for(net)``/``_is_gnd``: a recognised rail (``VCC``/``GND``) is the
router's job, so a single-rail comparator naturally emits no V− flag.

Pin ROLES are resolved from the catalog's ``pin_name``/``pin_type`` (incl. the
comparator's ``open_collector`` OUT) — NEVER hardcoded pad numbers. The internal
threshold + tied-OUT nets (``THR_HI``/``THR_LO``/``FLAG``) and the reference-rail
node (``VREF``) are claimed in ``handled_nets`` so Layer 1 never label-routes
them (the W1 wire-vs-label fix); GND, the VCC rail, and the sensed ``VIN`` signal
are LEFT to the power-symbol router — never claimed.

Discriminators: vs ``hysteresis_comparator`` (a SINGLE gate + a positive-feedback
``Rf`` from OUT back to ``+IN`` — here there is NO OUT→input feedback resistor and
TWO gates with tied OUTs are required); vs ``bias_string`` / ``fb_divider`` (a bare
divider with no comparator OUTs tied — here the taps feed two distinct comparator
gates whose OUTs are wired together).
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ...sch.geometry import pin_outward_unit, pin_world_position
from .._util import _lib_id
from ..ir import LabelGlyph, LocalLayout, PinRef, PowerSym, WireSeg
from .hysteresis_comparator import _R_SYMS, _gate_roles, _is_gnd, _supply_pads
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 1.27
_DY = 38.1          # vertical center-to-center of the two stacked gates (30 grid):
#                     wide enough that the inner V−/V+ supply glyphs facing into the
#                     gap each get clear lateral room for their PWR_FLAG de-stack. A
#                     tighter stack forces the GND flag coincident with its glyph →
#                     its pin stub pierces it (wire_through_own_power_body HARD).
_COL_GAP = 25.4     # bias column offset left of the gate +IN/−IN pin column
_PITCH = 10.16      # bias-string resistor center-to-center (8 grid)


def _snap(v: float) -> float:
    return round(v / _GRID) * _GRID


class WindowComparatorPrimitive:
    """Dual comparator + 3-R threshold string + tied open-drain OUTs (window detector)."""

    name = "window_comparator"

    # ------------------------------------------------------------------ detect
    def detect(self, ctx: TemplateContext) -> list[Match]:
        from ...sch.power_symbols import power_symbol_for

        nets = list(getattr(ctx.circuit, "nets", []) or [])
        if not nets:
            return []
        net_of: dict[tuple[str, str], str] = {}
        nodes_of: dict[str, list[tuple[str, str]]] = {}
        part_pads: dict[str, dict[str, str]] = {}
        for net in nets:
            nm = net.name
            nodes_of[nm] = [(r, str(p)) for (r, p) in net.nodes]
            for (r, p) in net.nodes:
                net_of[(r, str(p))] = nm
                part_pads.setdefault(r, {})[str(p)] = nm

        def is_r(ref: str) -> bool:
            sym = (ctx.symbol_of(ref) if ctx.symbol_of else None) or ""
            return sym in _R_SYMS and len(part_pads.get(ref, {})) == 2

        def other_pad(ref: str, pad: str) -> Optional[str]:
            for p in part_pads.get(ref, {}):
                if p != pad:
                    return p
            return None

        def far_net(ref: str, near: str) -> Optional[str]:
            for p, n in part_pads.get(ref, {}).items():
                if n != near:
                    return n
            return None

        def is_power(net: Optional[str]) -> bool:
            return bool(net) and power_symbol_for(net) is not None

        # --- enumerate comparator gates (resolved by pin role, never pad #) ---
        gates: list[dict] = []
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
            if len({out_net, inn_net, inp_net}) != 3:
                continue
            supply = _supply_pads(ctx.catalog, lib_id)
            gates.append({
                "ref": ref, "out_pad": out_pad, "inn_pad": inn_pad, "inp_pad": inp_pad,
                "out_net": out_net,
                # input pad → net (the two left-side inputs, role-agnostic here)
                "inputs": {inn_pad: inn_net, inp_pad: inp_net},
                "vpos_pad": supply.get("vpos"), "vneg_pad": supply.get("vneg"),
                "vpos_net": net_of.get((ref, supply.get("vpos", "")), None),
                "vneg_net": net_of.get((ref, supply.get("vneg", "")), None),
            })

        out: list[Match] = []
        claimed: set[str] = set()
        for i in range(len(gates)):
            for j in range(i + 1, len(gates)):
                g1, g2 = gates[i], gates[j]
                if g1["ref"] in claimed or g2["ref"] in claimed:
                    continue
                # (i) tied open-drain OUTs
                if g1["out_net"] != g2["out_net"]:
                    continue
                flag_net = g1["out_net"]
                # (ii) ONE shared input net (the sensed VIN), the other input of
                #      each gate a DISTINCT threshold tap.
                in1 = set(g1["inputs"].values())
                in2 = set(g2["inputs"].values())
                shared = in1 & in2
                if len(shared) != 1:
                    continue
                vin_net = next(iter(shared))
                thr1 = next((n for n in g1["inputs"].values() if n != vin_net), None)
                thr2 = next((n for n in g2["inputs"].values() if n != vin_net), None)
                if thr1 is None or thr2 is None or thr1 == thr2:
                    continue
                if vin_net == flag_net or thr1 == flag_net or thr2 == flag_net:
                    continue

                # (iii) thr1 / thr2 are the two interior taps of a 3-R bias string
                #       VREF -> R_top -> thr_hi -> R_mid -> thr_lo -> R_bot -> GND.
                res1 = [r for (r, _p) in nodes_of.get(thr1, [])
                        if r not in (g1["ref"], g2["ref"]) and is_r(r)]
                res2 = [r for (r, _p) in nodes_of.get(thr2, [])
                        if r not in (g1["ref"], g2["ref"]) and is_r(r)]
                mids = [r for r in res1 if r in res2]      # the shared middle leg
                if len(mids) != 1:
                    continue
                r_mid = mids[0]
                outer1 = [r for r in res1 if r != r_mid]
                outer2 = [r for r in res2 if r != r_mid]
                if len(outer1) != 1 or len(outer2) != 1:
                    continue
                r_a, r_b = outer1[0], outer2[0]
                if r_a == r_b:
                    continue
                far_a = far_net(r_a, thr1)
                far_b = far_net(r_b, thr2)
                # exactly one outer leg bleeds to GND (the bottom), the other to a
                # non-GND reference/rail node (the top).
                a_gnd = far_a is not None and _is_gnd(far_a)
                b_gnd = far_b is not None and _is_gnd(far_b)
                if a_gnd == b_gnd:
                    continue
                if a_gnd:
                    thr_lo, r_bot, gnd_net = thr1, r_a, far_a
                    thr_hi, r_top, top_net = thr2, r_b, far_b
                    g_lo, g_hi = g1, g2
                else:
                    thr_lo, r_bot, gnd_net = thr2, r_b, far_b
                    thr_hi, r_top, top_net = thr1, r_a, far_a
                    g_lo, g_hi = g2, g1
                if top_net is None or _is_gnd(top_net) or top_net == flag_net:
                    continue

                # (optional) shared pull-up Rpu: a 2-pin R on FLAG whose other net
                # is a non-GND supply rail. Mandatory in practice; claimed if present.
                rpu = rpu_flag_pad = rpu_top_net = None
                for (r, p) in nodes_of.get(flag_net, []):
                    if r in (g1["ref"], g2["ref"], r_top, r_mid, r_bot) or not is_r(r):
                        continue
                    fn = far_net(r, flag_net)
                    if fn is not None and is_power(fn) and not _is_gnd(fn):
                        rpu, rpu_flag_pad, rpu_top_net = r, p, fn
                        break

                def gate_meta(g: dict, thr_net: str) -> dict:
                    thr_pad = next(p for p, n in g["inputs"].items() if n == thr_net)
                    vin_pad = next(p for p, n in g["inputs"].items() if n == vin_net)
                    return {
                        "ref": g["ref"], "out_pad": g["out_pad"],
                        "thr_pad": thr_pad, "thr_net": thr_net, "vin_pad": vin_pad,
                        "vpos_pad": g["vpos_pad"], "vneg_pad": g["vneg_pad"],
                        "vpos_net": g["vpos_net"], "vneg_net": g["vneg_net"],
                    }

                members = [g_hi["ref"], g_lo["ref"], r_top, r_mid, r_bot]
                if rpu is not None:
                    members.append(rpu)
                claimed.update(members)
                out.append(Match(
                    primitive_name=self.name,
                    anchor=PinRef(g_hi["ref"], g_hi["out_pad"]),
                    member_refs=tuple(members),
                    meta={
                        "upper": gate_meta(g_hi, thr_hi),   # THR_HI gate (top)
                        "lower": gate_meta(g_lo, thr_lo),   # THR_LO gate (bottom)
                        "r_top": r_top, "r_mid": r_mid, "r_bot": r_bot,
                        "thr_hi": thr_hi, "thr_lo": thr_lo,
                        "top_net": top_net, "gnd_net": gnd_net, "vin_net": vin_net,
                        "flag_net": flag_net,
                        "rpu": rpu, "rpu_flag_pad": rpu_flag_pad,
                        "rpu_top_net": rpu_top_net,
                    },
                ))
        return out

    # -------------------------------------------------------------------- emit
    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.power_symbols import power_symbol_for

        m = match.meta
        catalog = ctx.catalog
        up = m["upper"]
        lo = m["lower"]
        ug = ctx.part_at.get(up["ref"])
        lg = ctx.part_at.get(lo["ref"])
        if ug is None or lg is None:
            return LocalLayout()

        # Stack the two gates (KiCad default +IN-up / −IN-down pose, no mirror):
        # upper-threshold gate on top, lower-threshold gate below.
        Xg = _snap(ug.at_mm[0])
        Yu = _snap(ug.at_mm[1])
        Yl = _snap(Yu + _DY)

        def place_gate(part, ref, X, Y):
            return dataclasses.replace(part, at_mm=(X, Y), rotation_deg=0.0, mirror=None)

        ug_p = place_gate(ug, up["ref"], Xg, Yu)
        lg_p = place_gate(lg, lo["ref"], Xg, Yl)

        def pw(part, pad):
            try:
                return pin_world_position(part, pad, catalog)
            except Exception:
                return None

        ug_thr = pw(ug_p, up["thr_pad"]); ug_vin = pw(ug_p, up["vin_pad"])
        ug_out = pw(ug_p, up["out_pad"])
        lg_thr = pw(lg_p, lo["thr_pad"]); lg_vin = pw(lg_p, lo["vin_pad"])
        lg_out = pw(lg_p, lo["out_pad"])
        if None in (ug_thr, ug_vin, ug_out, lg_thr, lg_vin, lg_out):
            return LocalLayout()

        placed: dict[str, tuple[tuple[float, float], float]] = {
            up["ref"]: ((Xg, Yu), 0.0),
            lo["ref"]: ((Xg, Yl), 0.0),
        }
        wires: list[WireSeg] = []
        power_symbols: list[PowerSym] = []
        labels: list[LabelGlyph] = []

        thr_hi, thr_lo = m["thr_hi"], m["thr_lo"]
        top_net, flag_net = m["top_net"], m["flag_net"]

        # --- bias string: a vertical R column LEFT of the gate input pins -------
        col_x = _snap(min(ug_thr[0], lg_thr[0]) - _COL_GAP)
        col_cy = _snap((Yu + Yl) / 2.0)
        r_top, r_mid, r_bot = m["r_top"], m["r_mid"], m["r_bot"]
        # (net above, net below) for each leg, top→bottom.
        legs = [
            (r_top, (col_x, _snap(col_cy - _PITCH)), top_net, thr_hi),
            (r_mid, (col_x, col_cy),                 thr_hi, thr_lo),
            (r_bot, (col_x, _snap(col_cy + _PITCH)), thr_lo, m["gnd_net"]),
        ]
        up_pad_w: dict[str, tuple[float, float]] = {}
        dn_pad_w: dict[str, tuple[float, float]] = {}
        for ref, center, up_net, dn_net in legs:
            part = ctx.part_at.get(ref)
            if part is None:
                return LocalLayout()
            rot, uw, dw = self._orient_vertical(part, center, ref, up_net, dn_net,
                                                part_pads_of=self._pad_nets(ctx, ref),
                                                catalog=catalog)
            placed[ref] = (center, rot)
            up_pad_w[ref] = uw
            dn_pad_w[ref] = dw

        # VREF reference node: PWR_FLAG on R_top's top pad (undriven reference rail;
        # the serializer draws the glyph stub — no manual wire that would pierce it).
        try:
            catalog.ensure("power:PWR_FLAG")
        except Exception:
            pass
        power_symbols.append(PowerSym(at=up_pad_w[r_top], net=top_net,
                                      outward=(0.0, -1.0), lib="power:PWR_FLAG"))
        # Inter-resistor ladder segments (THR_HI between top/mid, THR_LO between mid/bot).
        wires.append(WireSeg(a=dn_pad_w[r_top], b=up_pad_w[r_mid], net=thr_hi))
        wires.append(WireSeg(a=dn_pad_w[r_mid], b=up_pad_w[r_bot], net=thr_lo))
        # R_bot down pad is GND — left to the power-symbol router (never claimed).

        # --- threshold tap legs: junction → knee → gate threshold pin ----------
        jy_hi = _snap((dn_pad_w[r_top][1] + up_pad_w[r_mid][1]) / 2.0)
        jy_lo = _snap((dn_pad_w[r_mid][1] + up_pad_w[r_bot][1]) / 2.0)
        knee_hi = _snap((col_x + ug_thr[0]) / 2.0)
        knee_lo = _snap((col_x + lg_thr[0]) / 2.0 - _GRID)   # distinct knee column
        wires.append(WireSeg(a=(col_x, jy_hi), b=(knee_hi, jy_hi), net=thr_hi))
        wires.append(WireSeg(a=(knee_hi, jy_hi), b=(knee_hi, _snap(ug_thr[1])), net=thr_hi))
        wires.append(WireSeg(a=(knee_hi, _snap(ug_thr[1])), b=ug_thr, net=thr_hi))
        wires.append(WireSeg(a=(col_x, jy_lo), b=(knee_lo, jy_lo), net=thr_lo))
        wires.append(WireSeg(a=(knee_lo, jy_lo), b=(knee_lo, _snap(lg_thr[1])), net=thr_lo))
        wires.append(WireSeg(a=(knee_lo, _snap(lg_thr[1])), b=lg_thr, net=thr_lo))

        # --- tied OUTs → shared pull-up: one vertical FLAG line on the right -----
        out_x = ug_out[0]
        wires.append(WireSeg(a=lg_out, b=ug_out, net=flag_net))   # tie the two OUTs
        rpu = m["rpu"]
        if rpu is not None:
            rpart = ctx.part_at.get(rpu)
            if rpart is not None:
                rpu_cx, rpu_cy = out_x, _snap(Yu - 12.7)
                # VCC pad UP (router glyph), FLAG pad DOWN toward the OUT tie — so
                # the FLAG wire runs in clear space below the body, never through it.
                rot, vw, fw = self._orient_vertical(
                    rpart, (rpu_cx, rpu_cy), rpu, m["rpu_top_net"], flag_net,
                    part_pads_of=self._pad_nets(ctx, rpu), catalog=catalog)
                placed[rpu] = ((rpu_cx, rpu_cy), rot)
                wires.append(WireSeg(a=ug_out, b=fw, net=flag_net))

        # --- VIN sensed signal: one short vertical bus tying the two INNER inputs -
        # VIN drives the inner input of each gate (U1 −IN / U2 +IN); a vertical bus
        # just left of those pins connects them with NO crossing of the threshold
        # tap legs (which reach the OUTER inputs, above/below this bus's y-span).
        # Owned + wired (not label-routed): the connectivity-repair pass would wire
        # two label-only VIN pins into a bus that DOES cross the tap legs. One
        # PWR_FLAG drives the net so ERC's pin_not_driven is satisfied (no source).
        vin_net = m["vin_net"]
        if None not in (ug_vin, lg_vin):
            vin_x = _snap(min(ug_vin[0], lg_vin[0]) - 6.35)
            mid_y = _snap((ug_vin[1] + lg_vin[1]) / 2.0)
            flag_at = (_snap(vin_x - 2.54), mid_y)
            wires.append(WireSeg(a=ug_vin, b=(vin_x, ug_vin[1]), net=vin_net))
            wires.append(WireSeg(a=(vin_x, ug_vin[1]), b=(vin_x, lg_vin[1]), net=vin_net))
            wires.append(WireSeg(a=(vin_x, lg_vin[1]), b=lg_vin, net=vin_net))
            # dead-end stub + a net LABEL naming VIN (the sensed external signal).
            # A label, not a PWR_FLAG: VIN has no on-sheet driver, so an
            # input-not-driven ERC warning on this interface net is expected, and a
            # label glyph (unlike a power-symbol body) is never a wire_through body.
            wires.append(WireSeg(a=(vin_x, mid_y), b=flag_at, net=vin_net))
            labels.append(LabelGlyph(at=flag_at, net=vin_net, rotation=180.0,
                                     justify="right"))

        # --- supply PWR_FLAGs (single-rail vs dual-rail) -----------------------
        # Per gate, flag a V± pin ONLY when its net has no recognised rail glyph and
        # is not ground. Single-rail (V− == GND, or V+ == VCC) → recognised → NO flag
        # (the power-symbol router owns it). Dual-rail (a bare V−/VEE net) → flag.
        for g, part in ((up, ug_p), (lo, lg_p)):
            for pad_key, net_key in (("vpos_pad", "vpos_net"), ("vneg_pad", "vneg_net")):
                pad = g.get(pad_key)
                net = g.get(net_key)
                if not pad or not net:
                    continue
                if _is_gnd(net) or power_symbol_for(net) is not None:
                    continue
                tip = pw(part, pad)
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
            labels=labels,
            power_symbols=power_symbols,
            # Own the internal threshold/flag/reference nets + the sensed VIN signal
            # (label-routed here to avoid the generic VIN bus crossing the tap legs).
            # GND and the VCC rail are LEFT to the power-symbol router.
            handled_nets=frozenset({thr_hi, thr_lo, flag_net, top_net, vin_net}),
        )

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _pad_nets(ctx, ref) -> dict[str, str]:
        """``{net_name: pad}`` for a part's pins (by net membership)."""
        out: dict[str, str] = {}
        for net in getattr(ctx.circuit, "nets", []) or []:
            for r, p in net.nodes:
                if r == ref:
                    out[net.name] = str(p)
        return out

    @staticmethod
    def _orient_vertical(part, center, ref, up_net, dn_net, part_pads_of, catalog):
        """Place ``part`` vertically (rot 0/180) so its ``up_net`` pad sits at the
        top. Pins resolved by net role. Returns (rot, up_pad_world, dn_pad_world)."""
        up_pad = part_pads_of.get(up_net)
        dn_pad = part_pads_of.get(dn_net)
        best = None
        for rot in (0.0, 180.0):
            trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                        rotation_deg=rot, mirror=None)
            try:
                uw = pin_world_position(trial, up_pad, catalog)
                dw = pin_world_position(trial, dn_pad, catalog)
            except Exception:
                continue
            score = uw[1] - dw[1]      # up pad visually higher (smaller y) is good
            if best is None or score < best[0]:
                best = (score, rot, (uw[0], uw[1]), (dw[0], dw[1]))
        if best is None:
            return 0.0, (center[0], center[1] - 3.81), (center[0], center[1] + 3.81)
        return best[1], best[2], best[3]


_window_comparator: Primitive = register(WindowComparatorPrimitive())
