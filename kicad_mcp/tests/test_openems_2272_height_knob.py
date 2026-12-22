"""Issue SR-2272 — the IFA tuner's third coordinate: the arm height above the
ground edge, stepped by ΔX / slope to zero the series reactance at the dip.

SR-2192's X-knob sweep measured ``height_mm`` as the series-reactance knob
(−11 Ω/mm at 2.44 GHz on 1.6 mm FR4, zero near 7.5 mm on the eval's A
board) and ``feed_frac`` as a knob that moves X together with R. The tuner
searched the arm (frequency) and the tap (R) and held the height. Pinned
here with a stubbed solver, no openEMS:

1. the step law — the prior slope and its frequency scaling, the measured
   secant replacing it from the second height, the cap, the bounds, the
   refusal on a flat or wrong-signed slope;
2. the search — tap first while R is off, height while X at the dip is off
   once R is centred or the tap cannot move; the per-row record (``knob``,
   ``height_mm``, ``x_at_res_ohm``); the in-flight grade; ``height_steps``,
   ``height_law``, the ``control.checks`` entry; and, with the knob OFF,
   ``height_hint``;
3. the MCP surface — the three knobs forwarded only when set, the tool's
   docstring inside the SR-2196 ratchet.
"""
from __future__ import annotations

import inspect

import pytest
from silkroute.server.tool_descriptions import as_sent

import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems import ifa_tune as _IFA
from kicad_mcp.openems.ifa_height import (
    HEIGHT_MIN_MM_DEFAULT,
    X_PER_MM_PRIOR_OHM,
    X_TOL_OHM_DEFAULT,
    grade_height_step,
    height_check,
    height_hint,
    height_law,
    height_step,
    measured_slope,
    prior_slope_ohm_per_mm,
    x_at_res,
)
from kicad_mcp.openems.ifa_laws import _scaling_law, _tap_law
from kicad_mcp.openems.ifa_tune import _min_arm_for, tune_ifa
from tests.util.rebind import rebind_everywhere

F0 = 2.44175e9
BLE = (2.4e9, 2.4835e9)


# --- 1. the step law --------------------------------------------------------

def test_the_prior_slope_is_the_sweep_s_and_scales_with_frequency():
    assert X_PER_MM_PRIOR_OHM == -11.0
    assert prior_slope_ohm_per_mm(F0) == pytest.approx(-11.0)
    # A reactance per unit length goes as ω: 5.5 GHz is 2.25× steeper.
    assert prior_slope_ohm_per_mm(5.5e9) == pytest.approx(-11.0 * 5.5e9 / F0)


def test_the_first_step_is_on_the_prior_and_lands_where_the_sweep_crossed_zero():
    """The sweep's control: height 5 mm, X at the dip +32.4 Ω. One step on
    −11 Ω/mm asks for 5 + 32.4/11 = 7.95 mm — capped at half the height
    (7.5 mm), which is where the sweep measured the zero crossing."""
    st = height_step([(5.0, 32.4)], f0_hz=F0, bounds=(1.0, 10.0))
    assert st["slope_from"] == "prior" and st["slope_ohm_per_mm"] == -11.0
    assert st["dh_raw_mm"] == pytest.approx(2.945, abs=1e-3)
    assert st["step_capped"] is True and st["clamped"] is False
    assert st["next_height_mm"] == 7.5
    assert st["x_predicted_ohm"] == pytest.approx(32.4 - 27.5, abs=1e-3)
    assert "prior slope -11.00" in st["detail"] and "(step capped)" in st["detail"]


def test_the_secant_measured_on_the_board_replaces_the_prior_from_the_second_height():
    """Two heights measured: 5 mm → +32.4 Ω, 6 mm → +15.0 Ω (the sweep's
    rows) is −17.4 Ω/mm on THIS board; the next step uses it, not the prior."""
    pts = [(5.0, 32.4), (6.0, 15.0)]
    m = measured_slope(pts)
    assert m["slope_ohm_per_mm"] == pytest.approx(-17.4)
    assert m["from_heights_mm"] == [5.0, 6.0]
    st = height_step(pts, f0_hz=F0, bounds=(1.0, 12.0))
    assert st["slope_from"] == "measured"
    assert st["next_height_mm"] == pytest.approx(6.0 + 15.0 / 17.4, abs=1e-3)
    assert st["step_capped"] is False
    # The secant is over the LAST two distinct heights: a tap pass at the
    # same height in between does not count as a height move.
    pts2 = [(5.0, 32.4), (5.0, 13.0), (6.2, 2.0)]
    assert measured_slope(pts2)["from_heights_mm"] == [5.0, 6.2]
    assert measured_slope(pts2)["slope_ohm_per_mm"] == pytest.approx((2.0 - 13.0) / 1.2)
    assert measured_slope([(5.0, 32.4)]) is None
    assert measured_slope([(5.0, 32.4), (5.0, 13.0)]) is None


