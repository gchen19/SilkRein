"""wheatstone_bridge motif (SR-349) — the 4-resistor sensor bridge.

A full bridge is four 2-pin resistors forming a CLOSED 4-CYCLE over four
nets: two *excitation* nodes and two *output* taps, wired as two parallel
voltage dividers between the excitation pair. SR-349 measured that no
recognizer fires on it and the generic Layer-1 fallback ships a lethal
``wire_on_body``.

RECOGNITION anchors on the **TAP nodes**, and that asymmetry is the whole
design. A tap must carry exactly two 2-pin resistors and no other 2-pin
passive (a shunt cap or series element on a tap is a *filtered* tap — a
different network). The EXCITATION nets are deliberately unconstrained,
because on any real board they are a rail and GND and those carry the
whole design: constraining them the same way would make the rail-excited
variant — the common strain-gauge / RTD front end — unrecognizable outside
a bare fixture. This is the same documented asymmetry
``vdda_supply_filter`` uses ("the feed rail's own membership is NOT
constrained").

With degree-2 taps the bridge is then uniquely determined without any
subgraph search: from a tap ``t1`` the two arms lead to two distinct nets
``e1``/``e2``, and the partner tap is a net with exactly two arms whose far
ends are exactly ``{e1, e2}``. A divider string declines (its end nets have
R-degree 1); a ladder or mesh declines (its interior nodes pick up a third
arm). Besides its two arms a tap may carry any number of NON-passive pins
— the instrumentation amp, or the header in SR-349's repro.

THE CYCLE ALONE IS NOT EVIDENCE OF A BRIDGE, and this is the sharpest
thing in the module. **Two unrelated dividers across one rail pair — an
EN/UVLO divider and a feedback divider from VIN to GND, the single most
ordinary thing on a switcher — present the IDENTICAL graph.** No purely
structural test can separate them; a bridge is defined by being *read
differentially*. Two further requirements carry that:

* **exactly one** partner tap for the pair. Three or more degree-2 nodes
  hanging off the same two nets is a bank of parallel dividers, and
  choosing two of them would be arbitrary;
* **a shared differential reader** — both taps must reach one common
  non-passive part (the in-amp, the ADC, the header in SR-349's repro).

WHICH PAIR IS THE EXCITATION (the pose needs it, and both pairs are
degree-2 opposite pairs in the cycle, so it must be decided, not assumed):

1. a pair containing a rail or GND is the excitation pair — the
   rail-excited strain-gauge / RTD front end — **and then the tap pair is
   additionally required to carry differential OUTPUT name stems**, since
   a rail pair by itself is exactly the ambiguous case above;
2. else a pair whose BOTH nets carry an excitation name stem
   (``EXC``/``EXCITATION``/``VEX``…) is the excitation pair;
3. else a pair whose BOTH nets carry an output stem
   (``BR``/``SIG``/``SENSE``/``OUT``…) is the OUTPUT pair;
4. else DECLINE. There is no basis to orient the canonical drawing, and a
   bridge posed with excitation on the wrong axis is a *worse* lie than
   the generic fallback (the SR-385 DON'T-FIRE discipline).

EMISSION IS GATED ON THE SIGNAL-EXCITED CASE — the SR-349 review's explicit
acceptance criterion, and its measurement is why. The rail-excited variant
is ALREADY clean today: the rank-10 ``lane_arbiter`` lever claims all four
resistors as lanes and emits 0 lethal. Two independent reasons not to take
it over:

* the house rule is that a lever wins only by strictly improving the
  serialized lex, and there is no lex left to win there;
* ``lane_arbiter`` runs AFTER the template pass and deliberately
  "re-places anything they put on the multi-group IC's edge"
  (``glue.py``), so a Primitive posing into its territory gets partly
  overwritten — a cascade with no payoff.

So the rail-excited case detects (the meta ships for the half/quarter-
bridge follow-ons and for cross-motif lints) and emits an EMPTY
``LocalLayout``, keeping that variant byte-identical. Only the
signal-excited case — where SR-349 measured the lethal — gets the pose.

Canonical pose: the bridge drawn as what it is, TWO VERTICAL DIVIDER LEGS
between a shared excitation pair — excitation top and bottom, the two
output taps escaping left and right at mid-height. That is the
rotated-diamond of SR-349's "suggested emit" expressed on KiCad's 0/90/180/
270 rotation set (a literal 45-degree diamond is not representable), and
it is the same frame ``bias_string`` already uses for a divider leg. Arm
nets are wired and claimed; every foreign pin on them gets a tip label
(the ``qspi_flash`` label-bus recipe) so a header on the bridge nets stays
connected without the motif raking wires to wherever the solver put it.
"""
from __future__ import annotations

