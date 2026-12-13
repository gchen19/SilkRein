"""Phase 8 end-to-end demo.

Runs the full kicad_mcp pipeline on a non-trivial circuit (a two-stage RC
low-pass filter) so a reviewer can walk through what an agent would do when
asked to "design, verify, and ship this board":

1. Load the JSON spec and ``build_project`` emits ``.kicad_pro`` / ``.kicad_sch``
   / ``.kicad_pcb`` / lock file.
2. Render the schematic to PNG so the layout is reviewable without opening
   KiCad (per the render-and-eyeball convention).
3. Run ``kicad-cli sch erc`` and ``kicad-cli pcb drc`` — expect ERC-clean
   (modulo the VIN isolated-pin-label warning) and DRC-clean with only the
   expected unrouted-net report.
4. Derive layout rules from the annotated netlist and apply them to the
   ``.kicad_pro`` (Phase 12d).
5. Run a SPICE AC sweep via ngspice (Phase 7a) on the emitted schematic with
   a 1 V AC source injected on VIN. Dump magnitude/phase per decade so a
   reviewer can see the filter's response curve.
6. If Freerouting + Java 21 are available, autoroute the PCB (Phase 6b).
7. Export a fab package (Phase 5) — gerbers, drill, P&P, BOMs, PDFs, STEP,
   manifest.

Commits all artifacts alongside this script so the final state is
reproducible without re-running.

Run from the repo root (after ``pip install -e kicad_mcp``)::

    .venv/bin/python examples/phase_8/build_example.py
"""
from __future__ import annotations

import json
import math
import shutil
import sys
from pathlib import Path

