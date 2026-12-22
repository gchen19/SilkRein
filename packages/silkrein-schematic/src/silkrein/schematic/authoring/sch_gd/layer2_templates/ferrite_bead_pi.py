"""ferrite_bead_pi motif — recognize-then-draw (motif-library sprint).

Recognizes the general **C–L–C pi filter** (research note
``design/greenfield/motif_library/research/rc_rlc_filters.md`` §6, ranked #6),
of which the ferrite-bead supply filter (§1, ranked #1) is the special case: a
series element on the signal/supply rail with a shunt bypass cap to GND on EACH
side. The series element may be a **ferrite bead** (``Device:FerriteBead`` etc.
— the canonical "quiet rail" filter feeding an analog/ADC/PLL/RF supply pin) or
a **plain inductor** (``Device:L``/``Device:L_Small`` — the RF/EMI π). Both are
drawn with the same canonical π geometry; the module keeps its historical
``ferrite_bead_pi`` name (the golden depends on it) even though it now covers
the whole §6 π family.

Idiomatic drawing (the textbook pi): the bead horizontal on the L->R rail, a
shunt cap dropped vertically to a GND power symbol under EACH rail node::

    RAIL_IN --+--[ FB1 ]--+-- RAIL_OUT -> (consumer)
              |           |
             === C1      === C2
              |           |
             GND         GND

Tier-A Primitive. It overrides the bead + two cap positions to that canonical
arrangement (anchored to the downstream consumer's RAIL_OUT pin so it stays
idiomatic wherever the generic placer put the consumer), draws the short
series + shunt legs as wires, and claims only the internal SIGNAL rail node(s)
in ``handled_nets`` — **never GND** (handed to the power-symbol router exactly
like ``decoupler.py``; claiming GND regresses ERC ``power_pin_not_driven``).
A *recognised* supply rail (one ``power_symbol_for`` resolves, e.g. ``+3V3``)
is likewise left UNCLAIMED so the generic power router keeps its rail glyph +
PWR_FLAG; the motif only owns the bead↔consumer geometry the generic placer
can't reconstruct.

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **net role**, never by
hardcoded pad numbers, and the bead lib_id is resolved via the catalog (a
bead-family symbol — ``Device:FerriteBead`` resolves in this KiCad install, the
underscore ``Device:Ferrite_Bead`` does not), never a single hardcoded spelling.

False-trigger guards (research note §1/§6 "Not-false-trigger"):
  (a) the series element must be a ferrite bead (``_FB_SYMS``) OR a plain
      inductor (``_L_SYMS`` = ``Device:L``/``Device:L_Small``) — NOT a series
      ``Device:R`` and NOT a power-inductor Core symbol. The old "bead-only"
      form of this guard is REPLACED by guard (c) as the disjointness contract:
      what separates a π from the LC output filter (§5, a series ``Device:L`` on
      a switch node with ONE shunt cap) and from every buck-inductor fixture is
      the **two** shunt caps (one each side, guard (c)), NOT the symbol — an
      inductor with a cap on only one side is an LC filter, not a π, and is left
      to ``lc_output_filter``. (Verified byte-safe: no corpus inductor carries a
      shunt cap to GND on BOTH of its nets.)
  (b) a *plain decap pair* on a rail has no series element — require the bead/L,
      so
      the decap fixtures (mcu_quad_decoupling, dual_ldo_power_tree) never fire.
  (c) require a shunt cap to GND on EACH side of the bead — a bare series bead
      with no filter cap is not this motif.
  (d) both of the bead's nets must be non-GND (it sits IN the rail, not across
      to ground).
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})
# Ferrite-bead family. Resolve the bead by this symbol set, not one hardcoded
# spelling: KiCad ships camelCase Device:FerriteBead[_Small] and (historically)
# underscore Device:Ferrite_Bead* + Device:L_Ferrite; the installed catalog
# decides which exists.
_FB_SYMS = frozenset({
    "Device:FerriteBead", "Device:FerriteBead_Small",
    "Device:Ferrite_Bead", "Device:Ferrite_Bead_Small",
    "Device:L_Ferrite",
})
# Plain inductors (§6 C–L–C π). Added to the series-element set so a plain-L π is
# recognized too; disjointness from the LC output filter / buck inductors is kept
# by guard (c) (a shunt cap on BOTH sides), not by excluding L. A series
# ``Device:R`` (damped π, §6) is intentionally NOT accepted here — R is too common
# (pull-ups, dividers, terminations) to relax onto without a dedicated fixture, so
# it stays out of the byte-identity-critical series set.
_L_SYMS = frozenset({"Device:L", "Device:L_Small"})
# The full series-element set the π accepts (bead OR plain inductor).
_SERIES_SYMS = _FB_SYMS | _L_SYMS


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    return (net_name.strip().upper() == "GND"
            or power_symbol_for(net_name) == "power:GND")


def _is_power(net_name: str, power_symbol_for) -> bool:
    return power_symbol_for(net_name) is not None


class FerriteBeadPiPrimitive:
    """C–L–C pi filter (series bead OR inductor + a shunt cap to GND each side)."""

    name = "ferrite_bead_pi"

    def detect(self, ctx: TemplateContext) -> list[Match]:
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
            # "FB" tags the series element — a ferrite bead OR a plain inductor
            # (both draw as the π's horizontal series bar; see guard (a)).
            if s in _SERIES_SYMS:
                return "FB"
            return None

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def shunt_caps_on(rail_net: str, exclude: set[str]) -> list[tuple[str, str, str]]:
            """``(cap_ref, cap_rail_pad, cap_gnd_pad)`` for every 2-pin Device:C
            with one pin on ``rail_net`` and the other on GND."""
            found = []
            for cref, _cpad in net_nodes[rail_net]:
                if cref in exclude or kind(cref) != "C" or not is_2pin(cref):
                    continue
                cnets = nets_of(cref)
                if len(cnets) != 2 or rail_net not in cnets:
                    continue
                gnd = [n for n in cnets if _is_gnd(n, power_symbol_for)]
                other = [n for n in cnets if n != rail_net]
                if len(gnd) != 1 or other != gnd:
                    continue  # the far pin must be GND (a clean shunt-to-GND)
                rail_pad = next((pad for r, pad in net_nodes[rail_net] if r == cref), None)
                gnd_pad = next((pad for r, pad in net_nodes[gnd[0]] if r == cref), None)
                if rail_pad is None or gnd_pad is None:
                    continue
                found.append((cref, rail_pad, gnd_pad))
            return found

        out: list[Match] = []
        claimed: set[str] = set()

        for fref, fpart in parts_by_ref.items():
            if kind(fref) != "FB" or not is_2pin(fref) or fref in claimed:
                continue
            fnets = nets_of(fref)
            if len(fnets) != 2:
                continue
            # guard (d): the bead sits in the rail — neither end is GND.
            if any(_is_gnd(n, power_symbol_for) for n in fnets):
                continue
            na, nb = fnets

            caps_a = shunt_caps_on(na, claimed)
            caps_b = shunt_caps_on(nb, claimed)
            # guard (c): a shunt cap to GND on EACH side. v1 = exactly one per side
            # (the canonical pi); a bulk||MLCC bank or a bare series bead is left
            # to a later iteration rather than mis-claimed.
            if len(caps_a) != 1 or len(caps_b) != 1:
                continue
            gnd_net = next(n for n in nets_of(caps_a[0][0]) if _is_gnd(n, power_symbol_for))

            # Pick the OUTPUT side = the rail carrying a non-passive consumer (the
            # ADC/IC the filter feeds); the other is the INPUT side. Resolve by
            # role (a non-passive member), not pad numbers. Tie-break: a
            # non-power rail makes the cleaner claimable OUTPUT node.
            def consumer_on(rail: str) -> Optional[tuple[str, str]]:
                best = None
                best_pc = 0
                for r, pad in net_nodes[rail]:
                    if r == fref or kind(r) is not None:
                        continue  # the bead or a passive — not a consumer
                    pc = pin_count.get(r, 0)
                    if pc > best_pc:
                        best_pc, best = pc, (r, pad)
                return best

            cons_a, cons_b = consumer_on(na), consumer_on(nb)
            if cons_b is not None or (cons_a is None and not _is_power(na, power_symbol_for)):
                # output = nb (it has a consumer, or na is the recognised supply)
                in_net, out_net = na, nb
                cons = cons_b
                cap_in, cap_out = caps_a[0], caps_b[0]
            else:
                in_net, out_net = nb, na
                cons = cons_a
                cap_in, cap_out = caps_b[0], caps_a[0]

            consumer_ref = cons[0] if cons else None
            consumer_pad = cons[1] if cons else None

            f_in_pad = next((pad for r, pad in net_nodes[in_net] if r == fref), None)
            f_out_pad = next((pad for r, pad in net_nodes[out_net] if r == fref), None)
            if f_in_pad is None or f_out_pad is None:
                continue

            cin_ref, cin_rail_pad, cin_gnd_pad = cap_in
            cout_ref, cout_rail_pad, cout_gnd_pad = cap_out

            claimed.update({fref, cin_ref, cout_ref})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(consumer_ref or fref, consumer_pad or f_out_pad),
                member_refs=(fref, cin_ref, cout_ref),
                meta={
                    "fb_ref": fref, "cin_ref": cin_ref, "cout_ref": cout_ref,
                    "f_in_pad": f_in_pad, "f_out_pad": f_out_pad,
                    "cin_rail_pad": cin_rail_pad, "cin_gnd_pad": cin_gnd_pad,
                    "cout_rail_pad": cout_rail_pad, "cout_gnd_pad": cout_gnd_pad,
                    "in_net": in_net, "out_net": out_net, "gnd_net": gnd_net,
                    "in_is_power": _is_power(in_net, power_symbol_for),
                    "out_is_power": _is_power(out_net, power_symbol_for),
                    "consumer_ref": consumer_ref, "consumer_pad": consumer_pad,
                    # A PLAIN-inductor π (§6 RF/EMI C–L–C, e.g. the pi_filter
                    # fixture) draws as the textbook TOP-BRIDGE (L across the two
                    # shunt-cap tops on the consumer row, output straight in). A
                    # ferrite-BEAD supply π keeps the drop-row layout (its rail
                    # glyph/title strip needs the clearance above the bead).
                    "series_is_plain_l": sym_of.get(fref, "") in _L_SYMS,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.geometry import pin_outward_unit

        m = match.meta
        fref, cin_ref, cout_ref = m["fb_ref"], m["cin_ref"], m["cout_ref"]
        fpart = ctx.part_at.get(fref)
        cin_part = ctx.part_at.get(cin_ref)
        cout_part = ctx.part_at.get(cout_ref)
        if fpart is None or cin_part is None or cout_part is None:
            return LocalLayout()

        consumer_ref, consumer_pad = m["consumer_ref"], m["consumer_pad"]

        # Anchor on the consumer's OUT pin so the pi reads INTO it, with the rail
        # entering opposite the consumer body (outward). Fall back to a no-op if
        # there's no consumer or its entry pin is vertical (we draw horizontally).
        node = None
        outward = (-1.0, 0.0)
        if consumer_ref is not None:
            node = ctx.pin_world(consumer_ref, consumer_pad)
            cons = ctx.part_at.get(consumer_ref)
            if node is not None and cons is not None:
                try:
                    ox, oy = pin_outward_unit(cons, consumer_pad, ctx.catalog)
                except Exception:
                    ox, oy = -1.0, 0.0
                outward = (1.0 if ox >= 0 else -1.0, 0.0) if abs(ox) >= abs(oy) \
                    else (0.0, 1.0 if oy >= 0 else -1.0)
        if node is None or abs(outward[0]) < abs(outward[1]):
            return LocalLayout()

        nx, ny = _snap(node[0]), _snap(node[1])
        ox = outward[0]  # +/-1, horizontal — points from consumer toward RAIL_IN

        # A PLAIN-inductor π (§6 RF/EMI, pi_filter): draw the textbook TOP-BRIDGE —
        # the L sits horizontally ON the consumer's row spanning the two shunt-cap
        # TOP nodes, each cap hangs straight down to GND, and the OUTPUT runs
        # straight right into the consumer. No dropped row / up-jog / staggered
        # caps (the ferrite-bead supply layout below); those exist to clear a rail
        # glyph + title strip a plain RF π has neither of.
        if m.get("series_is_plain_l"):
            return self._emit_top_bridge(match, ctx, fpart, cin_part, cout_part,
                                         nx, ny, ox)

        # Drop the rail ROW one grid step below the consumer's entry pin and route
        # the OUTPUT leg up-then-into the pin (an L). This frees the strip directly
        # above the bead — where the subsystem title sits AND where a recognised
        # supply rail's glyph renders (the glyph draws ABOVE its pin). Keep the bead
        # well LEFT of the consumer so the cap GND glyphs drop into open space, away
        # from the consumer's own GND-pin glyph column.
        a_out = 20.32            # bead OUTPUT pin (clear of consumer)
        a_in = a_out + 7.62      # bead INPUT pin (one bead span further out)
        row_y = _snap(ny + 8.89)  # rail row, below the consumer pin / title strip
        fb_cx = _snap(nx + ox * (a_out + a_in) / 2.0)
        fb_cy = row_y

        # Bead horizontal: choose rotation (90/270) so its OUT pad faces the
        # consumer. Both rail nodes ARE the bead's two pin tips — the shunt caps
        # drop straight down from them, so the caps sit adjacent to the bead
        # (minimising the critical_attach parasitic distance).
        fb_rot, fb_out_w = self._orient(fpart, (fb_cx, fb_cy), m["f_out_pad"],
                                        (nx, row_y), (90.0, 270.0), ctx.catalog)
        fb_in_w = self._pin_at(fpart, (fb_cx, fb_cy), fb_rot, m["f_in_pad"],
                               ctx.catalog) or (fb_cx, fb_cy)
        out_px, out_py = _snap(fb_out_w[0]), _snap(fb_out_w[1])
        in_px, in_py = _snap(fb_in_w[0]), _snap(fb_in_w[1])

        # Drop each shunt cap straight DOWN (+Y) from its bead pin, the two at
        # STAGGERED depths. Staggering keeps the two cap GND glyphs (+ the
        # consumer's GND pin glyph) off a single horizontal line: the
        # dense_anchor_cluster HARD only fires on anchors stacked within a ≤2 mm
        # narrow axis, so a >2 mm depth offset reads as a deliberately-spread
        # cluster (boundary_score._escalate_stacked_annotations). Both drops stay
        # short so each cap is adjacent to the bead (critical_attach).
        cout_cx, cout_cy = out_px, _snap(out_py + 7.62)
        cout_rot, cout_top_w = self._orient(cout_part, (cout_cx, cout_cy),
                                            m["cout_rail_pad"], (out_px, out_py),
                                            (0.0, 180.0), ctx.catalog)
        cin_cx, cin_cy = in_px, _snap(in_py + 11.43)
        cin_rot, cin_top_w = self._orient(cin_part, (cin_cx, cin_cy),
                                          m["cin_rail_pad"], (in_px, in_py),
                                          (0.0, 180.0), ctx.catalog)

        out_net, in_net = m["out_net"], m["in_net"]
        placed = {
            fref: ((fb_cx, fb_cy), fb_rot),
            cout_ref: ((cout_cx, cout_cy), cout_rot),
            cin_ref: ((cin_cx, cin_cy), cin_rot),
        }
        wires: list[WireSeg] = []
        power_symbols = []
        handled: set[str] = set()

        # Each rail node is fully owned: claim it, draw the shunt leg (bead pin ->
        # cap top), the consumer leg (bead pin -> consumer, on the OUTPUT side), and
        # — for a recognised supply rail (+3V3) whose auto rail glyph is suppressed
        # once the net is template-owned — emit ONE rail power symbol stubbing along
        # the rail away from the bead. GND is NEVER claimed: the two cap GND pins get
        # their glyphs from the power-symbol router (decoupler.py pattern).
        # OUTPUT side: bead.out -> up -> consumer pin (L), + bead.out -> C_out.top.
        wires += [
            WireSeg(a=(out_px, out_py), b=(out_px, ny), net=out_net),
            WireSeg(a=(out_px, ny), b=(nx, ny), net=out_net),
            WireSeg(a=(out_px, out_py), b=(cout_top_w[0], cout_top_w[1]), net=out_net),
        ]
        handled.add(out_net)
        # INPUT side: bead.in -> C_in.top.
        wires.append(
            WireSeg(a=(in_px, in_py), b=(cin_top_w[0], cin_top_w[1]), net=in_net))
        handled.add(in_net)

        if m["out_is_power"]:
            power_symbols.append(self._rail_sym(out_net, (out_px, out_py), -ox))
        if m["in_is_power"]:
            power_symbols.append(self._rail_sym(in_net, (in_px, in_py), ox))

        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset(handled),
        )

    def _emit_top_bridge(self, match: Match, ctx: TemplateContext,
                         fpart, cin_part, cout_part,
                         nx: float, ny: float, ox: float) -> LocalLayout:
        """Textbook π for a PLAIN inductor: L horizontal ON the consumer row across
        the two shunt-cap TOP nodes, each cap dropping straight to GND, OUTPUT
        running straight into the consumer. (See emit() for why the bead form
        keeps the dropped-row layout instead.)"""
        m = match.meta
        fref, cin_ref, cout_ref = m["fb_ref"], m["cin_ref"], m["cout_ref"]

        row_y = ny
        a_out = 15.24                          # Cout / L-output column (clear of consumer)
        out_px = _snap(nx + ox * a_out)
        in_px = _snap(nx + ox * (a_out + 7.62))  # Cin / L-input column (one L span further)
        fb_cx = _snap((out_px + in_px) / 2.0)
        fb_cy = row_y

        # L horizontal (rot 90/270): OUT pad toward the consumer; IN pad the other
        # way. The two pin tips ARE the two rail nodes — a cap hangs under each.
        fb_rot, fb_out_w = self._orient(fpart, (fb_cx, fb_cy), m["f_out_pad"],
                                        (nx, row_y), (90.0, 270.0), ctx.catalog)
        fb_in_w = self._pin_at(fpart, (fb_cx, fb_cy), fb_rot, m["f_in_pad"],
                               ctx.catalog) or (in_px, row_y)
        out_x = _snap(fb_out_w[0])
        in_x = _snap(fb_in_w[0])

        # Both caps drop the SAME short depth (no stagger): the two GND glyphs sit a
        # full L-span (7.62 mm) apart in x, well clear of the ≤2 mm narrow-axis the
        # dense_anchor_cluster HARD keys on.
        cap_cy = _snap(row_y + 7.62)
        cout_rot, cout_top_w = self._orient(cout_part, (out_x, cap_cy),
                                            m["cout_rail_pad"], (out_x, row_y),
                                            (0.0, 180.0), ctx.catalog)
        cin_rot, cin_top_w = self._orient(cin_part, (in_x, cap_cy),
                                          m["cin_rail_pad"], (in_x, row_y),
                                          (0.0, 180.0), ctx.catalog)

        out_net, in_net = m["out_net"], m["in_net"]
        placed = {
            fref: ((fb_cx, fb_cy), fb_rot),
            cout_ref: ((out_x, cap_cy), cout_rot),
            cin_ref: ((in_x, cap_cy), cin_rot),
        }
        wires = [
            WireSeg(a=(out_x, row_y), b=(nx, ny), net=out_net),                       # output straight in
            WireSeg(a=(out_x, row_y), b=(cout_top_w[0], cout_top_w[1]), net=out_net),  # Cout leg
            WireSeg(a=(in_x, row_y), b=(cin_top_w[0], cin_top_w[1]), net=in_net),      # Cin leg
        ]
        power_symbols = []
        if m["out_is_power"]:
            power_symbols.append(self._rail_sym(out_net, (out_x, row_y), -ox))
        if m["in_is_power"]:
            power_symbols.append(self._rail_sym(in_net, (in_x, row_y), ox))
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            power_symbols=power_symbols,
            handled_nets=frozenset({out_net, in_net}),
        )

    @staticmethod
    def _rail_sym(net: str, at, ox: float):
        """A rail power symbol (its own glyph) feeding ``at`` along the rail.
        ``ox`` points outward along the rail, away from the bead, so the keepout
        placer stubs the glyph into open space."""
        from ..ir import PowerSym
        return PowerSym(at=(at[0], at[1]), net=net, outward=(ox, 0.0))

    @staticmethod
    def _pin_at(part, center, rot, pad, catalog):
        from ...sch.geometry import pin_world_position
        trial = dataclasses.replace(part, at_mm=(center[0], center[1]),
                                    rotation_deg=rot)
        try:
            return pin_world_position(trial, pad, catalog)
        except Exception:
            return None

    @staticmethod
    def _orient(part, center, role_pad, target, rotations, catalog):
        """Place ``part`` at ``center`` with whichever rotation in ``rotations``
        puts ``role_pad`` nearest ``target``. Returns (rotation, role_pad_world).
        Pins resolved by role — orientation, not pad number, carries the intent."""
        from ...sch.geometry import pin_world_position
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
                best = (d, rot, pw)
        if best is None:
            return rotations[0], center
        return best[1], (best[2][0], best[2][1])


_ferrite_bead_pi: Primitive = register(FerriteBeadPiPrimitive())
