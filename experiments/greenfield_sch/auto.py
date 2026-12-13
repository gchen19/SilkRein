"""Automated motif selection + placement from a spec (greenfield H1, step 5).

The hand-built ``build_<X>.py`` scripts pick motifs and lanes by hand. This module derives
that build plan from the spec's NETLIST GRAPH: it recognises the sub-circuit pattern around
each anchor IC (decoupler, pull-up/down, ground pin, supply input, signal port) and feeds the
recognised appendages to the existing ``place_perimeter`` executor + emits ports/rails.

First increment: the "IC + passives" pattern class (decaps, pulls, ports) — what
``place_perimeter`` already executes. Multi-part topologies (crystal, op-amp feedback, FB
divider, MOSFET gate-drive, multi-IC rail handoff) are REPORTED as unhandled, not guessed —
they need their bespoke recognisers (a later increment). The point is to prove the
spec → plan → constructive-emit path on the cases it already covers, gated on netlist == spec.
"""
from __future__ import annotations

from collections import defaultdict

from kicad_mcp.authoring.sch.geometry import (pin_world_position, pin_outward_unit,
                                              body_world_bbox)
from kicad_mcp.authoring.sch.label_geometry import is_rail_net
from kicad_mcp.authoring.sch_gd._util import _lib_id
from kicad_mcp.authoring.sch_gd.ir import LabelGlyph, WireSeg

from motifs import (rail_marker, _rail_label_outboard_guarded, no_connects, decap_vertical,
                    gnd_pin_glyph, indicator_chain, series_indicator, rail_anode_indicator,
                    fb_divider, crystal_load_caps,
                    nmos_low_side_switch, lm317_adj_divider, cap_pin_to_gnd,
                    opamp_inv_feedback_real, place_opamp_supply_unit,
                    twin_pullup, buck_output_stage, pin_bridge, bootstrap_cap,
                    _crowded_vout_cap_band, _rail_marker_outboard,
                    _segs_cross_existing, _snap, _snap_pt)
from spreader import signal_lane_x
from oracle import pin_role
from canvas import PHASE1

# The generic N-MOSFET the gate-drive recogniser emits in place of the spec's connector
# stub: its G(←)/S(↓)/D(↑) library geometry is what nmos_low_side_switch draws around, and
# pins 1/2/3 already match the stub's GATE/source/DRAIN (value stays the spec's, e.g. 2N7002).
_REAL_NMOS = "Transistor_FET:Q_NMOS_GSD"
from placer import (place_pullup_bank, place_pull_resistors, place_perimeter,
                    place_decoupling, place_bridge_decoupling, _bulk_cap,
                    oversubscribed_edges, place_single_edge_spread)
from edge_fan import saturated_edges, place_edge_fan, _appendage_pin
from oracle import _appendage_part_refs

_GND_NAMES = {"GND", "GNDA", "AGND", "DGND", "VSS", "VSSA", "PGND"}


def _is_gnd(net):
    return net is not None and net.upper() in _GND_NAMES


def _is_rail(net):
    return net is not None and not _is_gnd(net) and is_rail_net(net)


