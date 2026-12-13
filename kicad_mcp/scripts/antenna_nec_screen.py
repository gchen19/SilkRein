"""SR-3395 experiment 1b — can NEC-2 screen structures the IFA synthesizer can't build?

Research script, not product code (PyNEC is GPL-3.0; scratch venv only):

    OMP_NUM_THREADS=1 nice -n 10 python antenna_nec_screen.py lte --k 0.76 --out lte.json
    OMP_NUM_THREADS=1 nice -n 10 python antenna_nec_screen.py dual --k24 0.70 --k5 0.80 --out dual.json

``lte``: 698-960 MHz on a 50 x 100 mm board — ground 50 x 80 mm, a 20 mm
antenna region with a 1 mm edge gap (the SR-2200 brief). Three families, swept
on a grid, every candidate one free-space NEC sweep:

* ``mifa``  — the synthesizer's own meandered IFA (short + tap + serpentine);
* ``mono``  — a meandered monopole (no short), fed from the ground edge;
* ``mifa+par`` — the meandered IFA plus a grounded straight parasitic strip
  running back from the far corner (a second resonance, for bandwidth).

``dual``: 2.400-2.4835 and 5.15-5.85 GHz on the wifi_dual eval board (ground
50 x 30 mm) — a two-arm IFA: the long arm at H1 for 2.4 GHz and a short arm
off the feed at H2 < H1 for 5 GHz.

The frequency axis is scaled by the fitted dielectric factor(s) ``k``
(``f_true = k * f_nec``, from ``antenna_nec_vs_openems``). Coverage is graded
bare and (``lte``) behind the best ideal two-element L match, the SR-2415
``lumped_match`` idea, swept over centre frequencies in the band.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

import antenna_nec_model as m

LTE_BAND = (698e6, 960e6)
BLE_BAND = (2.400e9, 2.4835e9)
W5_BAND = (5.15e9, 5.85e9)


def coverage(f: np.ndarray, z: np.ndarray, band: tuple[float, float], bar_db: float) -> float:
    sel = (f >= band[0]) & (f <= band[1])
    return float(np.mean(m.s11_db(z[sel]) <= bar_db)) if sel.any() else 0.0


def l_match_solutions(zl: complex, z0: float = 50.0) -> list[tuple[str, float, float]]:
    """Pozar's two L-section cases: [(topology, X_series, B_shunt)] at one f."""
    rl, xl = zl.real, zl.imag
    out = []
    if rl > 0:
        d = rl * rl + xl * xl - z0 * rl
        if d >= 0:                          # shunt at the load, series at the source
            for sgn in (1, -1):
                b = (xl + sgn * math.sqrt(rl / z0) * math.sqrt(d)) / (rl * rl + xl * xl)
                if b == 0:
                    continue
                x = 1 / b + xl * z0 / rl - z0 / (b * rl)
                out.append(("shunt_load", x, b))
        if rl < z0:                         # series at the load, shunt at the source
            for sgn in (1, -1):
                x = sgn * math.sqrt(rl * (z0 - rl)) - xl
                b = sgn * math.sqrt((z0 - rl) / rl) / z0
                out.append(("series_load", x, b))
    return out


def apply_l_match(f: np.ndarray, z: np.ndarray, fc: float, topo: str, x: float,
                  b: float) -> np.ndarray:
    """Cascade the ideal elements (L or C chosen at fc) over the sweep."""
    w, wc = 2 * math.pi * f, 2 * math.pi * fc
    xs = (w * (x / wc)) if x > 0 else (-1 / (w * (-1 / (wc * x))))   # L or C
    bs = (w * (b / wc)) if b > 0 else (-1 / (w * (-1 / (wc * b))))   # C or L
    if topo == "shunt_load":
        y = 1 / z + 1j * bs
        return 1 / y + 1j * xs
    zz = z + 1j * xs
    return 1 / (1 / zz + 1j * bs)


def best_l_match(f, z, band, bar_db, n_fc=13):
    best = (coverage(f, z, band, bar_db), None)
    for fc in np.linspace(band[0], band[1], n_fc):
        zc = complex(np.interp(fc, f, z.real), np.interp(fc, f, z.imag))
        for topo, x, b in l_match_solutions(zc):
            cov = coverage(f, apply_l_match(f, z, fc, topo, x, b), band, bar_db)
            if cov > best[0]:
                best = (cov, {"fc_hz": float(fc), "topology": topo,
                              "x_ohm": round(x, 2), "b_s": b})
    return best


