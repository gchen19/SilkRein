#!/usr/bin/env python
"""SR-2192 part 3 — which knob moves the IFA's SERIES REACTANCE at resonance?

The 2026-10-21 eval's A board (BLE, 2.44175 GHz, 0.6 mm trace on 1.6 mm FR4,
20 × 35 mm counterpoise) tuned onto f0 and sat at Z = 50 + j35 Ω: −9.66 dB,
no −10 dB band. ``tune_tap`` drove R 46 → 50 Ω and left X at +35 Ω. The only
lever that moved X in the eval was the trace width, which is also the mesh
cell (SR-2189). This sweep measures the two geometric knobs the plan named —
``height_mm`` (the short-to-arm gap) and ``feed_frac`` — one at a time, each
point re-tuned onto f0 by the arm-only loop so the reactance read is the
residual AT resonance, not a detuning artefact; and for every point it
computes the series element at the port that would cancel X (pure
arithmetic on the recorded sweep, ``ifa_coverage.with_series_element``) and
the BLE coverage before and after it.

    PYTHONPATH=kicad_mcp python kicad_mcp/scripts/openems_2192_x_sweep.py \\
        --out <results.json> --sim-dir <scratch> \\
        [--heights 5 3 4 6 8 10] [--feeds 0.10 0.15 0.20 0.30 0.35 0.45] \\
        [--max-iter 3] [--report]

Results are written after EVERY point (the file is valid JSON throughout),
so a run cut short still reports what it measured. ``--report`` re-reads a
results file and prints the tables and the verdict without solving. Same
lock and nightly-window rules as the SR-2223 scripts: the whole run holds
``/tmp/silkroute-openems.lock`` and refuses to start inside 13:00Z–17:30Z.
~36 solves of ~210 k cells: 1–2 h of engine time on a loaded box.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import json
import sys
import time
from itertools import pairwise
from pathlib import Path

LOCK = "/tmp/silkroute-openems.lock"
BLE = (2.4e9, 2.4835e9)
BAR_DB = -10.0

#: The eval's A board, verbatim (results/A_ble_2g4/notes.md, run 1).
A_BOARD = {
    "f0_hz": 2.44175e9, "eps_r": 4.4, "h_mm": 1.6, "trace_width_mm": 0.6,
    "gnd_width_mm": 35.0, "gnd_len_mm": 20.0, "loss_tangent": 0.02,
    "copper_conductivity_s_per_m": 5.8e7, "dielectric_model": "constant_kappa",
}


def refuse_in_nightly_window() -> None:
    now = _dt.datetime.now(_dt.timezone.utc)
    if (now.hour, now.minute) >= (13, 0) and (now.hour, now.minute) < (17, 30):
        sys.exit("refusing: inside the nightly openems-solver window (13:00Z-17:30Z)")


def _x_at(trace: dict, f_hz: float) -> tuple[float, float]:
    import numpy as np
    f = np.asarray(trace["f_hz"])
    k = int(np.argmin(np.abs(f - f_hz)))
    return float(trace["re_z_ohm"][k]), float(trace["im_z_ohm"][k])


def one_point(*, knob: str, value: float, height_mm: float, feed_frac: float,
              max_iter: int, sim_dir: str | None) -> dict:
    """Tune the arm onto f0 at this (height, feed) and read the reactance."""
    from kicad_mcp.openems.ifa_coverage import (
        band_coverage,
        series_element_for_x,
        with_series_element,
    )
    from kicad_mcp.openems.ifa_geometry import prune_sim_dirs
    from kicad_mcp.openems.ifa_tune import tune_ifa

    t0 = time.time()
    row: dict = {"knob": knob, "value": value, "height_mm": height_mm,
                 "feed_frac": feed_frac}
    try:
        t = tune_ifa(max_iter=max_iter, tol_pct=1.0, tune_tap=False,
                     height_mm=height_mm, feed_frac=feed_frac,
                     band_trace=True, band_hz=BLE, s11_max_db=BAR_DB,
                     sim_dir=sim_dir, **A_BOARD)
    except (RuntimeError, ValueError, OSError) as exc:
        return {**row, "ok": False, "error": str(exc), "wall_s": round(time.time() - t0)}
    row["wall_s"] = round(time.time() - t0)
    if not t.get("ok") or not t.get("best"):
        return {**row, "ok": False, "error": t.get("error"), "history": t.get("history")}
    best = t["best"]
    res = best["resonance"]
    trace = res.get("band_trace") or {}
    f0 = A_BOARD["f0_hz"]
    _r_res, x_res = _x_at(trace, res["f_res_hz"]) if trace else (None, None)
    row.update({
        "ok": True, "solves": t["solves"], "converged": t["converged"],
        "stop_reason": t.get("stop_reason"),
        "arm_mm": best["dims"]["arm_mm"],
        "f_res_hz": res["f_res_hz"], "detuning_pct": res["detuning_pct"],
        "f_res_from": res.get("f_res_from"),
        "s11_at_f0_db": res["s11_at_f0_db"], "s11_min_db": res["s11_min_db"],
        "z_at_f0_ohm": res.get("z_at_f0_ohm"),
        "r_at_res_ohm": res.get("r_at_res_ohm"), "x_at_res_ohm": x_res,
        "bw_10db_hz": res.get("bw_10db_hz"),
        "coverage": res.get("coverage"),
        "cells": (best.get("setup") or {}).get("cells"),
        "res_fine_mm": (best.get("setup") or {}).get("res_fine_mm"),
        "engine_health": (best.get("engine_health") or {}).get("verdict"),
        "control_passed": (best.get("control") or {}).get("passed"),
        "scaling_law_ok": (t.get("scaling_law") or {}).get("ok"),
        "mesh_bias": t.get("mesh_bias"),
    })
    if trace:
        _r0, x0 = _x_at(trace, f0)
        el = series_element_for_x(f0, x0)
        row["series_cancel"] = {k: el.get(k) for k in ("kind", "value", "unit", "x_ohm", "note")}
        if el.get("kind"):
            after = with_series_element(trace["f_hz"], trace["re_z_ohm"],
                                        trace["im_z_ohm"], kind=el["kind"],
                                        value=el["value"])
            cov = band_coverage(after["f_hz"], after["s11_db"], bar_db=BAR_DB,
                                band_hz=BLE, f0_hz=f0)
            k0 = int(min(range(len(after["f_hz"])),
                         key=lambda i: abs(after["f_hz"][i] - f0)))
            row["series_cancel"]["coverage_after"] = cov
            row["series_cancel"]["s11_at_f0_after_db"] = round(float(after["s11_db"][k0]), 2)
    if sim_dir:
        prune_sim_dirs(t, "none")
    return row


def _fmt(v, nd=1):
    return "—" if v is None else f"{v:.{nd}f}"


def report(doc: dict) -> str:
    """Tables per knob plus the verdict: the slope of X at f0 per unit of
    each knob, and whether a series C alone covers BLE at −10 dB."""
    out = []
    for knob in ("height_mm", "feed_frac"):
        rows = [r for r in doc["rows"] if r.get("knob") == knob and r.get("ok")]
        if not rows:
            continue
        out.append(f"\n**{knob}** (the other knob at its control value)\n")
        out.append("| value | arm (mm) | f_res (MHz) | det % | Z at f0 (Ω) | X at res (Ω) "
                   "| |S11| f0 (dB) | BLE covered | series cancel | covered after "
                   "| |S11| f0 after | solves | health |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in sorted(rows, key=lambda r: r["value"]):
            z = r.get("z_at_f0_ohm") or [None, None]
            cov = r.get("coverage") or {}
            sc = r.get("series_cancel") or {}
            ca = sc.get("coverage_after") or {}
            sign = "+" if (z[1] or 0) >= 0 else ""
            out.append(
                f"| {r['value']:g} | {_fmt(r.get('arm_mm'), 2)} | {_fmt(r['f_res_hz'] / 1e6)} "
                f"| {_fmt(r.get('detuning_pct'), 2)} | {_fmt(z[0])} {sign}{_fmt(z[1])}j "
                f"| {_fmt(r.get('x_at_res_ohm'))} | {_fmt(r.get('s11_at_f0_db'), 2)} "
                f"| {_fmt((cov.get('covered_frac') or 0) * 100, 0)} % | {sc.get('note', '—')} "
                f"| {_fmt((ca.get('covered_frac') or 0) * 100, 0)} % "
                f"| {_fmt(sc.get('s11_at_f0_after_db'), 2)} | {r.get('solves')} "
                f"| {r.get('engine_health')} |")
        xs = [(r["value"], (r.get("z_at_f0_ohm") or [None, None])[1]) for r in rows
              if (r.get("z_at_f0_ohm") or [None, None])[1] is not None]
        if len(xs) >= 2:
            xs.sort()
            (v0, x0), (v1, x1) = xs[0], xs[-1]
            slope = (x1 - x0) / (v1 - v0) if v1 != v0 else float("nan")
            unit = "mm" if knob == "height_mm" else "of the arm"
            steps = [b[1] - a[1] for a, b in pairwise(xs)]
            mono = all(d >= 0 for d in steps) or all(d <= 0 for d in steps)
            out.append(f"\nX at f0 moved {x0:+.1f} → {x1:+.1f} Ω over {knob} {v0:g} → {v1:g}: "
                       f"**{slope:+.1f} Ω per {unit}**"
                       + (" (monotonic)" if mono else " (NOT monotonic)"))
        # X AT THE DIP is the quantity the arm cannot fix; at f0 a detuned
        # solve adds its slope to it (MEASURED 2026-10-26: at f0 neither knob
        # was monotonic, at the dip both were).
        xr = sorted((r["value"], r["x_at_res_ohm"]) for r in rows
                    if r.get("x_at_res_ohm") is not None
                    and r.get("f_res_from") == "s11_minimum")
        if len(xr) >= 2:
            steps = [b[1] - a[1] for a, b in pairwise(xr)]
            mono = all(d >= 0 for d in steps) or all(d <= 0 for d in steps)
            out.append("X at the dip (s11_minimum rows only): "
                       + " → ".join(f"{x:+.1f}" for _v, x in xr)
                       + f" Ω over {knob} {xr[0][0]:g} → {xr[-1][0]:g}: "
                       f"**{(xr[-1][1] - xr[0][1]) / (xr[-1][0] - xr[0][0]):+.1f} Ω per {unit}**"
                       + (" (monotonic)" if mono else " (NOT monotonic)"))
    ctrl = next((r for r in doc["rows"] if r.get("ok") and r.get("knob") == "height_mm"
                 and abs(r["value"] - 5.0) < 1e-9), None)
    if ctrl and ctrl.get("series_cancel"):
        sc = ctrl["series_cancel"]
        ca = sc.get("coverage_after") or {}
        out.append(f"\nControl (height 5, feed 0.25): Z at f0 {ctrl.get('z_at_f0_ohm')} Ω; "
                   f"a series {sc.get('note')} at the port would read "
                   f"{sc.get('s11_at_f0_after_db')} dB at f0 and cover "
                   f"{(ca.get('covered_frac') or 0) * 100:.0f} % of BLE at -10 dB "
                   f"(worst {ca.get('worst_db')} dB).")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--sim-dir", default=None)
    ap.add_argument("--heights", type=float, nargs="+", default=[5.0, 3.0, 4.0, 6.0, 8.0, 10.0])
    ap.add_argument("--feeds", type=float, nargs="+", default=[0.10, 0.15, 0.20, 0.30, 0.35, 0.45])
    ap.add_argument("--max-iter", type=int, default=3)
    ap.add_argument("--report", action="store_true", help="print the tables from --out; no solve")
    ap.add_argument("--no-window-check", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    if args.report:
        print(report(json.loads(out.read_text())))
        return 0
    if not args.no_window_check:
        refuse_in_nightly_window()
    doc: dict = {"issue": 2192, "board": A_BOARD, "band_hz": list(BLE), "bar_db": BAR_DB,
                 "control": {"height_mm": 5.0, "feed_frac": 0.25},
                 "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "rows": []}
    if out.exists():
        prev = json.loads(out.read_text())
        doc["rows"] = [r for r in prev.get("rows", []) if r.get("ok")]
        print(f"resuming: {len(doc['rows'])} points already measured", flush=True)
    done = {(r["knob"], r["value"]) for r in doc["rows"]}
    plan = [("height_mm", h, h, 0.25) for h in args.heights] + [
        ("feed_frac", ff, 5.0, ff) for ff in args.feeds]
    with open(LOCK, "w") as lk:
        print("waiting for the openEMS lock", flush=True)
        fcntl.flock(lk, fcntl.LOCK_EX)
        print("lock taken", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), flush=True)
        for knob, value, height, feed in plan:
            if (knob, value) in done:
                continue
            sd = (f"{args.sim_dir}/{knob}_{value:g}" if args.sim_dir else None)
            print(f"[{time.strftime('%H:%M:%SZ', time.gmtime())}] {knob}={value:g} "
                  f"(height {height:g}, feed {feed:g})", flush=True)
            row = one_point(knob=knob, value=value, height_mm=height, feed_frac=feed,
                            max_iter=args.max_iter, sim_dir=sd)
            doc["rows"].append(row)
            doc["updated"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            out.write_text(json.dumps(doc, indent=1, default=str))
            z = row.get("z_at_f0_ohm")
            print(f"   -> ok={row.get('ok')} solves={row.get('solves')} Z(f0)={z} "
                  f"|S11|={row.get('s11_at_f0_db')} dB wall={row.get('wall_s')} s "
                  f"{row.get('error') or ''}", flush=True)
    doc["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    out.write_text(json.dumps(doc, indent=1, default=str))
    print(report(doc))
    return 0 if all(r.get("ok") for r in doc["rows"]) else 1


if __name__ == "__main__":
    sys.exit(main())
