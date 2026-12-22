"""Plane-pair cavity-resonance study helpers (issue SR-91).

The companion to :mod:`kicad_mcp.openems.xtalk` for the *other* residual SR-91
field validation: ``analysis.ac_pdn.analyze_ac_pdn`` models a power/ground
plane pair as one lumped ``plane_capacitance = ε·A/d`` (quasi-static, exact at
DC).  A real plane pair is a 2-D resonant cavity whose modal impedance peaks the
lumped model is blind to.  openEMS is the ground-truth oracle; this module holds
the pieces to drive it and grade the result:

* :func:`cavity_z_peaks` — pure-math peak extraction of ``|Z_in(f)|`` resonances
  from a :func:`kicad_mcp.openems.run.simulate_ports` ``z_in_freq_ohm`` block.
* :func:`compare_modes` — match measured peaks to the closed-form ``f_mn`` table
  (``make_plane_pair.cavity_modes``) within a tolerance; the oracle pass bar.
* :func:`run_cavity_point` — one bare-plane-pair FDTD run end-to-end (solver);
  with ``mirror_plate_mm`` it also names each peak by its mirror symmetry
  (:mod:`.cavity_parity`, #523), which :func:`assign_modes_by_parity` grades.
* :func:`lumped_vs_fdtd_ceiling` — the validity ceiling: the lowest frequency at
  which the lumped ``analyze_ac_pdn`` ``|Z(f)|`` diverges from FDTD ``|Z_in(f)|``.

Framing (per SR-91): openEMS is the anchor, **not** an in-loop tool — nothing here
is wired into ``analyze_ac_pdn``.  Study + verdict:
``design/openems_ac_pdn_cavity_2026-07-13.md``.
"""
from __future__ import annotations

import contextlib
import tempfile
from pathlib import Path
from typing import Optional, Sequence

import numpy as np

from .cavity_parity import (
    DEFAULT_SIGMA_T,
    assign_modes_by_parity,
    damped_spectrum,
    mirror_points,
    parity_class_peaks,
    parity_class_spectra,
)

__all__ = [
    "cavity_z_peaks", "compare_modes", "run_cavity_point",
    "assign_modes_by_parity",
    "lumped_vs_fdtd_ceiling", "loop_inductance_from_s", "run_spreading_point",
]


# ---------------------------------------------------------------------------
# Pure math: peak extraction + mode matching (safe on synthetic data)
# ---------------------------------------------------------------------------


def cavity_z_peaks(
    freq_hz: Sequence[float],
    z_re: Sequence[float],
    z_im: Sequence[float],
    *,
    n_peaks: int = 4,
    min_sep_frac: float = 0.02,
    f_lo_hz: Optional[float] = None,
    f_hi_hz: Optional[float] = None,
) -> list[dict]:
    """The strongest ``|Z_in(f)|`` resonant peaks, sorted by frequency.

    ``|Z| = hypot(re, im)``; a sample is a candidate peak if it strictly exceeds
    both neighbours (interior local maximum).  Candidates are taken strongest-
    first and a new one is kept only if it is at least ``min_sep_frac`` (of its
    own frequency) away from every already-kept peak — so a single broadened
    resonance yields one peak, not a cluster.  Returns up to ``n_peaks`` entries
    ``[{"f_hz", "z_ohm"}]`` sorted ascending in frequency (fewer if the sweep has
    fewer resolved maxima).

    ``f_lo_hz`` / ``f_hi_hz`` restrict the search band.  A vertical port on a
    plane pair sees a large **capacitive** ``|Z|`` below the first cavity mode
    (∝ 1/ωC) and an absorbing-boundary / low-excitation-energy artifact near
    ``f_max``; both carry local maxima larger than the modal peaks, so bound the
    search to where the modes actually live (e.g. ``[1 GHz, f_max·0.8]``).

    Pure math — no solver.  Compares peak *frequencies* (the cavity poles); the
    ``simulate_ports`` vertical-port discontinuity offsets |Z| magnitude, not the
    pole locations.
    """
    f = np.asarray(freq_hz, dtype=float)
    mag = np.hypot(np.asarray(z_re, dtype=float), np.asarray(z_im, dtype=float))
    if f.shape != mag.shape or f.size < 3:
        return []

    lo = f_lo_hz if f_lo_hz is not None else -np.inf
    hi = f_hi_hz if f_hi_hz is not None else np.inf
    in_band = (f >= lo) & (f <= hi)

    # Interior strict local maxima, within the search band.
    interior = np.arange(1, f.size - 1)
    interior = interior[in_band[interior]]
    if interior.size == 0:
        return []
    is_peak = (mag[interior] > mag[interior - 1]) & (mag[interior] > mag[interior + 1])
    cand = interior[is_peak]
    if cand.size == 0:
        return []

    # Greedy strongest-first with a minimum fractional separation.
    order = cand[np.argsort(mag[cand])[::-1]]
    kept: list[int] = []
    for i in order:
        fi = f[i]
        if all(abs(fi - f[j]) >= min_sep_frac * fi for j in kept):
            kept.append(int(i))
        if len(kept) >= n_peaks:
            break

    kept.sort(key=lambda i: f[i])
    return [{"f_hz": float(f[i]), "z_ohm": round(float(mag[i]), 4)} for i in kept]