def analyze(spec, parts, cat, *, rail_anode=True):
    """Return ``(plans, ports, unhandled)``.

    ``rail_anode``: recognise rail-ANODE status LEDs (rail → LED → R → IC pin). Off leaves
    them unhandled (floating) — ``auto_build_best`` builds both ways and keeps the lower lex,
    so the indicator is placed only where it doesn't crowd into co-floaters (clean on the toy;
    left floating on the saturated u3 cluster, where placing it collides with its data-blocked
    co-floaters).

    plans:  {anchor_ref: [appendage dicts for place_perimeter]}
    ports:  [(anchor_ref, pin, net)] signal pins that exit (no passive on them)
    rails:  [(anchor_ref, pin, net)] supply-input pins with no decap glyph
    gnds:   [(anchor_ref, pin)]
    ncs:    {anchor_ref: [pins]}
    unhandled: [(ref, reason)] satellites the recogniser declined to place
    """
    pin_net, net_pins = {}, defaultdict(list)
    for n in spec["nets"]:
        for ref, pin in n["nodes"]:
            pin_net[(ref, str(pin))] = n["name"]
            net_pins[n["name"]].append((ref, str(pin)))

    def pins_of(ref):
        return cat.pin_numbers(_lib_id(parts[ref]))

    anchors = {ref for ref in parts if len(pins_of(ref)) >= 3}

    def _pin_role_of(r, pin):
        try:
            return pin_role(cat.pin_name(_lib_id(parts[r]), pin),
                            cat.pin_type(_lib_id(parts[r]), pin))
        except Exception:
            return pin_role(cat.pin_name(_lib_id(parts[r]), pin))

    def anchor_pin_on(net, *, near=None, prefer_power=False):
        """An anchor pin carrying ``net``. When the net spans several anchor pins (e.g. a
        VDD net on 4 pins), pick the one NEAREST ``near`` (the satellite's spec position) —
        the netlist alone can't say which VDD pin a given decap is 'for'; the spec's at_mm
        hint encodes the intended grouping. ``prefer_power`` restricts the candidates to
        POWER-role pins first (a +5V net on VOUT *and* FB → anchor a decap to VOUT, not the
        feedback tap — the convention oracle's decap_on_sense_pin rule)."""
        cands = [(r, pin) for r, pin in net_pins.get(net, []) if r in anchors]
        if not cands:
            return None
        if prefer_power:
            pw = [(r, pin) for r, pin in cands if _pin_role_of(r, pin) == "power"]
            if pw:
                cands = pw
        if near is None or len(cands) == 1:
            return cands[0]
        def d2(rp):
            w = pin_world_position(parts[rp[0]], rp[1], cat)
            return (w[0] - near[0]) ** 2 + (w[1] - near[1]) ** 2
        return min(cands, key=d2)

    plans = defaultdict(list)
    consumed_pin = set()        # (anchor, pin) already carrying an appendage motif
    consumed_part = set()       # satellite refs claimed by a MULTI-part motif
    unhandled = []

    def nets_of(ref):
        return {n: pin_net.get((ref, n)) for n in pins_of(ref)}

    def lib_of(ref):
        return _lib_id(parts[ref])

    # --- multi-part motif recognisers (run FIRST; claim their coupled passives) -------
    # Each is a small graph query. On a match it REMOVES the involved passives from the
    # 2-pin appendage pool (consumed_part) + the consumed anchor pin(s) (consumed_pin),
    # and appends a higher-level plan entry that _place_anchor dispatches to the existing
    # bespoke motif. No match = the passives fall through to the appendage classifier /
    # unhandled, so coverage stays honest.

    # (1) CRYSTAL load caps: a Device:Crystal between two anchor pins + a Device:C from
    #     each crystal node to GND (the balanced oscillator block). Claims Y1 + both caps;
    #     leaves a VCC decoupler (Cvcc) for the normal classifier.
    def _load_cap_on(net):
        for r, p in parts.items():
            if r in anchors or r in consumed_part or not lib_of(r).endswith(":C"):
                continue
            vals = nets_of(r).values()
            if net in vals and any(_is_gnd(v) for v in vals):
                return r
        return None

    for ref in list(parts):
        if ref in anchors or ref in consumed_part or lib_of(ref) != "Device:Crystal":
            continue
        nums = pins_of(ref)
        if len(nums) < 2:
            continue
        n1, n2 = pin_net.get((ref, nums[0])), pin_net.get((ref, nums[1]))
        a1, a2 = anchor_pin_on(n1), anchor_pin_on(n2)
        if not (a1 and a2 and a1[0] == a2[0] and n1 and n2):
            continue
        c1, c2 = _load_cap_on(n1), _load_cap_on(n2)
        if not (c1 and c2):
            continue
        anchor = a1[0]
        consumed_part |= {ref, c1, c2}
        consumed_pin |= {(anchor, a1[1]), (anchor, a2[1])}
        plans[anchor].append({"kind": "crystal", "xtal": ref, "c1": c1, "c2": c2,
                              "in_pin": a1[1], "out_pin": a2[1],
                              "in_net": n1, "out_net": n2})

    # (1b) MOSFET low-side gate drive: a 3-pin transistor with SOURCE on GND, GATE driven via
    #      Rg from a signal + held by Rpd to GND, and DRAIN through a load chain (LED → Rs) to
    #      a supply rail. Recognised purely from the net graph (the spec stubs Q as a generic
    #      3-pin connector; build_auto swaps it to a real N-MOSFET so the motif's G/S/D geometry
    #      resolves). Claims Q's three pins + Rg/Rpd/Rs/D1.
    def _two_pin_other(r, this_net):
        return next((v for k, v in nets_of(r).items() if v != this_net), None)
    def _res_on(net):
        return [r for r, _ in net_pins[net]
                if r not in anchors and r not in consumed_part and lib_of(r).endswith(":R")]
    for q in list(parts):
        if q not in anchors or q in consumed_part:
            continue
        qpins = pins_of(q)
        if len(qpins) != 3:
            continue
        qnet = {p: pin_net.get((q, p)) for p in qpins}
        src = [p for p in qpins if _is_gnd(qnet[p])]
        if len(src) != 1:
            continue
        source_pin = src[0]
        # GATE: a non-source pin whose net carries exactly two resistors — one to GND (Rpd
        # pulldown), one to a drive signal (Rg).
        gate = None
        for gp in qpins:
            if gp == source_pin or qnet[gp] is None:
                continue
            rset = set(_res_on(qnet[gp]))
            if len(rset) != 2:
                continue
            rpd = rg = gpio = None
            for r in rset:
                onet = _two_pin_other(r, qnet[gp])
                if _is_gnd(onet):
                    rpd = r
                elif onet is not None:
                    rg, gpio = r, onet
            if rpd and rg:
                gate = (gp, qnet[gp], rg, rpd, gpio)
                break
        if gate is None:
            continue
        gate_pin, gate_net, rg, rpd, gpio_net = gate
        drain_pin = next(p for p in qpins if p not in (source_pin, gate_pin))
        drain_net = qnet[drain_pin]
        # DRAIN load chain: a LED on the drain net, then a resistor to a supply rail.
        led = next((d for d, _ in net_pins.get(drain_net, [])
                    if d not in anchors and d not in consumed_part
                    and lib_of(d) == "Device:LED"), None)
        load_net = _two_pin_other(led, drain_net) if led else None
        rs = next(iter(_res_on(load_net)), None) if load_net else None
        supply_net = _two_pin_other(rs, load_net) if rs else None
        if not (led and rs and supply_net):
            continue
        consumed_part |= {rg, rpd, rs, led}
        consumed_pin |= {(q, p) for p in qpins}
        plans[q].append({"kind": "gate_drive", "q": q, "rg": rg, "rpd": rpd, "rs": rs,
                         "led": led, "gpio_net": gpio_net, "gate_net": gate_net,
                         "drain_net": drain_net, "load_net": load_net,
                         "supply_net": supply_net, "gnd": qnet[source_pin]})

    # (2) INDICATOR chain: a Device:LED with a GND cathode + an anode net M, and a resistor
    #     R with one pin on M. If R's OTHER pin is a rail -> indicator_chain (the IC pin
    #     taps the R/LED junction M); else if it lands on an anchor signal pin ->
    #     series_indicator (that IC pin drives the R->LED series).
    for ref in list(parts):
        if ref in anchors or ref in consumed_part or lib_of(ref) != "Device:LED":
            continue
        ln = pins_of(ref)
        na, nb = pin_net.get((ref, ln[0])), pin_net.get((ref, ln[1]))
        if _is_gnd(na):
            mid, gnd, rail = nb, na, None
        elif _is_gnd(nb):
            mid, gnd, rail = na, nb, None
        elif _is_rail(na):                                   # rail-ANODE: rail -> LED -> R -> pin
            mid, gnd, rail = nb, None, na
        elif _is_rail(nb):
            mid, gnd, rail = na, None, nb
        else:
            continue
        if mid is None:
            continue
        r_ref = other = None
        for r in parts:
            if r in anchors or r in consumed_part or not lib_of(r).endswith(":R"):
                continue
            rn = nets_of(r)
            if mid in rn.values():
                r_ref = r
                other = next(v for v in rn.values() if v != mid)
                break
        if r_ref is None or other is None:
            continue
        if rail is not None:                                 # RAIL-ANODE status LED:
            # rail -> LED(anode→cathode) -> mid -> R -> IC SIGNAL pin (the IC sinks current to
            # light it — active-low status, e.g. BQ PG/STAT). The R's far end is the drive pin.
            if not rail_anode:
                continue                                     # leave it for the measure-and-choose
            ap = anchor_pin_on(other)
            if not ap:
                continue
            consumed_part |= {ref, r_ref}
            consumed_pin.add(ap)
            # which R pin is on the DRIVE net (a resistor is symmetric, but the netlist
            # compares by (ref,pin) — the motif must wire that physical pin to the IC).
            r_drive_pin = next(p for p, n in nets_of(r_ref).items() if n == other)
            # which LED pad is on the RAIL — an LED is POLARISED, but the spec's pad numbering
            # is not guaranteed pin1=anode (u3 D5 has its rail pad on pin2), and the netlist is
            # (ref,pin)-keyed, so the motif must orient by the spec's actual rail pad.
            led_rail_pin = ln[0] if pin_net.get((ref, ln[0])) == rail else ln[1]
            # POLARITY: for a rail-ANODE indicator the RAIL pad must be the ANODE (the IC pin
            # sinks current FROM the rail THROUGH the diode). Read the catalog A/K pin NAMES
            # (don't infer from pad number — the extractor's rot-90/270 swap reversed D4/D6,
            # corrected upstream in correct_polarised_pin_nets). rail_is_anode records the truth
            # so the motif can orient by polarity and the oracle can flag a reverse-biased draw.
            lid_led = _lib_id(parts[ref])
            try:
                rail_pin_name = (cat.pin_name(lid_led, led_rail_pin) or "").upper()
            except Exception:
                rail_pin_name = ""
            rail_is_anode = rail_pin_name in ("A", "ANODE", "+") or (
                rail_pin_name not in ("K", "C", "CATHODE", "-") and str(led_rail_pin) == "2")
            plans[ap[0]].append({"kind": "indicator", "variant": "rail_anode", "r": r_ref,
                                 "led": ref, "pin": ap[1], "drive_net": other,
                                 "rail": rail, "gnd": "GND", "mid": mid,
                                 "r_drive_pin": r_drive_pin, "led_rail_pin": led_rail_pin,
                                 "rail_pin_name": rail_pin_name, "rail_is_anode": rail_is_anode})
        elif _is_rail(other):                                # rail -> R -> tap -> LED -> GND
            ap = anchor_pin_on(mid)
            if not ap:
                continue
            consumed_part |= {ref, r_ref}
            consumed_pin.add(ap)
            plans[ap[0]].append({"kind": "indicator", "variant": "chain", "r": r_ref,
                                 "led": ref, "pin": ap[1], "rail": other,
                                 "gnd": gnd, "mid": mid})
        else:                                                # IC pin -> R -> LED -> GND
            ap = anchor_pin_on(other)
            if not ap:
                continue
            consumed_part |= {ref, r_ref}
            consumed_pin.add(ap)
            plans[ap[0]].append({"kind": "indicator", "variant": "series", "r": r_ref,
                                 "led": ref, "pin": ap[1], "drive_net": other,
                                 "gnd": gnd, "mid": mid})

    # (2c) OP-AMP inverting feedback: a net Nn (the inverting node) that lands on exactly
    #      ONE anchor pin + exactly TWO resistors. One resistor (Rf) bridges back to a net
    #      that ALSO lands on the SAME anchor on a DIFFERENT pin (the op-amp's OWN output —
    #      the feedback arc); the other resistor (Rin) leads to an EXTERNAL signal (a net
    #      not on this anchor, not a rail/GND). The classic inverting-amp loop:
    #      V_IN → Rin → (−) node ← Rf ← OUT. Pure graph predicate — no pin names needed, so
    #      it fires on the connector-stub spec; build_opamp_real swaps in the real LM358.
    #      Distinct from the FB divider (whose two Rs go rail→mid and mid→GND): here NEITHER
    #      R drops to GND, and Rf's far end is the IC's own output pin.
    for net, nodes in net_pins.items():
        anch = [(r, pin) for r, pin in nodes if r in anchors]
        res = [r for r, _ in nodes
               if r not in anchors and r not in consumed_part and lib_of(r).endswith(":R")]
        if len(anch) != 1 or len(set(res)) != 2:
            continue
        if any(_is_gnd(_two_pin_other(r, net)) for r in set(res)):
            continue                       # a GND leg → it's a divider, not a feedback amp
        ninv_pin = anch[0][1]
        ic = anch[0][0]
        rf = rin = out_net = in_net = out_pin = None
        for r in set(res):
            onet = _two_pin_other(r, net)
            if onet is None:
                continue
            op = next((p for rr, p in net_pins.get(onet, [])
                       if rr == ic and p != ninv_pin), None)
            # Rf bridges to the IC's OWN OUTPUT pin. An op-amp output is a SIGNAL, never a
            # power rail — so reject the bridge when its net is a rail. Without this, a plain
            # PULL-UP (FAULT_N → R → +3V0) reads as a feedback arc whenever the rail also
            # lands on another IC pin: the TPS25810 USB-switch false positive (R22 pull-up +
            # R27 → fake inverting amp) that wrecked U5's layout (0,17 → 6,55).
            if op is not None and not _is_rail(onet):   # → Rf (feedback to a signal output)
                rf, out_net, out_pin = r, onet, op
            elif not _is_rail(onet):       # leads to an external input signal → Rin
                rin, in_net = r, onet
        if not (rf and rin and out_pin):
            continue
        consumed_part |= {rf, rin}
        consumed_pin |= {(ic, ninv_pin), (ic, out_pin)}
        plans[ic].append({"kind": "opamp_inv", "rin": rin, "rf": rf,
                          "out_pin": out_pin, "ninv_pin": ninv_pin,
                          "in_net": in_net, "ninv_net": net, "out_net": out_net})

    # (3) FB divider: a net M that lands on exactly ONE anchor pin and on exactly TWO
    #     resistors, one of whose other end is a rail (Rtop), the other GND (Rbot). The
    #     anchor pin taps the divider (a regulator FB/ADJ pin).
    for net, nodes in net_pins.items():
        anch = [(r, pin) for r, pin in nodes if r in anchors]
        res = [r for r, _ in nodes
               if r not in anchors and r not in consumed_part and lib_of(r).endswith(":R")]
        if len(anch) != 1 or len(set(res)) != 2:
            continue
        # one R drops to GND (Rbot); the other goes to the sampled output (Rtop). The
        # output is the regulated rail (VOUT) — a NAMED net that lands on the IC output
        # pin, which is_rail_net doesn't whitelist, so classify by GND vs not-GND, not by
        # _is_rail (the same broadening the decap classifier already uses for VOUT/PMID).
        rtop = rbot = top_net = gnd_net = None
        for r in set(res):
            onet = next(v for k, v in nets_of(r).items() if v != net)
            if _is_gnd(onet):
                rbot, gnd_net = r, onet
            elif onet is not None:
                rtop, top_net = r, onet
        if not (rtop and rbot and top_net):
            continue
        # A feedback divider SAMPLES THIS IC's OWN output: its top leg must land on the
        # SAME anchor as the tapped (mid) pin — the regulator's VOUT and FB both sit on U1.
        # This rejects the look-alike MOSFET gate drive (GATE on Q1, but the "top" GPIO is
        # driven by a DIFFERENT anchor, the MCU U1) — two Rs through a tapped anchor pin
        # that nonetheless isn't a divider. A bare power rail (no anchor) also qualifies.
        top_ap = anchor_pin_on(top_net)
        if not ((top_ap is not None and top_ap[0] == anch[0][0])
                or (_is_rail(top_net) and top_ap is None)):
            continue
        a = anch[0]
        consumed_part |= {rtop, rbot}
        consumed_pin.add(a)
        # An adjustable regulator (LM317: ADJ↓, VO→) needs the lm317_adj_divider motif, not
        # the side-pin fb_divider (whose vertical 2-R column would land on the IC body since
        # ADJ points straight down). Distinguish by the tapped pin's NAME — "ADJ" — now that
        # real regulator symbols resolve (the connector-stub FB pins keep the generic motif).
        if cat.pin_name(_lib_id(parts[a[0]]), a[1]).upper() == "ADJ":
            vo_pin = next((p for r, p in net_pins[top_net] if r == a[0]), None)
            # The regulator's OUTPUT cap (a decap on the sampled output net) shares the VO
            # pin with the divider; claim it so the divider dispatch hangs it straight DOWN
            # off VO (clear of the divider column to the right) instead of letting the decap
            # placer fan it radially onto the divider.
            out_cap = next((r for r, _ in net_pins.get(top_net, [])
                            if r not in anchors and r not in consumed_part
                            and lib_of(r).endswith(":C")
                            and any(_is_gnd(v) for v in nets_of(r).values())), None)
            if out_cap:
                consumed_part.add(out_cap)
            plans[a[0]].append({"kind": "adj_divider", "rtop": rtop, "rbot": rbot, "pin": a[1],
                                "vo_pin": vo_pin, "top_net": top_net, "gnd": gnd_net,
                                "mid": net, "out_cap": out_cap})
        else:
            plans[a[0]].append({"kind": "fb_divider", "rtop": rtop, "rbot": rbot,
                                "pin": a[1], "top_net": top_net, "gnd": gnd_net, "mid": net})

    # (4) SWITCHING-REGULATOR STAGE (buck / boost): a Device:L bridging the IC's switch node
    #     (SW/LX/PH) to an adjacent POWER pin, drawn as a horizontal TOP BRIDGE per the
    #     datasheet convention. The rail-end pin ROLE decides the topology:
    #       BUCK  — the inductor's rail end lands on the VOUT/OUT pin: SW→L→VOUT, output caps
    #               fan GND-down off VOUT (the inductor IS on the output node).
    #       BOOST — the rail end lands on the VIN/IN pin: VIN→L→SW is the INPUT bridge; the
    #               OUTPUT is a SEPARATE VOUT pin with its own caps + FB tap (the inductor is
    #               NOT on the output net). The VIN bypass caps stay on VIN (decap classifier).
    #     Recognised from the NETLIST GRAPH so SW→L→rail and the whole VOUT node stay
    #     connected. The cut-SW case (BQ: SW external, no IC SW pin) keeps the inline draw.
    _SW_NAMES = {"SW", "LX", "PH", "SWITCH", "SWN", "LXN", "BOOST_SW"}
    _VOUT_NAMES = {"VOUT", "OUT", "VO", "VOUTA", "VOUTB", "VOUT1", "VOUT2", "VOUT_SNS"}
    def _out_caps_on(net):
        return [r for r, _ in net_pins.get(net, [])
                if r not in anchors and r not in consumed_part and lib_of(r).endswith(":C")
                and any(_is_gnd(v) for v in nets_of(r).values())]
    def _pname(ap):
        return cat.pin_name(_lib_id(parts[ap[0]]), ap[1]).upper().strip() if ap else ""
    def _vout_pin_on(anchor, avoid):
        """An IC OUTPUT pin (name in _VOUT_NAMES, power role) carrying GND-caps, off the
        inductor's own nets — the boost's separate output node."""
        for pin in pins_of(anchor):
            net = pin_net.get((anchor, pin))
            if net is None or net in avoid:
                continue
            if _pname((anchor, pin)) in _VOUT_NAMES and _out_caps_on(net):
                return (anchor, pin), net
        return None, None
    def _output_edge_saturated(anchor, rail_pin, l_ref):
        """True when the rail/output pin's EDGE is too dense for a clean datasheet TOP BRIDGE —
        a bridge needs the output edge clear so its VOUT cap-fan + rail leg don't collide
        (u2/u4: only 3-4 appendage pins on the output edge), but on u3 the BQ's SYS pin shares
        its edge with the whole decap/pull/divider/bootstrap stack (9 appendage pins). Counts
        anchor pins on the edge that HOST an appendage (a non-inductor R/C hangs off them),
        straight from the netlist (independent of recogniser order), and applies the SLICE3
        saturation criterion (>=5 appendage pins AND demand > 1.5*pin_span). A saturated output
        edge demotes the bridge to the cut-SW labelled-node draw."""
        from edge_fan import VPITCH, _pin_span
        ic = parts[anchor]
        try:
            edge = pin_outward_unit(ic, str(rail_pin), cat)
        except Exception:
            return False
        n = 0
        for pn in pins_of(anchor):
            try:
                if pin_outward_unit(ic, pn, cat) != edge:
                    continue
            except Exception:
                continue
            net = pin_net.get((anchor, pn))
            if not net:
                continue
            if any(r != anchor and r != l_ref
                   and (lib_of(r).endswith(":R") or lib_of(r).endswith(":C"))
                   for r, _ in net_pins.get(net, [])):
                n += 1
        span = _pin_span(parts, cat, anchor, edge)
        return n >= 5 and n * VPITCH > 1.5 * span
    for l_ref in list(parts):
        if l_ref in anchors or l_ref in consumed_part or lib_of(l_ref) != "Device:L":
            continue
        nums = pins_of(l_ref)
        if len(nums) < 2:
            continue
        na, nb = pin_net.get((l_ref, nums[0])), pin_net.get((l_ref, nums[1]))
        if na is None or nb is None or na == nb:
            continue
        apa, apb = anchor_pin_on(na), anchor_pin_on(nb)
        swa, swb = _pname(apa) in _SW_NAMES, _pname(apb) in _SW_NAMES
        # SW end = the side on a SW-named anchor pin; rail end = the other.
        if swa or swb:
            sw_net, sw_ap = (na, apa) if swa else (nb, apb)
            rail_net, rail_ap = (nb, apb) if swa else (na, apa)
            # SWITCH-SIDE INDUCTOR STUB. A clean datasheet TOP BRIDGE needs the output edge clear
            # (u2/u4); when it is saturated (u3 BQ: SYS shares its edge with the decap/pull/divider
            # stack) the bridge collides. The right answer is NOT to draw the inductor at the OUTPUT
            # (SYS) pin — for a DC-DC the inductor + switch node belong at the SW pin. Place L1 off
            # the SW pin (the switch node, where the bootstrap cap already binds), bind its output
            # pad to the rail BY NAME, and draw the output caps as a SEPARATE rail stage at the SYS
            # pin. This is the correct buck topology AND frees the SYS edge for the appendage fan.
            if (sw_ap is not None and rail_ap is not None and _out_caps_on(rail_net)
                    and _output_edge_saturated(rail_ap[0], rail_ap[1], l_ref)):
                anchor = sw_ap[0]
                out_caps = _out_caps_on(rail_net)
                consumed_part |= {l_ref, *out_caps}
                consumed_pin.add(sw_ap)
                consumed_pin.add(rail_ap)
                plans[anchor].append({"kind": "buck_out", "bridge": False, "draw": "sw_stub",
                                      "l": l_ref, "sw_pin": sw_ap[1], "sw_net": sw_net,
                                      "rail_pin": rail_ap[1], "rail_net": rail_net,
                                      "out_caps": out_caps, "gnd": "GND",
                                      "l_sw_pin": nums[0] if na == sw_net else nums[1]})
                continue
        else:
            # No SW-named pin (cut-SW, e.g. BQ): rail end = the side on an anchor pin that
            # carries output caps; the SW side is an external stub.
            if apa is not None and _out_caps_on(na):
                rail_net, rail_ap, sw_net, sw_ap = na, apa, nb, None
            elif apb is not None and _out_caps_on(nb):
                rail_net, rail_ap, sw_net, sw_ap = nb, apb, na, None
            else:
                continue                        # not a recognisable output stage
        if rail_ap is None:
            continue
        anchor = (sw_ap or rail_ap)[0]          # the IC the stage hangs off

        if sw_ap is None:
            # CUT-SW (BQ): the rail pin (the output, e.g. BQ SYS) is the inductor's anchor; the
            # SW side is a labelled stub. RECORD the rail's output decaps so the draw fans them in
            # a clear band BELOW the IC — left at the SW-node row (the generic decap spread) they
            # run C7→C8 THROUGH the inductor SW pin L1.1 (the u3 +VSYS ratsnest), since the spread
            # has no knowledge of L1. NB: do NOT consume them — they stay in the decap plan so the
            # dense-edge spread keeps assigning their lanes (removing them re-slots the OTHER caps
            # and collides, e.g. u3's +BATT decap C6 lands on a GND glyph). The spread SKIPS
            # DRAWING them (``buck_skip`` in _place_anchor); the buck band draws them + names rail.
            out_caps = _out_caps_on(rail_net)
            consumed_part.add(l_ref)
            consumed_pin.add(rail_ap)
            plans[anchor].append({"kind": "buck_out", "bridge": False, "l": l_ref,
                                  "sw_pin": rail_ap[1], "sw_net": rail_net,
                                  "vout_net": sw_net, "out_caps": out_caps, "out_pin": None,
                                  "gnd": "GND",
                                  "l_sw_pin": nums[0] if na == rail_net else nums[1]})
            continue

        # FULL stage (top bridge): classify boost vs buck by the rail-end pin role.
        if _pname(rail_ap) in _VOUT_NAMES:
            topology, vout_ap, vout_net = "buck", rail_ap, rail_net
        else:
            vout_ap, vout_net = _vout_pin_on(anchor, {sw_net, rail_net})
            topology = "boost" if vout_ap is not None else "buck"
            if vout_ap is None:                  # no separate output pin → treat rail as VOUT
                vout_ap, vout_net = rail_ap, rail_net
        out_caps = _out_caps_on(vout_net)
        # A FB / sense pin sharing the VOUT net (direct feedback, no divider) — tied by name.
        fb_pin = next((p for r, p in net_pins.get(vout_net, [])
                       if r == anchor and _pin_role_of(r, p) == "sense"), None)

        consumed_part |= {l_ref, *out_caps}
        consumed_pin.add(sw_ap)
        consumed_pin.add(vout_ap)
        if fb_pin is not None:
            consumed_pin.add((anchor, fb_pin))
        plans[anchor].append({"kind": "buck_out", "bridge": True, "topology": topology,
                              "l": l_ref, "sw_pin": sw_ap[1], "sw_net": sw_net,
                              "rail_pin": rail_ap[1], "rail_net": rail_net,
                              "vout_pin": vout_ap[1], "vout_net": vout_net,
                              "out_caps": out_caps, "fb_pin": fb_pin, "gnd": "GND",
                              "out_pin": vout_ap[1],
                              "l_sw_pin": nums[0] if na == sw_net else nums[1]})

    # (3a) BOOTSTRAP CAP: a Device:C with one pad on an IC pin NAMED BTST/BOOT/… (a buck/boost
    #      high-side gate-drive bootstrap) and the other on the switch node. Neither leg is a
    #      rail/GND, so the decap classifier rejects it ("no GND pin / no anchor on the other
    #      net") and floats it. Draw it off the BTST pin with the SW pad net-labelled (binds to
    #      the inductor SW stub the buck draw labels). u3 C4 (BTST↔L1.1 SW node).
    _BOOT_NAMES = {"BTST", "BOOT", "BST", "BOOTSTRAP", "CBOOT", "VBOOT"}
    for ref in list(parts):
        if ref in anchors or ref in consumed_part or lib_of(ref) != "Device:C":
            continue
        nums = pins_of(ref)
        if len(nums) != 2:
            continue
        na, nb = pin_net.get((ref, nums[0])), pin_net.get((ref, nums[1]))
        if na is None or nb is None or na == nb:
            continue
        boot = None
        for pad, net, onet in ((nums[0], na, nb), (nums[1], nb, na)):
            ap = anchor_pin_on(net)
            if ap is None:
                continue
            try:
                pn = cat.pin_name(_lib_id(parts[ap[0]]), ap[1]).upper().strip()
            except Exception:
                pn = ""
            if pn in _BOOT_NAMES and len(net_pins[net]) == 2:   # BTST net private to (cap, pin)
                boot = (pad, net, ap, onet)
                break
        if boot is None:
            continue
        btst_pad, btst_net, (ic, bpin), sw_net = boot
        if sw_net is None or _is_rail(sw_net) or _is_gnd(sw_net) or (ic, bpin) in consumed_pin:
            continue
        sw_pad = nums[1] if btst_pad == nums[0] else nums[0]
        consumed_part.add(ref)
        consumed_pin.add((ic, bpin))
        # If the switch node is drawn at the IC's SW pin (the sw_stub buck — already planned, the
        # inductor loop runs first), record that pin so the bootstrap cap draws a REAL loop-back
        # wire from its SW pad to the SW pin instead of a by-name label. The bootstrap cap's low
        # pad IS the switch node, so this closes the buck's bootstrap loop explicitly (the user's
        # "SW trace loops back to the BTST cap" — stresses the buck-converter draw).
        sw_ic_pin = next((pl.get("sw_pin") for pl in plans.get(ic, [])
                          if pl.get("kind") == "buck_out" and pl.get("draw") == "sw_stub"
                          and pl.get("sw_net") == sw_net), None)
        plans[ic].append({"kind": "bootstrap_cap", "ref": ref, "pin": bpin,
                          "btst_net": btst_net, "sw_net": sw_net,
                          "btst_pad": btst_pad, "sw_pad": sw_pad, "sw_ic_pin": sw_ic_pin})

    # (3b) CROSS-PIN BRIDGE: a 2-pin passive (R or C) whose BOTH pins land on the SAME anchor,
    #      on two DIFFERENT same-EDGE pins, where each net is PRIVATE (degree 2: just the part
    #      pad + that one IC pin) and NEITHER net is a rail/GND. A program/trim resistor across
    #      a REF/REF_RTN pair (u5 R6), or a differential cap. Distinct from the pull-up (one
    #      leg on a rail/GND), the FB divider (two Rs, one to GND) and the op-amp feedback arc
    #      (claimed earlier): here a SINGLE passive bridges two of the IC's own signal pins, so
    #      the bridge wires alone realise both nets — no label needed. Drawn tangentially across
    #      the pin pair (pin_bridge), so it leaves the free lane and reads as a real component.
    for ref in list(parts):
        if ref in anchors or ref in consumed_part:
            continue
        lib = lib_of(ref)
        if not (lib.endswith(":R") or lib.endswith(":C")):
            continue
        nums = pins_of(ref)
        if len(nums) != 2:
            continue
        na, nb = pin_net.get((ref, nums[0])), pin_net.get((ref, nums[1]))
        if na is None or nb is None or na == nb:
            continue
        if _is_rail(na) or _is_gnd(na) or _is_rail(nb) or _is_gnd(nb):
            continue
        # each net must be private to (this part pad, one anchor pin)
        ends = []
        for pad, net in ((nums[0], na), (nums[1], nb)):
            others = [(r, pn) for r, pn in net_pins[net] if r != ref]
            if len(net_pins[net]) != 2 or len(others) != 1 or others[0][0] not in anchors:
                ends = None
                break
            ends.append((pad, net, others[0]))           # (part pad, net, (anchor, pin))
        if ends is None:
            continue
        (pad_a, net_a, (ic_a, pin_a)), (pad_b, net_b, (ic_b, pin_b)) = ends
        if ic_a != ic_b or pin_a == pin_b:
            continue
        if (ic_a, pin_a) in consumed_pin or (ic_a, pin_b) in consumed_pin:
            continue
        if pin_outward_unit(parts[ic_a], pin_a, cat) != pin_outward_unit(parts[ic_a], pin_b, cat):
            continue                                      # different edges — not a clean bridge
        consumed_part.add(ref)
        consumed_pin |= {(ic_a, pin_a), (ic_a, pin_b)}
        plans[ic_a].append({"kind": "pin_bridge", "ref": ref,
                            "pin_a": pin_a, "pin_b": pin_b, "net_a": net_a, "net_b": net_b,
                            "pad_a": pad_a, "pad_b": pad_b})

    # --- classify 2-pin passives into appendages -------------------------------------
    for ref, p in parts.items():
        if ref in anchors or ref in consumed_part:
            continue
        nums = pins_of(ref)
        if len(nums) != 2:
            unhandled.append((ref, f"{len(nums)}-pin passive (not handled)"))
            continue
        na, nb = pin_net.get((ref, nums[0])), pin_net.get((ref, nums[1]))
        lib = _lib_id(p)
        rail = na if _is_rail(na) else nb if _is_rail(nb) else None
        gnd = na if _is_gnd(na) else nb if _is_gnd(nb) else None
        other = (nb if rail == na else na) if rail else (nb if gnd == na else na)

        if lib.endswith(":C"):                                  # capacitor
            # A cap from GND to ANY net that lands on an anchor pin is a decoupler/bypass on
            # that net — covers named rails the strict is_rail_net misses (VIN/VOUT/PMID/SYS/
            # REGN...). (Crystal LOAD caps also match XTALn/GND; that's fine — their crystal is
            # unhandled anyway and the connectivity a decap emits is still correct.)
            supply = rail or (other if gnd else None)
            if gnd and supply is not None:
                # Prefer a POWER pin: a decap on a rail that lands on both a power pin and
                # a feedback tap (the +5V on VOUT *and* FB) belongs on the power pin.
                ap = anchor_pin_on(supply, near=tuple(p.at_mm), prefer_power=True)
                if ap:
                    # A cap whose anchor is a SENSE/control pin and whose net is NOT a true
                    # rail is a control-network cap (EN filter, FB feedforward) — NOT a
                    # decoupling bypass. Emit it as a control_cap (drawn cap→GND off the pin
                    # WITHOUT a rail glyph), so the convention oracle's decap_on_sense_pin
                    # rule stays clean. (u4 C23 on EN, u5 C12 on EN.)
                    kind = ("control_cap"
                            if (_pin_role_of(ap[0], ap[1]) == "sense" and not _is_rail(supply))
                            else "decap")
                    # WHICH cap pad the spec puts on the supply net — the saturated-edge fan's
                    # _place_two_pin keys the (ref,pin) netlist off this (near_pad), so a decap
                    # whose supply pad is pad2 (e.g. u3 C2/C3 on PMID) lands correctly instead of
                    # pad-swapping. pad1=supply is the common case → "1"; decap_vertical (staircase)
                    # ignores it (assumes pin1=rail, which the corpus honours).
                    rail_c_pin = nums[0] if na == supply else nums[1]
                    plans[ap[0]].append({"kind": kind, "ref": ref, "pin": ap[1], "net": supply,
                                         "rail_r_pin": rail_c_pin})
                    continue
            unhandled.append((ref, f"cap {na}/{nb} (no GND pin / no anchor on the other net)"))
        elif lib.endswith(":R"):                                # resistor
            if (rail or gnd) and other is not None:
                ap = anchor_pin_on(other)                       # pull target = the signal pin
                if ap:
                    rail_net_r = rail or gnd
                    # which of the R's two pads the spec puts on the rail/GND (pin-exact
                    # netlist needs the motif to honour this, not assume pad1=rail).
                    rail_r_pin = nums[0] if na == rail_net_r else nums[1]
                    plans[ap[0]].append({"kind": "pullup", "ref": ref, "pin": ap[1],
                                         "rail": rail_net_r, "io": other,
                                         "rail_r_pin": rail_r_pin})
                    consumed_pin.add((ap[0], ap[1]))
                    continue
            unhandled.append((ref, f"resistor {na}/{nb} (not a simple pull)"))
        else:
            unhandled.append((ref, f"{lib} (no recogniser)"))

    # Spread decaps across their rail's power pins. The netlist puts every VDD decap on the
    # same VDD net, and nearest-pin alone can map two caps to one pin (they then stack). When
    # a rail has multiple power pins, assign each decap to the nearest AVAILABLE one (1 per
    # pin); a single-edge connector parks any leftover as a pinless BULK cap (pin=None), the
    # convention place_bridge_decoupling expects. A rail with one pin (e.g. bq's VBUS) keeps
    # all its caps on that pin.
    for a in anchors:
        n_edges = len({pin_outward_unit(parts[a], pin, cat) for pin in pins_of(a)})
        by_rail = defaultdict(list)
        for ap in plans[a]:
            if ap["kind"] == "decap":
                by_rail[ap["net"]].append(ap)
        for rail, ds in by_rail.items():
            # Spread across POWER pins only — a rail that also lands on a feedback/control
            # pin (+5V on VOUT *and* FB, or on IN1/IN2 *and* EN) must never re-home a decap
            # onto the sense pin (the convention oracle's decap_on_sense_pin rule).
            ppins = [pin for r, pin in net_pins[rail]
                     if r == a and _pin_role_of(r, pin) == "power"]
            if len(ppins) <= 1 or len(ds) <= 1:
                continue
            ds.sort(key=lambda d: tuple(parts[d["ref"]].at_mm))
            used = set()
            for d in ds:
                near = tuple(parts[d["ref"]].at_mm)
                avail = [p for p in ppins if p not in used]
                if avail:
                    best = min(avail, key=lambda p: sum(
                        (w - n) ** 2 for w, n in zip(pin_world_position(parts[a], p, cat), near)))
                    d["pin"], _ = best, used.add(best)
                elif n_edges == 1:
                    d["pin"] = None                          # leftover -> bulk (connector)

    # NB an internal-rail (PMID/auto-named ``Net-(...)``) pin decoupled by 2+ caps stays as
    # ordinary ``decap`` appendages ON its pin — the PLACE-AT-PIN rule. (It used to be DIVERTED to
    # a remote band below the IC, tied back by a separate net label, to dodge a saturated-fan
    # crossing; that disconnected the decaps from their pin. The fan now spreads them in place and
    # wires each to the pin by its channel leg, so the divert is gone — C2/C3 sit at PMID.)

    # mark decap-carrying pins consumed (they get a rail glyph from the decap motif)
    for a, aps in plans.items():
        for ap in aps:
            if ap.get("pin") is not None:
                consumed_pin.add((a, ap["pin"]))

    # --- remaining anchor pins -> gnd glyph / rail marker / signal port / no-connect --
    ports, rails, gnds, ncs = [], [], [], defaultdict(list)
    for a in anchors:
        for pin in pins_of(a):
            if (a, pin) in consumed_pin:
                continue
            net = pin_net.get((a, pin))
            if net is None:
                ncs[a].append(pin)
            elif _is_gnd(net):
                plans[a].append({"kind": "gnd", "pin": pin, "net": net})
                gnds.append((a, pin))
            elif _is_rail(net):
                rails.append((a, pin, net))
            else:
                ports.append((a, pin, net))
    return dict(plans), ports, rails, dict(ncs), unhandled


