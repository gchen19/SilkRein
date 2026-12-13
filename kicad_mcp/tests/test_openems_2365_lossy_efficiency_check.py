"""SR-2365: the IFA's η_rad control check is graded against the laminate the
solve ran on.

The first recorded ``antenna_ifa_ble`` run (SR-2362) declared tan δ 0.02 and
σ 5.8e7 and the check still read ``radiation_efficiency_high_on_lossless_
substrate: pass — … (PEC on a LOSSLESS substrate — excludes laminate loss…)``
and applied the lossless floor. Two recorded lossy eval runs (0.565, 0.584)
failed that floor on laminate loss alone. Solver-free: the check is fed
``loss_model`` dicts shaped exactly like ``_ifa_loss_model`` +
``effective_loss_model`` produce.
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems.conductor_model import effective_loss_model
from kicad_mcp.openems.ifa_geometry import IFA_ETA_RAD_FLOOR, IFA_ETA_RAD_FLOOR_LOSSY
from kicad_mcp.openems.ifa_sim import _ifa_control_checks, _ifa_loss_model

_DIMS = {"arm_mm": 100.0, "arm_min_mm": 0.0, "arm_max_mm": 200.0}
_RES = {"s11_at_f0_db": -20.0}


def _eff(eta, loss_model):
    checks = _ifa_control_checks(
        _DIMS, _RES, {"directivity_dbi": 2.0, "radiation_efficiency": eta},
        loss_model=loss_model)
    eff = [c for c in checks if c["name"].startswith("radiation_efficiency")]
    assert len(eff) == 1, checks
    return eff[0]


def _lm(**kw):
    base = {"eps_r": 4.4, "loss_tangent": None, "dielectric_model":
            "constant_kappa", "f0_hz": 2.44e9, "band_span": 0.3,
            "df_band_hz": None, "n_poles": 5}
    return _ifa_loss_model(**{**base, **kw})


def test_the_lossy_floor_sits_below_the_lossless_one():
    assert 0.0 < IFA_ETA_RAD_FLOOR_LOSSY < IFA_ETA_RAD_FLOOR


@pytest.mark.parametrize("lm", [None, "lossless"])
def test_a_lossless_pec_run_keeps_the_slice_b_check(lm):
    lm = _lm() if lm == "lossless" else None
    c = _eff(0.87345, lm)
    assert c["name"] == "radiation_efficiency_high_on_lossless_substrate"
    assert c["pass"] is True
    assert "PEC on a LOSSLESS substrate" in c["detail"]
    # …and the lossless floor is the one applied.
    assert _eff(IFA_ETA_RAD_FLOOR - 0.01, lm)["pass"] is False


def test_the_eval_run_reads_as_lossy_and_names_its_loss():
    """The SR-2362 run: FR4 tan δ 0.02 and σ 5.8e7 that reached the engine."""
    lm = _lm(loss_tangent=0.02, copper_conductivity_s_per_m=5.8e7)
    lm = effective_loss_model(lm, {"conductor_fallback": {"fell_back": False}},
                              {"primitives": 3, "planar": 3})
    c = _eff(0.87345, lm)
    assert c["name"] == "radiation_efficiency_with_declared_loss"
    assert c["pass"] is True
    assert "LOSSLESS" not in c["detail"] and "PEC" not in c["detail"]
    assert "tan δ 0.02" in c["detail"]
    # SR-2412 / SR-3578: the lossy floor is named, without a tracker number.
    assert "the floor is the lossy one" in c["detail"]
    assert "sigma 5.8e+07 S/m" in c["detail"]


@pytest.mark.parametrize("eta", [0.56514, 0.58372])
def test_an_honest_lossy_efficiency_is_not_failed_by_the_lossless_floor(eta):
    """The two recorded eval solves (LTE-low 820 MHz, LoRa 915 MHz, tan δ 0.02
    + σ) that the lossless floor failed."""
    lm = _lm(loss_tangent=0.02, copper_conductivity_s_per_m=5.8e7)
    assert _eff(eta, None)["pass"] is False          # what they read before
    assert _eff(eta, lm)["pass"] is True


def test_the_lossy_floor_still_catches_a_broken_rig():
    lm = _lm(loss_tangent=0.02)
    assert _eff(IFA_ETA_RAD_FLOOR_LOSSY - 0.01, lm)["pass"] is False
    assert _eff(-0.3, lm)["pass"] is False           # SR-583: flipped normals
    assert _eff(None, lm)["pass"] is False


def test_substrate_only_and_copper_only_loss_are_each_declared_loss():
    sub = _eff(0.8, _lm(loss_tangent=0.015))
    assert sub["name"] == "radiation_efficiency_with_declared_loss"
    assert "tan δ 0.015 (constant_kappa)" in sub["detail"]
    assert "PEC copper" in sub["detail"]
    cu = _eff(0.8, _lm(copper_conductivity_s_per_m=5.8e7))
    assert cu["name"] == "radiation_efficiency_with_declared_loss"
    assert "LOSSLESS substrate" in cu["detail"] and "sigma 5.8e+07" in cu["detail"]


def test_a_copper_fallback_to_pec_says_so():
    """SR-1613: σ requested, the engine graded every sheet as PEC. On a lossless
    substrate that IS the lossless case; on FR4 it is substrate loss only, and
    the detail must not claim copper loss it did not apply."""
    fell = {"conductor_fallback": {"fell_back": True, "primitives": 3}}
    census = {"primitives": 3, "planar": 3}
    pec_only = effective_loss_model(
        _lm(copper_conductivity_s_per_m=5.8e7), fell, census)
    assert _eff(0.9, pec_only)["name"] == (
        "radiation_efficiency_high_on_lossless_substrate")
    fr4 = effective_loss_model(
        _lm(loss_tangent=0.02, copper_conductivity_s_per_m=5.8e7), fell, census)
    c = _eff(0.85, fr4)
    assert c["name"] == "radiation_efficiency_with_declared_loss"
    assert "PEC copper" in c["detail"] and "fell back to PEC" in c["detail"]
