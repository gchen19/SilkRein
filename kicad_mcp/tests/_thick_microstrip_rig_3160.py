"""SR-3160 — one microstrip FDTD rig with REAL copper thickness.

Every other openEMS rig in the repo draws its copper as a zero-thickness
sheet, where the thin-strip effective permittivity is the right one. This rig
draws the trace as a 3-D PEC box ``thickness_mm`` tall (or, as the control,
as a sheet on the SAME mesh) and reads the effective permittivity from the
solved fields, so the closed forms can be held to a full-wave answer that
carries the thickness.

How it stays clear of the SR-476 trap (a thin-core "thickness" term that was a
coarse-mesh artefact, ``design/openems_378_coreres_sweep_2026-07-24.md``):

* the mesh is keyed on the copper, not on a wavelength: the cell at the trace
  corners is ``thickness / cells_in_thickness`` in y and z, every metal edge
  is a mesh line, and the cells grow by at most 1.3x away from them;
* the sheet control is solved on the identical mesh (the lines through the
  copper stay), so thick minus sheet is one mesh's answer to one question;
* the caller solves a ladder of ``cells_in_thickness`` and reports the spread.

eps_eff is read three ways from one solve, none of which sees the ports:

* ``three_probe`` (primary): five voltage probes (ground to the copper's
  underside) a fixed spacing apart; for any three equidistant points on a
  uniform line ``V[k-1] + V[k+1] = 2 cos(beta d) V[k]`` whatever the reflected
  wave is;
* ``phase_slope``: the phase of ``V[4] / V[0]`` over ``4 d`` (assumes a pure
  travelling wave: the difference from the first is the reflection's size);
* ``msl_port``: the beta openEMS's own MSL port derives.

``two_length_eps_eff`` is the classic two-solve version (S21 phase between
the ports' measurement planes, two line lengths), kept as a cross-check.

Not a product module: nothing in the product draws thick copper. Run as a
script (``python -m tests._thick_microstrip_rig_3160 --help``) to record a
ladder; ``tests/test_eps_eff_thick_copper_3160.py`` runs its coarsest rung
under ``-m openems``.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import tempfile
import time
from pathlib import Path

import numpy as np

C0_MM_PER_S = 299792458.0e3

#: The SR-3160 confirmation case: the issue's 0.0994 mm prepreg / 50 ohm row
#: (t/h 0.35, where the thin-strip and thick-strip forms are 6 % apart).
CASE = {"width_mm": 0.175, "height_mm": 0.0994, "thickness_mm": 0.035, "eps_r": 4.1}

GROWTH = 1.3            # largest cell-to-cell ratio
COARSE_MM = 0.15        # largest transverse cell, far from the trace
MARGIN_MM = 2.0         # air beside and above the trace (20 h): MUR sits there


def graded(a: float, b: float, d0: float, *, both: bool, cap: float) -> np.ndarray:
    """Mesh lines from ``a`` to ``b``: first cell about ``d0`` at ``a`` (and at
    ``b`` when ``both``), growing by ``GROWTH`` up to ``cap``; the steps are
    scaled together so the last line lands on ``b``."""
    span = b - a
    target = span / 2.0 if both else span
    steps, d = [], d0
    while sum(steps) < target - 1e-12:
        steps.append(min(d, cap))
        d *= GROWTH
    steps = np.array(steps) * target / sum(steps)
    if both:
        steps = np.concatenate([steps, steps[::-1]])
    return a + np.concatenate([[0.0], np.cumsum(steps)])


def transverse_lines(width_mm: float, height_mm: float, thickness_mm: float,
                     cells_in_thickness: int,
                     margin_mm: float = MARGIN_MM) -> tuple[np.ndarray, np.ndarray]:
    """``(y, z)`` mesh lines. The cell is ``thickness / cells_in_thickness`` at
    the trace's four corners; the copper's faces are mesh lines."""
    d = thickness_mm / cells_in_thickness
    hw = width_mm / 2.0
    inside = graded(-hw, hw, d, both=True, cap=width_mm / 4.0)
    right = graded(hw, hw + margin_mm, d, both=False, cap=COARSE_MM)
    y = np.unique(np.round(np.concatenate([-right[::-1], inside, right]), 9))
    below = height_mm - graded(0.0, height_mm, d, both=False, cap=height_mm / 4.0)[::-1]
    copper = np.linspace(height_mm, height_mm + thickness_mm, cells_in_thickness + 1)
    top = height_mm + thickness_mm
    above = graded(top, top + margin_mm, d, both=False, cap=COARSE_MM)
    z = np.unique(np.round(np.concatenate([below, copper, above]), 9))
    return y, z


def _build(c: dict, *, thick: bool, cells_in_thickness: int, length_mm: float,
           dx_mm: float, probe_spacing_mm: float, f_max_hz: float,
           end_criteria: float, max_timesteps: int, margin_mm: float):
    """The engine, its two MSL ports, the probe names and their x, and the
    mesh lines ``(x, y, z)``."""
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    from kicad_mcp.openems.ports import add_msl_port_pair, set_microstrip_boundaries

    w, h, t, er = c["width_mm"], c["height_mm"], c["thickness_mm"], c["eps_r"]
    fdtd = openEMS(NrTS=max_timesteps, EndCriteria=end_criteria)
    fdtd.SetGaussExcite(f_max_hz / 2.0, f_max_hz / 2.0)
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    set_microstrip_boundaries(fdtd)      # PML_8 on x, MUR on y and z-max, PEC ground
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)

    half = length_mm / 2.0
    nx = round(length_mm / dx_mm)
    x = np.round(np.linspace(-half, half, nx + 1), 9)
    y, z = transverse_lines(w, h, t, cells_in_thickness, margin_mm)
    mesh.AddLine("x", x)
    mesh.AddLine("y", y)
    mesh.AddLine("z", z)

    substrate = csx.AddMaterial("substrate", epsilon=er)
    substrate.AddBox([-half, y[0], 0.0], [half, y[-1], h], priority=0)
    trace = csx.AddMetal("trace")
    if thick:
        trace.AddBox([-half, -w / 2.0, h], [half, w / 2.0, h + t], priority=10)
    ports = add_msl_port_pair(fdtd, trace, x_ends=(-half, half), y_center=0.0,
                              width_mm=w, z_trace=h, z_gnd=0.0, resolution_mm=dx_mm,
                              feed_shift_cells=12.0)

    step = round(probe_spacing_mm / dx_mm)
    mid = nx // 2
    probe_x = [float(x[mid + (k - 2) * step]) for k in range(5)]
    names = []
    for k, xk in enumerate(probe_x):
        name = f"vline{k}"
        probe = csx.AddProbe(name, p_type=0)
        probe.AddBox([xk, 0.0, 0.0], [xk, 0.0, h])
        names.append(name)
    return fdtd, ports, names, probe_x, (x, y, z)


def _read(path: str, ports, names: list[str], probe_x: list[float],
          length_mm: float, f: np.ndarray) -> dict:
    """The three eps_eff readings, the S21 phase between the ports'
    measurement planes, and how far the centre probe had rung down."""
    from openEMS.ports import UI_data

    omega = 2.0 * math.pi * f
    ui = UI_data(names, path, f)
    v = np.array(ui.ui_f_val)
    d = probe_x[1] - probe_x[0]
    theta = np.real(np.arccos(
        np.array([(v[k - 1] + v[k + 1]) / (2.0 * v[k]) for k in (1, 2, 3)])))
    beta3 = theta.mean(axis=0) / d                                   # rad / mm
    spread3 = np.ptp(theta, axis=0) / d
    slope = -np.unwrap(np.angle(v[4] / v[0])) / (4.0 * d)
    eps3 = (beta3 * C0_MM_PER_S / omega) ** 2
    eps_slope = (slope * C0_MM_PER_S / omega) ** 2

    p0, p1 = ports
    for p in ports:
        p.CalcPort(path, f, ref_impedance=50.0)
    s21 = p1.uf_ref / p0.uf_inc
    plane_mm = float(length_mm - p0.measplane_shift - p1.measplane_shift)
    p0.CalcPort(path, f)
    beta_port = np.real(np.atleast_1d(p0.beta)) * 1e-3               # rad / mm
    eps_port = (beta_port * C0_MM_PER_S / omega) ** 2

    def pick(arr, ghz):
        return float(arr[int(np.argmin(np.abs(f - ghz * 1e9)))])

    v_t = np.array(ui.ui_val[2])
    return {
        "probe_spacing_mm": round(d, 6),
        "eps_eff": {
            "three_probe": round(float(eps3.mean()), 5),
            "three_probe_band_min_max": [round(float(eps3.min()), 5),
                                         round(float(eps3.max()), 5)],
            "three_probe_at_ghz": {str(g): round(pick(eps3, g), 5) for g in (5, 10, 15)},
            "three_probe_triplet_spread": round(float((2 * spread3 / beta3).mean()), 6),
            "phase_slope": round(float(eps_slope.mean()), 5),
            "msl_port": round(float(eps_port.mean()), 5),
        },
        "z0_port_ohm": round(float(np.real(np.atleast_1d(p0.Z_ref)).mean()), 3),
        "s21_phase_rad": [float(a) for a in np.unwrap(np.angle(s21))],
        "measurement_plane_distance_mm": plane_mm,
        "tail_over_peak": float(np.max(np.abs(v_t[-max(8, len(v_t) // 50):]))
                                / np.max(np.abs(v_t))),
        "samples": len(v_t),
        "t_end_ns": round(float(ui.ui_time[2][-1]) * 1e9, 4),
    }


def solve(*, thick: bool, cells_in_thickness: int, length_mm: float = 16.0,
          dx_mm: float = 0.05, probe_spacing_mm: float = 3.0, f_max_hz: float = 20e9,
          end_criteria: float = 1e-5, max_timesteps: int = 2_000_000,
          n_freq: int = 61, threads: int = 4, sim_dir: str | None = None,
          margin_mm: float = MARGIN_MM, case: dict | None = None) -> dict:
    """Solve the line once. ``thick=False`` is the sheet control on the same
    mesh. Returns the mesh's numbers and the eps_eff readings (see the module
    docstring) on ``n_freq`` points from ``f_max / 4`` to ``3 f_max / 4``."""
    from kicad_mcp.openems.health import engine_call

    c = dict(case or CASE)
    w, h, t = c["width_mm"], c["height_mm"], c["thickness_mm"]
    fdtd, ports, names, probe_x, (x, y, z) = _build(
        c, thick=thick, cells_in_thickness=cells_in_thickness, length_mm=length_mm,
        dx_mm=dx_mm, probe_spacing_mm=probe_spacing_mm, f_max_hz=f_max_hz,
        end_criteria=end_criteria, max_timesteps=max_timesteps, margin_mm=margin_mm)

    own_dir = sim_dir is None
    path = sim_dir or tempfile.mkdtemp(prefix="thick_ms_3160_")
    started = time.monotonic()
    engine_call(fdtd, path, cleanup=True, verbose=0, numThreads=threads)
    wall_s = time.monotonic() - started
    f = np.linspace(f_max_hz / 4.0, 0.75 * f_max_hz, n_freq)
    read = _read(path, ports, names, probe_x, length_mm, f)
    if own_dir:
        shutil.rmtree(path, ignore_errors=True)

    return {
        "case": c, "thick": bool(thick), "cells_in_thickness": int(cells_in_thickness),
        "cell_at_corner_um": round(t / cells_in_thickness * 1e3, 3),
        "length_mm": length_mm, "dx_mm": dx_mm, "margin_mm": margin_mm,
        "mesh": {"nx": len(x) - 1, "ny": len(y) - 1, "nz": len(z) - 1,
                 "cells": int((len(x) - 1) * (len(y) - 1) * (len(z) - 1)),
                 "cells_under_trace": int(np.sum((z > 1e-9) & (z <= h + 1e-9))),
                 "cells_across_width": int(np.sum((y > -w / 2 + 1e-9) & (y <= w / 2 + 1e-9)))},
        "f_band_ghz": [float(f[0] / 1e9), float(f[-1] / 1e9)],
        **read,
        "freq_hz": [float(a) for a in f],
        "wall_s": round(wall_s, 1), "threads": threads,
    }


def two_length_eps_eff(short: dict, long: dict) -> float:
    """eps_eff from two solves that differ only in line length: the S21 phase
    between the measurement planes grows by ``beta * (extra length)``."""
    extra = long["measurement_plane_distance_mm"] - short["measurement_plane_distance_mm"]
    f = np.array(short["freq_hz"])
    dphi = -(np.array(long["s21_phase_rad"]) - np.array(short["s21_phase_rad"]))
    beta = dphi / extra
    # the unwrap of each solve starts from its own branch: put the difference
    # on the branch nearest the in-solve reading
    guess = math.sqrt(long["eps_eff"]["three_probe"]) * 2.0 * math.pi * f / C0_MM_PER_S
    beta = beta + np.round((guess - beta) * extra / (2.0 * math.pi)) * 2.0 * math.pi / extra
    return float(np.mean((beta * C0_MM_PER_S / (2.0 * math.pi * f)) ** 2))


def references(case: dict | None = None) -> dict:
    """The closed forms and the 2-D oracle for the rig's cross-section, with
    the copper thickness and without it (the oracle's "sheet" is 0.1 um)."""
    from kicad_mcp.analysis import line_models as lm
    from tests._fd_line_oracle import fd_line

    c = dict(case or CASE)
    w, h, t, er = c["width_mm"], c["height_mm"], c["thickness_mm"], c["eps_r"]
    thin = (er + 1.0) / 2.0 + (er - 1.0) / 2.0 * (1.0 + 12.0 * h / w) ** -0.5
    return {"thin_strip_hammerstad": thin,
            "hj_thick": lm.microstrip_eps_eff_hj(w, h, t, er),
            "hj_sheet": lm.microstrip_eps_eff_hj(w, h, 0.0, er),
            "oracle_2d_thick": fd_line("microstrip", w, h, t, er)[1],
            "oracle_2d_sheet": fd_line("microstrip", w, h, 1e-4, er)[1]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--copper", choices=["thick", "sheet"], required=True)
    ap.add_argument("--cells", type=int, required=True, help="cells in the copper thickness")
    ap.add_argument("--length", type=float, default=16.0)
    ap.add_argument("--dx", type=float, default=0.05)
    ap.add_argument("--margin", type=float, default=MARGIN_MM)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    res = solve(thick=a.copper == "thick", cells_in_thickness=a.cells,
                length_mm=a.length, dx_mm=a.dx, margin_mm=a.margin, threads=a.threads)
    a.out.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps({k: res[k] for k in ("thick", "cells_in_thickness", "mesh",
                                           "eps_eff", "z0_port_ohm", "tail_over_peak",
                                           "t_end_ns", "wall_s")}, indent=1))


if __name__ == "__main__":
    main()