def compare_modes(
    peak_freqs_hz: Sequence[float],
    expected_modes: Sequence[dict],
    *,
    within_pct: float,
    n_check: Optional[int] = None,
) -> dict:
    """Match the first ``n_check`` closed-form modes to the nearest measured peak.

    ``expected_modes`` is the ``cavity_modes`` table (``[{"m","n","f_hz",...}]``,
    sorted ascending).  Each of the first ``n_check`` (default: all) is paired to
    its nearest *unused* measured peak; the pair passes when the relative
    frequency error is within ``within_pct``.  Returns
    ``{"modes": [{m, n, f_expected_hz, f_measured_hz, err_pct, pass}], "all_pass",
    "n_checked", "within_pct"}``.  A mode with no remaining peak to match records
    ``f_measured_hz=None``, ``pass=False``.
    """
    peaks = [float(p) for p in peak_freqs_hz]
    n = len(expected_modes) if n_check is None else min(n_check, len(expected_modes))
    used: set[int] = set()
    rows: list[dict] = []
    for md in list(expected_modes)[:n]:
        f_exp = float(md["f_hz"])
        avail = [(j, pf) for j, pf in enumerate(peaks) if j not in used]
        if not avail:
            rows.append({"m": md.get("m"), "n": md.get("n"),
                         "f_expected_hz": f_exp, "f_measured_hz": None,
                         "err_pct": None, "pass": False})
            continue
        j, f_meas = min(avail, key=lambda t: abs(t[1] - f_exp))
        used.add(j)
        err_pct = abs(f_meas - f_exp) / f_exp * 100.0
        rows.append({"m": md.get("m"), "n": md.get("n"),
                     "f_expected_hz": f_exp, "f_measured_hz": f_meas,
                     "err_pct": round(err_pct, 3), "pass": err_pct <= within_pct})
    return {"modes": rows, "all_pass": all(r["pass"] for r in rows),
            "n_checked": n, "within_pct": within_pct}


