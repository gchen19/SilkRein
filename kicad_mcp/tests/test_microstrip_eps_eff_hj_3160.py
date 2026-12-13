"""SR-3160 — ``microstrip_eps_eff`` is Hammerstad-Jensen's thick-strip form.

It was the thin-conductor Hammerstad form with an inert ``thickness_mm``.
Against the repo's 2-D finite-difference oracle with 35 um copper that reads
0.8 % high on a 1.53 mm core and 13.5 % high on a 100 ohm line over 0.1 mm of
prepreg; the permittivity the Hammerstad-Jensen Z0 model implies is within
0.7 %. A full-wave solve of a line with real copper thickness agreed
(``test_eps_eff_thick_copper_3160.py``), so the function now is that form and
every caller that has a copper thickness passes it.
"""
from __future__ import annotations

import inspect
import math

import numpy as np
import pytest

from kicad_mcp.analysis import line_models as lm
from kicad_mcp.analysis.impedance import (
    microstrip_eps_eff,
    microstrip_z0,
    propagation_delay_ps_per_mm,
)
from kicad_mcp.authoring.distributed_elements import (
    _open_end_correction_mm,
    synthesize_distributed_element,
)
from tests._fd_line_oracle import fd_line

T = 0.035


def _thin(w: float, h: float, er: float) -> float:
    """The thin-conductor Hammerstad form ``microstrip_eps_eff`` used to be."""
    return (er + 1.0) / 2.0 + (er - 1.0) / 2.0 * (1.0 + 12.0 * h / w) ** -0.5


#: The issue's table: (h, er, w, Z0, oracle, thin form, HJ-implied), 35 um.
ISSUE_TABLE = [
    (1.53, 4.5, 2.835, 50.0, 3.362, 3.390, 3.363),
    (1.53, 4.5, 0.613, 100.0, 3.026, 3.064, 3.017),
    (0.2104, 4.4, 0.372, 50.0, 3.196, 3.309, 3.188),
    (0.2104, 4.4, 0.182, 70.7, 2.982, 3.141, 2.967),
    (0.0994, 4.1, 0.175, 50.0, 2.939, 3.104, 2.925),
    (0.0994, 4.1, 0.081, 70.7, 2.714, 2.942, 2.693),
    (0.0994, 4.1, 0.024, 100.0, 2.439, 2.768, 2.444),
]
_IDS = [f"h{r[0]}-{r[3]:g}ohm" for r in ISSUE_TABLE]


@pytest.mark.parametrize("row", ISSUE_TABLE, ids=_IDS)
def test_the_issue_table_against_the_2d_oracle(row):
    h, er, w, z0, oracle_rec, thin_rec, hj_rec = row
    got = microstrip_eps_eff(w, h, er, T)
    oracle = fd_line("microstrip", w, h, T, er)[1]
    assert microstrip_z0(w, h, T, er) == pytest.approx(z0, rel=0.004)
    # the figures the issue recorded
    assert oracle == pytest.approx(oracle_rec, abs=0.0025)
    assert _thin(w, h, er) == pytest.approx(thin_rec, abs=0.0015)   # widths to 1 um
    assert got == pytest.approx(hj_rec, abs=0.0015)
    # the function is within 0.8 % of the oracle; the thin form was 0.8-13.5 % high
    assert abs(got / oracle - 1.0) < 0.008
    assert _thin(w, h, er) / oracle - 1.0 > 0.008
    assert abs(got / oracle - 1.0) < abs(_thin(w, h, er) / oracle - 1.0) / 2.5
    # a length is 1 / sqrt(eps_eff): what was drawn was 0.4-6.5 % short
    short = 1.0 - math.sqrt(got / _thin(w, h, er))
    assert 0.003 < short < 0.065


def test_it_is_the_permittivity_the_z0_model_implies():
    for h, er, w, *_ in ISSUE_TABLE:
        assert microstrip_eps_eff(w, h, er, T) == lm.microstrip_eps_eff_hj(w, h, T, er)
        implied = (microstrip_z0(w, h, T, 1.0) / microstrip_z0(w, h, T, er)) ** 2
        # public functions only, as the issue put it; the air line's corrected
        # width differs a little from the dielectric line's, hence not exact
        assert microstrip_eps_eff(w, h, er, T) == pytest.approx(implied, rel=0.02)


def test_thickness_lowers_it_and_the_default_is_a_sheet():
    assert microstrip_eps_eff(0.2, 0.1, 4.5) == microstrip_eps_eff(0.2, 0.1, 4.5, 0.0)
    assert inspect.signature(microstrip_eps_eff).parameters["thickness_mm"].default == 0.0
    last = microstrip_eps_eff(0.2, 0.1, 4.5, 0.0)
    for t in (0.005, 0.018, 0.035, 0.07):
        now = microstrip_eps_eff(0.2, 0.1, 4.5, t)
        assert now < last
        last = now
    # SR-476's term RAISED it by 15 % here (3.411 -> 3.933); the real one lowers it
    assert microstrip_eps_eff(0.2, 0.1, 4.5, 0.035) == pytest.approx(3.219, abs=0.002)
    assert microstrip_eps_eff(0.2, 0.1, 4.5, 0.035) < _thin(0.2, 0.1, 4.5) == pytest.approx(
        3.411, abs=0.001)


