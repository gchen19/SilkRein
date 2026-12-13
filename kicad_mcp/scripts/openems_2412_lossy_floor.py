#!/usr/bin/env python
"""SR-2412 — a measured basis for ``IFA_ETA_RAD_FLOOR_LOSSY``.

Replays the nine recorded ``evals/examples/antenna_ifa_*`` IFAs (seven
distinct geometries — the two BLE runs and one LoRa pair share a board) as
ONE fixed-geometry ``simulate_ifa`` solve each, on the rig the recorded
``best`` was read on (its mesher, copper cell and background cell), at
substrate tan δ 0.01 / 0.02 / 0.03 with copper σ 5.8e7 — the axis SR-2412 asks
for. The 0.02 row is the replay control: it must reproduce the recorded η_rad
before the other two rows mean anything. Then deliberately broken rigs on the
BLE and LoRa boards: a detuned arm, a feed tapped at the 0.2 mm minimum gap
from the short (a near-shorted feed), a laminate far lossier than FR-4
(tan δ 0.10), and the SR-583 rig break itself — the NF2FF phase centre given in
mm instead of m, which inverts the box normals — as a re-transform of a kept
solve (no new solve).

    PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \\
        kicad_mcp/scripts/openems_2412_lossy_floor.py \\
        --out design/openems_2412_lossy_floor.json --sim-dir <scratch> \\
        [--only ID ...] [--report] [--ladder]

``--ladder`` (SR-2504) runs the BLE detuning ladder instead — the recorded BLE
board at tan δ 0.02 with the arm scaled by ``LADDER_SCALES`` — into its own
``--out`` file, with ``total_efficiency`` recorded per row. Pre-registration:
``design/openems_2504_detuning_ladder_2026-11-09.md``.

Etiquette: one solve at a time, each under ``/tmp/silkroute-openems.lock``
(taken per solve, never held between), and before every solve the script
waits out the nightly 13:00Z–17:30Z window and the live ``openems-solver``
job (``ci_solver_job.solver_job_busy``). Results are rewritten after every
solve (valid JSON throughout) and a finished row is skipped on re-run, so an
interrupted run resumes. Pre-registration: ``design/openems_2412_lossy_floor_2026-11-08.md``.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import json
import shutil
import sys
import time
from pathlib import Path

LOCK = "/tmp/silkroute-openems.lock"
ROOT = Path(__file__).resolve().parents[2]
SIGMA = 5.8e7
TAN_DELTAS = (0.01, 0.02, 0.03)
#: SR-2504's detuning ladder, in solve order: short side first (the half the
#: one arm x 0.70 sample sits on), then the over-long side.
LADDER_SCALES = (0.80, 0.90, 0.85, 0.95, 1.10, 1.05)

#: The seven distinct recorded geometries, by the run directory that holds
#: their ``*.ifa_result.json``. ``kind`` is the pre-registered class.
BOARDS = {
    "ble": ("antenna_ifa_ble/20261026_185229Z_default_091b7cc8_gk2e902w", "good"),
    "wifi_dual": ("antenna_ifa_wifi_dual/20261027_010318Z", "good"),
    "lte_mid": ("antenna_ifa_lte_mid/20261027_015859Z", "good"),
    "wifi5": ("antenna_ifa_wifi5/20261026_212437Z", "good"),
    "lora_2l_a8": ("antenna_ifa_lora_915/20261026_220057Z", "good"),
    "lora_4l": ("antenna_ifa_lora_915/20261027_051914Z", "poor"),
    "lte_low": ("antenna_ifa_lte_low/20261027_032652Z", "poor"),
}


def _result_file(board: str) -> Path:
    prefix, _ = BOARDS[board]
    fam, run = prefix.split("/")
    hits = sorted((ROOT / "evals/examples" / fam).glob(f"{run}*/workdir/*.ifa_result.json"))
    if board == "lora_2l_a8":      # the run holds two results; the a8 fold is the matched one
        hits = [h for h in hits
                if json.load(open(h))["result"]["best"]["layout"]["meander"]["amplitude_mm"] == 8.0]
    if len(hits) != 1:
        raise SystemExit(f"{board}: expected one result under {prefix}, got {hits}")
    return hits[0]


def replay_kwargs(board: str) -> tuple[dict, dict]:
    """``simulate_ifa`` kwargs that rebuild the recorded ``best`` exactly, and
    the recorded figures to check the 0.02 replay against."""
    path = _result_file(board)
    best = json.load(open(path))["result"]["best"]
    s, d, lay = best["setup"], best["dims"], best["layout"]
    gx0, gy0, gx1, gy1 = lay["ground"]
    kw = {"f0_hz": s["f0_hz"], "eps_r": s["eps_r"], "h_mm": s["h_mm"],
          "height_mm": d["height_mm"], "trace_width_mm": d["trace_width_mm"],
          "arm_mm": d["arm_mm"], "gnd_width_mm": gx1 - gx0, "gnd_len_mm": gy1 - gy0,
          "res_fine_mm": s["res_fine_mm"], "lambda_frac": s["lambda0_mm"] / s["res_bg_mm"],
          "mesher": s["mesher"], "dielectric_model": "constant_kappa",
          "copper_conductivity_s_per_m": SIGMA}
    if lay.get("meander"):
        kw["meander"] = {"n_limbs": lay["meander"]["n_limbs"],
                         "amplitude_mm": lay["meander"]["amplitude_mm"]}
        kw["feed_arc_mm"] = lay["feed_arc_mm"]
    else:
        kw["feed_frac"] = d["feed_offset_mm"] / d["arm_mm"]
    rec = {"source": str(path.relative_to(ROOT)),
           "eta_rad": best["metrics"]["radiation_efficiency"],
           "s11_at_f0_db": best["resonance"]["s11_at_f0_db"],
           "detuning_pct": best["resonance"]["detuning_pct"],
           "r_at_res_ohm": best["resonance"].get("r_at_res_ohm"),
           "cells": s["cells"]}
    return kw, rec


def plan() -> list[dict]:
    """Every row, cheapest board first (cells x timesteps of the record)."""
    def tan_rows(boards):
        out = []
        for b in boards:
            for td in TAN_DELTAS:
                if b == "lte_mid" and td == 0.02:
                    continue       # 5.7 M cells: the record IS the 0.02 point
                out.append({"id": f"{b}@{td}", "board": b, "kind": BOARDS[b][1],
                            "loss_tangent": td, "mod": None})
        return out
    # Deliberately broken (pre-registered: every one of these should FAIL).
    broken = [
        {"id": "ble@0.10", "board": "ble", "kind": "broken", "loss_tangent": 0.10,
         "mod": "laminate tan d 0.10 (5x FR-4)"},
        {"id": "lora_2l_a8@0.10", "board": "lora_2l_a8", "kind": "broken",
         "loss_tangent": 0.10, "mod": "laminate tan d 0.10 (5x FR-4)"},
        {"id": "ble_detuned@0.02", "board": "ble", "kind": "broken", "loss_tangent": 0.02,
         "mod": "arm x 0.70 (resonance ~+30 % above f0)", "arm_scale": 0.70},
        {"id": "ble_shorted_feed@0.02", "board": "ble", "kind": "broken",
         "loss_tangent": 0.02, "mod": "feed tap at the 0.2 mm minimum gap from the short",
         "feed_gap_mm": 0.21},
    ]
    # Cheapest first; the two big gate-mesh boards last.
    rows = (tan_rows(["lora_4l", "lte_low", "lora_2l_a8", "wifi5", "ble"]) + broken
            + tan_rows(["wifi_dual", "lte_mid"]))
    return rows


def ladder_plan() -> list[dict]:
    """SR-2504: BLE @ tan d 0.02 with the arm scaled — same base as
    ``ble_detuned@0.02`` (arm x 0.70) in the SR-2412 rows."""
    return [{"id": f"ble_arm{sc:.2f}@0.02", "board": "ble", "kind": "ladder",
             "loss_tangent": 0.02, "mod": f"arm x {sc:.2f}", "arm_scale": sc}
            for sc in LADDER_SCALES]


def in_window(now=None) -> bool:
    now = now or _dt.datetime.now(_dt.timezone.utc)
    return (13, 0) <= (now.hour, now.minute) < (17, 30)


def wait_for_solver_slot() -> None:
    sys.path.insert(0, str(ROOT / "kicad_mcp"))
    from kicad_mcp.ci_solver_job import solver_job_busy
    noted = False
    while in_window() or solver_job_busy():
        if not noted:
            print(f"[{_now()}] waiting: nightly window / solver job "
                  f"({solver_job_busy() or 'clock window'})", flush=True)
            noted = True
        time.sleep(60)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run_row(row: dict, sim_root: Path) -> dict:
    from kicad_mcp.openems.ifa_sim import simulate_ifa
    kw, rec = replay_kwargs(row["board"])
    kw["loss_tangent"] = row["loss_tangent"]
    if row.get("arm_scale"):
        kw["arm_mm"] = round(kw["arm_mm"] * row["arm_scale"], 4)
    if row.get("feed_gap_mm") is not None:
        kw.pop("feed_arc_mm", None)
        kw["feed_frac"] = (kw["trace_width_mm"] + row["feed_gap_mm"]) / kw["arm_mm"]
    sim = sim_root / row["id"].replace("@", "_")
    if sim.exists():
        shutil.rmtree(sim)
    wait_for_solver_slot()
    with open(LOCK, "w") as lk:
        t_wait = time.time()
        fcntl.flock(lk, fcntl.LOCK_EX)
        waited = time.time() - t_wait
        t0 = time.time()
        try:
            r = simulate_ifa(sim_dir=str(sim), **kw)
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)
    wall = time.time() - t0
    out = {**row, "kwargs": kw, "recorded": rec, "wall_s": round(wall, 1),
           "lock_wait_s": round(waited, 1), "finished_at": _now(), "ok": r.get("ok")}
    if not r.get("ok"):
        out["error"] = r.get("error")
        return out
    res, m = r["resonance"], r["metrics"]
    eff = next(c for c in r["control"]["checks"] if c["name"].startswith("radiation_efficiency"))
    out.update({
        "eta_rad": m.get("radiation_efficiency"),
        "mismatch_efficiency": m.get("mismatch_efficiency"),
        "total_efficiency": m.get("total_efficiency"),
        "directivity_dbi": m.get("directivity_dbi"),
        "s11_at_f0_db": res.get("s11_at_f0_db"), "f_res_hz": res.get("f_res_hz"),
        "detuning_pct": res.get("detuning_pct"), "r_at_res_ohm": res.get("r_at_res_ohm"),
        "z_at_f0_ohm": res.get("z_at_f0_ohm"), "bw_10db_hz": res.get("bw_10db_hz"),
        "efficiency_check": eff, "control_passed": r["control"]["passed"],
        "failed_checks": [c["name"] for c in r["control"]["checks"] if not c["pass"]],
        "cells": r["setup"]["cells"], "engine_verdict": r["engine_health"].get("verdict"),
        "run_timesteps": r["engine_health"].get("run_timesteps"),
        })
    shutil.rmtree(sim, ignore_errors=True)    # 100-200 MB of dumps per solve
    return out


def _with_rig_break(sink: dict):
    """Wrap ``ifa_sim._ifa_farfield`` so the SAME recorded near field is also
    transformed with the SR-583 rig break — the phase centre in MILLIMETRES
    (``farfield.MM_TO_M`` skipped), which inverts the NF2FF box normals. The
    real metrics are returned untouched; the broken ones land in ``sink``. No
    extra solve: CalcNF2FF re-reads the dumps the solve already wrote."""
    from kicad_mcp.openems import ifa_sim
    from kicad_mcp.openems.farfield import farfield_metrics
    import numpy as np
    orig = ifa_sim._ifa_farfield

    def wrapped(nf2ff, port, path, *, f0_hz, s11, p_inc, centre, n_theta, n_phi,
                verbose, **kw):
        out = orig(nf2ff, port, path, f0_hz=f0_hz, s11=s11, p_inc=p_inc,
                   centre=centre, n_theta=n_theta, n_phi=n_phi, verbose=verbose, **kw)
        try:
            ff = nf2ff.CalcNF2FF(path, np.array([f0_hz]), np.linspace(0, 180, n_theta),
                                 np.linspace(0, 360, n_phi), center=list(centre),
                                 verbose=verbose, outfile="nf2ff_mm_centre.h5")
            sink["metrics"] = farfield_metrics(ff, freq_index=0, p_incident_w=p_inc,
                                               s11_lin=s11)
            sink["prad_w"] = float(np.asarray(ff.Prad).ravel()[0])
        except Exception as exc:          # recorded, not hidden
            sink["error"] = f"{type(exc).__name__}: {exc}"
        return out
    return orig, wrapped


def rig_break_row(base: dict, sink: dict) -> dict:
    m = sink.get("metrics") or {}
    return {"id": "ble_rig_break_nf2ff_mm@0.02", "board": "ble", "kind": "broken",
            "loss_tangent": 0.02, "mod": "NF2FF phase centre in mm, not m (SR-583)",
            "solve": "re-transform of " + base["id"] + "'s near field (no solve)",
            "ok": "error" not in sink and bool(m), "error": sink.get("error"),
            "eta_rad": m.get("radiation_efficiency"), "prad_w": sink.get("prad_w"),
            "directivity_dbi": m.get("directivity_dbi"),
            "s11_at_f0_db": base.get("s11_at_f0_db"), "wall_s": 0.0}


def _finite(o):
    """Strict JSON: a non-finite float (the rig break's -inf dBi) is ``None``."""
    if isinstance(o, float) and (o != o or o in (float("inf"), float("-inf"))):
        return None
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_finite(v) for v in o]
    return o


