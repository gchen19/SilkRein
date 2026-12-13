"""SR-2649 — ``simulate_ifa`` grades a declared band, not f0 alone.

``matched_at_f0`` grades |S11| at one frequency against −10 dB. The SR-2504
detuning ladder (``design/openems_2504_detuning_ladder.json``) found the BLE
arm × 0.90 resonating at 2.559 GHz — above the 2.400–2.4835 GHz band — and
still reading −11.09 dB at f0, because the shortened arm's skirt reaches f0.
With ``band_hz`` declared the solve now carries ``band_covered_at_bar``,
graded from the ``resonance.coverage`` block it already computed; with no
band, ``matched_at_f0`` says it graded a single frequency.

Solver-free: the coverage blocks are built by :func:`band_coverage` from
synthetic sweeps shaped like the ladder's rows.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

from kicad_mcp.openems.ifa_coverage import (
    BAND_CHECK_NAME,
    band_coverage,
    band_coverage_check,
)
from kicad_mcp.openems.ifa_sim import _ifa_control_checks

F0 = 2.44175e9
BLE = (2.400e9, 2.4835e9)
_DIMS = {"arm_mm": 17.9, "arm_min_mm": 10.0, "arm_max_mm": 30.0}
_MET = {"directivity_dbi": 2.5, "radiation_efficiency": 0.9}


def _sweep(f_res: float, half_width_hz: float, floor_db: float = -25.0):
    """A parabolic dip in dB, clipped at −0.5 dB: ``floor_db`` at ``f_res``,
    ``floor_db + 14`` at ``f_res ± half_width_hz``."""
    f = np.linspace(F0 * 0.6, F0 * 1.4, 201)
    s = floor_db + 14.0 * ((f - f_res) / half_width_hz) ** 2
    return f, np.minimum(s, -0.5)


def _resonance(f, s, *, band=None, bar=-10.0) -> dict:
    k0 = int(np.argmin(np.abs(f - F0)))
    return {"s11_at_f0_db": round(float(s[k0]), 2),
            "coverage": band_coverage(f, s, bar_db=bar, band_hz=band,
                                      f0_hz=F0)}


def _checks(res: dict, **kw) -> dict:
    return {c["name"]: c for c in _ifa_control_checks(_DIMS, res, _MET, **kw)}


def test_a_detuned_arm_like_the_ladders_x090_passes_f0_and_fails_the_band():
    # f_res 2.559 GHz; the skirt reads ~ -11 dB at f0 and is above -10 dB
    # across the bottom of the band.
    f, s = _sweep(2.559e9, 117e6)
    res = _resonance(f, s, band=BLE)
    assert -11.5 < res["s11_at_f0_db"] < -10.0
    assert res["coverage"]["covered"] is False
    by = _checks(res, bar_declared=True)
    assert by["matched_at_f0"]["pass"] is True
    band = by[BAND_CHECK_NAME]
    assert band["pass"] is False
    # names the uncovered span (MHz, from the band's lower edge) and the bar
    assert "uncovered 2400.0-" in band["detail"]
    assert "bar -10 dB (declared s11_max_db)" in band["detail"]
    # matched_at_f0 points at the band check rather than claiming the band
    assert BAND_CHECK_NAME in by["matched_at_f0"]["detail"]
    assert "one frequency" in by["matched_at_f0"]["detail"]


def test_a_centred_wide_dip_covers_the_declared_band():
    f, s = _sweep(F0, 200e6)
    res = _resonance(f, s, band=BLE)
    band = _checks(res, bar_declared=True)[BAND_CHECK_NAME]
    assert band["pass"] is True
    assert "100.0 % of" in band["detail"] and "uncovered" not in band["detail"]


def test_no_band_means_no_band_check_and_single_frequency_wording():
    f, s = _sweep(2.559e9, 117e6)
    res = _resonance(f, s, band=None)
    by = _checks(res)
    assert BAND_CHECK_NAME not in by
    assert by["matched_at_f0"]["pass"] is True
    d = by["matched_at_f0"]["detail"]
    assert "SINGLE FREQUENCY" in d and "band_hz" in d
    # a pre-SR-2192 resonance (no coverage block) reads the same way
    old = _checks({"s11_at_f0_db": -12.0})
    assert BAND_CHECK_NAME not in old
    assert "SINGLE FREQUENCY" in old["matched_at_f0"]["detail"]


def test_the_bar_is_the_coverage_blocks_and_its_source_is_named():
    f, s = _sweep(2.559e9, 117e6)
    # At the gate's -6 dB default the same skirt covers more of the band.
    at6 = band_coverage_check(band_coverage(f, s, bar_db=-6.0, band_hz=BLE),
                              bar_declared=True)
    at10 = band_coverage_check(band_coverage(f, s, bar_db=-10.0, band_hz=BLE),
                               bar_declared=False)
    assert "bar -6 dB (declared s11_max_db)" in at6["detail"]
    assert "matched_at_f0 bar" in at10["detail"]
    assert "openems_antenna_gate defaults to -6 dB" in at10["detail"]


def test_a_band_the_sweep_does_not_reach_fails_rather_than_passing_vacuously():
    f, s = _sweep(F0, 200e6)
    far = (5.15e9, 5.85e9)
    chk = band_coverage_check(band_coverage(f, s, bar_db=-10.0, band_hz=far))
    assert chk["pass"] is False and "did not reach" in chk["detail"]
    # half in, half out: the unswept half is not covered
    edge = (f[-1] - 50e6, f[-1] + 50e6)
    flat = np.full_like(f, -20.0)
    chk = band_coverage_check(band_coverage(f, flat, bar_db=-10.0, band_hz=edge))
    assert chk["pass"] is False and "unswept span" in chk["detail"]


def test_no_coverage_block_or_undeclared_band_yields_no_check():
    assert band_coverage_check(None) is None
    f, s = _sweep(F0, 200e6)
    assert band_coverage_check(band_coverage(f, s, bar_db=-10.0)) is None


def test_the_ladder_record_still_reads_x090_as_out_of_band():
    """The data the issue cites: the ×0.90 row resonates above the band and
    passes matched_at_f0 at -11.09 dB."""
    import json
    root = Path(__file__).resolve().parents[2]
    doc = json.loads((root / "design/openems_2504_detuning_ladder.json").read_text())
    row = next(r for r in doc["rows"] if abs(r["arm_scale"] - 0.90) < 1e-9)
    assert row["f_res_hz"] > BLE[1]
    assert row["s11_at_f0_db"] == -11.09 and row["failed_checks"] == []


# --- the eval grader (SR-2184) reads best.control.checks ----------------------

def _grade():
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "evals"))
    import grade
    return grade


def test_the_graders_band_check_name_is_the_products():
    assert _grade().BAND_CHECK == BAND_CHECK_NAME


def test_a_shortfall_brief_waives_only_the_band_check():
    grade = _grade()
    best = {"resonance": {"coverage": {"covered_frac": 0.4}}}
    failed = [BAND_CHECK_NAME, "no_dropped_primitives"]
    w = grade._waived_on_a_shortfall_brief(failed, best, {"expect_shortfall": True})
    assert set(w) == {BAND_CHECK_NAME} and w[BAND_CHECK_NAME]["covered_frac"] == 0.4
    assert grade._waived_on_a_shortfall_brief(failed, best, {}) == {}


def test_a_lumped_pass_waives_the_bare_band_check_too():
    grade = _grade()
    best = {"resonance": {"s11_at_f0_db": -6.4,
                          "coverage": {"covered_frac": 0.7}}}
    out = {"passed_on": "lumped", "lumped_match_allowed": True}
    w = grade._waived_behind_lumped_match(
        out, ["matched_at_f0", BAND_CHECK_NAME], best,
        {"s11": {"in_band_max_db": -11.0}})
    assert set(w) == {"matched_at_f0", BAND_CHECK_NAME}
    assert w[BAND_CHECK_NAME]["bare_covered_frac"] == 0.7
    # a bare board (or a refused / disallowed match) waives nothing
    assert grade._waived_behind_lumped_match(
        {"passed_on": None, "lumped_match_allowed": True},
        [BAND_CHECK_NAME], best, {}) == {}
