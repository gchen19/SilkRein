"""mosfet_low_side_switch motif — recognize-then-draw (motif-library sprint).

The keystone discrete-transistor motif (research note
``design/greenfield/motif_library/research/bjt_mosfet_stages.md`` §1): a
**standalone** low-side N-MOSFET / NPN switch. A logic-level gate-drive net
(a port / label, NOT a >=3-pin IC pin) drives the transistor through a gate
series resistor ``Rg``; an optional pull-down ``Rpd`` holds it off; the
transistor sinks a load (an inductor coil / resistor / LED chain) from a ``+V``
rail to GND, with an optional flyback diode across the load.

This is the STANDALONE half of the §1 split: the research note assigns the
MCU-*pin*-adjacent case to the already-shipped ``lane_arbiter`` gate-drive
detector (which lanes the chain beside one IC edge), and recommends a Tier-A
primitive for the standalone case driven by a label/port. The two are kept
disjoint by the gate guard below: this motif fires ONLY when ``Rg``'s driver
side does NOT reach a >=3-pin IC — so it never collides with ``lane_arbiter`` on
``mosfet_gate_drive`` (whose gate R goes to the MCU U1).

Idiomatic drawing (research note §0.3 / §1): transistor body VERTICAL, drain UP
to the load + rail, source DOWN to GND, gate from the LEFT through ``Rg``, the
pull-down ``Rpd`` straight down to GND beneath the gate node, the flyback diode
BESIDE the load reverse-biased rail-to-drain (cathode up).

Terminals are resolved by NET ROLE (source→GND, drain→load→rail, gate←Rg),
NEVER by a hardcoded pad string (research note §0.2: this install's
``Device:Q_NMOS`` uses LETTER pads ``G/S/D``). GND and the ``+V`` rail are left
to the power-symbol router (never claimed in ``handled_nets``, per
``decoupler.py``); only the internal signal nets GATE + DRAIN are wired here.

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


class MosfetLowSideSwitchPrimitive:
    """Standalone low-side N-MOSFET/NPN switch drawn in the canonical vertical
    arrangement (drain up to the load, source down to GND, gate from the left
    through Rg, optional pull-down + flyback diode)."""

    name = "mosfet_low_side_switch"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        parts = ctx.part_at
        pin_counts, nets_of = _net_index(circuit)
        out: list[Match] = []

        # A current-mirror leg (base/gate-tied + diode-connected pair) reads as a
        # low-side switch per-transistor (emitter on GND + a base), but it's a matched
        # PAIR owned by the current_mirror lever — never a switch. Exclude both legs.
        from ..layer3_judgment.detectors import _current_mirror_pair
        _cm = _current_mirror_pair(circuit, parts)
        _cm_legs = set(_cm) if _cm else set()

        for q in sorted(parts):
            if q in _cm_legs:
                continue
            if not _is_transistor_ref(q, parts) or pin_counts.get(q, 0) != 3:
                continue
            qpads = _pads_of(circuit, q)
            if len(qpads) != 3:
                continue

            # --- source: the pad on the GND rail (this is what makes it low-side)
            source_pad = next((p for p, n in qpads.items() if _is_gnd(n)), None)
            if source_pad is None:
                continue
            # The source pad sitting on the GND rail itself == a DIRECT low-side
            # tie (no degeneration R in series) — the switch vs amplifier /
            # current-sink separator (research note §1 disambiguation). A
            # degenerated stage would put the source on a separate sense node
            # that only reaches GND through Rs/Re, so source_pad wouldn't resolve
            # to GND here at all.

            # --- gate: pin-type 'input' if the symbol exposes it, else the
            #     non-source pad whose net carries the gate series R.
            lib = _lib_id(parts[q])
            gate_pad = None
            for p in qpads:
                if p == source_pad:
                    continue
                try:
                    if (ctx.catalog.pin_type(lib, p) or "").lower() == "input":
                        gate_pad = p
                        break
                except Exception:
                    pass

            # Resolve the gate series R (Rg) on the gate net, plus optional Rpd.
            def _gate_drive_on(net_name):
                """(rg_ref, gate_drv_net, rpd_ref) for ``net_name`` as the gate
                net, or None. Rg = a 2-pin R whose OTHER net carries NO >=3-pin
                IC (the standalone guard that excludes the lane_arbiter MCU-pin
                case). Rpd = an optional 2-pin R from the gate net to GND."""
                members = {r for net in circuit.nets if net.name == net_name
                           for (r, _p) in net.nodes if r != q}
                rs = sorted(r for r in members
                            if r.startswith("R") and pin_counts.get(r, 0) == 2)
                rg = rpd = drv = None
                for r in rs:
                    other = [n for n in nets_of.get(r, []) if n.name != net_name]
                    if len(other) != 1:
                        continue
                    onet = other[0]
                    if _is_gnd(onet.name):
                        rpd = r
                        continue
                    # driver side must not reach a >=3-pin IC (standalone).
                    has_ic = any(pin_counts.get(rr, 0) >= 3 and rr in parts
                                 and not _is_transistor_ref(rr, parts)
                                 for (rr, _p) in onet.nodes if rr != r)
                    if has_ic:
                        return None
                    if rg is None:
                        rg, drv = r, onet.name
                if rg is None:
                    return None
                return rg, drv, rpd

            gate_info = None
            if gate_pad is not None:
                gate_info = _gate_drive_on(qpads[gate_pad])
            else:
                # fall back: the non-source pad that resolves a gate drive.
                for p in qpads:
                    if p == source_pad:
                        continue
                    gi = _gate_drive_on(qpads[p])
                    if gi is not None:
                        gate_pad, gate_info = p, gi
                        break
            if gate_pad is None or gate_info is None:
                continue
            rg_ref, gate_drv_net, rpd_ref = gate_info

            # --- drain: the remaining pad. Must reach a +V rail through a 2-pin
            #     load (the switched element). Optional flyback diode across it.
            drain_pad = next((p for p in qpads
                              if p not in (source_pad, gate_pad)), None)
            if drain_pad is None:
                continue
            drain_net = qpads[drain_pad]
            if _is_gnd(drain_net) or power_symbol_for(drain_net):
                continue
            drain_members = {r for net in circuit.nets if net.name == drain_net
                             for (r, _p) in net.nodes if r != q}
            load_ref = flyback_ref = rail_net = None
            for r in sorted(drain_members):
                if pin_counts.get(r, 0) != 2 or r not in parts:
                    continue
                other = [n for n in nets_of.get(r, []) if n.name != drain_net]
                if len(other) != 1:
                    continue
                onet = other[0]
                # the load/flyback far side must be a +V rail (not GND).
                if not power_symbol_for(onet.name) or _is_gnd(onet.name):
                    continue
                rail_net = onet.name
                if r.startswith("D") or "diode" in (
                        (getattr(parts[r], "value", "") or "")
                        + " " + _lib_id(parts[r])).lower():
                    flyback_ref = r
                else:
                    load_ref = r
            if load_ref is None or rail_net is None:
                continue

            members = [q, rg_ref, load_ref]
            if rpd_ref:
                members.append(rpd_ref)
            if flyback_ref:
                members.append(flyback_ref)
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(q, gate_pad),
                member_refs=tuple(members),
                meta={
                    "q": q, "gate_pad": gate_pad, "drain_pad": drain_pad,
                    "source_pad": source_pad, "gate_net": qpads[gate_pad],
                    "drain_net": drain_net, "rail_net": rail_net,
                    "gate_drv_net": gate_drv_net,
                    "rg": rg_ref, "rpd": rpd_ref, "load": load_ref,
                    "flyback": flyback_ref,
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
            # generic resolve (covers non-1/2 pads)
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

        # --- LOAD: vertical above the drain, DRAIN pad down, rail pad up.
        load = m["load"]
        lx = dtip[0]
        ly = dtip[1] - 7.62
        l_down, l_up = _place_vertical(load, m["drain_net"], m["rail_net"], lx, ly)
        # DRAIN: Q drain tip up to the load's bottom pad.
        wires.append(WireSeg(a=(dtip[0], dtip[1]), b=(l_down[0], l_down[1]),
                             net=m["drain_net"]))

        # --- FLYBACK: vertical beside the load, anode(DRAIN) down, cathode up.
        fb = m["flyback"]
        if fb:
            fx = dtip[0] + 7.62
            f_down, _f_up = _place_vertical(fb, m["drain_net"], m["rail_net"],
                                            fx, ly)
            # DRAIN: across from the load's bottom pad to the flyback anode.
            wires.append(WireSeg(a=(l_down[0], l_down[1]),
                                 b=(f_down[0], f_down[1]), net=m["drain_net"]))

        # --- Rg: horizontal to the LEFT of the gate, GATE pad facing right.
        rg = m["rg"]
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

        # --- Rpd: vertical pull-down dropping from the Rg→gate junction (left of
        #     the source column), GATE pad up, GND down. Its GND pin is dropped
        #     well BELOW the source's so the power-symbol router gives the source
        #     and the pull-down each its own clean GND glyph (the research note's
        #     "two separate GND glyphs" idiom). A shallower drop leaves the two
        #     GND pins close enough that the router merges them onto one glyph and
        #     runs the connecting wire THROUGH its PWR_FLAG body (measured: HARD
        #     wire_through_own_power_body); _RPD_DROP_MM clears that.
        _RPD_DROP_MM = 19.05
        rpd = m["rpd"]
        if rpd:
            px, py = rg_gate_xy[0], gtip[1] + _RPD_DROP_MM
            gnd_net = _q_source_net(ctx, q)
            _rpd_down, rpd_up = _place_vertical(rpd, gnd_net, m["gate_net"], px, py)
            # GATE: drop straight down from the Rg→gate junction to Rpd's top pad.
            wires.append(WireSeg(a=(rg_gate_xy[0], rg_gate_xy[1]),
                                 b=(rpd_up[0], rpd_up[1]), net=m["gate_net"]))

        # Only the internal signal nets are fully wired here; GND, the +V rail,
        # and the GATE_DRV port are left to the power-symbol / port routers.
        return LocalLayout(
            placed_parts=placed,
            wires=wires,
            handled_nets=frozenset({m["gate_net"], m["drain_net"]}),
        )


def _q_source_net(ctx, q) -> str:
    """The GND net on the transistor's source pad."""
    for net in ctx.circuit.nets:
        if any(r == q for r, _p in net.nodes) and _is_gnd(net.name):
            return net.name
    return "GND"


_mosfet_low_side_switch: Primitive = register(MosfetLowSideSwitchPrimitive())