# ---------------------------------------------------------------- geometry
def meander_pts(x0, y0, span, n, amp):
    pitch = span / n
    pts, x, up = [(x0, y0), (x0 + pitch / 2, y0)], x0 + pitch / 2, True
    for i in range(n):
        y_run = y0 + amp if up else y0
        pts.append((x, y_run))
        run = pitch if i < n - 1 else pitch / 2
        x += run
        pts.append((x, y_run))
        up = not up
    return pts


def split_at(pts, p):
    """Insert p into the polyline (on a horizontal piece) and split there."""
    q = list(pts)
    k = m._insert_node(q, p)
    return [q[:k + 1], q[k:]]


def lte_candidates():
    gw, gl, edge, w = 50.0, 80.0, 1.0, 1.0
    top = 100.0 - edge - w / 2
    x0 = 1.5
    span = gw - edge - w / 2 - x0
    out = []
    for fam, h, amp, n in itertools.product(("mifa", "mono", "mifa+par"),
                                            (3.0, 6.0, 9.0), (4.0, 7.0, 10.0),
                                            (6, 10, 14, 18)):
        if gl + h + amp > top:
            continue
        pitch = span / n
        if pitch - w < 0.5:
            continue
        taps = (0.45 * pitch, 2.0 * pitch) if fam != "mono" else (0.0,)
        for tap in taps:
            out.append({"family": fam, "height_mm": h, "amplitude_mm": amp,
                        "n_limbs": n, "tap_dx_mm": round(tap, 3),
                        "arm_unfolded_mm": round(span + n * amp, 2),
                        "par_len_mm": 20.0 if fam == "mifa+par" else None,
                        "geom": dict(gw=gw, gl=gl, w=w, x0=x0, span=span)})
    return out


def lte_geometry(c):
    g = c["geom"]
    gl, w, x0, span = g["gl"], g["w"], g["x0"], g["span"]
    y0 = gl + c["height_mm"]
    pts = meander_pts(x0, y0, span, c["n_limbs"], c["amplitude_mm"])
    conductors, nodes = [], []
    if c["family"] == "mono":
        # feed rises at x0 straight into the start of the serpentine
        conductors.append(pts)
        feed = (x0, gl, y0)
    else:
        xf = x0 + c["tap_dx_mm"]
        if xf - x0 < w + 0.2:
            msg = "tap too close to the short"
            raise ValueError(msg)
        # split_at refuses a tap that is not on a baseline run of the serpentine
        conductors.append([(x0, gl), (x0, y0)])
        conductors += split_at(pts, (xf, y0))
        nodes.append(x0)
        feed = (xf, gl, y0)
    if c["family"] == "mifa+par":
        xp = g["gw"] - 1.5
        yp = gl + 1.5
        conductors.append([(xp, gl), (xp, yp), (xp - c["par_len_mm"], yp)])
        nodes.append(xp)
    return (0.0, 0.0, g["gw"], gl), conductors, feed, nodes


DUAL_L1 = (16.0, 18.0, 20.0, 22.0)


def dual_candidates(l1s=DUAL_L1):
    out = []
    for l1, l2, h1, h2, tap in itertools.product(l1s,
                                                 (5.0, 6.5, 8.0, 9.5),
                                                 (5.0,), (2.0, 3.0), (3.0, 4.5)):
        out.append({"family": "dual_ifa", "l1_mm": l1, "l2_mm": l2, "h1_mm": h1,
                    "h2_mm": h2, "tap_dx_mm": tap,
                    "geom": dict(gw=50.0, gl=30.0, w=0.6, x0=1.3)})
    return out


def dual_geometry(c):
    g = c["geom"]
    gl, x0 = g["gl"], g["x0"]
    xf = x0 + c["tap_dx_mm"]
    y1, y2 = gl + c["h1_mm"], gl + c["h2_mm"]
    arm1 = [(x0, y1), (xf, y1), (x0 + c["l1_mm"], y1)]
    conductors = [[(x0, gl), (x0, y1)], arm1[:2], arm1[1:],
                  [(xf, y2), (xf, y1)],                      # tap above the branch
                  [(xf, y2), (xf + c["l2_mm"], y2)]]         # the 5 GHz arm
    return (0.0, 0.0, g["gw"], gl), conductors, (xf, gl, y2), [x0]


