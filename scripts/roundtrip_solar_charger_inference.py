"""End-to-end round-trip: solar_charger source → strip subsystems →
infer → re-emit → ERC.

Closes the validation loop the 4c-text-3 model-selection report
flagged as the next step. The inference module scored 100% on the
115-part corpus when fed in directly; this script verifies that the
inferred output actually flows through the rest of the toolchain
(emit + KiCad ERC) cleanly.

Steps:
  1. Extract spec from each of solar_chargers two source sheets.
  2. Merge into one CircuitSpec, drop sheet/subsystem hints.
  3. Run infer_and_partition_subsystems_to_sheets.
  4. Emit via build_project to a fresh output dir.
  5. Run kicad-cli sch erc on the emitted root sheet.
  6. Render the emitted sheets to PNG.
  7. Compare inferred subsystem assignments against the original
     author intent (per the corpus).

Writes a structured report to renders/phase_4c_text_3/round_trip_report.md.
"""
from __future__ import annotations

import itertools
import json
import shutil
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.authoring import (
    CircuitSpec, NetSpec, PartSpec,
    build_multi_sheet_project,
    infer_and_partition_subsystems_to_sheets,
)
from kicad_mcp.authoring.project_writer import build_pro
from kicad_mcp.authoring.sch_extractor import (
    extract_parts, extract_nets, _parse_lib_symbol_pins,
    _extract_lib_symbol_blocks,
)
from kicad_mcp.cli import KiCadCli
from kicad_mcp.rendering import render_schematic
from kicad_mcp.render_dir import render_dir


REPO = Path(__file__).resolve().parents[1]
SHEETS = {
    "mcu_touch_display": REPO / "solar_charger" / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd": REPO / "solar_charger" / "charger_and_usb_pd.kicad_sch",
}
OUT_DIR = render_dir("phase_4c_text_3", "round_trip_solar_charger")
REPORT_PATH = OUT_DIR / "round_trip_report.md"


def extract_combined_spec() -> tuple[CircuitSpec, dict[str, str], dict[str, str]]:
    """Pull both sheets, merge into a single un-hinted CircuitSpec.

    Returns:
        circuit: parts have ``subsystem=None`` and ``sheet=None`` so
                 inference has to do the actual work.
        truth: ref → original-sheet name (the human-author partition).
        lib_symbols: lib_id → S-expr block, merged across both sheets,
                     for build_project's extra_lib_symbols path.
    """
    parts: list[PartSpec] = []
    nets: list[NetSpec] = []
    truth: dict[str, str] = {}
    lib_symbols: dict[str, str] = {}

    for sheet_name, sheet_path in SHEETS.items():
        tree = sexpr.load(sheet_path)
        lib_block = sexpr.first(tree, "lib_symbols")
        lib_pins = _parse_lib_symbol_pins(lib_block) if lib_block is not None else {}
        raw_parts = extract_parts(tree)
        sheet_nets = extract_nets(tree, raw_parts, lib_pins)
        sheet_libs = _extract_lib_symbol_blocks(sheet_path.read_text())

        for p in raw_parts:
            parts.append(PartSpec(
                ref=p["ref"],
                value=p["value"],
                footprint=p["footprint"],
                symbol=p.get("lib_id"),
                at_mm=tuple(p["at_mm"]),
                rotation_deg=p["rotation_deg"],
                subsystem=None,  # CRITICAL: clear hints
                sheet=None,      # CRITICAL: clear hints
            ))
            truth[p["ref"]] = sheet_name

        for n in sheet_nets:
            # Net names are unique within a sheet; we may have collisions
            # across sheets. For cross-sheet nets that share names (e.g.
            # GND), merge the node lists.
            existing = next((nn for nn in nets if nn.name == n["name"]), None)
            if existing is not None:
                # Merge nodes (dedupe)
                merged = sorted(set(existing.nodes) | set(tuple(node) for node in n["nodes"]))
                existing.nodes[:] = merged
            else:
                nets.append(NetSpec(
                    name=n["name"],
                    nodes=[tuple(node) for node in n["nodes"]],
                ))

        for lib_id, block in sheet_libs.items():
            lib_symbols.setdefault(lib_id, block)

    return CircuitSpec(parts=parts, nets=nets), truth, lib_symbols


def best_acc(predicted: dict[str, str], truth: dict[str, str]) -> tuple[float, dict[str, str]]:
    pred_labels = sorted(set(predicted.values()))
    true_labels = sorted(set(truth.values()))
    best, best_map = 0.0, {}
    for perm in itertools.permutations(true_labels):
        m = dict(zip(pred_labels, perm))
        correct = sum(1 for r, p in predicted.items() if m.get(p) == truth.get(r))
        acc = correct / len(predicted)
        if acc > best:
            best, best_map = acc, m
    return best, best_map


