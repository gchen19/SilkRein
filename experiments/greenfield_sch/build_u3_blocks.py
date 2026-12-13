"""u3 (BQ25622 charger) built through the MotifBlock fanout system — the payoff test: does the
two-phase block model handle the REAL cluster that the old edge_fan tangled on?

Maps u3's ``analyze`` plan onto ``fanout_place`` items for the block-supported motifs (decap,
pull, fb_divider, indicator) and reuses the existing motifs for the buck output stage + bootstrap
cap (no block synth for those yet). Renders + measures so we can compare against the edge_fan u3.

    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/build_u3_blocks.py [label]
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for, _lib_id
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.ir import Geometry

from harness import measure, electrical
from auto import analyze
from motifs import (bootstrap_cap, buck_output_stage, gnd_pin_glyph, connector_2pin, _snap_pt,
                    pin_bridge, decap_vertical, rail_marker, _glyph_rotation_along)
from auto import _control_cap_gap
from motif_blocks import _is_local_autonet
from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit
from kicad_mcp.authoring.sch_gd.ir import WireSeg, LabelGlyph
from motif_blocks import fanout_place

RENDERS = HERE / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True, horizontal_fields=True)
IC = "U3"


def _load_u3():
    p = HERE / "_validate_solar_clusters_2026-06-20.py"
    sm = importlib.util.spec_from_file_location("_v", p)
    mod = importlib.util.module_from_spec(sm)
    sm.loader.exec_module(mod)
    return mod.build_subspec("cluster_u3", reconcile=True)[0]


def _ic_pin_on(spec, net, ic=IC):
    """The IC pin carrying ``net`` (for deriving a divider's top tap)."""
    for n in spec["nets"]:
        if n["name"] == net:
            for r, pin in n["nodes"]:
                if r == ic:
                    return str(pin)
    return None


def _items(plan, spec):
    """Map the analyze appendages the block library supports -> fanout_place items."""
    items, deferred = [], []
    for a in plan:
        k = a["kind"]
        if k == "decap":
            items.append({"pin": a["pin"], "kind": "decap", "ref": a["ref"],
                          "power_net": a["net"], "gnd_net": "GND",
                          "port_pad": a.get("rail_r_pin", "1")})
        elif k == "pullup":
            rp = str(a.get("rail_r_pin", "1"))
            items.append({"pin": a["pin"], "kind": "pull", "ref": a["ref"],
                          "rail_net": a["rail"], "sig_net": a["io"],
                          "sig_pad": "2" if rp == "1" else "1"})
        elif k == "fb_divider":
            items.append({"pin": a["pin"], "kind": "fb_divider", "rtop": a["rtop"],
                          "rbot": a["rbot"], "top_net": a["top_net"], "mid_net": a["mid"],
                          "gnd_net": a.get("gnd", "GND"),
                          "top_pin": _ic_pin_on(spec, a["top_net"])})
        elif k == "indicator":
            items.append({"pin": a["pin"], "kind": "indicator", "led_ref": a["led"],
                          "r_ref": a["r"], "ic_net": a["drive_net"], "mid_net": a["mid"],
                          "far_net": a["rail"], "rail_anode": a.get("variant") == "rail_anode",
                          "r_port_pad": str(a.get("r_drive_pin", "2")),
                          "r_mid_pad": "1" if str(a.get("r_drive_pin", "2")) == "2" else "2",
                          "led_far_pad": str(a.get("led_rail_pin", "2")),
                          "led_mid_pad": "1" if str(a.get("led_rail_pin", "2")) == "2" else "2"})
        else:
            deferred.append(a)            # buck_out / bootstrap_cap / gnd — drawn by old motifs
    return items, deferred


def _net_tap_node(geom, net):
    """The OUTBOARD (smallest-x) endpoint of a HORIZONTAL segment on ``net`` — the divider tap,
    the leftmost on-net point clear of the IC body. The connector's signal leg lands here as a
    3-way T (auto-junction). None if the net has no horizontal wire (nothing to attach to)."""
    cand = [min(w.a, w.b, key=lambda p: p[0]) for w in geom.wires
            if w.net == net and abs(w.a[1] - w.b[1]) < 0.05]
    return _snap_pt(min(cand, key=lambda p: p[0])) if cand else None


def _place_loose_connectors(geom, parts, cat, spec):
    """Wire any 2-pin connector the motif passes never touched (e.g. J7, a DNP dev header on the
    divider tap). PRE-EXISTING gap: the connector is a net member but no recogniser owns it, so
    its pads never get placed/wired. Find its two nets from the spec, pick the signal net (the
    non-GND one), drop the connector in an OPEN LANE below the IC's left edge, and attach its
    signal pad to that net's existing wire via ``connector_2pin``."""
    # map ref -> {pad: net}
    pad_net = {}
    for n in spec["nets"]:
        for r, pin in n["nodes"]:
            pad_net.setdefault(r, {})[str(pin)] = n["name"]
    placed = set(geom.part_poses)
    for ref, p in parts.items():
        if ref in placed or not str(p.symbol).startswith("Connector"):
            continue
        nets = pad_net.get(ref, {})
        if len(nets) != 2:
            continue
        gnd_pad = next((pad for pad, net in nets.items() if net == "GND"), None)
        sig_pad = next((pad for pad in nets if pad != gnd_pad), None)
        if gnd_pad is None or sig_pad is None:
            continue
        sig_net = nets[sig_pad]
        # Attach to the signal net's OUTBOARD tap (the divider tap, leftmost on-net point) with a
        # real WIRE — a by-name label does NOT bond here, because the netlister names the divider
        # tap after a non-J7 member, so the spec's auto net name mismatches; only a geometric
        # junction onto the existing wire merges the partitions.
        node = _net_tap_node(geom, sig_net)
        if node is None:
            # No on-net wire to tap — the signal net is a 1-node net, just this connector (e.g.
            # U2's +BATT battery header: +BATT = {J3.1} only). Drop it in the open lane below-left
            # of the placed geometry and bind the signal pad BY NAME — the net IS a real rail name,
            # so a label realises the 1-node net (unlike J7, whose tap net is mis-named).
            xs = [pose[0][0] for pose in geom.part_poses.values()]
            ys = [pose[0][1] for pose in geom.part_poses.values()]
            cx = _snap_pt((min(xs) - 7.62, max(ys) + 10.16))
            connector_2pin(geom, parts, cat, ref, cx, sig_net, "GND", None,
                           sig_pad=sig_pad, gnd_pad=gnd_pad)
            continue
        # The tap is hemmed below by the pull legs: +BATT runs horizontally up to ~6 mm left of the
        # tap, QON starts AT the tap's x — every short corridor down onto the tap crosses one of
        # them. So sit the connector OUT in the open lane to the far LEFT of the pull cluster (clear
        # of R11/R1), and route its signal pad UP a clear column (well left of +BATT's left end),
        # then RIGHT along the tap's own row onto the tap — a path that stays above the pull legs
        # and clear of every body. Empirically this far-left lane holds the AUTO lex at the
        # netlist-broken baseline's lethal/hard/soft (only +3 cosmetic graze on the R11/C6 text),
        # whereas any compact spot in the cluster adds hard overlaps. pin local x is -5.08, so
        # center.x = (tap.x - 21.59) + 5.08; center.y one body-half below the tap row.
        cx = _snap_pt((node[0] - 21.59 + 5.08, node[1] + 6.35))
        connector_2pin(geom, parts, cat, ref, cx, sig_net, "GND", node,
                       sig_pad=sig_pad, gnd_pad=gnd_pad)


def _bound_positions(geom):
    """World points already terminated by a wire endpoint, power glyph, or label — a node here is
    already wired into some partition, so we don't re-bind it (avoids regressing whole nets)."""
    pts = set()
    for w in geom.wires:
        pts.add(_snap_pt(tuple(w.a))); pts.add(_snap_pt(tuple(w.b)))
    for ps in geom.power_symbols:
        pts.add(_snap_pt(tuple(ps.at)))
    for lb in geom.labels:
        pts.add(_snap_pt(tuple(lb.at)))
    return pts


def bind_rail_remnants(geom, parts, cat, ic_ref, spec):
    """Bind named-rail nodes the motifs left DANGLING so the net merges by name: a bare IC rail pin
    that no decap anchored (U5.6 on +5V, U5.15 on VBUS) gets a rail glyph/label; a 1-pad TestPoint
    on a named rail (U4 TP6 / U5 TP2) is placed in an open lane with a by-name label. Only UNBOUND
    nodes are touched (a node already wired into a partition is skipped), so whole nets are unchanged.
    The rail's other members already carry the name (decap markers), so naming the remnant merges it."""
    ic = parts[ic_ref]
    placed = set(geom.part_poses)
    for n in spec["nets"]:
        net = n["name"]
        if _is_local_autonet(net):
            continue
        if not any(r == ic_ref for r, _ in n["nodes"]):
            continue                                  # only rails that actually touch this IC
        is_gnd = net == "GND"
        bound = _bound_positions(geom)
        for r, pin in n["nodes"]:
            if r == ic_ref:                           # bare IC rail pin -> outward rail glyph
                if is_gnd:
                    continue                          # bare IC GND pins handled by gnd_pin_glyph
                T = _snap_pt(pin_world_position(ic, str(pin), cat))
                if T in bound:
                    continue
                o = pin_outward_unit(ic, str(pin), cat)
                stub = _snap_pt((T[0] + o[0] * 2.54, T[1] + o[1] * 2.54))
                geom.wires.append(WireSeg(a=T, b=stub, net=net))
                rail_marker(geom, stub, net, o)
            elif r in parts and r not in placed:      # unplaced 1-pad test point on this rail/GND
                p = parts[r]
                nums = [str(x) for x in cat.pin_numbers(_lib_id(p))]
                if len(nums) != 1:
                    continue
                xs = [pose[0][0] for pose in geom.part_poses.values()]
                ys = [pose[0][1] for pose in geom.part_poses.values()]
                from dataclasses import replace
                center = _snap_pt((max(xs) + 7.62, max(ys) + 5.08 + len(placed) % 3 * 5.08))
                parts[r] = replace(p, at_mm=center, rotation_deg=0.0)
                geom.part_poses[r] = (center, 0.0)
                pad = _snap_pt(pin_world_position(parts[r], nums[0], cat))
                odir = (0.0, 1.0) if is_gnd else (0.0, -1.0)   # GND glyph DOWN, rail marker UP
                stub = _snap_pt((pad[0] + odir[0] * 2.54, pad[1] + odir[1] * 2.54))
                geom.wires.append(WireSeg(a=pad, b=stub, net=net))
                rail_marker(geom, stub, net, odir)
                placed.add(r)


def place_deferred(geom, parts, cat, ic_ref, deferred):
    """Draw the appendage kinds the block system doesn't synth, via the existing motifs. Shared by
    the u3 build + the corpus eval. Covers: buck output stage, bootstrap cap, bare GND-pin glyph,
    pin_bridge (a passive across two same-side pins — U5 R6), and control_cap (a cap→GND off a
    sense/control pin, NO rail glyph — U4 C23 on EN)."""
    for a in deferred:
        k = a["kind"]
        if k == "buck_out":
            buck_output_stage(geom, parts, cat, ic_ref, a, canvas=None)
        elif k == "bootstrap_cap":
            bootstrap_cap(geom, parts, cat, a["ref"], ic_ref, a["pin"], a["btst_net"], a["sw_net"],
                          a["btst_pad"], a["sw_pad"], sw_ic_pin=a.get("sw_ic_pin"))
        elif k == "gnd":
            gnd_pin_glyph(geom, parts, cat, ic_ref, a["pin"], a["net"])
        elif k == "pin_bridge":
            pin_bridge(geom, parts, cat, a["ref"], ic_ref, a["pin_a"], a["pin_b"],
                       a["net_a"], a["net_b"], a["pad_a"], a["pad_b"])
        elif k == "control_cap":
            gap = _control_cap_gap(parts, cat, ic_ref, a["ref"], a["pin"])
            decap_vertical(geom, parts, cat, a["ref"], ic_ref, a["pin"], a["net"], "GND",
                           gap=gap, rail_marker_on=False)


def run(label):
    spec = _load_u3()
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circ.parts}
    geom = Geometry(sheet="/")
    geom.part_poses[IC] = (tuple(parts[IC].at_mm), parts[IC].rotation_deg)

    plan = analyze(spec, parts, cat)[0][IC]
    items, deferred = _items(plan, spec)
    blocks = fanout_place(geom, parts, cat, IC, items)

    place_deferred(geom, parts, cat, IC, deferred)
    _place_loose_connectors(geom, parts, cat, spec)
    bind_rail_remnants(geom, parts, cat, IC, spec)

    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")
    gnd_down = all(g.outward == (0.0, 1.0) for b in blocks for g in (b.gnd_glyphs or []))
    lethal = sum(n for k, n in m["defects"].items() if k.startswith("lethal"))
    print(f"\n=== u3 via MotifBlock fanout -> {label}")
    print(f"  block items: {len(items)}  deferred(old motifs): {[a['kind'] for a in deferred]}")
    print(f"  AUTO lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']} shorts={e['shorts']} unconnected={e['unconnected']} "
          f"netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff(truncated)={str(e['netlist_diff'])[:400]}")
    print(f"  block GND glyphs all DOWN: {gnd_down}")
    print(f"  PNG:  {m['png']}")
    return m, e


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-u3_blocks")
