"""current_source motif — recognize-then-draw (motif-library sprint).

The discrete current source / sink — a single transistor whose
**emitter/source returns to GND (or a rail) through a SENSE resistor** ``Rset``
that programs the current, with the **base/gate held at a FIXED bias** (a
resistor divider ``Rb1``/``Rb2``) and the **collector/drain delivering the
regulated current** up through a load ``Rload`` to a ``+V`` rail. Research note
``design/greenfield/motif_library/research/bjt_mosfet_stages.md`` §7.

Drawn (NPN sink, research note §0.3 / §7) as a VERTICAL transistor: collector UP
through ``Rload`` to the rail, emitter DOWN through the sense resistor ``Rset``
to GND, the fixed bias divider as a vertical column to the LEFT of the base
(``Rb1`` above / ``Rb2`` below the base junction). The sense resistor ``Rset`` is
the defining element: ``I = (Vbias - Vbe)/Rset``.

DISAMBIGUATION (be strict — research note §7) — this motif is topologically the
common-source amplifier (#5) MINUS its AC coupling caps, so the separators are
sharp and complementary:

* vs **common-source / common-emitter amp** (#5): the amp AC-couples a signal in
  on the gate/base (``Cin``) and out off the drain/collector (``Cout``). A
  current source is FIXED-bias with **no coupling cap on either the base node or
  the collector node** — that cap-absence is the keystone separator. (The amp
  primitive in turn REQUIRES both caps, so it never fires here and this never
  fires there.)
* vs **low-side switch** (#1): a switch ties its emitter/source DIRECTLY to GND
  (no sense R) and is driven by a logic port through a gate R (no bias divider).
  Here the emitter reaches GND only THROUGH ``Rset`` (its net is never a GND
  pad) and the base carries a full fixed divider.
* vs **follower** (#4): a follower ties the drain/collector DIRECTLY to the rail.
  Here NO transistor pad sits on a rail — the collector reaches the rail only
  through ``Rload`` — so the follower's direct-rail-pad test never resolves.

Terminals are resolved by NET ROLE (base has BOTH an R-to-rail AND an R-to-GND =
the divider; collector has an R-to-rail and NO R-to-GND; emitter has an R-to-GND
and NO R-to-rail), NEVER by a hardcoded pad string (research note §0.2: this
install's ``Device:Q_NPN`` uses LETTER pads ``B/C/E``). GND and the ``+V`` rail
are left to the power-symbol router (never claimed in ``handled_nets``, per
``decoupler.py``); only the internal nodes BIAS + COLL + SENSE are owned and
wired here.

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism.
"""
from __future__ import annotations

from dataclasses import replace

from ...sch.geometry import pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _is_transistor_ref
from ..ir import LocalLayout, PinRef, WireSeg
from ..layer1_geometry.orient import _orient_two_pin

# Reuse the mosfet_low_side_switch net-role primitives (do NOT edit that file):
# the GND test, the per-ref net index, and the pad→net map are identical.
from .mosfet_low_side_switch import _is_gnd, _net_index, _pads_of
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 7.62        # one 0.3in pin pitch
_GATE_COL = 17.78   # base-divider column offset left of the base tip — wide
                    # enough that the divider's rail/GND glyphs sit >18mm from the
                    # collector/emitter glyphs so the power router never merges
                    # two same-net pads into a bus that crosses a stub (matches
                    # common_source_amp's _GATE_COL).
_RB2_DROP = 19.05   # how far below the base junction Rb2 hangs. Deep enough that
                    # the power router de-stacks the GND net's PWR_FLAG onto its
                    # own stub instead of stacking it coincident with the Rb2 GND
                    # glyph (a coincident flag is pierced by its own connecting
                    # stub = HARD wire_through_own_power_body). Same trick + value
                    # as common_source_amp's _RB2_DROP / the switch's _RPD_DROP_MM.


def _is_rail(net_name: str) -> bool:
    """A recognised +V power rail (a power symbol that is NOT a ground)."""
    return bool(power_symbol_for(net_name)) and not _is_gnd(net_name)