def lumped_vs_fdtd_ceiling(
    lumped_zsweep: dict,
    fdtd_zsweep: dict,
    *,
    tol_db: float = 2.0,
    first_mode_hz: Optional[float] = None,
) -> dict:
    """Validity ceiling — where lumped ``|Z(f)|`` first diverges from FDTD.

    Both args are ``{"freq_hz": [...], "z_ohm": [...]}`` magnitude sweeps
    (``lumped`` from :func:`analyze_ac_pdn`; ``fdtd`` = ``hypot(re, im)`` of a
    :func:`run_cavity_point` result).  They are interpolated (in log|Z| vs
    log-f) onto a common grid spanning their overlap; the ceiling is the lowest
    frequency where ``|20·log10(z_lumped) − 20·log10(z_fdtd)| > tol_db``.
    Returns ``{"ceiling_hz", "first_mode_hz", "N", "tol_db"}`` where
    ``N = first_mode_hz / ceiling_hz`` (the honest "trusted below f10/N" number),
    or ``ceiling_hz=None`` if they never diverge over the overlap.
    """
    fl = np.asarray(lumped_zsweep["freq_hz"], dtype=float)
    zl = np.asarray(lumped_zsweep["z_ohm"], dtype=float)
    ff = np.asarray(fdtd_zsweep["freq_hz"], dtype=float)
    zf = np.asarray(fdtd_zsweep["z_ohm"], dtype=float)

    lo = max(fl.min(), ff.min())
    hi = min(fl.max(), ff.max())
    if not (hi > lo):
        return {"ceiling_hz": None, "first_mode_hz": first_mode_hz,
                "N": None, "tol_db": tol_db}
    grid = np.logspace(np.log10(lo), np.log10(hi), 2000)

    def _interp_db(fx, zx):
        lz = np.interp(np.log10(grid), np.log10(fx), 20.0 * np.log10(np.abs(zx) + 1e-30))
        return lz

    diff = np.abs(_interp_db(fl, zl) - _interp_db(ff, zf))
    over = np.where(diff > tol_db)[0]
    ceiling = float(grid[over[0]]) if over.size else None
    N = (first_mode_hz / ceiling) if (ceiling and first_mode_hz) else None
    return {"ceiling_hz": ceiling, "first_mode_hz": first_mode_hz,
            "N": (round(N, 3) if N else None), "tol_db": tol_db}


# ---------------------------------------------------------------------------
# Solver wrapper (do not call from the default test tier)
# ---------------------------------------------------------------------------


