"""SR-3395 experiment 1 — NEC-2 wire model vs every committed openEMS IFA answer.

Research script, not product code. Runs no openEMS. Needs PyNEC in a scratch
venv (``pip install PyNEC numpy``); run it with that venv's python from
``kicad_mcp/scripts/``:

    OMP_NUM_THREADS=4 nice -n 10 python antenna_nec_vs_openems.py --out nec_vs_openems.json

Three committed datasets, all re-solved in free space by
``antenna_nec_model``:

* ``583`` — the July SR-583 rig (FR4 0.8 mm, H 5 mm, 40 × 30 mm, tap 0.25 × arm):
  the arm sweep 16 / 20 / 24 / 28 mm, the tuned 22.71 mm reference, and the
  tap sweep on an 18.86 mm arm (``design/openems_583_ifa_generator_*.md``,
  ``ifa_geometry.ifa_dimensions_mm`` docstring);
* ``836`` — the ten sub-GHz straight / meander runs on 60 × 90 mm
  (``design/data/openems_836_meander_sweep.json``);
* ``best`` — the kept solve of every committed ``*.ifa_result.json``
  (``tests/fixtures/openems_*``, ``evals/examples``), read from its own
  ``best.layout`` — 820 MHz to 5.5 GHz, straight and folded.

For each case it reports the openEMS resonance, the NEC free-space resonance
read the SAME way (``s11_minimum`` or ``im_z_series_crossing``, whichever the
openEMS row records), the ratio ``k = f_openems / f_nec`` (the frequency scale
a constant eps_eff would be: ``eps_eff = 1 / k**2``), and the NEC wall time.
"""
from __future__ import annotations

import argparse
import glob
import json
import time
from pathlib import Path

import numpy as np

import antenna_nec_model as m

REPO = Path(__file__).resolve().parents[2]
FW_08 = 1.535   # 50 ohm Hammerstad width on FR4 0.8 mm (antenna_nec_model)


def _pick(res: dict, how: str, f_hint: float) -> tuple[float | None, float | None]:
    if how == "im_z_series_crossing" and res["series_crossings"]:
        f, r = min(res["series_crossings"], key=lambda c: abs(c[0] - f_hint))
        return f, r
    return res["f_s11_min_hz"], res["z_at_min"][0]


def solve_case(case: dict, *, pitch_mm: float, seg_mm: float, n_f: int) -> dict:
    """Free-space NEC sweep around the openEMS answer; read like openEMS did."""
    f_o = case["f_openems_hz"]
    # free space resonates ~1.1-1.4x higher than on FR4: sweep wide, then zoom
    f = np.linspace(0.8 * f_o, 1.8 * f_o, n_f)
    t0 = time.perf_counter()
    r = m.build_and_solve(case["layout"], f, trace_width_mm=case["w_mm"],
                          h_mm=case["h_mm"], eps_r=case["eps_r"],
                          pitch_mm=pitch_mm, seg_mm=seg_mm)
    res = m.resonances(r.f_hz, r.z_ohm)
    f_n, _ = _pick(res, case["how"], 1.25 * f_o)
    # zoom: 31 points over +-6 % of the coarse pick
    f2 = np.linspace(0.94 * f_n, 1.06 * f_n, 31)
    r2 = m.build_and_solve(case["layout"], f2, trace_width_mm=case["w_mm"],
                           h_mm=case["h_mm"], eps_r=case["eps_r"],
                           pitch_mm=pitch_mm, seg_mm=seg_mm)
    res2 = m.resonances(r2.f_hz, r2.z_ohm)
    f_n2, r_n2 = _pick(res2, case["how"], f_n)
    # the other feature too, so the two read-outs can be compared
    other = "s11_minimum" if case["how"] == "im_z_series_crossing" else "im_z_series_crossing"
    f_alt, r_alt = _pick(res, other, 1.25 * f_o)
    wall = time.perf_counter() - t0
    cpu = r.cpu_s + r2.cpu_s
    k = f_o / f_n2 if f_n2 else None
    return {**{kk: v for kk, v in case.items() if kk != "layout"},
            "f_nec_hz": f_n2, "r_nec_ohm": r_n2, "s11_min_nec_db": res2["s11_min_db"],
            "k": k, "eps_eff_equiv": (1 / k**2) if k else None,
            "nec_alt_feature": other, "f_nec_alt_hz": f_alt, "r_nec_alt_ohm": r_alt,
            "nec_segments": r.n_segments, "nec_points": n_f + 31,
            "nec_wall_s": round(wall, 2), "nec_cpu_s": round(cpu, 2)}


def cases_583() -> list[dict]:
    base = {"h_mm": 0.8, "eps_r": 4.4, "w_mm": 0.6, "how": "s11_minimum",
            "rig": "583 July coarse (310 k cells)"}
    out = []
    for arm, f in ((16, 3.304e9), (20, 2.689e9), (22.71, 2.45e9), (24, 2.367e9),
                   (28, 2.119e9)):
        lay = m.straight_ifa_layout(arm_mm=arm, height_mm=5, trace_width_mm=0.6,
                                    gnd_len_mm=30, gnd_width_mm=40,
                                    feed_arc_mm=0.25 * arm, feed_width_mm=FW_08)
        out.append({**base, "set": "583-arm", "id": f"arm{arm}", "arm_mm": arm,
                    "tap_frac": 0.25, "f_openems_hz": f, "layout": lay})
    for tap, f in ((0.06, 2.255e9), (0.12, 2.420e9), (0.18, 2.585e9), (0.25, 2.850e9)):
        lay = m.straight_ifa_layout(arm_mm=18.86, height_mm=5, trace_width_mm=0.6,
                                    gnd_len_mm=30, gnd_width_mm=40,
                                    feed_arc_mm=tap * 18.86, feed_width_mm=FW_08)
        out.append({**base, "set": "583-tap", "id": f"tap{tap}", "arm_mm": 18.86,
                    "tap_frac": tap, "f_openems_hz": f, "layout": lay})
    return out


