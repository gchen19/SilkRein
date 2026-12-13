"""SR-3395 experiment 2 — EMerge (FEM) on a committed openEMS IFA board.

Research script, not product code. EMerge is GPL-2.0 (pip ``emerge``); run it
from a scratch venv, never the repo venv:

    python -m venv venv_emerge && venv_emerge/bin/pip install emerge
    OMP_NUM_THREADS=4 nice -n 10 venv_emerge/bin/python antenna_emerge_ifa.py \
        --result ../tests/fixtures/openems_2442/ble_ifa.ifa_result.json --out emerge_ble.json

It reads ``best.layout`` / ``best.setup`` / ``best.loss_model`` from the
committed ``*.ifa_result.json`` — the same copper the openEMS gate-mesh solve
was run on — builds it as PEC sheets on an FR4 block (a PEC box for the short's
via wall), a lumped port across the substrate at ``layout.port_at`` with the
feed strip's width, and a first-order absorbing boundary ``--margin-mm`` out,
then sweeps |S11| / Zin and compares with the openEMS ``band_trace``.
Copper is PEC (openEMS's run used a ConductingSheet at 5.8e7 S/m; SR-1345
measured the conductor model ~8x smaller an effect than the laminate).
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np


def s11_to_z(s: np.ndarray, z0: float = 50.0) -> np.ndarray:
    return z0 * (1 + s) / (1 - s)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--result", required=True)
    ap.add_argument("--out", default="emerge_ifa.json")
    ap.add_argument("--fmin", type=float, default=2.0e9)
    ap.add_argument("--fmax", type=float, default=3.0e9)
    ap.add_argument("--npts", type=int, default=11)
    ap.add_argument("--resolution", type=float, default=0.25,
                    help="EMerge mesh resolution as a fraction of the wavelength")
    ap.add_argument("--copper-size-mm", type=float, default=1.0,
                    help="mesh size on copper boundaries")
    ap.add_argument("--margin-mm", type=float, default=None,
                    help="air margin to the absorbing boundary (default lambda/4 at f_res)")
    ap.add_argument("--amr-steps", type=int, default=0,
                    help="adaptive mesh refinement passes (0 = none)")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--solver", default=None,
                    help="em.solvers name (SuperLU, Pardiso, Sparta...); default is "
                         "EMerge's automatic pick, which is Sparta (AGPL-3.0) when installed")
    a = ap.parse_args()

    import emerge as em

    t_all = time.perf_counter()
    d = json.loads(Path(a.result).read_text())
    d = d.get("result", d)
    b = d["best"]
    lay, setup = b["layout"], b["setup"]
    loss = b.get("loss_model") or {}
    mm = 1e-3
    h = setup["h_mm"]
    tand = 0.0 if loss.get("lossless", True) else float(loss.get("loss_tangent") or 0.0)

    model = em.Simulation("IFA_3395")
    if a.solver:
        model.set_solver(getattr(em.solvers, a.solver))
    bl, bw = lay["board_l_mm"], lay["board_w_mm"]
    sub = em.geo.Box(bl * mm, bw * mm, h * mm, position=(0, 0, -h * mm))
    sub.set_material(em.Material(setup["eps_r"], tand=tand, color="#207020",
                                 opacity=0.9)).prio_down()

    def plate(r):
        x1, y1, x2, y2 = r
        return em.geo.XYPlate((x2 - x1) * mm, (y2 - y1) * mm, position=(x1 * mm, y1 * mm, 0))

    top_rects = [*lay["arm_rects"], lay["short"], lay["feed_ms"], lay["feed_tap"]]
    top = em.geo.unite(*[plate(r) for r in top_rects]).set_material(em.lib.PEC)
    gx1, gy1, gx2, gy2 = lay["ground"]
    gnd = em.geo.XYPlate((gx2 - gx1) * mm, (gy2 - gy1) * mm,
                         position=(gx1 * mm, gy1 * mm, -h * mm)).set_material(em.lib.PEC)
    vx1, vy1, vx2, vy2 = lay["short_via"]
    via = em.geo.Box((vx2 - vx1) * mm, (vy2 - vy1) * mm, h * mm,
                     position=(vx1 * mm, vy1 * mm, -h * mm)).set_material(em.lib.PEC)
    fx1, fy0, fx2, _ = lay["feed_ms"]
    fw = fx2 - fx1
    port = em.geo.Plate(np.array([fx1 * mm, fy0 * mm, -h * mm]),
                        np.array([fw * mm, 0, 0]), np.array([0, 0, h * mm]))
    f_res = b["resonance"]["f_res_hz"]
    margin_mm = a.margin_mm or 299_792_458.0 / f_res / 4 * 1e3
    m = margin_mm * mm
    air = em.geo.open_region(m, m, m).background()

    model.mw.set_resolution(a.resolution)
    model.mw.set_frequency_range(a.fmin, a.fmax, a.npts)
    model.commit_geometry()
    model.mesher.set_boundary_size(top, a.copper_size_mm * mm)
    model.mesher.set_face_size(port, min(0.5, fw / 3) * mm)
    t0 = time.perf_counter()
    model.generate_mesh()
    t_mesh = time.perf_counter() - t0
    model.mw.bc.LumpedPort(port, 1, width=fw * mm, height=h * mm, direction=em.ZAX, Z0=50)
    model.mw.bc.AbsorbingBoundary(air.boundary())
    _ = via, gnd
    t0 = time.perf_counter()
    if a.amr_steps:
        model.adaptive_mesh_refinement(max_steps=a.amr_steps, min_refined_passes=1,
                                       frequency=b["resonance"]["f_res_hz"],
                                       nthreads=a.threads)
    t_amr = time.perf_counter() - t0
    t0 = time.perf_counter()
    data = model.mw.run_sweep(nthreads=a.threads)
    t_sweep = time.perf_counter() - t0
    f_pts = np.asarray(data.scalar.grid.freq)
    s_pts = np.asarray(data.scalar.grid.S(1, 1)).ravel()
    fd = np.linspace(a.fmin, a.fmax, 1001)
    sd = np.asarray(data.scalar.grid.model_S(1, 1, fd)).ravel()
    zd = s11_to_z(sd)
    sdb = 20 * np.log10(np.abs(sd))
    i = int(np.argmin(sdb))
    xc = []
    for k in range(len(fd) - 1):
        if zd.imag[k] < 0 <= zd.imag[k + 1]:
            xc.append([float(fd[k]), float(zd.real[k])])
    n_tets = None
    try:
        n_tets = int(model.mesh.n_tets)
    except AttributeError:
        pass

    bt = b["resonance"].get("band_trace") or {}
    oe = {"f_res_hz": b["resonance"]["f_res_hz"], "s11_min_db": b["resonance"]["s11_min_db"],
          "r_at_res_ohm": b["resonance"]["r_at_res_ohm"],
          "x_at_res_ohm": b["resonance"]["x_at_res_ohm"],
          "bw_10db_hz": b["resonance"].get("bw_10db_hz"),
          "band_10db_hz": b["resonance"].get("band_10db_hz"),
          "cells": setup.get("cells")}
    below = fd[sdb <= -10]
    out = {"result_file": a.result, "args": vars(a), "tand": tand,
           "emerge": {"f_s11_min_hz": float(fd[i]), "s11_min_db": float(sdb[i]),
                      "z_at_min": [float(zd[i].real), float(zd[i].imag)],
                      "band_10db_hz": ([float(below.min()), float(below.max())]
                                       if below.size else None),
                      "series_crossings": xc, "margin_mm": round(margin_mm, 1),
                      "n_tets": n_tets,
                      "points": [[float(f), float(20 * np.log10(abs(s)))]
                                 for f, s in zip(f_pts, s_pts, strict=True)],
                      "wall_mesh_s": round(t_mesh, 1), "wall_amr_s": round(t_amr, 1),
                      "wall_sweep_s": round(t_sweep, 1),
                      "wall_total_s": round(time.perf_counter() - t_all, 1)},
           "openems": oe}
    if bt:
        fo = np.asarray(bt["f_hz"])
        so = np.asarray(bt["s11_db"])
        sel = (fo >= a.fmin) & (fo <= a.fmax)
        out["s11_db_rms_diff_vs_openems"] = float(np.sqrt(np.mean(
            (np.interp(fo[sel], fd, sdb) - so[sel]) ** 2)))
        zo = np.asarray(bt["re_z_ohm"]) + 1j * np.asarray(bt["im_z_ohm"])
        out["openems"]["f_s11_min_hz"] = float(fo[int(np.argmin(so))])
        out["openems"]["series_crossings"] = [
            [float(fo[k]), float(zo.real[k])] for k in range(len(fo) - 1)
            if zo.imag[k] < 0 <= zo.imag[k + 1]]
    out["s11_min_freq_diff_pct"] = 100 * (out["emerge"]["f_s11_min_hz"]
                                          / oe.get("f_s11_min_hz", oe["f_res_hz"]) - 1)
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "args"}, indent=1))


if __name__ == "__main__":
    main()