def save(path: Path, rows: list[dict]) -> None:
    rows = _finite(rows)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"schema": "kicad_mcp.openems_2412/1",
                               "floor_under_test": 0.40, "copper_sigma": SIGMA,
                               "dielectric_model": "constant_kappa",
                               "rows": rows}, indent=1))
    tmp.replace(path)


def report(rows: list[dict]) -> None:
    print(f"{'id':32s} {'kind':6s} {'eta':>6s} {'rec':>6s} {'S11f0':>7s} "
          f"{'det%':>6s} {'R':>6s} {'wall':>6s}  pass@0.40")
    for r in rows:
        rec = (r.get("recorded") or {}).get("eta_rad") if r.get("loss_tangent") == 0.02 \
            and not r.get("mod") else None
        f = lambda v, p=3: "-" if v is None else f"{v:.{p}f}"  # noqa: E731
        print(f"{r['id']:32s} {r['kind']:6s} {f(r.get('eta_rad')):>6s} {f(rec):>6s} "
              f"{f(r.get('s11_at_f0_db'), 2):>7s} {f(r.get('detuning_pct'), 2):>6s} "
              f"{f(r.get('r_at_res_ohm'), 1):>6s} {f(r.get('wall_s'), 0):>6s}  "
              f"{(r.get('eta_rad') or -1) >= 0.40}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--sim-dir", required=True)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--ladder", action="store_true",
                    help="SR-2504 BLE detuning ladder (LADDER_SCALES) instead of the SR-2412 plan")
    args = ap.parse_args()
    out = Path(args.out)
    rows = json.load(open(out))["rows"] if out.exists() else []
    if args.report:
        report(rows)
        return 0
    done = {r["id"] for r in rows if r.get("ok")}
    rows = [r for r in rows if r.get("ok")]
    sim_root = Path(args.sim_dir)
    sim_root.mkdir(parents=True, exist_ok=True)
    for row in (ladder_plan() if args.ladder else plan()):
        if row["id"] in done or (args.only and row["id"] not in args.only):
            continue
        print(f"[{_now()}] {row['id']} ...", flush=True)
        sink: dict = {}
        if row["id"] == "ble@0.02":
            from kicad_mcp.openems import ifa_sim
            orig, ifa_sim._ifa_farfield = _with_rig_break(sink)
        try:
            r = run_row(row, sim_root)
        finally:
            if row["id"] == "ble@0.02":
                ifa_sim._ifa_farfield = orig
        rows.append(r)
        if sink and r.get("ok"):
            rows = [x for x in rows if not x["id"].startswith("ble_rig_break")]
            rows.append(rig_break_row(r, sink))
        save(out, rows)
        print(f"[{_now()}]   eta={r.get('eta_rad')} s11={r.get('s11_at_f0_db')} "
              f"det={r.get('detuning_pct')} wall={r.get('wall_s')} s {r.get('error') or ''}",
              flush=True)
    report(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
