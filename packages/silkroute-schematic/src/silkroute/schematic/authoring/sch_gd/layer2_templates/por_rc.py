"""por_rc motif — recognize-then-draw (motif-library sprint).

Recognizes a **power-on-reset RC**: a series ``Device:R`` from a **supply rail**
to a reset/POR node, with a shunt ``Device:C`` hanging from that node down to GND.
The R+C set the power-up time constant; the POR node drives a reset / EN input
(``nRST`` / ``POR`` / ``EN`` / ``MR`` / ``PG``). Canonical instances: MCU/PMIC
power-on-reset delay, slow-start on an enable pin, a supervisor's external
reset-delay network (research note
``design/greenfield/motif_library/research/rc_rlc_filters.md`` §2, the
"pull-up-with-bypass-cap" / referenced-pin RC that rc_lowpass deliberately
excludes — see below).

Idiomatic drawing (rail -> R -> POR node -> C -> GND, signal L->R): R horizontal,
the rail entering from the far side and a power symbol dropped on it by the
power-symbol router; ``C`` hanging vertically from the ``rail->R->POR`` node down
to a GND power symbol; the POR node continuing right into the reset/EN pin::

    +3V3 --[ R1 ]--+-- POR -> (reset/EN pin)
                   |
                  === C1
                   |
                  GND

Tier-A Primitive. It overrides the R/C positions to that canonical arrangement
(anchored to the downstream consumer's reset pin so it stays idiomatic wherever
the generic placer put the consumer), draws the short series + shunt legs as
wires, and claims only the internal POR node in ``handled_nets`` — **never GND**
and **never the rail**, both handed to the power-symbol router exactly like
``decoupler.py`` (claiming GND would regress ERC ``power_pin_not_driven``).

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **net role**, never by
hardcoded pad numbers (the series-R "POR pad" is whichever R pad lands on the
shared node; orientation is chosen so that pad faces the consumer).

**Complementary to ``rc_lowpass`` by construction.** Both are series-R +
shunt-C-to-GND; the single discriminator is the series-R's *far* net:

  * ``rc_lowpass`` is a SIGNAL-to-signal filter — guard (a) there REQUIRES the
    series-R's far (input) net to be **non-power** and bails on a rail-fed R.
  * ``por_rc`` REQUIRES that same far net to be a **supply rail** (power, non-GND)
    and additionally that the POR node drive a real consumer (a reset/EN input).

The two predicates partition the series-R + shunt-C space on rail-vs-signal
input, so neither fires on the other's fixture (verified by the cross-exclusion
tests). The research note flags exactly this: the "pull-up-with-bypass-cap"
referenced-pin RC (R to rail + C to GND on a pin) is the pattern rc_lowpass
*excludes* — and that pattern IS the power-on-reset RC this motif claims.

False-trigger guards:
  (a) the series R's far net must be a supply RAIL (power, non-GND) — this both
      separates por_rc from rc_lowpass (signal-fed) AND excludes a plain
      signal-path RC;
  (b) the shunt C must be a true shunt to GND — its far net is GND and the POR
      node is a plain (non-power) signal net (a decap's signal-side net is a
      rail, excluded by the non-power POR requirement);
  (c) the POR node must drive a real CONSUMER (a multi-pin part — the reset/EN
      input). A bare R-to-rail + C-to-GND that goes nowhere is a referenced-pin
      bypass with no reset load, not a POR network; require the consumer;
  (d) the POR node must carry exactly ONE series R and ONE shunt C and no other
      2-pin passive — an R-C-R / bias-divider ladder is a different motif, so
      this strict recognizer bails rather than mis-claiming the first R-C (a
      *resistor* to GND on the node would be a bias divider, not a shunt C).

THE MCU_RESET FAMILY (SR-386) — role-anchored variants
----------------------------------------------------
por_rc IS the ``mcu_reset`` motif: SR-386 chose to extend it (one recognizer, no
arbitration surface) rather than ship a second recognizer that fights it over
variant V1. When the POR node carries a pin whose SR-385 pin-role is ``reset``
(``sch.pin_roles`` — resolved through the symbol catalog's pin names, e.g. an
MCU's ``NRST`` / ``RSTI`` / ``~{RESET}``), a stricter role-anchored arm takes
over and recognizes four variants, emitted as ``Match.meta["variant"]``:

  v0_cap_only    shunt C alone (STM32 — NRST has an internal pull-up)
  v1_pullup_cap  rail → R → node → C → GND (AVR / RP2040 / ESP32)
  v2_button      + a momentary switch (``_SW_SYMS``) from the node to GND
  v3_supervisor  + a reset-supervisor IC's output on the node

The role-anchored arm is STRICT: every member of the POR node must be accounted
for (the series R, this shunt C, at most one button, the anchor, at most one
supervisor IC) or it declines entirely — with role data present, guessing is
worse than the generic fallback. The anchor is the reset-role pin on the
largest symbol (an MCF5213 beats a 3-pin supervisor whose RESET output carries
the same role).

Emission: v0-v2 draw the canonical run (button drop inserted between the cap's
junction and the R). v3 DECLINES to override anything: the supervisor is an IC
the cluster placer owns, so the motif cannot draw the whole node canonically —
measured (0,0,1,3) generic vs (0,0,3,4) for a positions-only half-draw whose
canonical R/C spots collide with the placed supervisor. Detection still records
``variant=v3_supervisor`` + ``supervisor_ref`` in meta/engagement for future
consumers (strap-conflict lints, supervisor-aware placement).

Byte-safety: ``pin_roles`` is empty for every part without lib pin names (the
SR-385 DON'T-FIRE contract), and no corpus fixture carries a reset-role pin name
(measured 2026-07-20: only ``bq25622_charger`` [SDA/SCL] and ``four_sided_chip``
[none] have ``_lib_symbols`` at all) — so on the entire existing corpus the
role-anchored arm never engages and the legacy arm runs byte-identically.
Known legacy quirk, deliberately preserved on the no-role path: a 2-pin
non-passive part (button, diode) on the POR node is invisible to the legacy
arm, which claims the node without wiring that part. The role-anchored arm is
where that's fixed; changing the legacy arm would re-baseline goldens for a
case no fixture exercises.
"""
from __future__ import annotations

