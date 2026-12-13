"""Toy fixture: RAIL-ANODE status LEDs (rail → LED → R → IC status pin).

Validates the ``rail_anode`` indicator recogniser + ``rail_anode_indicator`` motif in
ISOLATION — the topology u3's BQ status LEDs use (an active-low PG/STAT pin SINKS current
from the rail through an LED whose ANODE is on the rail). u3 itself can't host this cleanly
(its co-floaters collide; see ``design/greenfield/u3_floaters/U3_FLOATERS.md``), so the
capability is proven here on a clean IC instead.

Authored spec, no gold → gated gold-free: the indicator must be RECOGNISED, netlist == spec,
ERC clean, and the geometry lethal/HARD-free.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_rail_anode.py [label]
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
from auto import _build_once, analyze

RENDERS = Path(__file__).resolve().parent / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

CONN = "Connector_Generic:Conn_01x06"   # flat (pins 1..6), the IC stub


def make_spec():
    """A device U1 with two active-low status pins (PG=3, STAT=4), each driving a rail-anode
    LED, + a VCC decap. PG/STAT each: +3V3 → LED(anode→cathode) → R → IC pin (sink to light)."""
    def part(ref, val, sym, at, fp=""):
        return {"ref": ref, "value": val, "symbol": sym, "footprint": fp,
                "subsystem": "statled", "sheet": "main", "at_mm": at}
    return {
        "_comment": "Rail-anode status LEDs: U1's active-low PG/STAT pins each SINK current "
                    "from +3V3 through an LED (anode on the rail) + series R. Proves the "
                    "rail_anode indicator recogniser + motif, isolated from u3's co-floaters.",
        "_lib_symbols": {},
        "parts": [
            part("U1", "DEVICE", CONN, [130.0, 125.0]),
            part("C1", "100nF", "Device:C", [118.0, 129.0], "0402"),
            part("D1", "Green", "Device:LED", [100.0, 145.0], "0603"),
            part("R1", "1k", "Device:R", [105.0, 140.0], "0402"),
            part("D2", "Red", "Device:LED", [100.0, 155.0], "0603"),
            part("R2", "1k", "Device:R", [105.0, 150.0], "0402"),
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["U1", "1"], ["C1", "1"], ["D1", "1"], ["D2", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["C1", "2"]]},
            {"name": "PG", "nodes": [["R1", "2"], ["U1", "3"]]},
            {"name": "STAT", "nodes": [["R2", "2"], ["U1", "4"]]},
            {"name": "EN", "nodes": [["U1", "5"]]},
            {"name": "INT", "nodes": [["U1", "6"]]},
            {"name": "LED1_MID", "nodes": [["D1", "2"], ["R1", "1"]]},
            {"name": "LED2_MID", "nodes": [["D2", "2"], ["R2", "1"]]},
        ],
    }


def run(label):
    spec = make_spec()
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    # FORCE the rail-anode placement (rail_anode=True) — this fixture exists to validate the
    # motif's drawn output, so we don't run the measure-and-choose (which, on a fixture this
    # small with tidy spec positions, would happily leave the LEDs floating instead).
    geom, parts, unhandled = _build_once(spec, cat, orientation="radial", fold=True,
                                         allow_spread=False, rail_anode=True)

    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")

    plans = analyze(spec, parts, cat)[0]
    inds = [a for aps in plans.values() for a in aps
            if a["kind"] == "indicator" and a["variant"] == "rail_anode"]
    lethal = sum(n for k, n in m["defects"].items() if k.startswith("lethal"))
    print(f"\n=== rail_anode toy  -> {label}")
    print(f"  recognised rail_anode indicators: {len(inds)}  (expect 2)")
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
    # self-checking gate: the recogniser + motif must place BOTH LEDs, netlist-whole, lethal-free
    ok = len(inds) == 2 and e["netlist_ok"] and lethal == 0 and not unhandled
    print(f"  VALIDATION: {'PASS' if ok else 'FAIL'}  "
          f"(2 recognised, netlist==spec, 0 lethal, 0 unhandled)")
    if not ok:
        sys.exit(1)
    return m, e, inds


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-rail_anode")
