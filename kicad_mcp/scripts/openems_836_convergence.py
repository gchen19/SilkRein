#!/usr/bin/env python
"""Issue SR-836 — the acceptance run: does the tuner converge on a folded arm?

SR-744's bar, carried forward: *"the tuner converges from the bracketed start"*,
demonstrated on **two distinct meander geometries** so the correction is shown
to be a law rather than one lucky fit. Both at 868 MHz on the SR-744 / SR-837
reference rig, which is the case that motivated the issue and the one a
straight quarter-wave arm (~81 mm) does not fit.

Each trace is appended to ``design/data/openems_836_convergence.json`` as it
completes, so a kill costs one solve and the PR's evidence survives the
session.

Usage (from ``kicad_mcp/``)::

    PYTHONPATH=$PWD .venv/bin/python scripts/openems_836_convergence.py [name ...]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import kicad_mcp
from kicad_mcp.openems.ifa import tune_ifa

COMMON = {
    "f0_hz": 868e6,
    "eps_r": 4.4,
    "h_mm": 0.8,
    "height_mm": 5.0,
    "trace_width_mm": 0.6,
    "gnd_len_mm": 60.0,
    "gnd_width_mm": 90.0,
    "band_span": 0.45,
    "n_band": 451,
    "max_iter": 6,
    "tol_pct": 1.5,
}

#: Two folds that are genuinely different, not two samples of one. ``fine`` is
#: SR-744's own geometry (8 limbs, 4 mm, pitch ~4 mm); ``coarse`` halves the limb
#: count and doubles the amplitude, which triples the pitch and moves the tap
#: onto a different reachable point. If one law converges both, it is a law.
CASES = {
    # In envelope. Two genuinely different folds, not two samples of one:
    # 8 limbs of 4 mm vs 12 limbs of 2.67 mm — a 1.5x change in pitch and a
    # different set of reachable tap positions. If one law converges both, it
    # is a law.
    "fine_n8_a4": {"n_limbs": 8, "amplitude_mm": 4.0},
    "fine_n12_a2667": {"n_limbs": 12, "amplitude_mm": 8.0 / 3.0},
    # OUT of envelope, and kept deliberately: its limbs are 16 mm apart, too
    # far to couple, so eta -> 1 and the correction over-corrects. It is the
    # case that exposed the runaway guard (SR-836), and a tuner that cannot say
    # "this axis is not working" is the thing SR-744 was complaining about.
    "coarse_n4_a8": {"n_limbs": 4, "amplitude_mm": 8.0},
}

OUT = (Path(__file__).resolve().parents[2] / "design" / "data"
       / "openems_836_convergence.json")


def _load() -> dict:
    if OUT.exists():
        return json.loads(OUT.read_text())
    return {"schema": 1, "issue": 836, "common": COMMON, "cases": {}}


def run_case(name: str, meander: dict) -> dict:
    # Keys starting with "_" are per-case overrides of COMMON, not fold params.
    over = {k[1:]: v for k, v in meander.items() if k.startswith("_")}
    meander = {k: v for k, v in meander.items() if not k.startswith("_")}
    t0 = time.time()
    t = tune_ifa(meander=meander, **{**COMMON, **over})
    wall = time.time() - t0
    if not t.get("ok"):
        return {"name": name, "ok": False, "error": t.get("error"),
                "history": t.get("history"), "wall_s": round(wall, 1)}
    best = t["best"]
    return {
        "name": name,
        "ok": True,
        "meander": meander,
        "wall_s": round(wall, 1),
        "converged": t["converged"],
        "solves": t["solves"],
        "stop_reason": t.get("stop_reason"),
        # The trace itself — this is the deliverable, not debug output.
        "history": t["history"],
        "arm_steps": t["arm_steps"],
        "scaling_law": t["scaling_law"],
        "final": {
            "arm_mm": best["dims"]["arm_mm"],
            "span_mm": best["layout"]["arm_span_mm"],
            "f_res_hz": best["resonance"]["f_res_hz"],
            "detuning_pct": best["resonance"]["detuning_pct"],
            "s11_at_f0_db": best["resonance"]["s11_at_f0_db"],
            "r_at_res_ohm": best["resonance"]["r_at_res_ohm"],
            "bw_10db_hz": best["resonance"]["bw_10db_hz"],
            "feed_arc_mm": best["layout"]["feed_arc_mm"],
            "connectivity": best["connectivity"],
            "controls": {c["name"]: c["pass"]
                         for c in best["control"]["checks"]},
            "engine_verdict": best["engine_health"].get("verdict"),
        },
    }


def main(argv: list[str]) -> int:
    print(f"kicad_mcp from: {kicad_mcp.__file__}", flush=True)
    doc = _load()
    want = set(argv[1:]) or set(CASES)
    for name, meander in CASES.items():
        if name not in want:
            continue
        if doc["cases"].get(name, {}).get("ok"):
            print(f"[skip] {name}", flush=True)
            continue
        print(f"[run ] {name}: {meander}", flush=True)
        row = run_case(name, meander)
        doc["cases"][name] = row
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
        print(f"[done] {name}: converged={row.get('converged')} "
              f"solves={row.get('solves')} wall={row.get('wall_s')}s",
              flush=True)
        for h in row.get("history") or []:
            print(f"        arm={h['arm_mm']:8.3f} mm  "
                  f"f_res={h['f_res_hz']/1e6:8.2f} MHz  "
                  f"det={h['detuning_pct']:+7.2f} %  "
                  f"from={h['f_res_from']}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
