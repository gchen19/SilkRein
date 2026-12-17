"""Return-path / reference-plane-discontinuity study helpers (issue SR-91).

The third residual SR-91 field validation (after NEXT/FEXT and the ac_pdn cavity):
a signal trace crossing a **slot in its reference plane** forces the return
current to detour around the gap, adding series inductance — an insertion-loss
/ input-impedance discontinuity a solid plane does not have.  This is the field
physics behind the routing rule "keep the trace over the pour + stitch the
return path" that `authoring.return_path.add_return_path_vias` ships as a fixer.

This module drives openEMS as the oracle and grades the effect:

* :func:`run_two_port` — two vertical lumped ports at the trace ends → the
  driven S-column (``S11``/``S21``) of a board (solver).
* :func:`s21_db_at` — pure-math ``|S21|`` (dB) at/near a target frequency.
* :func:`compare_insertion_loss` — the extra loss a discontinuity board carries
  vs a solid-plane control, at spot frequencies + the worst-case dip.

Framing (per SR-91): openEMS is the ground-truth **anchor**, not an in-loop tool —
nothing here is wired into the router or the analytic SI stack.  Study + verdict:
``design/openems_return_path_2026-07-13.md``.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

import numpy as np

__all__ = ["run_two_port", "s21_db_at", "compare_insertion_loss"]


# ---------------------------------------------------------------------------
# Pure math: S21 extraction + control comparison (safe on synthetic data)
# ---------------------------------------------------------------------------


def s21_db_at(result: dict, f_target_hz: float) -> float:
    """``|S21|`` in dB at the sweep sample nearest ``f_target_hz``.

    ``result`` is a :func:`~kicad_mcp.openems.run.simulate_ports` dict driven at
    port 1 (so the transmission key is ``"S21"``).  Pure math — no solver.
    """
    f = np.asarray(result["freq_hz"], dtype=float)
    s21 = np.asarray(result["s_db"]["S21"], dtype=float)
    return float(s21[int(np.argmin(np.abs(f - f_target_hz)))])


def compare_insertion_loss(
    control: dict,
    discontinuity: dict,
    *,
    spot_freqs_hz: Sequence[float],
    band_hz: Optional[tuple] = None,
) -> dict:
    """Extra insertion loss a discontinuity board carries vs a solid control.

    Both args are :func:`~kicad_mcp.openems.run.simulate_ports` results (driven
    at port 1).  Returns ``{"spots": [{f_hz, control_s21_db, discontinuity_s21_db,
    excess_loss_db}], "worst": {f_hz, excess_loss_db}}`` where
    ``excess_loss_db = control_s21_db − discontinuity_s21_db`` is **positive when
    the discontinuity transmits less** (the expected sign for a slot).  ``worst``
    is the largest excess over ``band_hz`` (default: the full common sweep).
    Pure math — no solver.
    """
    fc = np.asarray(control["freq_hz"], dtype=float)
    sc = np.asarray(control["s_db"]["S21"], dtype=float)
    fd = np.asarray(discontinuity["freq_hz"], dtype=float)
    sd = np.asarray(discontinuity["s_db"]["S21"], dtype=float)

    spots = []
    for ft in spot_freqs_hz:
        c = float(sc[int(np.argmin(np.abs(fc - ft)))])
        d = float(sd[int(np.argmin(np.abs(fd - ft)))])
        spots.append({"f_hz": float(ft), "control_s21_db": round(c, 3),
                      "discontinuity_s21_db": round(d, 3),
                      "excess_loss_db": round(c - d, 3)})

    # Worst-case excess loss on a common grid over the band.
    lo = band_hz[0] if band_hz else max(fc.min(), fd.min())
    hi = band_hz[1] if band_hz else min(fc.max(), fd.max())
    grid = np.linspace(lo, hi, 2000)
    ci = np.interp(grid, fc, sc)
    di = np.interp(grid, fd, sd)
    excess = ci - di
    k = int(np.argmax(excess))
    return {"spots": spots,
            "worst": {"f_hz": float(grid[k]),
                      "excess_loss_db": round(float(excess[k]), 3)}}


# ---------------------------------------------------------------------------
# Solver wrapper (do not call from the default test tier)
# ---------------------------------------------------------------------------


def run_two_port(
    pcb_path: Path | str,
    *,
    port_a_mm: Sequence[float],
    port_b_mm: Sequence[float],
    signal_layer: str = "F.Cu",
    ref_layer: str = "B.Cu",
    port_width_mm: float = 0.3,
    f_max_hz: float = 10e9,
    n_freq: int = 801,
    mesh_override: Optional[dict] = None,
    boundary: str = "MUR",
    nr_timesteps: int = 60000,
    end_criteria: float = 1e-4,
    loss_tangent: float | str | None = None,
    dielectric_model: str = "constant_kappa",
    df_f0_hz: float | None = None,
    excitation_multiple: float | None = None,
    sim_dir: Optional[str] = None,
    verbose: int = 0,
) -> dict:
    """Two vertical lumped ports at the trace ends → driven S-column.

    Ports A/B are dropped ``signal_layer`` → ``ref_layer`` at the trace ends;
    port A is driven, so the result carries ``S11`` (return) and ``S21``
    (transmission).  Wraps :func:`~kicad_mcp.openems.run.simulate_ports` (solver
    — do **not** call from the default test tier).  ``port_width_mm`` should
    match the trace width so the port launch is clean.  Returns the
    ``simulate_ports`` dict, or ``{ok: False, error}``.

    ``boundary`` is a **per-fixture** choice, not a default to inherit (issue
    SR-727).  MUR is stable on the straight-trace boards (stub notch, the solid
    control) but is *measured unstable on a slotted reference plane*: the slot
    board's energy decays to −24 dB and then climbs 21 orders of magnitude,
    and the run reports S21 = +16 dB — passive gain.  It went unnoticed for 17
    days because the study's own MUR run was already marginal (tail slope
    +52.8 dB) and a 7 µm mesh-line merge (``729325da``) tipped it over.  Pass
    ``"PML_8"`` for any board whose reference plane is cut; grade the result
    with :func:`~kicad_mcp.openems.sparams.health_verdict` either way.

    **Substrate loss is opt-in, as in ``simulate_ports`` (SR-593, SR-3367).**
    ``loss_tangent``, ``dielectric_model`` and ``df_f0_hz`` are passed through
    unchanged; without ``loss_tangent`` the laminate is solved LOSSLESS
    whatever the board's stackup declares. Pass ``"stackup"`` to solve the
    declared tan δ, and ``df_f0_hz`` to pin it where the board is graded (the
    default is the sweep's centre, ``f_max/2`` here, and the default
    ``constant_kappa`` model rolls tan δ as 1/f away from it). The result's
    ``loss_model`` says what the solve carried.

    ``excitation_multiple`` sizes the run to the excitation, as in
    ``simulate_ports`` (SR-1095): the engine is asked how long its pulse is
    and ``nr_timesteps`` is raised to that many pulses when it is short (#103).
    The z box is ``simulate_ports``' default (#103: at least 6 mm each side).
    """
    from .run import simulate_ports

    ports = [
        {"at": [float(port_a_mm[0]), float(port_a_mm[1])],
         "width_mm": port_width_mm, "axis": "y",
         "signal_layer": signal_layer, "ref_layer": ref_layer},
        {"at": [float(port_b_mm[0]), float(port_b_mm[1])],
         "width_mm": port_width_mm, "axis": "y",
         "signal_layer": signal_layer, "ref_layer": ref_layer},
    ]
    return simulate_ports(
        pcb_path, ports, signal_layer=signal_layer, ref_layer=ref_layer,
        driven_port=0, f_max_hz=f_max_hz, n_freq=n_freq, boundary=boundary,
        nr_timesteps=nr_timesteps, end_criteria=end_criteria,
        mesh_override=mesh_override, loss_tangent=loss_tangent,
        dielectric_model=dielectric_model, df_f0_hz=df_f0_hz,
        excitation_multiple=excitation_multiple,
        sim_dir=sim_dir, verbose=verbose,
    )
