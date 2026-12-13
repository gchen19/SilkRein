"""SR-3395 — EMerge confirmation of a NEC-screened planar antenna.

Research script, not product code (EMerge GPL-2.0; scratch venv only). Takes a
candidate from ``antenna_nec_screen`` (its ``lte`` / ``dual`` geometry) and
solves it WITH the substrate: every conductor centreline becomes a PEC strip of
the trace width on top of an FR4 block, the counterpoise is a PEC sheet on the
same (top) layer, and the source is an in-plane lumped port bridging a
``gap_mm`` slot between the ground edge and the feed strip — the NEC delta gap,
moved onto copper (the layout of the TI AN043 IFA EMerge ships as demo21).

    venv_emerge/bin/python antenna_emerge_planar.py --screen lte.json --rank 0 \
        --mode lte --h-mm 1.6 --eps-r 4.4 --tand 0.02 --out lte_top0.json
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

import antenna_nec_screen as scr


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--screen", required=True)
    ap.add_argument("--rank", type=int, default=0)
    ap.add_argument("--mode", choices=("lte", "dual"), required=True)
    ap.add_argument("--h-mm", type=float, default=1.6)
    ap.add_argument("--eps-r", type=float, default=4.4)
    ap.add_argument("--tand", type=float, default=0.02)
    ap.add_argument("--gap-mm", type=float, default=0.5)
    ap.add_argument("--resolution", type=float, default=0.2)
    ap.add_argument("--copper-size-mm", type=float, default=1.0)
    ap.add_argument("--bands", default=None, help="fmin,fmax,n[;fmin,fmax,n]")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--solver", default="Pardiso")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    import emerge as em

    t_all = time.perf_counter()
    cand = json.loads(Path(a.screen).read_text())["summary"]["top"][a.rank]
    if a.mode == "lte":
        cand["geom"] = scr.lte_candidates()[0]["geom"]
        ground, conductors, feed, _ = scr.lte_geometry(cand)
        bands = a.bands or "0.55e9,1.15e9,25"
    else:
        cand["geom"] = scr.dual_candidates()[0]["geom"]
        ground, conductors, feed, _ = scr.dual_geometry(cand)
        bands = a.bands or "2.1e9,2.8e9,11;4.8e9,6.2e9,11"
    w = cand["geom"]["w"]
    mm, h = 1e-3, a.h_mm
    gx0, gy0, gx1, gy1 = ground
    xf, y_lo, y_hi = feed
    g = a.gap_mm
    # one rectangle per polyline segment, grown by w/2 on every side (joints
    # overlap, and a strip that starts on the ground edge overlaps the ground);
    # the feed strip starts g above the ground edge — that slot is the port
    strips = []
    for pts in conductors:
        for (xa, ya), (xb, yb) in zip(pts[:-1], pts[1:], strict=True):
            strips.append((min(xa, xb) - w / 2, min(ya, yb) - w / 2,
                           max(xa, xb) + w / 2, max(ya, yb) + w / 2))
    strips.append((xf - w / 2, y_lo + g, xf + w / 2, y_hi + w / 2))
    y_top = max(s[3] for s in strips) + 1.0
    model = em.Simulation("planar_3395")
    model.set_solver(getattr(em.solvers, a.solver))
    sub = em.geo.Box((gx1 - gx0) * mm, (y_top - gy0) * mm, h * mm, position=(gx0 * mm, gy0 * mm, -h * mm))
    sub.set_material(em.Material(a.eps_r, tand=a.tand, color="#207020")).prio_down()
    plates = [em.geo.XYPlate((x2 - x1) * mm, (y2 - y1) * mm, position=(x1 * mm, y1 * mm, 0))
              for x1, y1, x2, y2 in strips if x2 > x1 and y2 > y1]
    plates.append(em.geo.XYPlate((gx1 - gx0) * mm, (gy1 - gy0) * mm, position=(gx0 * mm, gy0 * mm, 0)))
    cu = em.geo.unite(*plates).set_material(em.lib.PEC)
    port = em.geo.Plate(np.array([(xf - w / 2) * mm, gy1 * mm, 0]),
                        np.array([w * mm, 0, 0]), np.array([0, g * mm, 0]))
    f_lo = min(float(b.split(",")[0]) for b in bands.split(";"))
    margin = 299_792_458.0 / f_lo / 4
    air = em.geo.open_region(margin, margin, margin).background()
    sweeps = [tuple(float(x) for x in b.split(",")) for b in bands.split(";")]
    model.mw.set_resolution(a.resolution)
    model.mw.set_frequency_range(sweeps[0][0], sweeps[0][1], int(sweeps[0][2]))
    model.commit_geometry()
    model.mesher.set_boundary_size(cu, a.copper_size_mm * mm)
    model.mesher.set_face_size(port, min(0.25, w / 3) * mm)
    model.generate_mesh()
    model.mw.bc.LumpedPort(port, 1, width=w * mm, height=g * mm, direction=em.YAX, Z0=50)
    model.mw.bc.AbsorbingBoundary(air.boundary())
    out = {"candidate": {k: v for k, v in cand.items() if k != "geom"}, "args": vars(a),
           "sweeps": []}
    for fmin, fmax, n in sweeps:
        model.mw.set_frequency_range(fmin, fmax, int(n))
        t0 = time.perf_counter()
        data = model.mw.run_sweep(nthreads=a.threads)
        fd = np.linspace(fmin, fmax, 401)
        sd = np.asarray(data.scalar.grid.model_S(1, 1, fd)).ravel()
        z = 50 * (1 + sd) / (1 - sd)
        rec = {"fmin": fmin, "fmax": fmax, "n": n, "wall_s": round(time.perf_counter() - t0, 1),
               "f_s11_min_hz": float(fd[np.argmin(np.abs(sd))]),
               "s11_min_db": float(20 * np.log10(np.abs(sd).min())),
               "f_hz": fd[::8].tolist(), "s11_db": (20 * np.log10(np.abs(sd)))[::8].tolist()}
        if a.mode == "lte":
            rec["cov_bare_6db"] = scr.coverage(fd, z, scr.LTE_BAND, -6.0)
            rec["cov_lmatch_6db"], rec["lmatch"] = scr.best_l_match(fd, z, scr.LTE_BAND, -6.0)
        else:
            band = scr.BLE_BAND if fmax < 3e9 else scr.W5_BAND
            rec["cov_10db"] = scr.coverage(fd, z, band, -10.0)
        out["sweeps"].append(rec)
    out["wall_total_s"] = round(time.perf_counter() - t_all, 1)
    try:
        out["n_tets"] = int(model.mesh.n_tets)
    except AttributeError:
        out["n_tets"] = None
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "args"}, indent=1)[:3000])


if __name__ == "__main__":
    main()
