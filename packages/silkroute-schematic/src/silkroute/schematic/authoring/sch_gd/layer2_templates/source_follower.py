"""source_follower motif — recognize-then-draw (motif-library sprint).

The source-follower / common-drain buffer (and its BJT emitter-follower
cousin), research note ``design/greenfield/motif_library/research/
bjt_mosfet_stages.md`` §4. An N-MOSFET / NPN whose **drain/collector ties
DIRECTLY to a ``+V`` rail** (the "common" terminal, AC-grounded through the
supply) and whose **source/emitter is the OUTPUT node**: the source carries a
load resistor ``Rs`` to GND **and** typically an output coupling cap ``Cout``
toward an ``OUT`` port. The gate/base is driven from the LEFT, optionally
through a gate series resistor ``Rg``.

The DEFINING feature — and the disambiguation from the other discrete stages —
is **where the output is taken**:

* vs **common-source amp** (§5): the amp's output is taken at the
  drain/collector *through* a load ``Rc`` to the rail. Here the drain sits
  DIRECTLY on the rail (no series load) and the output is the SOURCE — so the
  amp's drain pad never resolves to a rail and this motif does not fire on it.
* vs **low-side switch** (§1): the switch ties its source/emitter DIRECTLY to
  GND and runs its drain through a *load* to the rail. Here the source reaches
  GND only THROUGH ``Rs`` (it is not a GND pad) and the drain is on the rail
  directly — so neither motif fires on the other's fixture.

Idiomatic drawing (research note §0.3 / §4): transistor body VERTICAL, drain UP
to the rail, source DOWN to the output node, gate from the LEFT through ``Rg``,
the load ``Rs`` straight down to GND beneath the source, the output coupling cap
``Cout`` off the source to the right toward ``OUT``.

Terminals are resolved by NET ROLE (drain→rail, source→Rs→GND + output,
gate←Rg), NEVER by a hardcoded pad string (research note §0.2: this install's
``Device:Q_NMOS`` uses LETTER pads ``G/S/D``). GND, the ``+V`` rail and the
IN/OUT ports are left to the power-symbol / port routers (never claimed in
``handled_nets``, per ``decoupler.py``); only the internal signal nets GATE +
VOUT are wired here.

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism.
"""
from __future__ import annotations

from dataclasses import replace

from ...sch.geometry import pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _is_transistor_ref, _lib_id
from ..ir import LocalLayout, PinRef, WireSeg
from ..layer1_geometry.orient import _orient_two_pin
from .primitive import Match, Primitive, TemplateContext, register


def _is_gnd(net_name: str) -> bool:
    if not power_symbol_for(net_name):
        return False
    u = net_name.upper()
    return "GND" in u or "VSS" in u or "VEE" in u


def _net_index(circuit):
    """(pin_counts, nets_of): ref → #pin-appearances, ref → [nets touching it]."""
    pin_counts: dict = {}
    nets_of: dict = {}
    for net in circuit.nets:
        seen: set = set()
        for r, _p in net.nodes:
            pin_counts[r] = pin_counts.get(r, 0) + 1
            if r not in seen:
                seen.add(r)
                nets_of.setdefault(r, []).append(net)
    return pin_counts, nets_of


def _pads_of(circuit, ref) -> dict:
    """{pad: net_name} for every pad of ``ref`` (one net per pad)."""
    out: dict = {}
    for net in circuit.nets:
        for r, p in net.nodes:
            if r == ref:
                out[str(p)] = net.name
    return out


