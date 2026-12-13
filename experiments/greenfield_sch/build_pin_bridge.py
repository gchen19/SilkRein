"""Toy fixture: CROSS-PIN BRIDGE passive (a 2-pin R or C bridging two of an IC's OWN same-side
signal pins). Validates the ``pin_bridge`` recogniser + motif in ISOLATION — the topology u5's
R6 uses (a 100K 1% program resistor across the TPS25810's REF / REF_RTN pins).

Neither leg is a rail or GND, so the part is NOT a pull-up or a decap; each net is private to
{part pad, one IC pin}, so the bridge wires alone realise both nets (no label needed). The
recogniser must claim the passive off the free lane and draw it bridging its pin pair.

ONE bridge per pin region is the realised corpus case (u5 has a single R6 bridge); the bridge
sits at the package END (pins 7,8 here, as REF/REF_RTN sit at U5's edge) where the tangential
draw has open space — interleaving several bridges among ports is out of scope.

Authored spec, no gold → gated gold-free: the bridge RECOGNISED, netlist == spec, ERC clean,
geometry lethal-free, nothing left unhandled.

    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/build_pin_bridge.py [label]
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.serialize import serialize

from harness import measure, electrical
from auto import auto_build_best, analyze

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

IC = "Connector_Generic:Conn_01x08"   # flat (pins 1..8), the IC stub (one edge)


def make_spec():
    """U1 with a +3V3 decap, four exit ports, and ONE cross-pin bridge: R1 trims the
    REF/REF_RTN pair at the package end (pins 7,8)."""
    def part(ref, val, sym, at, fp=""):
        return {"ref": ref, "value": val, "symbol": sym, "footprint": fp,
                "subsystem": "bridge", "sheet": "main", "at_mm": at}
    return {
        "_comment": "Cross-pin bridge: R1 trims REF↔REF_RTN — a single 2-pin passive across two "
                    "of U1's own signal pins (neither rail nor GND). Proves the pin_bridge "
                    "recogniser + motif, isolated from the saturated u5 cluster.",
        "_lib_symbols": {},
        "parts": [
            part("U1", "DEVICE", IC, [130.0, 125.0]),
            part("C2", "100nF", "Device:C", [118.0, 121.0], "0402"),
            part("R1", "100K", "Device:R", [108.0, 150.0], "0402"),
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["U1", "1"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["C2", "2"]]},
            {"name": "AUX1", "nodes": [["U1", "3"]]},
            {"name": "AUX2", "nodes": [["U1", "4"]]},
            {"name": "AUX3", "nodes": [["U1", "5"]]},
            {"name": "AUX4", "nodes": [["U1", "6"]]},
            {"name": "Net-(R1-Pad1)", "nodes": [["R1", "1"], ["U1", "8"]]},   # REF_RTN
            {"name": "Net-(R1-Pad2)", "nodes": [["R1", "2"], ["U1", "7"]]},   # REF
        ],
    }


def run(label):
    spec = make_spec()
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    geom, parts, unhandled, _used = auto_build_best(spec, cat)

    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")

    plans = analyze(spec, parts, cat)[0]
    bridges = [a for aps in plans.values() for a in aps if a["kind"] == "pin_bridge"]
    lethal = sum(n for k, n in m["defects"].items() if k.startswith("lethal"))
    print(f"\n=== pin_bridge toy  -> {label}")
    print(f"  recognised pin_bridge motifs: {len(bridges)}  (expect 1: R1)")
    print(f"  AUTO lex={m['lex']}  n_defects={m['n_defects']}")
    for k, n in sorted(m["defects"].items()):
        mark = " <<<" if k.split(":")[0] in ("lethal", "hard") else ""
        print(f"        {k} x{n}{mark}")
    print(f"  ELEC ok={e['ok']}  shorts={e['shorts']} unconnected={e['unconnected']} "
          f"offgrid={e['offgrid']} netlist_ok={e['netlist_ok']}")
    if not e["netlist_ok"]:
        print(f"        netlist_diff={e['netlist_diff']}")
    print(f"  UNHANDLED by recogniser: {unhandled or 'none'}")
    print(f"  PNG:  {m['png']}")
    ok = len(bridges) == 1 and e["netlist_ok"] and lethal == 0 and not unhandled
    print(f"  VALIDATION: {'PASS' if ok else 'FAIL'}  "
          f"(1 recognised, netlist==spec, 0 lethal, 0 unhandled)")
    if not ok:
        sys.exit(1)
    return m, e, bridges


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-pin_bridge")