def test_the_step_is_clamped_to_the_brief_s_allowance_and_a_visited_bound_pins_it():
    st = height_step([(5.0, 32.4)], f0_hz=F0, bounds=(1.0, 6.0))
    assert st["clamped"] is True and st["next_height_mm"] == 6.0
    # Already at the ceiling with X still off: pinned, with the arithmetic fix.
    st2 = height_step([(5.0, 32.4), (6.0, 15.0)], f0_hz=F0, bounds=(1.0, 6.0))
    assert st2["next_height_mm"] is None
    assert "pinned at its ceiling" in st2["detail"]
    assert "pF in series" in st2["detail"] and "height_max_mm" in st2["detail"]
    # Capacitive residual walks the height DOWN, to the floor.
    st3 = height_step([(10.0, -19.9)], f0_hz=F0, bounds=(8.5, 12.0))
    assert st3["dh_raw_mm"] < 0 and st3["next_height_mm"] == 8.5


def test_within_tolerance_is_no_step_and_a_broken_law_refuses():
    assert height_step([(5.0, 4.0)], f0_hz=F0, bounds=(1, 10))["next_height_mm"] is None
    flat = height_step([(5.0, 30.0), (6.0, 29.0)], f0_hz=F0, bounds=(1, 10))
    assert flat["next_height_mm"] is None and "under 2 Ω/mm" in flat["detail"]
    wrong = height_step([(5.0, 30.0), (6.0, 45.0)], f0_hz=F0, bounds=(1, 10))
    assert wrong["next_height_mm"] is None and "WRONG sign" in wrong["detail"]
    assert "nH in series" not in wrong["detail"] and "pF in series" in wrong["detail"]


def test_grading_a_height_step_records_the_miss_and_breaks_on_the_wrong_way():
    step = height_step([(5.0, 32.4)], f0_hz=F0, bounds=(1.0, 10.0))
    steps = [dict(step)]
    assert grade_height_step(steps, {"x_at_res_ohm": 2.0}) is None
    assert steps[0]["x_measured_ohm"] == 2.0
    assert steps[0]["law_ratio"] == pytest.approx(
        (2.0 - 32.4) / (step["x_predicted_ohm"] - 32.4), abs=1e-3)
    # X grew in magnitude, the other way: the law is falsified.
    steps = [dict(step)]
    why = grade_height_step(steps, {"x_at_res_ohm": 40.0})
    assert why and "height law broke" in why and "the other way" in why
    assert steps[0]["law_broke"] is True
    # An overshoot past zero is a size miss, not a break: the secant re-fits.
    steps = [dict(step)]
    assert grade_height_step(steps, {"x_at_res_ohm": -8.0}) is None
    assert grade_height_step([], {"x_at_res_ohm": 40.0}) is None


def test_the_hint_names_the_knob_and_the_element_with_the_knob_off():
    best = {"resonance": {"x_at_res_ohm": 35.0}, "dims": {"height_mm": 5.0}}
    hint = height_hint(best, x_tol_ohm=10.0, f0_hz=F0)
    assert hint["knob"] == "height_mm"
    assert hint["height_suggested_mm"] == pytest.approx(8.18, abs=0.01)
    assert hint["series_cancel"]["kind"] == "capacitor" and "pF" in hint["note"]
    assert height_hint({"resonance": {"x_at_res_ohm": 4.0}}, x_tol_ohm=10.0, f0_hz=F0) is None
    assert height_hint(None, x_tol_ohm=10.0, f0_hz=F0) is None


