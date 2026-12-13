#!/usr/bin/env python
"""Minimal reproductions for the defects found while building the BLE asset tags.
Each block prints PASS/FAIL-style evidence suitable for pasting into an issue.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

OUT = Path(tempfile.mkdtemp(prefix="repro_"))
KCLI = "/home/user/.local/bin/kicad-cli"

# A two-resistor spec; R2 is on the BACK. Nothing exotic, all stock catalog.
# R2/R4 are on the BACK, stacked on the front parts. R1/R2 use a CATALOG
# footprint ("0402"); R3/R4 use a LIBRARY footprint ("Lib:Footprint"). Only the
# library path mis-emits, so both are here to localise the defect.
LIB_FP = "Resistor_SMD:R_0402_1005Metric"
BACK_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10K", "footprint": "0402", "at_mm": [120.0, 100.0],
         "pcb_at_mm": [5.0, 5.0]},
        {"ref": "R2", "value": "10K", "footprint": "0402", "at_mm": [130.0, 100.0],
         "pcb_at_mm": [5.0, 5.0], "layer": "B.Cu"},
        {"ref": "R3", "value": "10K", "footprint": LIB_FP, "at_mm": [140.0, 100.0],
         "pcb_at_mm": [14.0, 5.0]},
        {"ref": "R4", "value": "10K", "footprint": LIB_FP, "at_mm": [150.0, 100.0],
         "pcb_at_mm": [14.0, 5.0], "layer": "B.Cu"},
    ],
    "nets": [
        {"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
        {"name": "N2", "nodes": [["R1", "2"], ["R2", "2"]]},
        {"name": "N3", "nodes": [["R3", "1"], ["R4", "1"]]},
        {"name": "N4", "nodes": [["R3", "2"], ["R4", "2"]]},
    ],
    "board": {"layers": 2, "size_mm": [24.0, 20.0], "origin_mm": [0.0, 0.0]},
}


def repro_1_back_side_pads():
    print("=" * 72)
    print("REPRO 1 — a part with layer='B.Cu' keeps F.* pad layers")
    print("=" * 72)
    from kicad_mcp.server import build_project
    d = OUT / "back"
    d.mkdir(parents=True, exist_ok=True)
    r = build_project(spec=BACK_SPEC, out_dir=str(d), project_name="back")
    pcb = Path(r["files"]["pcb"])
    text = pcb.read_text()
    for blk in re.split(r"\n\t\(footprint ", text)[1:]:
        ref_m = re.search(r'\(property "Reference" "([^"]+)"', blk)
        if not ref_m:
            continue
        ref = ref_m.group(1)
        fp_layer = re.search(r'\(layer "([^"]+)"\)', blk).group(1)
        pad_layers = re.findall(r'\(pad "[^"]*"[^\n]*\n(?:[^\n]*\n)*?\s*\(layers ([^)]*)\)', blk)
        print(f"  {ref}: footprint layer={fp_layer!r}  pad layers={pad_layers}")
    # DRC: R1 and R2 are stacked at the same x/y on OPPOSITE sides -> must be legal
    rpt = d / "drc.json"
    subprocess.run([KCLI, "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rpt), str(pcb)], capture_output=True, text=True, timeout=300)
    dd = json.loads(rpt.read_text())
    vio = dd.get("violations") or []
    shorts = [v for v in vio if v.get("type") == "shorting_items"]
    print(f"\n  DRC: {len(vio)} violations, {len(shorts)} shorting_items")
    for v in shorts[:3]:
        print(f"    {v.get('description')}")
    print("  EXPECTED: 0 shorting_items (the parts are on opposite sides).")
    print(f"  board: {pcb}")


def repro_2_sch_gd():
    print()
    print("=" * 72)
    print("REPRO 2 — engine='sch_gd' raises TypeError")
    print("=" * 72)
    from kicad_mcp.server import build_project
    d = OUT / "schgd"
    d.mkdir(parents=True, exist_ok=True)
    try:
        build_project(spec=BACK_SPEC, out_dir=str(d), project_name="schgd",
                      engine="sch_gd", auto_split=False)
        print("  built OK on the 2-part spec (so it is spec-dependent)")
    except Exception:
        import traceback
        traceback.print_exc()
    # now the real asset-tag spec
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import final_build
    d2 = OUT / "schgd_tag"
    d2.mkdir(parents=True, exist_ok=True)
    try:
        build_project(spec=final_build.spec_for("int"), out_dir=str(d2),
                      project_name="schgd_tag", engine="sch_gd", auto_split=False)
        print("  asset-tag spec built OK under sch_gd")
    except Exception:
        import traceback
        print("  asset-tag spec under sch_gd:")
        traceback.print_exc()


def repro_3_impedance_thickness():
    print()
    print("=" * 72)
    print("REPRO 3 — controlled_impedance back-solve yields an unbuildable stackup,")
    print("          with no warning and no fab-profile check")
    print("=" * 72)
    from kicad_mcp.server import build_project
    from kicad_mcp.openems.server import openems_export_summary
    spec = {
        "parts": [{"ref": "R1", "value": "10K", "footprint": "0402",
                   "at_mm": [120.0, 100.0], "pcb_at_mm": [5.0, 5.0]},
                  {"ref": "R2", "value": "10K", "footprint": "0402",
                   "at_mm": [130.0, 100.0], "pcb_at_mm": [15.0, 5.0]}],
        "nets": [{"name": "RF", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R1", "1"], ["R2", "2"]]}],
        "board": {"layers": 2, "size_mm": [20.0, 20.0], "origin_mm": [0.0, 0.0],
                  "fab_profile": "jlcpcb_2layer",
                  "controlled_impedance": True,
                  "impedance_targets": [{"net": "RF", "z0": 50, "width_mm": 0.4}]},
    }
    d = OUT / "imp"
    d.mkdir(parents=True, exist_ok=True)
    r = build_project(spec=spec, out_dir=str(d), project_name="imp")
    summ = openems_export_summary(r["files"]["pcb"])
    print(f"  requested: 50 ohm at w=0.40 mm on a 2-layer jlcpcb_2layer board")
    print(f"  export summary keys: {sorted(summ.keys())}")
    import re as _re; _t=Path(r['files']['pcb']).read_text(); _th=_re.findall(r'\(thickness ([\d.]+)\)', _t); print(f'  stackup thickness entries: {_th}  total={sum(float(x) for x in _th):.3f} mm')
    print(f"  build warnings: {r.get('warnings')}")
    print("  EXPECTED: a warning or refusal — rigid FR4 minimum is ~0.4 mm")
    print("            (JLCPCB's thinnest 2-layer is 0.4 mm; 0.6 mm is the practical floor)")


def repro_4_legacy_footprint():
    print()
    print("=" * 72)
    print("REPRO 4 — generate_part(LCSC) writes a legacy '(module ...)' .kicad_mod")
    print("          that build_project then refuses to emit")
    print("=" * 72)
    from kicad_mcp.server import generate_part
    d = OUT / "lcsc"
    d.mkdir(parents=True, exist_ok=True)
    r = generate_part("ANNA-B112", manufacturer="u-blox", out_dir=str(d),
                      allow_extract=False, allow_kicad_lib=False)
    mod = Path(r["kicad_mod_path"])
    head = mod.read_text()[:60].replace("\n", " ")
    print(f"  source={r['source']}  file={mod.name}")
    print(f"  first bytes: {head!r}")
    print(f"  starts with '(module' : {mod.read_text().lstrip().startswith('(module')}")
    print(f"  attr line: {[l.strip() for l in mod.read_text().splitlines() if 'attr' in l][:2]}")
    # now show emit refusing it
    import os
    os.environ["KICAD_FOOTPRINT_DIR"] = str(d)
    from kicad_mcp.authoring import library_footprint as LF
    stem = mod.parent.name.replace(".pretty", "")
    fid = f"{stem}:{mod.stem}"
    try:
        LF.register_library_footprint(fid)
        print(f"  register_library_footprint({fid!r}) -> OK (catalog accepts it)")
    except Exception as e:
        print(f"  register failed: {type(e).__name__}: {e}")
    try:
        LF.emit_library_footprint(fid, (0.0, 0.0), 0.0, {}, "R1", "10K")
        print("  emit_library_footprint -> OK")
    except Exception as e:
        print(f"  emit_library_footprint -> {type(e).__name__}: {str(e)[:200]}")
    print("  EXPECTED: generate_part emits current-format footprints (or build_project")
    print("            upgrades them), so a generated part is directly usable.")


if __name__ == "__main__":
    which = sys.argv[1:] or ["1", "2", "3", "4"]
    if "1" in which:
        repro_1_back_side_pads()
    if "2" in which:
        repro_2_sch_gd()
    if "3" in which:
        repro_3_impedance_thickness()
    if "4" in which:
        repro_4_legacy_footprint()
    print(f"\nartifacts under {OUT}")