class SourceFollowerPrimitive:
    """Source-follower / common-drain buffer drawn vertical (drain up to the
    rail, source down to the output node with Rs to GND + Cout to OUT, gate from
    the left through Rg)."""

    name = "source_follower"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        parts = ctx.part_at
        pin_counts, nets_of = _net_index(circuit)
        out: list[Match] = []

        for q in sorted(parts):
            if not _is_transistor_ref(q, parts) or pin_counts.get(q, 0) != 3:
                continue
            qpads = _pads_of(circuit, q)
            if len(qpads) != 3:
                continue

            # --- polarity guard: a follower is N-type (drain/collector on the
            #     +V rail, source/emitter = output). A P-channel/PNP device with
            #     the rail on its SOURCE is a HIGH-SIDE SWITCH, which is
            #     TOPOLOGICALLY IDENTICAL here (one pad on the rail, one pad to
            #     GND through a 2-pin R) and would otherwise mis-match — the only
            #     distinguisher is device polarity. Exclude explicit P-type lib_ids
            #     (PMOS/PNP/PJFET); N-type and unannotated Conn placeholders pass.
            _sym = (_lib_id(parts[q]) or "").upper()
            if "PMOS" in _sym or "PNP" in _sym or "PJFET" in _sym:
                continue

            # --- drain/collector: the pad sitting DIRECTLY on a +V rail (the
            #     "common" terminal). This is the follower's keystone test and
            #     the separator from the common-source amp (whose drain reaches
            #     the rail only through a load Rc, so resolves to no rail here).
            drain_pad = next((p for p, n in qpads.items()
                              if power_symbol_for(n) and not _is_gnd(n)), None)
            if drain_pad is None:
                continue
            rail_net = qpads[drain_pad]

            # --- source/emitter: of the two remaining pads, the one whose net is
            #     a signal node reaching GND through a 2-pin load R (Rs). That the
            #     source is NOT a GND pad (only reaches GND through Rs) is the
            #     separator from the low-side switch (whose source IS the GND pad).
            non_drain = [p for p in qpads if p != drain_pad]
            source_pad = rs_ref = vout_net = None
            for p in non_drain:
                net_name = qpads[p]
                if power_symbol_for(net_name):
                    continue  # source/gate are signal nets, never rails/GND
                members = {r for net in circuit.nets if net.name == net_name
                           for (r, _p) in net.nodes if r != q}
                cand_rs = None
                for r in sorted(members):
                    if not (r.startswith("R") and pin_counts.get(r, 0) == 2
                            and r in parts):
                        continue
                    other = [n for n in nets_of.get(r, []) if n.name != net_name]
                    if len(other) == 1 and _is_gnd(other[0].name):
                        cand_rs = r
                        break
                if cand_rs is not None:
                    source_pad, rs_ref, vout_net = p, cand_rs, net_name
                    break
            if source_pad is None:
                continue

            # --- gate/base: the remaining pad. Must be a signal net (the input).
            gate_pad = next((p for p in non_drain if p != source_pad), None)
            if gate_pad is None:
                continue
            gate_net = qpads[gate_pad]
            if power_symbol_for(gate_net):
                continue

            # --- output coupling cap on the source (VOUT) node: a 2-pin part
            #     whose far net is a signal (the OUTPUT) — confirms the output is
            #     taken at the source. Optional.
            cout_ref = out_net = None
            src_members = {r for net in circuit.nets if net.name == vout_net
                           for (r, _p) in net.nodes if r not in (q, rs_ref)}
            for r in sorted(src_members):
                if pin_counts.get(r, 0) != 2 or r not in parts:
                    continue
                other = [n for n in nets_of.get(r, []) if n.name != vout_net]
                if len(other) != 1:
                    continue
                onet = other[0]
                if power_symbol_for(onet.name):
                    continue
                cout_ref, out_net = r, onet.name
                break

            # --- gate series R (Rg): a 2-pin R on the gate net whose far net is
            #     the input (not GND). Optional (the gate may be a bare port).
            rg_ref = gate_drv_net = None
            gate_members = {r for net in circuit.nets if net.name == gate_net
                            for (r, _p) in net.nodes if r != q}
            for r in sorted(gate_members):
                if not (r.startswith("R") and pin_counts.get(r, 0) == 2
                        and r in parts):
                    continue
                other = [n for n in nets_of.get(r, []) if n.name != gate_net]
                if len(other) != 1:
                    continue
                onet = other[0]
                if _is_gnd(onet.name):
                    continue
                rg_ref, gate_drv_net = r, onet.name
                break

            members = [q, rs_ref]
            if cout_ref:
                members.append(cout_ref)
            if rg_ref:
                members.append(rg_ref)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(q, gate_pad),
                member_refs=tuple(members),
                meta={
                    "q": q, "gate_pad": gate_pad, "drain_pad": drain_pad,
                    "source_pad": source_pad, "gate_net": gate_net,
                    "vout_net": vout_net, "rail_net": rail_net,
                    "gnd_net": next((n.name for n in nets_of.get(rs_ref, [])
                                     if _is_gnd(n.name)), "GND"),
                    "rs": rs_ref, "cout": cout_ref, "rg": rg_ref,
                    "out_net": out_net, "gate_drv_net": gate_drv_net,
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
            stip = pin_world_position(q0, m["source_pad"], cat)
        except Exception:
            return LocalLayout()

        placed: dict = {q: ((qx, qy), 0.0)}
        wires: list[WireSeg] = []

        def _pad_on(ref, net_name):
            for p in ("1", "2"):
                for net in ctx.circuit.nets:
                    if net.name == net_name and any(
                            r == ref and str(pp) == p for r, pp in net.nodes):
                        return p
            for net in ctx.circuit.nets:
                if net.name == net_name:
                    for r, pp in net.nodes:
                        if r == ref:
                            return str(pp)
            return None

        def _place_vertical(ref, down_net, up_net, cx, cy):
            """Place a 2-pin part vertical at (cx,cy) with its ``down_net`` pad at
            the bottom; return (down_xy, up_xy)."""
            part = parts[ref]
            down_pad = _pad_on(ref, down_net)
            rot = _orient_two_pin(part, cat, down_pad, (0.0, 1.0))
            cand = replace(part, at_mm=(cx, cy), rotation_deg=rot)
            up_pad = _pad_on(ref, up_net)
            down_xy = pin_world_position(cand, down_pad, cat)
            up_xy = pin_world_position(cand, up_pad, cat)
            placed[ref] = ((cx, cy), rot)
            return down_xy, up_xy

        # The transistor drain points UP at rot 0; its +V-rail glyph is dropped by
        # the power-symbol router directly above the drain pad — no wire here.

        # --- Rs: vertical below the source, VOUT pad up, GND pad down. The
        #     source's GND glyph hangs off Rs's bottom (the only GND pad → one
        #     clean glyph, no rail-merge crossing).
        rs = m["rs"]
        rsx, rsy = stip[0], stip[1] + 7.62
        _rs_down, rs_up = _place_vertical(rs, m["gnd_net"], m["vout_net"],
                                          rsx, rsy)
        # VOUT: source tip straight down to Rs's top pad.
        wires.append(WireSeg(a=(stip[0], stip[1]), b=(rs_up[0], rs_up[1]),
                             net=m["vout_net"]))

        handled = {m["vout_net"]}

        # --- Cout: horizontal to the RIGHT of the source, VOUT pad facing left
        #     (toward the source), OUT pad to the right toward the OUT port.
        cout = m["cout"]
        if cout:
            cx, cy = stip[0] + 7.62, stip[1]
            cout_part = parts[cout]
            cout_vout_pad = _pad_on(cout, m["vout_net"])
            cout_rot = _orient_two_pin(cout_part, cat, cout_vout_pad, (-1.0, 0.0))
            cout_cand = replace(cout_part, at_mm=(cx, cy), rotation_deg=cout_rot)
            cout_vout_xy = pin_world_position(cout_cand, cout_vout_pad, cat)
            placed[cout] = ((cx, cy), cout_rot)
            # VOUT: source tip straight right to Cout's VOUT pad.
            wires.append(WireSeg(a=(stip[0], stip[1]),
                                 b=(cout_vout_xy[0], cout_vout_xy[1]),
                                 net=m["vout_net"]))

        # --- Rg: horizontal to the LEFT of the gate, GATE pad facing right.
        rg = m["rg"]
        if rg:
            rgx, rgy = gtip[0] - 7.62, gtip[1]
            rg_part = parts[rg]
            rg_gate_pad = _pad_on(rg, m["gate_net"])
            rg_rot = _orient_two_pin(rg_part, cat, rg_gate_pad, (1.0, 0.0))
            rg_cand = replace(rg_part, at_mm=(rgx, rgy), rotation_deg=rg_rot)
            rg_gate_xy = pin_world_position(rg_cand, rg_gate_pad, cat)
            placed[rg] = ((rgx, rgy), rg_rot)
            # GATE: Rg gate pad to the transistor gate tip.
            wires.append(WireSeg(a=(rg_gate_xy[0], rg_gate_xy[1]),
                                 b=(gtip[0], gtip[1]), net=m["gate_net"]))
            handled.add(m["gate_net"])

        # Only the internal signal nets are wired here; GND, the +V rail and the
        # IN/OUT ports are left to the power-symbol / port routers.
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset(handled),
        )


_source_follower: Primitive = register(SourceFollowerPrimitive())
