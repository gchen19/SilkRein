"""rc_lowpass motif — recognize-then-draw (motif-library sprint).

Recognizes a first-order RC low-pass filter: a series ``Device:R`` on the signal
path between an input node and an internal node ``MID``, with a shunt ``Device:C``
hanging from ``MID`` down to GND. The canonical instances are ADC anti-alias /
input filters, EN/RESET/PG de-bounce, PWM-to-analog reconstruction, and
reference-pin filtering (research note
``design/greenfield/motif_library/research/rc_rlc_filters.md`` §2).

Idiomatic drawing (the textbook layout): R horizontal on the L->R signal path,
``C`` hanging vertically from the ``IN->R->MID`` node down to a GND power symbol::

    IN --[ R1 ]--+-- MID -> (consumer)
                 |
                === C1
                 |
                GND

Tier-A Primitive. It overrides the R/C positions to that canonical arrangement
(anchored to the downstream consumer's MID pin so it stays idiomatic wherever the
generic placer put the consumer), draws the short series + shunt legs as wires,
and claims only the internal ``MID`` node in ``handled_nets`` — **never GND**,
which it hands to the power-symbol router exactly like ``decoupler.py`` (claiming
GND would regress ERC ``power_pin_not_driven``).

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **net role**, never by
hardcoded pad numbers (the series-R "MID pad" is whichever R pad lands on the
shared node; orientation is chosen so that pad faces the consumer).

False-trigger guards (research note §2 "Not-false-trigger"):
  (a) the series R must not be a pull-up/pull-down — BOTH its nets must be
      non-power (a pull-up's far net is a rail);
  (b) the shunt C must not be a decap — its far net must be GND and ``MID`` must
      be a plain signal net (a decap's signal-side net is a power rail);
  (c) ``MID`` must be non-power (gates out supply-filter / referenced-pin RCs);
  (d) ``MID`` must carry exactly ONE series R and ONE shunt C and no other 2-pin
      passive — an R-C-R / C-on-MID ladder is a T/pi chain (a different motif),
      so this first-order recognizer bails rather than mis-claiming the first R-C.
  (e) op-amp BOOTSTRAP (Sallen-Key second stage): when MID is an op-amp's +IN
      and the series R's far node carries a C returning to that op-amp's OUT
      (the C1 bootstrap — the Sallen-Key signature), this R/C pair is the +IN
      stage of a 2R/2C Sallen-Key ladder. ``opamp_sallen_key`` owns the WHOLE
      +IN network there (R2/C2 placement + wiring + the net claim); declining
      here makes the two primitives registration-order-independent (#111a —
      previously sallen_key was merely registered after this one and deferred
      its +IN sub-network here).
  (g) a CRYSTAL pin on ``MID`` (#56): the C is one of its load caps, and the R is
      the feedback resistor across it (``kit`` R125 + C107 at Y101, ``interf_u``
      R1 + C2 at X1) or a damping R the oscillator detector did not take. No
      filter ends on a crystal, so this holds whether or not the oscillator
      motif fires.
"""
from __future__ import annotations

from typing import Optional

from silkroute.core.authoring.sch.net_roles import rail_role

from ...sch.crystal_predicate import is_crystal
from ...sch.oscillator_template import detect_oscillator_motifs
from .._util import dominant_consumer
from ..ir import LocalLayout, PinRef
from .pose_dsl import HORIZONTAL, VERTICAL, PoseFrame
from .primitive import Match, Primitive, TemplateContext, register

_R_SYMS = frozenset({"Device:R", "Device:R_Small", "Device:R_US"})
_C_SYMS = frozenset({"Device:C", "Device:C_Small", "Device:C_Polarized"})
# Other 2-pin passives that, if found ON the MID node, mean a longer chain
# (T/pi/RL) — bail so we never mis-claim a multi-element filter as first-order.
_OTHER_PASSIVE_SYMS = frozenset({
    "Device:L", "Device:L_Small", "Device:L_Ferrite", "Device:FerriteBead",
    "Device:Ferrite_Bead", "Device:FerriteBead_Small", "Device:Ferrite_Bead_Small",
})


def _is_gnd(net_name: str, power_symbol_for) -> bool:
    return (net_name.strip().upper() == "GND"
            or power_symbol_for(net_name) == "power:GND")


def _is_power(net_name: str, power_symbol_for) -> bool:
    """Is this a supply rail? (SR-407 step 4)

    Widened from ``power_symbol_for`` — a 10-name GLYPH table — to the shared
    classifier. The glyph table misses 89% of the vendor-extracted fixtures' net
    names, so guards (a) and (c) below were inert on exactly the boards that need
    them. Measured consequence: on ``max38641`` and ``tlv70033`` this motif
    matched ``mid_net='VIN'``/``in_net='EN'`` — the input bulk cap plus the EN
    pull-up posed as an anti-alias filter.

    Scoped DELIBERATELY to this module. ``fb_divider``'s top-leg discriminator is
    ``not power_symbol_for(far)`` and its top net IS ``VOUT``, so making that call
    site rail-aware would delete every fb_divider match on the corpus (see the
    MIGRATION LANDMINE in ``sch/net_roles.py``). Each guard has to be read for
    which question it was asking; this one asks "is it a rail", so it moves."""
    from silkroute.core.authoring.sch.net_roles import is_power_net
    return is_power_net(net_name) or power_symbol_for(net_name) is not None


