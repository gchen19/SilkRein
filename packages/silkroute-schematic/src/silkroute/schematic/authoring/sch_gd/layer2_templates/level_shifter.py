"""level_shifter motif — recognize-then-draw (motif-library sprint).

The discrete bidirectional MOSFET logic level-shifter — the canonical Philips
AN97055 / SparkFun BSS138 cell — specced by the research note
``design/greenfield/motif_library/research/bjt_mosfet_stages.md`` §3. One N-FET
``Q`` straddles two supply domains: its **source** is the low-voltage bus
(pulled up to the **lower** rail ``VL`` by ``Rpu_L``), its **drain** is the
high-voltage bus (pulled up to the **higher** rail ``VH`` by ``Rpu_H``), and its
**gate** ties to the **lower** rail ``VL`` (the SAME rail as the source-side
pull-up). Pulling the LV bus low turns the FET on and clamps the HV bus low;
released, each side floats up to its own rail — translating the logic level in
both directions.

The DEFINING signature — and the disambiguation from every other discrete
transistor stage — is that the FET's two power terminals are **SIGNAL buses,
each pulled up to a DISTINCT supply rail**, with the **gate on the LOWER of
those two rails** and **neither terminal on GND**:

* vs **mosfet_low_side_switch** (§1): a low-side switch ties its source DIRECTLY
  to GND. Here NO terminal is on GND — source/drain are signal buses — so the
  low-side detector (which requires a GND source pad) never fires, and this one
  requires no GND pad either.
* vs **mosfet_high_side_switch** (§2): a high-side switch puts the source on a
  rail and runs the drain through a load to GND. Here the rail pad is the GATE,
  and the drain reaches a rail through a PULL-UP (not GND through a load) — so
  the high-side detector finds no GND-referenced load and this one requires both
  signal pads to be pulled up to rails.
* vs **common_source_amp** (§5): the amp's gate carries a bias DIVIDER (an R to
  the rail AND an R to GND) plus AC-coupling caps. Here the gate net IS a rail
  (no resistor on it to GND), so the amp's divider test fails and this one keys
  on the gate sitting on a rail.
* vs **source_follower** (§4): a follower's drain sits DIRECTLY on a rail and its
  source reaches GND through ``Rs``. Here the rail pad is the gate and neither
  signal pad reaches GND, so the follower's GND-load test fails.
* vs the **pullup_column** lever: that lever keys on a >=3-pin IC with a fan of
  pull-ups; this cell has no IC (just the FET + two resistors), so it never
  triggers.

Idiomatic drawing (research note §0.3 / §3): the FET drawn **HORIZONTAL** —
``rot=90`` + an x-mirror so the **gate points DOWN** to its ``VL`` glyph, the
**source sits on the LEFT** (LV bus) and the **drain on the RIGHT** (HV bus),
both pointing UP. One pull-up rises above each power terminal to its rail; the
LV / HV buses exit as boundary ports left and right.

Terminals are resolved by NET ROLE (gate->lower rail, source->pull-up to that
same rail, drain->pull-up to the higher rail), NEVER by a hardcoded pad string
(research note §0.2: this install's ``Device:Q_NMOS`` uses LETTER pads
``G/S/D``). The two supply rails are left to the power-symbol router (never
claimed in ``handled_nets``, per ``decoupler.py`` / ``source_follower.py``); only
the internal signal buses SDA_LV + SDA_HV are wired + port-labelled here.

Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism.
"""
from __future__ import annotations

from dataclasses import replace

from ...sch.geometry import pin_world_position
from ...sch.power_symbols import power_symbol_for
from .._util import _is_transistor_ref, _lib_id
from ..ir import LabelGlyph, LocalLayout, PinRef, WireSeg
from ..layer1_geometry.orient import _orient_two_pin

# Reuse the mosfet_low_side_switch helpers (do NOT edit that file): the GND test,
# the per-ref net index and the pad->net map are identical net-role primitives,
# and common_source_amp already imports them the same way.
from .mosfet_low_side_switch import _is_gnd, _net_index, _pads_of
from .primitive import Match, Primitive, TemplateContext, register

