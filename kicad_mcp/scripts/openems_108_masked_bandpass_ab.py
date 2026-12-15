#!/usr/bin/env python3
"""#108 (was SR-3579) — one bandpass under JLCPCB's solder mask, field-solved
twice: the copper solved BARE and the copper solved UNDER THE MASK (SR-3497),
both on a board that declares the coat, through the product path
(``synthesize_distributed_element`` -> ``emit_microstrip_board`` ->
``simulate_ports``).

The request and the rig are the SR-3157 fixture's
(``examples/phase_7c_openems/make_edge_coupled_bandpass.py``: 2.4 GHz,
3rd-order 0.5 dB Chebyshev, 10 %, 1.53 mm of eps_r 4.5; ``RIG``), and the
passband is read with the gate's reader. The rig's hand-written gap lines
belong to the fixture's 0.444 mm gaps, so each board gets its own from the
same rule (``coupled_gap_lines_y``: ``GAP_CELLS`` cells across the narrow gap).

Three boards, one after the other:

* ``bare``            — no mask anywhere: the committed fixture (a control);
* ``bare_under_mask`` — the bare-solved copper on a board that declares the
  mask: what a bare design does once the fab coats it ("A");
* ``masked``          — the copper solved under the mask, on the board that
  declares it: what SR-3497 emits ("B").

``--setup-only`` meshes each board and prints the mesh (cells, lines, cells
across every coupled gap, the coat's record) without solving.

    PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \
        kicad_mcp/scripts/openems_108_masked_bandpass_ab.py --out <dir> \
        --only bare_under_mask

The recorded result (LIMITATIONS.md, #108) was solved with
``--z-air-below 6.0`` (the air over the board left at its 10 h default).

A report, not a gate: nothing here is asserted and no number is stored.
One openEMS solve at a time per machine: run ``ci_solver_job.py --wait`` first.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import time
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MAKE = ROOT / "examples/phase_7c_openems/make_edge_coupled_bandpass.py"
GATE = ROOT / "tests/test_openems_edge_coupled_bandpass.py"
FAB_PROFILE = "jlcpcb_2layer"      # 15.24 um over copper, 30.48 um over laminate, dk 3.8
CASES = ("bare", "bare_under_mask", "masked")


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _plans(make) -> dict:
    from silkroute.authoring.authoring.distributed_elements import (
        synthesize_distributed_element,
    )

    req = {"kind": "edge_coupled_bandpass", **make.INPUTS}
    bare = synthesize_distributed_element(
        {**req, "stackup": {**make.INPUTS["stackup"], "solder_mask": False}})
    masked = synthesize_distributed_element({**req, "fab_profile": FAB_PROFILE})
    # the bare copper on a board that declares the mask: the bare plan,
    # emitted with the masked request's stackup record
    coated = copy.deepcopy(bare)
    coated["stackup"] = {**bare["stackup"],
                         "solder_mask": masked["stackup"]["solder_mask"]}
    return {"bare": bare, "bare_under_mask": coated, "masked": masked}


def _cells_across(lines, lo: float, hi: float) -> list[float]:
    arr = np.asarray(sorted(lines), dtype=float)
    on = bool(np.min(np.abs(arr - lo)) < 1e-6 and np.min(np.abs(arr - hi)) < 1e-6)
    inside = arr[(arr > lo - 1e-6) & (arr < hi + 1e-6)]
    return [round(float(v), 6) for v in np.diff(inside)] if on else []


def _setup(make, plan: dict, board: Path, ports: list[dict], rig: dict) -> dict:
    """The mesh ``simulate_ports`` will solve, read without solving."""
    from silkroute.em.openems import run_ports as rp

    prep = rp._prepare_sim(
        board, ports, signal_layer="F.Cu", ref_layer="B.Cu", driven_port=0,
        f_max_hz=rig["f_max_hz"], lambda_frac=rig["lambda_frac"],
        resolution_mm=None, air_margin_mm=5.0, boundary=rig["boundary"],
        end_criteria=1e-4, nr_timesteps=rig["nr_timesteps"],
        mesh_override=None, mesh_keep=rig["mesh_keep"],
        min_gap_mm=rig["min_gap_mm"], max_cells=12_000_000, region_mm=None,
        draw_pads=False, stitch_crop_nets=None,
        z_air_above_mm=rig.get("z_air_above_mm"),
        z_air_below_mm=rig.get("z_air_below_mm"))
    if not prep.get("ok"):
        raise SystemExit(f"{board.name}: {prep}")
    grid = prep["model"].csx.GetGrid()
    y, z = grid.GetLines("y"), grid.GetLines("z")
    gaps = make.section_gaps_y(plan["geometry"], [{"at": p["at"]} for p in ports])
    summary = prep["mesh_summary"]
    return {"cells": summary["estimated_cells"], "lines": summary["lines"],
            "edges_off_line": summary["edges_off_line"]["count"],
            "gap_cells": [{"gap_mm": round(hi - lo, 6),
                           "cells": _cells_across(y, lo, hi)} for lo, hi in gaps],
            "z_lines_mm": [round(float(v), 5) for v in z],
            "solder_mask": prep["model"].summary.get("solder_mask")}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--only", action="append", choices=CASES)
    ap.add_argument("--setup-only", action="store_true")
    ap.add_argument("--z-air-below", type=float, default=None,
                    help="air under the board, mm (simulate_ports default: 2 h)")
    ap.add_argument("--z-air-above", type=float, default=None,
                    help="air over the board, mm (simulate_ports default: 10 h)")
    args = ap.parse_args()
    from silkroute.authoring.authoring.distributed_elements import (
        emit_microstrip_board,
    )
    from silkroute.em.openems.run import simulate_ports

    make, gate = _load(MAKE), _load(GATE)
    f0, core = make.F0_HZ, make.PASS["core_fraction"]
    plans = _plans(make)
    args.out.mkdir(parents=True, exist_ok=True)
    report_path = args.out / "masked_bandpass_ab.json"
    report = (json.loads(report_path.read_text()) if report_path.exists()
              else {"f0_hz": f0, "cases": {}})
    report["kicad_mcp"] = kicad_mcp.__path__[0]
    report["z_air_mm"] = {"below": args.z_air_below, "above": args.z_air_above}
    for name in args.only or list(CASES):
        plan = plans[name]
        emitted = emit_microstrip_board(plan, args.out / f"{name}.kicad_pcb")
        board = Path(emitted["path"])
        narrow = min(s["gap_mm"] for s in plan["sections"])
        keep_y = make.coupled_gap_lines_y(plan["geometry"], emitted["ports"], narrow)
        rig = {**make.RIG, "mesh_keep": {"y": keep_y}}
        if args.z_air_below is not None:
            rig["z_air_below_mm"] = args.z_air_below
        if args.z_air_above is not None:
            rig["z_air_above_mm"] = args.z_air_above
        w = plan["geometry"]["traces"][0]["width"]
        ports = [{"at": p["at"], "width_mm": w, "axis": "y",
                  "signal_layer": "F.Cu", "ref_layer": "B.Cu"}
                 for p in emitted["ports"]]
        v = plan["verification"]
        row = {"sections": [[s["width_mm"], s["gap_mm"], s["length_mm"]]
                            for s in plan["sections"]],
               "feed_width_mm": w, "gap_lines_y": keep_y,
               "board_mm": [emitted["board_l_mm"], emitted["board_w_mm"]],
               "copper_solved": plan.get("coupled_sections_basis") or "bare_copper",
               "plan_verification": {
                   "centre_err_pct": v["passband_centre_err_pct"],
                   "quasi_static_centre_err_pct":
                       v["quasi_static"]["passband_centre_err_pct"]},
               "setup": _setup(make, plan, board, ports, rig)}
        report["cases"].setdefault(name, {}).update(row)
        s = row["setup"]
        print(f"{name:16s} sections {row['sections'][:2]} feed {w} mm, gap lines "
              f"{keep_y}\n  mesh {s['cells']} cells {s['lines']}, off-line edges "
              f"{s['edges_off_line']}, gaps "
              f"{[(g['gap_mm'], len(g['cells']), g['cells']) for g in s['gap_cells'][:2]]}"
              f"\n  z {s['z_lines_mm']}\n  mask {s['solder_mask']}", flush=True)
        if not args.setup_only:
            t0 = time.time()
            r = simulate_ports(board, ports, driven_port=0, **rig)
            if not r.get("ok"):
                raise SystemExit(f"{name}: {r.get('error')}")
            s21, s11 = np.asarray(r["s_db"]["S21"]), np.asarray(r["s_db"]["S11"])
            read = gate.read_passband(r["freq_hz"], -s21, -s11, f0, core)
            health = r.get("engine_health") or {}
            solved = {"read": read, "wall_s": round(time.time() - t0, 1),
                      "max_s21_db": float(s21.max()), "max_s11_db": float(s11.max()),
                      "health": {k: health.get(k) for k in (
                          "verdict", "healthy", "final_energy_db", "tail_slope_db",
                          "last_timestep", "timestep_s")},
                      "mesh": {k: (r.get("mesh") or {}).get(k)
                               for k in ("lines", "estimated_cells")},
                      "solder_mask": r.get("solder_mask")}
            report["cases"][name]["solved"] = solved
            np.savez_compressed(args.out / f"{name}_sparams.npz",
                                freq_hz=np.asarray(r["freq_hz"]), s21_db=s21, s11_db=s11)
            print(f"  -> centre {read['centre_hz'] / 1e9:.4f} GHz "
                  f"({read['centre_err_pct']:+.2f} %), 3 dB bw {read['bw3_frac']:.4f}, "
                  f"in-band RL {read['core_min_return_loss_db']:.2f} dB, min IL "
                  f"{read['min_il_db']:.2f} dB, {solved['wall_s']:.0f} s, run "
                  f"{solved['health']}", flush=True)
        report_path.write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