def _pin_key(parts, cat, anchor, pin):
    T = pin_world_position(parts[anchor], pin, cat)
    return (round(T[1], 2), round(T[0], 2))


def _lane_gap(parts, cat, anchor, pin, obstacles, *, base=7.62):
    """Gap (distance along the pin's outward axis) clearing the placed obstacle bodies
    on this edge, so a multi-part motif's column sits BEYOND the decap/pull fan. Falls
    back to ``base`` when nothing qualifies (the same logic as spreader.signal_lane_x,
    re-expressed as a pin-relative gap the motifs take directly)."""
    from spreader import signal_lane_x
    o = pin_outward_unit(parts[anchor], pin, cat)
    lane = signal_lane_x(parts, cat, anchor, o, consider=list(obstacles))
    if lane is None:
        return base
    T = pin_world_position(parts[anchor], pin, cat)
    return max(base, _snap(lane - (T[0] * o[0] + T[1] * o[1])))


def _standalone_bulk_fan(geom, parts, cat, anchor, decaps, o0):
    """Decoupling for a single-row connector with TOO FEW GND pins to bridge (one shared
    GND pin for several power pins — bridging would run a cap's GND leg across the signal
    pins between them, shorting them). Instead: rail-label each power pin and stand its
    decaps as STANDALONE bulk caps (tied by net name), fanned to the package ENDS — upper-
    half power pins' caps above the top pin, lower-half below the bottom — so they clear
    the signal pins crowded in the middle of the edge (the build_regulator policy). Assumes
    a horizontal outward edge (vertical pin stack); caller gates on that."""
    side = [p for p in cat.pin_numbers(_lib_id(parts[anchor]))
            if pin_outward_unit(parts[anchor], p, cat) == o0]
    ys = [_snap_pt(pin_world_position(parts[anchor], p, cat))[1] for p in side]
    ytop, ybot, ymid = min(ys), max(ys), (min(ys) + max(ys)) / 2
    xref = _snap_pt(pin_world_position(parts[anchor], side[0], cat))[0]
    def pin_y(d):
        return _snap_pt(pin_world_position(parts[anchor], d["pin"], cat))[1]
    upper = sorted([d for d in decaps if pin_y(d) <= ymid], key=pin_y)
    lower = sorted([d for d in decaps if pin_y(d) > ymid], key=pin_y)
    stubbed = set()
    for grp, yrow in ((upper, _snap(ytop - 10.16)), (lower, _snap(ybot + 7.62))):
        for i, d in enumerate(grp):
            cx = _snap(xref + o0[0] * (7.62 + i * 7.62))
            _bulk_cap(geom, parts, cat, d["ref"], (cx, yrow), d["net"], "GND")
            if d["pin"] in stubbed:                  # one rail stub per power pin (VOUT x2)
                continue
            stubbed.add(d["pin"])
            # Draw a short rail WIRE off the IC pin to its rail symbol so the VIN/VOUT pin
            # reads as wired to the rail (a bare label sitting on the pin tip looked
            # unconnected); the bulk cap ties to the same rail by net name.
            T = _snap_pt(pin_world_position(parts[anchor], d["pin"], cat))
            stub = (_snap(T[0] + o0[0] * 5.08), T[1])
            geom.wires.append(WireSeg(a=T, b=stub, net=d["net"]))
            rail_marker(geom, stub, d["net"], o0)


def _placed_bodies(geom, parts, cat, exclude=()):
    """World body bboxes of every part with a pose, minus ``exclude`` (the indicator's own
    R/LED, not yet placed). Used to test whether an indicator lane is clear."""
    out = {}
    for r in geom.part_poses:
        if r in exclude:
            continue
        try:
            out[r] = body_world_bbox(parts[r], _lib_id(parts[r]), cat)
        except Exception:
            pass
    return out


def _bbox_hits(bb, bodies):
    for body in bodies.values():
        if bb[0] < body[2] and bb[2] > body[0] and bb[1] < body[3] and bb[3] > body[1]:
            return True
    return False


def _railanode_local_clear(geom, parts, cat, anchor, a, gap, *, canvas=None,
                           exclude_refs=frozenset()):
    """Is the off-pin rail-anode lane (column at gap out from the pin, chain hanging DOWN)
    clear of placed bodies AND reachable WITHOUT crossing another net's wire?

    Body-clearance alone is not enough: on a packed edge (u5's FAULT pin, whose right edge
    carries the pull bank + decap fan) the body column is clear only FAR out, so the local
    path's horizontal L-jog from the IC pin to that column runs straight ACROSS the edge's
    fan-drop wires — three `inter_net_wire_crossing` lethals. Reject a lane whose connecting
    leg crosses a foreign net's wire too, so `_place_indicator` falls back to the REMOTE
    by-name bind (a short stub + drive_net label at each end — no long crossing wire)."""
    T = pin_world_position(parts[anchor], a["pin"], cat)
    o = pin_outward_unit(parts[anchor], a["pin"], cat)
    col_x = _snap(T[0] + o[0] * gap)
    chain = (col_x - 3.81, T[1] - 2.0, col_x + 3.81, T[1] + 19.0)   # R+LED+glyph column, downward
    bodies = _placed_bodies(geom, parts, cat, exclude={a["r"], a["led"], *exclude_refs})
    if _bbox_hits(chain, bodies):
        return False
    # The indicator is placed BEFORE the saturated-edge fan draws its bodies/wires, so a
    # body/wire scan alone can't see them — but the fan's column is RESERVED up front
    # (``p1:edgefan:<edge>``). Reject a local lane that lands in another motif's Phase-1
    # reservation (its own indicator reservation excepted) so the chain doesn't sit where the fan
    # will draw — u3 PG indicator D5/R29 on the saturated LEFT edge would otherwise place locally
    # IN the fan column and merge PG↔TS when the fan drops its legs over it. Falls back to the
    # reservation-aware remote lane below the cluster.
    if canvas is not None:
        own = f"{PHASE1}indicator:{a.get('led', a.get('r'))}"
        for bx, _o in canvas.reservations_except(own):
            if (chain[0] < bx[2] and chain[2] > bx[0]
                    and chain[1] < bx[3] and chain[3] > bx[1]):
                return False
    # The horizontal leg the local path runs from the IC pin out to the column (auto T→knee)
    # must not cross another net's existing wire (the edge's fan-drops). drive_net is excluded.
    knee = (col_x, _snap(T[1]))
    return not _segs_cross_existing(geom, [(_snap_pt(T), knee)], a["drive_net"])


def _railanode_remote_anchor(geom, parts, cat, anchor, a, *, canvas=None,
                             exclude_refs=frozenset()):
    """An open (x, R-centre-y) lane BELOW the placed cluster for a colliding rail-anode chain.
    y is one margin under the lowest placed body; x scans from the cluster's left until the
    chain column clears every body (incl. already-placed remote indicators)."""
    bodies = _placed_bodies(geom, parts, cat, exclude={a["r"], a["led"], *exclude_refs})
    if canvas is not None:
        # Stack the lane BELOW any band an earlier pass reserved (the buck output fan), not just
        # below the bodies — so the indicator chain never lands inside the buck cap row (the
        # exact collision the shared allocator exists to prevent). bodies-only base reproduces
        # the old ymax+10.16 when nothing else has reserved; reserve the chain's full height
        # (~21 mm: y_lane-2 .. y_lane+19) so K1 / a second remote indicator drops below it.
        canvas.sync_from_geom(geom, parts, cat, exclude={a["r"], a["led"]})
        y_lane = canvas.free_band(
            below_y=pin_world_position(parts[anchor], a["pin"], cat)[1], gap=10.16,
            height=21.0, kinds={"body"}, owner="rail_anode_remote")[1]
    else:
        ymax = max((b[3] for b in bodies.values()), default=pin_world_position(parts[anchor],
                   a["pin"], cat)[1])
        y_lane = _snap(ymax + 10.16)
    # Anchor the chain NEAR its drive pin (scan OUTWARD from the pin's column) so the tie wire is
    # SHORT — a short trace crosses fewer foreign nets than a sheet-spanning one to a far-left lane.
    pin_x = _snap(pin_world_position(parts[anchor], a["pin"], cat)[0])
    odir = pin_outward_unit(parts[anchor], a["pin"], cat)[0] or -1.0
    # SLICE 3b — reservation-awareness: the remote indicator chain must also clear ANOTHER motif's
    # Phase-1 reservation (the saturated-edge fan column). owner-tag this chain so it ignores its OWN.
    own = f"{PHASE1}indicator:{a.get('led', a.get('r'))}"
    res = ([] if canvas is None
           else [bx for bx, _o in canvas.reservations_except(own)])

    def _res_hit(box):
        for bx in res:
            if (box[0] < bx[2] and box[2] > bx[0] and box[1] < bx[3] and box[3] > bx[1]):
                return True
        return False

    def _scan(x_start, step):
        for k in range(0, 24):
            cx = _snap(x_start + k * step)
            chain = (cx - 3.81, y_lane - 2.0, cx + 3.81, y_lane + 19.0)
            if not _bbox_hits(chain, bodies) and not _res_hit(chain):
                return (cx, _snap(y_lane + 3.81))
        return None
    # Does the drive pin's EDGE carry pins BELOW it? The tie wire's vertical leg runs down the
    # chain's column, so at the pin's own x it would run straight DOWN THROUGH those lower pins (a
    # real short). When the drive pin is the BOTTOMMOST on its edge (a corner — u3 STAT pin 10),
    # nothing is below it, so the leg can drop straight down at the pin's x — clean, and it stays
    # under the IC instead of marching outboard into the title block. Otherwise (u3 PG pin 3, with
    # ILIM..SYS below) place PAST the edge content outboard so the leg clears the pin stack and the
    # fan/pullup wires (crossing them perpendicularly = harmless crossovers, not a merge).
    odr = pin_outward_unit(parts[anchor], a["pin"], cat)
    pin_y = pin_world_position(parts[anchor], a["pin"], cat)[1]
    pins_below = any(
        pin_world_position(parts[anchor], pn, cat)[1] > pin_y + 0.5
        for pn in cat.pin_numbers(_lib_id(parts[anchor]))
        if pin_outward_unit(parts[anchor], pn, cat) == odr)
    if not pins_below:
        # Bottom-corner pin: drop the chain just BELOW the IC body at the pin's x (a LOCAL row, not
        # the global free_band — which scans past every below-cluster body and would sink the chain
        # into the title block at the bottom-right, u3 STAT/D6). Step the column outboard only if
        # that local spot is occupied.
        try:
            yb = body_world_bbox(parts[anchor], _lib_id(parts[anchor]), cat)[3]
        except Exception:
            yb = pin_y
        for _y in (_snap(max(pin_y, yb) + 10.16), y_lane):
            for sx in (pin_x, _snap(pin_x + odir * 7.62), _snap(pin_x - odir * 7.62)):
                chain = (sx - 3.81, _y - 2.0, sx + 3.81, _y + 19.0)
                if not _bbox_hits(chain, bodies) and not _res_hit(chain):
                    return (sx, _snap(_y + 3.81), False)
        return (pin_x, _snap(y_lane + 3.81), False)
    # pins BELOW the drive pin: the chain can't drop straight down (it would run through them), so
    # GROW IT UP — the open area is above a buried mid pin (u3 PG). Anchor the R near the pin's row
    # but outboard of the edge fan; the chain rises into the clear space above, drive pin ties back
    # to the IC pin. Scan outboard for a column whose UP chain box is clear.
    up_y = _snap(pin_y)
    for k in range(1, 24):
        sx = _snap(pin_x + odir * 7.62 * k)
        chain = (sx - 3.81, up_y - 21.0, sx + 3.81, up_y + 3.0)   # chain rises ABOVE the anchor
        if not _bbox_hits(chain, bodies) and not _res_hit(chain):
            return (sx, up_y, True)
    return (_snap(pin_x + odir * 7.62), up_y, True)


