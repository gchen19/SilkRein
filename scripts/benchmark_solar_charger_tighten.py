"""Solar_charger full-pipeline benchmark for Phase 4d-trace-tighten work.

extraction → subsystem inference → PMARS stitch → multi-sheet emit
+ trace solver → ERC + render.

**ERC IS RUN ON THE PARENT PROJECT** (not on each sub-sheet
individually). This is the correct way to ERC a multi-sheet
schematic — cross-sheet hierarchical labels resolve at the
project level, so wire endpoints that look "dangling" inside a
single sub-sheet bond correctly when ERC sees the full
hierarchy.

The earlier `/tmp/pmars_solar_charger_v2.py` script ran ERC on
each sub-sheet alone and reported ~31 wire_dangling errors. When
ERC runs on the parent project, that number drops to 0 — the
"L-corner MST bond" residual we chased across 4 tightening
rounds was a measurement artifact.

**Output is timestamped** so historical runs aren't overwritten:
each invocation writes to ``renders/phase_4d_trace_tighten/<YYYYMMDD-HHMMSS>/``
unless ``--label <name>`` is passed, in which case the directory
is named after the label. Pass ``--label baseline`` (etc.) to
pin a run for later comparison.

See `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_shipped.md`
for context.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from datetime import datetime
from pathlib import Path

REPO = Path("/Users/user/SilkRoute")
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "kicad_mcp"))


# Reuse the extractor from the round-trip script — same one the
# tighten subagents have used as their canonical fixture.
_loader = importlib.util.spec_from_file_location(
    "rt_inference", REPO / "scripts" / "roundtrip_solar_charger_inference.py",
)
rt = importlib.util.module_from_spec(_loader)
_loader.loader.exec_module(rt)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--label",
        default=None,
        help=(
            "Output directory name under renders/phase_4d_trace_tighten/. "
            "Defaults to a YYYYMMDD-HHMMSS timestamp so each run is "
            "preserved. Pass an explicit label (e.g. 'baseline', "
            "'post-tighten-10') to pin a run for side-by-side eval."
        ),
    )
    p.add_argument(
        "--solver-off",
        action="store_true",
        help=(
            "Run with use_trace_solver=False — produces the pre-tighten "
            "legacy label-and-stub emit. Useful for before/after diffs."
        ),
    )
    p.add_argument(
        "--no-pmars",
        action="store_true",
        help=(
            "Skip the PMARS stitch step. Useful for isolating trace-solver "
            "/ tighten changes from PMARS effects."
        ),
    )
    return p.parse_args()


def main() -> None:
    args = _parse_args()
    label = args.label or datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = REPO / "renders" / "phase_4d_trace_tighten" / label
    if out_dir.exists():
        print(
            f"warning: {out_dir} already exists; new files will OVERWRITE its "
            f"contents. Pass --label <unique> to preserve."
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[0] Output directory: {out_dir}")

    from kicad_mcp.authoring import (
        build_multi_sheet_project,
        infer_and_partition_subsystems_to_sheets,
    )
    from kicad_mcp.authoring.pmars import load_corpus, stitch
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.rendering import render_schematic

    print("[1] Extract spec from solar_charger source sheets...")
    circuit, _truth, lib_symbols = rt.extract_combined_spec()
    print(f"    parts={len(circuit.parts)}  nets={len(circuit.nets)}")

    print("\n[2] Subsystem inference → partition...")
    partitioned, _inference = infer_and_partition_subsystems_to_sheets(
        circuit, n_subsystems=2,
    )
    sheets = sorted({p.sheet for p in partitioned.parts if p.sheet})
    print(f"    sheets: {sheets}")

    if args.no_pmars:
        print("\n[3] PMARS stitch SKIPPED (--no-pmars)")
        stitched = partitioned
    else:
        print("\n[3] PMARS stitch...")
        corpus_root = REPO / "pmars_corpus"
        corpus = load_corpus(corpus_root) if corpus_root.exists() else ()
        stitched, trace = stitch(partitioned, corpus)
        print(
            f"    blocks: {len(trace.blocks)}  "
            f"unmatched: {len(trace.unmatched_candidates)}  "
            f"residual: {len(trace.residual_refs)}"
        )

    use_solver = not args.solver_off
    # direction_aware_labels: emit label stubs in each pin's actual
    # outward direction instead of the legacy +X-only default.
    # Eliminates the visual catastrophe where LEFT-side pins on MCU
    # bodies (STM32 in solar_charger subsystem_0) get labels plunging
    # back into the body interior. Always ON for benchmark — this is
    # the directional-labels slice's whole point.
    print(
        f"\n[4] build_multi_sheet_project (use_trace_solver={use_solver}, "
        f"direction_aware_labels=True)..."
    )
    result = build_multi_sheet_project(
        stitched, out_dir,
        project_name="solar_charger_full",
        extra_lib_symbols=lib_symbols,
        honor_spec_positions=True,
        use_trace_solver=use_solver,
        direction_aware_labels=True,
    )
    print(f"    sub_sheets: {[s['name'] for s in result['sub_sheets']]}")

    # === ERC on the PARENT project — the correct scope ===
    root_sch = Path(result["root_path"])
    print(f"\n[5] ERC on parent project ({root_sch.name})...")
    cli = KiCadCli()
    erc = cli.erc(root_sch)
    erc_json = root_sch.with_suffix(".erc.json")
    import json
    if erc_json.exists():
        d = json.load(erc_json.open())
        total = 0
        per_sheet: dict[str, int] = {}
        per_type: dict[str, int] = {}
        for s in d.get("sheets", []):
            n = len(s.get("violations", []))
            per_sheet[s.get("path", "?")] = n
            total += n
            for v in s.get("violations", []):
                per_type[v["type"]] = per_type.get(v["type"], 0) + 1
        print(f"    total: {total}")
        print(f"    per-sheet: {per_sheet}")
        print(f"    by-type: {per_type}")
    else:
        print(f"    (no erc.json at {erc_json})")

    # === Renders ===
    print("\n[6] Render each sheet to PNG...")
    for sub in result["sub_sheets"]:
        sch = Path(sub["path"])
        png = sch.with_suffix(".png")
        render_schematic(sch, png)
        print(f"    {sub['name']}: {png.name}")
    root_png = root_sch.with_suffix(".png")
    render_schematic(root_sch, root_png)
    print(f"    root: {root_png.name}")
    print(f"\nout_dir: {out_dir}")


if __name__ == "__main__":
    main()