def test_x_at_the_dip_is_read_from_the_resonance_or_the_tracked_candidate():
    assert x_at_res({"x_at_res_ohm": 12.5}) == 12.5
    # A resonance recorded before SR-2272: the candidate at f_res carries it.
    old = {"f_res_hz": 2.49e9, "candidates": [
        {"f_hz": 2.49e9, "kind": "s11_minimum", "x_ohm": 32.4},
        {"f_hz": 3.0e9, "kind": "im_z_series_crossing"}]}
    assert x_at_res(old) == 32.4
    assert x_at_res({"f_res_hz": 1.0}) is None and x_at_res(None) is None


def test_the_height_law_is_graded_over_the_visited_heights():
    hist = [{"height_mm": 5.0, "x_at_res_ohm": 40.0, "f_res_from": "s11_minimum"},
            {"height_mm": 5.0, "x_at_res_ohm": 32.4, "f_res_from": "s11_minimum"},
            {"height_mm": 6.0, "x_at_res_ohm": 15.0, "f_res_from": "s11_minimum"},
            {"height_mm": 8.0, "x_at_res_ohm": -4.2, "f_res_from": "s11_minimum"},
            {"height_mm": 3.0, "x_at_res_ohm": -0.5, "f_res_from": "im_z_series_crossing"}]
    law = height_law(hist)
    # The 3 mm crossing is not a dip and does not count; one point per height.
    assert law["ok"] is True and law["n_points"] == 3
    assert law["heights_mm"] == [5.0, 6.0, 8.0]
    assert law["x_at_res_ohm"][0] == 32.4        # the LAST solve at 5 mm
    assert law["slope_ohm_per_mm"] == pytest.approx((-17.4 - 9.6) / 2, abs=0.01)
    assert law["monotonic"] is True and law["slope_spread_pct"] > 50
    assert height_law(hist[:2])["ok"] is None
    # A sign flip between heights is not the law.
    bad = [*hist[:3], {"height_mm": 8.0, "x_at_res_ohm": 20.0, "f_res_from": "s11_minimum"}]
    assert height_law(bad)["ok"] is False and height_law(bad)["monotonic"] is False


# --- 2. the search ------------------------------------------------------------

def _run(det, s11_f0, *, r, x, iter_=0, height=5.0, arm=20.0, cov=None):
    res = {"f_res_hz": F0 * (1 + det / 100), "detuning_pct": det,
           "s11_at_f0_db": s11_f0, "s11_min_db": s11_f0, "r_at_res_ohm": r,
           "x_at_res_ohm": x, "bw_10db_hz": 0.0, "f_res_from": "s11_minimum"}
    if cov is not None:
        res["coverage"] = cov
    return {"ok": True, "iter": iter_,
            "dims": {"arm_mm": arm, "height_mm": height, "feed_offset_mm": 0.25 * arm,
                     "trace_width_mm": 0.6},
            "control": {"passed": True, "checks": [
                {"name": "no_dropped_primitives", "pass": True, "detail": ""}]},
            "resonance": res}


def _cov(frac):
    return {"declared": True, "covered": frac >= 1.0, "covered_frac": frac,
            "worst_db": -9.0 if frac < 1 else -12.0, "band_hz": list(BLE),
            "bar_db": -10.0, "uncovered_spans_hz": [] if frac >= 1 else [[2.4e9, 2.44e9]],
            "worst_f_hz": 2.4e9}


A_KW = {"f0_hz": F0, "tol_pct": 1.0, "tune_tap": True, "match_target_db": -10.0,
        "height_mm": 5.0, "arm_mm": 20.0, "trace_width_mm": 0.6,
        "gnd_len_mm": 20.0, "gnd_width_mm": 35.0, "eps_r": 4.4, "h_mm": 1.6,
        "band_hz": BLE}