def cases_836() -> list[dict]:
    d = json.loads((REPO / "design/data/openems_836_meander_sweep.json").read_text())
    c = d["common"]
    out = []
    for rid, r in d["runs"].items():
        mea = ({"n_limbs": r["n_limbs"], "amplitude_mm": r["amplitude_mm"]}
               if r["amplitude_mm"] > 0 else None)
        try:
            lay = m.straight_ifa_layout(
                arm_mm=r["arm_mm"], height_mm=c["height_mm"],
                trace_width_mm=c["trace_width_mm"], gnd_len_mm=c["gnd_len_mm"],
                gnd_width_mm=c["gnd_width_mm"], feed_arc_mm=r["feed_arc_mm"],
                feed_width_mm=FW_08, meander=mea)
        except ValueError as e:
            print("skip", rid, e)
            continue
        out.append({"set": "836", "id": rid, "h_mm": c["h_mm"], "eps_r": c["eps_r"],
                    "w_mm": c["trace_width_mm"], "arm_mm": r["arm_mm"],
                    "meander": mea, "how": r["f_res_from"],
                    "rig": f"836 rig ({r['cells']} cells)",
                    "f_openems_hz": r["f_res_hz"], "r_openems_ohm": r["r_at_res_ohm"],
                    "openems_wall_s": r.get("wall_s"), "layout": lay})
    return out


def cases_best() -> list[dict]:
    paths = sorted(set(glob.glob(str(REPO / "kicad_mcp/tests/fixtures/openems_*/*.ifa_result.json"))
                       + glob.glob(str(REPO / "evals/examples/**/*.ifa_result.json"),
                                   recursive=True)))
    seen, out = set(), []
    for p in paths:
        d = json.loads(Path(p).read_text())
        d = d.get("result", d)
        b = d.get("best") or {}
        lay, s, res = b.get("layout"), b.get("setup") or {}, b.get("resonance") or {}
        if not lay or not res.get("f_res_hz"):
            continue
        key = json.dumps([lay["arm_rects"], lay["x_feed_mm"], s.get("h_mm")])
        if key in seen:
            continue
        seen.add(key)
        bt = res.get("band_trace") or {}
        x_cross = None
        if bt.get("im_z_ohm"):
            fb, xb = np.asarray(bt["f_hz"]), np.asarray(bt["im_z_ohm"])
            rb = np.asarray(bt["re_z_ohm"])
            zc = m.resonances(fb, rb + 1j * xb)["series_crossings"]
            if zc:
                x_cross = min(zc, key=lambda c: abs(c[0] - res["f_res_hz"]))
        engine = sum((row.get("engine_s") or 0) for row in d.get("history", [])
                     if row.get("iter") == b.get("iter"))
        out.append({"set": "best", "id": str(Path(p).relative_to(REPO)),
                    "h_mm": s["h_mm"], "eps_r": s["eps_r"],
                    "w_mm": b["dims"]["trace_width_mm"], "arm_mm": lay["arm_span_mm"],
                    "meander": ({k: lay["meander"][k] for k in ("n_limbs", "amplitude_mm")}
                                if lay.get("meander") else None),
                    "height_mm": round(lay["y_arm_mm"] - lay["y_gnd_mm"], 3),
                    "ground_mm": lay["ground"][2:], "f0_hz": s.get("f0_hz"),
                    "how": res.get("f_res_from"), "rig": f"gate mesh ({s.get('cells')} cells)",
                    "f_openems_hz": res["f_res_hz"], "r_openems_ohm": res.get("r_at_res_ohm"),
                    "x_openems_ohm": res.get("x_at_res_ohm"),
                    "openems_engine_s": engine or None,
                    "openems_series_crossing": x_cross,
                    "openems_s11_min_hz": res.get("f_s11_min_hz"), "layout": lay})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="nec_vs_openems.json")
    ap.add_argument("--sets", default="583,836,best")
    ap.add_argument("--pitch-frac", type=float, default=60.0,
                    help="ground grid pitch = lambda_openems / this")
    ap.add_argument("--n-f", type=int, default=61)
    ap.add_argument("--pitch-min", type=float, default=1.0,
                    help="floor on the ground-grid pitch (mm); the grid is the cost")
    a = ap.parse_args()
    cases = []
    sets = a.sets.split(",")
    if "583" in sets:
        cases += cases_583()
    if "836" in sets:
        cases += cases_836()
    if "best" in sets:
        cases += cases_best()
    rows = []
    for c in cases:
        lam = m.C0 / c["f_openems_hz"] * 1e3
        pitch = max(a.pitch_min, lam / a.pitch_frac)
        seg = max(0.5, min(pitch / 2, 3 * c["w_mm"]))
        try:
            row = solve_case(c, pitch_mm=pitch, seg_mm=seg, n_f=a.n_f)
        except (ValueError, RuntimeError) as e:
            row = {kk: v for kk, v in c.items() if kk != "layout"} | {"error": str(e)}
        row["pitch_mm"], row["seg_mm"] = round(pitch, 3), round(seg, 3)
        rows.append(row)
        print(json.dumps({k: row.get(k) for k in ("set", "id", "f_openems_hz", "f_nec_hz",
                                                  "k", "r_openems_ohm", "r_nec_ohm",
                                                  "nec_segments", "nec_wall_s", "nec_cpu_s", "error")}),
              flush=True)
        Path(a.out).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
