"""Phase 7b — transmission-line reflection / ringing tests.

Pure helpers (reflection coefficient, line delay) are checked against textbook
formulas with no ngspice dependency; the full transient analysis runs ngspice
and is skipped cleanly when it isn't installed.
"""
from __future__ import annotations

import pytest

from kicad_mcp.simulation import (
    SpiceBackend, analyze_reflection, line_delay_ps, reflection_coefficient,
)


def _ngspice_available() -> bool:
    return SpiceBackend().available()["available"]


requires_ngspice = pytest.mark.skipif(
    not _ngspice_available(),
    reason="ngspice not on PATH — install via `brew install ngspice`",
)


# --- closed-form helpers (no ngspice) --------------------------------------


def test_reflection_coefficient_open_short_match():
    assert reflection_coefficient(1e9, 50) == pytest.approx(1.0, abs=1e-6)   # open
    assert reflection_coefficient(0.0, 50) == -1.0                            # short
    assert reflection_coefficient(50, 50) == 0.0                             # match
    # 75 Ω load on a 50 Ω line: Γ = 25/125 = 0.2
    assert reflection_coefficient(75, 50) == pytest.approx(0.2)


def test_line_delay_fr4():
    # 100 mm, εeff=3.2 → 100·√3.2 / 0.299792 ≈ 596.7 ps (~5.97 ps/mm)
    assert line_delay_ps(100, 3.2) == pytest.approx(596.7, abs=1.0)


def test_analyze_reflection_missing_ngspice_or_inputs():
    # Missing both delay and length/εeff is a structured error (no crash),
    # whether or not ngspice is present.
    res = analyze_reflection(z0_ohm=50, source_impedance_ohm=50)
    assert res["ok"] is False
    assert "delay_ps" in res["error"] or "ngspice" in res["error"].lower()


# --- transient (ngspice) ----------------------------------------------------


@requires_ngspice
def test_source_terminated_match_has_no_ringing():
    """Rs = Z0 (series/source termination) → the receiver steps cleanly to its
    final level: no overshoot, no ringing."""
    res = analyze_reflection(z0_ohm=50, source_impedance_ohm=50,
                             length_mm=100, eps_eff=3.2, v_high=3.3)
    assert res["ok"], res
    assert res["gamma_source"] == pytest.approx(0.0, abs=1e-6)
    assert res["overshoot_pct"] < 1.0
    assert res["undershoot_pct"] < 1.0
    assert res["ringing"] is False
    assert res["v_final"] == pytest.approx(3.3, rel=1e-3)
    assert res["delay_ps"] == pytest.approx(596.7, abs=1.0)


@requires_ngspice
def test_under_driven_line_overshoots():
    """Rs ≪ Z0 into an open: the incident step (Vhigh·Z0/(Rs+Z0)) doubles at the
    open end. Rs=10 → launched 2.75 V → 5.5 V peak vs 3.3 V final = 66.7 %."""
    res = analyze_reflection(z0_ohm=50, source_impedance_ohm=10,
                             length_mm=100, eps_eff=3.2, v_high=3.3)
    assert res["ok"], res
    assert res["gamma_source"] == pytest.approx((10 - 50) / 60, abs=1e-3)
    assert res["overshoot_pct"] == pytest.approx(66.7, abs=3.0)
    assert res["ringing"] is True


@requires_ngspice
def test_lower_source_impedance_rings_harder():
    """A smaller source impedance reflects more (|Γ_source| larger) → bigger
    overshoot and longer settling."""
    mild = analyze_reflection(z0_ohm=50, source_impedance_ohm=25,
                              length_mm=120, eps_eff=4.0, v_high=3.3)
    harsh = analyze_reflection(z0_ohm=50, source_impedance_ohm=5,
                               length_mm=120, eps_eff=4.0, v_high=3.3)
    assert harsh["overshoot_pct"] > mild["overshoot_pct"]
    assert harsh["settling_time_ps"] >= mild["settling_time_ps"]


@requires_ngspice
def test_delay_ps_direct_matches_length_form():
    """Passing delay_ps directly equals passing the equivalent length + εeff."""
    by_len = analyze_reflection(z0_ohm=50, source_impedance_ohm=20,
                                length_mm=100, eps_eff=3.2, v_high=3.3)
    by_delay = analyze_reflection(z0_ohm=50, source_impedance_ohm=20,
                                  delay_ps=line_delay_ps(100, 3.2), v_high=3.3)
    assert by_delay["delay_ps"] == pytest.approx(by_len["delay_ps"], abs=0.5)
    assert by_delay["overshoot_pct"] == pytest.approx(by_len["overshoot_pct"], abs=1.0)
