"""#115: the height law is the height steps' own secant, at a fixed tap.

Round 9's brief C (LTE mid, f0 1.94 GHz) recorded, per solve:

======  ========  =========  ========  =============
 iter    height     arm       tap       X at the dip
======  ========  =========  ========  =============
  2      10.0      28.8925    0.25      +10.847 Ω
  3      11.2411   27.6514    0.25       +9.332 Ω   (the height step's pass)
  4      11.2411   27.6514    0.2206    +21.886 Ω   (a tap step at the new height)
======  ========  =========  ========  =============

The pass-to-pass secant took iter 4 as the 11.24 mm point and read
+8.9 Ω/mm, "the WRONG sign", so the tuner stopped stepping the height. The
step's own pair (iter 2 -> 3, same tap) reads -1.22 Ω/mm: the sweep's
sign, and flatter than the 2 Ω/mm a step can use.
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems.ifa_height import (
    grade_height_step,
    height_law,
    height_step,
    step_secants,
)

F0 = 1.94e9


def _res(x_ohm: float, f_hz: float) -> dict:
    return {"f_res_hz": f_hz, "x_at_res_ohm": x_ohm, "f_res_from": "s11_minimum"}


def _history() -> list:
    rows = [(10.0, 28.8925, 0.25, 10.847), (11.2411, 27.6514, 0.25, 9.332),
            (11.2411, 27.6514, 0.2206, 21.886)]
    return [{"iter": i + 2, "height_mm": h, "arm_mm": a, "feed_frac": t,
             "x_at_res_ohm": x, "f_res_from": "s11_minimum"}
            for i, (h, a, t, x) in enumerate(rows)]


def _c_step() -> list:
    """C's one X-driven height step as round 9 recorded it, graded by the
    pass after it. The prior it was taken on is no longer stepped on at
    1.94 GHz (#515), so the record is written out, not re-derived."""
    step = {"height_mm": 10.0, "x_ohm": 10.847, "slope_from": "prior",
            "slope_ohm_per_mm": -8.74, "x_predicted_ohm": 0.0,
            "next_height_mm": 11.2411}
    steps = [step]
    assert grade_height_step(steps, _res(9.332, 1.95552e9)) is None
    return steps


def test_the_step_secant_is_the_same_tap_pair():
    steps = _c_step()
    (sec,) = step_secants(steps)
    assert sec["from_x_ohm"] == [10.847, 9.332]
    assert sec["slope_ohm_per_mm"] == pytest.approx(-1.2207, abs=2e-3)


def test_height_law_reads_the_steps_and_keeps_the_pass_secant_as_a_record():
    law = height_law(_history(), _c_step())
    assert law["from"] == "height_steps"
    assert law["monotonic"] is True              # the sweep's sign
    assert law["slope_ohm_per_mm"] == pytest.approx(-1.221, abs=2e-3)
    assert law["ok"] is False                    # flatter than 2 Ω/mm
    assert law["pass_secant_ohm_per_mm"] == pytest.approx(8.895, abs=2e-3)


def test_without_steps_the_law_is_the_old_pass_secant():
    law = height_law(_history())
    assert "from" not in law
    assert law["slope_ohm_per_mm"] == pytest.approx(8.895, abs=2e-3)
    assert law["monotonic"] is False


def test_the_next_step_uses_the_step_secant_not_the_tap_move():
    steps = _c_step()
    points = [(10.0, 10.847), (11.2411, 21.886)]   # the state after the tap step
    old = height_step(points, f0_hz=F0, bounds=(1.0, 13.5))
    assert old["next_height_mm"] is None and "WRONG sign" in old["detail"]

    new = height_step(points, f0_hz=F0, bounds=(1.0, 13.5), height_steps=steps)
    assert new["slope_from"] == "measured"
    assert new["measured"]["from_x_ohm"] == [10.847, 9.332]
    assert new["next_height_mm"] is None
    assert "WRONG sign" not in new["detail"]
    assert "height is not the knob" in new["detail"]


def test_a_usable_step_secant_drives_the_next_step():
    """A board where the step moved X as the sweep says: the second step
    is taken on the measured -10 Ω/mm, whatever the tap did since."""
    # Prior -11 Ω/mm: 30 / 11 = 2.73 mm, capped at half of 5 mm -> 7.5 mm.
    steps = [height_step([(5.0, 30.0)], f0_hz=2.44e9, bounds=(1.0, 12.0),
                         height_steps=[])]
    assert steps[0]["next_height_mm"] == pytest.approx(7.5)
    grade_height_step(steps, _res(10.0, 2.44e9))     # measured: -8 Ω/mm
    # A tap step at 7.5 mm then left X at +25 Ω: that is the current state,
    # and the slope is still the step's -8 Ω/mm, so 25 / 8 = 3.125 mm.
    nxt = height_step([(5.0, 30.0), (7.5, 25.0)], f0_hz=2.44e9,
                      bounds=(1.0, 12.0), height_steps=steps)
    assert nxt["slope_ohm_per_mm"] == pytest.approx(-8.0)
    assert nxt["next_height_mm"] == pytest.approx(10.625)


def test_a_coverage_step_records_its_x_and_counts_as_a_secant():
    step = {"driver": "coverage", "height_mm": 10.0, "next_height_mm": 12.5,
            "x_ohm": 4.0, "covered_frac": 0.9}
    steps = [step]
    grade_height_step(steps, _res(-6.0, F0),
                      {"coverage": {"covered_frac": 0.95}})
    assert step["x_measured_ohm"] == -6.0
    assert step["covered_frac_measured"] == 0.95
    (sec,) = step_secants(steps)
    assert sec["slope_ohm_per_mm"] == pytest.approx(-4.0)
