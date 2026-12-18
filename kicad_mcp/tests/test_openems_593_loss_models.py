"""Issue SR-593 — the dielectric loss model, measured rather than asserted.

PR SR-1087 made the multi-pole Djordjević–Sarkar fit *reachable*
(``dielectric_model="djordjevic"``) and unit-tested the fit itself. What was
still missing — and what these tests add — is the half that makes the choice
between models a measurement:

1. :func:`~kicad_mcp.openems.debye.tan_delta_profile` — the tan δ each model
   actually presents across a band, reported at the call site instead of
   described in a docstring. The default ``"constant_kappa"``'s 1/f roll-off
   was documented in three modules and surfaced in none.
2. The **FDTD coupon A/B**: all three models solved on the shipped 50 Ω
   coupon, dielectric loss only, and the attenuation each produces compared to
   the closed-form flat-tan δ answer (Pozar 4e Eq 3.199) a datasheet laminate
   is specified against.

Measured (``design/openems_593_substrate_loss_2026-08-25.md``), α_d in dB/m
from the de-embedded |S21| deficit, FR4 Dk 4.4 / Df 0.02, fit at 5 GHz:

    f GHz   flat-tanδ   constant_kappa      debye (1 pole)   djordjevic (8)
        1        3.00    14.40  (+380%)     1.12  (−62%)     2.48  (−18%)
        2        6.01    14.78  (+146%)     4.58  (−24%)     6.68  (+11%)
        5       15.02    14.70   (  −2%)   16.20   (+8%)    16.13   (+7%)
       10       30.03    14.70   (−51%)    25.95  (−14%)    31.73   (+6%)

Two things there are worth carrying: constant-κ's α_d is frequency-**flat**
(κ fixed ⇒ α_d fixed), so it is not "a bit off" at the edges — it is the wrong
*shape*; and the pure-math tan δ profile predicts each of those FDTD errors to
within a few points, which is what makes the profile a usable instrument.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from kicad_mcp.openems.debye import tan_delta_profile
from tests._fdtd_gate_health import assert_run_healthy

REPO = Path(__file__).resolve().parents[2]
COUPON = (REPO / "kicad_mcp" / "examples" / "phase_7c_openems"
          / "microstrip_50ohm.kicad_pcb")

EPS_R = 4.4
TAN_D = 0.02
F_MAX = 10e9
#: ``add_msl_port_pair`` sets each measurement plane ``half_len/3`` in from its
#: end, so the de-embedded span of the 40 mm coupon is (2/3)·40 mm. Confirmed
#: against a 20 mm twin: the two-length differential and this single-length
#: normalization agree to 1-2 points at every spot frequency (SR-593).
L_EFF_M = (2.0 / 3.0) * 0.040


def _requires_openems():
    from kicad_mcp.openems.backend import OpenEMSBackend
    avail = OpenEMSBackend().available()
    if not avail["available"]:
        pytest.skip(f"openEMS unavailable: {avail['reason']}")


def analytic_alpha_d(f_hz: float, eps_eff: float) -> float:
    """Pozar 4e Eq 3.199 — the dB/m a FLAT tan δ laminate gives. The answer."""
    alpha_np = (math.pi * f_hz * EPS_R * (eps_eff - 1.0) * TAN_D
                / (2.99792458e8 * math.sqrt(eps_eff) * (EPS_R - 1.0)))
    return alpha_np * 8.6858896


# --- 1. the profile: the models' disagreement, without the engine -----------

def test_profile_names_the_constant_kappa_roll_off():
    """The default's 1/f error is a NUMBER in the result, not prose."""
    p = tan_delta_profile(EPS_R, TAN_D, dielectric_model="constant_kappa",
                          f_eval_hz=5e9, f_min_hz=1e9, f_max_hz=10e9)
    lo, hi = p["tan_delta_at_band_edges"]
    assert lo == pytest.approx(5.0 * TAN_D, rel=1e-3), \
        "constant kappa must read 5x the target a decade-half below the fit"
    assert hi == pytest.approx(0.5 * TAN_D, rel=1e-3)
    assert p["max_err_pct"] >= 300.0, p
    assert "1/f" in p["caveat"] and "djordjevic" in p["caveat"]