class CurrentSourcePrimitive:
    """Discrete current source / sink drawn in the canonical vertical arrangement
    (collector up through Rload to the rail, emitter down through the sense
    resistor Rset to GND, fixed bias divider to the left of the base)."""

    name = "current_source"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        parts = ctx.part_at
        pin_counts, nets_of = _net_index(circuit)
        out: list[Match] = []

        def _two_pin_on(net_name, q, prefix, pred):
            """First 2-pin part named ``prefix*`` on ``net_name`` whose OTHER net
            satisfies ``pred(other_net_name)`` → (ref, other_net_name), else None."""
            members = {r for net in circuit.nets if net.name == net_name
                       for (r, _p) in net.nodes if r != q}
            for r in sorted(members):
                if not (r.startswith(prefix) and pin_counts.get(r, 0) == 2):
                    continue
                if r not in parts:
                    continue
                other = [n for n in nets_of.get(r, []) if n.name != net_name]
                if len(other) != 1:
                    continue
                if pred(other[0].name):
                    return r, other[0].name
            return None

        for q in sorted(parts):
            if not _is_transistor_ref(q, parts) or pin_counts.get(q, 0) != 3:
                continue
            qpads = _pads_of(circuit, q)
            if len(qpads) != 3:
                continue

            # Classify each pad by what 2-pin resistor hangs off its net:
            #   base       -> R to a +V rail (Rb1) AND R to GND (Rb2) = fixed divider
            #   collector  -> R to a +V rail (Rload), and NO R to GND
            #   emitter    -> R to GND (Rset), and NO R to rail
            roles: dict = {}
            for p, net_name in qpads.items():
                r_rail = _two_pin_on(net_name, q, "R", _is_rail)
                r_gnd = _two_pin_on(net_name, q, "R", _is_gnd)
                roles[p] = (r_rail, r_gnd)

            base_pad = next(
                (p for p, (rr, rg) in roles.items() if rr and rg), None)
            if base_pad is None:
                continue
            coll_pad = next(
                (p for p, (rr, rg) in roles.items()
                 if p != base_pad and rr and not rg), None)
            emit_pad = next(
                (p for p, (rr, rg) in roles.items()
                 if p != base_pad and rg and not rr), None)
            if coll_pad is None or emit_pad is None:
                continue
            if len({base_pad, coll_pad, emit_pad}) != 3:
                continue

            base_net = qpads[base_pad]
            coll_net = qpads[coll_pad]
            emit_net = qpads[emit_pad]
            # the collector/emitter nets themselves must be internal signal nodes,
            # not a power rail (belt-and-suspenders against follower/switch shapes:
            # a direct-rail collector is a follower, a direct-GND emitter a switch).
            if power_symbol_for(coll_net) or power_symbol_for(emit_net):
                continue

            # AC coupling caps are the current-source-vs-amplifier separator: a
            # fixed-bias current source has NO cap on the base node and NO cap on
            # the collector node. If either is present, this is an AMPLIFIER (#5),
            # not a current source — yield it.
            def _not_power(n):
                return not power_symbol_for(n)

            if _two_pin_on(base_net, q, "C", _not_power) is not None:
                continue
            if _two_pin_on(coll_net, q, "C", _not_power) is not None:
                continue

            rb1, rail_net = roles[base_pad][0]   # divider top (base→rail)
            rb2, _gnd_b = roles[base_pad][1]     # divider bottom (base→GND)
            rload, _rail_c = roles[coll_pad][0]
            rset, _gnd_e = roles[emit_pad][1]

            members = [q, rload, rset, rb1, rb2]
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(q, base_pad),
                member_refs=tuple(members),
                meta={
                    "q": q, "base_pad": base_pad, "coll_pad": coll_pad,
                    "emit_pad": emit_pad, "base_net": base_net,
                    "coll_net": coll_net, "sense_net": emit_net,
                    "rail_net": rail_net,
                    "rload": rload, "rset": rset, "rb1": rb1, "rb2": rb2,
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        cat = ctx.catalog
        parts = ctx.part_at
        m = match.meta
        q = m["q"]
        qpart = parts.get(q)
        if qpart is None:
            return LocalLayout()
        qx, qy = qpart.at_mm

        # Canonical transistor at rot 0: collector UP, emitter DOWN, base LEFT.
        q0 = replace(qpart, at_mm=(qx, qy), rotation_deg=0.0)
        try:
            btip = pin_world_position(q0, m["base_pad"], cat)
            ctip = pin_world_position(q0, m["coll_pad"], cat)
            etip = pin_world_position(q0, m["emit_pad"], cat)
        except Exception:
            return LocalLayout()

        placed: dict = {q: ((qx, qy), 0.0)}
        wires: list[WireSeg] = []

        def _pads_of_ref(ref):
            pads: list = []
            for net in ctx.circuit.nets:
                for r, pp in net.nodes:
                    if r == ref and str(pp) not in pads:
                        pads.append(str(pp))
            return pads

        def _pad_on(ref, net_name):
            for net in ctx.circuit.nets:
                if net.name == net_name:
                    for r, pp in net.nodes:
                        if r == ref:
                            return str(pp)
            return None

        def _place_vertical(ref, down_net, up_net, cx, cy):
            """2-pin part vertical at (cx,cy), ``down_net`` pad at the bottom →
            (down_xy, up_xy)."""
            part = parts[ref]
            down_pad = _pad_on(ref, down_net)
            rot = _orient_two_pin(part, cat, down_pad, (0.0, 1.0))
            cand = replace(part, at_mm=(cx, cy), rotation_deg=rot)
            up_pad = _pad_on(ref, up_net)
            placed[ref] = ((cx, cy), rot)
            return (pin_world_position(cand, down_pad, cat),
                    pin_world_position(cand, up_pad, cat))

        # --- COLLECTOR branch (UP): Rload vertical above the collector, collector
        #     pad down, rail pad up. The collector tip rises to Rload's bottom pad.
        rl_down, _rl_up = _place_vertical(
            m["rload"], m["coll_net"], m["rail_net"], ctip[0], ctip[1] - _GRID)
        wires.append(WireSeg(a=(ctip[0], ctip[1]), b=(rl_down[0], rl_down[1]),
                             net=m["coll_net"]))

        # --- EMITTER branch (DOWN): Rset vertical below the emitter, emitter pad
        #     up, GND pad down. The emitter tip drops to Rset's top pad (the sense
        #     node SENSE is owned here; its GND glyph hangs off Rset's bottom).
        rset_gnd_net = _q_gnd_net(ctx, m["rset"], m["sense_net"])
        _rset_down, rset_up = _place_vertical(
            m["rset"], rset_gnd_net, m["sense_net"], etip[0], etip[1] + _GRID)
        wires.append(WireSeg(a=(etip[0], etip[1]), b=(rset_up[0], rset_up[1]),
                             net=m["sense_net"]))

        # --- BASE branch (LEFT): the fixed bias divider column. A clean cross at
        #     the base junction J = (btip - _GATE_COL, btip_y).
        jx, jy = btip[0] - _GATE_COL, btip[1]
        wires.append(WireSeg(a=(btip[0], btip[1]), b=(jx, jy), net=m["base_net"]))

        # Rb1 above J (base pad down, rail pad up).
        rb1_down, _rb1_up = _place_vertical(
            m["rb1"], m["base_net"], m["rail_net"], jx, jy - _GRID)
        wires.append(WireSeg(a=(jx, jy), b=(rb1_down[0], rb1_down[1]),
                             net=m["base_net"]))

        # Rb2 below J (base pad up, GND pad down) — dropped deep so its GND glyph
        # clears the emitter/Rset GND glyph (no power-router merge).
        rb2_gnd_net = _q_gnd_net(ctx, m["rb2"], m["base_net"])
        _rb2_down, rb2_up = _place_vertical(
            m["rb2"], rb2_gnd_net, m["base_net"], jx, jy + _RB2_DROP)
        wires.append(WireSeg(a=(jx, jy), b=(rb2_up[0], rb2_up[1]),
                             net=m["base_net"]))

        # Internal nodes (BASE/COLL/SENSE) are fully wired here; GND and the +V
        # rail are left to the power-symbol router.
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset(
                {m["base_net"], m["coll_net"], m["sense_net"]}),
        )


def _q_gnd_net(ctx, ref, exclude_net) -> str:
    """The GND net on ``ref`` other than ``exclude_net`` (the divider/sense R's
    ground side)."""
    for net in ctx.circuit.nets:
        if net.name == exclude_net:
            continue
        if any(r == ref for r, _p in net.nodes) and _is_gnd(net.name):
            return net.name
    return "GND"


_current_source: Primitive = register(CurrentSourcePrimitive())
