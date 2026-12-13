"""Toy fixture: SATURATED-EDGE 2D FAN (Slice 3c machinery).

A SYNTHETIC IC (U1, an 8-pin single-column connector) with a deliberately SATURATED left edge:
7 appendages — two co-pin +3V3 decaps, a VBUS decap, three I2C-style pull-ups, and an FB voltage
divider — all hang off the one 8-pin column (pin span ~15 mm, needed ~53 mm → 3.5x oversubscribed,
exactly u3's left-edge shape). The conventional single-staircase would pile, its legs running at
pin-Y straight through inner siblings (the ``leg_through_sibling_body`` cram).

This toy calls ``place_edge_fan`` DIRECTLY (not through ``auto_build`` — the fan is gated OFF for
the corpus so the 4 clusters + 7 synthetics stay byte-identical) and SELF-ASSERTS:
  * the edge is recognised SATURATED (``saturated_edges``),
  * netlist == spec (``harness.electrical`` — the net-merge guard),
  * 0 lethal geometric defects,
  * the appendages fanned UP **and** DOWN (not one centred column),
  * 0 ``leg_through_sibling_body`` (the fan's whole point).

This is where the fan is PROVEN + eyeballed — iterate here, render, look at the PNG.

    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/build_edge_fan.py [label]
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for, _lib_id
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.ir import Geometry
from kicad_mcp.authoring.sch.geometry import pin_outward_unit
from kicad_mcp.rendering import render_schematic
from kicad_mcp.render_dir import category_render_dir

from harness import measure, electrical
from auto import analyze
from canvas import Canvas
from motifs import snap_parts_to_grid, destack_pwr_flags
from edge_fan import saturated_edges, edge_appendage_demand, place_edge_fan
import oracle

SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)
CONN = "Connector_Generic:Conn_01x08"   # 8 left-edge pins at 2.54 pitch — the IC stub
LEFT = (-1.0, 0.0)


def make_spec():
    """U1 (8-pin column) with a saturated LEFT edge: C1/C2 co-pin +3V3 decaps (pin1), C3 a VBUS
    decap (pin7), R1/R2/R3 pull-ups (pins 3/4/5 → SDA/SCL/INT), and an FB divider on pin6
    (Rtop→+5V, Rbot→GND). pin8 = GND. 7 appendages on the one column → oversubscribed."""
    def part(ref, val, sym, at, fp=""):
        return {"ref": ref, "value": val, "symbol": sym, "footprint": fp,
                "subsystem": "fan", "sheet": "main", "at_mm": at}
    return {
        "_comment": "Saturated-edge fan toy: 7 appendages on one 8-pin column, fanned UP and DOWN.",
        "_lib_symbols": {},
        "parts": [
            part("U1", "DEVICE", CONN, [150.0, 130.0]),
            part("C1", "100nF", "Device:C", [120.0, 110.0], "0402"),   # +3V3 decap, pin1 (co-pin)
            part("C2", "1uF",  "Device:C", [120.0, 114.0], "0402"),    # +3V3 decap, pin1 (co-pin)
            part("R1", "4k7",  "Device:R", [120.0, 122.0], "0402"),    # SDA pull-up
            part("R2", "4k7",  "Device:R", [120.0, 126.0], "0402"),    # SCL pull-up
            part("R3", "4k7",  "Device:R", [120.0, 130.0], "0402"),    # INT pull-up
            part("RT", "10k",  "Device:R", [120.0, 134.0], "0402"),    # FB divider top
            part("RB", "10k",  "Device:R", [120.0, 138.0], "0402"),    # FB divider bottom
            part("C3", "10uF", "Device:C", [120.0, 142.0], "0805"),    # VBUS decap, pin7
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["U1", "1"], ["C1", "1"], ["C2", "1"],
                                       ["R1", "1"], ["R2", "1"], ["R3", "1"]]},
            {"name": "GND",  "nodes": [["U1", "8"], ["C1", "2"], ["C2", "2"], ["C3", "2"],
                                       ["RB", "2"]]},
            {"name": "VBUS", "nodes": [["U1", "7"], ["C3", "1"]]},
            {"name": "SDA",  "nodes": [["U1", "3"], ["R1", "2"]]},
            {"name": "SCL",  "nodes": [["U1", "4"], ["R2", "2"]]},
            {"name": "INT",  "nodes": [["U1", "5"], ["R3", "2"]]},
            {"name": "FB",   "nodes": [["U1", "6"], ["RT", "2"], ["RB", "1"]]},
            {"name": "+5V",  "nodes": [["RT", "1"]]},
        ],
    }


def _build(spec, cat):
    """Build U1's cluster with the LEFT edge fanned via place_edge_fan (the rest of the anchor's
    pins get plain rail/gnd markers). Mirrors _build_once's setup but drives the fan directly."""
    circ = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circ.parts}
    snap_parts_to_grid(parts)
    geom = Geometry(sheet="/")
    for r in parts:
        geom.part_poses[r] = (tuple(parts[r].at_mm), parts[r].rotation_deg)

    plan, *_rest = analyze(spec, parts, cat)
    anchor = "U1"
    appendages = list(plan.get(anchor, []))

    sat = saturated_edges(parts, cat, anchor, appendages)
    canvas = Canvas()
    canvas.sync_from_geom(geom, parts, cat)
    seen_pin_net = set()
    report = place_edge_fan(geom, parts, cat, anchor, LEFT, appendages, canvas,
                            seen_pin_net=seen_pin_net, verbose=True)
    destack_pwr_flags(geom, parts, cat)
    return geom, parts, plan, appendages, sat, report


def run(label):
    spec = make_spec()
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    geom, parts, plan, appendages, sat, report = _build(spec, cat)

    out = category_render_dir("schematic", label)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")
    render_schematic(sch, out / "p.png", dpi=150)

    count, needed = edge_appendage_demand(parts, cat, "U1", LEFT, appendages)
    legviol = oracle.check_leg_through_sibling_body(plan, geom, parts, cat)
    lethal = sum(n for k, n in m["defects"].items() if k.startswith("lethal"))

    print(f"\n=== edge_fan toy  -> {label}")
    print(f"  LEFT-edge demand: count={count} needed={needed:.1f}mm  saturated={LEFT in sat}")
    print(f"  fan report: up={report['up']} down={report['down']} placed={report['placed']} "
          f"leg_crosses={report['leg_crosses']}")
    print(f"  AUTO lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  leg_through_sibling_body: {len(legviol)}")
    for v in legviol:
        print(f"        {v['detail']}")
    print(f"  PNG:  {out / 'p.png'}")

    # The fan must place BOTH groups (proof it is a 2D up/down fan, not one centred column).
    fanned_both = report["up"] >= 1 and report["down"] >= 1
    ok = (LEFT in sat and e["netlist_ok"] and lethal == 0
          and report["placed"] == count and fanned_both and len(legviol) == 0)
    print(f"  VALIDATION: {'PASS' if ok else 'FAIL'}  (saturated, netlist==spec, 0 lethal, "
          f"fanned up+down, all placed, 0 leg_through_sibling_body)")
    if not ok:
        sys.exit(1)
    return m, e, report


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-edge_fan")
