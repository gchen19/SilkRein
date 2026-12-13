"""SR-2261 — the synthesis bracket is widened by one trace width at each end.

``ifa_dimensions_mm`` brackets the arm on a CENTRELINE quarter-wave model
(``L + H = λ/4`` between ``ε_eff = 1`` and ``(ε_r + 1)/2``), but
``_ifa_layout`` draws the arm ``w/2`` past each end of that centreline and
the short strip ``w`` wide, so the resonant path is known only to within one
trace width. The SR-2184 LTE-mid run chose a 2.0 mm trace and converged at
27.52 mm against an upper limit of 26.63 mm — 3.3 % outside — while the gate
read 421.5 of the brief's 460 MHz at −6 dB; the control check failed an
honest result and the scenario graded FAIL on that one line.

The numbers below are that run's recorded ``dims`` verbatim
(``evals/examples/antenna_ifa_lte_mid/20261027_015859Z_default_091b7cc8_nvldok52``).
"""

from __future__ import annotations

import pytest

from kicad_mcp.openems.ifa import _ifa_control_checks
from kicad_mcp.openems.ifa_geometry import ifa_dimensions_mm
from kicad_mcp.openems.ifa_sim import _meander_hidden_mm

# The recorded LTE-mid synthesis: 1.94 GHz, FR4 4.4 / 1.6 mm, height 12 mm,
# trace 2.0 mm. ``arm_mm`` is the tuner's converged value.
_LTE_MID = {"arm_mm": 27.5225, "arm_min_mm": 11.5113, "arm_max_mm": 26.633,
            "height_mm": 12.0, "feed_offset_mm": 6.8806,
            "trace_width_mm": 2.0, "quarter_wave_mm": 38.633}
_RES = {"s11_at_f0_db": -14.0}
_MET = {"directivity_dbi": 3.83, "radiation_efficiency": 0.9}


def _bracket(dims, **kw):
    return {c["name"]: c for c in _ifa_control_checks(dims, _RES, _MET, **kw)}[
        "arm_within_synthesis_bracket"]


def test_the_recorded_lte_mid_bracket_matches_the_closed_form():
    """The fixture is the closed form's own output, not a hand-typed number —
    if ``ifa_dimensions_mm`` moves, this test says so rather than passing on
    stale constants. SR-2964 moved the upper edge on purpose: the recorded
    ``arm_max_mm`` is the pre-SR-2964 ``λ/4 − H``; the closed form now gives
    ``λ/4``. The width-slack tests below grade the recorded dims, which is
    what a recorded result carries."""
    d = ifa_dimensions_mm(1.94e9, 4.4, 1.6, height_mm=12.0, trace_width_mm=2.0)
    assert d["arm_min_mm"] == pytest.approx(_LTE_MID["arm_min_mm"], abs=1e-3)
    assert d["arm_max_mm"] == pytest.approx(
        _LTE_MID["arm_max_mm"] + _LTE_MID["height_mm"], abs=1e-3)


def test_a_2mm_trace_arm_half_a_width_over_the_upper_limit_passes():
    c = _bracket(_LTE_MID)
    assert c["pass"] is True, c["detail"]
    # Widened by exactly the trace width at each end, and the detail says so.
    assert "[9.51, 28.63]" in c["detail"]
    assert "2.00 mm trace width at each end" in c["detail"]


def test_without_a_width_the_same_arm_still_fails():
    """Pre-SR-2261 fixtures carry no ``trace_width_mm``; they get no slack, so
    the straight-arm meaning of the check is unchanged for them."""
    dims = {k: v for k, v in _LTE_MID.items() if k != "trace_width_mm"}
    c = _bracket(dims)
    assert c["pass"] is False
    assert "[11.51, 26.63]" in c["detail"]
    assert "trace width" not in c["detail"]


def test_the_slack_is_one_width_not_a_fudge_factor():
    """An arm a hair more than one width past the limit is still outside:
    the tolerance is the copper the model does not place, nothing more."""
    over = {**_LTE_MID, "arm_mm": _LTE_MID["arm_max_mm"] + 2.0 + 0.01}
    assert _bracket(over)["pass"] is False
    under = {**_LTE_MID, "arm_mm": _LTE_MID["arm_min_mm"] - 2.0 - 0.01}
    assert _bracket(under)["pass"] is False
    on = {**_LTE_MID, "arm_mm": _LTE_MID["arm_max_mm"] + 2.0}
    assert _bracket(on)["pass"] is True


def test_the_width_slack_stacks_with_the_fold_the_836_check_hides():
    """SR-836 widens the bracket by the limb copper a fold hides; SR-2261 adds the
    trace width on top. Both show in the detail and both move the edges."""
    meander = {"n_limbs": 8, "amplitude_mm": 4.0}
    hidden = _meander_hidden_mm(meander)
    dims = {**_LTE_MID, "arm_mm": _LTE_MID["arm_max_mm"] + hidden + 2.0}
    c = _bracket(dims, meander=meander)
    assert c["pass"] is True, c["detail"]
    assert "limb copper this fold hides" in c["detail"]
    assert "trace width at each end" in c["detail"]
    assert f"{_LTE_MID['arm_max_mm'] + hidden + 2.0:.2f}]" in c["detail"]
    # One more hair and it is outside again.
    assert _bracket({**dims, "arm_mm": dims["arm_mm"] + 0.01},
                    meander=meander)["pass"] is False
