#!/usr/bin/env python
"""Issue SR-590 work item 2 — the stripline (s/b, w/b) grid.

The IPC-2141A stripline coupling terms (A=0.347, B=2.9 vs s/b) shipped without
a single measured point: `LIMITATIONS.md` has said "stripline terms are
uncalibrated (no study points)" since SR-91. The rig that can take one was built
and validated in SR-609.

Same shape as the microstrip width grid (`xtalk_width_study.py`): 3 w/b x 4 s/b
anchors, 3 HELD-OUT geometries at ratios absent from the anchor set, and a
far-separation floor control. Two differences forced by the physics:

* **s/b tops out at 2.0, not 3.0.** Stripline coupling decays ~3x faster
  (B=2.9 vs 0.96), so s/b=3 already measures -91 dB where reciprocity has
  degraded to 1.63 dB — past the 1 dB trust bar (SR-609).
* **The floor control sits at s/b=6**, not 10 — the enclosed rig resolves far
  deeper than the microstrip one (no open boundary, so no radiative path), and
  a wider gap would not fit the board.

Absolute dims keep w >= 0.2 mm (mesh floor); ratios are what the model consumes.

Usage (from kicad_mcp/, with a python that has the openEMS bindings):
    nice -n 10 .venv/bin/python scripts/xtalk_stripline_study.py \
        --out design/data/openems_xtalk_stripline_2026-07-27.json
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from kicad_mcp.openems.xtalk import (
    emit_coupled_stripline_pcb,
    run_calibration_point,
)

#: (w/b, s/b, width_mm, gap_mm, b_mm, role)
GRID: tuple[tuple, ...] = (
    # --- anchors: 3 w/b x 4 s/b
    (0.25, 0.25, 0.2, 0.2, 0.8, "anchor"),
    (0.25, 0.50, 0.2, 0.4, 0.8, "anchor"),
    (0.25, 1.00, 0.2, 0.8, 0.8, "anchor"),
    (0.25, 2.00, 0.2, 1.6, 0.8, "anchor"),
    (0.50, 0.25, 0.2, 0.1, 0.4, "anchor"),
    (0.50, 0.50, 0.2, 0.2, 0.4, "anchor"),
    (0.50, 1.00, 0.2, 0.4, 0.4, "anchor"),
    (0.50, 2.00, 0.2, 0.8, 0.4, "anchor"),
    (1.00, 0.25, 0.4, 0.1, 0.4, "anchor"),
    (1.00, 0.50, 0.4, 0.2, 0.4, "anchor"),
    (1.00, 1.00, 0.4, 0.4, 0.4, "anchor"),
    (1.00, 2.00, 0.4, 0.8, 0.4, "anchor"),
    # --- HELD OUT: ratios absent from the anchor set
    (0.75, 0.75, 0.3, 0.3, 0.4, "holdout"),
    (0.75, 1.50, 0.3, 0.6, 0.4, "holdout"),
    (0.35, 1.25, 0.28, 1.0, 0.8, "holdout"),
    # --- instrument floor for the ENCLOSED rig
    (0.50, 6.00, 0.2, 2.4, 0.4, "floor"),
)


def point_id(w_b, s_b, w, gap, b) -> str:
    return f"wb{w_b}_sb{s_b}_w{w}_s{gap}_b{b}"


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
        "item": "work item 2 — stripline study points",
        "grid": "3 w/b x 4 s/b + 3 holdout + 1 floor control",
        "f_max_hz": 10e9,
        "rig": "issue SR-609 coupled-stripline rig (STRIPLINE_BC, AddStripLinePort)",
        "note": ("s/b capped at 2.0: at 3.0 reciprocity degrades past the 1 dB "
                 "bar. eps_eff must read 4.4 exactly on every point "
                 "(homogeneous medium) — that is the per-point known-answer "
                 "control."),
    }

    # absolute: openEMS Run() rejects a relative sim_path (chdir + cwd compare)
    work = Path(args.work_dir or (out.parent / "_xtalk_sl_work")).resolve()
    work.mkdir(parents=True, exist_ok=True)

    for w_b, s_b, w, gap, b, role in GRID:
        pid = point_id(w_b, s_b, w, gap, b)
        if pid in data["points"] and data["points"][pid].get("ok"):
            print(f"[skip] {pid}", flush=True)
            continue
        pcb = emit_coupled_stripline_pcb(work / f"{pid}.kicad_pcb",
                                         width_mm=w, gap_mm=gap, b_mm=b)
        t0 = time.time()
        r = run_calibration_point(pcb, sim_dir=str(work / f"sim_{pid}"))
        r["wall_s"] = round(time.time() - t0, 1)
        r["role"] = role
        r["w_over_b"] = w_b
        r["s_over_b_nominal"] = s_b
        data["points"][pid] = r
        out.write_text(json.dumps(data, indent=1))
        if r.get("ok"):
            v = r["validation"]
            line = r.get("line") or {}
            print(f"[ok] {pid:32} {role:8} k_fdtd={r['k_fdtd']:.6f} "
                  f"k_ipc={r['k_analytic']:.6f} "
                  f"eps={line.get('eps_eff')} Z0={line.get('z0_ohm')} "
                  f"fext_ex={r['peaks']['fext_excess_db']:+6.2f} "
                  f"recip={v['reciprocity_max_db']:.2f} "
                  f"passive={v['passive']} {r['wall_s']}s", flush=True)
        else:
            print(f"[FAIL] {pid}: {r.get('error')}", flush=True)

    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