class RcLowpassPrimitive:
    """First-order RC low-pass (series R + shunt C to GND) drawn idiomatically."""

    name = "rc_lowpass"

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
            return None

        def is_2pin(ref: str) -> bool:
            return pin_count.get(ref, 0) == 2

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        out: list[Match] = []
        claimed: set[str] = set()
        damp_rs = {mo.damp_r_ref for mo in detect_oscillator_motifs(circuit, ctx.catalog)}
        crystals = {r for r, p in parts_by_ref.items()
                    if pin_count.get(r, 0) <= 4       # an ``X1`` connector is no crystal
                    and is_crystal(r, sym_of[r], getattr(p, "value", None))}

        # Drive off each shunt-cap candidate: a 2-pin Device:C with one pin on GND
        # and the other on a non-power signal node MID.
        for cref, cpart in parts_by_ref.items():
            if kind(cref) != "C" or not is_2pin(cref) or cref in claimed:
                continue
            cnets = nets_of(cref)
            if len(cnets) != 2:
                continue
            gnd_candidates = [n for n in cnets if _is_gnd(n, power_symbol_for)]
            mid_candidates = [n for n in cnets if not _is_power(n, power_symbol_for)]
            if len(gnd_candidates) != 1 or len(mid_candidates) != 1:
                continue  # guard (b)/(c): far net must be GND, MID must be signal
            gnd_net = gnd_candidates[0]
            mid_net = mid_candidates[0]
            if gnd_net == mid_net:
                continue

            mid_members = net_nodes[mid_net]
            # guard (g) (#56): a load cap at a crystal pin is no filter's shunt C.
            if any(r in crystals for r, _p in mid_members):
                continue
            # guard (d): the MID node may carry exactly one series R + this shunt C
            # and any number of NON-passive consumer pins. A second 2-pin passive
            # (a second R, an L, or another C) => a longer chain; bail.
            r_refs = []
            extra_passive = False
            for mref, _mpad in mid_members:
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
            # guard (f) (SR-3000): a crystal's series damping R and its load cap
            # have this shape too (RP2040 XOUT -> 1k -> XTAL_R -> 15p -> GND);
            # the oscillator motif owns both.
            if rref in damp_rs:
                continue

            rnets = nets_of(rref)
            if len(rnets) != 2 or mid_net not in rnets:
                continue
            in_net = next((n for n in rnets if n != mid_net), None)
            if in_net is None:
                continue
            # guard (a): a pull-up/pull-down has its far net on a rail. The series
            # R's input net must be a plain signal net (non-power, non-GND).
            if _is_power(in_net, power_symbol_for) or _is_gnd(in_net, power_symbol_for):
                continue
            # guard (e) — RECIPROCAL of compensation_network (SR-405). A regulator's
            # type-II loop compensation is `COMP -> Rc -> mid -> Cc -> GND`, which
            # is STRUCTURALLY IDENTICAL to this motif. `compensation_network` owns
            # that shape; this declines it explicitly rather than relying on
            # registration order (SR-405 is emphatic that the order-dependent "fix"
            # used for the rc_lowpass/opamp_sallen_key coupling must not be
            # repeated here — see the order-swap test).
            #
            # The test is the ROLE NAME only. The dangling-mid-node test
            # (degree(mid) == 2) is compensation_network's own positive
            # discriminator and must NOT be mirrored here as a rejection: a
            # legitimate 2-port RC filter with no downstream consumer also has a
            # degree-2 mid node, and rejecting those would gut this motif.
            if rail_role(in_net)[0] == "comp" or rail_role(mid_net)[0] == "comp_mid":
                continue

            # guard (e): op-amp BOOTSTRAP (Sallen-Key second stage). MID is an
            # op-amp's +IN and the series R's far node carries a C returning to
            # that op-amp's OUT — opamp_sallen_key owns the whole +IN network.
            # Lazy import: a module-level import of opamp_buffer here would not
            # break (``__init__`` loads it first) but would silently couple the
            # registration order to this file's import graph — keep it inert.
            from .opamp_buffer import _gate_roles
            bootstrap = False
            for mref, mpad in mid_members:
                if mref in (rref, cref) or kind(mref) is not None:
                    continue   # only non-passive consumers can be the gate
                mpart = parts_by_ref.get(mref)
                if mpart is None:
                    continue
                try:
                    roles = _gate_roles(ctx.catalog, sym_of.get(mref, ""),
                                        int(getattr(mpart, "unit", 1) or 1))
                except Exception:
                    continue
                if (not all(k in roles for k in ("in-", "in+", "out"))
                        or roles["in+"] != str(mpad)):
                    continue   # not an op-amp gate, or MID isn't its +IN
                out_net = next(
                    (n for n, nodes in net_nodes.items()
                     if any(r == mref and str(p) == roles["out"] for r, p in nodes)),
                    None)
                if out_net is None:
                    continue
                for bref, _bpad in net_nodes.get(in_net, []):
                    if bref == rref or kind(bref) != "C" or not is_2pin(bref):
                        continue
                    if any(n == out_net for n in nets_of(bref) if n != in_net):
                        bootstrap = True   # the C1 bootstrap — Sallen-Key
                        break
                if bootstrap:
                    break
            if bootstrap:
                continue

            # Resolve pins by NET ROLE (never pad numbers).
            r_mid_pad = next((pad for r, pad in net_nodes[mid_net] if r == rref), None)
            r_in_pad = next((pad for r, pad in net_nodes[in_net] if r == rref), None)
            c_mid_pad = next((pad for r, pad in net_nodes[mid_net] if r == cref), None)
            c_gnd_pad = next((pad for r, pad in net_nodes[gnd_net] if r == cref), None)
            if None in (r_mid_pad, r_in_pad, c_mid_pad, c_gnd_pad):
                continue

            # Anchor: the highest-pin-count NON-passive consumer sitting on MID
            # (the ADC / IC the filter feeds). May be None for a pure 2-port RC.
            # Shared helper (SR-407 step 3) — was one of three identical copies.
            _cons = dominant_consumer(
                mid_members, pin_count, exclude=(rref, cref),
                is_passive=lambda r: kind(r) is not None and is_2pin(r))
            consumer_ref, consumer_pad = _cons if _cons else (None, None)

            claimed.update({rref, cref})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(consumer_ref or rref, consumer_pad or r_mid_pad),
                member_refs=(rref, cref),
                meta={
                    "r_ref": rref, "c_ref": cref,
                    "r_mid_pad": r_mid_pad, "r_in_pad": r_in_pad,
                    "c_mid_pad": c_mid_pad, "c_gnd_pad": c_gnd_pad,
                    "mid_net": mid_net, "in_net": in_net, "gnd_net": gnd_net,
                    "consumer_ref": consumer_ref, "consumer_pad": consumer_pad,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        rref, cref = m["r_ref"], m["c_ref"]
        rpart = ctx.part_at.get(rref)
        cpart = ctx.part_at.get(cref)
        if rpart is None or cpart is None:
            return LocalLayout()

        # The consumer-anchored canonical drawing needs a horizontal entry pin;
        # otherwise fall back to the generic placement (no override, nothing
        # claimed) — still a safe no-op.
        frame = PoseFrame.at_pin(ctx, m["consumer_ref"], m["consumer_pad"],
                                 net=m["mid_net"])
        if frame is None:
            return LocalLayout()

        # Lay out along the outward axis: node(0) .. J(aJ) .. R.mid(aMID) .. R.in.
        # Keep the junction well clear of the consumer's pin field so the shunt
        # cap's GND symbol doesn't crowd the consumer's own GND pin glyph.
        a_j = 15.24          # junction where the shunt drops (clear of consumer)
        a_mid = a_j + 6.35   # R's MID pad
        a_rc = a_mid + 3.81  # R center (pin span 3.81 each side)
        j = frame.along(a_j)

        # R lies on the axis, MID pad facing the node.
        r_mid_w = frame.place(rpart, rref, frame.along(a_rc),
                              pad=m["r_mid_pad"], toward=frame.node,
                              rotations=HORIZONTAL)

        # Shunt C: drop DOWN (+Y) from J to GND, MID pad at the TOP, toward J.
        # Pull the cap up TIGHT so its MID pad lands right on the junction row
        # (zero stub) — a compact ``+--=== C1`` tap, matching the hand-authored
        # reference (SR-124 motif compactness). The junction sits 15.24 mm
        # horizontally off the consumer's pin column, so the shunt's GND glyph
        # never shares an X with the consumer's own GND pin glyph; the deep drop
        # that older revisions used to dodge ``wire_through_own_power_body`` was
        # measured-unnecessary here (worst case is a cosmetic
        # same_net_power_symbol_overlap).
        c_drop = 3.81  # Device:C half-height -> MID pad on the junction row
        c_mid_w = frame.place(cpart, cref, frame.below(j, c_drop),
                              pad=m["c_mid_pad"], toward=j,
                              rotations=VERTICAL)

        frame.wire(r_mid_w, j)
        frame.wire(j, frame.node)
        frame.wire(j, c_mid_w)
        return frame.layout()


_rc_lowpass: Primitive = register(RcLowpassPrimitive())