def test_profile_separates_the_three_models_over_a_decade():
    kw = {"f_eval_hz": 5e9, "f_min_hz": 1e9, "f_max_hz": 10e9}
    ck = tan_delta_profile(EPS_R, TAN_D, dielectric_model="constant_kappa", **kw)
    sp = tan_delta_profile(EPS_R, TAN_D, dielectric_model="debye", **kw)
    mp = tan_delta_profile(EPS_R, TAN_D, dielectric_model="djordjevic", **kw)
    # The ordering is the point: flat-tan δ fit ≪ single pole ≪ constant κ.
    assert mp["max_err_pct"] < 10.0 < sp["max_err_pct"] < ck["max_err_pct"]
    # …and the single pole errs LOW on both sides while constant κ errs high
    # below the fit and low above it — different failures, not degrees of one.
    assert sp["tan_delta_at_band_edges"][0] < TAN_D
    assert sp["tan_delta_at_band_edges"][1] < TAN_D
    assert ck["tan_delta_at_band_edges"][0] > TAN_D
    assert ck["tan_delta_at_band_edges"][1] < TAN_D


def test_profile_is_narrow_band_forgiving():
    """An antenna's ±45 % window is the case where the models nearly agree —
    which is why ``simulate_ifa`` keeps ``constant_kappa`` as its default."""
    f0 = 915e6
    kw = {"f_eval_hz": f0, "f_min_hz": 0.55 * f0, "f_max_hz": 1.45 * f0}
    ck = tan_delta_profile(EPS_R, TAN_D, dielectric_model="constant_kappa", **kw)
    assert ck["max_err_pct"] < 90.0, ck
    mp = tan_delta_profile(EPS_R, TAN_D, dielectric_model="djordjevic",
                           df_band_hz=(0.55 * f0, 1.45 * f0), n_poles=5, **kw)
    assert mp["max_err_pct"] < 10.0, mp


def test_profile_refuses_an_unknown_model_and_a_bad_band():
    with pytest.raises(ValueError, match="dielectric_model"):
        tan_delta_profile(EPS_R, TAN_D, dielectric_model="log",
                          f_eval_hz=5e9, f_min_hz=1e9, f_max_hz=10e9)
    with pytest.raises(ValueError, match="f_min"):
        tan_delta_profile(EPS_R, TAN_D, dielectric_model="debye",
                          f_eval_hz=5e9, f_min_hz=10e9, f_max_hz=1e9)


# --- 2. the antenna substrate is reachable and lossless by default ----------

def test_ifa_substrate_material_honours_the_model():
    _requires_openems()
    from CSXCAD import ContinuousStructure

    from kicad_mcp.openems.ifa import _substrate_material

    def build(**kw):
        return _substrate_material(ContinuousStructure(), eps_r=EPS_R,
                                   f_eval_hz=915e6, df_band_hz=None,
                                   n_poles=5, **kw)

    plain = build(loss_tangent=None, dielectric_model="constant_kappa")
    assert plain.GetMaterialProperty("kappa") == 0.0, \
        "no loss_tangent must stay a lossless material"
    lossy = build(loss_tangent=TAN_D, dielectric_model="constant_kappa")
    expect = 2.0 * math.pi * 915e6 * 8.854187817620389e-12 * EPS_R * TAN_D
    assert lossy.GetMaterialProperty("kappa") == pytest.approx(expect, rel=1e-9)
    # The dispersive models come back as Debye properties carrying poles.
    for model, order in (("debye", 1), ("djordjevic", 5)):
        prop = build(loss_tangent=TAN_D, dielectric_model=model)
        assert prop.GetDispersionOrder() == order, model
    with pytest.raises(ValueError, match="dielectric_model"):
        build(loss_tangent=TAN_D, dielectric_model="nope")


def test_ifa_lossy_substrate_needs_a_fit_frequency():
    _requires_openems()
    from CSXCAD import ContinuousStructure

    from kicad_mcp.openems.ifa import _substrate_material

    with pytest.raises(ValueError, match="f_eval_hz"):
        _substrate_material(ContinuousStructure(), eps_r=EPS_R,
                            loss_tangent=TAN_D,
                            dielectric_model="constant_kappa",
                            f_eval_hz=None, df_band_hz=None, n_poles=5)


def test_gate_caveat_is_derived_from_the_solve_and_the_recipe_reaches_it():
    """The SR-767 verdict must say which case it is in, not hedge over both."""
    from kicad_mcp.openems.antenna_gate import _loss_caveat, recipe_for

    # The knobs are reachable from the gate without a new parameter: the
    # recipe is splatted straight into `simulate_ports`.
    assert recipe_for(915e6, loss_tangent=TAN_D)["loss_tangent"] == TAN_D

    for empty in (None, {}, {"loss_tangent": None}, {"loss_tangent": 0.0}):
        assert "LOSSLESS" in _loss_caveat(empty), empty
        assert "UPPER BOUNDS" in _loss_caveat(empty)
    lossy = _loss_caveat({"loss_tangent": TAN_D, "dielectric_model": "debye",
                          "tan_delta_profile": {"caveat": "one pole rolls off"}})
    assert "LOSSLESS" not in lossy and "one pole rolls off" in lossy
    # …and a loss model with no profile still names what it was.
    bare = _loss_caveat({"loss_tangent": TAN_D,
                         "dielectric_model": "constant_kappa"})
    assert "constant_kappa" in bare and "LOSSLESS" not in bare


