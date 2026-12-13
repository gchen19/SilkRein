"""SR-3414 — where are the metal edges relative to the mesh lines? Setup only, no solve.

Two subcommands, both run from ``kicad_mcp/``:

``probe <fixture>``
    One gate's own rig (``bandpass`` or ``stub_notch``) through
    ``run_ports._prepare_sim``: every metal edge coordinate, the nearest mesh
    line and the distance, on the merge as it is and (``--legacy``) as it was
    before SR-3414.

``census [--out census.json]``
    Every committed ``.kicad_pcb`` that ``export_to_csxcad`` accepts, meshed by
    ``build_general_mesh`` with the old merge (``edge_priority=False``) and the
    new one, under two configurations (``CONFIGS``). Per board: edges off
    their line before / after, whether the mesh changed, cell count and the
    CFL timestep bound before / after.

The timestep here is the vacuum CFL bound of the smallest x, y and z cell —
the grid is a tensor product, so the cell with all three exists. openEMS'
own timestep is a little under it; the RATIO before / after is what is read.
"""
from __future__ import annotations

import argparse
import functools
import json
import statistics
import subprocess
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
EX = REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
C0_MM_PER_S = 299_792_458_000.0

#: ``name -> (f_max_hz, lambda_frac, min_gap_mm)``
CONFIGS = {
    "A_10GHz_no_floor": (10e9, 50, None),
    "B_4GHz_floor_0p1": (4e9, 50, 0.1),
}


def cfl_dt_s(lines: dict) -> float:
    inv = sum(1.0 / float(np.diff(np.asarray(lines[ax])).min()) ** 2 for ax in "xyz")
    return 1.0 / (C0_MM_PER_S * inv ** 0.5)


def _mesh_once(model, *, res: float, min_gap, legacy: bool) -> dict:
    from kicad_mcp.openems.mesh import build_general_mesh
    from silkroute.em.openems.mesh_edges import edges_off_line

    grid = model.csx.GetGrid()
    for ax in "xyz":
        grid.ClearLines(ax)
    summary = build_general_mesh(
        grid, model, resolution_mm=res, air_margin_mm=5.0, min_gap_mm=min_gap,
        raise_on_budget=False, edge_priority=not legacy)
    lines = {ax: np.asarray(grid.GetLines(ax), dtype=float).copy() for ax in "xyz"}
    off = [d for ax, edges in (("x", model.metal_edges_x), ("y", model.metal_edges_y))
           for _e, _l, d in edges_off_line(lines[ax], edges)]
    return {"lines": lines, "cells": int(np.prod([len(lines[ax]) for ax in "xyz"])),
            "dt_s": cfl_dt_s(lines), "off": off,
            "reported": summary["edges_off_line"],
            "fallback": summary["floor_legacy_fallback"]}


def census_board(pcb: Path) -> dict:
    from kicad_mcp.openems.export import export_to_csxcad
    from kicad_mcp.openems.mesh import lambda_resolution_mm

    model = export_to_csxcad(pcb)
    eps_max = max((e for e, _zb, _zt in model.dielectrics), default=1.0)
    row = {"board": str(pcb.relative_to(REPO)),
           "edges": len(model.metal_edges_x) + len(model.metal_edges_y),
           "configs": {}}
    for name, (f_max, frac, min_gap) in CONFIGS.items():
        res = lambda_resolution_mm(f_max, eps_max, n=frac)
        old = _mesh_once(model, res=res, min_gap=min_gap, legacy=True)
        new = _mesh_once(model, res=res, min_gap=min_gap, legacy=False)
        changed = any(old["lines"][ax].shape != new["lines"][ax].shape
                      or not np.array_equal(old["lines"][ax], new["lines"][ax])
                      for ax in "xyz")
        rep = new["reported"]
        row["configs"][name] = {
            "resolution_mm": res,
            "off_before": len(old["off"]),
            "off_before_max_mm": max(old["off"], default=0.0),
            "off_before_median_mm": statistics.median(old["off"]) if old["off"] else 0.0,
            "off_after": len(new["off"]),
            "off_after_max_mm": max(new["off"], default=0.0),
            "off_after_reported": rep["count"],
            "off_after_by_reason": rep["by_reason"],
            # rule 4: chains of lines the floor pass took from the old merge
            "fallback_clusters": new["fallback"]["clusters"],
            "fallback_edges": new["fallback"]["edges"],
            "mesh_changed": changed,
            "cells_before": old["cells"], "cells_after": new["cells"],
            "cells_ratio": new["cells"] / old["cells"],
            "dt_before_s": old["dt_s"], "dt_after_s": new["dt_s"],
            "dt_ratio": new["dt_s"] / old["dt_s"],
        }
    return row


