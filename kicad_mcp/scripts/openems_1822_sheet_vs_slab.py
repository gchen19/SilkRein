#!/usr/bin/env python
"""SR-1822 — 2-D sheet vs 3-D slab copper on the SR-767 gate: which is closer?

PR SR-1761 (SR-1613) draws lossy copper as zero-thickness ConductingSheets on each
layer's dielectric-facing plane; PEC copper stays a 3-D slab, one 35 µm z cell
thick. On the SR-1345 915 MHz IFA at 0.6 mm the geometry change alone (sheet
drawn PEC) moved the in-band max |S11| by −0.30 dB, about 5× the copper loss.
This driver measures which model the mesh converges toward.

Board: SR-744's converged 915 MHz coarse fold — arm 73.624 mm, tap arc 5.20 mm,
4 limbs at 8 mm, 60 × 90 mm counterpoise, 0.8 mm FR4 εr 4.4 tan δ 0.02,
height 5 mm, 0.6 mm trace — rebuilt with today's ``emit_ifa_board`` from the
same layout dict ``simulate_ifa`` meshes (the September file is gone).

Arms (every one is the full ``antenna_gate`` on that board, PML_8, λ0/4 air,
band ±1 %, all copper PEC so only GEOMETRY differs):

* ``slab``  — σ = None: today's PEC path, 3-D slabs.
* ``sheet`` — the lossy path's geometry (2-D sheets on the dielectric face,
  z-line snapped there, vias 3-D PEC) with the sheet PROPERTY swapped for
  PEC metal (SR-1761's ``pec2d`` arm).

Mesh levels:

* ``r06``   — 0.6 mm / 0.2 mm floor, the issue's level;
* ``r06z2`` — the same with every copper layer split into two z cells
  (a forced line at mid-thickness of F.Cu and of B.Cu) and the 0.8 mm core
  cut into 6 cells (the mesher's default is 3; 6 keeps its lines) — refines the slab's
  thickness, the field next to the sheet and the feed's substrate; the CFL
  step halves;
* ``r078``  — today's gate default at 915 MHz (λ0/420 = 0.78 mm, recipe floor).

    PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \\
        kicad_mcp/scripts/openems_1822_sheet_vs_slab.py --work <dir> \\
        [--arms slab@r06 sheet@r06 …] [--plan] [--report]

``--plan`` builds every arm's export + mesh (no engine) and prints cells, z
lines, the smallest z cell and the port span — the budget before any solve.
Solver etiquette: one solve at a time under ``/tmp/silkroute-openems.lock``,
taken PER SOLVE (blocking flock, never broken); each solve first waits out
the nightly ``openems-solver`` job (``ci_solver_job.py --wait``). Results are
appended to ``<work>/results.json`` after every arm.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import subprocess
import sys
import time
from pathlib import Path

LOCK = "/tmp/silkroute-openems.lock"
REPO = Path(__file__).resolve().parents[2]
F0 = 915e6
BAND = [0.99 * F0, 1.01 * F0]
SIGMA = 5.8e7

BOARD = {"f0_hz": F0, "eps_r": 4.4, "h_mm": 0.8, "height_mm": 5.0,
         "trace_width_mm": 0.6, "feed_frac": 0.25, "arm_mm": 73.624,
         "feed_arc_mm": 5.20, "meander": {"n_limbs": 4, "amplitude_mm": 8.0},
         "gnd_len_mm": 60.0, "gnd_width_mm": 90.0, "edge_gap_mm": 1.0}

LEVELS = {
    "r06": {"resolution_mm": 0.6, "min_gap_mm": 0.2, "z_split": 1, "diel_cells": 0},
    "r06z2": {"resolution_mm": 0.6, "min_gap_mm": 0.2, "z_split": 2, "diel_cells": 6},
    "r078": {"resolution_mm": None, "min_gap_mm": None, "z_split": 1, "diel_cells": 0},
}
MODELS = ("slab", "sheet")


def build_board(out: Path) -> dict:
    """Emit the SR-744/SR-1345 915 MHz fold from the shared layout dict."""
    from kicad_mcp.openems.ifa_geometry import (
        _feed_width_mm, _ifa_layout, emit_ifa_board, meander_arm_mm)
    from kicad_mcp.openems.ifa_sim import _resolved_dims
    b = BOARD
    dims = _resolved_dims(f0_hz=b["f0_hz"], eps_r=b["eps_r"], h_mm=b["h_mm"],
                          height_mm=b["height_mm"],
                          trace_width_mm=b["trace_width_mm"],
                          feed_frac=b["feed_frac"], arm_mm=b["arm_mm"],
                          feed_arc_mm=b["feed_arc_mm"])
    fold = meander_arm_mm(dims["arm_mm"], dims["trace_width_mm"],
                          n_limbs=b["meander"]["n_limbs"],
                          amplitude_mm=b["meander"]["amplitude_mm"])
    lay = _ifa_layout(dims, gnd_len_mm=b["gnd_len_mm"],
                      gnd_width_mm=b["gnd_width_mm"],
                      feed_width_mm=_feed_width_mm(50.0, b["h_mm"], b["eps_r"]),
                      edge_gap_mm=b["edge_gap_mm"], meander=fold)
    res = {"dims": dims, "layout": lay,
           "setup": {"eps_r": b["eps_r"], "h_mm": b["h_mm"], "f0_hz": F0},
           "loss_model": {"lossless": False, "loss_tangent": 0.02}}
    out.parent.mkdir(parents=True, exist_ok=True)
    return emit_ifa_board(res, out)


def _z_split_lines(pcb: Path, n: int, diel_cells: int = 0) -> list[float]:
    """Interior z lines that cut every copper layer into ``n`` cells and
    (``diel_cells`` > 0) every dielectric into that many — the mesher's own
    default is 3 cells through the core, 0.267 mm on this board."""
    if n <= 1 and diel_cells <= 0:
        return []
    from kicad_mcp.openems.export import export_to_csxcad
    m = export_to_csxcad(pcb, draw_pads=True)
    out = []
    for zb, zt in m.layer_z_mm.values():
        out += [zb + (zt - zb) * k / n for k in range(1, n)]
    for _eps, zb, zt in (m.dielectrics if diel_cells > 0 else []):
        out += [zb + (zt - zb) * k / diel_cells for k in range(1, diel_cells)]
    return sorted(out)


_CAPTURED: dict = {}


def install_zin_capture() -> None:
    """Keep the driven port's Z(f) the verdict was graded on."""
    from kicad_mcp.openems import antenna_gate as ag
    real = ag.antenna_verdict

    def wrapped(freq, re, im, **kw):
        _CAPTURED["zf"] = (list(freq), list(re), list(im))
        return real(freq, re, im, **kw)
    ag.antenna_verdict = wrapped