def run_cavity_point(
    pcb_path: Path | str,
    *,
    port_at_mm: Sequence[float],
    f_max_hz: float = 4e9,
    f_min_hz: float = 1e8,
    n_freq: int = 1001,
    port_width_mm: float = 1.0,
    port_axis: str = "y",
    signal_layer: str = "F.Cu",
    ref_layer: str = "B.Cu",
    n_peaks: int = 4,
    search_lo_hz: Optional[float] = None,
    search_hi_hz: Optional[float] = None,
    mesh_override: Optional[dict] = None,
    lambda_frac: int = 50,
    nr_timesteps: int = 60000,
    end_criteria: float = 1e-4,
    region_mm: Optional[tuple] = None,
    sim_dir: Optional[str] = None,
    verbose: int = 0,
    z_air_above_mm: float | None = None,
    z_air_below_mm: float | None = None,
    boundary: str = "PEC",
    mirror_plate_mm: Sequence[float] | None = None,
    sigma_t: float = DEFAULT_SIGMA_T,
    probe_ohm: float = 1e6,
) -> dict:
    """One bare-plane-pair FDTD run → ``|Z_in(f)|`` cavity peaks.

    Drops a single vertical lumped port (``signal_layer`` → ``ref_layer``) at the
    asymmetric interior site ``port_at_mm`` and sweeps to ``f_max_hz``, then peak-
    finds the driven-port ``z_in_freq_ohm`` within ``[search_lo_hz, search_hi_hz]``
    (bound the band above the low-f capacitive tail and below the near-``f_max``
    absorbing-boundary artifact — see :func:`cavity_z_peaks`).  Wraps
    :func:`~kicad_mcp.openems.run.simulate_ports` (solver — do **not** call from
    the default test tier).  Returns ``{ok, peaks, peak_freqs_hz, result,
    sim_path}`` or ``{ok: False, error}``.

    ``region_mm`` crops the exported board to a rectangle before the run
    (issue SR-91 — the crop's open edges make a rectangular plane region its own
    magnetic-side-wall cavity, so the crop dimensions feed the closed form).

    ``lambda_frac`` (λ/N in-plane resolution) matters on via-bearing boards:
    the mesher's thirds-rule straddles off concentric via edges collide when
    ``2·res/3 ≈ r_barrel + r_pad``, leaving a µm sliver cell that collapses the
    CFL timestep ~50× and truncates the excitation pulse (the via-fence study's
    hard-won lesson — λ/50 hits it exactly for a 0.6/0.3 via; λ/55 clears it).

    ``z_air_above_mm`` / ``z_air_below_mm`` pass to ``simulate_ports``; ``None``
    takes its default box (at least 6 mm each side since #103). A closed
    resonator read for its peaks may want a smaller box: the taller MUR air box
    adds spurious in-band peaks of its own (#103).

    The default box is a closed ``"PEC"`` one since #522, and ``"MUR"`` is
    opt-in. Every cavity gate was measured diverging under MUR in the small
    2 / 0.5 mm box: the bare pair within its own window, and the grounded
    and live-rail via fences past ~230-270 k steps, bounded over their 180 k
    windows only by margin (at 3x the energy runs 170 dB over its excitation
    peak). In a PEC box 2 mm above and below, each reads the same mode
    ladder in its window (within 2 %) and rings down, and both fences stay
    bounded at 3x.

    ``boundary`` passes to ``simulate_ports``. The bare
    50 x 30 mm plane pair diverges under MUR in that small box (#431: the
    engine energy left the excitation peak between timestep 25k and 43k and
    grew ~10 orders of magnitude by 58k, with or without laminate loss), so
    its gate solves a closed ``"PEC"`` box instead: stable, and lossless but
    for the port, so it needs a longer ``nr_timesteps`` to resolve the
    (1,1)/(2,0) pair 80 MHz apart. A 35 x 30 mm crop of that pair gains
    energy under MUR in the default box too, slowly (18-fold by 180k), and
    decays in the PEC box (#284).

    ``mirror_plate_mm`` (#523), the plate rectangle ``(x0, y0, x1, y1)``,
    adds three ``probe_ohm`` (1 MΩ: a voltage probe) ports at the port's
    mirror images about the plate's centre lines and returns ``parity``:
    ``{"points_mm", "sigma_t", "sigma_per_s", "window_s", "classes"}``, where
    ``classes`` maps each parity class (``"-+"`` holds (1,0), ``"--"`` (1,1),
    ``"++"`` (2,0) ...) to its strongest ``n_peaks`` peaks in the search
    band, strongest first, read off a spectrum damped by ``sigma_t / T``
    (:mod:`.cavity_parity`). Grade it with :func:`assign_modes_by_parity`.
    The probes need the run's time records, so without a ``sim_dir`` the
    solve runs in a temporary directory removed before returning, and
    ``sim_path`` is ``None``.
    """
    ports = [{"at": [float(p[0]), float(p[1])],
              "width_mm": port_width_mm, "axis": port_axis,
              "signal_layer": signal_layer, "ref_layer": ref_layer}
             for p in ([port_at_mm] if mirror_plate_mm is None
                       else mirror_points(port_at_mm, mirror_plate_mm))]
    for probe in ports[1:]:
        probe["z0"] = float(probe_ohm)
    workdir = contextlib.ExitStack()
    temporary = mirror_plate_mm is not None and sim_dir is None
    if temporary:
        sim_dir = workdir.enter_context(
            tempfile.TemporaryDirectory(prefix="kicad_mcp_cavity_"))
    with workdir:
        out = _solve_and_read(
            pcb_path, ports, signal_layer=signal_layer, ref_layer=ref_layer,
            f_max_hz=f_max_hz, f_min_hz=f_min_hz, n_freq=n_freq,
            boundary=boundary, nr_timesteps=nr_timesteps,
            end_criteria=end_criteria, mesh_override=mesh_override,
            lambda_frac=lambda_frac, region_mm=region_mm, sim_dir=sim_dir,
            verbose=verbose, z_air_above_mm=z_air_above_mm,
            z_air_below_mm=z_air_below_mm, n_peaks=n_peaks,
            search_lo_hz=search_lo_hz, search_hi_hz=search_hi_hz,
            parity=mirror_plate_mm is not None, sigma_t=sigma_t)
    if temporary:
        out["sim_path"] = None
        if isinstance(out.get("result"), dict):
            out["result"]["sim_path"] = None
    return out


