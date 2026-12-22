"""rc_highpass motif — recognize-then-draw (motif-library sprint).

Recognizes a first-order RC high-pass / AC-coupling filter: a **series**
``Device:C`` on the signal path between an input node and an internal node
``MID``, with a **shunt** ``Device:R`` hanging from ``MID`` down to GND. It is
the symmetric twin of ``rc_lowpass`` with the R and C roles swapped (series-C +
shunt-R instead of series-R + shunt-C). The canonical instances are AC-coupled
comparator/amp/audio inputs, high-speed-link DC blocks, and input-bias networks
that set a pin's DC operating point to ground (research note
``design/greenfield/motif_library/research/rc_rlc_filters.md`` §3).

Idiomatic drawing (the textbook layout): C horizontal on the L->R signal path,
``R`` hanging vertically from the ``IN->C->MID`` node down to a GND power
symbol::

    IN --[ C1 ]--+-- MID -> (consumer)
                 |
               [ R1 ]
                 |
                GND

Tier-A Primitive. It overrides the C/R positions to that canonical arrangement
(anchored to the downstream consumer's MID pin so it stays idiomatic wherever the
generic placer put the consumer), draws the short series + shunt legs as wires,
and claims only the internal ``MID`` node in ``handled_nets`` — **never GND**,
which it hands to the power-symbol router exactly like ``decoupler.py`` (claiming
GND would regress ERC ``power_pin_not_driven``).

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism
(layer2_templates/__init__.py:9). Pins are resolved by **net role**, never by
hardcoded pad numbers (the series-C "MID pad" is whichever C pad lands on the
shared node; orientation is chosen so that pad faces the consumer).

False-trigger guards (research note §3 "Not-false-trigger"):
  (a) the series C must straddle **two signal nets** — a C with one pin on a
      power rail or GND is a *decap*, not a coupling cap. This is the key
      separator from decoupler.py's domain;
  (b) the shunt R must not be a feedback-divider tap — its far net must be GND
      (not a rail) and ``MID`` a plain signal net (a biased AC-couple whose
      shunt bleeds to a rail is delegated to the divider machinery, not claimed
      here);
  (c) ``MID`` must be non-power (gates out supply / referenced-pin RCs);
  (d) ``MID`` must carry exactly ONE series C and ONE shunt R and no other 2-pin
      passive — a C-R-C / R-on-MID ladder is a T/pi chain (a different motif),
      so this first-order recognizer bails rather than mis-claiming the first C-R;
  (e) ``MID`` must not be an op-amp's +IN whose series C's far node carries an R
      back to that op-amp's OUT — that is a Sallen-Key high-pass, owned by
      ``opamp_sallen_key`` (#198; the mirror of ``rc_lowpass``'s guard (e)).
"""
from __future__ import annotations

from typing import Optional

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
    return power_symbol_for(net_name) is not None


def _sallen_key_bootstrap(ctx, parts_by_ref, net_nodes, mid_net, in_net, cref,
                          kind, is_2pin) -> bool:
    """True when ``MID`` is an op-amp's +IN and the series C's far node carries an
    R returning to that op-amp's OUT (#198).

    That is a Sallen-Key HIGH-PASS stage (C1 → A → C2 → +IN, R2 +IN → GND, R1
    A → OUT): its C2/R2 pair is this motif's shape, but ``opamp_sallen_key``
    owns the whole +IN network. The mirror of ``rc_lowpass``'s guard (e) with
    the R and C roles swapped. Lazy import, as there: keep registration inert.
    """
    from .opamp_buffer import _gate_roles

    def nets_of(ref: str) -> list[str]:
        return [n for n, nodes in net_nodes.items() if any(r == ref for r, _ in nodes)]

    for mref, mpad in net_nodes.get(mid_net, []):
        if mref == cref or kind(mref) is not None:
            continue   # only non-passive consumers can be the gate
        mpart = parts_by_ref.get(mref)
        if mpart is None:
            continue
        try:
            roles = _gate_roles(ctx.catalog, ctx.symbol_of(mref) or "",
                                int(getattr(mpart, "unit", 1) or 1))
        except Exception:
            continue
        if (not all(k in roles for k in ("in-", "in+", "out"))
                or roles["in+"] != str(mpad)):
            continue   # not an op-amp gate, or MID isn't its +IN
        out_net = next((n for n, nodes in net_nodes.items()
                        if any(r == mref and str(p) == roles["out"] for r, p in nodes)),
                       None)
        if out_net is None:
            continue
        for bref, _bpad in net_nodes.get(in_net, []):
            if bref == cref or kind(bref) != "R" or not is_2pin(bref):
                continue
            if out_net in nets_of(bref):
                return True
    return False