def _summarise(rows: list[dict]) -> dict:
    out = {}
    for name in CONFIGS:
        cfg = [r["configs"][name] for r in rows]
        before = [c for c in cfg if c["off_before"]]
        after = [c for c in cfg if c["off_after"]]
        changed = [c for c in cfg if c["mesh_changed"]]
        worst_before = [c["off_before_max_mm"] for c in before]
        out[name] = {
            "boards": len(cfg),
            "boards_with_edge_off_line_before": len(before),
            "edges_off_line_before": sum(c["off_before"] for c in cfg),
            "worst_edge_before_max_mm": max(worst_before, default=0.0),
            "worst_edge_before_median_over_boards_mm":
                statistics.median(worst_before) if worst_before else 0.0,
            "boards_with_edge_off_line_after": len(after),
            "edges_off_line_after": sum(c["off_after"] for c in cfg),
            "edges_off_line_after_unreported": sum(
                c["off_after"] - c["off_after_reported"] for c in cfg),
            "worst_edge_after_max_mm": max((c["off_after_max_mm"] for c in cfg),
                                           default=0.0),
            "boards_mesh_changed": len(changed),
            "boards_with_legacy_fallback": sum(1 for c in cfg if c["fallback_clusters"]),
            "legacy_fallback_clusters": sum(c["fallback_clusters"] for c in cfg),
            "edges_in_legacy_fallback_spans": sum(c["fallback_edges"] for c in cfg),
            "edges_total": sum(r["edges"] for r in rows),
            "edges_off_line_after_by_reason": {
                k: sum(c["off_after_by_reason"].get(k, 0) for c in cfg)
                for k in sorted({k for c in cfg for k in c["off_after_by_reason"]})},
            "cells_ratio_min": min(c["cells_ratio"] for c in cfg),
            "cells_ratio_max": max(c["cells_ratio"] for c in cfg),
            "cells_ratio_median_changed":
                statistics.median(c["cells_ratio"] for c in changed) if changed else 1.0,
            "dt_ratio_min": min(c["dt_ratio"] for c in cfg),
            "dt_ratio_median_changed":
                statistics.median(c["dt_ratio"] for c in changed) if changed else 1.0,
            "boards_cells_over_1p25": sorted(
                r["board"] for r in rows if r["configs"][name]["cells_ratio"] > 1.25),
            "boards_dt_under_half": sorted(
                r["board"] for r in rows if r["configs"][name]["dt_ratio"] < 0.5),
        }
    return out


def run_census(out: Path | None) -> int:
    boards = subprocess.run(
        ["git", "ls-files", "*.kicad_pcb"], cwd=REPO, check=True,
        capture_output=True, text=True).stdout.split()
    rows, skipped = [], []
    for rel in boards:
        try:
            rows.append(census_board(REPO / rel))
        except Exception as exc:  # noqa: BLE001 — a board that does not export is counted, not fatal
            skipped.append({"board": rel, "error": f"{type(exc).__name__}: {exc}"[:200]})
        print(f"{len(rows)} exported, {len(skipped)} skipped: {rel}", file=sys.stderr)
    result = {"summary": _summarise(rows), "boards": rows, "skipped": skipped}
    text = json.dumps(result, indent=1)
    if out:
        out.write_text(text)
    print(json.dumps(result["summary"], indent=1))
    return 0


