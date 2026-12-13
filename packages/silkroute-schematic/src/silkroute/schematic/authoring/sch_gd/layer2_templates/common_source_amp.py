"""common_source_amp motif — recognize-then-draw (motif-library sprint).

The canonical single-transistor voltage-gain stage — common-source N-MOSFET (or
common-emitter NPN) — specced by the research note
``design/greenfield/motif_library/research/bjt_mosfet_stages.md`` §5. The output
is taken from the **drain/collector** through a load resistor ``Rd`` to a ``+V``
rail; the source/emitter sinks to GND through a **degeneration** resistor ``Rs``;
the gate/base is biased by a divider (``Rb1`` to the rail, ``Rb2`` to GND) and the
signal is AC-coupled in through ``Cin``; the output is AC-coupled out through
``Cout``.

Idiomatic drawing (research note §0.3 / §5): transistor body VERTICAL, drain UP
through ``Rd`` to the rail, source DOWN through ``Rs`` to GND, the bias divider as
a vertical column to the LEFT of the gate (``Rb1`` above / ``Rb2`` below the gate
junction), ``Cin`` entering horizontally from the far left into the gate, ``Cout``
leaving horizontally to the right off the drain node.

DISAMBIGUATION (be strict — research note §5):
- vs **switch** (#1): a switch ties the source/emitter DIRECTLY to GND (no ``Rs``)
  and has no gate bias divider. Here the source resolves to GND only THROUGH a
  series ``Rs`` (never directly), and the gate carries a full divider.
- vs **follower** (#4): a follower takes its output from the source/emitter and
  ties the drain/collector DIRECTLY to the rail. Here the drain has ``Rd`` IN
  SERIES to the rail (so the drain net is not itself a rail) and the output
  coupling cap hangs off the DRAIN.
- vs **current source** (#7): a current source has the degeneration ``Rs`` but NO
  AC coupling caps. Here both ``Cin`` (on the gate) and ``Cout`` (on the drain)
  are required.

Terminals are resolved by NET ROLE (drain has an R-to-rail, source has an
R-to-GND, gate has BOTH = the divider), NEVER by a hardcoded pad string (research
note §0.2: this install's ``Device:Q_NMOS`` uses LETTER pads ``G/S/D``). GND and
the ``+V`` rail are left to the power-symbol router (never claimed in
``handled_nets``, per ``decoupler.py``); only the internal signal nets
GATE + DRAIN + SRC are wired here.

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism.
"""
from __future__ import annotations

from dataclasses import replace

from ...sch.geometry import pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _is_transistor_ref
from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from ..layer1_geometry.orient import _orient_two_pin

# Reuse the mosfet_low_side_switch helpers (do NOT edit that file): the GND test,
# the per-ref net index, and the pad→net map are identical net-role primitives.
from .mosfet_low_side_switch import _is_gnd, _net_index, _pads_of
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 7.62        # one 0.3in pin pitch
_GATE_COL = 17.78   # gate-divider column offset left of the gate tip — wide
                    # enough that the divider's rail/GND glyphs sit >18mm from the
                    # drain/source glyphs so the power router never merges the two
                    # same-net pads into a bus that crosses a stub (Wave-2 lesson).
_RB2_DROP = 12.70   # how far below the gate junction Rb2 hangs. Tuned so Rb2's
                    # bottom aligns with the source resistor Rs, giving the compact
                    # stacked bias divider of the hand-authored reference (SR-124
                    # motif compactness). The GND-glyph merge the deeper drop used
                    # to dodge is really prevented by _GATE_COL (the divider column
                    # sits >25 mm left of the drain/source column, so the two GND
                    # glyphs never share an X) — measured lex-neutral at this depth.


def _is_rail(net_name: str) -> bool:
    """A recognised +V power rail (a power symbol that is NOT a ground)."""
    return bool(power_symbol_for(net_name)) and not _is_gnd(net_name)