class RcHighpassPrimitive:
    """First-order RC high-pass (series C + shunt R to GND) drawn idiomatically."""

    name = "rc_highpass"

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

        # Drive off each series-cap candidate: a 2-pin Device:C straddling TWO
        # non-power signal nets (guard (a) — a cap with a pin on a rail/GND is a
        # decap, not a coupling cap). One of those nets is MID (carries the shunt
        # R to GND); the other is the input IN.
        for cref, cpart in parts_by_ref.items():
            if kind(cref) != "C" or not is_2pin(cref) or cref in claimed:
                continue
            cnets = nets_of(cref)
            if len(cnets) != 2:
                continue
            # guard (a): both nets of the series C must be plain signal nets.
            if any(_is_power(n, power_symbol_for) or _is_gnd(n, power_symbol_for)
                   for n in cnets):
                continue

            # Try each net as MID (the one that hosts a shunt R to GND).
            for mid_net in cnets:
                in_net = next(n for n in cnets if n != mid_net)

                mid_members = net_nodes[mid_net]
                # guard (d): MID may carry exactly one shunt R + this series C
                # and any number of NON-passive consumer pins. A second 2-pin
                # passive (a second C, an L, or another R) => a longer chain; bail.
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
                    elif k == "R":  # a non-2-pin R (e.g. R-array) — not a clean shunt R
                        extra_passive = True
                if extra_passive or len(set(r_refs)) != 1:
                    continue
                rref = r_refs[0]
                if rref in claimed:
                    continue

                rnets = nets_of(rref)
                if len(rnets) != 2 or mid_net not in rnets:
                    continue
                gnd_net = next((n for n in rnets if n != mid_net), None)
                if gnd_net is None:
                    continue
                # guard (b)/(c): the shunt R's far net must be GND (a divider tap
                # bleeds to a rail). MID must be a plain signal net (non-power) —
                # already true since both series-C nets are non-power.
                if not _is_gnd(gnd_net, power_symbol_for):
                    continue
                # guard (e) (#198): op-amp BOOTSTRAP — the Sallen-Key high-pass.
                if _sallen_key_bootstrap(ctx, parts_by_ref, net_nodes, mid_net,
                                         in_net, cref, kind, is_2pin):
                    continue

                # Resolve pins by NET ROLE (never pad numbers).
                c_mid_pad = next((pad for r, pad in net_nodes[mid_net] if r == cref), None)
                c_in_pad = next((pad for r, pad in net_nodes[in_net] if r == cref), None)
                r_mid_pad = next((pad for r, pad in net_nodes[mid_net] if r == rref), None)
                r_gnd_pad = next((pad for r, pad in net_nodes[gnd_net] if r == rref), None)
                if None in (c_mid_pad, c_in_pad, r_mid_pad, r_gnd_pad):
                    continue

                # Anchor: the highest-pin-count NON-passive consumer sitting on
                # MID (the comparator / amp the filter feeds). May be None for a
                # pure 2-port RC.
                consumer_ref = None
                consumer_pad = None
                best_pc = 1
                for mref, mpad in mid_members:
                    if mref in (rref, cref):
                        continue
                    if kind(mref) is not None and is_2pin(mref):
                        continue  # another passive — not a consumer
                    pc = pin_count.get(mref, 0)
                    if pc > best_pc:
                        best_pc, consumer_ref, consumer_pad = pc, mref, mpad

                claimed.update({rref, cref})
                out.append(Match(
                    primitive_name=self.name,
                    anchor=PinRef(consumer_ref or cref, consumer_pad or c_mid_pad),
                    member_refs=(cref, rref),
                    meta={
                        "c_ref": cref, "r_ref": rref,
                        "c_mid_pad": c_mid_pad, "c_in_pad": c_in_pad,
                        "r_mid_pad": r_mid_pad, "r_gnd_pad": r_gnd_pad,
                        "mid_net": mid_net, "in_net": in_net, "gnd_net": gnd_net,
                        "consumer_ref": consumer_ref, "consumer_pad": consumer_pad,
                    },
                ))
                break  # this series C is claimed; don't try its other net
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        cref, rref = m["c_ref"], m["r_ref"]
        cpart = ctx.part_at.get(cref)
        rpart = ctx.part_at.get(rref)
        if cpart is None or rpart is None:
            return LocalLayout()

        # The consumer-anchored canonical drawing needs a horizontal entry pin;
        # otherwise fall back to the generic placement (no override, nothing
        # claimed) — still a safe no-op.
        frame = PoseFrame.at_pin(ctx, m["consumer_ref"], m["consumer_pad"],
                                 net=m["mid_net"])
        if frame is None:
            return LocalLayout()

        # Lay out along the outward axis: node(0) .. J(aJ) .. C.mid(aMID) .. C.in.
        # Keep the junction well clear of the consumer's pin field so the shunt
        # resistor's GND symbol doesn't crowd the consumer's own GND pin glyph.
        a_j = 15.24          # junction where the shunt drops (clear of consumer)
        a_mid = a_j + 6.35   # C's MID pad
        a_rc = a_mid + 3.81  # C center (pin span 3.81 each side)
        j = frame.along(a_j)

        # C lies on the axis, MID pad facing the node.
        c_mid_w = frame.place(cpart, cref, frame.along(a_rc),
                              pad=m["c_mid_pad"], toward=frame.node,
                              rotations=HORIZONTAL)

        # Shunt R: drop DOWN (+Y) from J to GND, MID pad at the TOP, toward J.
        # Drop the resistor deep enough that its GND symbol clears the
        # consumer's own GND pin glyph below — a shallow drop puts both GND
        # pins at the same height and the power router merges them with a wire
        # that bisects the glyph (wire_through_own_power_body).
        r_drop = frame.drop_clearing(m["consumer_ref"])
        r_mid_w = frame.place(rpart, rref, frame.below(j, r_drop),
                              pad=m["r_mid_pad"], toward=j,
                              rotations=VERTICAL)

        frame.wire(c_mid_w, j)
        frame.wire(j, frame.node)
        frame.wire(j, r_mid_w)
        return frame.layout()


_rc_highpass: Primitive = register(RcHighpassPrimitive())
