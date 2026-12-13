#!/usr/bin/env python
"""Issue SR-590 work item 4 — the (s/h, w/h) grid the width question needs.

The SR-91 study is a **cross, not a grid**: four points along s/h at w/h = 1.0,
plus single points at w/h = 0.5 and 2.0 that both sit at s/h = 1.0. A width
term cannot be fit from that shape, and the leave-one-out analysis in SR-590
put the worst residual exactly on the w/h = 2.0 point.

This completes it to 3 w/h x 4 s/h, adds three HELD-OUT points at ratios the
fit is not anchored on (the SR-590 enrollment bar), and a far-separation floor
control so weak coupling can be told from port-to-port leakage.

Scale invariance is relied on and was verified in SR-91 (points 1 and 7: same
(s/h, w/h) at 2x absolute size agree to 1.1%), so geometries are chosen to keep
w >= 0.2 mm rather than shrinking the trace toward the mesh floor.

Crash-safe: results are written after every point and completed points are
skipped on re-run.

Usage (from kicad_mcp/, with a python that has the openEMS bindings):
    nice -n 10 .venv/bin/python scripts/xtalk_width_study.py \
        --out design/data/openems_xtalk_width_2026-07-27.json
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from kicad_mcp.openems.xtalk import emit_coupled_pair_pcb, run_calibration_point

#: (w/h, s/h, width_mm, gap_mm, h_mm, role). Absolute dims chosen so every
#: trace stays >= 0.2 mm wide; ratios are what the model consumes.
GRID: tuple[tuple, ...] = (
    # --- the 7 SR-91 points, re-measured on the current rig (reproduction check)
    (1.0, 0.5, 0.2, 0.1, 0.2, "iss91"),
    (1.0, 1.0, 0.2, 0.2, 0.2, "iss91"),
    (1.0, 2.0, 0.2, 0.4, 0.2, "iss91"),
    (1.0, 3.0, 0.2, 0.6, 0.2, "iss91"),
    (2.0, 1.0, 0.4, 0.2, 0.2, "iss91"),
    (0.5, 1.0, 0.2, 0.4, 0.4, "iss91"),
    (1.0, 0.5, 0.4, 0.2, 0.4, "iss91"),      # scale-invariance twin of row 1
    # --- new anchors completing 3 w/h x 4 s/h
    (0.5, 0.5, 0.2, 0.2, 0.4, "anchor"),
    (0.5, 2.0, 0.2, 0.8, 0.4, "anchor"),
    (0.5, 3.0, 0.2, 1.2, 0.4, "anchor"),
    (2.0, 0.5, 0.4, 0.1, 0.2, "anchor"),
    (2.0, 2.0, 0.4, 0.4, 0.2, "anchor"),
    (2.0, 3.0, 0.4, 0.6, 0.2, "anchor"),
    # --- HELD OUT: ratios absent from the anchor set, never fitted on
    (1.5, 0.75, 0.3, 0.15, 0.2, "holdout"),
    (1.5, 1.5, 0.3, 0.3, 0.2, "holdout"),
    (0.7, 2.5, 0.28, 1.0, 0.4, "holdout"),
    # --- instrument floor: coupling here should be indistinguishable from noise
    (1.0, 10.0, 0.2, 2.0, 0.2, "floor"),
)


def point_id(w_h, s_h, w, gap, h) -> str:
    return f"wh{w_h}_sh{s_h}_w{w}_s{gap}_h{h}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--work-dir", default=None)
    args = ap.parse_args()

    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(out.read_text()) if out.exists() else {"points": {}}
    data.setdefault("points", {})
    data["meta"] = {
        "issue": 590,
        "grid": "3 w/h x 4 s/h + 3 holdout + 1 floor control",
        "f_max_hz": 10e9,
        "note": ("k_fdtd = max_f|S21|; |S21| is flat to ~0.4 dB across the band "
                 "on this fixture family, so the peak convention biases k high "
                 "by only a few percent"),
    }

    # absolute: openEMS Run() rejects a relative sim_path (it chdirs, then
    # compares against cwd) -- see simulate_coupled_lines.
    work = Path(args.work_dir or (out.parent / "_xtalk_width_work")).resolve()
    work.mkdir(parents=True, exist_ok=True)

    for w_h, s_h, w, gap, h, role in GRID:
        pid = point_id(w_h, s_h, w, gap, h)
        if pid in data["points"] and data["points"][pid].get("ok"):
            print(f"[skip] {pid}", flush=True)
            continue
        pcb = emit_coupled_pair_pcb(work / f"{pid}.kicad_pcb",
                                    width_mm=w, gap_mm=gap, h_mm=h)
        t0 = time.time()
        r = run_calibration_point(pcb, sim_dir=str(work / f"sim_{pid}"))
        r["wall_s"] = round(time.time() - t0, 1)
        r["role"] = role
        r["w_over_h"] = w_h
        r["s_over_h_nominal"] = s_h
        data["points"][pid] = r
        out.write_text(json.dumps(data, indent=1))
        if r.get("ok"):
            v = r["validation"]
            print(f"[ok] {pid:34} role={role:8} k_fdtd={r['k_fdtd']:.6f} "
                  f"k_ipc={r['k_analytic']:.5f} "
                  f"fext_excess={r['peaks']['fext_excess_db']:+6.2f} dB "
                  f"recip={v['reciprocity_max_db']:.2f} passive={v['passive']} "
                  f"{r['wall_s']}s", flush=True)
        else:
            print(f"[FAIL] {pid}: {r.get('error')}", flush=True)

    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