def probe_fixture(which: str, *, legacy: bool) -> dict:
    """The gate's own setup (``_prepare_sim`` with its rig), then every metal
    edge against the finished mesh."""
    from kicad_mcp.openems import mesh as mesh_mod
    from kicad_mcp.openems import run_ports as rp
    from silkroute.em.openems.mesh_edges import edges_off_line

    if which == "bandpass":
        exp = json.loads((EX / "expected_edge_coupled_bandpass.json").read_text())
        board, width = EX / "edge_coupled_bandpass.kicad_pcb", exp["synthesized"]["feed_width_mm"]
    else:
        exp = json.loads((EX / "expected_stub_notch.json").read_text())
        board, width = EX / "stub_notch.kicad_pcb", exp["synthesized"]["through_line"]["width_mm"]
    rig = exp["rig"]
    ports = [{"at": p["at"], "width_mm": width, "axis": "y", "signal_layer": "F.Cu",
              "ref_layer": "B.Cu"} for p in exp["fdtd_ports"]]
    kw = {"signal_layer": "F.Cu", "ref_layer": "B.Cu", "driven_port": 0,
          "f_max_hz": rig["f_max_hz"], "lambda_frac": rig.get("lambda_frac", 50),
          "resolution_mm": rig.get("resolution_mm"), "air_margin_mm": 5.0,
          "boundary": rig["boundary"], "end_criteria": 1e-4,
          "nr_timesteps": rig["nr_timesteps"], "mesh_override": rig.get("mesh_override"),
          "mesh_keep": rig.get("mesh_keep"), "min_gap_mm": rig.get("min_gap_mm"),
          "max_cells": 12_000_000, "region_mm": None, "draw_pads": False,
          "stitch_crop_nets": None}
    real = mesh_mod.build_general_mesh
    if legacy:
        rp.build_general_mesh = functools.partial(real, edge_priority=False)
    try:
        prep = rp._prepare_sim(board, ports, **kw)
    finally:
        rp.build_general_mesh = real
    if not prep["ok"]:
        raise SystemExit(prep)
    model, grid = prep["model"], prep["model"].csx.GetGrid()
    lines = {ax: np.asarray(grid.GetLines(ax), dtype=float) for ax in "xyz"}
    edges = {ax: [{"edge_mm": e, "line_mm": ln, "distance_mm": d}
                  for e, ln, d in edges_off_line(
                      lines[ax], getattr(model, f"metal_edges_{ax}"), tol_mm=-1.0)]
             for ax in "xy"}
    off = [r["distance_mm"] for ax in "xy" for r in edges[ax] if r["distance_mm"] > 1e-6]
    return {"fixture": which, "merge": "legacy" if legacy else "edges_first",
            "lines": {ax: len(lines[ax]) for ax in "xyz"},
            "cells": int(np.prod([len(lines[ax]) for ax in "xyz"])),
            "cfl_dt_ps": cfl_dt_s(lines) * 1e12,
            "min_cell_mm": {ax: float(np.diff(lines[ax]).min()) for ax in "xyz"},
            "edges_total": sum(len(v) for v in edges.values()),
            "edges_off_line": len(off),
            "off_max_mm": max(off, default=0.0),
            "off_median_mm": statistics.median(off) if off else 0.0,
            "reported": prep["mesh_summary"]["edges_off_line"],
            "edges": edges}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("fixture", choices=["bandpass", "stub_notch"])
    p.add_argument("--legacy", action="store_true")
    p.add_argument("--brief", action="store_true", help="drop the per-edge list")
    c = sub.add_parser("census")
    c.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    if args.cmd == "census":
        return run_census(args.out)
    out = probe_fixture(args.fixture, legacy=args.legacy)
    if args.brief:
        out["edges"] = {ax: [r for r in rows if r["distance_mm"] > 1e-6]
                        for ax, rows in out["edges"].items()}
    print(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