from typing import Optional

from ..ir import LocalLayout, PinRef
from .pose_dsl import HORIZONTAL, VERTICAL, PoseFrame
from .primitive import Match, Primitive, TemplateContext, register

_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})
_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})
# Other 2-pin passives that, if found ON the POR node, mean a longer chain
# (T/pi/RL/bias-divider) — bail so we never mis-claim a multi-element network.
_OTHER_PASSIVE_SYMS = frozenset({
    "Device:L", "Device:L_Small", "Device:L_Ferrite", "Device:FerriteBead",
    "Device:Ferrite_Bead", "Device:FerriteBead_Small", "Device:Ferrite_Bead_Small",
})
# Momentary switches — the V2 manual-reset button (SR-386). Explicit allow-list
# like _R_SYMS; extend only with symbols measured on real fixtures.
_SW_SYMS = frozenset({
    "Switch:SW_Push", "Switch:SW_Push_Small", "Switch:SW_SPST",
    "Switch:SW_Push_45deg",
})


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    return (net_name.strip().upper() == "GND"
            or power_symbol_for(net_name) == "power:GND")


def _is_power(net_name: str, power_symbol_for) -> bool:
    return power_symbol_for(net_name) is not None


def _is_rail(net_name: str, power_symbol_for) -> bool:
    """A supply rail: a power net that is NOT GND (the series-R source)."""
    return (_is_power(net_name, power_symbol_for)
            and not _is_gnd(net_name, power_symbol_for))


