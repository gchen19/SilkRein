"""``simulate_microstrip`` — the single-trace entry point.

Split out of :mod:`run` (SR-1832); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

import numpy as np
from silkrein.analysis.analysis.impedance import microstrip_eps_eff, microstrip_z0

from .conductor_loss import SHEET_LOSS_CAVEAT
from .debye import attach_debye_material, debye_tan_delta, tan_delta_profile
from .health import run_engine_logged
from .mesh import add_edge, lambda_resolution_mm
from .ports import add_msl_port_pair, set_microstrip_boundaries
from .rig_mask import declared, line_reference, summary_of
from .run_board import (
    _analytic_alpha,
    _copper_thickness_mm,
    _extract_microstrip,
    _new_fdtd,
    _require_backend,
    _resolve_dielectric,
)
from .workdir import manages_sim_workdir


@manages_sim_workdir("kicad_mcp_openems_")
def simulate_microstrip(
    pcb_path: Path | str,
    *,
    signal_net: str = "RF",
    f_max_hz: float = 10e9,
    lambda_frac: int = 50,
    end_criteria: float = 1e-4,
    n_freq: int = 801,
    nr_timesteps: int = 60000,
    sim_dir: Optional[str] = None,
    verbose: int = 0,
    copper_conductivity_s_per_m: Optional[float] = None,
    loss_tangent: Optional[float] = None,
    dielectric_model: str = "constant_kappa",
    df_f0_hz: Optional[float] = None,
    df_band_hz: tuple[float, float] | None = None,
    n_poles: int = 8,
) -> dict:
    """Full-wave Z0 / S-parameters of a microstrip board via openEMS FDTD.

    Returns ``{ok, z0_ohm, eps_eff, delay_ps, s11_db_max, freq_hz, s11_db,
    s21_db, analytic: {...}, agreement: {...}, loss_model: {...}}`` — the FDTD
    result alongside the closed-form ``analyze_impedance`` prediction and a
    pass/fail agreement check (Z0 + εeff within 5%). Structured
    ``{ok: False, error}`` if openEMS is missing or the board isn't a
    recognizable microstrip.

    **Solder mask (#102).** A mask the stackup declares over the trace's layer
    (thickness and ``epsilon_r``) is drawn, and ``analytic`` is the figure under
    it (``basis: "masked"``, the bare one beside it). ``solder_mask`` says what was
    drawn. A board that declares none is solved as bare copper, as before.

    **Loss parameters (Phase 7c D1; opt-in, both default lossless):**
    ``copper_conductivity_s_per_m`` — finite copper conductivity (S/m; 5.8e7 for
    IACS copper) models the trace as an ``AddConductingSheet`` (2-D skin-effect)
    instead of PEC, using the stackup copper thickness (0.035 mm fallback).
    ``loss_tangent`` — dielectric tan(δ); how it's turned into a material depends
    on ``dielectric_model``:

    * ``"constant_kappa"`` (default, backward-compatible) — substrate
      ``kappa = 2π·(f_max/2)·ε₀·εr·tanδ`` held constant. Exact at f_max/2; because
      κ is frequency-independent the implied tan δ rolls as 1/f, so this
      *under-predicts* dielectric loss at the top of the band (~½ the target
      tan δ at 10 GHz when f_eval=5 GHz) and over-predicts near DC.
    * ``"debye"`` — a native single-pole openEMS ``CSPropDebyeMaterial`` whose
      ``(ε_∞, Δε, τ)`` are fit (:func:`debye_params_from_dk_df`) so ε_r(f) is
      *dispersive* and tan δ matches ``loss_tangent`` exactly at ``df_f0_hz``
      (defaults to f_max/2). Reproduces tan δ across the band far better than
      constant-κ (closer to the flat-tan δ datasheet and to
      :func:`_analytic_alpha`), at the cost of a slightly higher cell/timestep
      load. Honest caveat: a *single* pole still rolls tan δ off on both sides of
      f0 — pick f0 near the band centre, or use ``"djordjevic"`` below. See
      :mod:`kicad_mcp.openems.debye`.
    * ``"djordjevic"`` (issue SR-593) — the multi-pole Djordjević–Sarkar wideband
      Debye fit (:func:`djordjevic_sarkar_params`): ``n_poles`` (default 8)
      equal-strength relaxations log-spaced across ``df_band_hz`` so tan δ stays
      approximately **flat** ≈ ``loss_tangent`` over the whole band, which is how
      an FR4-class laminate is actually specified. ``df_band_hz`` is a
      ``(f_low, f_high)`` pair and defaults to the decade geometrically centred
      on the fit frequency (``df_f0_hz`` or f_max/2), so (Dk, tan δ) are matched
      exactly at the *same* frequency the other two models pin — the difference
      is only what happens away from it. Costs one CSXCAD Debye order per pole.
      ``n_poles`` has a **measured floor** (issue SR-1110): the fit is refused
      when the poles end up more than
      :data:`~kicad_mcp.openems.debye.MAX_POLE_SPACING_DECADES` apart, because
      convergence is non-monotonic and an under-resolved stack is *not* a
      graceful degradation — ``n_poles=2`` over-predicts tan δ by 1.7×, worse
      than one pole and in the opposite direction. For the default band the
      floor is 5 and the measured optimum is 6-8; the error message names the
      minimum for the band you asked for.

    **Workdir retention (SR-867).** ``sim_dir`` names a directory the engine
    artifacts are written to; it is *yours* and is never removed. Without one
    the solve runs in a temporary directory that is **removed when the call
    returns** — pass ``keep_sim_dir=True`` to keep that one instead. The
    result's ``sim_dir_kept`` says which happened, and ``sim_path`` is ``None``
    exactly when the directory was removed.
    """
    _err = _require_backend()
    if _err is not None:
        return _err

    try:
        geom = _extract_microstrip(pcb_path, signal_net)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    from CSXCAD import ContinuousStructure
    from openEMS.physical_constants import C0

    eps_r, h = geom["eps_r"], geom["h_mm"]
    w, yc = geom["width_mm"], geom["y_center"]
    x0, x1 = geom["x0"], geom["x1"]
    res = lambda_resolution_mm(f_max_hz, eps_r, n=lambda_frac)

    # --- loss model bookkeeping (Phase 7c D1; both opt-in) ---
    t_copper_mm = _copper_thickness_mm(pcb_path, geom["signal_layer"])
    lossy_copper = (copper_conductivity_s_per_m is not None
                    and copper_conductivity_s_per_m > 0)
    lossy_diel = loss_tangent is not None and loss_tangent > 0
    try:
        sub_kappa, debye_params, df_fit_hz, df_band = _resolve_dielectric(
            eps_r=eps_r, loss_tangent=loss_tangent,
            dielectric_model=dielectric_model, df_f0_hz=df_f0_hz,
            df_band_hz=df_band_hz, n_poles=n_poles,
            f_fit_default_hz=f_max_hz / 2.0,
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    FDTD = _new_fdtd(nr_timesteps, end_criteria, f_max_hz)
    CSX = ContinuousStructure()
    FDTD.SetCSX(CSX)
    set_microstrip_boundaries(FDTD)
    mesh = CSX.GetGrid()
    mesh.SetDeltaUnit(1e-3)   # mm

    # --- geometry: substrate (z 0..h); ground = PEC z-min boundary. The trace
    # conductor is drawn by the two MSL ports themselves (they lay the metal
    # over their span), so no separate trace box — adding one is redundant and
    # shows up as an "unused primitive".
    if debye_params is not None:
        # Native dispersive Debye material: ε_r(f) tracks tan δ across the band.
        substrate = attach_debye_material(CSX, "substrate", debye_params)
    elif lossy_diel:
        substrate = CSX.AddMaterial("substrate", epsilon=eps_r, kappa=sub_kappa)
    else:
        substrate = CSX.AddMaterial("substrate", epsilon=eps_r)
    substrate.AddBox([geom["sub_xmin"], geom["sub_ymin"], 0.0],
                     [geom["sub_xmax"], geom["sub_ymax"], h], priority=0)
    # Trace: PEC (lossless) or ConductingSheet (finite-σ, 2-D skin-effect model;
    # subclass of CSPropMetal so AddMSLPort accepts it). thickness is METRES.
    if lossy_copper:
        trace = CSX.AddConductingSheet(
            "trace", conductivity=copper_conductivity_s_per_m,
            thickness=t_copper_mm * 1e-3,
        )
    else:
        trace = CSX.AddMetal("trace")

    # The declared solder mask (#102), drawn by its own materials over the trace.
    coat = declared(pcb_path, geom["signal_layer"], (signal_net,))
    coat_z = coat.paint(
        CSX, np, h_mm=h, strips=[(x0, yc - w / 2.0, x1, yc + w / 2.0)],
        board=(geom["sub_xmin"], geom["sub_ymin"], geom["sub_xmax"], geom["sub_ymax"]),
    ) if coat else []

    # --- mesh: graded. x uniform at λ/N (no transverse variation along the
    # line); y fine (λ/4N) across the trace, coarse out to the board edge;
    # z several lines through the thin dielectric, coarse air above.
    add_edge(mesh, "x", x0, res)
    add_edge(mesh, "x", x1, res)
    mesh.SmoothMeshLines("x", res)
    add_edge(mesh, "y", yc - w / 2.0, res)
    add_edge(mesh, "y", yc + w / 2.0, res)
    mesh.SmoothMeshLines("y", res / 4.0)
    mesh.AddLine("y", [geom["sub_ymin"], geom["sub_ymax"]])
    mesh.SmoothMeshLines("y", res)
    mesh.AddLine("z", [*np.linspace(0.0, h, 5), *coat_z])
    mesh.AddLine("z", h + max(10.0 * h, 2.0))
    mesh.SmoothMeshLines("z", res)

    # --- ports at the trace ends
    ports = add_msl_port_pair(
        FDTD, trace, x_ends=(x0, x1), y_center=yc, width_mm=w,
        z_trace=h, z_gnd=0.0, resolution_mm=res,
    )

    # --- run
    # SR-867: @manages_sim_workdir always hands us a real directory — either the
    # caller's (kept, untouched) or one it owns and removes on the way out.
    path = sim_dir
    # SR-942 cwd guard + SR-2191 abort/progress hooks live in engine_call, under
    # run_engine_logged — which reads the engine's energy trace and refuses a
    # run that ended at its peak (SR-3499; until then this entry point captured
    # no log and returned whatever the ports held).
    engine_health = run_engine_logged(
        FDTD, path, end_criteria=end_criteria, nr_timesteps=nr_timesteps,
        verbose=verbose)

    # --- post-process
    f = np.linspace(max(1e6, f_max_hz / 100.0), f_max_hz, n_freq)
    for p in ports:
        p.CalcPort(path, f, ref_impedance=50.0)
    p0, p1 = ports
    # Characteristic impedance: the MSL port's own field-derived Z (real part),
    # averaged over the usable mid-band (avoid the low-f / near-DC edge).
    p0.CalcPort(path, f)   # recompute with the line's own Z_ref
    z0_band = np.real(np.atleast_1d(p0.Z_ref))
    mid = (f >= 0.2 * f_max_hz) & (f <= 0.8 * f_max_hz)
    z0 = float(np.mean(z0_band[mid])) if z0_band.size == f.size else float(np.mean(z0_band))

    beta = np.real(np.atleast_1d(p0.beta))
    omega = 2.0 * math.pi * f
    eps_eff_arr = (beta * C0 / omega) ** 2
    eps_eff = float(np.mean(eps_eff_arr[mid])) if eps_eff_arr.size == f.size else float(np.mean(eps_eff_arr))
    delay_ps = math.sqrt(eps_eff) / 0.299792458 * (x1 - x0)

    # S-params (re-run CalcPort with a 50 Ω reference for S11/S21)
    for p in ports:
        p.CalcPort(path, f, ref_impedance=50.0)
    s11 = p0.uf_ref / p0.uf_inc
    s21 = p1.uf_ref / p0.uf_inc
    s11_db = 20.0 * np.log10(np.abs(s11) + 1e-30)
    s21_db = 20.0 * np.log10(np.abs(s21) + 1e-30)

    # closed-form prediction for cross-check
    z0_analytic = microstrip_z0(w, h, 0.035, eps_r)
    # t = 0 on purpose (SR-3160): this rig draws the trace as a sheet, and a
    # sheet's eps_eff is the zero-thickness figure, not the real copper's.
    eps_eff_analytic = microstrip_eps_eff(w, h, eps_r, thickness_mm=0.0)
    eps_eff_bare = eps_eff_analytic
    z0_analytic, eps_eff_analytic, reference = line_reference(
        coat, w, z0_analytic, eps_eff_analytic)
    z0_dev = abs(z0 - z0_analytic) / z0_analytic * 100.0
    eps_dev = abs(eps_eff - eps_eff_analytic) / eps_eff_analytic * 100.0

    # Loss-model summary + closed-form α at spot frequencies (Phase 7c D1).
    loss_model: dict = {
        "copper_conductivity_s_per_m": copper_conductivity_s_per_m,
        "loss_tangent": loss_tangent,
        "lossy_copper": lossy_copper,
        "lossy_dielectric": lossy_diel,
        "dielectric_model": (dielectric_model if lossy_diel else None),
        "substrate_kappa_s_per_m":
            (round(sub_kappa, 6) if (lossy_diel and debye_params is None)
             else None),
        "copper_thickness_mm": round(t_copper_mm, 4),
    }
    if lossy_copper:
        loss_model["conductor_caveat"] = SHEET_LOSS_CAVEAT
    if debye_params is not None:
        block: dict = {"eps_inf": round(debye_params.eps_inf, 5)}
        if debye_params.order == 1:
            eps_d, tau = debye_params.poles[0]
            block["eps_delta"] = round(eps_d, 6)
            block["tau_s"] = tau
        else:
            block["n_poles"] = debye_params.order
            block["poles"] = [[round(e, 8), t] for e, t in debye_params.poles]
            block["band_hz"] = [df_band[0], df_band[1]]
        block["df_fit_hz"] = df_fit_hz
        # tan δ the model actually produces at the spot frequencies — so a
        # reader can see it tracks the target instead of rolling as 1/f.
        block["tan_delta_at"] = {
            f"{int(f/1e9)}GHz": round(debye_tan_delta(f, debye_params), 5)
            for f in (1e9, 2e9, 5e9, 10e9) if f <= f_max_hz * 1.05
        }
        loss_model["debye"] = block
    if lossy_diel:
        # SR-593: the caller asked for tan δ = `loss_tangent`; what the solver
        # actually saw depends on the model, and only this block says so.
        # Reported for EVERY model, constant_kappa included — the default's
        # 1/f roll-off used to live in a docstring nobody reads back.
        profile = tan_delta_profile(
            eps_r, loss_tangent, dielectric_model=dielectric_model,
            f_eval_hz=df_fit_hz, f_min_hz=max(1e6, f_max_hz / 100.0),
            f_max_hz=f_max_hz, df_band_hz=df_band, n_poles=n_poles)
        loss_model["tan_delta_profile"] = profile
        loss_model["caveat"] = profile["caveat"]
    if lossy_copper or lossy_diel:
        loss_model["analytic_alpha_db_per_m"] = _analytic_alpha(
            f_max_hz=f_max_hz, z0=z0_analytic, eps_r=eps_r,
            # the coat is drawn lossless: only the bare figure is field in the laminate
            eps_eff=eps_eff_bare, w_m=w * 1e-3, t_m=t_copper_mm * 1e-3,
            sigma=copper_conductivity_s_per_m if lossy_copper else None,
            tan_delta=loss_tangent if lossy_diel else None,
            h_m=h * 1e-3, ground_lossy=False,   # ground = PEC z-min boundary
        )

    from .run_health import run_misses
    run_health = run_misses({"engine_health": engine_health,
                             "s11_db": [float(x) for x in s11_db],
                             "s21_db": [float(x) for x in s21_db]})
    return {
        "ok": True,
        "signal_net": signal_net,
        "z0_ohm": round(z0, 3),
        "eps_eff": round(eps_eff, 4),
        "delay_ps": round(delay_ps, 2),
        "s11_db_max": round(float(np.max(s11_db[mid])) if s11_db.size == f.size else float(np.max(s11_db)), 2),
        "geometry": {"width_mm": w, "h_mm": h, "eps_r": eps_r,
                     "length_mm": round(x1 - x0, 3), "resolution_mm": round(res, 4),
                     "stackup_source": geom.get("stackup_source")},
        "analytic": {"z0_ohm": round(z0_analytic, 3),
                     "eps_eff": round(eps_eff_analytic, 4), **reference},
        "solder_mask": summary_of(coat, pcb_path, geom["signal_layer"]),
        "agreement": {
            "z0_deviation_pct": round(z0_dev, 2),
            "eps_eff_deviation_pct": round(eps_dev, 2),
            # #257: a figure off a run that is not one to grade agrees with
            # nothing, however close it lands — `run_health` says why.
            "within_5pct": bool(z0_dev <= 5.0 and eps_dev <= 5.0
                                and not run_health),
            "run_health": run_health,
        },
        "loss_model": loss_model,
        "engine_health": engine_health,
        # SR-2197: the `n_freq` points asked for, not a ~60-point stride of them.
        "n_freq": int(n_freq),
        "freq_hz": [float(x) for x in f],
        "s11_db": [round(float(x), 3) for x in s11_db],
        "s21_db": [round(float(x), 3) for x in s21_db],
        "sim_path": path,
    }