class _Board:
    """A stand-in A board: every solve lands on frequency; R is 38 Ω at the
    starting tap and 50 Ω once the tap has moved; X at the dip follows the
    sweep's law, −11 Ω/mm from +32.4 at 5 mm (so zero near 7.95 mm); the
    band is covered once |X| is under 10 Ω."""

    def __init__(self, slope=-11.0, r_after_tap=50.0, x0=32.4):
        self.served: list[dict] = []
        self.slope, self.r_after_tap, self.x0 = slope, r_after_tap, x0

    def __call__(self, *, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        h = float(kw.get("height_mm", 5.0))
        self.served.append({"arm_mm": arm_mm, "feed_frac": feed_frac,
                            "height_mm": h, "sim_dir": sim_dir})
        x = self.x0 + self.slope * (h - 5.0)
        r = 38.0 if abs(feed_frac - 0.25) < 1e-9 else self.r_after_tap
        # Coverage grows as |X| falls, so the ranking sees the height move.
        covered = (1.0 if abs(x) <= 10.0 and abs(r - 50) <= 10
                   else round(max(0.0, 1.0 - abs(x) / 50.0), 2))
        s11 = -20.0 if covered == 1.0 else -9.5
        return _run(0.0, s11, r=r, x=x, iter_=len(self.served) - 1, height=h,
                    arm=arm_mm, cov=_cov(covered))


def _drive(monkeypatch, board, **kw):
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", board)
    return tune_ifa(**{**A_KW, **kw})


def test_tap_first_then_height_and_the_height_step_covers_the_band(monkeypatch):
    """Solve 1 (5 mm, tap 0.25): R = 38, X = +32 → R is off, the TAP steps.
    Solve 2 (5 mm, new tap): R = 50, X = +32, band 50 % → R is in, X is
    off, the HEIGHT steps on the prior slope, capped to 7.5 mm, and the arm
    carries L + H over. Solve 3 (7.5 mm): X = +4.9 → covered, converged."""
    board = _Board()
    t = _drive(monkeypatch, board, max_iter=8, tune_height=True, height_max_mm=10.0)
    assert t["ok"], t.get("error")
    assert [s["height_mm"] for s in board.served] == [5.0, 5.0, 7.5]
    assert board.served[1]["feed_frac"] != 0.25
    assert board.served[2]["arm_mm"] == pytest.approx(20.0 - 2.5)
    assert board.served[2]["sim_dir"] is None
    assert t["converged"] is True and t["match"]["met"] is True
    assert t["coverage"]["covered"] is True
    # The record: which knob moved, at what height, with what X.
    assert [h["knob"] for h in t["history"]] == ["start", "tap", "height"]
    assert [h["height_mm"] for h in t["history"]] == [5.0, 5.0, 7.5]
    assert t["history"][1]["x_at_res_ohm"] == pytest.approx(32.4)
    assert t["history"][2]["x_at_res_ohm"] == pytest.approx(32.4 - 27.5)
    (hs,) = t["height_steps"]
    assert hs["slope_from"] == "prior" and hs["next_height_mm"] == 7.5
    assert hs["x_measured_ohm"] == pytest.approx(4.9) and hs["law_ratio"] == pytest.approx(1.0)
    assert "R = 50" not in hs["why"] and "tap keeps stepping" not in hs["why"]
    assert t["height_mm"] == 7.5 and t["dims"]["height_mm"] == 7.5
    assert t["match"]["x_at_res_ohm"] == pytest.approx(4.9)
    law = t["height_law"]
    assert law["ok"] is True and law["slope_ohm_per_mm"] == pytest.approx(-11.0)
    # The control check rides on best, and best.control.passed with it.
    chk = next(c for c in t["best"]["control"]["checks"]
               if c["name"] == "series_reactance_zeroed_at_the_dip")
    assert chk["pass"] is True
    assert "height 5 -> 7.5 mm in 1 step(s)" in chk["detail"]
    assert "slope measured -11.00" in chk["detail"]
    assert t["best"]["control"]["passed"] is True
    assert "height_hint" not in t
    # The laws read each row's own height: the tap law's two points are at
    # 5 mm and the scaling law's product is on L + H per row.
    assert t["tap_law"]["n_points"] == 3
    assert t["scaling_law"]["n_points"] == 3


def test_the_second_height_step_is_on_the_measured_secant(monkeypatch):
    """A board whose slope is −6 Ω/mm (steeper prior): the prior's 7.5 mm
    step leaves +17.4 Ω; the secant measured from the two heights is −6 and
    the next step asks for 7.5 + 17.4/6 = 10.4 mm, clamped to 10."""
    board = _Board(slope=-6.0)
    t = _drive(monkeypatch, board, max_iter=10, tune_height=True, height_max_mm=10.0)
    assert t["ok"], t.get("error")
    assert [s["height_mm"] for s in board.served] == [5.0, 5.0, 7.5, 10.0]
    s1, s2 = t["height_steps"]
    assert s1["slope_from"] == "prior" and s1["law_ratio"] == pytest.approx(6 / 11, abs=1e-3)
    assert s2["slope_from"] == "measured"
    assert s2["slope_ohm_per_mm"] == pytest.approx(-6.0)
    assert s2["measured"]["from_heights_mm"] == [5.0, 7.5]
    assert s2["clamped"] is True and s2["next_height_mm"] == 10.0
    assert t["converged"] is True
    assert t["history"][-1]["x_at_res_ohm"] == pytest.approx(32.4 - 30.0)
    assert t["history"][-1]["knob"] == "height"


def test_a_pinned_height_stops_with_the_series_element_named(monkeypatch):
    """The brief allows 6 mm: one clamped step to 6 (X +21.4 Ω), then the
    ceiling is already visited and the search stops naming the element."""
    board = _Board()
    t = _drive(monkeypatch, board, max_iter=10, tune_height=True, height_max_mm=6.0)
    assert t["ok"]
    assert [s["height_mm"] for s in board.served] == [5.0, 5.0, 6.0]
    assert t["converged"] is False
    assert "height pinned at its ceiling (6 mm" in t["stop_reason"]
    assert "pF in series" in t["stop_reason"]
    assert t["height_steps"][-1]["next_height_mm"] is None
    chk = next(c for c in t["best"]["control"]["checks"]
               if c["name"] == "series_reactance_zeroed_at_the_dip")
    assert chk["pass"] is False and "+21.4 Ω" in chk["detail"]
    assert t["best"]["control"]["passed"] is False


def test_a_height_move_the_wrong_way_stops_the_search(monkeypatch):
    board = _Board(slope=+8.0)
    t = _drive(monkeypatch, board, max_iter=10, tune_height=True, height_max_mm=10.0)
    assert t["ok"] and len(board.served) == 3
    assert "height law broke" in t["stop_reason"] and "the other way" in t["stop_reason"]
    assert t["height_steps"][0]["law_broke"] is True
    assert t["height_law"]["ok"] is False
    assert t["height_law"]["slope_ohm_per_mm"] == pytest.approx(8.0)


class _MetWithResidualX(_Board):
    """Round-3 B (SR-2464): R 50 Ω from the start tap, the band covered at the
    bar on the first pass, and X at the dip −13 Ω — off the 10 Ω tolerance
    with nothing left for the knob to do."""

    def __call__(self, *, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        h = float(kw.get("height_mm", 5.0))
        self.served.append({"arm_mm": arm_mm, "feed_frac": feed_frac,
                            "height_mm": h, "sim_dir": sim_dir})
        return _run(0.0, -13.0, r=50.0, x=-13.0, iter_=len(self.served) - 1,
                    height=h, arm=arm_mm, cov=_cov(1.0))


def test_a_search_that_converges_before_the_height_step_waives_the_check(monkeypatch):
    """SR-2464: the "met" test runs before the height step, so the knob takes
    0 steps and the residual X is a record, not a failed control check —
    the SR-767 gate passed round 3 B's board with exactly this record."""
    board = _MetWithResidualX()
    t = _drive(monkeypatch, board, max_iter=8, tune_height=True, height_max_mm=10.0)
    assert t["ok"], t.get("error")
    assert t["converged"] is True and t["match"]["met"] is True
    assert t["height_steps"] == [] and [s["height_mm"] for s in board.served] == [5.0]
    chk = next(c for c in t["best"]["control"]["checks"]
               if c["name"] == "series_reactance_zeroed_at_the_dip")
    assert chk["pass"] is True
    assert chk["waived_by"] == "objective met at the bar"
    assert chk["x_residual_ohm"] == pytest.approx(-13.0)
    assert "X at the dip = -13.0 Ω" in chk["detail"]
    assert "height 5 -> 5 mm in 0 step(s)" in chk["detail"]
    assert "waived" in chk["detail"] and "pF in series" not in chk["detail"]
    assert t["best"]["control"]["passed"] is True


def test_the_waiver_needs_the_objective_and_an_in_tolerance_x_needs_no_waiver():
    """Unit: off-tolerance X fails without the objective (and names the
    element), passes with it (and says so); in-tolerance X passes clean."""
    best = {"dims": {"height_mm": 5.0}, "resonance": {"x_at_res_ohm": -18.3}}
    kw = {"x_tol_ohm": 10.0, "f0_hz": 5.5e9, "height_steps": [], "law": {},
          "start_height_mm": 5.0}
    failed = height_check(best, **kw)
    assert failed["pass"] is False and "waived_by" not in failed
    assert "nH in series" in failed["detail"]
    waived = height_check(best, objective_met=True, **kw)
    assert waived["pass"] is True and waived["waived_by"] == "objective met at the bar"
    assert waived["x_residual_ohm"] == pytest.approx(-18.3)
    assert "in series" not in waived["detail"]
    clean = height_check({"dims": {"height_mm": 5.0}, "resonance": {"x_at_res_ohm": 4.0}},
                         objective_met=True, **kw)
    assert clean["pass"] is True and "waived_by" not in clean


def test_the_height_takes_over_when_the_tap_cannot_move(monkeypatch):
    """R stays 38 Ω whatever the tap does (the tap law breaks: predicted 50,
    measured 38 is under the 2× break ratio, so the loop steps the tap again
    until the step is below 0.001). The tap stop hands over to the height,
    whose step names both reasons."""
    board = _Board(r_after_tap=38.0)
    t = _drive(monkeypatch, board, max_iter=12, tune_height=True, height_max_mm=10.0,
               r_tol_ohm=5.0)
    assert t["ok"], t.get("error")
    assert t["height_steps"], t["stop_reason"]
    hs = t["height_steps"][0]
    assert hs["why"].count(";") >= 1 and "tap" in hs["why"]
    assert any(s["height_mm"] > 5.0 for s in board.served)
    knobs = [h["knob"] for h in t["history"]]
    assert "height" in knobs and knobs.index("height") > knobs.index("tap")


def test_with_the_knob_off_the_search_is_unchanged_and_the_hint_names_it(monkeypatch):
    """Same board, ``tune_height`` off (the default): the tap keeps stepping
    on the band as before SR-2272 — the height never moves — and the result
    carries ``height_hint`` with the suggested height and the series C."""
    board = _Board()
    t = _drive(monkeypatch, board, max_iter=4)
    assert t["ok"]
    assert {s["height_mm"] for s in board.served} == {5.0}
    assert t["height_steps"] == [] and t["height_law"]["ok"] is None
    assert t["converged"] is False
    hint = t["height_hint"]
    assert hint["knob"] == "height_mm" and hint["x_at_res_ohm"] == pytest.approx(32.4)
    assert hint["height_suggested_mm"] == pytest.approx(5 + 32.4 / 11, abs=0.01)
    assert hint["series_cancel"]["kind"] == "capacitor"
    assert "tune_height=True" in hint["note"]
    assert all(c["name"] != "series_reactance_zeroed_at_the_dip"
               for c in t["best"]["control"]["checks"])
    assert all("height_mm" in h and "knob" in h for h in t["history"])
    assert t["history"][0]["knob"] == "start"


def test_the_knob_needs_the_tap_loop_and_a_start_inside_the_bounds(monkeypatch):
    board = _Board()
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", board)
    with pytest.raises(ValueError, match="tune_tap=True"):
        tune_ifa(**{**A_KW, "tune_tap": False, "tune_height": True})
    with pytest.raises(ValueError, match="outside the height bounds"):
        tune_ifa(**{**A_KW, "tune_height": True, "height_max_mm": 4.0})
    assert not board.served
    assert HEIGHT_MIN_MM_DEFAULT == 1.0 and X_TOL_OHM_DEFAULT == 10.0


def test_the_laws_read_each_row_s_own_height():
    rows = [{"arm_mm": 20.0, "height_mm": 5.0, "f_res_hz": 2.4e9, "feed_frac": 0.25,
             "r_at_res_ohm": 40.0, "f_res_from": "s11_minimum"},
            {"arm_mm": 18.0, "height_mm": 7.5, "f_res_hz": 2.4e9 * 25.0 / 25.5,
             "feed_frac": 0.25, "r_at_res_ohm": 40.0, "f_res_from": "s11_minimum"}]
    # f × (L + H) is 25 × f1 = 25.5 × f2: the quarter-wave product holds.
    assert _scaling_law(rows, 5.0)["product_spread_pct"] == pytest.approx(0.0, abs=1e-6)
    # Without the per-row height the second row would read 23 mm (10 % off).
    stale = [dict(r) for r in rows]
    for r in stale:
        del r["height_mm"]
    assert _scaling_law(stale, 5.0)["product_spread_pct"] > 5.0
    assert _tap_law(rows, 5.0)["ok"] is None     # one tap, as before


def test_the_polish_runs_on_the_height_the_search_ended_on(monkeypatch):
    board = _Board()
    t = _drive(monkeypatch, board, max_iter=8, tune_height=True, height_max_mm=10.0,
               polish_res_fine_mm=0.3, polish_max_iter=1)
    assert t["ok"] and t["polish"]["ok"]
    assert board.served[-1]["height_mm"] == 7.5
    assert t["history"][-1]["rig"] == "polish" and t["history"][-1]["knob"] == "polish"
    assert t["history"][-1]["height_mm"] == 7.5
    # The check is on the polished best (the polish replaced `best`).
    names = [c["name"] for c in t["best"]["control"]["checks"]]
    assert names.count("series_reactance_zeroed_at_the_dip") == 1


def test_a_straight_arm_s_step_is_clamped_above_the_tap_s_short_gap(monkeypatch):
    """The B board's failure mode (A/B run 10-30): at feed_frac 0.135 the arm
    law asked for 5.42 mm, whose 0.73 mm tap offset sits 0.13 mm from the
    short, and `_ifa_layout` refused it — the whole tune came back ok: False
    with six good solves in it. SR-2321's floor (merged ahead of this PR, which
    first fixed it its own way) clamps the step at the shortest arm the tap
    can be built on, (w + 0.2 + 0.01) / feed_frac; this holds it end to end
    on the board that found it."""
    kw = {"trace_width_mm": 0.6}
    assert _min_arm_for(None, 0.135, kw)["min_arm_mm"] == pytest.approx(0.81 / 0.135)
    assert _min_arm_for(None, 0.3, kw)["min_arm_mm"] == pytest.approx(2.7)
    served: list = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        served.append(arm_mm)
        # Reads 11 % low whatever the arm: the law keeps asking for a shorter one.
        det = -11.0
        run = _run(det, -3.0, r=5.0, x=0.0, iter_=len(served) - 1,
                   height=kw.get("height_mm", 4.0), arm=arm_mm)
        return run

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    t = tune_ifa(f0_hz=5.5e9, max_iter=3, tol_pct=1.0, tune_tap=False,
                 height_mm=4.0, arm_mm=6.6, feed_frac=0.135, trace_width_mm=0.6,
                 gnd_len_mm=30.0, gnd_width_mm=50.0, eps_r=4.4, h_mm=1.0)
    assert t["ok"], t.get("error")
    floor = 0.81 / 0.135
    assert all(a >= floor - 1e-9 for a in served[1:]), served
    assert any(s.get("clamped_short") for s in t["arm_steps"])
    assert "SR-2321" not in t["arm_steps"][0]["how"]
    assert "from the short" in t["arm_steps"][0]["how"]


def test_the_height_step_s_arm_carry_is_held_at_the_tap_floor():
    """Raising the height warm-starts the next pass at ``arm − Δh`` with the
    tap held — on a short straight arm that carry can put the tap under
    SR-2321's floor, and the next pass's first solve would be refused by the
    layout (ok: False). The carry is held at SR-2321's ``arm_floor_mm``."""
    from kicad_mcp.openems.ifa_search import _take_height_step
    from kicad_mcp.openems.ifa_tap_floor import arm_floor_mm

    hctl = {"on": True, "x_tol_ohm": 10.0, "min_mm": 1.0, "max_mm": 8.0,
            "start_mm": 4.0}
    kw = {"trace_width_mm": 0.6}
    steps: list = []
    h, arm, stop = _take_height_step(
        steps, [(4.0, 30.0)], hctl=hctl, f0_hz=5.5e9, t=0, arm=6.2,
        feed_frac=0.135, why="X off", tap_stopped=None, kw=kw)
    assert stop is None and h > 4.0
    floor = arm_floor_mm(0.135, 0.6)
    assert 6.2 - (h - 4.0) < floor           # the unclamped carry is unbuildable
    assert arm == pytest.approx(floor)
    assert steps[-1]["arm_floor_clamped"] == pytest.approx(floor, abs=1e-4)
    # A long arm's carry is untouched.
    steps2: list = []
    h2, arm2, _ = _take_height_step(
        steps2, [(4.0, 30.0)], hctl=hctl, f0_hz=5.5e9, t=0, arm=20.0,
        feed_frac=0.25, why="X off", tap_stopped=None, kw=kw)
    assert arm2 == pytest.approx(20.0 - (h2 - 4.0))
    assert "arm_floor_clamped" not in steps2[-1]


def test_the_resonance_block_carries_x_at_the_dip():
    import numpy as np

    from kicad_mcp.openems.farfield import _port_resonance

    class _Port:
        def CalcPort(self, path, band, ref_impedance=50.0):
            f = np.asarray(band)
            # A dip at F0 (R rises steeply away from it) with +j35 left over.
            z = (50.0 + 5e4 * (f / F0 - 1.0) ** 2) + 1j * (35.0 + 400.0 * (f / F0 - 1.0))
            self.uf_tot, self.if_tot = z, np.ones_like(z)
            self.uf_inc = 0.5 * (z + ref_impedance)
            self.uf_ref = z - self.uf_inc
            self.if_inc = self.uf_inc / ref_impedance

    res, _s, _p = _port_resonance(_Port(), "", F0, span=0.2, n_freq=401)
    # X is read AT the dip the detector picked (the X slope pulls the dip a
    # little below F0), the same sample r_at_res_ohm comes from.
    u = res["f_res_hz"] / F0 - 1.0
    assert res["f_res_from"] == "s11_minimum"
    assert res["x_at_res_ohm"] == pytest.approx(35.0 + 400.0 * u, abs=0.5)
    assert res["r_at_res_ohm"] == pytest.approx(50.0 + 5e4 * u * u, abs=0.5)
    assert 20.0 < res["x_at_res_ohm"] < 36.0


# --- 3. the MCP surface -------------------------------------------------------

@pytest.fixture
def recorded_tune(monkeypatch):
    calls: list[dict] = []

    def fake_tune(**kw):
        calls.append(kw)
        return {"ok": True, "converged": True, "best": None, "history": []}

    monkeypatch.setattr(ifa_facade, "tune_ifa", fake_tune)
    monkeypatch.setattr(srv.OpenEMSBackend, "available",
                        lambda self: {"available": True})
    return calls


def test_the_tool_forwards_the_height_knobs_only_when_set(recorded_tune):
    assert srv.openems_synthesize_ifa(f0_hz=F0)["ok"]
    assert srv.openems_synthesize_ifa(f0_hz=F0, tune_tap=True, tune_height=True,
                                      height_max_mm=8.0, x_tol_ohm=5.0)["ok"]
    unset, set_ = recorded_tune
    for k in ("tune_height", "height_max_mm", "x_tol_ohm"):
        assert k not in unset, k
    assert set_["tune_height"] is True and set_["height_max_mm"] == 8.0
    assert set_["x_tol_ohm"] == 5.0
    lib = set(inspect.signature(tune_ifa).parameters)
    assert {"tune_height", "height_max_mm", "height_min_mm", "x_tol_ohm"} <= lib
    # The library default is OFF: the A/B decides, not the tool.
    assert inspect.signature(tune_ifa).parameters["tune_height"].default is False


def test_the_tool_docstring_names_the_knob_inside_the_ratchet():
    doc = as_sent(srv.openems_synthesize_ifa.__doc__)   # what the client receives
    assert "SR-2272" in doc and "tune_height" in doc and "height_max_mm" in doc
    assert "series_reactance_zeroed_at_the_dip" in doc
    assert len(doc) <= 8209          # the SR-2192 ceiling, unchanged
    assert not [i for i, c in enumerate(doc) if c == "⚠" and i >= 2000]
