"""lc_output_filter motif — recognize-then-draw (motif-library sprint).

Recognizes a post-regulator **LC output filter** (research note
``design/greenfield/motif_library/research/rc_rlc_filters.md`` §5, rank 5): a
series power ``Device:L`` from a switch/input node to the output rail, with a
shunt ``Device:C`` from the output down to GND. This is the buck/boost output
stage and the standalone class-D / post-regulator ripple filter::

    VSW --[ L1 ]--+-- VOUT -> (load)
                  |
                 === C1
                  |
                 GND

Idiomatic drawing (identical SHAPE to ``rc_lowpass`` with the series R replaced
by a power inductor L): L horizontal on the L->R signal path, ``C`` hanging
vertically from the ``VSW->L->VOUT`` node down to a GND power symbol.

Tier-A Primitive, but **gated like a lever in spirit** (research §5): it fires
ONLY on a *standalone* LC filter and returns nothing when the inductor sits on a
regulator IC's switch pin — the L + output caps of a buck/boost belong to that
IC's subsystem cluster and ripping them out fights the regulator placement. The
gate is the cheap "no high-pin regulator on the SW-side net" check §5 prescribes,
so the motif is a strict no-op on every ``tps*``/``lmr*``/``lt*`` regulator
fixture. It overrides the L/C positions to the canonical arrangement (anchored to
the downstream consumer's VOUT pin), draws the short series + shunt legs as wires,
and claims only the internal ``VOUT`` node in ``handled_nets`` — **never GND**,
which it hands to the power-symbol router exactly like ``decoupler.py`` (claiming
GND would regress ERC ``power_pin_not_driven``).

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **net role**, never by
hardcoded pad numbers.

False-trigger guards (research note §5 "Not-false-trigger"):
  (a) the series element must be a power-inductor-family ``Device:L`` — NOT a
      ferrite bead (``kind=="FB"`` is the ferrite_bead_pi motif §1) and NOT a
      series ``Device:R`` (that is the rc_lowpass motif §2). This is the byte-
      identity separator from both neighbours.
  (b) the shunt C must be a clean shunt-to-GND: its far net is GND and ``VOUT``
      is a plain (non-power) signal node (a decap's signal-side net is a rail).
  (c) the SW-side (input) net must host **no regulator IC** (no non-passive part
      with pin_count >= _REG_PIN_MIN) — a buck/boost switch node carries the
      controller's SW pin, and that whole subsystem is owned elsewhere. This is
      the standalone gate.
  (d) exactly ONE shunt cap on the output side (v1); a bulk||MLCC bank or a
      second series element (a longer L-C-L / pi chain) is left to a later
      iteration rather than mis-claimed.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from .._util import dominant_consumer
from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

# Power-inductor family (NOT a ferrite bead — guard (a); the bead symbols belong
# to ferrite_bead_pi). Resolve by this set, not one spelling.
_L_SYMS = frozenset({
    "Device:L", "Device:L_Small", "Device:L_Core_Ferrite", "Device:L_Core_Iron",
})
_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})
# A ferrite bead or a series R on the same node means a different motif family;
# any 2-pin passive of these kinds on the output net (beyond the L + shunt caps)
# is a longer chain -> bail (guard (d)).
_FB_SYMS = frozenset({
    "Device:FerriteBead", "Device:FerriteBead_Small",
    "Device:Ferrite_Bead", "Device:Ferrite_Bead_Small", "Device:L_Ferrite",
})
_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})

# A part on the SW-side net with at least this many pins reads as a regulator/
# controller IC — the inductor is inside its subsystem, so the standalone gate
# bails (guard (c)). A discrete 3-pin half-bridge/FET source does NOT trip it.
_REG_PIN_MIN = 4


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    return (net_name.strip().upper() == "GND"
            or power_symbol_for(net_name) == "power:GND")


def _is_power(net_name: str, power_symbol_for) -> bool:
    return power_symbol_for(net_name) is not None


class LcOutputFilterPrimitive:
    """Standalone LC output filter (series power L + shunt C to GND) drawn idiomatically."""

    name = "lc_output_filter"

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
            if s in _L_SYMS:
                return "L"
            if s in _C_SYMS:
                return "C"
            if s in _R_SYMS:
                return "R"
            if s in _FB_SYMS:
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
                    continue  # far pin must be GND (a clean shunt-to-GND)
                rail_pad = next((pad for r, pad in net_nodes[rail_net] if r == cref), None)
                gnd_pad = next((pad for r, pad in net_nodes[gnd[0]] if r == cref), None)
                if rail_pad is None or gnd_pad is None:
                    continue
                found.append((cref, rail_pad, gnd_pad))
            return found

        out: list[Match] = []
        claimed: set[str] = set()

        # Drive off each series-inductor candidate: a 2-pin power Device:L whose
        # two nets are both non-GND, with a shunt cap to GND on exactly one side.
        for lref, lpart in parts_by_ref.items():
            if kind(lref) != "L" or not is_2pin(lref) or lref in claimed:
                continue
            lnets = nets_of(lref)
            if len(lnets) != 2:
                continue
            if any(_is_gnd(n, power_symbol_for) for n in lnets):
                continue  # the inductor sits IN the rail, not across to GND
            na, nb = lnets

            caps_a = shunt_caps_on(na, claimed | {lref})
            caps_b = shunt_caps_on(nb, claimed | {lref})
            # guard (d) v1: a shunt cap to GND on EXACTLY one side (the output).
            if bool(caps_a) == bool(caps_b):
                continue  # both sides (pi filter §6) or neither (no filter) -> not us
            if caps_a:
                out_net, in_net, out_caps = na, nb, caps_a
            else:
                out_net, in_net, out_caps = nb, na, caps_b
            if len(out_caps) != 1:
                continue  # v1: single output cap (a bank is a later iteration)

            # guard (b): VOUT must be a plain signal node (not a resolvable rail —
            # a rail-side shunt C would be a decap, and a recognised supply output
            # is owned by whatever sources the rail).
            if _is_power(out_net, power_symbol_for):
                continue

            # guard (d): the output net carries no OTHER series element — only the
            # L, the shunt cap(s), and consumers. A second series L/R/FB, or a
            # series (non-shunt) cap, means a longer L-C-L / pi chain; bail.
            other_series = False
            for mref, _mpad in net_nodes[out_net]:
                if mref == lref:
                    continue
                k = kind(mref)
                if k in ("L", "R", "FB") and is_2pin(mref):
                    other_series = True
                    break
                if k == "C" and is_2pin(mref):
                    cn = nets_of(mref)
                    if not any(_is_gnd(x, power_symbol_for) for x in cn):
                        other_series = True  # a series cap continuing the chain
                        break
            if other_series:
                continue

            # guard (c): the standalone gate — no regulator IC on the SW-side net.
            # A buck/boost switch node carries the controller's SW pin (a high-pin
            # part); that whole L+C subsystem is owned by the regulator placement.
            reg_on_sw = False
            for mref, _mpad in net_nodes[in_net]:
                if mref == lref:
                    continue
                if kind(mref) is not None and is_2pin(mref):
                    continue  # a 2-pin passive is not a controller
                if pin_count.get(mref, 0) >= _REG_PIN_MIN:
                    reg_on_sw = True
                    break
            if reg_on_sw:
                continue

            cref, c_out_pad, c_gnd_pad = out_caps[0]
            if cref in claimed:
                continue
            gnd_net = next(n for n in nets_of(cref) if _is_gnd(n, power_symbol_for))

            # Resolve inductor pins by NET ROLE (never pad numbers).
            l_out_pad = next((pad for r, pad in net_nodes[out_net] if r == lref), None)
            l_in_pad = next((pad for r, pad in net_nodes[in_net] if r == lref), None)
            if None in (l_out_pad, l_in_pad, c_out_pad, c_gnd_pad):
                continue

            # Anchor: the highest-pin-count NON-passive consumer sitting on VOUT
            # (the load the filter feeds). May be None for a pure 2-port LC.
            # Shared helper (SR-407 step 3) — was one of three identical copies.
            _cons = dominant_consumer(
                net_nodes[out_net], pin_count, exclude=(lref, cref),
                is_passive=lambda r: kind(r) is not None and is_2pin(r))
            consumer_ref, consumer_pad = _cons if _cons else (None, None)

            claimed.update({lref, cref})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(consumer_ref or lref, consumer_pad or l_out_pad),
                member_refs=(lref, cref),
                meta={
                    "l_ref": lref, "c_ref": cref,
                    "l_out_pad": l_out_pad, "l_in_pad": l_in_pad,
                    "c_out_pad": c_out_pad, "c_gnd_pad": c_gnd_pad,
                    "out_net": out_net, "in_net": in_net, "gnd_net": gnd_net,
                    "consumer_ref": consumer_ref, "consumer_pad": consumer_pad,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        lref, cref = m["l_ref"], m["c_ref"]
        lpart = ctx.part_at.get(lref)
        cpart = ctx.part_at.get(cref)
        if lpart is None or cpart is None:
            return LocalLayout()

        consumer_ref, consumer_pad = m["consumer_ref"], m["consumer_pad"]
        # The consumer-anchored canonical drawing needs a horizontal entry pin.
        node = None
        outward = (-1.0, 0.0)
        if consumer_ref is not None:
            node = ctx.pin_world(consumer_ref, consumer_pad)
            from ...sch.geometry import pin_outward_unit
            cons = ctx.part_at.get(consumer_ref)
            if node is not None and cons is not None:
                try:
                    ox, oy = pin_outward_unit(cons, consumer_pad, ctx.catalog)
                except Exception:
                    ox, oy = -1.0, 0.0
                outward = (1.0 if ox >= 0 else -1.0, 0.0) if abs(ox) >= abs(oy) \
                    else (0.0, 1.0 if oy >= 0 else -1.0)
        if node is None or abs(outward[0]) < abs(outward[1]):
            # No consumer, or a vertical entry pin: fall back to the generic
            # placement (no override, nothing claimed) — a safe no-op.
            return LocalLayout()

        nx, ny = _snap(node[0]), _snap(node[1])
        ox = outward[0]  # +/-1, horizontal

        # Lay out along the outward axis: node(0) .. J(aJ) .. L.out(aOUT) .. L.in.
        # Keep the junction well clear of the consumer's pin field so the shunt
        # cap's GND symbol doesn't crowd the consumer's own GND pin glyph.
        a_j = 15.24          # junction where the shunt drops (clear of consumer)
        a_out = a_j + 6.35   # L's OUTPUT pad
        a_lc = a_out + 3.81  # L center (pin span 3.81 each side)

        jx, jy = _snap(nx + ox * a_j), ny
        l_cx, l_cy = _snap(nx + ox * a_lc), ny

        # Choose L rotation (horizontal: 90 or 270) so its OUTPUT pad faces the node.
        l_out_pad, l_in_pad = m["l_out_pad"], m["l_in_pad"]
        l_rot, l_out_w = self._orient(lpart, (l_cx, l_cy), l_out_pad, (nx, ny),
                                      (90.0, 270.0), ctx.catalog)

        # Shunt C: drop DOWN (+Y) from J to GND. Center below J; choose rotation
        # (vertical: 0 or 180) so its VOUT pad sits at the TOP, toward J. Pull the
        # cap up TIGHT so its top pad lands on the junction row (zero stub) — a
        # compact ``+--=== C1`` tap, matching rc_lowpass's shunt leg. The junction
        # jx sits 15.24 mm off the consumer's pin column, so the shunt's GND glyph
        # never shares an X with the consumer's own GND pin glyph.
        c_drop = 3.81  # Device:C half-height -> top pad on the junction row
        c_cx = jx
        c_cy = _snap(jy + c_drop)
        c_out_pad, c_gnd_pad = m["c_out_pad"], m["c_gnd_pad"]
        c_rot, c_top_w = self._orient(cpart, (c_cx, c_cy), c_out_pad, (jx, jy),
                                      (0.0, 180.0), ctx.catalog)

        out_net = m["out_net"]
        wires = [
            WireSeg(a=(l_out_w[0], l_out_w[1]), b=(jx, jy), net=out_net),
            WireSeg(a=(jx, jy), b=(nx, ny), net=out_net),
            WireSeg(a=(jx, jy), b=(c_top_w[0], c_top_w[1]), net=out_net),
        ]

        # INPUT rail label (VSW): emit it OURSELVES at the inductor's input pin so
        # its text grows OUTWARD (rotation 180 → leftward, away from the L body).
        # Left to the generic router the label lands at rotation 0 with its text
        # running straight over the inductor squiggle (the eyeball defect). Anchor
        # stays coincident with the pin (ERC-clean, no stub); claiming in_net stops
        # the generic router from stubbing a second label on the same pin.
        in_net = m["in_net"]
        from ...sch.geometry import pin_world_position
        l_in_w = pin_world_position(
            dataclasses.replace(lpart, at_mm=(l_cx, l_cy), rotation_deg=l_rot),
            l_in_pad, ctx.catalog)
        labels = [LabelGlyph(at=(l_in_w[0], l_in_w[1]), net=in_net,
                             rotation=180.0, justify="right", is_port=True)]

        return LocalLayout(
            placed_parts={
                lref: ((l_cx, l_cy), l_rot),
                cref: ((c_cx, c_cy), c_rot),
            },
            wires=wires,
            labels=labels,
            handled_nets=frozenset({out_net, in_net}),
        )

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


_lc_output_filter: Primitive = register(LcOutputFilterPrimitive())