class PorRcPrimitive:
    """Power-on-reset RC (rail -> series R -> POR node -> shunt C -> GND)."""

    name = "por_rc"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from ...sch.power_symbols import power_symbol_for

        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        parts_by_ref = {p.ref: p for p in getattr(circuit, "parts", [])}
        if not nets or not parts_by_ref:
            return []

        sym_of = {r: (ctx.symbol_of(r) or "") for r in parts_by_ref}

        # net name -> list of (ref, pad); and per-ref pin (membership) count.
        net_nodes: dict[str, list[tuple[str, str]]] = {}
        pin_count: dict[str, int] = {}
        for net in nets:
            net_nodes[net.name] = list(net.nodes)
            for ref, _pad in net.nodes:
                pin_count[ref] = pin_count.get(ref, 0) + 1

        def kind(ref: str) -> Optional[str]:
            s = sym_of.get(ref, "")
            if s in _R_SYMS:
                return "R"
            if s in _C_SYMS:
                return "C"
            if s in _OTHER_PASSIVE_SYMS:
                return "L"
            if s in _SW_SYMS:
                return "SW"
            return None

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        def sym_pins(ref: str) -> int:
            """Total pins on the part's SYMBOL (not just the wired ones) — used to
            tell a real multi-pin consumer IC from a 2-pin passive/diode."""
            try:
                return len(ctx.catalog.pin_numbers(sym_of.get(ref, "")))
            except Exception:
                return pin_count.get(ref, 0)

        out: list[Match] = []
        claimed: set[str] = set()

        # Drive off each shunt-cap candidate: a 2-pin Device:C with one pin on GND
        # and the other on a non-power POR node.
        for cref in parts_by_ref:
            if kind(cref) != "C" or not is_2pin(cref) or cref in claimed:
                continue
            cnets = nets_of(cref)
            if len(cnets) != 2:
                continue
            gnd_candidates = [n for n in cnets if _is_gnd(n, power_symbol_for)]
            por_candidates = [n for n in cnets if not _is_power(n, power_symbol_for)]
            if len(gnd_candidates) != 1 or len(por_candidates) != 1:
                continue  # guard (b): far net must be GND, POR must be signal
            gnd_net = gnd_candidates[0]
            por_net = por_candidates[0]
            if gnd_net == por_net:
                continue

            por_members = net_nodes[por_net]

            # ---- SR-386 role-anchored arm -----------------------------------
            # pin_roles is empty for every part without lib pin names (the
            # SR-385 DON'T-FIRE contract), so this fork is provably inert on
            # any spec without named-pin _lib_symbols — the legacy arm below
            # runs unchanged there.
            from silkroute.core.authoring.sch.pin_roles import pin_roles as pin_roles_of
            member_roles = {
                (mref, mpad): pin_roles_of(ctx.catalog, sym_of.get(mref), mpad)
                for mref, mpad in por_members if mref != cref
            }
            # SR-388 arbitration: a node anchored by an ANALOG_SUPPLY / VREF
            # pin is vdda_supply_filter's, even when it is shaped exactly
            # like a POR RC (rail → R → node → C → GND — the 10R/0R analog
            # feed with one cap). Role-gated ⇒ provably inert on every spec
            # without pin names (the SR-386 byte-safety argument).
            if any("analog_supply" in r or "vref" in r
                   for r in member_roles.values()):
                continue
            reset_pins = [mp for mp, roles in member_roles.items()
                          if "reset" in roles]
            if reset_pins:
                match = self._detect_role_anchored(
                    ctx, cref, por_net, gnd_net, reset_pins, por_members,
                    net_nodes, sym_of, kind, is_2pin, nets_of, sym_pins,
                    power_symbol_for, claimed)
                if match is not None:
                    claimed.update(match.member_refs)
                    out.append(match)
                continue

            # ---- legacy arm (no role data) --------------------------------
            # guard (d): the POR node may carry exactly one series R + this shunt C
            # and any number of NON-passive consumer pins. A second 2-pin passive
            # (a second R — a bias divider — an L, or another C) => a different
            # network; bail rather than mis-claim.
            r_refs = []
            extra_passive = False
            for mref, _mpad in por_members:
                if mref == cref:
                    continue
                k = kind(mref)
                if k == "R" and is_2pin(mref):
                    r_refs.append(mref)
                elif k in ("C", "L") and is_2pin(mref):
                    extra_passive = True
                elif k == "R":  # a non-2-pin R (e.g. R-array) — not a clean series R
                    extra_passive = True
            if extra_passive or len(set(r_refs)) != 1:
                continue
            rref = r_refs[0]
            if rref in claimed:
                continue

            rnets = nets_of(rref)
            if len(rnets) != 2 or por_net not in rnets:
                continue
            rail_net = next((n for n in rnets if n != por_net), None)
            if rail_net is None:
                continue
            # guard (a): the series R's far net must be a SUPPLY RAIL (power,
            # non-GND). This is the discriminator from rc_lowpass (which requires
            # the far net be a plain signal) and excludes signal-path RCs.
            if not _is_rail(rail_net, power_symbol_for):
                continue

            # guard (c): the POR node must drive a real CONSUMER — a multi-pin
            # IC (the reset/EN input), not a passive or a 2-pin discharge diode.
            # Gate on the SYMBOL pin count (>2), not net-membership (the consumer
            # may wire only its reset + GND pins here). Anchor on it.
            consumer_ref = None
            consumer_pad = None
            best_pins = 2  # strictly more than 2 symbol pins => an IC, not 2-pin
            for mref, mpad in por_members:
                if mref in (rref, cref) or kind(mref) is not None:
                    continue
                sp = sym_pins(mref)
                if sp > best_pins:
                    best_pins, consumer_ref, consumer_pad = sp, mref, mpad
            if consumer_ref is None:
                continue

            # Resolve pins by NET ROLE (never pad numbers).
            r_por_pad = next((pad for r, pad in net_nodes[por_net] if r == rref), None)
            r_rail_pad = next((pad for r, pad in net_nodes[rail_net] if r == rref), None)
            c_por_pad = next((pad for r, pad in net_nodes[por_net] if r == cref), None)
            c_gnd_pad = next((pad for r, pad in net_nodes[gnd_net] if r == cref), None)
            if None in (r_por_pad, r_rail_pad, c_por_pad, c_gnd_pad):
                continue

            claimed.update({rref, cref})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(consumer_ref, consumer_pad),
                member_refs=(rref, cref),
                meta={
                    "r_ref": rref, "c_ref": cref,
                    "r_por_pad": r_por_pad, "r_rail_pad": r_rail_pad,
                    "c_por_pad": c_por_pad, "c_gnd_pad": c_gnd_pad,
                    "por_net": por_net, "rail_net": rail_net, "gnd_net": gnd_net,
                    "consumer_ref": consumer_ref, "consumer_pad": consumer_pad,
                },
            ))
        return out

    def _detect_role_anchored(self, ctx, cref, por_net, gnd_net, reset_pins,
                              por_members, net_nodes, sym_of, kind, is_2pin,
                              nets_of, sym_pins, power_symbol_for, claimed):
        """SR-386 mcu_reset arm — the POR node carries ≥1 pin whose SR-385 role is
        ``reset``. STRICT membership: every node member must be accounted for
        (series R / this shunt C / one button / the anchor / one supervisor)
        or the arm declines — with role data present, guessing is worse than
        the generic fallback. Returns a ``Match`` or ``None``."""
        # Anchor = the reset-role pin on the largest symbol: the MCU's reset
        # INPUT, not a 3-pin supervisor's RESET output that carries the same
        # role. Deterministic tie-break on (pins, ref, pad).
        anchor_ref, anchor_pad = max(
            reset_pins, key=lambda rp: (sym_pins(rp[0]), rp[0], rp[1]))
        if sym_pins(anchor_ref) <= 2:
            return None     # a reset-role pin on a 2-pin part is not an MCU

        rref = sw_ref = supervisor_ref = supervisor_pad = None
        for mref, mpad in por_members:
            if mref in (cref, anchor_ref):
                continue
            k = kind(mref)
            if k == "R" and is_2pin(mref):
                if rref is not None and mref != rref:
                    return None          # two series Rs — a divider ladder
                rref = mref
            elif k == "SW" and is_2pin(mref):
                if sw_ref is not None and mref != sw_ref:
                    return None          # two buttons — not a reset network
                sw_ref = mref
            elif k in ("C", "L", "R", "SW"):
                return None              # extra shunt passive / R-array (guard d)
            elif sym_pins(mref) > 2:
                if supervisor_ref is not None and mref != supervisor_ref:
                    return None          # a third IC on the node — decline
                supervisor_ref, supervisor_pad = mref, mpad
            else:
                return None              # unaccounted 2-pin part (diode, …)
        if cref in claimed or (rref is not None and rref in claimed) \
                or (sw_ref is not None and sw_ref in claimed):
            return None

        rail_net = None
        r_pads: dict[str, str] = {}
        if rref is not None:
            rnets = nets_of(rref)
            if len(rnets) != 2 or por_net not in rnets:
                return None
            rail_net = next((n for n in rnets if n != por_net), None)
            # guard (a) unchanged: the pull-up must feed a supply rail.
            if rail_net is None or not _is_rail(rail_net, power_symbol_for):
                return None
            r_pads = {
                "r_por_pad": next(p for r, p in net_nodes[por_net] if r == rref),
                "r_rail_pad": next(p for r, p in net_nodes[rail_net] if r == rref),
            }

        sw_pads: dict[str, str] = {}
        if sw_ref is not None:
            swnets = nets_of(sw_ref)
            if len(swnets) != 2 or por_net not in swnets:
                return None
            sw_far = next((n for n in swnets if n != por_net), None)
            # The button shorts the reset node to ground — anything else
            # (a GPIO-driven reset, a two-stage net) is not this motif.
            if sw_far is None or not _is_gnd(sw_far, power_symbol_for):
                return None
            sw_pads = {
                "sw_por_pad": next(p for r, p in net_nodes[por_net] if r == sw_ref),
                "sw_gnd_pad": next(p for r, p in net_nodes[sw_far] if r == sw_ref),
            }

        c_por_pad = next((p for r, p in net_nodes[por_net] if r == cref), None)
        c_gnd_pad = next((p for r, p in net_nodes[gnd_net] if r == cref), None)
        if None in (c_por_pad, c_gnd_pad):
            return None

        variant = ("v3_supervisor" if supervisor_ref is not None
                   else "v2_button" if sw_ref is not None
                   else "v1_pullup_cap" if rref is not None
                   else "v0_cap_only")
        return Match(
            primitive_name=self.name,
            anchor=PinRef(anchor_ref, anchor_pad),
            member_refs=tuple(r for r in (rref, cref, sw_ref) if r is not None),
            meta={
                "variant": variant, "role_anchor": True,
                "r_ref": rref, "c_ref": cref, "sw_ref": sw_ref,
                "supervisor_ref": supervisor_ref, "supervisor_pad": supervisor_pad,
                "c_por_pad": c_por_pad, "c_gnd_pad": c_gnd_pad,
                "por_net": por_net, "rail_net": rail_net, "gnd_net": gnd_net,
                "consumer_ref": anchor_ref, "consumer_pad": anchor_pad,
                **r_pads, **sw_pads,
            },
        )

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        rref, cref = m.get("r_ref"), m["c_ref"]
        sw_ref = m.get("sw_ref")
        rpart = ctx.part_at.get(rref) if rref is not None else None
        cpart = ctx.part_at.get(cref)
        swpart = ctx.part_at.get(sw_ref) if sw_ref is not None else None
        if cpart is None or (rref is not None and rpart is None) \
                or (sw_ref is not None and swpart is None):
            return LocalLayout()

        # V3: the supervisor is an IC the cluster placer owns — the motif
        # cannot draw the whole node canonically, so it overrides NOTHING
        # (detection still records the variant + supervisor in meta/engaged).
        # Measured on the supervisor fixture: canonical R/C spots computed
        # off the MCU pin collide with wherever the placer put the supervisor
        # (lex (0,0,3,4) positions-only vs (0,0,1,3) full-decline), so the
        # generic pipeline placing AND routing everything is strictly better.
        if m.get("supervisor_ref"):
            return LocalLayout()

        # The consumer-anchored canonical drawing needs a horizontal entry pin;
        # otherwise fall back to the generic placement (no override, nothing
        # claimed) — still a safe no-op.
        frame = PoseFrame.at_pin(ctx, m["consumer_ref"], m["consumer_pad"],
                                 net=m["por_net"])
        if frame is None:
            return LocalLayout()

        # Lay out along the outward axis: node(0) .. J(aJ) [.. Jsw(aSW)] ..
        # R.por(aPOR) .. R.rail. Keep the junction well clear of the consumer's
        # pin field so the shunt cap's GND symbol doesn't crowd the consumer's
        # own GND pin glyph. The V2 button drop (SR-386) inserts between the
        # cap's junction and the R, shifting the R outward by one glyph pitch.
        a_j = 15.24          # junction where the shunt drops (clear of consumer)
        a_sw = a_j + 7.62    # button junction (V2 only)
        a_por = (a_sw if sw_ref is not None else a_j) + 6.35   # R's POR pad
        a_rc = a_por + 3.81  # R center (pin span 3.81 each side)
        j = frame.along(a_j)
        sw_j = frame.along(a_sw)

        # Pull-up R on the axis, POR pad facing the node (the rail pad
        # therefore points AWAY, to be capped by a rail power symbol).
        r_por_w = None
        if rref is not None:
            r_por_w = frame.place(rpart, rref, frame.along(a_rc),
                                  pad=m["r_por_pad"], toward=frame.node,
                                  rotations=HORIZONTAL)

        # Shunt C: drop DOWN (+Y) from J to GND, POR pad at the TOP, toward J.
        # Drop the cap deep enough that its GND symbol clears the consumer's
        # own GND pin glyph below — a shallow drop puts both GND pins at the
        # same height and the power router merges them with a wire that
        # bisects the glyph (wire_through_own_power_body).
        c_drop = frame.drop_clearing(m["consumer_ref"])
        c_por_w = frame.place(cpart, cref, frame.below(j, c_drop),
                              pad=m["c_por_pad"], toward=j,
                              rotations=VERTICAL)

        # V2 button: hangs below its own junction exactly like the cap; its
        # GND pad is a stub for the power-symbol router, same as the cap's.
        sw_por_w = None
        if sw_ref is not None:
            sw_por_w = frame.place(swpart, sw_ref, frame.below(sw_j, c_drop),
                                   pad=m["sw_por_pad"], toward=sw_j,
                                   rotations=HORIZONTAL)

        if r_por_w is not None:
            frame.wire(r_por_w, sw_j if sw_ref is not None else j)
        frame.wire(j, frame.node)
        if sw_por_w is not None:
            frame.wire(j, sw_j)
            frame.wire(sw_j, sw_por_w)
        frame.wire(j, c_por_w)
        return frame.layout()


_por_rc: Primitive = register(PorRcPrimitive())