class CommonSourceAmpPrimitive:
    """Common-source / common-emitter voltage-gain stage drawn in the canonical
    vertical arrangement (drain up through Rd to the rail, source down through Rs
    to GND, bias divider + Cin on the left of the gate, Cout off the drain)."""

    name = "common_source_amp"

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
            #   drain  -> R to a +V rail (Rd), and NO R to GND
            #   source -> R to GND (Rs), and NO R to rail
            #   gate   -> BOTH an R to the rail (Rb1) AND an R to GND (Rb2) = divider
            roles: dict = {}
            for p, net_name in qpads.items():
                r_rail = _two_pin_on(net_name, q, "R", _is_rail)
                r_gnd = _two_pin_on(net_name, q, "R", _is_gnd)
                roles[p] = (r_rail, r_gnd)

            gate_pad = next(
                (p for p, (rr, rg) in roles.items() if rr and rg), None)
            if gate_pad is None:
                continue
            drain_pad = next(
                (p for p, (rr, rg) in roles.items()
                 if p != gate_pad and rr and not rg), None)
            source_pad = next(
                (p for p, (rr, rg) in roles.items()
                 if p != gate_pad and rg and not rr), None)
            if drain_pad is None or source_pad is None:
                continue
            if len({gate_pad, drain_pad, source_pad}) != 3:
                continue

            gate_net = qpads[gate_pad]
            drain_net = qpads[drain_pad]
            src_net = qpads[source_pad]
            # the drain/source nets themselves must be internal signal nodes, not a
            # power rail (belt-and-suspenders against follower/switch shapes — a
            # direct-rail drain is a follower, a direct-GND source is a switch).
            if power_symbol_for(drain_net) or power_symbol_for(src_net):
                continue

            rb1, rail_net = roles[gate_pad][0]   # divider top (gate→rail)
            rb2, _gnd_b = roles[gate_pad][1]     # divider bottom (gate→GND)
            rd, _rail_d = roles[drain_pad][0]
            rs, _gnd_s = roles[source_pad][1]

            # AC coupling caps — the amp-vs-current-source separator. Cin on the
            # gate to a signal (non-power) net; Cout on the drain to a signal net.
            def _not_power(n):
                return not power_symbol_for(n)

            cin = _two_pin_on(gate_net, q, "C", _not_power)
            cout = _two_pin_on(drain_net, q, "C", _not_power)
            if cin is None or cout is None:
                continue
            cin_ref, in_net = cin
            cout_ref, out_net = cout

            members = [q, rd, rs, rb1, rb2, cin_ref, cout_ref]
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(q, gate_pad),
                member_refs=tuple(members),
                meta={
                    "q": q, "gate_pad": gate_pad, "drain_pad": drain_pad,
                    "source_pad": source_pad, "gate_net": gate_net,
                    "drain_net": drain_net, "src_net": src_net,
                    "rail_net": rail_net, "in_net": in_net, "out_net": out_net,
                    "rd": rd, "rs": rs, "rb1": rb1, "rb2": rb2,
                    "cin": cin_ref, "cout": cout_ref,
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

        # Canonical transistor at rot 0: drain UP, source DOWN, gate LEFT.
        q0 = replace(qpart, at_mm=(qx, qy), rotation_deg=0.0)
        try:
            gtip = pin_world_position(q0, m["gate_pad"], cat)
            dtip = pin_world_position(q0, m["drain_pad"], cat)
            stip = pin_world_position(q0, m["source_pad"], cat)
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

        def _place_horizontal(ref, anchor_net, anchor_dir, cx, cy):
            """2-pin part horizontal at (cx,cy) with its ``anchor_net`` pad facing
            ``anchor_dir`` → (anchor_xy, far_xy)."""
            part = parts[ref]
            anchor_pad = _pad_on(ref, anchor_net)
            rot = _orient_two_pin(part, cat, anchor_pad, anchor_dir)
            cand = replace(part, at_mm=(cx, cy), rotation_deg=rot)
            far_pad = next(p for p in _pads_of_ref(ref) if p != anchor_pad)
            placed[ref] = ((cx, cy), rot)
            return (pin_world_position(cand, anchor_pad, cat),
                    pin_world_position(cand, far_pad, cat))

        # --- DRAIN branch (UP): Rd vertical above the drain, drain pad down, rail
        #     pad up. The drain tip rises to Rd's bottom pad.
        rd_down, _rd_up = _place_vertical(
            m["rd"], m["drain_net"], m["rail_net"], dtip[0], dtip[1] - _GRID)
        wires.append(WireSeg(a=(dtip[0], dtip[1]), b=(rd_down[0], rd_down[1]),
                             net=m["drain_net"]))

        # --- Cout: horizontal to the RIGHT of the drain node, drain pad facing
        #     left (toward the drain stub). The output coupling cap taps the drain.
        co_drain, co_out = _place_horizontal(
            m["cout"], m["drain_net"], (-1.0, 0.0), dtip[0] + _GRID, dtip[1])
        wires.append(WireSeg(a=(dtip[0], dtip[1]), b=(co_drain[0], co_drain[1]),
                             net=m["drain_net"]))
        # OUT exit: extend a short stub off Cout's far pad and OWN the OUT net's
        # label at the stub's free end. The generic net-labeler would otherwise
        # drop the OUT label AT the cap's far pad, where the cap's own value text
        # sits — a label_over_annotation that the (annotation-un-destacked)
        # PWR_FLAG de-stack guard scores as a raw HARD and silently reverts the
        # flag de-stack over (re-piercing the GND glyph). Placing the label a pin
        # pitch out clears the cap's annotation column. OUT is an external signal
        # net (never a power rail), so owning its label is ERC-safe.
        out_lbl = (co_out[0] + _GRID, co_out[1])
        wires.append(WireSeg(a=(co_out[0], co_out[1]), b=out_lbl,
                             net=m["out_net"]))
        labels = [LabelGlyph(at=out_lbl, net=m["out_net"])]

        # --- SOURCE branch (DOWN): Rs vertical below the source, source pad up,
        #     GND pad down. The source tip drops to Rs's top pad.
        rs_gnd_net = _q_gnd_net(ctx, m["rs"], m["src_net"])
        _rs_down, rs_up = _place_vertical(
            m["rs"], rs_gnd_net, m["src_net"], stip[0], stip[1] + _GRID)
        wires.append(WireSeg(a=(stip[0], stip[1]), b=(rs_up[0], rs_up[1]),
                             net=m["src_net"]))

        # --- GATE branch (LEFT): the bias divider column + the input coupling cap.
        #     A clean cross at the gate junction J = (gtip - _GATE_COL, gtip_y).
        jx, jy = gtip[0] - _GATE_COL, gtip[1]
        wires.append(WireSeg(a=(gtip[0], gtip[1]), b=(jx, jy), net=m["gate_net"]))

        # Rb1 above J (gate pad down, rail pad up).
        rb1_down, _rb1_up = _place_vertical(
            m["rb1"], m["gate_net"], m["rail_net"], jx, jy - _GRID)
        wires.append(WireSeg(a=(jx, jy), b=(rb1_down[0], rb1_down[1]),
                             net=m["gate_net"]))

        # Rb2 below J (gate pad up, GND pad down) — dropped deep so its GND glyph
        # clears the source/Rs GND glyph (no power-router merge).
        rb2_gnd_net = _q_gnd_net(ctx, m["rb2"], m["gate_net"])
        _rb2_down, rb2_up = _place_vertical(
            m["rb2"], rb2_gnd_net, m["gate_net"], jx, jy + _RB2_DROP)
        wires.append(WireSeg(a=(jx, jy), b=(rb2_up[0], rb2_up[1]),
                             net=m["gate_net"]))

        # Cin horizontal further LEFT into J (gate pad facing right toward J).
        ci_gate, _ci_in = _place_horizontal(
            m["cin"], m["gate_net"], (1.0, 0.0), jx - _GRID, jy)
        wires.append(WireSeg(a=(jx, jy), b=(ci_gate[0], ci_gate[1]),
                             net=m["gate_net"]))

        # Internal signal nets (GATE/DRAIN/SRC) + the OUT exit are fully wired and
        # labelled here; GND, the +V rail, and the IN port are left to the
        # power-symbol / port routers.
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            labels=labels,
            handled_nets=frozenset(
                {m["gate_net"], m["drain_net"], m["src_net"], m["out_net"]}),
        )


def _q_gnd_net(ctx, ref, exclude_net) -> str:
    """The GND net on ``ref`` other than ``exclude_net`` (the divider/degeneration
    R's ground side)."""
    for net in ctx.circuit.nets:
        if net.name == exclude_net:
            continue
        if any(r == ref for r, _p in net.nodes) and _is_gnd(net.name):
            return net.name
    return "GND"


_common_source_amp: Primitive = register(CommonSourceAmpPrimitive())