def install_sheet_as_pec() -> None:
    """SR-1761's ``pec2d``: the lossy path's geometry, its sheet property PEC."""
    from kicad_mcp.openems import export_stages as es

    def make_copper(self, mat_name, layer=None):
        return self.csx.AddMetal(mat_name)
    es._CsxBuilder.make_copper = make_copper


def recipe(model: str, level: str, pcb: Path) -> dict:
    lv = LEVELS[level]
    kw: dict = {"copper_conductivity_s_per_m": None if model == "slab" else SIGMA}
    if lv["resolution_mm"] is not None:
        kw["resolution_mm"] = lv["resolution_mm"]
    if lv["min_gap_mm"] is not None:
        kw["min_gap_mm"] = lv["min_gap_mm"]
    z = _z_split_lines(pcb, lv["z_split"], lv["diel_cells"])
    if z:
        kw["mesh_override"] = {"x": [], "y": [], "z": z}
    return kw


def plan_arm(model: str, level: str, pcb: Path, port: dict) -> dict:
    """Export + mesh exactly as the gate would, no engine."""
    import numpy as np

    from kicad_mcp.openems.antenna_gate import recipe_for
    from kicad_mcp.openems.run_ports import _prepare_sim
    knobs = recipe_for(F0, **recipe(model, level, pcb))
    knobs["f_min_hz"], knobs["f_max_hz"] = 0.55 * F0, 1.45 * F0
    keep = ("lambda_frac", "resolution_mm", "air_margin_mm", "boundary",
            "end_criteria", "nr_timesteps", "mesh_override", "mesh_keep",
            "min_gap_mm", "max_cells", "draw_pads", "honor_copper_keepouts",
            "z_air_above_mm", "z_air_below_mm", "copper_conductivity_s_per_m",
            "loss_tangent", "dielectric_model")
    kw = {k: knobs.get(k) for k in keep if k in knobs}
    kw.setdefault("mesh_override", None)
    kw.setdefault("mesh_keep", None)
    kw.setdefault("lambda_frac", 50)
    prep = _prepare_sim(pcb, [port], signal_layer="F.Cu", ref_layer="B.Cu",
                        driven_port=0, f_max_hz=knobs["f_max_hz"],
                        region_mm=None, stitch_crop_nets=None, **kw)
    if not prep.get("ok"):
        return {"ok": False, "error": prep.get("error")}
    grid = prep["model"].csx.GetGrid()
    lines = {ax: np.asarray(grid.GetLines(ax)) for ax in "xyz"}
    d = {ax: np.diff(lines[ax]) for ax in "xyz"}
    # CFL (Courant) bound on the smallest cell, the engine's own criterion
    # up to its safety factor: dt <= 1 / (c sqrt(1/dx² + 1/dy² + 1/dz²)).
    c = 299_792_458.0
    dt = 1.0 / (c * np.sqrt(sum(1.0 / (d[ax].min() * 1e-3) ** 2 for ax in "xyz")))
    zc = lines["z"][(lines["z"] > -0.5) & (lines["z"] < 1.4)]
    r = prep["resolved"][0]
    return {"ok": True, "cells": int(np.prod([len(lines[a]) for a in "xyz"])),
            "lines": {a: len(lines[a]) for a in "xyz"},
            "min_cell_mm": {a: round(float(d[a].min()), 5) for a in "xyz"},
            "cfl_dt_s": float(dt), "z_near_board_mm": [round(float(v), 5) for v in zc],
            "port_z_mm": [r["z_bottom"], r["z_top"]],
            "sheet_z_mm": dict(getattr(prep["model"], "copper_sheet_z_mm", {}) or {}),
            "resolution_mm": prep["resolution_mm"],
            "sheet_z_snap": prep["mesh_summary"].get("sheet_z_snap")}