def main() -> dict:
    if OUT_DIR.exists():
        # Clean previous run so build_project starts fresh.
        for child in OUT_DIR.iterdir():
            if child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    print(f"[1/6] Extracting solar_charger spec from both source sheets...")
    circuit, truth, lib_symbols = extract_combined_spec()
    print(f"      parts={len(circuit.parts)}  nets={len(circuit.nets)}  "
          f"lib_symbols={len(lib_symbols)}")

    print(f"\n[2/6] Inference + partition (n_subsystems=2)...")
    partitioned, inference = infer_and_partition_subsystems_to_sheets(
        circuit, n_subsystems=2,
    )
    acc, mapping = best_acc(inference.subsystems, truth)
    print(f"      inference accuracy vs author: {100*acc:.1f}%")
    print(f"      cluster→author mapping: {mapping}")
    print(f"      low_confidence_refs: {len(inference.low_confidence_refs)}")

    # Inferred sheet names (after partitioner) — what build_project will
    # actually use for sub-sheet filenames
    sheet_assign = {p.ref: p.sheet for p in partitioned.parts if p.sheet}
    distinct_sheets = sorted(set(sheet_assign.values()))
    sheet_sizes = {s: sum(1 for v in sheet_assign.values() if v == s)
                   for s in distinct_sheets}
    print(f"      partitioned sheets: {distinct_sheets}  sizes={sheet_sizes}")

    print(f"\n[3/6] Building schematic + project file at {OUT_DIR}...")
    # Bypass build_project (which always calls build_pcb, and build_pcb
    # strict-looks-up footprints in our 4-entry catalog — solar_charger
    # uses real footprints that aren't in it). PCB-side round-trip is
    # out of scope for this slice; we only validate the schematic emit
    # + ERC pipeline.
    try:
        ms = build_multi_sheet_project(
            partitioned, OUT_DIR,
            project_name="solar_charger_inferred",
            extra_lib_symbols=lib_symbols,
            strict_footprints=False,
        )
        sub_sheets_for_pro = [
            (sub["instance_uuid"], sub["name"]) for sub in ms["sub_sheets"]
        ]
        pro = build_pro(
            OUT_DIR / "solar_charger_inferred.kicad_pro",
            sheet_uuid=ms["root_uuid"],
            project_name="solar_charger_inferred",
            sub_sheets=sub_sheets_for_pro,
        )
        result = {
            "ok": True,
            "part_count": len(partitioned.parts),
            "net_count": len(partitioned.nets),
            "files": {
                "sch": ms["root_path"],
                "pro": pro["path"],
                "sub_sheets": [
                    {"name": sub["name"], "path": sub["path"]}
                    for sub in ms["sub_sheets"]
                ],
            },
        }
        print(f"      ok={result['ok']}  parts={result['part_count']}  "
              f"nets={result['net_count']}")
        print(f"      sub_sheets: {[s['name'] for s in result['files']['sub_sheets']]}")
    except Exception as e:
        import traceback; traceback.print_exc()
        result = {"ok": False, "error": str(e), "error_type": type(e).__name__}

    print(f"\n[4/6] ERC...")
    erc_result = None
    if result.get("ok"):
        cli = KiCadCli()
        sch_path = OUT_DIR / "solar_charger_inferred.kicad_sch"
        erc_result = cli.erc(sch_path)
        from silkrein.core.run_report import require_report
        report = require_report(erc_result, "ERC")
        # KiCad ERC JSON nests counts under different keys depending on
        # version; tolerate both.
        err_count = (report.get("error_count")
                     or report.get("errorsCount")
                     or sum(1 for v in report.get("violations", [])
                            if v.get("severity") == "error"))
        warn_count = (report.get("warning_count")
                      or report.get("warningsCount")
                      or sum(1 for v in report.get("violations", [])
                             if v.get("severity") == "warning"))
        print(f"      ok={erc_result.ok}  errors={err_count}  warnings={warn_count}")
        if err_count and report.get("violations"):
            # Show a sampling of errors so we can triage
            errs = [v for v in report["violations"] if v.get("severity") == "error"]
            for v in errs[:5]:
                print(f"        ERR: {v.get('type','?')} — {v.get('description','')[:120]}")

    print(f"\n[5/6] Render sheets to PNG...")
    rendered = []
    if result.get("ok"):
        for sch_file in OUT_DIR.glob("*.kicad_sch"):
            png = OUT_DIR / f"{sch_file.stem}.png"
            try:
                rs = render_schematic(str(sch_file), str(png), dpi=120)
                rendered.append((sch_file.name, png.name, rs.get("ok", False)))
                print(f"      {sch_file.name} → {png.name}: ok={rs.get('ok')}")
            except Exception as e:
                rendered.append((sch_file.name, None, str(e)))
                print(f"      {sch_file.name} render FAILED: {e}")

    return {
        "circuit_size": (len(circuit.parts), len(circuit.nets)),
        "inference_accuracy": acc,
        "inference_mapping": mapping,
        "low_confidence_refs": inference.low_confidence_refs,
        "partitioned_sheets": distinct_sheets,
        "partitioned_sizes": sheet_sizes,
        "build_result": result,
        "erc": {
            "ok": erc_result.ok if erc_result else None,
            "report_keys": (sorted(erc_result.report.keys())
                            if erc_result and erc_result.report else None),
            "raw_report": erc_result.report if erc_result else None,
            "stderr_excerpt": (erc_result.stderr[:1500]
                               if erc_result and not erc_result.ok else None),
        } if erc_result else None,
        "rendered": rendered,
        "out_dir": str(OUT_DIR),
    }


if __name__ == "__main__":
    summary = main()
    print(f"\n[6/6] Summary:")
    for k, v in summary.items():
        print(f"  {k}: {v}")
    # Also dump raw JSON for the report writer
    (OUT_DIR / "round_trip_summary.json").write_text(json.dumps(summary, indent=2, default=str))