from kicad_mcp.analysis import (
    NetGraph, annotate, apply_layout_rules_to_pro, derive_layout_rules,
    render_rules_report,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
from kicad_mcp.cli import KiCadCli
from kicad_mcp.manufacturing import export_fab_package
from kicad_mcp.rendering import render_schematic
from kicad_mcp.schematic import describe_project
from kicad_mcp.simulation import SpiceBackend, simulate


HERE = Path(__file__).parent
SPEC_PATH = HERE / "two_stage_lpf.spec.json"
PROJECT = "two_stage_lpf"


def _heading(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    cli = KiCadCli()
    spec = json.loads(SPEC_PATH.read_text())

    # 1. Build the project from the spec.
    _heading("1. build_project")
    res = build_project(spec, HERE, project_name=PROJECT)
    sch = Path(res["files"]["sch"])
    pcb = Path(res["files"]["pcb"])
    pro = Path(res["files"]["pro"])
    print(f"emitted: {sch.name}, {pcb.name}, {pro.name}")
    print(f"parts placed: {res['part_count']}, nets: {res['net_count']}")

    # 2. Render schematic for visual review.
    _heading("2. render_schematic")
    png = HERE / f"{PROJECT}.png"
    render_res = render_schematic(sch, png)
    print(f"schematic → {png.name} ({render_res['width_px']}×{render_res['height_px']}px)")

    # 3. ERC + DRC.
    _heading("3. verify (ERC + DRC)")
    erc = cli.erc(sch, report_path=HERE / f"{PROJECT}.erc.json")
    erc_errors = _count_erc(erc.report, "error")
    erc_warnings = _count_erc(erc.report, "warning")
    print(f"ERC: rc={erc.returncode}, errors={erc_errors}, warnings={erc_warnings}")
    assert erc_errors == 0, f"ERC errors present: {erc.report}"

    drc = cli.drc(pcb, report_path=HERE / f"{PROJECT}.drc.json",
                  schematic_parity=False)
    drc_violations = drc.report.get("violations", []) or []
    drc_unconnected = drc.report.get("unconnected_items", []) or []
    print(f"DRC: rc={drc.returncode}, violations={len(drc_violations)}, "
          f"unconnected_groups={len(drc_unconnected)}")
    assert not drc_violations, f"DRC violations: {drc_violations}"

    # 4. Derive + apply layout rules (Phase 12d).
    _heading("4. derive layout rules")
    g = NetGraph.from_describe(describe_project(sch))
    annotate(g)
    patch = derive_layout_rules(g)
    rules_md = HERE / f"{PROJECT}.rules.md"
    rules_md.write_text(render_rules_report(patch))
    print(f"layout rules → {rules_md.name}")
    print(f"  classes: {[c.name for c in patch.classes]}")
    print(f"  assignments: {len(patch.assignments)} "
          f"({patch.summary})")
    apply_layout_rules_to_pro(pro, patch)

    # 5. SPICE AC sweep (Phase 7a).
    _heading("5. SPICE AC sweep")
    spice = SpiceBackend()
    spice_diag = spice.available()
    print(f"ngspice: {spice_diag}")
    if spice_diag["available"]:
        # Cascaded RC — each stage has no-load f_c = 1/(2π·10k·100n) = 159 Hz.
        # Loading shifts the -3 dB point; let SPICE tell us where it lands.
        ac = simulate(
            sch,
            {"kind": "ac", "start_hz": 1, "stop_hz": 1e6,
             "points_per_decade": 40},
            sources=[{"ref": "V1", "net_pos": "VIN", "ac_mag_v": 1.0}],
            probes=["VOUT"],
        )
        assert ac["ok"], f"SPICE failed: {ac}"
        freqs = ac["freq_hz"]
        mag = ac["data"]["VOUT"]["magnitude_db"]
        phase = ac["data"]["VOUT"]["phase_deg"]
        idx_3db = min(range(len(mag)),
                      key=lambda i: abs(mag[i] + 3.0103))
        print(f"-3 dB cutoff: {freqs[idx_3db]:.2f} Hz  (phase {phase[idx_3db]:.1f}°)")
        # At 100× cutoff we should see ~-40 dB/decade rolloff (2nd-order).
        idx_far = min(range(len(mag)),
                      key=lambda i: abs(freqs[i] - freqs[idx_3db] * 100))
        drop = mag[idx_3db] - mag[idx_far]
        print(f"drop {freqs[idx_3db]:.0f}→{freqs[idx_far]:.0f} Hz: "
              f"{drop:.1f} dB (expect ≈80 dB for 2-pole rolloff)")
        # Write the AC sweep as CSV for reviewers to plot if they want.
        csv_path = HERE / f"{PROJECT}.ac.csv"
        _write_ac_csv(csv_path, freqs, mag, phase)
        print(f"AC data → {csv_path.name}")
    else:
        print("(skipped — install with `brew install ngspice`)")

    # 6. Autoroute, if Java 21 + Freerouting are available.
    _heading("6. autoroute")
    fr = FreeroutingJarBackend()
    ok, reason = fr.available()
    if ok:
        routed_pcb = HERE / f"{PROJECT}.routed.kicad_pcb"
        # Only two nets actually need routing (STAGE1, VOUT) — Freerouting
        # finishes a board this simple in a second or two.
        ar = autoroute(pcb, backend=fr, out_pcb=routed_pcb,
                       options={"passes": 30}, timeout_s=60)
        drc_before = ar.get("drc_before") or {}
        drc_after = ar.get("drc_after") or {}
        before_unrouted = len(drc_before.get("unconnected_items", []) or [])
        after_unrouted = len(drc_after.get("unconnected_items", []) or [])
        print(f"autoroute: ok={ar.get('ok')}  "
              f"unrouted before/after: {before_unrouted} → {after_unrouted}")
        # Overwrite the project's pcb with the routed copy so the fab step
        # picks up the routed tracks. Preserve the unrouted copy as .routed
        # for reference.
        if routed_pcb.is_file():
            shutil.copy(routed_pcb, pcb)
    else:
        print(f"(skipped — {reason})")

    # 7. Fab package.
    _heading("7. export_fab_package")
    fab_dir = HERE / f"{PROJECT}_fab"
    if fab_dir.exists():
        shutil.rmtree(fab_dir)
    fab = export_fab_package(
        project=pro, out_dir=fab_dir,
        bom_variants=["jlcpcb"], include_3d=False, zip_bundle=True,
    )
    manifest_path = fab_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    by_category = {}
    for entry in manifest["files"]:
        by_category.setdefault(entry["category"], 0)
        by_category[entry["category"]] += 1
    print(f"fab package → {fab_dir.name}/  ({sum(by_category.values())} files)")
    for cat, count in sorted(by_category.items()):
        print(f"  {cat}: {count}")

    _heading("DONE")
    print(f"all artifacts in: {HERE}")
    return 0


def _count_erc(report: dict, severity: str) -> int:
    total = 0
    for sheet in report.get("sheets", []):
        for v in sheet.get("violations", []):
            if v.get("severity") == severity:
                total += 1
    return total


def _write_ac_csv(path: Path, freqs, mag_db, phase_deg) -> None:
    lines = ["freq_hz,magnitude_db,phase_deg"]
    for f, m, p in zip(freqs, mag_db, phase_deg):
        lines.append(f"{f:.6g},{m:.6g},{p:.6g}")
    path.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    sys.exit(main())
