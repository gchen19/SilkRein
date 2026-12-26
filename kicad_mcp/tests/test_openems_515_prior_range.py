"""#515: the height step's prior slope is used only where it was measured.

Round 10's brief C (LTE mid, f0 1.94 GHz) took its first height step on the
2.44 GHz slope scaled to 1.94 GHz, -8.74 Ω/mm: 12 -> 13 mm was to move X at
the dip from +19.8 to +11.1 Ω, and the solve read +23.9 Ω. The sweep in
``design/openems_515_dxdh_lte_mid.md`` measured +4 to +6 Ω/mm there.
Stand-in simulator only (no openEMS).
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems import ifa_tune as _IFA
from kicad_mcp.openems.ifa_height import (
    X_PER_MM_PRIOR_RANGE_HZ,
    height_check,
    height_hint,
    height_step,
    prior_out_of_range,
)
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.util.rebind import rebind_everywhere

LTE_MID = 1.94e9
BLE = 2.44175e9


class _RoundTenC:
    """Round 10 C on the tuner's rig: X +19.8 Ω at 12 mm and +4.07 Ω/mm."""

    def __init__(self):
        self.heights: list[float] = []

    def __call__(self, *, f0_hz, arm_mm=None, feed_frac=0.25, **kw):
        h = float(kw["height_mm"])
        self.heights.append(h)
        res = {"f_res_hz": f0_hz, "detuning_pct": 0.0, "s11_at_f0_db": -12.6,
               "s11_min_db": -12.7, "r_at_res_ohm": 41.3,
               "x_at_res_ohm": 19.817 + 4.069 * (h - 12.0),
               "bw_10db_hz": 1.3e8, "f_res_from": "s11_minimum",
               "coverage": {"declared": True, "covered": False, "covered_frac": 0.72,
                            "worst_db": -3.9, "band_hz": [1.71e9, 2.17e9], "bar_db": -6.0,
                            "uncovered_spans_hz": [], "worst_f_hz": 2.165e9}}
        return {"ok": True, "iter": 0, "resonance": res,
                "dims": {"arm_mm": arm_mm, "height_mm": h, "trace_width_mm": 1.5,
                         "feed_offset_mm": feed_frac * arm_mm},
                "control": {"passed": True, "checks": []}}


def _tune(monkeypatch, f0_hz):
    board = _RoundTenC()
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", board)
    t = tune_ifa(f0_hz=f0_hz, tol_pct=1.0, tune_tap=True, tune_height=True,
                 height_mm=12.0, height_max_mm=13.0, arm_mm=28.4001,
                 trace_width_mm=1.5, gnd_len_mm=65.0, gnd_width_mm=40.0,
                 eps_r=4.4, h_mm=1.6, band_hz=(1.71e9, 2.17e9), s11_max_db=-6.0,
                 match_target_db=-10.0, max_iter=6)
    assert t["ok"], t.get("error")
    return t, board


def test_the_lte_mid_tune_does_not_step_the_height_on_the_prior(monkeypatch):
    t, board = _tune(monkeypatch, LTE_MID)
    assert board.heights == [12.0]          # round 10 spent a solve at 13 mm
    (hs,) = t["height_steps"]
    assert hs["next_height_mm"] is None and hs["slope_from"] == "none"
    assert "1.94 GHz is outside" in t["stop_reason"]
    assert "pF in series" in t["stop_reason"]
    assert t["height_law"]["ok"] is None
    chk = next(c for c in t["best"]["control"]["checks"]
               if c["name"] == "series_reactance_zeroed_at_the_dip")
    assert chk["pass"] is False and "slope prior" not in chk["detail"]


def test_the_same_board_at_ble_still_takes_the_prior_step(monkeypatch):
    t, board = _tune(monkeypatch, BLE)
    assert board.heights == [12.0, 13.0]
    assert t["height_steps"][0]["slope_ohm_per_mm"] == -11.0


@pytest.mark.parametrize(("f0", "steps"), [
    (0.868e9, False), (LTE_MID, False), (2.4e9, True), (BLE, True), (2.5e9, True),
    (2.6e9, False), (5.5e9, False)])
def test_the_prior_is_used_inside_its_measured_band_only(f0, steps):
    assert X_PER_MM_PRIOR_RANGE_HZ == (2.4e9, 2.5e9)
    assert (prior_out_of_range(f0) is None) is steps
    st = height_step([(5.0, 30.0)], f0_hz=f0, bounds=(1.0, 10.0), height_steps=[])
    assert (st["next_height_mm"] is not None) is steps
    assert st["slope_from"] == ("prior" if steps else "none")


def test_a_slope_measured_on_the_board_is_used_at_any_frequency():
    steps = [{"height_mm": 10.0, "next_height_mm": 11.0, "x_ohm": 30.0,
              "x_measured_ohm": 22.0}]
    st = height_step([(10.0, 30.0), (11.0, 22.0)], f0_hz=LTE_MID,
                     bounds=(1.0, 15.0), height_steps=steps)
    assert st["slope_from"] == "measured"
    assert st["next_height_mm"] == pytest.approx(11.0 + 22.0 / 8.0)


def test_the_hint_suggests_no_height_it_has_no_slope_for():
    best = {"resonance": {"x_at_res_ohm": 19.8}, "dims": {"height_mm": 12.0}}
    hint = height_hint(best, x_tol_ohm=10.0, f0_hz=LTE_MID)
    assert hint["height_suggested_mm"] is None and hint["knob"] is None
    assert hint["series_cancel"]["kind"] == "capacitor"
    assert "tune_height" not in hint["note"] and "pF in series" in hint["note"]
    chk = height_check(best, x_tol_ohm=10.0, f0_hz=LTE_MID, height_steps=[],
                       law={}, start_height_mm=12.0)
    assert "slope prior" not in chk["detail"]