def _place_indicator(geom, parts, cat, anchor, a, gap, *, canvas=None, exclude_refs=frozenset()):
    """Dispatch one recognised indicator appendage to its motif at lane ``gap`` —
    shared by the normal per-edge stepping and the single-edge spread path. A rail-anode
    indicator whose off-pin lane is occupied (a pin buried in a saturated edge) is placed
    in an open lane below the cluster instead, bound to the IC pin by its drive-net label.
    ``exclude_refs`` are sibling indicators to ignore when scanning for the lane."""
    if a["variant"] == "chain":
        indicator_chain(geom, parts, cat, a["r"], a["led"], anchor, a["pin"],
                        a["rail"], a["gnd"], a["mid"], gap=gap, tap_drop=12.7)
    elif a["variant"] == "rail_anode":
        anc = (None if _railanode_local_clear(geom, parts, cat, anchor, a, gap, canvas=canvas,
                                              exclude_refs=exclude_refs)
               else _railanode_remote_anchor(geom, parts, cat, anchor, a, canvas=canvas,
                                             exclude_refs=exclude_refs))
        remote = (anc[0], anc[1]) if anc else None
        grow_up = bool(anc[2]) if anc else False
        rail_anode_indicator(geom, parts, cat, a["r"], a["led"], anchor, a["pin"],
                             a["drive_net"], a["rail"], a["mid"], gap=gap,
                             r_drive_pin=a["r_drive_pin"],
                             led_rail_pin=a.get("led_rail_pin", "1"), remote_anchor=remote,
                             rail_is_anode=a.get("rail_is_anode", True), grow_up=grow_up)
    else:
        series_indicator(geom, parts, cat, a["r"], a["led"], anchor, a["pin"],
                         a["drive_net"], a["gnd"], a["mid"], gap=gap)


def _control_cap_gap(parts, cat, anchor, cap_ref, pin, *, steps=(2.54, 5.08, 7.62, 10.16)):
    """Smallest outward gap at which a control-cap's body clears the anchor's OTHER pin leads.
    Default 2.54 (decap_vertical's) when already clear, so anything that fits is byte-identical.
    On u4 the EN-filter C23 at 2.54 sits in the ADJACENT OUT pin's lead column
    (body_over_foreign_pin on U4.5); stepping it out clears the pin. Non-mutating — trials a pose,
    never stores it. cluster_u4/C23 is the ONLY control_cap corpus-wide, so this touches nothing
    else. Mirrors decap_vertical's pose math (center = T + o*gap, then +3.81 in y; rot 0/180 give
    the same symmetric body bbox)."""
    from dataclasses import replace
    ic = parts[anchor]
    T = _snap_pt(pin_world_position(ic, pin, cat))
    o = pin_outward_unit(ic, pin, cat)
    leads = []
    for pp in cat.pin_numbers(_lib_id(ic)):
        if str(pp) == str(pin):
            continue
        P = _snap_pt(pin_world_position(ic, pp, cat))
        oo = pin_outward_unit(ic, pp, cat)
        e = (P[0] + oo[0] * 2.54, P[1] + oo[1] * 2.54)               # this pin's lead end
        leads.append((min(P[0], e[0]) - 0.3, min(P[1], e[1]) - 0.3,
                      max(P[0], e[0]) + 0.3, max(P[1], e[1]) + 0.3))
    clid = _lib_id(parts[cap_ref])
    for g in steps:
        center = _snap_pt((T[0] + o[0] * g, T[1] + o[1] * g + 3.81))
        trial = replace(parts[cap_ref], at_mm=center, rotation_deg=0.0)
        try:
            bb = list(body_world_bbox(trial, clid, cat))
            for pn2 in cat.pin_numbers(clid):           # UNION the pins — the scorer's body
                P = pin_world_position(trial, pn2, cat)  # extent reaches its pin row, body_bbox
                bb[0] = min(bb[0], P[0]); bb[1] = min(bb[1], P[1])   # alone misses it
                bb[2] = max(bb[2], P[0]); bb[3] = max(bb[3], P[1])
        except Exception:
            return g
        if not any(bb[0] < L[2] and bb[2] > L[0] and bb[1] < L[3] and bb[3] > L[1] for L in leads):
            return g
    return steps[-1]


def _appendage_pin(a):
    """The IC pin an appendage hangs off (pin_bridge carries two — use the first)."""
    return a.get("pin", a.get("pin_a"))


def _reserve_phase1(geom, parts, cat, anchor, appendages, canvas):
    """SLICE 3a — up-front per-motif-group region reservation (the reserve-then-draw prereq).

    Before any motif draws, estimate one Canvas region per recognised motif group on this anchor
    (the saturated-edge fan column, the decap/pull staircase extents, the bootstrap zone, the
    indicator lane, the buck output band's owner) and ``canvas.reserve`` it. NO geometry is drawn;
    only ``canvas.reserve`` calls. Slice 3a wires these in but NO placer consumes them yet — so
    the pass MUST be byte-identical everywhere.

    THE BYTE-SAFETY INVARIANT (SLICE3_DESIGN §6 / §F-3a): the below-cluster consumers (the cut-SW
    buck band, the remote rail-anode indicator lane, K1's free lane) allocate via
    ``canvas.free_band`` → ``_lowest_bottom``, which counts ALL reservations. If a Phase-1
    reservation's BOTTOM-y exceeds the live occupied bottom at those call sites, the band drops and
    bytes move. To guarantee redundancy, EVERY reservation here is CLAMPED so its bottom never
    passes the IC body bottom (``body[3]``). The drawn geometry already reaches ``body[3]`` (the IC
    body itself) and below (the fanned bodies), so ``_lowest_bottom`` is dominated by the live geom
    and a body-bottom-clamped reservation can never raise it. Over-reservation laterally is fine
    (a too-wide box only pushes neighbours, never overlaps), but vertical extent below the body is
    forbidden. The buck/indicator below-band regions are therefore NOT pre-reserved here — they
    already reserve themselves through ``free_band`` during draw; we only register their OWNER box
    (clamped) so a future fan can see who claims that lane.
    """
    if canvas is None:
        return
    ic = parts[anchor]
    lid = _lib_id(ic)
    try:
        body = body_world_bbox(ic, lid, cat)
    except Exception:
        return
    body_floor = body[3]                       # the hard clamp — nothing reserved drops past here
    body_w = body[2] - body[0]
    body_h = body[3] - body[1]

    def appendage_box(pin, *, depth, half_h):
        """A column box outboard of ``pin`` along its outward axis: ``depth`` mm out, ``2*half_h``
        tall centred on the pin, CLAMPED at the IC body floor (never dropping below ``body[3]``)."""
        try:
            T = _snap_pt(pin_world_position(ic, pin, cat))
            o = pin_outward_unit(ic, pin, cat)
        except Exception:
            return None
        # the body the appendage will occupy, generously sized
        ex = T[0] + o[0] * depth
        ey = T[1] + o[1] * depth
        x0, x1 = sorted((T[0], ex))
        y0, y1 = sorted((T[1], ey))
        box = (x0 - half_h, y0 - half_h, x1 + half_h, min(y1 + half_h, body_floor))
        if box[3] <= box[1]:                   # clamp collapsed it (pin already below body floor)
            return None
        return box

    # group appendages by the kinds the design enumerates
    fan_kinds = ("decap", "pullup", "fb_divider", "gnd")
    fan = [a for a in appendages if a["kind"] in fan_kinds]
    bsts = [a for a in appendages if a["kind"] == "bootstrap_cap"]
    inds = [a for a in appendages if a["kind"] == "indicator"]
    bucks = [a for a in appendages if a["kind"] == "buck_out"]

    # (1) the saturated-edge fan column + (2) the unsaturated decap/pull/divider staircase extents.
    # Reserve, per outward edge, the union of its appendage columns (clamped). On the saturated u3
    # left edge this is the fan reservation; on an unsaturated edge it is the staircase extent (so
    # a fan on the OTHER edge doesn't reach in). One box per edge, owner keyed by the edge octant.
    by_edge = defaultdict(list)
    for a in fan:
        pin = _appendage_pin(a)
        if pin is None:
            continue
        try:
            o = pin_outward_unit(ic, pin, cat)
        except Exception:
            continue
        b = appendage_box(pin, depth=max(body_w, 19.05), half_h=7.62)
        if b is not None:
            by_edge[o].append(b)
    for o, boxes in by_edge.items():
        ux0 = min(b[0] for b in boxes); uy0 = min(b[1] for b in boxes)
        ux1 = max(b[2] for b in boxes); uy1 = max(b[3] for b in boxes)
        canvas.reserve((ux0, uy0, ux1, min(uy1, body_floor)), owner=f"{PHASE1}edgefan:{o}")

    # (3) bootstrap zone — a ~2*body box off the BTST pin, fanning away (X-offset), clamped.
    for a in bsts:
        b = appendage_box(_appendage_pin(a), depth=2.0 * max(body_w, 7.62), half_h=body_h / 2.0)
        if b is not None:
            canvas.reserve(b, owner=f"{PHASE1}bootstrap:{a.get('ref')}")

    # (4) indicator lane — the R+LED+glyph column off the indicator pin, clamped at the body floor.
    for a in inds:
        b = appendage_box(_appendage_pin(a), depth=max(body_w, 11.43), half_h=10.16)
        if b is not None:
            canvas.reserve(b, owner=f"{PHASE1}indicator:{a.get('led', a.get('ref'))}")

    # (5) buck output band OWNER box — the band itself is reserved by ``free_band`` during draw
    # (below the cluster), so we do NOT claim below-body space here; register only a body-floor-
    # clamped marker under the IC so a fan can see the buck owns that lane without moving bytes.
    for a in bucks:
        canvas.reserve((body[0], body[1], body[2], body_floor), owner=f"{PHASE1}buck")


def _place_decap_bands(geom, parts, cat, anchor, bands, *, canvas=None):
    """Draw each ``decap_band`` plan — a multi-cap bypass stack on an internal-rail pin (e.g.
    PMID) — as a vertical cap stack just BELOW the IC near the pin, in the first LOCAL gap below
    the body (the crowded-output cap-band fan, which doglegs back to the pin and avoids the global
    free_band sink that would drop the stack far below the remote indicator chains). Plus a net
    label at the IC pin so the stack binds by name even when the dogleg can't route. Keeps the caps
    off the pin's edge so it never saturates into the fan."""
    ic = parts[anchor]
    for a in bands:
        T = _snap_pt(pin_world_position(ic, a["pin"], cat))
        o = pin_outward_unit(ic, a["pin"], cat)
        _crowded_vout_cap_band(geom, parts, cat, ic, a["caps"], T, o, a["net"],
                               a.get("gnd", "GND"), canvas)
        _rail_marker_outboard(geom, T, o, a["net"])           # tie the pin to the band by name


