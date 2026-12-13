"""Toy fixture: CUT-SW buck OUTPUT-CAP FAN — a ``Device:L`` from a charger IC's output (SYS)
rail to an external switch node (no IC SW pin), with the rail's output decaps fanned in a clean
band BELOW the IC. Validates the cut-SW ``buck_out`` recogniser + the region-reservation band
fan in ISOLATION — the topology u3's L1/C7/C8 use (BQ25622 SYS↔L↔external SW), on a CLEAN board.

The break this guards: left to the generic decap spread the +VSYS output caps land at the SW-node
row and the output bus runs C7→C8 THROUGH the inductor SW pin (the u3 +VSYS ratsnest). The
recogniser records them in the buck plan; the draw fans them via ``canvas.free_band`` into a
reserved band below the IC, tied to the rail by name (one rail glyph + an outboard rail marker at
the SYS pin). See ``design/greenfield/region_reservation/``.

Reuses the project-local BQ25622RYKR symbol; authored spec, no gold → gated gold-free: the cut-SW
buck RECOGNISED with a non-empty output fan, netlist == spec, ERC-grade clean, lethal-free.

    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/build_buck_cutsw.py [label]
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
    """A minimal cut-SW buck around U1 (BQ25622): L1 bridges SYS (the +VSYS output rail pin) to
    an EXTERNAL switch node (Net_SW = L1 + C4, no IC SW pin = cut-SW), with TWO output decaps
    (C7/C8) on +VSYS and an input decap on VBUS. Mirrors u3's L1/C7/C8, on a board with nothing
    crowding the SYS pin — so the output fan is validated in isolation."""
    def part(ref, val, sym, at, fp=""):
        return {"ref": ref, "value": val, "symbol": sym, "footprint": fp,
                "subsystem": "buck", "sheet": "main", "at_mm": at}
    return {
        "_comment": "Cut-SW buck output-cap fan toy: L1 from U1.SYS(+VSYS) to the external SW "
                    "node; C7/C8 the +VSYS output decaps the buck draw fans in a band below U1.",
        "_lib_symbols": _preloaded(),
        "parts": [
            part("U1", "BQ25622", BQ, [130.0, 120.0]),
            part("C4", "47nF", "Device:C", [108.0, 100.0], "0402"),       # BTST bootstrap
            part("L1", "1uH", "Device:L", [108.0, 135.0], "0805"),
            part("C7", "10uF", "Device:C", [118.0, 140.0], "0805"),       # +VSYS output decap
            part("C8", "10uF", "Device:C", [128.0, 140.0], "0805"),       # +VSYS output decap
            part("C5", "10uF", "Device:C", [150.0, 110.0], "0805"),       # VBUS input decap
            part("FB1", "PWR", "power:PWR_FLAG", [100.0, 145.0]),
            part("FB2", "PWR", "power:PWR_FLAG", [100.0, 150.0]),
        ],
        "nets": [
            {"name": "Net-(C4-Pad2)", "nodes": [["C4", "2"], ["U1", "1"]]},   # BTST
            {"name": "Net-(C4-Pad1)", "nodes": [["C4", "1"], ["L1", "1"]]},   # SW node (cut-SW)
            {"name": "+VSYS", "nodes": [["L1", "2"], ["C7", "1"], ["C8", "1"], ["U1", "9"],
                                        ["FB1", "1"]]},
            {"name": "VBUS", "nodes": [["U1", "18"], ["C5", "1"]]},
            {"name": "GND", "nodes": [["U1", "15"], ["C7", "2"], ["C8", "2"], ["C5", "2"],
                                      ["FB2", "1"]]},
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
    bucks = [a for aps in plans.values() for a in aps if a["kind"] == "buck_out"]
    cut_sw = [a for a in bucks if not a.get("bridge")]
    out_caps = [r for a in cut_sw for r in (a.get("out_caps") or [])]
    lethal = sum(n for k, n in m["defects"].items() if k.startswith("lethal"))
    print(f"\n=== cut-SW buck output-fan toy  -> {label}")
    print(f"  recognised cut-SW buck_out motifs: {len(cut_sw)}  (expect 1: L1)")
    print(f"  output decaps in the fan: {out_caps}  (expect C7, C8)")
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
    ok = len(cut_sw) == 1 and len(out_caps) == 2 and e["netlist_ok"] and lethal == 0
    print(f"  VALIDATION: {'PASS' if ok else 'FAIL'}  (1 cut-SW buck, 2 fanned out-caps, "
          f"netlist==spec, 0 lethal)")
    if not ok:
        sys.exit(1)
    return m, e, cut_sw


if __name__ == "__main__":
    lbl = sys.argv[1] if len(sys.argv) > 1 else datetime.now().strftime("%Y%m%d-%H%M%S")
    run(f"{lbl}-buck_cutsw")
