"""Issue SR-1183 — CSXCAD's Debye material realizes ~10 % more loss than asked.

SR-593 measured the SR-744 antenna on three substrates and the two lossy arms came
back 4 points of eta_rad apart, with the obvious explanation carrying the wrong
sign. The cause is not the antenna and not the pole count: on a straight
microstrip, at the frequency where the models are constructed IDENTICAL, the
Debye-family materials measure ~10 % lossier than a bulk conductivity.

The premise is what makes it decisive and is asserted here without a solver: a
linear medium's response at omega depends only on eps(omega), and all three
models present eps = 4.400000 - j0.088000 at the fit frequency. Whatever the
solver does differently there is realization, not physics.

Measured (design/openems_1183_debye_realization_bias_2026-08-26.md), alpha_d
from the de-embedded |S21| deficit at the fit frequency:

    tan delta   flat closed form   constant_kappa   debye    debye/kappa
        0.005        3.75           3.71 (-1.1%)     4.09       1.1010
        0.020       15.02          14.81 (-1.4%)    16.31       1.1013
        0.050       37.54          37.09 (-1.2%)    40.69       1.0971

...and 1.1006 on a second fixture with a different geometry AND permittivity,
for BOTH pole counts. constant_kappa lands within ~1 % of the closed form
everywhere; the Debye path has no such check. Refining the mesh makes it worse
(9.2 % -> 12.6 % over lambda/25 -> lambda/100), which a consistent
discretization cannot do.

The solver-tier test here is a **tripwire, not a ratchet**: it pins the premise
and the direction so that if openEMS changes its dispersive update we find out,
instead of silently inheriting a different answer.
"""
from __future__ import annotations

import cmath
import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.debye import (
    DebyeParams,
    attach_debye_material,
    debye_eps,
    debye_params_from_dk_df,
    djordjevic_sarkar_params,
    max_timestep_for_poles,
    resolve_df_band,
    tan_delta_profile,
)
from tests._fdtd_gate_health import assert_run_healthy

REPO = Path(__file__).resolve().parents[2]
COUPON = (REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
          / "microstrip_50ohm.kicad_pcb")

EPS_R, TAN_D, F_MAX = 4.4, 0.02, 10e9
F_FIT = F_MAX / 2.0
L_EFF_M = (2.0 / 3.0) * 0.040     # add_msl_port_pair: half_len/3 in from each end
_EPS0 = 8.854187817620389e-12


def _requires_openems():
    from kicad_mcp.openems.backend import OpenEMSBackend
    avail = OpenEMSBackend().available()
    if not avail["available"]:
        pytest.skip(f"openEMS unavailable: {avail['reason']}")


def _analytic_alpha_d(f_hz: float, eps_eff: float) -> float:
    return 8.6858896 * (math.pi * f_hz * EPS_R * (eps_eff - 1.0) * TAN_D
                        / (2.99792458e8 * math.sqrt(eps_eff) * (EPS_R - 1.0)))


# --- the premise: identical eps at the fit frequency ------------------------

def test_all_three_models_present_the_same_permittivity_at_the_fit_frequency():
    """The whole argument rests on this, so assert it rather than trust it.

    Response at omega depends only on eps(omega). If the three materials agree
    there, the solver must too — which turns "which loss model do I believe"
    from a physics judgement into a measurement.
    """
    kappa = 2.0 * math.pi * F_FIT * _EPS0 * EPS_R * TAN_D
    eps_ck = complex(EPS_R, -kappa / (2.0 * math.pi * F_FIT * _EPS0))

    sp = debye_params_from_dk_df(EPS_R, TAN_D, F_FIT)
    lo, hi = resolve_df_band(None, F_FIT)
    mp = djordjevic_sarkar_params(EPS_R, TAN_D, lo, hi, n_poles=8)

    for tag, eps in (("debye", debye_eps(F_FIT, sp)),
                     ("djordjevic", debye_eps(F_FIT, mp))):
        assert eps.real == pytest.approx(eps_ck.real, rel=1e-6), tag
        assert eps.imag == pytest.approx(eps_ck.imag, rel=1e-6), tag
    # …and that pair IS the datasheet pair, not merely self-consistent.
    assert eps_ck.real == pytest.approx(EPS_R, rel=1e-9)
    assert -eps_ck.imag == pytest.approx(EPS_R * TAN_D, rel=1e-9)
    # Same exact-TEM attenuation follows, so a homogeneous line cannot tell
    # them apart either.
    alphas = [2 * math.pi * F_FIT / 2.99792458e8 * abs(cmath.sqrt(e).imag)
              for e in (eps_ck, debye_eps(F_FIT, sp), debye_eps(F_FIT, mp))]
    assert max(alphas) == pytest.approx(min(alphas), rel=1e-6)


def test_the_params_we_compute_are_the_params_csxcad_receives():
    """Rules our plumbing out of SR-1183: the property round-trips exactly."""
    _requires_openems()
    from CSXCAD import ContinuousStructure

    p = debye_params_from_dk_df(EPS_R, TAN_D, F_FIT)
    prop = attach_debye_material(ContinuousStructure(), "sub", p)
    assert prop.GetMaterialProperty("epsilon") == pytest.approx(p.eps_inf, rel=1e-12)
    assert prop.GetMaterialProperty("kappa") == pytest.approx(p.kappa, abs=1e-15)
    assert prop.GetDispersionOrder() == p.order
    for n, (eps_delta, tau) in enumerate(p.poles):
        assert prop.GetDispersiveMaterialProperty("eps_delta", n) == \
            pytest.approx(eps_delta, rel=1e-12)
        assert prop.GetDispersiveMaterialProperty("eps_relax", n) == \
            pytest.approx(tau, rel=1e-12)