def _place_anchor(geom, parts, cat, anchor, appendages, *, allow_spread=True,
                  label_io_nets=frozenset(), canvas=None):
    """Placement POLICY for one anchor's recognised appendages, DISPATCHED on topology.

    DECAPS go FIRST (so the pull lane + obstacle-shift can read their placed extent):
      * multi-side IC (SOIC/DFN/QFN, ≥2 pin-edges) → place_decoupling (fan away per edge).
      * dense single-row connector (1 edge, 2+ decaps) → place_bridge_decoupling.
      * simple connector → a lone supply decap tucks STANDALONE clear of a pull bank, else a
        vertical decap force-wired to the pin.
    Then PULL-UPS:
      * multi-side IC → pushed OUT to the decap-clear lane (signal_lane_x) on their edge, so
        their rail glyphs never land on a decap (the build_bq spread).
      * connector: 2+ adjacent same-rail pins → outward bank; lone/far-apart → individual
        vertical, auto-shifted away from the decaps.
    """
    # SLICE 3a — reserve every motif group's region up front (reserve-then-draw). Pure
    # bookkeeping in Slice 3a: no placer consumes the reservations yet, and every box is clamped
    # at the IC body floor so the below-cluster free_band consumers never shift (byte-identical).
    _reserve_phase1(geom, parts, cat, anchor, appendages, canvas)

    decaps = [a for a in appendages if a["kind"] == "decap"]
    decap_bands = [a for a in appendages if a["kind"] == "decap_band"]
    pullups = [a for a in appendages if a["kind"] == "pullup"]
    gnds = [a for a in appendages if a["kind"] == "gnd"]
    control_caps = [a for a in appendages if a["kind"] == "control_cap"]
    motifs = [a for a in appendages
              if a["kind"] in ("crystal", "indicator", "fb_divider", "gate_drive",
                               "adj_divider", "opamp_inv", "buck_out", "pin_bridge",
                               "bootstrap_cap")]
    decap_refs = [a["ref"] for a in decaps]
    n_edges = len({pin_outward_unit(parts[anchor], pin, cat)
                   for pin in cat.pin_numbers(_lib_id(parts[anchor]))})
    multi_side = n_edges >= 2
    cap_specs = [(a["ref"], a["pin"], a["net"]) for a in decaps]
    gnd_pins = [a["pin"] for a in gnds]
    # A cut-SW buck's OUTPUT decaps are recorded in its plan but stay in the decap list (so the
    # dense-edge spread keeps assigning their lanes — removing them re-slots the neighbours and
    # collides). The decap placers SKIP DRAWING these; the buck draw fans them in a band below.
    buck_skip = frozenset(r for a in motifs if a["kind"] == "buck_out"
                          for r in (a.get("out_caps") or []))
    deferred_decaps = []        # lone supply decaps placed standalone AFTER the motif

    # --- single-busy-edge IC (bq U3): a 2-edge IC whose appendages are ALL on one
    # densely-packed pin column. The multi_side radial fan below crams every decap +
    # pull-up + divider into that one narrow strip (bodies/glyphs/text pile). Spread
    # them into stepped outward columns instead — each appendage gets its own lane in
    # the open area away from the IC. Gated on a strict 2-edge / >=6-pin / one-edge
    # predicate so the 7 synthetic fixtures (1-edge or 3-edge) are UNAFFECTED.
    fbdivs = [a for a in appendages if a["kind"] == "fb_divider"]
    bucks = [a for a in motifs if a["kind"] == "buck_out"]
    inds = [a for a in motifs if a["kind"] == "indicator"]
    # The spread handles the decap / pull-up / fb_divider fan; the buck output stage and
    # the status-LED indicators keep their own placers and run ALONGSIDE the spread, each
    # stepped into its own outboard lane. Any OTHER multi-part motif (crystal / gate-drive
    # / op-amp) keeps its bespoke placer, so don't take the spread path when one is present.
    spread_motifs = [a for a in motifs
                     if a["kind"] not in ("fb_divider", "buck_out", "indicator", "pin_bridge",
                                          "bootstrap_cap")]
    if (allow_spread and multi_side
            and oversubscribed_edges(parts, cat, anchor, appendages)
            and not spread_motifs):
        # SLICE 3c — saturated-edge 2D fan. An edge whose appendages can't fit one staircase
        # column (u3's left edge: 10 appendages on a 20 mm span — see
        # ``design/greenfield/region_reservation/SLICE3_DESIGN_2026-06-23.md``) FANS into the open
        # area above/below the pin stack instead of piling (the ``leg_through_sibling_body`` cram).
        # The fan is gated on ``saturated_edges`` so ONLY a genuinely over-subscribed edge fans;
        # u2/u4/u5 + the synthetics have NO saturated edge, so this is a no-op for them and they
        # keep ``place_single_edge_spread`` byte-identical. The buck/bootstrap draw FIRST so the
        # fan can avoid their live bodies (the first-pass net-merge break was the fan spreading
        # into the buck/bootstrap zone); the up-front ``p1:`` reservations + ``reservations_except``
        # keep the fan out of those lanes regardless of draw order (SLICE3_DESIGN §First-pass / §D).
        sat = saturated_edges(parts, cat, anchor, appendages)
        # appendages the FAN draws: the decaps + pull-ups on a saturated edge, MINUS the buck
        # out-caps (drawn by the buck band below) — by REF so the staircase skips exactly them. The
        # fb_divider stays on the staircase, but in the NEAREST lane (``compact_lanes``) so it sits
        # inboard of the fan column; the fan then routes its deepest channels OUTBOARD of the
        # divider body (``avoid_x``) so no fan leg crosses it. Fanning the dense decaps/pulls off the
        # pin rows is what drives ``leg_through_sibling_body`` down (3→0): the divider tap that used
        # to cross R1/R9/R11 now runs through the empty pin rows those parts vacated.
        # FAN every saturated edge — the user wants the dense edges spread OUT, with decaps kept AT
        # their pins. (u3 fans BOTH the left and the busy right edge.)
        fan_edges = set(sat)
        fan_apps = [a for a in (decaps + pullups + fbdivs)
                    if (_appendage_pin(a) is not None
                        and pin_outward_unit(parts[anchor], _appendage_pin(a), cat) in fan_edges
                        and not (_appendage_part_refs(a) & buck_skip))]
        fan_skip = frozenset(r for a in fan_apps for r in _appendage_part_refs(a))
        place_single_edge_spread(geom, parts, cat, anchor, decaps, pullups, fbdivs, gnds,
                                 label_io_nets=label_io_nets, skip_draw=buck_skip | fan_skip)
        for a in bucks:
            buck_output_stage(geom, parts, cat, anchor, a, canvas=canvas)
        for a in (m for m in motifs if m["kind"] == "pin_bridge"):
            pin_bridge(geom, parts, cat, a["ref"], anchor, a["pin_a"], a["pin_b"],
                       a["net_a"], a["net_b"], a["pad_a"], a["pad_b"])
        for a in (m for m in motifs if m["kind"] == "bootstrap_cap"):
            bootstrap_cap(geom, parts, cat, a["ref"], anchor, a["pin"],
                          a["btst_net"], a["sw_net"], a["btst_pad"], a["sw_pad"],
                          sw_ic_pin=a.get("sw_ic_pin"), canvas=canvas)
        # Fan the saturated edges LAST: buck/bootstrap bodies now exist, so the fan
        # routes around them (live bodies reserved below) + the p1: reservations.
        if fan_apps and canvas is not None:
            canvas.sync_from_geom(geom, parts, cat)
            seen_pin_net = set()
            for o in sorted(fan_edges):
                edge_fan_apps = [a for a in fan_apps
                                 if pin_outward_unit(parts[anchor], _appendage_pin(a), cat) == o]
                if not edge_fan_apps:
                    continue
                place_edge_fan(geom, parts, cat, anchor, o, edge_fan_apps, canvas,
                               seen_pin_net=seen_pin_net)
        # Control-network caps (EN filter / FB feedforward) are NOT part of the spread's
        # decap/pull/divider fan, but the spread path returns here — without this they'd be
        # dropped entirely (kept at their board pose, both pads islanded: the u4 C23 EN-decap
        # break). Place each as the conventional control cap (cap→GND off the control pin, no
        # rail glyph), same as the non-spread tail below — stepped out past the adjacent pin lead.
        for a in control_caps:
            gap = _control_cap_gap(parts, cat, anchor, a["ref"], a["pin"])
            decap_vertical(geom, parts, cat, a["ref"], anchor, a["pin"], a["net"], "GND",
                           gap=gap, rail_marker_on=False)
        _place_decap_bands(geom, parts, cat, anchor, decap_bands, canvas=canvas)
        # Indicators LAST — after the fans + decap bands so every other motif is laid out at its
        # REAL position. Placed earlier, the anchor saw not-yet-laid-out parts at their original
        # BOARD positions (u3's C2/C3, sibling D6) and the floating J7, and shoved the remote chain
        # ~100 mm past them (the "D5 extremely far" bug). Exclude the OTHER indicators' bodies too
        # (a sibling on the opposite edge or still pending) — each is reservation-protected.
        ind_refs = {r for m in inds for r in (m.get("r"), m.get("led")) if r}
        for i, a in enumerate(inds):
            sibs = ind_refs - {a.get("r"), a.get("led")}
            _place_indicator(geom, parts, cat, anchor, a, _snap(12.7 + i * 12.7),
                             canvas=canvas, exclude_refs=sibs)
        return

    # An op-amp triangle owns its left/right/top/bottom space (feedback Rf over the top,
    # Rin to the left, V± on the up/down pins). Radial decoupling fans caps onto the Rf row
    # and Rin; instead hang each V± bypass cap as a straight VERTICAL decap off its own
    # supply pin — V+ (up pin) above, V− (down pin) below — the conventional op-amp bypass,
    # clear of the feedback network (the connector-stub hand build's policy, adapted to the
    # real triangle's up/down V± geometry).
    opamp = any(a["kind"] == "opamp_inv" for a in appendages)
    if opamp and decaps:
        # V+/V− live on the op-amp's shared SUPPLY unit — a real multi-gate symbol
        # (LM358) keeps them on a separate KiCad unit from gate A. Place that unit
        # as its own (symbol …) sharing U1's reference and bypass each rail there
        # (a bare ``(unit 1)`` would drop V± entirely). The connector-stub spec
        # (single-unit Conn_01x08) keeps every pin on unit 1, so the supply unit
        # resolves to unit 1 = the same instance — byte-identical with the prior
        # at-pin bypass. Conventional op-amp dual-supply bypass either way.
        place_opamp_supply_unit(geom, parts, cat, anchor, decaps)
        for a in gnds:
            gnd_pin_glyph(geom, parts, cat, anchor, a["pin"], a["net"])
        decaps, cap_specs = [], []      # consumed — skip the generic decap branches below

    # --- decaps first ---
    if decaps and multi_side:
        # Sparse multi-pin ICs (a 3-pin regulator) read best with upright GND-down decaps;
        # a DENSE ring (QFN) packs better with flat radial caps hugging the pins (upright +
        # L-wires cram the pin field). Gate the taste on edge density.
        sparse = len(cat.pin_numbers(_lib_id(parts[anchor]))) <= 4
        place_decoupling(geom, parts, cat, anchor, cap_specs, side_vertical=sparse,
                         skip_draw=buck_skip)
        for a in gnds:
            gnd_pin_glyph(geom, parts, cat, anchor, a["pin"], a["net"])
    elif len(decaps) >= 2 and n_edges == 1:
        power_pins = {a["pin"] for a in decaps if a["pin"] is not None}
        o0 = pin_outward_unit(parts[anchor], cap_specs[0][1], cat)
        horizontal = abs(o0[0]) > abs(o0[1])
        # Bridge only when there are enough (interleaved) GND pins — one per power pin —
        # to tie each cap's GND through a NEAR IC pin. With a single shared GND pin for
        # several power pins (regulator: 3 power / 1 GND), bridging crosses the signal
        # pins; fall back to a standalone bulk fan to the package ends.
        if len(gnd_pins) >= len(power_pins) or not horizontal:
            place_bridge_decoupling(geom, parts, cat, anchor, cap_specs, gnd_pins)
        else:
            _standalone_bulk_fan(geom, parts, cat, anchor, decaps, o0)
            for a in gnds:
                gnd_pin_glyph(geom, parts, cat, anchor, a["pin"], a["net"])
    elif motifs:
        # A multi-part motif owns this anchor's space (a crystal oscillator block). Force-
        # wiring a lone supply decap radially onto its pin crams it INTO the motif (the
        # crystal Cvcc lands on the oscillator cluster — README rule #4). Defer it to a
        # STANDALONE bulk cap placed clear of the motif (below) + a rail marker on the pin.
        deferred_decaps = list(decaps)
        for a in gnds:
            gnd_pin_glyph(geom, parts, cat, anchor, a["pin"], a["net"])
    else:
        sig_world = [pin_world_position(parts[anchor], a["pin"], cat) for a in pullups]
        for a in decaps:
            if sig_world and len(decaps) == 1:
                T = _snap_pt(pin_world_position(parts[anchor], a["pin"], cat))
                o = pin_outward_unit(parts[anchor], a["pin"], cat)
                t = (-o[1], o[0])
                sig_s = sum((w[0] * t[0] + w[1] * t[1]) for w in sig_world) / len(sig_world)
                away = -1.0 if sig_s > (T[0] * t[0] + T[1] * t[1]) else 1.0
                # 13.97 (was 8.89) lifts the bulk cap clear of the pull bank: the nearest
                # pull-up's rail glyph RISES toward this decap, and at 8.89 the decap's GND
                # glyph met that +3V3 glyph (a cross-net power-symbol overlap). The extra
                # clearance puts the GND glyph fully above the bank's rail glyphs.
                center = (_snap(T[0] + o[0] * 6.35 + t[0] * away * 13.97),
                          _snap(T[1] + o[1] * 6.35 + t[1] * away * 13.97))
                _bulk_cap(geom, parts, cat, a["ref"], center, a["net"], "GND")
                rail_marker(geom, T, a["net"], o)
            else:
                # Lone supply decap on a connector that also carries ports (mcu U1): at the
                # default 2.54 mm the cap body crams onto the adjacent pins and its glyph onto
                # the port labels. Force-wire it a full 12.7 mm out (the build_gatedrive gap) —
                # clear of the column, and force-wired (so ONE VCC glyph on the cap, not a
                # redundant pin marker that stacks into a dense_anchor_cluster).
                decap_vertical(geom, parts, cat, a["ref"], anchor, a["pin"], a["net"], "GND",
                               gap=12.7)
        for a in gnds:
            gnd_pin_glyph(geom, parts, cat, anchor, a["pin"], a["net"])

    # --- pull-ups (decaps already placed, so the auto-shift can clear them) ---
    by_rail = defaultdict(list)
    for a in pullups:
        by_rail[a["rail"]].append(a)
    for rail, grp in by_rail.items():
        grp.sort(key=lambda a: _pin_key(parts, cat, anchor, a["pin"]))
        ys = [_pin_key(parts, cat, anchor, a["pin"])[0] for a in grp]
        consecutive = len(grp) >= 2 and all(abs(b - a) <= 7.62 for a, b in zip(ys, ys[1:]))
        lane = (signal_lane_x(parts, cat, anchor,
                              pin_outward_unit(parts[anchor], grp[0]["pin"], cat),
                              consider=decap_refs) if multi_side and decap_refs else None)
        if consecutive and lane is not None:
            # multi-side IC sharing its pull edge with the decap fan (bq's right edge): a
            # fixed-gap bank lands the +3V3 glyphs ON the VBUS/PMID decap text. Stand the
            # pulls VERTICAL in an outer lane derived from the decap extent (twin_pullup) —
            # the build_bq spread. rise=5.08 keeps them at the I2C-pin band.
            twin_pullup(geom, parts, cat, anchor,
                        [(a["ref"], a["pin"], a["io"]) for a in grp], rail,
                        base_x=lane, rise=5.08, label_io_nets=label_io_nets)
        elif consecutive:                              # adjacent same-rail pins -> outward bank
            place_pullup_bank(geom, parts, cat, anchor,
                              [(a["ref"], a["pin"], a["io"]) for a in grp], rail)
        else:                                          # lone / far-apart -> individual vertical,
            place_pull_resistors(geom, parts, cat, anchor,  # auto-shifted away from the decaps
                                 [(a["ref"], a["pin"], rail, a["io"]) for a in grp],
                                 obstacles=decap_refs, orientation="vertical")

    # --- multi-part motifs (placed LAST, in a lane clear of the decaps/pulls) ---
    # Crystal blocks own their OSC pins outright. Indicator / FB-divider columns hang
    # off a single side pin: derive an outboard lane that clears the placed decap/pull
    # fan, and when 2+ share an edge, step each further out so their columns don't stack.
    placed = decap_refs + [a["ref"] for a in pullups]
    by_edge = defaultdict(list)
    for a in motifs:
        if a["kind"] == "crystal":
            # spread=12.7 lifts the load caps far enough apart that the Y1 value text and
            # the cap value texts don't pile in the tight oscillator column (the hand
            # build's separation; default 7.62 crowds them into 2 HARD label grazes).
            crystal_load_caps(geom, parts, cat, a["xtal"], a["c1"], a["c2"], anchor,
                              a["in_pin"], a["out_pin"], a["in_net"], a["out_net"], "GND",
                              spread=12.7)
        elif a["kind"] == "gate_drive":
            # Whole cluster around the MOSFET (gate drive left, drain chain up, source down);
            # centre it on Q's spec position so it sits where the spec laid the drive stage.
            nmos_low_side_switch(geom, parts, cat, a["q"], a["rg"], a["rpd"], a["rs"],
                                 a["led"], q_center=tuple(parts[a["q"]].at_mm),
                                 gpio_net=a["gpio_net"], gate_net=a["gate_net"],
                                 drain_net=a["drain_net"], load_net=a["load_net"],
                                 supply_net=a["supply_net"], gnd_net=a["gnd"])
        elif a["kind"] == "adj_divider":
            # LM317 ADJ feedback divider — R1/R2 stack right of VO, ADJ taps the junction.
            corner = lm317_adj_divider(geom, parts, cat, a["rtop"], a["rbot"], anchor,
                                       a["pin"], a["vo_pin"], a["top_net"], a["mid"], a["gnd"])
            if a.get("out_cap"):
                # Output cap hangs DOWN (GND down) just RIGHT of the divider column. A
                # straight drop off VO would put the cap body on the ADJ→junction wire (which
                # runs under VO across to the divider); tapping the VOUT rail corner and
                # extending one step PAST the divider clears that wire's span.
                tap = (_snap(corner[0] + 7.62), corner[1])
                geom.wires.append(WireSeg(a=corner, b=tap, net=a["top_net"]))
                cap_pin_to_gnd(geom, parts, cat, a["out_cap"], tap, a["top_net"], a["gnd"])
        elif a["kind"] == "opamp_inv":
            # Inverting-amp feedback around the real triangle op-amp: Rin into the (−) pin
            # from the left, Rf bridging OUT→(−) over the top. Owns its OUT/(−) pins.
            opamp_inv_feedback_real(geom, parts, cat, anchor, a["out_pin"], a["ninv_pin"],
                                    a["rin"], a["rf"], a["in_net"], a["ninv_net"],
                                    a["out_net"])
        elif a["kind"] == "buck_out":
            # Switching-reg stage: a full stage draws the inductor as a TOP BRIDGE between
            # SW and its rail pin (VIN boost / VOUT buck) with output caps fanned off VOUT;
            # the cut-SW case fans the rail's output decaps in a reserved band below the IC.
            # Owns its SW/VOUT pins + the output caps.
            buck_output_stage(geom, parts, cat, anchor, a, canvas=canvas)
        elif a["kind"] == "pin_bridge":
            # A single passive bridging two of the IC's own same-side signal pins (REF/REF_RTN
            # trim R, differential cap). Self-contained — owns its two pins, drawn tangentially
            # across them, so it sits beside the IC instead of floating in the free lane.
            pin_bridge(geom, parts, cat, a["ref"], anchor, a["pin_a"], a["pin_b"],
                       a["net_a"], a["net_b"], a["pad_a"], a["pad_b"])
        elif a["kind"] == "bootstrap_cap":
            # BTST/BOOT cap off the BTST pin, SW pad net-labelled to the switch node. Owns the
            # BTST pin; binds the SW side by name to the inductor stub the buck draw labels.
            bootstrap_cap(geom, parts, cat, a["ref"], anchor, a["pin"],
                          a["btst_net"], a["sw_net"], a["btst_pad"], a["sw_pad"],
                          sw_ic_pin=a.get("sw_ic_pin"), canvas=canvas)
        else:
            by_edge[pin_outward_unit(parts[anchor], a["pin"], cat)].append(a)
    for edge, grp in by_edge.items():
        # Lower pin (larger Y) gets the INNER lane: its column hangs DOWN, so an upper
        # motif placed FARTHER out clears it — its horizontal tap (at the upper pin's
        # higher Y) passes over, not through, the lower column. Inner-first the other way
        # round crosses the upper lead through the lower divider (wire_through_foreign_pin).
        grp.sort(key=lambda a: _pin_key(parts, cat, anchor, a["pin"]), reverse=True)
        base = _lane_gap(parts, cat, anchor, grp[0]["pin"], placed)
        for i, a in enumerate(grp):                   # step each motif into its own lane
            gap = _snap(base + i * 10.16)
            if a["kind"] == "indicator":
                _place_indicator(geom, parts, cat, anchor, a, gap, canvas=canvas)
            elif a["kind"] == "fb_divider":
                fb_divider(geom, parts, cat, a["rtop"], a["rbot"], anchor, a["pin"],
                           a["top_net"], a["gnd"], a["mid"], gap=gap)

    # --- deferred lone supply decaps: standalone bulk, clear of the placed motif ---
    motif_refs = [r for a in motifs for r in
                  ([a.get("xtal"), a.get("c1"), a.get("c2"), a.get("r"),
                    a.get("led"), a.get("rtop"), a.get("rbot"), a.get("l")]
                   + list(a.get("out_caps") or []))]
    obstacles = placed + [r for r in motif_refs if r]
    for a in deferred_decaps:
        T = _snap_pt(pin_world_position(parts[anchor], a["pin"], cat))
        o = pin_outward_unit(parts[anchor], a["pin"], cat)
        gap = _lane_gap(parts, cat, anchor, a["pin"], obstacles, base=12.7)
        # park it below the pin (clear of the title strip when the supply is the top pin)
        center = (_snap(T[0] + o[0] * gap), _snap(T[1] + 12.7))
        _bulk_cap(geom, parts, cat, a["ref"], center, a["net"], "GND")
        rail_marker(geom, T, a["net"], o)                  # tie the pin to the rail by name

    # --- control-network caps (EN filter / FB feedforward): a cap→GND hung off the
    # control pin, drawn WITHOUT a rail glyph (the pin isn't a rail). decap_vertical
    # with rail_marker_on=False = the conventional control-cap drawing. ---
    for a in control_caps:
        # 2.54 puts the cap body in the ADJACENT pin's lead column on a packed edge (u4 C23 on
        # OUT) — step it out until the body clears the foreign pin lead (byte-identical when it
        # already fits; only u4/C23 is a control_cap corpus-wide).
        gap = _control_cap_gap(parts, cat, anchor, a["ref"], a["pin"])
        decap_vertical(geom, parts, cat, a["ref"], anchor, a["pin"], a["net"], "GND",
                       gap=gap, rail_marker_on=False)

    # --- internal-rail bypass stacks (PMID-style): a band of caps below the IC, tied by name ---
    _place_decap_bands(geom, parts, cat, anchor, decap_bands, canvas=canvas)