def _wait_nightly() -> None:
    subprocess.run([sys.executable, str(REPO / "kicad_mcp" / "kicad_mcp" / "ci_solver_job.py"),
                    "--wait"], check=False)


def run_arm(model: str, level: str, pcb: Path, port: dict, work: Path) -> dict:
    from kicad_mcp.openems.antenna_gate import antenna_gate
    sim_dir = work / f"sim_{model}_{level}"
    sim_dir.mkdir(parents=True, exist_ok=True)
    _wait_nightly()
    with open(LOCK, "w") as lk:
        t_wait = time.time()
        print(f"[{_now()}] {model}@{level}: waiting for {LOCK}", flush=True)
        fcntl.flock(lk, fcntl.LOCK_EX)
        waited = time.time() - t_wait
        _wait_nightly()   # the job may have started while we queued
        print(f"[{_now()}] {model}@{level}: lock taken after {waited:.0f} s", flush=True)
        t0 = time.time()
        try:
            g = antenna_gate(pcb, antenna_ref="AE1", f0_hz=F0, band_hz=BAND,
                             port=port, signal_layer="F.Cu", ref_layer="B.Cu",
                             write_verdict=False, sim_dir=str(sim_dir),
                             **recipe(model, level, pcb))
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)
    wall = time.time() - t0
    return summarize(g, model, level, wall, waited)