import dataclasses
from typing import Optional

from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_gnd, _is_rail
from .primitive import Match, Primitive, TemplateContext, register

_GRID_MM = 1.27

#: Excitation-side net name stems. Vendor/textbook spellings for the pair a
#: bridge is driven from (Analog Devices AN-683 / strain-gauge literature).
_EXC_STEMS = frozenset({
    "EXC", "EXC+", "EXC-", "EXCP", "EXCN", "EXCITATION",
    "VEX", "VEX+", "VEX-", "VEXC", "EX+", "EX-", "BR_EXC", "BRIDGE_EXC",
})
#: Output/tap-side stems.
_OUT_STEMS = frozenset({
    "BR", "BR+", "BR-", "BRP", "BRN", "BRIDGE", "BRIDGE+", "BRIDGE-",
    "SIG", "SIG+", "SIG-", "SENSE", "SENSE+", "SENSE-",
    "OUT+", "OUT-", "VOUT+", "VOUT-", "AIN+", "AIN-",
})

#: Suffixes that mark the POSITIVE member of a pair — the top rail / the
#: left tap, so the drawing is oriented rather than arbitrary.
_PLUS_SUFFIXES = ("+", "P", "_P", "POS")


def _snap(v: float) -> float:
    return round(v / _GRID_MM) * _GRID_MM


def _net_stem(name: str) -> str:
    """``'/sensor/EXC+' -> 'EXC+'`` — last hierarchical segment, upper-cased.
    Net names in extracted specs carry sheet paths; the stem table matches the
    leaf."""
    return (name or "").rsplit("/", 1)[-1].strip().upper()


def _is_plus(name: str) -> bool:
    stem = _net_stem(name)
    return any(stem.endswith(s) for s in _PLUS_SUFFIXES)