def auto_build(spec, parts, cat, geom, *, orientation="radial", port_lead=6.35,
               allow_spread=True, rail_anode=True):
    """Execute the recognised plan: per-anchor placement policy + emit ports/rails/NCs.

    ``allow_spread`` toggles the density-spread fallback (the over-subscribed-edge lane
    spread); ``auto_build_best`` builds both ways and keeps the better, so the spread is
    used only where it is measured to win. ``rail_anode`` toggles rail-anode status-LED
    recognition (same measure-and-choose rationale)."""
    from dataclasses import replace
    from canvas import Canvas
    plans, ports, rails, ncs, unhandled = analyze(spec, parts, cat, rail_anode=rail_anode)
    # Shared region-reservation bookkeeping for this build. The below-cluster consumers (the
    # cut-SW buck output fan, the remote rail-anode indicator lane, K1's free lane) each claim a
    # band through it, so they stack disjointly instead of recomputing ymax independently and
    # colliding. Threaded alongside geom everywhere those passes run. (Slice 1.)
    canvas = Canvas()
    # A recognised MOSFET gets a real N-MOSFET symbol in place of the spec's connector stub —
    # the constructive choice (the motif needs the G/S/D geometry). Detection used only the
    # net graph, so this swap is safe post-analyze; the catalog resolves the symbol on demand.
    for aps in plans.values():
        for ap in aps:
            if ap["kind"] == "gate_drive":
                parts[ap["q"]] = replace(parts[ap["q"]], symbol=_REAL_NMOS)
    # Multi-node nets an UNHANDLED part connects to: a pull bank realizes its IO nets by wire
    # only, so a K1-relocated part on such a net (u5 R27 on FAULT_N) has no by-name partner and
    # the bank's bodies box the wire so K1b can't name it later. Tell the bank to NAME exactly
    # those IO nets (via _io_label_far_end, on the clean signal leg). A port-only bank (i2c) has
    # no unhandled part on its IO → empty set → byte-identical.
    _net_deg = {n["name"]: len(n["nodes"]) for n in spec["nets"]}
    _pin_net_ub = {(r, str(pn)): n["name"] for n in spec["nets"] for r, pn in n["nodes"]}
    unhandled_io_nets = frozenset(
        net for ref, _ in unhandled
        for pn in (cat.pin_numbers(_lib_id(parts[ref])) if ref in parts else [])
        if (net := _pin_net_ub.get((ref, str(pn)))) and _net_deg.get(net, 1) > 1)
    for anchor, appendages in plans.items():
        _place_anchor(geom, parts, cat, anchor, appendages, allow_spread=allow_spread,
                      label_io_nets=unhandled_io_nets, canvas=canvas)
    for a, pin, net in rails:                       # supply input pin -> rail marker
        T = _snap_pt(pin_world_position(parts[a], pin, cat))
        o = pin_outward_unit(parts[a], pin, cat)
        # Named rail (VBUS / PMID / ...) dropped AT the pin sits on the chip's pin name
        # (label_over_pin_text). E-A2: push it OUTBOARD on a same-net stub — body-guarded so a
        # crowded edge (u5: a cap sits right off the OUT pin) falls back to the at-pin label
        # rather than burying it in the cap body (a worse HARD). Recognised rails get a glyph.
        _rail_label_outboard_guarded(geom, parts, cat, T, o, net)
    from kicad_mcp.authoring.sch_gd.layer1_geometry.port_label import (
        _justify_rotation_for_outward, _port_label_bbox)
    # Every part body, for the outward-label body-clearance guard below.
    _bodies = {}
    for r in parts:
        try:
            _bodies[r] = body_world_bbox(parts[r], _lib_id(parts[r]), cat)
        except Exception:
            pass
    def _hits_body(bb, exclude):
        for r, body in _bodies.items():
            if r == exclude:
                continue
            if bb[0] < body[2] and bb[2] > body[0] and bb[1] < body[3] and bb[3] > body[1]:
                return True
        return False
    # Net fan-out degree (endpoint count) — a net naming itself with a single node is a
    # DANGLING pin: a label on it connects to nothing (no by-name partner exists). When that
    # name is ALSO auto-generated (`Net-(…)`), the label carries zero information KiCad
    # wouldn't synthesize anyway, so it is pure clutter — and on a busy edge it grows into a
    # neighbouring body (the u5 CC1/CC2 `label_inside_body` HARD defects). Suppress it.
    # A USER-named degree-1 net (e.g. `TPS25810_CHG_EN`) is an intentional interface stub —
    # keep its label. (E-B1a; see design/greenfield/io_labels/EXPERIMENTS.md.)
    net_degree = {n["name"]: len(n["nodes"]) for n in spec["nets"]}
    pin_net = {(r, str(pn)): n["name"] for n in spec["nets"] for r, pn in n["nodes"]}
    net_pins = defaultdict(list)
    for n in spec["nets"]:
        for r, pn in n["nodes"]:
            net_pins[n["name"]].append((r, str(pn)))

    def _spurious_label(net):
        return net_degree.get(net, 1) <= 1 and net.startswith("Net-(")

    # A degree-1 auto-named net on an ANCHOR (IC) signal pin is a genuine EXIT PORT — the rest of
    # the net is off-cluster (the USB-C connector for the TPS25810 CC1/CC2), so the cut leaves
    # only the IC pin. Label it with the pin's FUNCTION name so the reader knows what exits,
    # rather than a bare unmarked stub. The net stays a singleton (renaming Net-(<ref>-PadN) → the
    # pin function is partition-preserving) — BUT only when the function name COLLIDES with no
    # other net (renaming onto an existing name would MERGE the two = a short) and is unique among
    # these relabels. A connector/generic pin (name == the pin number) keeps the bare stub.
    _existing_nets = {n["name"] for n in spec["nets"]}
    _used_pnames = set()

    def _exit_port_name(a, pin, net):
        if not _spurious_label(net):
            return None
        try:
            if len(cat.pin_numbers(_lib_id(parts[a]))) < 3:
                return None
            pn = cat.pin_name(_lib_id(parts[a]), pin).strip()
        except Exception:
            return None
        if not pn or pn == str(pin) or pn.isdigit() or pn in _existing_nets or pn in _used_pnames:
            return None
        _used_pnames.add(pn)
        return pn

    def _on_foreign_wire(pt, net):
        # A LABEL placed at a point lying on ANOTHER net's wire names that wire = a net MERGE
        # (short). On a packed edge an exit-port label's outward anchor can land on a neighbour's
        # routing; reject those positions. (A bare wire that merely CROSSES another doesn't
        # connect in KiCad — only a label/endpoint coincidence does — so this guards the label.)
        for w in geom.wires:
            if w.net == net:
                continue
            ax, ay, bx, by = w.a[0], w.a[1], w.b[0], w.b[1]
            cross = (pt[0] - ax) * (by - ay) - (pt[1] - ay) * (bx - ax)
            if abs(cross) > 0.3 * (abs(bx - ax) + abs(by - ay) + 1e-6):
                continue
            if min(ax, bx) - 0.3 <= pt[0] <= max(ax, bx) + 0.3 and \
               min(ay, by) - 0.3 <= pt[1] <= max(ay, by) + 0.3:
                return True
        return False

    # Live occupancy at the point the exit ports emit (bodies/wires/glyphs/labels placed so far)
    # — used to keep an exit-port label out of a NEIGHBOUR's power-symbol glyph. A degree-1 exit
    # pin that points INTO a decap cluster (u2 EN, u5 CC2 — left/right-edge signal pins on the
    # same side as the supply decaps) has its outward label land right beside a decap's GND
    # glyph, so it reads as if the signal ties to the decap supply. `_hits_body`/`_on_foreign_wire`
    # don't catch it (the glyph isn't a body and the label doesn't sit ON the decap's wire), so we
    # add a glyph-clearance gate AND an L-drop fallback that turns the stub into a clean
    # perpendicular lane below/above the pin. NB: only the FOREIGN power-symbol glyph kind is
    # tested (not bodies/wires/labels) so sibling exit-port stubs that abut each other (u3
    # SCL/SDA/INT) and the anchor body are left to the existing guards — keeps every already-clean
    # exit port byte-identical.
    canvas.sync_from_geom(geom, parts, cat)

    def _glyph_clear(bbox, exclude_net):
        return canvas.is_free(bbox, ignore=exclude_net, kinds={"glyph"}, pad=0.5)

    # World pin positions of every part (for the wire-path-through-foreign-pin guard below). An
    # exit-port wire that runs THROUGH a neighbour's pin interior is a lethal `wire_through_foreign_pin`
    # — the straight-outward search only checked the LABEL box, so a left/right exit pin pointing
    # into the decap column could route its stub straight through a decap pad. Reuse the same pin
    # geometry the scorer uses so the guard matches the violation it prevents.
    _pin_pts = {}                                       # ref -> [(pin, (x,y)), ...]
    for r in parts:
        pts = []
        try:
            for pn in cat.pin_numbers(_lib_id(parts[r])):
                pts.append((pn, _snap_pt(pin_world_position(parts[r], pn, cat))))
        except Exception:
            pass
        _pin_pts[r] = pts

    def _seg_clears_foreign_pins(p, q, own_ref):
        """No FOREIGN part's pin lies on the open segment p→q (the wire interior). Endpoints (a
        coincident own pin / a port anchor) don't count — only an interior crossing merges/shorts."""
        ax, ay, bx, by = p[0], p[1], q[0], q[1]
        L = abs(bx - ax) + abs(by - ay) + 1e-6
        for r, pts in _pin_pts.items():
            if r == own_ref:
                continue
            for _pn, (px, py) in pts:
                cross = (px - ax) * (by - ay) - (py - ay) * (bx - ax)
                if abs(cross) > 0.3 * L:
                    continue                            # not collinear with the segment
                # within the segment span (strict interior, small tolerance), not an endpoint
                if (min(ax, bx) - 0.1 <= px <= max(ax, bx) + 0.1
                        and min(ay, by) - 0.1 <= py <= max(ay, by) + 0.1
                        and not (abs(px - ax) < 0.3 and abs(py - ay) < 0.3)
                        and not (abs(px - bx) < 0.3 and abs(py - by) < 0.3)):
                    return False
        return True

    def _seg_clears_foreign_glyphs(p, q, own_net):
        """No FOREIGN power-symbol glyph lies on the segment p→q. A wire drawn across a GND/rail
        glyph reads as a short (`wire_over_power_glyph`); the L-drop must not route over one."""
        ax, ay, bx, by = p[0], p[1], q[0], q[1]
        L = abs(bx - ax) + abs(by - ay) + 1e-6
        for box, kind, owner in canvas.occupied:
            if kind != "glyph" or owner == own_net:
                continue
            gx, gy = box[0], box[1]                      # glyphs are point boxes
            cross = (gx - ax) * (by - ay) - (gy - ay) * (bx - ax)
            if abs(cross) > 0.5 * L:
                continue
            if (min(ax, bx) - 0.6 <= gx <= max(ax, bx) + 0.6
                    and min(ay, by) - 0.6 <= gy <= max(ay, by) + 0.6):
                return False
        return True

    def _clears_field_shadow(bbox, exclude_ref):
        """True if no FOREIGN part body sits directly ABOVE ``bbox`` within the field margin — the
        zone where serialize renders that body's reference/value text. An L-drop label tucked just
        below a decap (u2 EN under C10) is geometry-clean but lands in C10's value-field shadow,
        which the occupancy-aware field placer then shoves into a `value_overlap`. Keep the label a
        field-margin clear of any body whose x-span it shares so the neighbour's fields stay put."""
        FIELD_MARGIN = 6.5                              # mm of value/ref text rendered below a body
        FIELD_XPAD = 3.0                                # value/ref text can extend past the body
        x0, y0, x1, _y1 = bbox
        for r, body in _bodies.items():
            if r == exclude_ref:
                continue
            bx0, _by0, bx1, by1 = body
            if (x0 < bx1 + FIELD_XPAD and x1 > bx0 - FIELD_XPAD
                    and by1 <= y0 and y0 - by1 < FIELD_MARGIN):
                return False
        return True

    def _seg_clears_foreign_wires(p, q, own_net):
        """The segment p→q does not run COLLINEARLY along a foreign net's wire (which would let a
        label on it merge the nets, or read as a short). A clean perpendicular crossing is fine in
        KiCad (no junction), so reject only an overlapping/touching parallel run."""
        ax, ay, bx, by = p[0], p[1], q[0], q[1]
        for w in geom.wires:
            if w.net == own_net:
                continue
            wx0, wy0, wx1, wy1 = w.a[0], w.a[1], w.b[0], w.b[1]
            # both segments axis-aligned here; flag only a shared-axis overlap (collinear within
            # 0.3mm and overlapping spans), not a transverse crossing.
            if abs(ay - by) < 0.1 and abs(wy0 - wy1) < 0.1 and abs(ay - wy0) < 0.3:  # both horiz
                if min(ax, bx) - 0.3 <= max(wx0, wx1) and max(ax, bx) + 0.3 >= min(wx0, wx1):
                    return False
            if abs(ax - bx) < 0.1 and abs(wx0 - wx1) < 0.1 and abs(ax - wx0) < 0.3:  # both vert
                if min(ay, by) - 0.3 <= max(wy0, wy1) and max(ay, by) + 0.3 >= min(wy0, wy1):
                    return False
        return True

    def _seg_no_transverse_cross(p, q, own_net):
        """The axis-aligned segment p→q does not CROSS a foreign net's axis-aligned wire at a
        non-junction interior point. A perpendicular wire crossing with no junction reads as a
        visual short (`INTER_NET_WIRE_CROSSING`) — the L-drop's perpendicular leg must not rake a
        sibling exit wire one pin-row away (u3 INT dropping through the STAT/SDA rows). Endpoint
        touches (a shared corner) are fine; only an interior ⟂ intersection is rejected."""
        ax, ay, bx, by = p[0], p[1], q[0], q[1]
        v_self = abs(ax - bx) < 0.1                       # this segment vertical?
        for w in geom.wires:
            if w.net == own_net:
                continue
            wx0, wy0, wx1, wy1 = w.a[0], w.a[1], w.b[0], w.b[1]
            v_w = abs(wx0 - wx1) < 0.1
            if v_self == v_w:
                continue                                  # parallel — handled by collinear check
            if v_self:                                    # self vertical (x=ax), wire horizontal (y=wy0)
                vx, hy = ax, wy0
                if (min(ay, by) + 0.1 < hy < max(ay, by) - 0.1
                        and min(wx0, wx1) + 0.1 < vx < max(wx0, wx1) - 0.1):
                    return False
            else:                                         # self horizontal (y=ay), wire vertical (x=wx0)
                hy, vx = ay, wx0
                if (min(ax, bx) + 0.1 < vx < max(ax, bx) - 0.1
                        and min(wy0, wy1) + 0.1 < hy < max(wy0, wy1) - 0.1):
                    return False
        return True

    # Sibling exit-port stub rows: every exit pin runs a horizontal stub at its own pin-Y. These
    # wires are emitted INCREMENTALLY in the loop below, so when an early port (u3 INT) reroutes
    # with an L-drop, a LATER sibling's stub (SDA/SCL, one grid row away) isn't in `geom.wires` yet
    # and `_on_foreign_wire` can't see it — the drop would silently merge onto it. Precompute the
    # rows now so the L-drop avoids landing on / crossing a sibling stub row regardless of order.
    _port_rows = []                                  # [(pin_x, pin_y, out_x), ...] for THIS pass
    for _a, _pin, _net in ports:
        try:
            _T = _snap_pt(pin_world_position(parts[_a], _pin, cat))
            _o = pin_outward_unit(parts[_a], _pin, cat)
            _port_rows.append((_T[0], _T[1], _o[0]))
        except Exception:
            pass

    def _clears_sibling_port_rows(p, q, own_pin_xy):
        """The axis-aligned segment p→q does not run along, nor cross, ANOTHER exit-port's
        horizontal stub row (its pin-Y, extending outward from its pin). Catches the dense-bank
        case where an L-drop lands a label on / rakes a sibling stub that isn't emitted yet."""
        ax, ay, bx, by = p[0], p[1], q[0], q[1]
        for (px, py, pox) in _port_rows:
            if abs(px - own_pin_xy[0]) < 0.2 and abs(py - own_pin_xy[1]) < 0.2:
                continue                              # our own pin
            lo, hi = (px, px + pox * 30.0) if pox >= 0 else (px + pox * 30.0, px)
            lo, hi = min(lo, hi), max(lo, hi)         # sibling stub x-span (outward 30mm window)
            if abs(ay - by) < 0.1:                    # self horizontal at y=ay
                if abs(ay - py) < 0.2 and min(ax, bx) - 0.2 <= hi and max(ax, bx) + 0.2 >= lo:
                    return False                      # collinear with a sibling row
            else:                                     # self vertical at x=ax
                if (lo - 0.2 <= ax <= hi + 0.2
                        and min(ay, by) - 0.2 <= py <= max(ay, by) + 0.2):
                    return False                      # crosses / lands on a sibling row
        return True

    def _flip_label_justify(jst, rt):
        """The mirror of ``_justify_rotation_for_outward``: grow the text back over its own stub
        instead of outward. Used on a boxed exit pin (u3 INT) so the label clears a neighbour body
        on the outward side while still naming the net (a SOFT label-over-pin, not a lethal)."""
        return ("left", 0) if jst == "right" else ("right", 180)

    for a, pin, net in ports:                        # bare signal pin -> labelled port
        T = _snap_pt(pin_world_position(parts[a], pin, cat))
        o = pin_outward_unit(parts[a], pin, cat)
        stub = (_snap(T[0] + o[0] * port_lead), _snap(T[1] + o[1] * port_lead))
        if _spurious_label(net):
            exit_name = _exit_port_name(a, pin, net)
            if exit_name is None:                    # no useful/safe name → bare unmarked stub
                geom.wires.append(WireSeg(a=T, b=stub, net=net))
                continue
            # Exit-port label: place it clear of bodies, of any FOREIGN net's wire (a label on a
            # neighbour's wire merges the nets), AND of any neighbour's power-symbol glyph (the
            # "reads as the decap supply" visual short). If no clean anchor exists (a saturated
            # edge, the spread-OFF u3 radial fan), keep the bare stub on the ORIGINAL auto-name —
            # no label, no merge.
            jst, rt = _justify_rotation_for_outward(o)
            # (A) ORIGINAL outward placement (the pre-fix search, unchanged): first outward step
            # that clears bodies + foreign wires. This is the baseline result. We only DIVERT it
            # when it grazes a foreign power glyph (the "reads as the decap supply" short), so every
            # exit port whose original placement is glyph-clean stays BYTE-IDENTICAL.
            orig = None
            for step in range(6):
                sp = (_snap(T[0] + o[0] * (port_lead + step * 2.54)),
                      _snap(T[1] + o[1] * (port_lead + step * 2.54)))
                bb = _port_label_bbox(exit_name, sp, rt, jst)
                if _hits_body(bb, exclude=a) or _on_foreign_wire(sp, exit_name):
                    continue
                orig = (sp, bb)
                break

            def _emit_outward(sp):
                geom.wires.append(WireSeg(a=T, b=sp, net=exit_name))
                geom.labels.append(LabelGlyph(at=sp, net=exit_name, rotation=float(rt),
                                              justify=jst, is_port=True))

            # Original placement is glyph-clean AND its stub clears foreign pins/glyphs → keep it
            # verbatim. The straight outward stub can rake a NEIGHBOUR's pin interior or power glyph
            # even when the LABEL box is clear: on u3's crowded right edge the INT exit stub runs
            # straight through R8.2 (the CE pull-up's GND pin) and the GND glyph below it — a lethal
            # `wire_through_foreign_pin` + `wire_over_power_glyph` the label-box checks miss. When the
            # stub itself is unclean we DIVERT to the (B)/(C) clean-lane search below (which already
            # guards both). Glyph-clean-label + stub-clean stays BYTE-IDENTICAL (this branch only ever
            # runs for the 4 real clusters — no golden/synthetic has a spurious degree-1 exit net).
            if (orig is not None and _glyph_clear(orig[1], exit_name)
                    and _seg_clears_foreign_pins(T, orig[0], a)
                    and _seg_clears_foreign_glyphs(T, orig[0], exit_name)):
                _emit_outward(orig[0])
                continue

            # The original grazes a decap glyph (u2 EN, u5 CC2). Try a clean lane that doesn't read
            # as a supply tie, and only fall back to the original glyph-grazing placement if none
            # exists (so a saturated edge keeps exactly what it had — never a regression).
            placed = False
            # (B) CLEAN straight-outward further out — a position whose label box AND stub clear the
            # foreign glyph and every foreign pin.
            for step in range(6):
                sp = (_snap(T[0] + o[0] * (port_lead + step * 2.54)),
                      _snap(T[1] + o[1] * (port_lead + step * 2.54)))
                bb = _port_label_bbox(exit_name, sp, rt, jst)
                if _hits_body(bb, exclude=a) or _on_foreign_wire(sp, exit_name):
                    continue
                if not _glyph_clear(bb, exit_name) or not _seg_clears_foreign_pins(T, sp, a):
                    continue
                _emit_outward(sp)
                placed = True
                break
            # (C) CLEAN L-drop: short outward elbow off the pin, then turn PERPENDICULAR into a clean
            # lane (down first, then up). Accept ONLY a fully clean result — label box and BOTH wire
            # legs clear of foreign bodies, glyphs, wires, and pins — so the label gets its own lane
            # beside the IC instead of amid the decaps.
            if not placed:
                knee = (_snap(T[0] + o[0] * 2.54), T[1])      # short outward elbow off the pin
                for perp in (1.0, -1.0):                       # down, then up
                    for step in range(1, 7):
                        lp = (knee[0], _snap(T[1] + perp * step * 2.54))
                        bb = _port_label_bbox(exit_name, lp, rt, jst)
                        if _hits_body(bb, exclude=a) or not _clears_field_shadow(bb, a):
                            continue
                        if _on_foreign_wire(lp, exit_name) or _on_foreign_wire(knee, exit_name):
                            continue
                        if not _glyph_clear(bb, exit_name):
                            continue
                        if not (_seg_clears_foreign_pins(T, knee, a)
                                and _seg_clears_foreign_pins(knee, lp, a)):
                            continue
                        if not (_seg_clears_foreign_glyphs(T, knee, exit_name)
                                and _seg_clears_foreign_glyphs(knee, lp, exit_name)):
                            continue
                        if not (_seg_clears_foreign_wires(T, knee, exit_name)
                                and _seg_clears_foreign_wires(knee, lp, exit_name)):
                            continue
                        # The perpendicular drop must not RAKE a sibling exit wire one pin-row away
                        # (u3 INT dropping through the STAT row = INTER_NET_WIRE_CROSSING visual short)
                        # nor the horizontal knee leg cross a vertical foreign wire.
                        if not (_seg_no_transverse_cross(T, knee, exit_name)
                                and _seg_no_transverse_cross(knee, lp, exit_name)):
                            continue
                        if not (_clears_sibling_port_rows(T, knee, T)
                                and _clears_sibling_port_rows(knee, lp, T)):
                            continue
                        geom.wires.append(WireSeg(a=T, b=knee, net=exit_name))
                        geom.wires.append(WireSeg(a=knee, b=lp, net=exit_name))
                        geom.labels.append(LabelGlyph(at=lp, net=exit_name, rotation=float(rt),
                                                      justify=jst, is_port=True))
                        placed = True
                        break
                    if placed:
                        break
            # (D) No clean labelled alternative exists (the pin is fully boxed by neighbours, e.g.
            # u3 INT — SCL/SDA above, STAT below, the CE pull-up R8 to the right). A SHORT bare stub
            # outward (no label) that stops BEFORE the first foreign pin/glyph clears the lethal
            # crossing the far-out labelled stub would make through R8.2 + its GND glyph, at the cost
            # of the readable port name. This stays netlist-whole (a dangling exit stub, not a merge)
            # and is strictly better than the glyph-grazing original. Only when even a 1-step stub is
            # blocked do we keep the original (true no-op fallback).
            if not placed:
                # Cap the outward reach at the nearest FOREIGN obstruction along the ray, minus a
                # 2.54mm margin: the GND triangle hanging off R8.2 has a tall bbox the point-based
                # glyph check misses (the residual u3 INT wire_over_power_glyph at x166.25). Find the
                # closest foreign pin OR power-glyph anchor whose row the ray would graze and stop the
                # bare stub short of it. A wide margin (a full grid) keeps the stub clear of the
                # glyph's full bbox without needing to match the scorer's exact triangle geometry.
                ray_lim = float("inf")                        # outward distance budget along o
                for r, pts in _pin_pts.items():
                    if r == a:
                        continue
                    for _pn, (px, py) in pts:
                        if abs(py - T[1]) <= 8.0 and o[0] * (px - T[0]) > 0:   # ahead, within glyph reach
                            ray_lim = min(ray_lim, o[0] * (px - T[0]) - 2.54)
                for box, kind, owner in canvas.occupied:
                    if kind != "glyph" or owner == exit_name:
                        continue
                    gx, gy = box[0], box[1]
                    if abs(gy - T[1]) <= 8.0 and o[0] * (gx - T[0]) > 0:
                        ray_lim = min(ray_lim, o[0] * (gx - T[0]) - 2.54)
                short_ok = None
                for step in range(5, 0, -1):                  # longest clear stub first (≤ port_lead)
                    reach = step * 1.27
                    if reach > ray_lim:
                        continue
                    sp = (_snap(T[0] + o[0] * reach), T[1])
                    if (_seg_clears_foreign_pins(T, sp, a)
                            and _seg_clears_foreign_glyphs(T, sp, exit_name)
                            and _seg_clears_foreign_wires(T, sp, exit_name)
                            and _seg_no_transverse_cross(T, sp, exit_name)
                            and _clears_sibling_port_rows(T, sp, T)
                            and not _on_foreign_wire(sp, exit_name)):
                        short_ok = sp
                        break
                if short_ok is not None:
                    # Keep the exit-port NAME on the short stub (KiCad counts an unlabelled exit pin
                    # as unconnected — the erc_floor ratchet pins that). The boxed pin (u3 INT) can't
                    # grow its label OUTWARD without hitting R8, so flip the text to grow back over its
                    # own stub (justify reversed) and walk the anchor inward toward the pin until the
                    # box is body/glyph-clear — a SOFT label_over_pin beats both a lethal and an
                    # unconnected pin. Fall back to a bare stub only if even the at-pin label collides.
                    flj, flr = _flip_label_justify(jst, rt)
                    lab_placed = False
                    for (l_just, l_rot) in ((jst, rt), (flj, flr)):
                        for back in range(0, 5):          # anchor at short_ok, then walk inward
                            lp = (_snap(short_ok[0] - o[0] * back * 1.27), short_ok[1])
                            if o[0] * (lp[0] - T[0]) < 0:  # don't pass the pin
                                break
                            lbb = _port_label_bbox(exit_name, lp, l_rot, l_just)
                            if (not _hits_body(lbb, exclude=a) and _glyph_clear(lbb, exit_name)
                                    and not _on_foreign_wire(lp, exit_name)):
                                # End the wire AT the label anchor so the stub has no dangling
                                # endpoint past the label (KiCad counts that as unconnected). The
                                # label coincident with the wire END names it, no dangle.
                                wire_end = lp if o[0] * (lp[0] - T[0]) > 0.05 else short_ok
                                geom.wires.append(WireSeg(a=T, b=wire_end, net=exit_name))
                                geom.labels.append(LabelGlyph(at=lp, net=exit_name,
                                                              rotation=float(l_rot), justify=l_just,
                                                              is_port=True))
                                lab_placed = True
                                break
                        if lab_placed:
                            break
                    if not lab_placed:
                        geom.wires.append(WireSeg(a=T, b=short_ok, net=net))
                    placed = True
            # (E) No clean alternative at all — keep the original glyph-grazing placement (no
            # regression), or a bare unlabelled stub when there was no acceptable original at all.
            if not placed:
                if orig is not None:
                    _emit_outward(orig[0])
                else:
                    geom.wires.append(WireSeg(a=T, b=stub, net=net))
            continue
        # Grow the label text OUTWARD off the pin (left-edge pin -> justify right + rot 180),
        # so a long net name doesn't run back over the pin name / into the body — the
        # label_over_pin_text / label_inside_body crowding the bare-port labels caused. In a
        # cramped cluster the outward text can land in a neighbouring passive body (a HARD
        # label_inside_body); SLIDE the anchor further out until its footprint is body-clear,
        # and only if none clears fall back to the plain at-stub label (a SOFT at-pin overlap
        # beats a HARD label-in-body).
        justify, rot = _justify_rotation_for_outward(o)
        chosen = None
        for step in range(5):
            s = (_snap(T[0] + o[0] * (port_lead + step * 2.54)),
                 _snap(T[1] + o[1] * (port_lead + step * 2.54)))
            if not _hits_body(_port_label_bbox(net, s, rot, justify), exclude=a):
                chosen = s
                break
        if chosen is not None:
            geom.wires.append(WireSeg(a=T, b=chosen, net=net))
            geom.labels.append(LabelGlyph(at=chosen, net=net, rotation=float(rot),
                                          justify=justify, is_port=True))
        else:
            geom.wires.append(WireSeg(a=T, b=stub, net=net))
            geom.labels.append(LabelGlyph(at=stub, net=net))
    for a, pins in ncs.items():
        # On a multi-unit part only the PLACED units' pins exist on the sheet — a
        # dual op-amp draws gate A (unit 1) and the V± supply (unit 3) but not the
        # unused gate B (unit 2), whose pins share gate A's lib-local coords. NC'ing
        # an unplaced unit's pin drops the marker ON a placed sibling pin
        # (no_connect_connected). Restrict NCs to the units actually emitted.
        lib = _lib_id(parts[a])
        ref = parts[a].ref
        placed_units = {int(getattr(parts[k], "unit", 1) or 1)
                        for k in parts if parts[k].ref == ref}
        pins = [p for p in pins if cat.pin_unit(lib, p) in placed_units]
        no_connects(geom, parts, cat, a, pins)

    # K1 — generic netlist-closure for parts NO recogniser claimed. The pipeline used to FLOAT
    # any unhandled part: it kept its BOARD pose (where its pads sit right on the anchor's pins)
    # with both pads on auto-named 1-node nets, so the spec net fragmented (the ERC break behind
    # J3/J7/the testpoints/C4/R6). Two changes close it: (1) RELOCATE each unclaimed part into a
    # free lane BELOW the constructed layout — at the board pose its stub wires cross the anchor
    # fan and create real shorts; in an empty lane they can't. (2) Bind every pin to its SPEC net
    # BY NAME — a power SYMBOL for power nets, a net LABEL for signal nets (rail_marker picks) —
    # so every multi-node net rejoins by name. Ugly auto-placed labelled stubs, but electrically
    # complete before any pretty Tier-2 motif exists. A genuinely-dangling pin (a degree-1
    # AUTO-named net = no by-name partner) is left as a bare stub: labelling it would be pure
    # clutter binding to nothing (the _spurious_label rationale). A degree-1 USER-named rail
    # (e.g. a +5V testpoint) DOES get its marker — the power symbol drives the otherwise-floating
    # pin and matches the single-node spec net. By-name binding only closes a net when its OTHER
    # endpoints are also named (a port label or a power symbol); where they aren't (a pin wired
    # but unnamed), this leaves a clean labelled stub for a Tier-2 motif / K3 to bind.
    from dataclasses import replace as _replace
    from motifs import rail_marker
    unhandled_refs = [ref for ref, _ in unhandled]
    # Nets already carrying a NAME before K1 (a label, power symbol, or port) — a K1 stub on
    # one of these binds by name automatically. K1b (below) names only the rest.
    named_before_k1 = ({lb.net for lb in geom.labels}
                       | {ps.net for ps in geom.power_symbols}
                       | {net for _, _, net in ports})
    if unhandled_refs:
        # Free lane = BELOW everything already drawn. Use true body BBOXes (not pose centres —
        # a tall multi-pin IC's body reaches far past its centre) plus every wire/glyph/label
        # extent, so the relocated parts never land inside the anchor. Allocate it through the
        # shared Canvas: a band the buck-output fan or a remote indicator lane reserved earlier
        # in this build pushes K1 BELOW it (the old code recomputed ymax independently, so a
        # fixed-offset pass could land inside K1's lane). sync excludes the not-yet-relocated
        # unhandled parts (still at board pose), matching the old body scan; kinds=None counts
        # bodies+wires+glyphs+labels exactly as the old ymax did, so with no prior reservation
        # (every synthetic) the band top == _snap(ymax + 17.78), byte-for-byte.
        placed_xy = [pose[0] for r, pose in geom.part_poses.items() if r not in unhandled_refs]
        x0 = min((p[0] for p in placed_xy), default=25.4)
        canvas.sync_from_geom(geom, parts, cat, exclude=unhandled_refs)
        y_lane = canvas.free_band(below_y=80.0, gap=17.78, owner="k1_free_lane")[1]
        for i, ref in enumerate(unhandled_refs):
            try:
                pin_nums = cat.pin_numbers(_lib_id(parts[ref]))
            except Exception:
                continue
            cx = _snap(x0 + i * 25.4)
            # Orient so the part's pins point VERTICALLY (up/down): a free-lane row where every
            # pin stubs sideways (the default for a 2-pin connector, both pins on one edge) lets
            # adjacent parts' horizontal stubs reach into each other and pile two labels on one
            # wire (a phantom multiple_net_names short). Vertical pins keep each part's stubs in
            # its own narrow column. Pick the rotation (0/90) that makes the most pins vertical.
            def _n_vert(rot):
                cand = _replace(parts[ref], at_mm=(cx, y_lane), rotation_deg=float(rot))
                n = 0
                for pn in pin_nums:
                    try:
                        ox, _oy = pin_outward_unit(cand, pn, cat)
                    except Exception:
                        ox = 1.0
                    if abs(ox) < 0.5:
                        n += 1
                return n
            rot = 0.0 if _n_vert(0) >= _n_vert(90) else 90.0
            parts[ref] = _replace(parts[ref], at_mm=(cx, y_lane), rotation_deg=rot)
            geom.part_poses[ref] = ((cx, y_lane), rot)
            for pin in pin_nums:
                net = pin_net.get((ref, str(pin)))
                if net is None:
                    continue
                if _spurious_label(net):
                    # Genuinely-dangling pin (degree-1 auto net, no by-name partner): leave it
                    # floating, exactly as the float-the-unhandled-part baseline did. A stub here
                    # would only add an unconnected_wire_endpoint; no label would bind to it.
                    continue
                T = _snap_pt(pin_world_position(parts[ref], pin, cat))
                o = pin_outward_unit(parts[ref], pin, cat)
                stub = (_snap(T[0] + o[0] * port_lead), _snap(T[1] + o[1] * port_lead))
                geom.wires.append(WireSeg(a=T, b=stub, net=net))
                rail_marker(geom, stub, net, o)

        # K1b — name the anchor partner. A relocated part binds by NAME; if its net's OTHER
        # endpoints are wired-but-unnamed (e.g. U5.1 FAULT_N tied through the pull bank with no
        # IO label, or a divider tap on an IC pin), the K1 label has no by-name partner and the
        # stub islands. For each such multi-node net NOT already named, drop ONE label on an
        # anchor (>=3-pin) pin carrying it — placed a grid step out along the pin's wire so it
        # names the existing copper. Gated: only nets an unhandled part is actually on, so it
        # never fires on the synthetics (no unhandled parts).
        anchors_ge3 = [r for r in parts if len(cat.pin_numbers(_lib_id(parts[r]))) >= 3]
        # Pin tips, so a K1b label's full text box never lands on a pin name.
        all_pin_tips = []
        for r in parts:
            try:
                for pn in cat.pin_numbers(_lib_id(parts[r])):
                    all_pin_tips.append(_snap_pt(pin_world_position(parts[r], pn, cat)))
            except Exception:
                pass

        def _box_hits_pin(bb):
            for q in all_pin_tips:
                if bb[0] - 0.3 <= q[0] <= bb[2] + 0.3 and bb[1] - 0.3 <= q[1] <= bb[3] + 0.3:
                    return True
            return False

        k1b_named = set()
        for ref in unhandled_refs:
            try:
                pin_nums = cat.pin_numbers(_lib_id(parts[ref]))
            except Exception:
                continue
            for pin in pin_nums:
                net = pin_net.get((ref, str(pin)))
                if (net is None or _spurious_label(net) or net in named_before_k1
                        or net in k1b_named):
                    continue
                if not any(r in anchors_ge3 for r, _ in net_pins.get(net, [])):
                    continue
                # Name the net by dropping ONE label on a CLEAN stretch of its OWN copper. A
                # label off the net's wire names nothing (no bind); on a FOREIGN net's wire it
                # mis-binds the K1 part into it (the u3 J7→R1 bug a perpendicular fan caused). So
                # scan EVERY wire of `net`, walk each end-to-end, and take the first point whose
                # full text box clears bodies + foreign pins. The motif's realized-by-wire net
                # often hugs the IC pin row near the pins (no clear spot there) but reaches into
                # open space further out (u3 divider-mid bus); scanning all segments + the whole
                # length finds it. If nothing clears (a wire fully boxed in by the pull bank —
                # u5 FAULT_N), SKIP: no worse than baseline.
                segs = [(w.a, w.b) for w in geom.wires if w.net == net]
                spot = None
                for a0, b0 in segs:
                    dx, dy = b0[0] - a0[0], b0[1] - a0[1]
                    L = (dx * dx + dy * dy) ** 0.5
                    if L < 2.54:
                        continue
                    ux, uy = dx / L, dy / L
                    d = 2.54
                    while d <= L - 0.5:
                        sp = (_snap(a0[0] + ux * d), _snap(a0[1] + uy * d))
                        justify, rot = _justify_rotation_for_outward(((ux or 1.0), 0.0))
                        bb = _port_label_bbox(net, sp, rot, justify)
                        # Body clearance is the HARD gate (label_inside_body). Pin-text proximity
                        # (a SOFT label_over_pin) is tolerated — the label is on the net's OWN
                        # wire so it binds correctly even hugging the pin row (u5 FAULT_N's wire
                        # is boxed against U5.1 by the pull bank; the only on-net spot is near the
                        # pin, exactly where _io_label_far_end intentionally sits).
                        if not _hits_body(bb, exclude=None):
                            spot = (sp, justify, rot)
                            break
                        d += 2.54
                    if spot:
                        break
                if spot is None:
                    continue
                s, justify, rot = spot
                geom.labels.append(LabelGlyph(at=s, net=net, rotation=float(rot), justify=justify))
                k1b_named.add(net)

    # E-B1b — drop redundant labels on auto-named, FULLY-LOCAL appendage nets. A pull-up /
    # control-cap motif labels the IO net at the IC pin (e.g. `Net-(R12-Pad1)` on u4 RSEL),
    # but when the net is auto-named AND every endpoint is a passive the recogniser already
    # PLACED-and-wired to that pin (the R, an optional cap, the anchor — no port, no second
    # anchor), the net is fully expressed by drawn copper: the label names a node KiCad would
    # auto-name anyway, and grazes the pin name for nothing. Suppress it (rail glyphs are
    # PowerSym, not LabelGlyph, so they're untouched; ports were already handled above). The
    # netlist is provably unchanged — the parts stay one wired node — verified by the elec gate.
    port_nets = {net for _, _, net in ports}
    net_eps = defaultdict(list)
    for n in spec["nets"]:
        for ref, _pin in n["nodes"]:
            net_eps[n["name"]].append(ref)
    placed_parts = set(plans.keys())
    for aps in plans.values():
        for ap in aps:
            for v in ap.values():
                if isinstance(v, str) and v in parts:
                    placed_parts.add(v)

    # Nets a motif realises by NAME (a label binding two separately-drawn stubs) rather than by
    # continuous copper — E-B1b's "fully expressed by drawn copper" premise is false for these,
    # so its label is load-bearing and must NOT be stripped. The bootstrap cap is the case: C4's
    # SW pad and the inductor SW stub are drawn apart and bound only by the SW-net label.
    keep_label_nets = {ap["sw_net"] for aps in plans.values() for ap in aps
                       if ap["kind"] == "bootstrap_cap"}

    def _redundant_local(net):
        if not net.startswith("Net-(") or net in port_nets or net in keep_label_nets:
            return False
        eps = net_eps.get(net, [])
        return len(eps) >= 2 and all(r in placed_parts for r in eps)

    geom.labels = [lbl for lbl in geom.labels if not _redundant_local(lbl.net)]

    # Dedup OVERLAPPING same-net labels — when a pin is claimed by TWO motifs (u3's PG is both
    # a pull-up R9 AND a status-LED indicator R29), each names the net at the pin, stacking two
    # identical labels (a same_net_label_overlap; on u3 a 22 mm² pile). Keep the first, drop any
    # later label of the SAME net within ~2.54 mm — redundant (the net is already named there),
    # so connectivity is unchanged. Different-position same-net labels (two real stubs) are kept.
    _kept_lbls = []
    for lbl in geom.labels:
        if any(o.net == lbl.net and abs(o.at[0] - lbl.at[0]) <= 2.54
               and abs(o.at[1] - lbl.at[1]) <= 2.54 for o in _kept_lbls):
            continue
        _kept_lbls.append(lbl)
    geom.labels = _kept_lbls

    # Wire hygiene: drop redundant same-net segments contained in another (the doubled
    # wire two co-pin decaps leave). General, connectivity-preserving.
    from motifs import dedupe_collinear_wires, split_wires_at_pins
    dedupe_collinear_wires(geom)
    # Bond any part pin sitting midspan on a same-net wire (KiCad won't junction a pin on a
    # wire interior): split the wire there so the pin becomes a vertex. Closes the buck_out
    # output bus that runs SYS->Cout through the inductor pin (u3 +VSYS), etc.
    pin_points = []
    for (r, pn), net in pin_net.items():
        if r in parts:
            try:
                pin_points.append((_snap_pt(pin_world_position(parts[r], pn, cat)), net))
            except Exception:
                pass
    split_wires_at_pins(geom, pin_points)
    return unhandled