_GRID = 7.62        # one 0.3in pin pitch
_PU_GAP = 12.7      # vertical gap from a power-terminal tip up to its pull-up
_PORT_STUB = 7.62   # horizontal stub from a power-terminal tip out to its port


def _is_rail(net_name: str) -> bool:
    """A +V supply rail: backed by a power symbol but NOT a GND/VSS/VEE rail."""
    return bool(power_symbol_for(net_name)) and not _is_gnd(net_name)


class LevelShifterPrimitive:
    """Discrete bidirectional MOSFET level-shifter drawn in the canonical
    horizontal straddle (gate down to the lower rail, source left on the LV bus,
    drain right on the HV bus, one pull-up rising to each rail)."""

    name = "level_shifter"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        circuit = ctx.circuit
        parts = ctx.part_at
        pin_counts, nets_of = _net_index(circuit)
        out: list[Match] = []

        def _pullup_on(net_name, q):
            """(r_ref, rail_net) for the first 2-pin ``R*`` on ``net_name`` whose
            OTHER net is a +V rail (the pull-up), else None."""
            members = {r for net in circuit.nets if net.name == net_name
                       for (r, _p) in net.nodes if r != q}
            for r in sorted(members):
                if not (r.startswith("R") and pin_counts.get(r, 0) == 2
                        and r in parts):
                    continue
                other = [n for n in nets_of.get(r, []) if n.name != net_name]
                if len(other) == 1 and _is_rail(other[0].name):
                    return r, other[0].name
            return None

        for q in sorted(parts):
            if not _is_transistor_ref(q, parts) or pin_counts.get(q, 0) != 3:
                continue
            qpads = _pads_of(circuit, q)
            if len(qpads) != 3:
                continue

            # --- polarity: the canonical shifter is an N-FET (gate referenced to
            #     the LOWER rail). Exclude explicit P-type lib_ids; N-type and
            #     unannotated Conn placeholders pass.
            _sym = (_lib_id(parts[q]) or "").upper()
            if "PMOS" in _sym or "PNP" in _sym or "PJFET" in _sym:
                continue

            # --- gate: the lone pad sitting on a +V rail (the lower rail VL). The
            #     other two pads must be SIGNAL buses (not power), each with a
            #     pull-up to a rail — this is what separates the shifter from a
            #     load switch (whose rail pad is the source/drain, not the gate).
            rail_pads = [p for p, n in qpads.items() if _is_rail(n)]
            if len(rail_pads) != 1:
                continue
            gate_pad = rail_pads[0]
            gate_rail = qpads[gate_pad]

            sig_pads = [p for p in qpads if p != gate_pad]
            if any(power_symbol_for(qpads[p]) for p in sig_pads):
                continue  # both non-gate terminals must be plain signal buses

            # --- each signal bus pulled up to a rail; the two rails DISTINCT.
            pu = {p: _pullup_on(qpads[p], q) for p in sig_pads}
            if any(v is None for v in pu.values()):
                continue
            rails = {v[1] for v in pu.values()}
            if len(rails) != 2:
                continue  # must straddle TWO different rails

            # --- the gate's rail must be one of the two pull-up rails (the LOWER
            #     rail VL): the signal pad pulled up to THAT rail is the SOURCE
            #     (LV side); the other is the DRAIN (HV side).
            if gate_rail not in rails:
                continue
            source_pad = next((p for p in sig_pads if pu[p][1] == gate_rail), None)
            drain_pad = next((p for p in sig_pads if p != source_pad), None)
            if source_pad is None or drain_pad is None:
                continue

            rpu_l, _vl = pu[source_pad]
            rpu_h, vh_net = pu[drain_pad]

            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(q, gate_pad),
                member_refs=(q, rpu_l, rpu_h),
                meta={
                    "q": q, "gate_pad": gate_pad, "source_pad": source_pad,
                    "drain_pad": drain_pad, "gate_rail": gate_rail,
                    "lv_net": qpads[source_pad], "hv_net": qpads[drain_pad],
                    "vl_net": gate_rail, "vh_net": vh_net,
                    "rpu_l": rpu_l, "rpu_h": rpu_h,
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

        # Canonical horizontal straddle: pick the (rotation, mirror) that puts the
        # GATE lowest (pointing DOWN to its VL glyph), the SOURCE on the LEFT (LV
        # bus) and the DRAIN on the RIGHT (HV bus). Resolved by GEOMETRY so it
        # holds for any transistor symbol (a single rotation can't both stand the
        # FET on its side AND keep source-left/drain-right — an x-mirror supplies
        # the reflection, the proven placed_mirror plumbing the opamp gates use).
        best = None
        for rot in (0.0, 90.0, 180.0, 270.0):
            for mir in (None, "x", "y"):
                cand = replace(qpart, at_mm=(qx, qy), rotation_deg=rot, mirror=mir)
                try:
                    g = pin_world_position(cand, m["gate_pad"], cat)
                    s = pin_world_position(cand, m["source_pad"], cat)
                    d = pin_world_position(cand, m["drain_pad"], cat)
                except Exception:
                    continue
                gate_below = g[1] - max(s[1], d[1])  # >0 ⇒ gate is the lowest pin
                drain_right = d[0] - s[0]             # >0 ⇒ drain right of source
                score = (round(gate_below, 3), round(drain_right, 3))
                if best is None or score > best[0]:
                    best = (score, rot, mir)
        if best is None:
            return LocalLayout()
        _score, q_rot, q_mir = best

        q0 = replace(qpart, at_mm=(qx, qy), rotation_deg=q_rot, mirror=q_mir)
        try:
            stip = pin_world_position(q0, m["source_pad"], cat)
            dtip = pin_world_position(q0, m["drain_pad"], cat)
        except Exception:
            return LocalLayout()

        placed: dict = {q: ((qx, qy), q_rot)}
        placed_mirror: dict = {q: q_mir} if q_mir else {}
        wires: list[WireSeg] = []
        labels: list[LabelGlyph] = []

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

        # --- Rpu_L: vertical ABOVE the source tip, LV pad DOWN, VL pad UP. Its VL
        #     glyph is dropped by the power router above its top pad; the source
        #     tip rises to its bottom pad.
        rl_down, _rl_up = _place_vertical(
            m["rpu_l"], m["lv_net"], m["vl_net"], stip[0], stip[1] - _PU_GAP)
        wires.append(WireSeg(a=(stip[0], stip[1]), b=(rl_down[0], rl_down[1]),
                             net=m["lv_net"]))

        # --- Rpu_H: vertical ABOVE the drain tip, HV pad DOWN, VH pad UP.
        rh_down, _rh_up = _place_vertical(
            m["rpu_h"], m["hv_net"], m["vh_net"], dtip[0], dtip[1] - _PU_GAP)
        wires.append(WireSeg(a=(dtip[0], dtip[1]), b=(rh_down[0], rh_down[1]),
                             net=m["hv_net"]))

        # --- LV bus exits LEFT off the source tip as a boundary port; HV bus exits
        #     RIGHT off the drain tip. Text grows OUTWARD (left-edge port reads
        #     justify=right, right-edge port justify=left) — the gold convention.
        lv_lbl = (stip[0] - _PORT_STUB, stip[1])
        wires.append(WireSeg(a=(stip[0], stip[1]), b=lv_lbl, net=m["lv_net"]))
        labels.append(LabelGlyph(at=lv_lbl, net=m["lv_net"],
                                 justify="right", is_port=True))

        hv_lbl = (dtip[0] + _PORT_STUB, dtip[1])
        wires.append(WireSeg(a=(dtip[0], dtip[1]), b=hv_lbl, net=m["hv_net"]))
        labels.append(LabelGlyph(at=hv_lbl, net=m["hv_net"],
                                 justify="left", is_port=True))

        # The gate sits on the lower rail VL: its glyph is dropped by the power
        # router directly BELOW the gate pad (gate points down) — no wire here,
        # exactly as source_follower leaves its drain-on-rail glyph to the router.
        # Only the internal signal buses are claimed; the two +V rails are left to
        # the power-symbol router (never claimed in handled_nets).
        return LocalLayout(
            placed_parts=placed,
            placed_mirror=placed_mirror,
            wires=wires,
            labels=labels,
            handled_nets=frozenset({m["lv_net"], m["hv_net"]}),
        )


_level_shifter: Primitive = register(LevelShifterPrimitive())