# --- 3. the FDTD coupon A/B — what the single pole was carrying, in dB ------

@pytest.mark.openems
def test_coupon_ab_grades_every_loss_model_against_the_flat_answer(tmp_path):
    """Four solves on the shipped coupon: what α_d each model produces.

    Dielectric loss ONLY (copper stays PEC) so nothing dilutes the model
    difference. The bands are wide — this is a **contrast** gate, not a
    ratchet on the numbers: it goes red if constant-κ stops being wrong at the
    band edges, if the multi-pole fit stops tracking the closed form, or if
    the two swap places.
    """
    _requires_openems()
    from kicad_mcp.openems.run import simulate_microstrip

    assert COUPON.is_file(), COUPON
    common = {"f_max_hz": F_MAX, "lambda_frac": 50, "nr_timesteps": 30000,
              "end_criteria": 1e-4, "n_freq": 401}
    runs = {}
    for name, kw in (
            ("lossless", {}),
            ("constant_kappa", {"loss_tangent": TAN_D,
                                "dielectric_model": "constant_kappa"}),
            ("debye", {"loss_tangent": TAN_D, "dielectric_model": "debye"}),
            ("djordjevic", {"loss_tangent": TAN_D,
                            "dielectric_model": "djordjevic",
                            "n_poles": 8})):
        r = simulate_microstrip(COUPON, sim_dir=str(tmp_path / name),
                                **common, **kw)
        assert r["ok"], (name, r.get("error"))
        assert_run_healthy(r)                   # #257: grade the run first
        runs[name] = r

    freqs = np.array(runs["lossless"]["freq_hz"])
    s21_ll = np.array(runs["lossless"]["s21_db"])
    eps_eff = runs["lossless"]["eps_eff"]

    def alpha(name: str, f_hz: float) -> float:
        i = int(np.argmin(np.abs(freqs - f_hz)))
        return (s21_ll[i] - np.array(runs[name]["s21_db"])[i]) / L_EFF_M

    # Every lossy arm must actually lose energy, everywhere.
    for name in ("constant_kappa", "debye", "djordjevic"):
        for f in (1e9, 5e9, 10e9):
            assert alpha(name, f) > 0.0, (name, f, alpha(name, f))

    a1, a10 = analytic_alpha_d(1e9, eps_eff), analytic_alpha_d(10e9, eps_eff)

    # (a) constant κ is the WRONG SHAPE, not a small error: α_d comes back
    #     frequency-flat, so it over-predicts a decade low and under-predicts
    #     a decade high. Measured +380 % / −51 %.
    ck_1, ck_10 = alpha("constant_kappa", 1e9), alpha("constant_kappa", 10e9)
    assert ck_1 > 3.0 * a1, (
        f"constant kappa no longer over-predicts at 1 GHz: "
        f"{ck_1:.2f} vs {a1:.2f} dB/m")
    assert ck_10 < 0.65 * a10, (
        f"constant kappa no longer under-predicts at 10 GHz: "
        f"{ck_10:.2f} vs {a10:.2f} dB/m")
    assert ck_10 == pytest.approx(ck_1, rel=0.30), (
        f"constant kappa's alpha_d must be frequency-flat: "
        f"{ck_1:.2f} -> {ck_10:.2f} dB/m")

    # (b) the multi-pole fit tracks the flat-tan δ closed form across the
    #     decade — measured within 18 % at every spot frequency.
    for f_hz in (1e9, 2e9, 5e9, 10e9):
        want = analytic_alpha_d(f_hz, eps_eff)
        got = alpha("djordjevic", f_hz)
        assert abs(got - want) <= 0.35 * want, (
            f"djordjevic off the flat answer at {f_hz / 1e9:g} GHz: "
            f"{got:.2f} vs {want:.2f} dB/m")

    # (c) and it beats the default at BOTH band edges — the whole point.
    for f_hz in (1e9, 10e9):
        want = analytic_alpha_d(f_hz, eps_eff)
        assert abs(alpha("djordjevic", f_hz) - want) < abs(alpha("constant_kappa", f_hz) - want), \
            f"djordjevic no better than constant κ at {f_hz/1e9:g} GHz"

    # (d) the single pole rolls off BELOW the target on both sides of its fit.
    assert alpha("debye", 1e9) < a1 and alpha("debye", 10e9) < a10

    # (e) every lossy result reports what tan δ it actually presented.
    for name in ("constant_kappa", "debye", "djordjevic"):
        lm = runs[name]["loss_model"]
        assert lm["tan_delta_profile"]["model"] == name
        assert lm["caveat"], name
