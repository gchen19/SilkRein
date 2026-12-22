#!/usr/bin/env python
"""#515 — what does the arm height do to X at the dip near 1.94 GHz?

The IFA tuner's first height step uses a prior slope measured at 2.44 GHz.
This sweep measures the slope on antenna eval round 10's LTE mid board
(#426, scenario C) two ways from its 12 mm, 28.40 mm arm solve:

- ``held``: the arm stays at 28.4001 mm, so only the height moves;
- ``comp``: the arm goes to ``arm - dh``, the step the tuner takes.

``feed_frac`` is 0.25 throughout, as in the tuner. The rigs: ``coarse`` (the
mesh the tuner steps on), ``verdict`` (the polish/gate mesh, 0.3679 mm cell)
and two finer cells of the coarse rig, which say how much of a slope is mesh.

    cd kicad_mcp && PYTHONPATH=$PWD .venv/bin/python \\
        scripts/openems_515_dxdh_lte_mid.py --out <results.json> \\
        --sim-dir <scratch> --plan coarse|verdict

``--plan round9`` repeats round 9's height step (1.0 mm trace) on three cells;
give it its own ``--out``.

X is recorded at the dip and at two fixed frequencies, off the retained
sweep. The solves run under ``/tmp/silkroute-openems.lock`` and the file is
written after every one, so a cut run resumes. A solve that could run into
13:00Z-17:30Z (the nightly solver lane) is not started. ``--report`` prints
the tables from ``--out`` without solving.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import json
import sys
import time
from pathlib import Path

import numpy as np

LOCK = "/tmp/silkroute-openems.lock"
F0 = 1.94e9
BAND = (1.71e9, 2.17e9)
FEED = 0.25
#: Where each board's sweep starts: (trace width, height, arm) in mm. Round 9's
#: board is round 10's with a 1.0 mm trace; its own step read -1.22 ohm/mm.
STARTS = {"round10": (1.5, 12.0, 28.4001), "round9": (1.0, 10.0, 28.8925)}
#: Round 10 C's call, verbatim.
BOARD = {
    "f0_hz": F0, "eps_r": 4.4, "h_mm": 1.6,
    "gnd_width_mm": 40.0, "gnd_len_mm": 65.0, "antenna_depth_max_mm": 15.0,
    "loss_tangent": 0.02, "copper_conductivity_s_per_m": 5.8e7,
    "copper_thickness_mm": 0.035, "band_hz": BAND, "s11_max_db": -6.0,
}
GEOMETRIES = [(12.0, "ref"), (13.0, "comp"), (13.0, "held"), (10.0, "comp"),
              (10.0, "held")]
#: (rig, cell in mm or None for that rig's own, height, arm mode)
PLANS = {
    "coarse": [("coarse", c, h, m) for c in (None, 1.2, 1.0)
               for h, m in GEOMETRIES],
    # 12 mm on the verdict cell is round 10's own archived polish solve.
    "verdict": [("verdict", None, h, m) for h, m in GEOMETRIES[1:]],
    "round9": [("coarse", c, h, m) for c in (None, 0.8, 0.65)
               for h, m in ((10.0, "ref"), (11.2411, "comp"))],
}


def in_window(now: _dt.datetime, need_min: float) -> bool:
    start = now.replace(hour=13, minute=0, second=0, microsecond=0)
    end = now.replace(hour=17, minute=30, second=0, microsecond=0)
    return now < end and now + _dt.timedelta(minutes=need_min) >= start


def mesh_kw(rig: str, cell: float | None) -> dict:
    from kicad_mcp.openems.ifa_tune import verdict_mesh_for

    from silkroute.em.openems.ifa_geometry import lambda0_mm
    if rig == "coarse":
        return {"res_fine_mm": cell} if cell else {}
    m = verdict_mesh_for(F0)
    fine = cell or m["res_fine_mm"]
    return {"mesher": "gate", "res_fine_mm": fine,
            "lambda_frac": lambda0_mm(F0) / (5.0 * fine)}


def solve(rig: str, cell: float | None, height: float, mode: str,
          start: tuple, sim_dir: str) -> dict:
    from kicad_mcp.openems.ifa_sim import simulate_ifa
    trace, h0, arm0 = start
    arm = arm0 - (height - h0) if mode == "comp" else arm0
    row = {"rig": rig, "cell_mm": cell, "height_mm": height, "mode": mode,
           "arm_mm": round(arm, 4), "feed_frac": FEED, "trace_width_mm": trace,
           "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    t0 = time.time()
    r = simulate_ifa(height_mm=height, arm_mm=arm, feed_frac=FEED, track_hz=F0,
                     band_trace=True, sim_dir=sim_dir, trace_width_mm=trace, **BOARD, **mesh_kw(rig, cell))
    row["wall_s"] = round(time.time() - t0, 1)
    if not r.get("ok"):
        return {**row, "ok": False, "error": r.get("error")}
    res, eh = r["resonance"], r.get("engine_health") or {}
    tr = res["band_trace"]
    keep = [i for i, f in enumerate(tr["f_hz"]) if 1.6e9 <= f <= 2.3e9]
    return {**row, "ok": True, "f_res_from": res["f_res_from"],
            "f_res_hz": res["f_res_hz"], "r_at_res_ohm": res["r_at_res_ohm"],
            "x_at_res_ohm": res["x_at_res_ohm"], "z_at_f0_ohm": res["z_at_f0_ohm"],
            "s11_min_db": res["s11_min_db"], "passive_ok": res.get("passive_ok"),
            "cells": r["setup"]["cells"], "res_fine_mm": r["setup"]["res_fine_mm"],
            "engine": {k: eh.get(k) for k in (
                "verdict", "final_energy_db", "reached_end_criteria", "run_timesteps",
                "excite_timesteps", "excitation_covered", "engine_mcells_per_s",
                "dropped_primitives")},
            "trace": {k: [round(float(tr[k][i]), 4) for i in keep]
                      for k in ("f_hz", "re_z_ohm", "im_z_ohm", "s11_db")}}


def dip(row: dict) -> tuple[float, float]:
    """The dip off the sweep grid: a parabola through the three lowest |S11|^2
    samples, and X there. The grid step is 7.8 MHz, so X at the grid minimum
    carries up to half a step of dX/df."""
    f, x, s = (np.asarray(row["trace"][k]) for k in ("f_hz", "im_z_ohm", "s11_db"))
    k = int(np.argmin(np.abs(f - row["f_res_hz"])))
    y0, y1, y2 = 10 ** (s[k - 1:k + 2] / 10.0)
    fd = f[k] + 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2) * (f[1] - f[0])
    return float(fd), float(np.interp(fd, f, x))


def report(doc: dict) -> str:
    out = ["| rig | cell | height | arm | mode | dip MHz | R | X grid | X dip "
           "| X 1940 | X 1850 | energy dB | verdict | s |", "|" + "---|" * 14]
    pts: dict = {}
    for r in doc["rows"]:
        if not r.get("ok"):
            out.append(f"| {r['rig']} | {r['cell_mm']} | {r['height_mm']} | FAILED {r.get('error')} |")
            continue
        if r.get("trace"):
            fd, xd = dip(r)
            x = {f: float(np.interp(f, r["trace"]["f_hz"], r["trace"]["im_z_ohm"]))
                 for f in (F0, 1.85e9)}
        else:   # the archived solve keeps its scalars only
            fd, xd, x = r["f_res_hz"], None, {F0: r["z_at_f0_ohm"][1], 1.85e9: None}
        rec = {"grid": r["x_at_res_ohm"], "dip": xd, "1940": x[F0], "1850": x[1.85e9]}
        pts[r["rig"], r["cell_mm"], r["height_mm"], r["mode"]] = rec
        n = [("—" if v is None else f"{v:+.2f}") for v in rec.values()]
        out.append(f"| {r['rig']} | {r['res_fine_mm']} | {r['height_mm']:g} | {r['arm_mm']:.2f} "
                   f"| {r['mode']} | {fd / 1e6:.1f} | {r['r_at_res_ohm']:.1f} | "
                   + " | ".join(n) + f" | {r['engine']['final_energy_db']} "
                   f"| {r['engine']['verdict']} | {r['wall_s']:.0f} |")
    out += ["", "| rig | cell | mode | heights | " + " | ".join(
        f"dX/dH {k}" for k in ("grid", "dip", "1940", "1850")) + " |", "|" + "---|" * 8]
    for rig, cell in dict.fromkeys(k[:2] for k in pts):
        for mode in ("comp", "held"):
            hs = sorted(((k[2], v) for k, v in pts.items()
                         if k[:2] == (rig, cell) and k[3] in ("ref", mode)),
                        key=lambda p: p[0])
            pairs = [(a, b) for i, a in enumerate(hs) for b in hs[i + 1:]]
            for (ha, a), (hb, b) in pairs:
                sl = [None if None in (a[k], b[k]) else (b[k] - a[k]) / (hb - ha) for k in a]
                out.append(f"| {rig} | {cell or 'own'} | {mode} | {ha:g} -> {hb:g} | " + " | ".join(
                    "—" if v is None else f"{v:+.2f}" for v in sl) + " |")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--sim-dir")
    ap.add_argument("--plan", choices=sorted(PLANS))
    ap.add_argument("--need-min", type=float, default=45.0,
                    help="minutes one solve may take, for the nightly window")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    doc = json.loads(a.out.read_text()) if a.out.exists() else {
        "issue": 515, "board": BOARD, "rows": []}
    start = STARTS["round9" if a.plan == "round9" else "round10"]
    if a.report or not a.plan:
        print(report(doc))
        return 0
    done = {(r["rig"], r["cell_mm"], r["height_mm"], r["mode"]) for r in doc["rows"] if r.get("ok")}
    # The coarse plan is minutes in all, so it holds the lock throughout; a
    # verdict solve is half an hour, so each one queues for itself.
    lk = open(LOCK, "a")
    for key in PLANS[a.plan]:
        if key in done:
            continue
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            if in_window(_dt.datetime.now(_dt.timezone.utc), a.need_min):
                print("stopping: the nightly solver window is too close")
                return 2
            print(time.strftime("%H:%M:%SZ", time.gmtime()), key, flush=True)
            tag = "_".join(str(k) for k in key)
            row = solve(*key, start=start, sim_dir=f"{a.sim_dir}/{tag}")
        finally:
            if a.plan == "verdict":
                fcntl.flock(lk, fcntl.LOCK_UN)
        doc["rows"].append(row)
        a.out.write_text(json.dumps(doc, indent=None, separators=(",", ":")) + "\n")
        print({k: v for k, v in row.items() if k != "trace"}, flush=True)
    print(report(doc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