# ---------------------------------------------------------------- runner
def _solve(args):
    c, mode, kk, nf = args
    try:
        if mode == "lte":
            ground, cond, feed, nodes = lte_geometry(c)
            f = np.linspace(560e6, 1150e6, nf)
            r = m.solve_planar(ground, cond, feed, f, trace_width_mm=c["geom"]["w"],
                               pitch_mm=8.0, seg_mm=2.0, ground_nodes_x=nodes,
                               f_scale=kk["k"])
            bare = coverage(f, r.z_ohm, LTE_BAND, -6.0)
            matched, net = best_l_match(f, r.z_ohm, LTE_BAND, -6.0)
            res = m.resonances(f, r.z_ohm)
            out = {"cov_bare_6db": bare, "cov_lmatch_6db": matched, "lmatch": net,
                   "f_s11_min_hz": res["f_s11_min_hz"], "s11_min_db": res["s11_min_db"],
                   "series_crossings": res["series_crossings"][:3]}
        else:
            ground, cond, feed, nodes = dual_geometry(c)
            f1 = np.linspace(2.1e9, 2.8e9, nf // 2)
            f2 = np.linspace(4.8e9, 6.2e9, nf // 2)
            r1 = m.solve_planar(ground, cond, feed, f1, trace_width_mm=0.6, pitch_mm=3.0,
                                seg_mm=0.8, ground_nodes_x=nodes, f_scale=kk["k24"])
            r2 = m.solve_planar(ground, cond, feed, f2, trace_width_mm=0.6, pitch_mm=3.0,
                                seg_mm=0.8, ground_nodes_x=nodes, f_scale=kk["k5"])
            r = r1
            r.cpu_s += r2.cpu_s
            out = {"cov24_10db": coverage(f1, r1.z_ohm, BLE_BAND, -10.0),
                   "cov5_10db": coverage(f2, r2.z_ohm, W5_BAND, -10.0),
                   "worst24_db": float(m.s11_db(r1.z_ohm[(f1 >= BLE_BAND[0]) & (f1 <= BLE_BAND[1])]).max()),
                   "worst5_db": float(m.s11_db(r2.z_ohm[(f2 >= W5_BAND[0]) & (f2 <= W5_BAND[1])]).max())}
        out.update(segments=r.n_segments, cpu_s=round(r.cpu_s, 2))
    except (ValueError, RuntimeError) as e:
        out = {"error": str(e)}
    return {k: v for k, v in c.items() if k != "geom"} | out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("lte", "dual"))
    ap.add_argument("--k", type=float, default=0.76)
    ap.add_argument("--k24", type=float, default=0.70)
    ap.add_argument("--k5", type=float, default=0.80)
    ap.add_argument("--nf", type=int, default=60)
    ap.add_argument("--procs", type=int, default=4)
    ap.add_argument("--l1", default=None, help="comma list of long-arm lengths (dual)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    l1s = tuple(float(x) for x in a.l1.split(",")) if a.l1 else DUAL_L1
    cands = lte_candidates() if a.mode == "lte" else dual_candidates(l1s)
    kk = {"k": a.k, "k24": a.k24, "k5": a.k5}
    t0 = time.perf_counter()
    with Pool(a.procs) as pool:
        rows = pool.map(_solve, [(c, a.mode, kk, a.nf) for c in cands], chunksize=1)
    wall = time.perf_counter() - t0
    ok = [r for r in rows if "error" not in r]
    key = (lambda r: (r["cov_lmatch_6db"], r["cov_bare_6db"])) if a.mode == "lte" else \
        (lambda r: min(r["cov24_10db"], r["cov5_10db"]))
    ok.sort(key=key, reverse=True)
    summary = {"mode": a.mode, "k": kk, "candidates": len(cands), "solved": len(ok),
               "errors": len(rows) - len(ok), "wall_s": round(wall, 1),
               "cpu_s_total": round(sum(r["cpu_s"] for r in ok), 1),
               "top": ok[:15]}
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1))
    print(json.dumps({k: v for k, v in summary.items() if k != "top"}))
    for r in ok[:15]:
        print(json.dumps(r))


if __name__ == "__main__":
    main()
