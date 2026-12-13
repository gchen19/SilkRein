#!/usr/bin/env python
"""Issue SR-590 — the last blind spot: does the coupling coefficient depend on εr?

Neither shipped form carries an εr term, and every point ever measured here
(SR-91, the SR-590 width grid, the SR-590 stripline grid) is FR4 at εr = 4.4. So the
εr-independence of ``k = A·e^(−B·s/h)`` has been assumed, never tested.

PREDICTIONS, STATED BEFORE THE DATA
-----------------------------------
The same homogeneous-vs-quasi-TEM split that explained why B is width-dependent
for microstrip but not for stripline makes a sharp prediction here:

* **Stripline: k is EXACTLY independent of εr.** In a homogeneous medium both
  even- and odd-mode impedances scale as 1/√εr, so the ratio
  ``k = (Ze − Zo)/(Ze + Zo)`` cancels εr identically. The omission is not an
  approximation, it is correct.
* **Microstrip: k DEPENDS on εr.** The fields are split between air and
  substrate; raising εr pulls more field into the substrate and changes the
  even/odd balance, so k should drift. Direction is not predicted here.

A null result on stripline plus a measured drift on microstrip would mean the
missing εr term is a *microstrip-only* gap — and would explain part of the
residual the width term does not remove.

Every stripline point also self-validates: εeff must come back equal to the εr
it was built with (homogeneous medium), which is a per-point known-answer
control at each εr rather than a single acceptance run.

Usage (from kicad_mcp/, with a python that has the openEMS bindings):
    nice -n 10 .venv/bin/python scripts/xtalk_epsr_study.py \
        --out design/data/openems_xtalk_epsr_2026-07-28.json
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from kicad_mcp.openems.xtalk import (
    emit_coupled_pair_pcb,
    emit_coupled_stripline_pcb,
    run_calibration_point,
)

#: εr span: PTFE-ish, low-Dk laminate, FR4 baseline, high-Dk laminate, ceramic.
EPS_R = (2.2, 3.0, 4.4, 6.0, 10.0)

#: (kind, width_mm, gap_mm, sep_mm, eps_r, role). ``sep_mm`` is h (microstrip)
#: or b (stripline). Two geometries per kind so an εr effect cannot be blamed
#: on one spacing.
def _grid() -> list[tuple]:
    rows: list[tuple] = []
    for e in EPS_R:                       # microstrip s/h = 1.0, w/h = 1.0
        rows.append(("microstrip", 0.2, 0.2, 0.2, e, "ms_sh1"))
    for e in (2.2, 10.0):                 # microstrip s/h = 2.0
        rows.append(("microstrip", 0.2, 0.4, 0.2, e, "ms_sh2"))
    for e in EPS_R:                       # stripline s/b = 0.5, w/b = 0.5
        rows.append(("stripline", 0.2, 0.2, 0.4, e, "sl_sb05"))
    for e in (2.2, 10.0):                 # stripline s/b = 1.0
        rows.append(("stripline", 0.2, 0.4, 0.4, e, "sl_sb1"))
    return rows


GRID = _grid()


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
        "item": "eps_r dependence — the last untested blind spot",
        "eps_r": list(EPS_R),
        "prediction": {
            "stripline": "k exactly independent of eps_r (homogeneous: both "
                         "even/odd impedances scale 1/sqrt(eps_r), ratio cancels)",
            "microstrip": "k depends on eps_r (inhomogeneous: air/substrate "
                          "field split shifts with eps_r)",
        },
    }

    # absolute: openEMS Run() rejects a relative sim_path (chdir + cwd compare)
    work = Path(args.work_dir or (out.parent / "_xtalk_eps_work")).resolve()
    work.mkdir(parents=True, exist_ok=True)

    for kind, w, gap, sep, eps, role in GRID:
        pid = f"{kind}_{role}_e{eps}"
        if pid in data["points"] and data["points"][pid].get("ok"):
            print(f"[skip] {pid}", flush=True)
            continue
        path = work / f"{pid}.kicad_pcb"
        if kind == "stripline":
            pcb = emit_coupled_stripline_pcb(path, width_mm=w, gap_mm=gap,
                                             b_mm=sep, eps_r=eps)
        else:
            pcb = emit_coupled_pair_pcb(path, width_mm=w, gap_mm=gap,
                                        h_mm=sep, eps_r=eps)
        t0 = time.time()
        r = run_calibration_point(pcb, sim_dir=str(work / f"sim_{pid}"))
        r["wall_s"] = round(time.time() - t0, 1)
        r["role"] = role
        r["kind_nominal"] = kind
        r["eps_r_nominal"] = eps
        data["points"][pid] = r
        out.write_text(json.dumps(data, indent=1))
        if r.get("ok"):
            v = r["validation"]
            line = r.get("line") or {}
            print(f"[ok] {pid:28} k_fdtd={r['k_fdtd']:.6f} "
                  f"eps_eff={line.get('eps_eff')} Z0={line.get('z0_ohm')} "
                  f"recip={v['reciprocity_max_db']:.2f} "
                  f"passive={v['passive']} {r['wall_s']}s", flush=True)
        else:
            print(f"[FAIL] {pid}: {r.get('error')}", flush=True)

    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