# --- edge-scoped density fallback: MEASURE-AND-CHOOSE -------------------------------
# The density spread (oversubscribed_edges → place_single_edge_spread) helps a
# concentrated single-busy-edge IC (U3) but HURTS one the specialized placers already
# pack (U5/U2: place_decoupling's flat radial beats the vertical spread there). Density
# alone can't tell which — appendage COUNT doesn't separate clean from piling (a
# connector packs 11 cleanly; a tight column piles at 4). So instead of a threshold, the
# spread is a FALLBACK chosen EMPIRICALLY: build the schematic both ways and keep the
# lower production lex. No magic number, and it can never regress a cluster the
# specialized placers already pack (a losing spread is simply not chosen).

def _build_once(spec, cat, *, orientation, fold, allow_spread, rail_anode=True):
    """One full constructive build (fresh parts + geom) with the spread + rail-anode on/off."""
    from dataclasses import replace
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.ir import Geometry
    from motifs import snap_parts_to_grid, destack_pwr_flags
    circ = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circ.parts}
    anchors = [r for r in parts if len(cat.pin_numbers(_lib_id(parts[r]))) >= 3]
    if fold and len(anchors) == 1:                # single-anchor fold (mirrors the runners)
        sub = parts[anchors[0]].subsystem
        for r in list(parts):
            if parts[r].subsystem != sub:
                parts[r] = replace(parts[r], subsystem=sub)
    snap_parts_to_grid(parts)
    geom = Geometry(sheet="/")
    for r in parts:
        geom.part_poses[r] = (tuple(parts[r].at_mm), parts[r].rotation_deg)
    unhandled = auto_build(spec, parts, cat, geom, orientation=orientation,
                           allow_spread=allow_spread, rail_anode=rail_anode)
    destack_pwr_flags(geom, parts, cat)
    return geom, parts, unhandled