def test_the_pole_skip_floor_is_reported_and_the_shipped_rigs_clear_it():
    """openEMS **silently skips** a Debye pole with ``tau < 2*dt`` (stderr
    warning only), and a skipped pole is LESS loss than asked for, reported as
    a successful solve. ``min_poles_for_band`` knows nothing about the
    timestep, so :func:`max_timestep_for_poles` is what a caller can act on.

    The margins are real but not generous, which is why this is pinned rather
    than assumed: the default band guard-widens by a decade on each side, so
    the fastest pole lands at ~1 ps for a 5 GHz fit and the requirement scales
    straight off the fit frequency.
    """
    # Pure-kappa has no poles and therefore no floor.
    assert max_timestep_for_poles(
        DebyeParams(eps_inf=EPS_R, kappa=0.1, poles=[])) == float("inf")

    lo, hi = resolve_df_band(None, F_FIT)
    mp = djordjevic_sarkar_params(EPS_R, TAN_D, lo, hi, n_poles=8)
    need = max_timestep_for_poles(mp)
    assert need == pytest.approx(5.03e-13, rel=0.02), (
        "the default band's pole-skip floor moved — re-check every rig's "
        "margin in design/openems_1183_debye_realization_bias_2026-08-26.md")

    # The shipped rigs clear it, but by 1.6-5x, not by orders of magnitude.
    for rig, dt_s, floor in (("microstrip coupon, lambda/50", 9.7e-14, need),
                             ("microstrip coupon, lambda/25", 1.26e-13, need),
                             ("IFA rig at 2.45 GHz", 6.5e-13,
                              max_timestep_for_poles(djordjevic_sarkar_params(
                                  EPS_R, TAN_D, *resolve_df_band(None, 2.45e9),
                                  n_poles=8)))):
        assert dt_s < floor, (
            f"{rig}: dt={dt_s:.2e} s exceeds the {floor:.2e} s pole-skip "
            f"floor — the fastest Debye pole would be dropped silently")

    # …and the number reaches the caller instead of living in a docstring.
    prof = tan_delta_profile(EPS_R, TAN_D, dielectric_model="djordjevic",
                             f_eval_hz=F_FIT, f_min_hz=1e9, f_max_hz=10e9)
    assert prof["max_timestep_s"] == pytest.approx(need, rel=1e-9)
    assert "silently drops" in prof["caveat"]
    # A pure-kappa material has no such constraint and must not claim one.
    ck = tan_delta_profile(EPS_R, TAN_D, dielectric_model="constant_kappa",
                           f_eval_hz=F_FIT, f_min_hz=1e9, f_max_hz=10e9)
    assert "max_timestep_s" not in ck


# --- the tripwire: what the solver actually realizes ------------------------

@pytest.mark.openems
def test_debye_realizes_more_loss_than_the_permittivity_it_was_given(tmp_path):
    """Three solves at the fit frequency, where the materials are identical.

    A **tripwire**, not a ratchet. It goes red if the ~10 % Debye bias
    disappears (openEMS fixed it — delete this and re-measure SR-1183's
    conclusions), if it changes sign, or if ``constant_kappa`` stops tracking
    the closed form. The band is wide because the bias is mesh-dependent
    (9.2 % at lambda/25, 12.6 % at lambda/100); this pins lambda/50.
    """
    _requires_openems()
    from kicad_mcp.openems.run import simulate_microstrip

    assert COUPON.is_file(), COUPON
    common = {"f_max_hz": F_MAX, "lambda_frac": 50, "nr_timesteps": 60000,
              "end_criteria": 1e-4, "n_freq": 401}
    runs = {}
    for name, kw in (
            ("lossless", {}),
            ("constant_kappa", {"loss_tangent": TAN_D,
                                "dielectric_model": "constant_kappa"}),
            ("debye", {"loss_tangent": TAN_D, "dielectric_model": "debye"})):
        r = simulate_microstrip(COUPON, sim_dir=str(tmp_path / name),
                                **common, **kw)
        assert r["ok"], (name, r.get("error"))
        assert_run_healthy(r)                   # #257: grade the run first
        runs[name] = r

    freqs = np.array(runs["lossless"]["freq_hz"])
    i = int(np.argmin(np.abs(freqs - F_FIT)))
    s21_ll = runs["lossless"]["s21_db"][i]
    eps_eff = runs["lossless"]["eps_eff"]

    def alpha(name: str) -> float:
        return (s21_ll - runs[name]["s21_db"][i]) / L_EFF_M

    a_ck, a_debye = alpha("constant_kappa"), alpha("debye")
    flat = _analytic_alpha_d(F_FIT, eps_eff)

    # constant_kappa is the arm with a closed-form check, and it passes it.
    assert abs(a_ck - flat) <= 0.05 * flat, (
        f"constant_kappa drifted off the closed form: {a_ck:.2f} vs "
        f"{flat:.2f} dB/m — the reference arm of SR-1183 is no longer reliable")

    # …and the Debye material, given the SAME permittivity at this frequency,
    # dissipates measurably more. Measured 1.1013 at this mesh.
    ratio = a_debye / a_ck
    assert 1.04 < ratio < 1.20, (
        f"the SR-1183 Debye realization bias moved: debye/constant_kappa = "
        f"{ratio:.4f} (measured 1.1013 at lambda/50, 1.1006 on a second "
        f"fixture). If it is gone, openEMS changed its dispersive update — "
        f"re-measure design/openems_1183_debye_realization_bias_2026-08-26.md "
        f"before trusting any djordjevic loss level again.")
