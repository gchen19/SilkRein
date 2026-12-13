#!/usr/bin/env python3
"""SR-3305 — what a declared solder mask does to a microstrip in FDTD, and what
it costs to mesh it.

One through line on the MSL-port rig of ``simulate_microstrip`` (zero-thickness
PEC trace, PEC ground wall, port-derived Z0 and beta), solved bare and coated,
each pair on ONE mesh so the mesh's own error cancels in the ratio:

* ``coarse``   — the rig's own z lines; the coat homogenised into the first
  cell above the laminate (:mod:`silkroute.em.openems.mask_coat`) — what the
  IFA tuner's rig does;
* ``foil``     — one more z line 35 um above the laminate (the cell an exported
  board has for its outer copper); the coat homogenised into that cell;
* ``resolved`` — a z line on each face of the coat, the coat drawn as the
  isotropic dielectric it is. The reference, and the cost of meshing it.

Each masked / bare ratio is printed beside the repo's closed-form one
(``line_models.microstrip_mask_ratio`` / ``microstrip_mask_eps_eff``, the 2-D
boundary-element solve of the conformal coat on 35 um copper).

    PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \
        kicad_mcp/scripts/openems_3305_mask_shift.py --out <dir> [--case thin]

One solve at a time on this box: run ``ci_solver_job.py --wait`` first.
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)
import numpy as np

C0 = 299792458.0
CASES = {
    # name: (h mm, eps_r, f_max Hz) — width is the bare 50 ohm one
    "thick": (0.8, 4.4, 6e9),
    "thin": (0.2, 4.4, 6e9),
}
MASK = {"thickness_mm": 0.01524, "epsilon_r": 3.8, "over_laminate_mm": 0.03048}
COPPER_MM = 0.035


def _solve(tag: str, *, h: float, eps_r: float, w: float, f_max: float, mesh_kind: str,
           coat: str | None, out: Path, length_mm: float = 90.0) -> dict:
    from CSXCAD import ContinuousStructure
    from silkroute.core.analysis.mask_declared import mask_of
    from silkroute.em.openems.health import engine_call
    from silkroute.em.openems.mask_coat import paint_sheet_rig
    from silkroute.em.openems.mesh import add_edge, lambda_resolution_mm
    from silkroute.em.openems.ports import add_msl_port_pair, set_microstrip_boundaries
    from silkroute.em.openems.run_board import _new_fdtd

    mask = mask_of(MASK)
    res = lambda_resolution_mm(f_max, eps_r, n=50)
    half_w = max(10.0 * h, 5.0 * w, 4.0)
    fdtd = _new_fdtd(200000, 1e-4, f_max)
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    set_microstrip_boundaries(fdtd)
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)
    board = (0.0, -half_w, length_mm, half_w)
    sub = csx.AddMaterial("substrate", epsilon=eps_r)
    sub.AddBox([board[0], board[1], 0.0], [board[2], board[3], h], priority=0)
    trace = csx.AddMetal("trace")
    strip = (0.0, -w / 2.0, length_mm, w / 2.0)

    z_lines = list(np.linspace(0.0, h, 5))
    cell = {"coarse": h / 4.0, "foil": COPPER_MM}.get(mesh_kind)
    if mesh_kind in ("coarse", "foil"):
        z_lines.append(h + cell)
        if coat:
            paint_sheet_rig(csx, np, mask, layer="F.Cu", z_face=h, sign=1,
                            cell_mm=cell, board=board, copper_rects=[strip])
    elif mesh_kind == "resolved":
        z_lines += [h + mask.thickness_mm, h + mask.base_mm]
        if coat:
            m = csx.AddMaterial("mask", epsilon=mask.eps_r)
            m.AddBox([board[0], board[1], h], [board[2], board[3], h + mask.base_mm],
                     priority=1)
            air = csx.AddMaterial("mask_air", epsilon=1.0)   # coat over the strip is thinner
            air.AddBox([strip[0], strip[1], h + mask.thickness_mm],
                       [strip[2], strip[3], h + mask.base_mm], priority=2)
    else:
        raise ValueError(mesh_kind)

    add_edge(mesh, "x", 0.0, res)
    add_edge(mesh, "x", length_mm, res)
    mesh.SmoothMeshLines("x", res)
    add_edge(mesh, "y", -w / 2.0, res)
    add_edge(mesh, "y", w / 2.0, res)
    mesh.SmoothMeshLines("y", res / 4.0)
    mesh.AddLine("y", [board[1], board[3]])
    mesh.SmoothMeshLines("y", res)
    mesh.AddLine("z", z_lines)
    mesh.AddLine("z", h + max(10.0 * h, 2.0))
    mesh.SmoothMeshLines("z", res)
    ports = add_msl_port_pair(fdtd, trace, x_ends=(0.0, length_mm), y_center=0.0,
                              width_mm=w, z_trace=h, z_gnd=0.0, resolution_mm=res)
    lines = {ax: np.asarray(mesh.GetLines(ax)) for ax in "xyz"}
    d_min = {ax: float(np.min(np.diff(v))) for ax, v in lines.items()}
    # the CFL bound of the smallest cell in each axis, at once (an upper bound
    # on how small dt can be; the engine's own figure is in its log)
    dt_cfl = 1e-3 / (C0 * math.sqrt(sum(1.0 / d ** 2 for d in d_min.values())))
    path = out / tag
    path.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    engine_call(fdtd, str(path), cleanup=True, verbose=0)
    wall = time.time() - t0
    f = np.linspace(f_max / 100.0, f_max, 401)
    p0 = ports[0]
    p0.CalcPort(str(path), f)
    mid = (f >= 0.2 * f_max) & (f <= 0.8 * f_max)
    z0 = float(np.mean(np.real(np.atleast_1d(p0.Z_ref))[mid]))
    beta = np.real(np.atleast_1d(p0.beta))
    eps_eff = float(np.mean(((beta * C0 / (2 * math.pi * f)) ** 2)[mid]))
    return {"tag": tag, "mesh": mesh_kind, "coat": coat, "z0_ohm": z0, "eps_eff": eps_eff,
            "wall_s": round(wall, 1), "cells": int(np.prod([len(v) for v in lines.values()])),
            "min_cell_mm": {k: round(v, 6) for k, v in d_min.items()},
            "dt_cfl_bound_s": dt_cfl}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--case", choices=sorted(CASES), action="append")
    ap.add_argument("--mesh", choices=("coarse", "foil", "resolved"), action="append")
    args = ap.parse_args()
    from silkroute.core.analysis import line_models
    from silkroute.core.analysis.tline import solve_width_for_z0

    report = {"mask": MASK, "copper_mm": COPPER_MM, "kicad_mcp": kicad_mcp.__path__[0],
              "cases": {}}
    for name in args.case or sorted(CASES):
        h, eps_r, f_max = CASES[name]
        w = round(solve_width_for_z0(50.0, h, COPPER_MM, eps_r), 4)
        margs = (w, h, COPPER_MM, eps_r, MASK["thickness_mm"], MASK["epsilon_r"],
                 MASK["over_laminate_mm"])
        z_ratio = line_models.microstrip_mask_ratio(*margs)
        # one solve, one air capacitance: eps_eff scales as 1 / ratio^2
        closed = {"z0_ratio": z_ratio, "eps_eff_ratio": 1.0 / z_ratio ** 2,
                  "eps_eff_masked": line_models.microstrip_mask_eps_eff(*margs)}
        rows = []
        for mesh_kind in args.mesh or ("coarse", "foil", "resolved"):
            pair = [_solve(f"{name}-{mesh_kind}-{'coat' if c else 'bare'}", h=h, eps_r=eps_r,
                           w=w, f_max=f_max, mesh_kind=mesh_kind, coat=c, out=args.out)
                    for c in (None, "mask")]
            bare, coat = pair
            rows.append({
                "mesh": mesh_kind, "bare": bare, "coated": coat,
                "z0_ratio": coat["z0_ohm"] / bare["z0_ohm"],
                "eps_eff_ratio": coat["eps_eff"] / bare["eps_eff"]})
            print(f"{name:6s} {mesh_kind:9s} Z0 {bare['z0_ohm']:.3f} -> {coat['z0_ohm']:.3f} "
                  f"({100 * (rows[-1]['z0_ratio'] - 1):+.2f} %, closed form "
                  f"{100 * (closed['z0_ratio'] - 1):+.2f} %)  eps_eff "
                  f"{bare['eps_eff']:.4f} -> {coat['eps_eff']:.4f} "
                  f"({100 * (rows[-1]['eps_eff_ratio'] - 1):+.2f} %, closed form "
                  f"{100 * (closed['eps_eff_ratio'] - 1):+.2f} %)  wall {bare['wall_s']:.0f} s / "
                  f"{coat['wall_s']:.0f} s, min z cell {bare['min_cell_mm']['z']} mm, "
                  f"dt bound {bare['dt_cfl_bound_s']:.3e} s", flush=True)
        report["cases"][name] = {"h_mm": h, "eps_r": eps_r, "width_mm": w, "f_max_hz": f_max,
                                 "closed_form": closed, "rows": rows}
        (args.out / "mask_shift.json").write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