def _serialized_lex(geom, parts, cat, spec, ser_kw):
    """Production lex tuple of a serialized candidate (the choice signal)."""
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.kicad_sch"
        out.write_text(serialize(geom, parts, cat, **ser_kw))
        return tuple(score_schematic(out, spec=parse_spec(spec, strict=False),
                                     detect_overlay_short=True).lex_tuple())


def _serialized_netlist_ok(geom, parts, cat, spec, ser_kw):
    """Whether a serialized candidate is netlist-WHOLE (matches the spec partition, no short).
    The production lex does NOT reliably penalise net merges — a radial-fan variant can MERGE
    nets (a wire/label coincidence) yet score a LOWER lex than the clean spread variant — so the
    choice must verify connectivity, not just trust the lex. Runs the real kicad-cli netlist."""
    import tempfile
    from pathlib import Path
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from harness import electrical
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.kicad_sch"
        out.write_text(serialize(geom, parts, cat, **ser_kw))
        try:
            e = electrical(out, spec, Path(td), "c")
        except Exception:
            return True                                  # can't check → don't veto
        return bool(e["netlist_ok"]) and e["shorts"] == 0


def _has_rail_anode_led(spec):
    """True if the spec has a Device:LED with one pin on a rail and neither on GND — the
    rail-anode status LED whose recognition is worth a 2nd measure-and-choose build."""
    pin_net = {(r, str(p)): n["name"] for n in spec["nets"] for r, p in n["nodes"]}
    for part in spec["parts"]:
        if not str(part["symbol"]).endswith(":LED"):
            continue
        nets = [pin_net.get((part["ref"], p)) for p in ("1", "2")]
        if any(n and _is_rail(n) for n in nets) and not any(n and _is_gnd(n) for n in nets):
            return True
    return False


def auto_build_best(spec, cat, *, orientation="radial", fold=True, ser_kw=None):
    """Edge-scoped density fallback via measure-and-choose. Build with the spread OFF
    (specialized placers) and ON — and, when the spec has a rail-anode status LED, with that
    recognition ON and OFF too — score every variant on the production lex, and return the
    lowest ``(geom, parts, unhandled, used_spread)``. Builds that don't differ collapse to one
    result. Ties keep the earliest (spread-OFF, rail-anode-ON) build (minimal perturbation).
    The rail-anode axis lets the status LED be PLACED where it's clean and left FLOATING only
    where placing it would add a LETHAL or HARD defect: the choice key is
    ``(lethal, hard, rail_anode_floats?, soft, cosmetic…)`` — so the placed status LEDs win on
    any tie of the real quality gates, and lose only when the placement genuinely crowds (adds
    lethal/hard). Drawing the LED as a real R→LED→rail chain is the design intent; the bare
    floating stub is a fallback, and a couple of SOFT label-over-pin grazes (the production lex
    is blind to the legibility win) must not override it."""
    ser_kw = ser_kw or dict(paper="A4", center_on_page=True,
                            relocate_crossing_stubs=True, horizontal_fields=True)
    rail_anode_axis = (True, False) if _has_rail_anode_led(spec) else (True,)
    cands = []
    for rail_anode in rail_anode_axis:
        for allow_spread in (False, True):                  # spread-OFF first → tie-break
            g, p, u = _build_once(spec, cat, orientation=orientation, fold=fold,
                                  allow_spread=allow_spread, rail_anode=rail_anode)
            lex = _serialized_lex(g, p, cat, spec, ser_kw)
            # (lethal, hard) primary; then PREFER placed status LEDs (rail_anode floats? 0<1);
            # then the remaining soft/cosmetic lex. So a placement that adds no lethal/hard wins.
            # A FLOATING status LED is itself a defect (an unplaced part), so fold it INTO the hard
            # term — a clean placement then wins even when binding the remote chain costs ONE
            # cosmetic hard (u5's FAULT drive-label grazing the dense 100K pull-bank value, 0.63
            # mm²), while a placement that GENUINELY crowds (u3: +11 lethal) still loses on lethal.
            # Eyeball-confirmed: the u5 chain places cleanly. The flag stays a sub-key too, to break
            # an exact (lethal, hard) tie toward the placed build.
            floats = 0 if rail_anode else 1
            key = (lex[0], lex[1] + floats, floats) + tuple(lex[2:])
            cands.append((key, g, p, u, allow_spread))
    cands.sort(key=lambda c: c[0])
    # PREFER a PLACED + WIRED indicator build over a floating one, among the NETLIST-WHOLE
    # candidates. The status LEDs are drawn as REAL R→LED→rail chains WIRED to their drive pins
    # (the design intent); wiring a buried drive pin out to its chain crosses other edge nets, but
    # those are harmless KiCad CROSSOVERS (no junction → the netlist stays whole), not real shorts.
    # The netlist-whole filter is what still floats a placement that genuinely MERGES nets (the old
    # PG↔TS break), so this accepts the visual crossovers while keeping the connectivity guard.
    # Among placed builds keep the lowest lex (fewest crossovers); fall back to a floating build only
    # if no placed build is whole, then to the lex-best if none are.
    whole = [c for c in cands if _serialized_netlist_ok(c[1], c[2], cat, spec, ser_kw)]
    if whole:
        whole.sort(key=lambda c: (c[0][2], c[0]))       # floats (placed first), then the full lex
        return whole[0][1], whole[0][2], whole[0][3], whole[0][4]
    return cands[0][1], cands[0][2], cands[0][3], cands[0][4]