def summarize(g: dict, model: str, level: str, wall: float, waited: float) -> dict:
    import numpy as np
    out = {"arm": f"{model}@{level}", "model": model, "level": level,
           "ok": g.get("ok"), "error": g.get("error"), "wall_s": round(wall),
           "lock_wait_s": round(waited), "finished": _now()}
    if not g.get("ok"):
        return out
    s = g["s11"]
    eh = g.get("engine_health") or {}
    out.update({
        "passed": g.get("passed"), "reasons": g.get("reasons"),
        "in_band_max_db": s.get("in_band_max_db"), "at_f0_db": s.get("at_f0_db"),
        "min_db": s.get("min_db"), "f_min_hz": s.get("f_min_hz"),
        "bandwidth_at_bar_hz": s.get("bandwidth_at_bar_hz"),
        "resonance": g.get("resonance"),
        "engine_health": {k: v for k, v in eh.items()
                          if not (isinstance(v, list) and len(v) > 50)},
        "mesh": g.get("mesh"), "loss_model": g.get("loss_model"),
        "timestep_budget": g.get("timestep_budget"),
        "recipe_resolution_mm": g["recipe"].get("resolution_mm"),
        "recipe_min_gap_mm": g["recipe"].get("min_gap_mm"),
        "sim_path": g.get("sim_path"),
    })
    sim = Path(g.get("sim_path") or "")
    z = _CAPTURED.get("zf")
    if z:
        f = np.asarray(z[0], dtype=float)
        re, im = np.asarray(z[1], dtype=float), np.asarray(z[2], dtype=float)
        k = int(np.argmin(abs(f - F0)))
        lo = f <= f.min() + 0.1 * (f.max() - f.min())
        out.update({"r_f0_ohm": round(float(re[k]), 3), "x_f0_ohm": round(float(im[k]), 3),
                    "re_low10pct_ohm": round(float(re[lo].mean()), 4)})
        out["zin"] = {"freq_hz": f.tolist(), "re": re.tolist(), "im": im.tolist()}
    out["sim_dir_exists"] = sim.exists()
    return out


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True)
    ap.add_argument("--arms", nargs="*",
                    default=["slab@r06", "sheet@r06", "slab@r06z2", "sheet@r06z2",
                             "slab@r078", "sheet@r078"])
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    res_path = work / "results.json"
    results = json.loads(res_path.read_text()) if res_path.exists() else {}
    if a.report:
        for k, r in results.items():
            if k.startswith("_"):
                continue
            print(k, r.get("in_band_max_db"), r.get("at_f0_db"),
                  r.get("bandwidth_at_bar_hz"), r.get("wall_s"))
        return 0
    pcb = work / "ifa_915.kicad_pcb"
    board = build_board(pcb)
    port = board["port"]
    results["_board"] = {"path": str(pcb), "port": port, "params": BOARD,
                         "sha256": __import__("hashlib").sha256(pcb.read_bytes()).hexdigest()}
    print("board:", results["_board"]["sha256"][:12], "port", port, flush=True)
    install_sheet_as_pec()
    install_zin_capture()
    for arm in a.arms:
        model, level = arm.split("@")
        assert model in MODELS and level in LEVELS, arm
        if a.plan:
            p = plan_arm(model, level, pcb, port)
            results.setdefault("_plan", {})[arm] = p
            print(arm, json.dumps({k: p.get(k) for k in
                                   ("cells", "lines", "min_cell_mm", "cfl_dt_s",
                                    "port_z_mm", "sheet_z_mm")}), flush=True)
            print("   z near board:", p.get("z_near_board_mm"), flush=True)
        else:
            if arm in results and results[arm].get("ok"):
                print(arm, "done already, skipping", flush=True)
                continue
            r = run_arm(model, level, pcb, port, work)
            results[arm] = r
            print(f"[{_now()}] {arm}:", json.dumps({k: r.get(k) for k in (
                "in_band_max_db", "at_f0_db", "min_db", "f_min_hz",
                "bandwidth_at_bar_hz", "r_f0_ohm", "x_f0_ohm", "wall_s")}), flush=True)
        res_path.write_text(json.dumps(results, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
