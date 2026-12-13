"""SR-2964 — the synthesis bracket's upper edge gives the height no share.

``arm_max = λ0/4 − H`` took "a taller IFA is a shorter one" at exactly 1 mm
of arm per mm of height. Measured on the LTE-mid brief (1.94 GHz, FR4 4.4 /
1.6 mm, 40 × 65 mm ground, 2 mm trace, tap 0.25) the tuned arm shortens by
about 0.2 mm per mm (28.16 mm at 10 mm high, 27.49 at 13, 27.27 at 14), so
a correctly tuned 14 mm arm (27.27 mm) sat outside the old edge (λ/4 − H
= 24.63 mm, plus the 2 mm width slack = 26.63). The height's share is now
bracketed 0..1 like ε_eff: ``arm_max = λ0/4``.
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems.ifa import _ifa_control_checks
from kicad_mcp.openems.ifa_geometry import ifa_dimensions_mm

_RES = {"s11_at_f0_db": -14.0}
_MET = {"directivity_dbi": 3.83, "radiation_efficiency": 0.9}


def _bracket(dims):
    return {c["name"]: c for c in _ifa_control_checks(dims, _RES, _MET)}[
        "arm_within_synthesis_bracket"]


def _lte_mid(height_mm, arm_mm):
    d = ifa_dimensions_mm(1.94e9, 4.4, 1.6, height_mm=height_mm,
                          trace_width_mm=2.0)
    return {**d, "arm_mm": arm_mm}


@pytest.mark.parametrize(("height", "arm"), [
    (10.0, 28.16), (11.0, 28.21), (12.5, 27.99), (13.0, 27.49), (14.0, 27.27),
])
def test_every_measured_lte_mid_tune_is_inside(height, arm):
    """The tuned arms of rounds 3–8 and the two hand runs (12.5, 14 mm)."""
    c = _bracket(_lte_mid(height, arm))
    assert c["pass"] is True, c["detail"]


def test_the_14mm_arm_was_outside_the_old_edge():
    """The regression the issue measured: λ/4 − H + w at 14 mm is 26.63 mm
    and the on-frequency arm is 27.27."""
    d = _lte_mid(14.0, 27.27)
    assert d["quarter_wave_mm"] - 14.0 + 2.0 < 27.27 < d["arm_max_mm"] + 2.0


def test_the_upper_edge_no_longer_moves_with_height_and_the_lower_does():
    lo, hi = (ifa_dimensions_mm(1.94e9, 4.4, 1.6, height_mm=h,
                                trace_width_mm=2.0) for h in (5.0, 14.0))
    assert lo["arm_max_mm"] == pytest.approx(hi["arm_max_mm"])
    assert lo["arm_max_mm"] == pytest.approx(lo["quarter_wave_mm"], abs=1e-3)
    assert lo["arm_min_mm"] - hi["arm_min_mm"] == pytest.approx(9.0, abs=1e-3)
    # The START still counts the height 1:1 (BLE measured −0.93 mm/mm).
    assert lo["arm_mm"] - hi["arm_mm"] == pytest.approx(9.0, abs=1e-3)


def test_a_gross_error_is_still_outside():
    """An arm past a free-space quarter wave (plus the width slack) cannot be
    a quarter-wave IFA at any height — the check still says so."""
    d = _lte_mid(14.0, 0.0)
    assert _bracket({**d, "arm_mm": d["arm_max_mm"] + 2.0 + 0.01})["pass"] is False
    assert _bracket({**d, "arm_mm": d["arm_min_mm"] - 2.0 - 0.01})["pass"] is False
