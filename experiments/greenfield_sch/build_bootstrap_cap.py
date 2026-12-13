"""Toy fixture: BOOTSTRAP (BTST/BOOT) cap — a Device:C from a buck IC's BTST pin to the switch
node. Validates the ``bootstrap_cap`` recogniser + motif in ISOLATION — the topology u3's C4
uses (BQ25622 BTST ↔ the SW/inductor node), on a CLEAN board where the BTST pin has open space
(u3's BTST is buried in a dense pin stack, so C4 is validated here instead).

Neither leg is a rail or GND, so the decap classifier rejects it ("no GND pin / no anchor on the
other net") and floats it. The recogniser claims it off the free lane; the motif draws it off the
BTST pin (fanning AWAY from the adjacent pins) with the SW pad net-labelled — binding by NAME to
the inductor SW stub the buck draw labels (a label E-B1b must preserve, not strip as redundant).

Reuses the project-local BQ25622RYKR symbol (the only BTST-pinned part in reach); authored spec,
no gold → gated gold-free: bootstrap RECOGNISED, netlist == spec, ERC-grade clean, lethal-free.

    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/build_bootstrap_cap.py [label]
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.serialize import serialize

from harness import measure, electrical
from auto import auto_build_best, analyze

RENDERS = HERE / "renders"
SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)
BQ = "BQ25622RYKR:BQ25622RYKR"


def _preloaded():
    p = HERE / "_validate_solar_clusters_2026-06-20.py"
    spec = importlib.util.spec_from_file_location("_validate_solar_clusters_2026_06_20", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod._preloaded_for([BQ])


def make_spec():
    """A minimal buck around U1 (BQ25622): C4 BTST→SW bootstrap, L1 the SW→SYS inductor
    (cut-SW: SW is external, no IC SW pin), output + input decaps. Mirrors u3's C4/L1 exactly,
    but on a board with nothing crowding the BTST pin."""
    def part(ref, val, sym, at, fp=""):
        return {"ref": ref, "value": val, "symbol": sym, "footprint": fp,
                "subsystem": "buck", "sheet": "main", "at_mm": at}
    return {
        "_comment": "Bootstrap cap toy: C4 from U1.BTST to the SW node (Net_SW = C4 + L1, no IC "
                    "SW pin), L1 to SYS. Proves the bootstrap_cap recogniser + motif on a clean "
                    "board, isolated from u3's saturated pin stack.",
        "_lib_symbols": _preloaded(),
        "parts": [
            part("U1", "BQ25622", BQ, [130.0, 120.0]),
            part("C4", "47nF", "Device:C", [108.0, 100.0], "0402"),
            part("L1", "1uH", "Device:L", [108.0, 135.0], "0805"),
            part("C7", "10uF", "Device:C", [118.0, 140.0], "0805"),
            part("C5", "10uF", "Device:C", [150.0, 110.0], "0805"),
            part("FB1", "PWR", "power:PWR_FLAG", [100.0, 145.0]),
            part("FB2", "PWR", "power:PWR_FLAG", [100.0, 150.0]),
        ],
        "nets": [
            {"name": "Net-(C4-Pad2)", "nodes": [["C4", "2"], ["U1", "1"]]},   # BTST
            {"name": "Net-(C4-Pad1)", "nodes": [["C4", "1"], ["L1", "1"]]},   # SW node (cut-SW)
            {"name": "+VSYS", "nodes": [["L1", "2"], ["C7", "1"], ["U1", "9"], ["FB1", "1"]]},
            {"name": "VBUS", "nodes": [["U1", "18"], ["C5", "1"]]},
            {"name": "GND", "nodes": [["U1", "15"], ["C7", "2"], ["C5", "2"], ["FB2", "1"]]},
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
    boots = [a for aps in plans.values() for a in aps if a["kind"] == "bootstrap_cap"]
    lethal = sum(n for k, n in m["defects"].items() if k.startswith("lethal"))
    print(f"\n=== bootstrap_cap toy  -> {label}")
    print(f"  recognised bootstrap_cap motifs: {len(boots)}  (expect 1: C4)")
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
    ok = len(boots) == 1 and e["netlist_ok"] and lethal == 0
    print(f"  VALIDATION: {'PASS' if ok else 'FAIL'}  (1 recognised, netlist==spec, 0 lethal)")
    if not ok:
        sys.exit(1)
    return m, e, boots


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-bootstrap_cap")