def _solve_and_read(pcb_path, ports, *, signal_layer, ref_layer, f_max_hz,
                    f_min_hz, n_freq, boundary, nr_timesteps, end_criteria,
                    mesh_override, lambda_frac, region_mm, sim_dir, verbose,
                    z_air_above_mm, z_air_below_mm, n_peaks, search_lo_hz,
                    search_hi_hz, parity: bool, sigma_t: float) -> dict:
    """:func:`run_cavity_point`'s solve and peak reading."""
    from .run import simulate_ports

    result = simulate_ports(
        pcb_path, ports, signal_layer=signal_layer, ref_layer=ref_layer,
        driven_port=0, f_max_hz=f_max_hz, f_min_hz=f_min_hz, n_freq=n_freq,
        boundary=boundary, nr_timesteps=nr_timesteps,
        end_criteria=end_criteria,
        mesh_override=mesh_override, lambda_frac=lambda_frac,
        region_mm=region_mm, sim_dir=sim_dir, verbose=verbose,
        z_air_above_mm=z_air_above_mm, z_air_below_mm=z_air_below_mm,
        # SR-3499 refuses a run that ends at its peak energy, but a bare plane pair
        # is a resonator: its modes ring, and the peaks are read off |Z_in(f)|,
        # not off a decayed response. The engine health still rides on the
        # result, and the caller must grade it: a run that gains energy can
        # keep accurate peaks (#284), so the peaks do not show it.
        refuse_never_decayed=False,
    )
    if not result.get("ok"):
        from .workdir import refusal_of
        return {"ok": False, "error": result.get("error", "unknown"),
                **refusal_of(result), "result": result}

    zf = result["z_in_freq_ohm"]
    peaks = cavity_z_peaks(zf["freq_hz"], zf["re"], zf["im"], n_peaks=n_peaks,
                           f_lo_hz=search_lo_hz, f_hi_hz=search_hi_hz)
    out = {"ok": True, "peaks": peaks,
           "peak_freqs_hz": [p["f_hz"] for p in peaks],
           "result": result, "sim_path": result.get("sim_path")}
    if parity:
        out["parity"] = _parity_readout(
            Path(sim_dir), zf["freq_hz"], points=[p["at"] for p in ports],
            sigma_t=sigma_t, n_peaks=n_peaks,
            f_lo_hz=search_lo_hz, f_hi_hz=search_hi_hz)
    return out


