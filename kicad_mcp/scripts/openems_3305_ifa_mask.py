#!/usr/bin/env python3
"""SR-3305 — what JLCPCB's solder mask does to a 2.45 GHz IFA in the tuner's rig.

One geometry (``simulate_ifa`` defaults: FR4 4.4, 0.8 mm, 5 mm high, 0.6 mm
trace, a fixed arm so nothing is tuned), solved bare and with the mask
declared, on the tuner's own mesh and on the gate's (``mesher="gate"`` at the
verdict cell). Only the resonance is read: the far field is not the question.

``--gate`` then emits the gate-mesh pair as boards (the masked one declares the
mask in its stackup) and runs ``antenna_gate`` on each: the export of the board
file, lossy copper as sheets, the board's own port — the path a verdict takes.

    PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \
        kicad_mcp/scripts/openems_3305_ifa_mask.py --out <dir> [--mesher gate]

One solve at a time on this box: run ``ci_solver_job.py --wait`` first.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)

MASK = {"thickness_mm": 0.01524, "epsilon_r": 3.8, "over_laminate_mm": 0.03048}
F0 = 2.45e9
ARM_MM = 18.0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--mesher", action="append", choices=("tuner", "gate"))
    ap.add_argument("--gate", action="store_true",
                    help="also gate the two emitted boards (two more solves)")
    args = ap.parse_args()
    from silkroute.em.openems.antenna_gate import antenna_gate
    from silkroute.em.openems.ifa_geometry import emit_ifa_board
    from silkroute.em.openems.ifa_sim import simulate_ifa
    from silkroute.em.openems.ifa_tune import verdict_mesh_for

    args.out.mkdir(parents=True, exist_ok=True)
    report = {"f0_hz": F0, "arm_mm": ARM_MM, "mask": MASK,
              "kicad_mcp": kicad_mcp.__path__[0], "rows": []}
    for mesher in args.mesher or ("tuner", "gate"):
        kw: dict = {"mesher": mesher}
        if mesher == "gate":
            vm = verdict_mesh_for(F0)
            kw.update(res_fine_mm=vm["res_fine_mm"],
                      lambda_frac=299792458e3 / F0 / vm["res_bg_mm"])
        pair, runs = {}, {}
        for name, mask in (("bare", None), ("masked", MASK)):
            t0 = time.time()
            r = simulate_ifa(f0_hz=F0, arm_mm=ARM_MM, solder_mask=mask, n_theta=19,
                             n_phi=13, n_band=801, band_trace=True,
                             sim_dir=str(args.out / f"{mesher}-{name}"), **kw)
            if not r.get("ok"):
                raise SystemExit(f"{mesher}/{name}: {r.get('error')}")
            res = r["resonance"]
            runs[name] = r
            pair[name] = {
                "f_res_hz": res["f_res_hz"], "s11_min_db": res.get("s11_min_db"),
                "feed_width_mm": r["layout"]["feed_width_mm"],
                "cells": r["setup"]["cells"], "wall_s": round(time.time() - t0, 1),
                "timesteps": (r.get("engine_health") or {}).get("last_timestep"),
                "feed_width_basis": r["setup"].get("feed_width_basis", "bare_copper")}
        shift = 100.0 * (pair["masked"]["f_res_hz"] / pair["bare"]["f_res_hz"] - 1.0)
        report["rows"].append({"mesher": mesher, **pair, "f_res_shift_pct": shift})
        print(f"{mesher:6s} f_res {pair['bare']['f_res_hz'] / 1e9:.4f} -> "
              f"{pair['masked']['f_res_hz'] / 1e9:.4f} GHz ({shift:+.2f} %), feed "
              f"{pair['bare']['feed_width_mm']} -> {pair['masked']['feed_width_mm']} mm, "
              f"cells {pair['bare']['cells']} / {pair['masked']['cells']}, wall "
              f"{pair['bare']['wall_s']:.0f} / {pair['masked']['wall_s']:.0f} s, timesteps "
              f"{pair['bare']['timesteps']} / {pair['masked']['timesteps']}", flush=True)
        (args.out / "ifa_mask.json").write_text(json.dumps(report, indent=1))
        if args.gate and mesher == "gate":
            gated = {}
            for name, r in runs.items():
                board = emit_ifa_board(r, args.out / f"ifa_{name}.kicad_pcb")
                t0 = time.time()
                v = antenna_gate(board["path"], antenna_ref="AE1", f0_hz=F0,
                                 port=board["port"], write_verdict=False,
                                 sim_dir=str(args.out / f"gate-{name}"))
                gated[name] = {
                    "stage": v.get("stage"), "passed": v.get("passed"),
                    "f_res_hz": (v.get("resonance") or {}).get("f_res_hz"),
                    "s11": v.get("s11"), "solder_mask": v.get("solder_mask"),
                    "health": {k: (v.get("engine_health") or {}).get(k) for k in (
                        "verdict", "final_energy_db", "last_timestep", "engine_s")},
                    "cells": (v.get("mesh") or {}).get("estimated_cells"),
                    "reasons": v.get("reasons"), "wall_s": round(time.time() - t0, 1)}
                print(f"gate   {name:6s} {json.dumps(gated[name])[:900]}", flush=True)
            report["gate"] = gated
            (args.out / "ifa_mask.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
