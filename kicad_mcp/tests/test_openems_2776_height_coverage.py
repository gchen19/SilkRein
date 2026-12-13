"""SR-2776: ``tune_height`` steps the height on a band-coverage miss, not only
on X at the dip.

Round 7 C (LTE mid, ``tune_height=True``, 10 mm, ``height_max_mm=13``): the
tap converged with R = 49.8 Ω and X at the dip +3.3 Ω — inside the 10 Ω
tolerance — and 90.8 % of the band covered. The X-driven step had nothing to
do, so the search stopped with 3 mm of headroom unused and the gate refused
the board at 96.37 %. Round 6 C, whose X sent the height to 12.38 mm,
covered 100 %. Rounds 6 and 7 B: the tap law broke and the solve nearest f0
read X = +0.17 Ω, so the height took 0 steps there too.

Now, once the tap has stopped with X in tolerance and the band uncovered,
the height steps UP ``COVERAGE_HEIGHT_STEP_FRAC`` of itself; the step is
graded on the next pass's coverage, the ceiling names the unused allowance,
and with the knob off ``height_hint`` names the height as the bandwidth knob.
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems import ifa_tune as _IFA
from kicad_mcp.openems.ifa_height import (
    COVERAGE_HEIGHT_STEP_FRAC,
    coverage_height_step,
    grade_height_step,
    height_hint,
)
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.util.rebind import rebind_everywhere

F0 = 2.44175e9
BLE = (2.4e9, 2.4835e9)
KW = {"f0_hz": F0, "tol_pct": 1.0, "tune_tap": True, "match_target_db": -10.0,
      "height_mm": 10.0, "arm_mm": 20.0, "trace_width_mm": 0.6,
      "gnd_len_mm": 20.0, "gnd_width_mm": 35.0, "eps_r": 4.4, "h_mm": 1.6,
      "band_hz": BLE}


def _cov(frac):
    return {"declared": True, "covered": frac >= 1.0, "covered_frac": frac,
            "worst_db": -12.0 if frac >= 1 else -9.0, "band_hz": list(BLE),
            "bar_db": -10.0, "worst_f_hz": 2.48e9,
            "uncovered_spans_hz": [] if frac >= 1 else [[2.47e9, 2.4835e9]]}


class _CBoard:
    """Round 7 C's shape: every solve on frequency, the bar met at f0, R
    50 Ω from the start tap (so the tap converges at once), X at the dip
    +3.3 Ω — and coverage set by the height alone through ``cov_of``."""

    def __init__(self, cov_of, x=3.3, r=50.0):
        self.served: list[dict] = []
        self.cov_of, self.x, self.r = cov_of, x, r

    def __call__(self, *, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        h = float(kw.get("height_mm", 10.0))
        self.served.append({"arm_mm": arm_mm, "feed_frac": feed_frac, "height_mm": h})
        frac = self.cov_of(h)
        res = {"f_res_hz": F0, "detuning_pct": 0.0, "s11_at_f0_db": -25.0,
               "s11_min_db": -25.0, "r_at_res_ohm": self.r, "x_at_res_ohm": self.x,
               "bw_10db_hz": 0.0, "f_res_from": "s11_minimum", "coverage": _cov(frac)}
        return {"ok": True, "iter": len(self.served) - 1,
                "dims": {"arm_mm": arm_mm, "height_mm": h,
                         "feed_offset_mm": 0.25 * arm_mm, "trace_width_mm": 0.6},
                "control": {"passed": True, "checks": []}, "resonance": res}


def _drive(monkeypatch, board, **kw):
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", board)
    return tune_ifa(**{**KW, **kw})


def _widens(h):
    """90.8 % at 10 mm, covered from 12.5 mm."""
    return 1.0 if h >= 12.5 - 1e-9 else 0.908


# --- the unit -----------------------------------------------------------------

def test_the_coverage_step_goes_up_a_quarter_and_stops_at_the_ceiling():
    up = coverage_height_step([(10.0, 3.3)], bounds=(1.0, 13.0), covered_frac=0.908)
    assert COVERAGE_HEIGHT_STEP_FRAC == 0.25
    assert up["driver"] == "coverage" and up["next_height_mm"] == 12.5
    assert up["clamped"] is False and "90.8 %" in up["detail"]
    clamped = coverage_height_step([(12.0, 3.3)], bounds=(1.0, 13.0), covered_frac=0.95)
    assert clamped["next_height_mm"] == 13.0 and clamped["clamped"] is True
    pinned = coverage_height_step([(12.0, 3.3), (13.0, 2.0)], bounds=(1.0, 13.0),
                                  covered_frac=0.97)
    assert pinned["next_height_mm"] is None
    assert "height at its ceiling (13 mm" in pinned["detail"]
    assert "raise height_max_mm" in pinned["detail"]


def test_a_coverage_step_is_graded_on_coverage_not_on_x():
    steps = [coverage_height_step([(10.0, 3.3)], bounds=(1.0, 13.0), covered_frac=0.9)]
    grown = {"coverage": {"covered_frac": 0.95}}
    assert grade_height_step(steps, {"x_at_res_ohm": 30.0}, grown) is None
    assert steps[0]["covered_frac_measured"] == 0.95 and "law_broke" not in steps[0]
    steps = [coverage_height_step([(10.0, 3.3)], bounds=(1.0, 13.0), covered_frac=0.9)]
    why = grade_height_step(steps, {"x_at_res_ohm": 3.0}, {"coverage": {"covered_frac": 0.8}})
    assert why and "coverage FELL 90.0 -> 80.0 %" in why and steps[0]["law_broke"] is True


def test_with_the_knob_off_the_hint_names_the_height_for_bandwidth():
    best = {"dims": {"height_mm": 10.0},
            "resonance": {"x_at_res_ohm": 3.3, "coverage": _cov(0.908)}}
    hint = height_hint(best, x_tol_ohm=10.0, f0_hz=F0)
    assert hint["knob"] == "height_mm" and hint["covered_frac"] == 0.908
    assert "tune_height=True" in hint["note"] and "SR-2776" not in hint["note"]
    covered = {"dims": {"height_mm": 10.0},
               "resonance": {"x_at_res_ohm": 3.3, "coverage": _cov(1.0)}}
    assert height_hint(covered, x_tol_ohm=10.0, f0_hz=F0) is None
    assert height_hint({"resonance": {"x_at_res_ohm": 4.0}}, x_tol_ohm=10.0,
                       f0_hz=F0) is None


# --- the search ---------------------------------------------------------------

def test_round7_c_the_tap_converges_and_the_height_climbs_for_the_band(monkeypatch):
    """The round-7 C stop ("the tap has converged and the match is what it
    is") now hands over: 10 → 12.5 mm, the arm carried by Δh, and the band
    covered at 12.5 — converged, where round 7 stopped at 10 mm."""
    board = _CBoard(_widens)
    t = _drive(monkeypatch, board, max_iter=8, tune_height=True, height_max_mm=13.0)
    assert t["ok"], t.get("error")
    heights = [s["height_mm"] for s in board.served]
    assert heights[0] == 10.0 and heights[-1] == 12.5
    (hs,) = t["height_steps"]
    assert hs["driver"] == "coverage" and hs["next_height_mm"] == 12.5
    assert "tap has converged" in hs["why"]
    assert hs["covered_frac"] == pytest.approx(0.908)
    assert hs["covered_frac_measured"] == pytest.approx(1.0)
    after = next(s for s in board.served if s["height_mm"] == 12.5)
    assert after["arm_mm"] == pytest.approx(20.0 - 2.5)
    assert t["converged"] is True and t["match"]["met"] is True
    assert t["height_mm"] == 12.5 and t["dims"]["height_mm"] == 12.5
    assert [h["knob"] for h in t["history"]][-1] == "height"


def test_the_ceiling_names_the_tap_stop_and_the_unused_allowance(monkeypatch):
    """height_max_mm = the start: no room. The stop keeps the tap's reason
    and says the band was short at the ceiling."""
    board = _CBoard(lambda h: 0.908)
    t = _drive(monkeypatch, board, max_iter=8, tune_height=True, height_max_mm=10.0)
    assert t["ok"] and {s["height_mm"] for s in board.served} == {10.0}
    assert t["converged"] is False
    assert "tap has converged" in t["stop_reason"]
    assert "height at its ceiling (10 mm" in t["stop_reason"]
    assert t["height_steps"][-1]["next_height_mm"] is None


def test_coverage_that_falls_with_height_stops_and_keeps_the_better_solve(monkeypatch):
    board = _CBoard(lambda h: 0.908 if h < 11 else 0.8)
    t = _drive(monkeypatch, board, max_iter=8, tune_height=True, height_max_mm=13.0)
    assert t["ok"]
    assert "coverage FELL 90.8 -> 80.0 %" in t["stop_reason"]
    assert t["height_steps"][0]["law_broke"] is True
    assert t["best"]["dims"]["height_mm"] == 10.0


def test_climbing_stops_at_the_ceiling_when_the_band_never_closes(monkeypatch):
    """10 → 12.5 → 13 (clamped), coverage rising but short; then the ceiling."""
    board = _CBoard(lambda h: {10.0: 0.90, 12.5: 0.94}.get(h, 0.96))
    t = _drive(monkeypatch, board, max_iter=12, tune_height=True, height_max_mm=13.0)
    assert t["ok"]
    assert sorted({s["height_mm"] for s in board.served}) == [10.0, 12.5, 13.0]
    assert [s["next_height_mm"] for s in t["height_steps"]] == [12.5, 13.0, None]
    assert "height at its ceiling (13 mm" in t["stop_reason"]
    assert t["best"]["dims"]["height_mm"] == 13.0


def test_x_out_of_tolerance_still_takes_the_x_step(monkeypatch):
    """The coverage step is only for X in tolerance: with X +30 Ω the step
    is SR-2272's, on −X/slope, with no ``driver`` key."""
    board = _CBoard(lambda h: 0.9, x=30.0)
    t = _drive(monkeypatch, board, max_iter=4, tune_height=True, height_max_mm=13.0)
    assert t["ok"] and t["height_steps"]
    assert "driver" not in t["height_steps"][0]
    assert t["height_steps"][0]["slope_from"] == "prior"


def test_with_the_knob_off_the_height_never_moves_and_the_hint_says_why(monkeypatch):
    board = _CBoard(_widens)
    t = _drive(monkeypatch, board, max_iter=6)
    assert t["ok"] and {s["height_mm"] for s in board.served} == {10.0}
    assert t["height_steps"] == []
    assert "SR-2776" not in t["height_hint"]["note"]


def test_a_band_less_tune_is_unchanged(monkeypatch):
    """No declared band: nothing to cover, no coverage step."""
    board = _CBoard(lambda h: 0.9)
    t = _drive(monkeypatch, board, max_iter=6, tune_height=True, height_max_mm=13.0,
               band_hz=None)
    assert t["ok"] and {s["height_mm"] for s in board.served} == {10.0}
    assert t["height_steps"] == []