def _read_probe(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """An openEMS probe record ``(t_s, value)``; ``%`` lines are comments."""
    data = np.loadtxt(path, comments="%", ndmin=2)
    return data[:, 0], data[:, 1]


def _parity_readout(sim_path: Path, freq_hz, *, points, sigma_t: float,
                    n_peaks: int, f_lo_hz, f_hi_hz) -> dict:
    """The parity classes' peaks off the run's port records (#523): the gap
    voltage at the four mirror points and the driven port's current."""
    f = np.asarray(freq_hz, dtype=float)
    t_i, i_t = _read_probe(sim_path / "port_it_1")
    window_s = float(t_i[-1])
    sigma = sigma_t / window_s
    i_f = damped_spectrum(t_i, i_t, f, sigma_per_s=sigma)
    u_f = []
    for k in range(1, len(points) + 1):
        t_u, u_t = _read_probe(sim_path / f"port_ut_{k}")
        u_f.append(damped_spectrum(t_u, u_t, f, sigma_per_s=sigma))
    classes = parity_class_peaks(f, parity_class_spectra(u_f, i_f),
                                 n_peaks=n_peaks, f_lo_hz=f_lo_hz,
                                 f_hi_hz=f_hi_hz)
    return {"points_mm": [list(p) for p in points], "sigma_t": sigma_t,
            "sigma_per_s": sigma, "window_s": window_s, "classes": classes}


# ---------------------------------------------------------------------------
# Plane spreading inductance between two vias (#242)
# ---------------------------------------------------------------------------


def loop_inductance_from_s(
    freq_hz: Sequence[float],
    s11: Sequence[complex],
    s21: Sequence[complex],
    *,
    z0_ohm: float,
) -> dict:
    """Port-to-port loop inductance of a **mirror-symmetric** plane-pair two-port.

    Two identical vertical ports placed symmetrically, so ``S22 = S11``. The odd
    mode ``S_odd = S11 − S21`` gives ``Z11 − Z21 = Z0·(1+S_odd)/(1−S_odd)``. Below
    the first cavity mode each ``Z_ij = 1/(jωC) + jω·L_ij`` (the cavity model's
    (0,0) term plus the inductive tail of every higher mode), so the plane
    capacitance cancels exactly in ``Z11 + Z22 − 2·Z21 = 2·(Z11 − Z21)`` and
    ``L_loop = 2·Im(Z11 − Z21)/ω`` is the inductance between the ports — the
    quantity ``ac_pdn.plane_spreading_inductance`` predicts. The even mode
    returns the plane capacitance as a check (``Z11 + Z21 ≈ 2/(jωC)``).

    Pure math. Returns ``{"freq_hz", "l_loop_h", "c_plane_f"}`` lists.
    """
    f = np.asarray(freq_hz, dtype=float)
    a = np.asarray(s11, dtype=complex)
    b = np.asarray(s21, dtype=complex)
    w = 2.0 * np.pi * f
    s_odd, s_even = a - b, a + b
    z_odd = z0_ohm * (1 + s_odd) / (1 - s_odd)
    z_even = z0_ohm * (1 + s_even) / (1 - s_even)
    return {"freq_hz": f.tolist(),
            "l_loop_h": (2.0 * np.imag(z_odd) / w).tolist(),
            "c_plane_f": (-2.0 / (np.imag(z_even) * w)).tolist()}


def run_spreading_point(
    pcb_path: Path | str,
    *,
    center_mm: Sequence[float],
    sep_mm: float,
    port_width_mm: float = 1.0,
    z0_ohm: float = 1.0,
    f_min_hz: float = 2.5e7,
    f_max_hz: float = 2e9,
    n_freq: int = 400,
    resolution_mm: float = 0.5,
    nr_timesteps: int = 400_000,
    signal_layer: str = "F.Cu",
    ref_layer: str = "B.Cu",
    sim_dir: str | None = None,
) -> dict:
    """One plane-pair two-port FDTD run → loop inductance between the ports.

    Two vertical lumped ports ``sep_mm`` apart along x, mirror-symmetric about
    ``center_mm``, each a ``port_width_mm`` strip (equivalent via radius
    ``width/4``) with a ``z0_ohm`` reference. The box is **closed PEC**: under
    MUR the bare pair's energy diverged after the pulse on every run (#242),
    and a quasi-static inductance below f10 needs nothing to radiate. A 1 Ω
    reference loads the pair enough that the run decays. It must decay to the
    ``end_criteria`` of −70 dB: openEMS checks the energy at wall-clock
    intervals, and a run stopped near −50 dB still rings, so the inductance at
    100 MHz moved with the machine's speed (#555: 341.7-360.6 pH at 16 mm for
    stops above −45 dB, 351.4 pH once settled). Solver — do **not** call from
    the default test tier.

    Returns ``{ok, l_loop_h, c_plane_f, freq_hz, r_equiv_mm, engine_health,
    sim_path}`` or ``{ok: False, error}``.
    """
    from .run import simulate_ports

    cx, cy = float(center_mm[0]), float(center_mm[1])
    ports = [{"at": [cx + sg * sep_mm / 2.0, cy], "width_mm": port_width_mm,
              "axis": "y", "signal_layer": signal_layer, "ref_layer": ref_layer,
              "z0": z0_ohm} for sg in (-1.0, 1.0)]
    result = simulate_ports(
        pcb_path, ports, signal_layer=signal_layer, ref_layer=ref_layer,
        driven_port=0, f_max_hz=f_max_hz, f_min_hz=f_min_hz, n_freq=n_freq,
        boundary="PEC", resolution_mm=resolution_mm, nr_timesteps=nr_timesteps,
        end_criteria=1e-7, z_air_above_mm=2.0, z_air_below_mm=0.5,
        refuse_never_decayed=False, sim_dir=sim_dir)
    if not result.get("ok"):
        from .workdir import refusal_of
        return {"ok": False, "error": result.get("error", "unknown"),
                **refusal_of(result), "result": result}

    def _cplx(key: str) -> np.ndarray:
        mag = 10.0 ** (np.asarray(result["s_db"][key]) / 20.0)
        return mag * np.exp(1j * np.deg2rad(np.asarray(result["s_deg"][key])))

    ext = loop_inductance_from_s(result["freq_hz"], _cplx("S11"), _cplx("S21"),
                                 z0_ohm=z0_ohm)
    return {"ok": True, **ext, "r_equiv_mm": port_width_mm / 4.0,
            "engine_health": result.get("engine_health"),
            "sim_path": result.get("sim_path")}
