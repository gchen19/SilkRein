"""Corpus-growth probe #7: multi-IC rail-handoff power tree, with REAL LM317 regulators.

The chosen direction (multi-IC rail handoff) + the real-parts note: a fixed-LDO cascade
(MCP1700 etc.) can't use a real symbol — those `(extends ...)` and resolve to 0 pins — but
`Regulator_Linear:LM317_SOT-223` is FLAT (pins ADJ/VO/VI), and an LM317 IS the canonical
adjustable regulator set by a feedback resistor divider (the user's "LDO with feedback
resistor"). So this builds two REAL LM317 stages cascaded — U1.VOUT (V1) feeds U2.VIN (the
RAIL HANDOFF) — each with an `lm317_adj_divider` on its ADJ pin + shared/output caps.

No corpus gold (the spec is authored here), so it's gated GOLD-FREE: netlist == spec + ERC +
all geometry detectors.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_powertree.py [label]
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch.geometry import pin_world_position, pin_outward_unit

from harness import measure, electrical
from motifs import (snap_parts_to_grid, lm317_adj_divider, cap_pin_to_gnd,
                    rail_marker, destack_pwr_flags, _snap, _snap_pt)

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

LM317 = "Regulator_Linear:LM317_SOT-223"   # real, flat (pins 1=ADJ, 2=VO, 3=VI)


def make_spec():
    """Two-stage adjustable power tree: VIN → U1 → V1 → U2 → V2, real LM317s."""
    def reg(ref, sub, at):
        return {"ref": ref, "value": "LM317", "symbol": LM317, "footprint": "SOT-223",
                "subsystem": sub, "sheet": "main", "at_mm": at}
    def r(ref, val, at):
        return {"ref": ref, "value": val, "symbol": "Device:R", "footprint": "0402",
                "subsystem": "ptree", "sheet": "main", "at_mm": at}
    def c(ref, val, at):
        return {"ref": ref, "value": val, "symbol": "Device:C", "footprint": "0402",
                "subsystem": "ptree", "sheet": "main", "at_mm": at}
    return {
        "_comment": "Two real LM317 adjustable regulators cascaded (rail handoff V1=U1.VOUT=U2.VIN), "
                    "each with an ADJ feedback divider. Demonstrates the multi-IC rail-handoff "
                    "primitive + real catalog parts + feedback-divider motif on a real ADJ pin.",
        "_lib_symbols": {},
        "parts": [
            reg("U1", "ptree", [110.0, 100.0]), reg("U2", "ptree", [160.0, 100.0]),
            r("R1a", "240", [125.0, 100.0]), r("R2a", "720", [125.0, 110.0]),
            r("R1b", "240", [175.0, 100.0]), r("R2b", "470", [175.0, 110.0]),
            c("Cin", "10uF", [98.0, 104.0]), c("Co1", "10uF", [140.0, 104.0]),
            c("Co2", "10uF", [185.0, 104.0]),
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "3"], ["Cin", "1"]]},
            {"name": "V1", "nodes": [["U1", "2"], ["R1a", "1"], ["Co1", "1"], ["U2", "3"]]},
            {"name": "ADJ1", "nodes": [["U1", "1"], ["R1a", "2"], ["R2a", "1"]]},
            {"name": "V2", "nodes": [["U2", "2"], ["R1b", "1"], ["Co2", "1"]]},
            {"name": "ADJ2", "nodes": [["U2", "1"], ["R1b", "2"], ["R2b", "1"]]},
            {"name": "GND", "nodes": [["R2a", "2"], ["R2b", "2"], ["Cin", "2"],
                                       ["Co1", "2"], ["Co2", "2"]]},
        ],
    }


def assemble(geom, parts, cat):
    p = lambda ref, pin: _snap_pt(pin_world_position(parts[ref], pin, cat))
    # Taps must land on a wire ENDPOINT (KiCad auto-junctions 3+ shared endpoints, NOT a wire
    # interior). So caps tap AT a pin (Cin at VI1, Co2 at VO2) and the inter-stage V1 rail is
    # SPLIT at the Co1 tap; the dividers return their VOUT-rail corner so the rail attaches
    # there (no collinear doubled wire from VO).
    # --- stage 1: U1 (VIN -> V1) ---
    VI1, VO1 = p("U1", "3"), p("U1", "2")
    vin_port = (_snap(VI1[0] - 7.62), VI1[1])
    geom.wires.append(WireSeg(a=VI1, b=vin_port, net="VIN"))
    rail_marker(geom, vin_port, "VIN", (-1.0, 0.0))
    cap_pin_to_gnd(geom, parts, cat, "Cin", VI1, "VIN", "GND")             # Cin hangs off the VI pin
    corner1 = lm317_adj_divider(geom, parts, cat, "R1a", "R2a", "U1", "1", "2", "V1", "ADJ1", "GND")
    # --- rail handoff: U1.VOUT (V1) -> U2.VIN, split at the Co1 tap ---
    VI2, VO2 = p("U2", "3"), p("U2", "2")
    co1 = (_snap((corner1[0] + VI2[0]) / 2), VO1[1])
    geom.wires.append(WireSeg(a=corner1, b=co1, net="V1"))                # divider corner -> tap
    geom.wires.append(WireSeg(a=co1, b=VI2, net="V1"))                    # tap -> U2.VIN
    cap_pin_to_gnd(geom, parts, cat, "Co1", co1, "V1", "GND")
    # --- stage 2: U2 (V1 -> V2) --- the divider wires VO2 -> its corner; Co2 + the V2 port
    # tap the VO2 pin directly (shared endpoint -> junction).
    lm317_adj_divider(geom, parts, cat, "R1b", "R2b", "U2", "1", "2", "V2", "ADJ2", "GND")
    cap_pin_to_gnd(geom, parts, cat, "Co2", VO2, "V2", "GND")
    v2_port = (VO2[0], _snap(VO2[1] - 7.62))                              # V2 output label up
    geom.wires.append(WireSeg(a=VO2, b=v2_port, net="V2"))
    rail_marker(geom, v2_port, "V2", (0.0, -1.0))


def build():
    spec = make_spec()
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circ.parts}
    snap_parts_to_grid(parts)
    geom = Geometry(sheet="/")
    for r in parts:
        geom.part_poses[r] = (tuple(parts[r].at_mm), parts[r].rotation_deg)
    assemble(geom, parts, cat)
    destack_pwr_flags(geom, parts, cat)
    return geom, parts, cat, spec


def run(label):
    geom, parts, cat, spec = build()
    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")
    print(f"\n=== {label}")
    print(f"  CONSTRUCTIVE lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  (real LM317 regulators; authored spec, gated gold-free)")
    print(f"  PNG:  {m['png']}")
    return m, e


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-powertree")
