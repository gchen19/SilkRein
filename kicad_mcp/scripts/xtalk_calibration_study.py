#!/usr/bin/env python
"""Issue SR-91 — NEXT/FEXT calibration study driver (openEMS solver runs).

Sweeps the coupled-microstrip grid in ``kicad_mcp.openems.xtalk.DEFAULT_GRID``,
runs the 4-port FDTD per point, extracts the NEXT/FEXT peaks, and fits the
IPC-2141A ``k = A·e^(−B·s/h)`` terms.  Results are appended to the output JSON
after **every** point (crash-safe; re-running skips completed points), so the
study can be interrupted and resumed around box load.

Box-load discipline: with ``--wait-quiet`` (default ON) the script polls before
each solver launch until no ``pytest ... -n 8`` gate train is running AND the
1-minute load average is below ``--load-max`` (default 8.0).  Run the whole
thing under ``nice -n 10``.

Usage (from kicad_mcp/, project venv, PYTHONPATH set):
    nice -n 10 .venv/bin/python scripts/xtalk_calibration_study.py \
        --out design/data/openems_xtalk_calibration.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from kicad_mcp.openems.xtalk import (
    DEFAULT_GRID, emit_coupled_pair_pcb, fit_coupling_ab,
    coupling_model_errors, run_calibration_point,
)
from kicad_mcp.scratch_dir import out_dir_or_scratch

SHIPPED_A, SHIPPED_B = 0.48, 0.96  # impedance._MS_COUPLING_A/_MS_COUPLING_B


def _point_id(p: dict) -> str:
    return f"w{p['width_mm']}_s{p['gap_mm']}_h{p['h_mm']}"


def box_is_quiet(load_max: float) -> tuple[bool, str]:
    """True when no xdist gate train is running and 1-min load < load_max."""
    try:
        pg = subprocess.run(["pgrep", "-f", "pytest.*-n 8"],
                            capture_output=True, text=True)
        train = pg.returncode == 0
    except OSError:
        train = False
    load1 = float(Path("/proc/loadavg").read_text().split()[0])
    ok = (not train) and load1 < load_max
    return ok, f"gate_train={'YES' if train else 'no'} load1={load1:.1f}"


def wait_quiet(load_max: float, poll_s: float = 60.0) -> None:
    while True:
        ok, status = box_is_quiet(load_max)
        if ok:
            print(f"[box] quiet ({status}) — proceeding", flush=True)
            return
        print(f"[box] busy ({status}) — sleeping {poll_s:.0f}s", flush=True)
        time.sleep(poll_s)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", required=True, type=Path,
                    help="results JSON (appended per point; resumable)")
    ap.add_argument("--work-dir", type=Path, default=None,
                    help="where fixture boards + sim dirs go; yours, kept "
                         "(default: a scratch dir removed on exit)")
    ap.add_argument("--keep-work-dir", action="store_true",
                    help="keep the fallback work dir (field dumps are GB-scale; "
                         "the results JSON is --out and is never in here)")
    ap.add_argument("--load-max", type=float, default=8.0)
    ap.add_argument("--no-wait-quiet", action="store_true",
                    help="skip the box-load gate (solo-box use only)")
    ap.add_argument("--f-max-ghz", type=float, default=10.0)
    ap.add_argument("--nr-timesteps", type=int, default=40000)
    ap.add_argument("--n-freq", type=int, default=401)
    args = ap.parse_args()

    # The per-point sim dirs under `work` are openEMS field dumps — the largest
    # single leak this repo has (SR-867/SR-885). The study's artifact is --out.
    work = out_dir_or_scratch(args.work_dir, prefix="iss91_xtalk_",
                              keep=args.keep_work_dir or None)
    print(f"[work] {work}", flush=True)

    results: dict = {"points": {}, "meta": {
        "f_max_hz": args.f_max_ghz * 1e9,
        "nr_timesteps": args.nr_timesteps,
        "n_freq": args.n_freq,
        "shipped_A": SHIPPED_A, "shipped_B": SHIPPED_B,
    }}
    if args.out.is_file():
        results = json.loads(args.out.read_text())
        print(f"[resume] {len(results['points'])} completed points in {args.out}")
    args.out.parent.mkdir(parents=True, exist_ok=True)

    for p in DEFAULT_GRID:
        pid = _point_id(p)
        if pid in results["points"] and results["points"][pid].get("ok"):
            print(f"[skip] {pid} already done")
            continue
        if not args.no_wait_quiet:
            wait_quiet(args.load_max)

        pcb = work / f"{pid}.kicad_pcb"
        emit_coupled_pair_pcb(pcb, **p)
        print(f"[run ] {pid} ...", flush=True)
        t0 = time.monotonic()
        r = run_calibration_point(
            pcb,
            f_max_hz=args.f_max_ghz * 1e9,
            nr_timesteps=args.nr_timesteps,
            n_freq=args.n_freq,
            sim_dir=str(work / f"sim_{pid}"),
        )
        wall = time.monotonic() - t0
        r["wall_s"] = round(wall, 1)
        r["params"] = p
        results["points"][pid] = r
        args.out.write_text(json.dumps(results, indent=2) + "\n")
        if r.get("ok"):
            print(f"[done] {pid}  wall={wall:.0f}s  s/h={r['s_over_h']}  "
                  f"k_analytic={r['k_analytic']:.4f}  k_fdtd={r['k_fdtd']:.4f}  "
                  f"FEXT_peak={r['peaks']['fext_peak_db']:.1f} dB  "
                  f"recip={r['validation']['reciprocity_max_db']:.2f} dB",
                  flush=True)
        else:
            print(f"[FAIL] {pid}  wall={wall:.0f}s  {r.get('error')}", flush=True)

    # ---- fit + before/after table ----------------------------------------
    done = [r for r in results["points"].values() if r.get("ok")]
    if len(done) >= 2:
        xs = [r["s_over_h"] for r in done]
        ks = [r["k_fdtd"] for r in done]
        fit = fit_coupling_ab(xs, ks)
        before = coupling_model_errors(xs, ks, a=SHIPPED_A, b=SHIPPED_B)
        after = coupling_model_errors(xs, ks, a=fit["A"], b=fit["B"])
        results["fit"] = fit
        results["errors_before"] = before
        results["errors_after"] = after
        args.out.write_text(json.dumps(results, indent=2) + "\n")

        print("\n=== calibration summary ===")
        print(f"shipped  A={SHIPPED_A} B={SHIPPED_B}  "
              f"mean|rel err|={before['mean_abs_rel_err']:.1%}  "
              f"max={before['max_abs_rel_err']:.1%}")
        print(f"fitted   A={fit['A']} B={fit['B']}  "
              f"mean|rel err|={after['mean_abs_rel_err']:.1%}  "
              f"max={after['max_abs_rel_err']:.1%}  "
              f"rms_log_resid={fit['rms_log_residual']}")
        hdr = f"{'point':<18}{'s/h':>5}{'k_fdtd':>9}{'k_ipc':>9}{'k_fit':>9}{'FEXT_dB':>9}{'wall_s':>8}"
        print(hdr)
        for r, kb, ka in zip(done, before["k_model"], after["k_model"]):
            print(f"{_point_id(r['params']):<18}{r['s_over_h']:>5.2f}"
                  f"{r['k_fdtd']:>9.4f}{kb:>9.4f}{ka:>9.4f}"
                  f"{r['peaks']['fext_peak_db']:>9.1f}{r['wall_s']:>8.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
