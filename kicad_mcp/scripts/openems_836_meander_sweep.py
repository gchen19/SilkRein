#!/usr/bin/env python
"""Issue SR-836 — the controlled meander sweep the frequency law is fitted on.

**One variable at a time.** SR-744's four points grew the unfolded arm while
holding ``n_limbs`` and ``amplitude`` fixed, which moves the *span* — and
therefore the compression ratio and the limb-to-limb pitch — at the same time.
Nothing in that sweep separates "the arm got longer" from "the fold got
looser", so no law can be fitted to it. Three series here, each moving exactly
one thing, sharing one hub point so they are mutually calibrated:

* **A — length.** ``arm_mm`` varies, ``n_limbs``/``amplitude_mm`` fixed. This
  is the axis :func:`tune_ifa` actually steps on, so it is the axis the
  correction has to be right about.
* **B — fold depth.** ``amplitude_mm`` varies at fixed ``arm_mm``/``n_limbs``.
  Unfolded copper is constant, so anything that moves is the fold.
  ``amplitude_mm = 0`` is the **straight-arm control** — same board, same
  mesh, same everything, no fold — and it is what pins the constant the
  meander is compared against.
* **C — fold count at constant compression.** ``n_limbs`` varies with
  ``n_limbs × amplitude_mm`` held fixed, so ``span`` (and hence compression)
  is *identical* across the series while the pitch changes by 3×. This is the
  sweep SR-744's design note asked for and did not run.

Every point uses the **same** ``f0_hz`` so the mesh, the excitation and the
air margin are identical across the sweep — a sweep whose mesh moves with its
geometry measures the mesh. ``f0_hz`` is 1.0 GHz because a Gaussian excite at
``f0`` with ``fc = f0/2`` only carries energy over ``0.5 f0 … 1.5 f0``, and
500–1500 MHz is the band every geometry in this grid is expected to land in.

Results accumulate into ``design/data/openems_836_meander_sweep.json`` after
**every** point, so the sweep is resumable and a kill costs one solve. Re-run
the script to continue; points already in the JSON are skipped.

Usage (from ``kicad_mcp/``, with the worktree on PYTHONPATH)::

    PYTHONPATH=$PWD .venv/bin/python scripts/openems_836_meander_sweep.py [id ...]
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import kicad_mcp
from kicad_mcp.openems.ifa import meander_arm_mm, simulate_ifa

#: Held fixed across every point — the SR-744 / SR-837 reference rig, so this
#: sweep's numbers are comparable with theirs.
COMMON = {
    "f0_hz": 1.0e9,
    "eps_r": 4.4,
    "h_mm": 0.8,
    "height_mm": 5.0,
    "trace_width_mm": 0.6,
    "feed_frac": 0.25,
    "gnd_len_mm": 60.0,
    "gnd_width_mm": 90.0,
    "band_span": 0.48,
    "n_band": 481,
    "band_trace": True,
}

#: ``(id, arm_mm, n_limbs, amplitude_mm)``. ``amplitude_mm = 0`` means no fold.
#: The hub ``L100_n8_a4`` is a member of all three series.
POINTS = [
    # hub — shared by A, B and C
    ("L100_n8_a4", 100.0, 8, 4.0),
    # B: fold depth at fixed arm + limb count (includes the straight control)
    ("L100_n8_a0", 100.0, 8, 0.0),
    ("L100_n8_a2", 100.0, 8, 2.0),
    ("L100_n8_a6", 100.0, 8, 6.0),
    # A: unfolded length at fixed fold
    ("L085_n8_a4", 85.0, 8, 4.0),
    ("L115_n8_a4", 115.0, 8, 4.0),
    ("L130_n8_a4", 130.0, 8, 4.0),
    # C: limb count at CONSTANT compression (n x amplitude = 32 mm throughout)
    ("L100_n4_a8", 100.0, 4, 8.0),
    ("L100_n12_a2667", 100.0, 12, 8.0 / 3.0),
    # A second straight control, so the constant C is pinned over a range of
    # lengths rather than at one point. 70 mm and not 130 mm deliberately: a
    # straight 130 mm arm resonates near 493 MHz, BELOW this window's 520 MHz
    # floor, and a control that lands outside the window controls nothing.
    ("L070_n8_a0", 70.0, 8, 0.0),
]

OUT = (Path(__file__).resolve().parents[2] / "design" / "data"
       / "openems_836_meander_sweep.json")


def _load() -> dict:
    if OUT.exists():
        return json.loads(OUT.read_text())
    return {"schema": 1, "issue": 836, "common": COMMON, "runs": {}}


def _save(doc: dict) -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")


def run_point(pid: str, arm_mm: float, n_limbs: int, amp_mm: float) -> dict:
    """One solve. Returns the row that goes into the JSON."""
    meander = ({"n_limbs": n_limbs, "amplitude_mm": amp_mm}
               if amp_mm > 0 else None)
    fold = (meander_arm_mm(arm_mm, COMMON["trace_width_mm"],
                           n_limbs=n_limbs, amplitude_mm=amp_mm)
            if meander else None)
    t0 = time.time()
    res = simulate_ifa(arm_mm=arm_mm, meander=meander, **COMMON)
    wall = time.time() - t0
    if not res.get("ok"):
        return {"id": pid, "ok": False, "error": res.get("error"),
                "wall_s": round(wall, 1)}
    r = res["resonance"]
    trace = r.pop("band_trace", None)
    return {
        "id": pid,
        "ok": True,
        "wall_s": round(wall, 1),
        # --- the independent variables, all of them, every time ---
        "arm_mm": arm_mm,
        "n_limbs": n_limbs,
        "amplitude_mm": amp_mm,
        "span_mm": fold["span_mm"] if fold else arm_mm,
        "pitch_mm": fold["pitch_mm"] if fold else None,
        "gap_mm": fold["gap_mm"] if fold else None,
        "compression": fold["compression"] if fold else 1.0,
        "limb_copper_mm": n_limbs * amp_mm if fold else 0.0,
        "height_mm": COMMON["height_mm"],
        # --- the measurement, and the grades that say whether to believe it ---
        "f_res_hz": r["f_res_hz"],
        "f_res_from": r["f_res_from"],
        "resonance_in_window": r["resonance_in_window"],
        "passive_ok": r["passive_ok"],
        "s11_max_db": r["s11_max_db"],
        "s11_min_db": r["s11_min_db"],
        "f_s11_min_hz": r["f_s11_min_hz"],
        "r_at_res_ohm": r["r_at_res_ohm"],
        "crossings": r["crossings"],
        "bw_10db_hz": r["bw_10db_hz"],
        "search_window_hz": r["search_window_hz"],
        # SR-991: a disconnected radiator returns a plausible Zin. Record the
        # connectivity with every point, so no row can be fitted without it.
        "connectivity": res["connectivity"],
        "feed_arc_mm": res["layout"]["feed_arc_mm"],
        "feed_tap_moved_mm": res["layout"]["feed_tap_moved_mm"],
        "control_checks": {c["name"]: c["pass"] for c in
                           res["control"]["checks"]},
        "engine_health": res["engine_health"],
        "cells": res["setup"]["cells"],
        "band_trace": trace,
    }


def main(argv: list[str]) -> int:
    # A script run from the wrong checkout measures the wrong code. Say which.
    print(f"kicad_mcp from: {kicad_mcp.__file__}", flush=True)
    doc = _load()
    want = set(argv[1:]) or {p[0] for p in POINTS}
    for pid, arm, n, amp in POINTS:
        if pid not in want:
            continue
        if pid in doc["runs"] and doc["runs"][pid].get("ok"):
            print(f"[skip] {pid} already measured", flush=True)
            continue
        print(f"[run ] {pid}: arm={arm} n_limbs={n} amplitude={amp}",
              flush=True)
        row = run_point(pid, arm, n, amp)
        doc["runs"][pid] = row
        _save(doc)                      # after EVERY point — resumable
        print(f"[done] {pid}: f_res={row.get('f_res_hz')} "
              f"from={row.get('f_res_from')} "
              f"in_window={row.get('resonance_in_window')} "
              f"wall={row.get('wall_s')}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