@pytest.mark.parametrize("er", [2.2, 3.5, 4.4, 10.2])
def test_at_zero_thickness_it_is_the_thin_strip_form_within_tolerance(er):
    """t -> 0 is continuous, and what it tends to is Hammerstad-Jensen's
    zero-thickness permittivity: within 1.5 % of the thin-conductor Hammerstad
    form for w/h 0.2-40 (0.7 % at w/h >= 1), within 3.5 % down to the model's
    narrowest strip (w/h 0.03, eps_r 10.2)."""
    h = 0.2
    for u in np.geomspace(0.03, 40.0, 60):
        w = float(u) * h
        zero = microstrip_eps_eff(w, h, er, 0.0)
        assert microstrip_eps_eff(w, h, er, 1e-9) == pytest.approx(zero, rel=1e-6)
        assert microstrip_eps_eff(w, h, er, 1e-4) < zero
        assert zero == pytest.approx(_thin(w, h, er), rel=0.035)
        if u >= 0.2:
            assert zero == pytest.approx(_thin(w, h, er), rel=0.015)
        if u >= 1.0:
            assert zero == pytest.approx(_thin(w, h, er), rel=0.007)
        assert 1.0 < zero < er


def test_it_stays_between_one_and_eps_r_outside_the_models_range():
    """``analyze_length_match`` falls back to it for a trace whose impedance
    was refused (a fin, a hair): the delay still has to be a delay."""
    for er in (1.5, 4.4, 16.0):
        for u in (0.005, 0.02, 1.0, 40.0, 200.0):
            for tn in (0.0, 0.001, 0.35, 3.0, 10.0):
                assert 1.0 < microstrip_eps_eff(u * 0.2, 0.2, er, tn * 0.2) < er


# --- the callers ----------------------------------------------------------------

_THIN_PREPREG = {"height_mm": 0.2104, "eps_r": 4.4, "copper_mm": 0.035}


def test_a_distributed_line_is_sized_with_its_copper():
    r = synthesize_distributed_element({
        "kind": "open_stub_notch", "frequency_hz": 2.4e9, "z0_ohm": 50.0,
        "stackup": _THIN_PREPREG})
    line = r["through_line"]
    w, h, er = line["width_mm"], _THIN_PREPREG["height_mm"], _THIN_PREPREG["eps_r"]
    assert line["eps_eff"] == pytest.approx(microstrip_eps_eff(w, h, er, T), abs=1e-4)
    lam4 = 299792458e3 / (2.4e9 * math.sqrt(line["eps_eff"])) / 4.0
    assert line["quarter_wave_mm"] == pytest.approx(lam4, abs=2e-3)
    # 1.9 % longer than the thin form drew it (17.167 mm)
    thin_lam4 = 299792458e3 / (2.4e9 * math.sqrt(_thin(w, h, er))) / 4.0
    assert line["quarter_wave_mm"] / thin_lam4 == pytest.approx(1.019, abs=0.001)
    assert r["stub"]["length_mm"] == pytest.approx(
        r["stub"]["quarter_wave_mm"] - r["stub"]["open_end_correction_mm"], abs=2e-4)
    # a stackup with no copper thickness is the zero-thickness figure
    sheet = synthesize_distributed_element({
        "kind": "open_stub_notch", "frequency_hz": 2.4e9, "z0_ohm": 50.0,
        "stackup": {**_THIN_PREPREG, "copper_mm": 1e-6}})["through_line"]
    assert sheet["eps_eff"] == pytest.approx(
        microstrip_eps_eff(sheet["width_mm"], h, er, 0.0), abs=1e-4)


def test_the_open_end_correction_reads_the_same_line():
    w, h, er = 0.372, 0.2104, 4.4
    ee = microstrip_eps_eff(w, h, er, T)
    r = w / h
    want = 0.412 * h * (ee + 0.3) * (r + 0.264) / ((ee - 0.258) * (r + 0.8))
    assert _open_end_correction_mm(w, _THIN_PREPREG) == pytest.approx(want, rel=1e-12)
    # under 1 % of a correction that is itself 0.5 % of the stub
    thin = _thin(w, h, er)
    was = 0.412 * h * (thin + 0.3) * (r + 0.264) / ((thin - 0.258) * (r + 0.8))
    assert 1.0 < want / was < 1.01


def test_the_length_match_fallback_carries_the_copper():
    from kicad_mcp.analysis.impedance import _fallback_eps_eff

    geo = {"kind": "microstrip", "height_mm": 0.0994, "eps_r": 4.1,
           "copper_thickness_mm": 0.035}
    assert _fallback_eps_eff(geo, 0.175) == microstrip_eps_eff(0.175, 0.0994, 4.1, 0.035)
    assert _fallback_eps_eff(geo, 0.175) < 0.95 * _thin(0.175, 0.0994, 4.1)
    assert _fallback_eps_eff({"kind": "stripline", "eps_r": 4.1}, 0.175) == 4.1


def test_the_sheet_coupon_is_compared_at_zero_thickness():
    """``simulate_microstrip`` draws its trace as a sheet (the MSL port lays
    the metal), so the closed form beside its FDTD ``eps_eff`` is the
    zero-thickness one — not the 4 % lower figure of the board's real copper,
    which that rig does not have."""
    from kicad_mcp.openems import run_microstrip

    src = inspect.getsource(run_microstrip.simulate_microstrip)
    assert "microstrip_eps_eff(w, h, eps_r, thickness_mm=0.0)" in src
    # the recorded coupon run (examples/phase_7c_openems/fdtd_result.json): FDTD 3.3241
    zero = microstrip_eps_eff(0.33, 0.2, 4.4, 0.0)
    assert zero == pytest.approx(3.2900, abs=1e-4)
    assert _thin(0.33, 0.2, 4.4) == pytest.approx(3.2911, abs=1e-4)
    assert abs(3.3241 / zero - 1.0) < 0.0105
    assert microstrip_eps_eff(0.33, 0.2, 4.4, 0.035) == pytest.approx(3.1596, abs=1e-4)
    assert propagation_delay_ps_per_mm(zero) * 40.0 == pytest.approx(242.012, abs=1e-3)