class WheatstoneBridgePrimitive:
    """Four-resistor sensor bridge: two divider legs on a shared excitation."""

    name = "wheatstone_bridge"

    # -- detection -----------------------------------------------------------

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

        def is_arm(ref: str) -> bool:
            return sym_of.get(ref, "") in _R_SYMS and pin_count.get(ref, 0) == 2

        def is_passive(ref: str) -> bool:
            s = sym_of.get(ref, "")
            return s in (_R_SYMS | _C_SYMS | _OTHER_PASSIVE_SYMS | _SW_SYMS)

        # net -> the 2-pin resistors on it; and each arm's two nets.
        arms_on: dict[str, list[str]] = {}
        nets_of_arm: dict[str, list[str]] = {}
        for name, nodes in net_nodes.items():
            for ref, _pad in nodes:
                if is_arm(ref):
                    arms_on.setdefault(name, []).append(ref)
                    nets_of_arm.setdefault(ref, []).append(name)
        # An arm spans exactly two distinct nets (both ends connected).
        arms_ok = {r for r, ns in nets_of_arm.items()
                   if len(ns) == 2 and ns[0] != ns[1]}

        def tap_arms(name: str) -> Optional[tuple[str, str]]:
            """The two arms of a TAP node, or ``None``: exactly two usable
            2-pin resistors and no other 2-pin passive on the net."""
            on = arms_on.get(name, [])
            if len(on) != 2 or len(set(on)) != 2 or not set(on) <= arms_ok:
                return None
            for ref, _pad in net_nodes[name]:
                if ref not in on and is_passive(ref):
                    return None       # a series/shunt element: filtered tap
            return tuple(sorted(on))

        def far_of(arm: str, near: str) -> str:
            return next(n for n in nets_of_arm[arm] if n != near)

        taps = {n: a for n in sorted(net_nodes) if (a := tap_arms(n))}

        out: list[Match] = []
        used_arms: set[str] = set()
        seen_taps: set[str] = set()
        for t1, (a1, a2) in taps.items():
            if t1 in seen_taps or {a1, a2} & used_arms:
                continue
            e1, e2 = far_of(a1, t1), far_of(a2, t1)
            if e1 == e2 or e1 == t1 or e2 == t1:
                continue
            # The partner tap: another degree-2 node whose arms reach exactly
            # the same two excitation nets. This is what forces the 4-cycle
            # without constraining e1/e2's own membership.
            #
            # EXACTLY ONE candidate, or decline: three or more degree-2 nodes
            # hanging off the same pair is a bank of parallel dividers, not a
            # bridge, and picking two of them would be arbitrary.
            cands = [(t2, b1, b2) for t2, (b1, b2) in taps.items()
                     if t2 != t1 and t2 not in seen_taps
                     and not ({b1, b2} & {a1, a2, *used_arms})
                     and {far_of(b1, t2), far_of(b2, t2)} == {e1, e2}]
            if len(cands) != 1:
                continue
            t2, b1, b2 = cands[0]

            # A DIFFERENTIAL READER on both taps. This is the requirement that
            # separates a bridge from two unrelated dividers across one rail
            # pair — topologically those are the SAME graph, so no purely
            # structural cycle test can tell them apart. A bridge exists to be
            # read differentially, so both taps must reach a common non-passive
            # part (the in-amp, the ADC, the header in SR-349's repro).
            def readers(name: str) -> set[str]:
                return {ref for ref, _pad in net_nodes[name]
                        if not is_passive(ref)}
            if not (readers(t1) & readers(t2)):
                continue

            oriented = self._orient_pairs((e1, e2), (t1, t2), power_symbol_for)
            if oriented is None:
                continue          # no basis to orient the canonical pose
            exc, tap, excited_from = oriented

            # Arm roles keyed by (excitation net, tap net).
            arm_of: dict[tuple[str, str], str] = {}
            for tap_net, leg_arms in ((t1, (a1, a2)), (t2, (b1, b2))):
                for arm in leg_arms:
                    arm_of[(far_of(arm, tap_net), tap_net)] = arm
            try:
                legs = [{
                    "tap_net": tap_net,
                    "upper": arm_of[(exc[0], tap_net)],
                    "lower": arm_of[(exc[1], tap_net)],
                } for tap_net in tap]
            except KeyError:
                continue
            all_arms = tuple(sorted({a1, a2, b1, b2}))
            if len(all_arms) != 4:
                continue
            used_arms.update(all_arms)
            seen_taps.update({t1, t2})

            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(legs[0]["upper"], "1"),
                member_refs=all_arms,
                meta={
                    "exc_top": exc[0], "exc_bot": exc[1],
                    "tap_left": tap[0], "tap_right": tap[1],
                    "legs": legs, "excited_from": excited_from,
                    "nets": [exc[0], exc[1], tap[0], tap[1]],
                },
            ))
        return out

    @staticmethod
    def _orient_pairs(pair_a, pair_b, power_symbol_for):
        """``((exc_top, exc_bot), (tap_left, tap_right), "rail"|"signal")`` or
        ``None`` — the documented decision ladder (module docstring)."""
        def railish(pair):
            return any(_is_rail(n, power_symbol_for) or _is_gnd(n, power_symbol_for)
                       for n in pair)

        def all_in(pair, table):
            return all(_net_stem(n) in table for n in pair)

        exc = tap = None
        kind = "signal"
        if railish(pair_a) != railish(pair_b):
            exc, tap = (pair_a, pair_b) if railish(pair_a) else (pair_b, pair_a)
            kind = "rail"
            # A rail pair alone is NOT evidence of a bridge — two unrelated
            # dividers across VIN/GND (an EN/UVLO divider and a feedback
            # divider, say) present the identical graph. The tap pair must
            # carry differential OUTPUT names for this to be a bridge.
            if not all_in(tap, _OUT_STEMS):
                return None
        else:
            if all_in(pair_a, _EXC_STEMS) and not all_in(pair_b, _EXC_STEMS):
                exc, tap = pair_a, pair_b
            elif all_in(pair_b, _EXC_STEMS) and not all_in(pair_a, _EXC_STEMS):
                exc, tap = pair_b, pair_a
            elif all_in(pair_a, _OUT_STEMS) and not all_in(pair_b, _OUT_STEMS):
                exc, tap = pair_b, pair_a
            elif all_in(pair_b, _OUT_STEMS) and not all_in(pair_a, _OUT_STEMS):
                exc, tap = pair_a, pair_b
        if exc is None or tap is None:
            return None

        # Orient within each pair: '+' on top / on the left. GND is always the
        # bottom rail; otherwise the '+'-suffixed member, else lexicographic
        # so the emission is deterministic.
        def ordered(pair, gnd_last=False):
            a, b = pair
            if gnd_last:
                if _is_gnd(a, power_symbol_for) and not _is_gnd(b, power_symbol_for):
                    return (b, a)
                if _is_gnd(b, power_symbol_for) and not _is_gnd(a, power_symbol_for):
                    return (a, b)
            if _is_plus(a) != _is_plus(b):
                return (a, b) if _is_plus(a) else (b, a)
            return tuple(sorted(pair))

        return ordered(exc, gnd_last=True), ordered(tap), kind

    # -- emission ------------------------------------------------------------

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        m = match.meta
        if m["excited_from"] == "rail":
            # MEASURED-DECLINED variant — lane_arbiter already emits this one
            # clean and re-places template output on that edge anyway (module
            # docstring). Recognizer-only keeps it byte-identical.
            return LocalLayout()

        refs = [leg[k] for leg in m["legs"] for k in ("upper", "lower")]
        parts = [ctx.part_at.get(r) for r in refs]
        if any(p is None for p in parts):
            return LocalLayout()

        # Claiming a net means labelling EVERY pin on it, so the pose only runs
        # when the four nets hold nothing but the arms and non-passive pins.
        # Detection deliberately leaves the excitation nets unconstrained (they
        # are a rail on a real board) — this is where that laxity is paid back.
        from ...sch.power_symbols import power_symbol_for
        from .por_rc import _C_SYMS as _CS, _OTHER_PASSIVE_SYMS as _OS
        arm_set = set(refs)
        for net in getattr(ctx.circuit, "nets", []) or []:
            if net.name not in m["nets"]:
                continue
            if power_symbol_for(net.name):
                return LocalLayout()
            for ref, _pad in net.nodes:
                if ref in arm_set:
                    continue
                sym = ctx.symbol_of(ref) or ""
                if sym in (_R_SYMS | _CS | _OS | _SW_SYMS):
                    return LocalLayout()

        # Centre the frame on where the solver already put the cluster, so the
        # pose is a local re-draw rather than a sheet-wide relocation.
        cx = _snap(sum(p.at_mm[0] for p in parts) / len(parts))
        cy = _snap(sum(p.at_mm[1] for p in parts) / len(parts))

        placed: dict = {}
        wires: list[WireSeg] = []
        labels: list[LabelGlyph] = []
        leg_x = {}
        rail_y: dict[str, float] = {}
        for i, leg in enumerate(m["legs"]):
            lx = _snap(cx + (-7.62 if i == 0 else 7.62))
            leg_x[leg["tap_net"]] = lx
            for which, sign, rail_net in (("upper", -1.0, m["exc_top"]),
                                          ("lower", 1.0, m["exc_bot"])):
                part = ctx.part_at[leg[which]]
                centre = (lx, _snap(cy + sign * 6.35))
                # The tap-side pin faces the tap node; the far pin faces its rail.
                tap_pad = self._pad_on(ctx, leg[which], leg["tap_net"])
                rail_pad = self._pad_on(ctx, leg[which], rail_net)
                if tap_pad is None or rail_pad is None:
                    return LocalLayout()
                rot, tap_w = self._orient(part, centre, tap_pad, (lx, cy),
                                          (0.0, 180.0), ctx.catalog)
                far_w = self._pin_world_at(part, centre, rot, rail_pad,
                                           ctx.catalog)
                if far_w is None:
                    return LocalLayout()
                placed[leg[which]] = (centre, rot)
                wires.append(WireSeg(a=(lx, cy), b=(tap_w[0], tap_w[1]),
                                     net=leg["tap_net"]))
                rail_y[rail_net] = far_w[1]
                wires.append(WireSeg(a=(lx, far_w[1]), b=(far_w[0], far_w[1]),
                                     net=rail_net))

        xs = sorted(leg_x.values())
        # The two excitation rails: a horizontal bar across both legs, then a
        # short stub at the centre carrying the net's label outward (up for the
        # top rail, down for the bottom) — the bridge's two external terminals.
        for rail_net, sign in ((m["exc_top"], -1.0), (m["exc_bot"], 1.0)):
            ry = rail_y[rail_net]
            wires.append(WireSeg(a=(xs[0], ry), b=(xs[-1], ry), net=rail_net))
            stub_y = _snap(ry + sign * 5.08)
            wires.append(WireSeg(a=(cx, ry), b=(cx, stub_y), net=rail_net))
            labels.append(self._tip_label_at((cx, stub_y), (0.0, sign), rail_net))

        # The two taps escape outward at mid-height, each with its own label.
        for tap_net, sign in ((m["tap_left"], -1.0), (m["tap_right"], 1.0)):
            lx = leg_x[tap_net]
            ex = _snap(lx + sign * 7.62)
            wires.append(WireSeg(a=(lx, cy), b=(ex, cy), net=tap_net))
            labels.append(self._tip_label_at((ex, cy), (sign, 0.0), tap_net))

        # Foreign pins on the bridge nets (the SR-349 repro's header) are carried
        # by tip labels, never by wires to wherever the solver put them.
        arm_refs = set(refs)
        for net in getattr(ctx.circuit, "nets", []) or []:
            if net.name not in m["nets"]:
                continue
            for ref, pad in net.nodes:
                if ref in arm_refs:
                    continue
                tl = self._tip_label(ref, pad, net.name, ctx)
                if tl is None:
                    return LocalLayout()
                labels.append(tl)

        return LocalLayout(placed_parts=placed, wires=wires, labels=labels,
                           handled_nets=frozenset(m["nets"]))

    # -- helpers -------------------------------------------------------------

    @staticmethod
    def _pad_on(ctx: TemplateContext, ref: str, net_name: str) -> Optional[str]:
        for net in getattr(ctx.circuit, "nets", []) or []:
            if net.name != net_name:
                continue
            for r, pad in net.nodes:
                if r == ref:
                    return pad
        return None

    def _tip_label(self, ref: str, pad: str, net: str,
                   ctx: TemplateContext) -> Optional[LabelGlyph]:
        from ...sch.geometry import pin_outward_unit
        xy = ctx.pin_world(ref, pad)
        if xy is None:
            return None
        try:
            ow = pin_outward_unit(ctx.part_at.get(ref), pad, ctx.catalog)
        except Exception:
            ow = (1.0, 0.0)
        return self._tip_label_at(xy, ow, net)

    @staticmethod
    def _tip_label_at(xy, ow, net: str) -> LabelGlyph:
        from ..occupancy import justify_for_label_outward, rotation_for_label_outward
        ow = ((1.0 if ow[0] >= 0 else -1.0, 0.0) if abs(ow[0]) >= abs(ow[1])
              else (0.0, 1.0 if ow[1] >= 0 else -1.0))
        return LabelGlyph(at=(xy[0], xy[1]), net=net,
                          rotation=float(rotation_for_label_outward(ow)),
                          justify=justify_for_label_outward(ow))

    @staticmethod
    def _orient(part, centre, role_pad, target, rotations, catalog):
        from ...sch.geometry import pin_world_position
        best = None
        for rot in rotations:
            trial = dataclasses.replace(part, at_mm=(centre[0], centre[1]),
                                        rotation_deg=rot)
            try:
                pw = pin_world_position(trial, role_pad, catalog)
            except Exception:
                continue
            d = (pw[0] - target[0]) ** 2 + (pw[1] - target[1]) ** 2
            if best is None or d < best[0]:
                best = (d, rot, pw)
        if best is None:
            return rotations[0], centre
        return best[1], (best[2][0], best[2][1])

    @staticmethod
    def _pin_world_at(part, centre, rot, pad, catalog):
        from ...sch.geometry import pin_world_position
        trial = dataclasses.replace(part, at_mm=(centre[0], centre[1]),
                                    rotation_deg=rot)
        try:
            return pin_world_position(trial, pad, catalog)
        except Exception:
            return None


_wheatstone_bridge: Primitive = register(WheatstoneBridgePrimitive())
