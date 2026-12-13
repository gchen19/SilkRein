"""Issue SR-2292 — the tap step SR-2192 takes PAST the dB bar is bounded and graded.

SR-2192 keeps the tap loop stepping while R is off 50 Ω after the bar is met at
f0. On the SR-744 fold (915 MHz, 4 limbs, 8 mm) iter 1 met the bar at −1.0 %,
−12.75 dB, R = 36.4 Ω; the step from there was a limb-boundary segment cross,
0.25 → 0.429, which landed on another mode (R 5.6 Ω, +14.8 %,
``im_z_series_crossing``). The arm loop chased that mode to 107 mm and the run
spent 8 tune solves where 2 had met the bar, with a 57 % scaling-law spread.

Pinned here on those recorded numbers, with stubbed solves (no solver runs):

1. past the bar a segment cross is refused, and any other step is capped;
2. the first solve after a post-bar step is graded against the bar-met solve
   it left, and a step that moved R away from 50 Ω or changed mode is
   reverted — the search stops on the bar-met solve and says so;
3. a post-bar step that does help R is kept (SR-2192's own goal).
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems import ifa_tune as _IFA
from kicad_mcp.openems.ifa_laws import (
    _POST_BAR_TAP_STEP_FRAC,
    _grade_post_bar_probe,
    _limb_bound_tap_step,
    _post_bar_tap_step,
    _tap_step,
)
from kicad_mcp.openems.ifa_tune import tune_ifa
from tests.util.rebind import rebind_everywhere

F0 = 915e6
FOLD = {"n_limbs": 4, "amplitude_mm": 8.0}
# The SR-744 run's iter 1 (b9540f85, issue SR-2292's table): the bar-met solve.
ARM_744 = 73.62
TAP_ARC_744 = 5.2025          # the reachable segment [0, 5.20] mm's outer edge
ANCHOR_744 = {"detuning_pct": -1.0, "s11_at_f0_db": -12.75,
              "r_at_res_ohm": 36.4, "f_res_from": "s11_minimum"}
# Its iter 2: the post-bar tap step's landing.
PROBE_744 = {"detuning_pct": +14.8, "s11_at_f0_db": -0.60,
             "r_at_res_ohm": 5.6, "f_res_from": "im_z_series_crossing"}


def _744_step():
    step = _tap_step(0.25, ARM_744, 5.0, ANCHOR_744["r_at_res_ohm"],
                     match_target_db=-10.0, bounds=(0.05, 0.85))
    return _limb_bound_tap_step(step, feed_frac=0.25, arm_mm=ARM_744,
                                height_mm=5.0, tap_arc_mm=TAP_ARC_744,
                                meander=FOLD, trace_width_mm=0.6)


# --- 1. the step itself -----------------------------------------------------

def test_the_744_post_bar_step_was_a_segment_cross_and_is_refused():
    step = _744_step()
    # What SR-2192 took: a cross to the 31.6 mm segment, feed_frac 0.429.
    assert step["segment_cross"] is True
    assert step["next_feed_frac"] == pytest.approx(0.4293, abs=1e-3)
    assert step["r_predicted_ohm"] is None, "nothing for _grade_tap_law to grade"
    post = _post_bar_tap_step(step, feed_frac=0.25, arm_mm=ARM_744, height_mm=5.0)
    assert post["next_feed_frac"] is None
    assert post["post_bar_refused"] == "segment_cross"
    assert "REFUSED PAST THE BAR" in post["detail"]


def test_a_post_bar_step_is_capped_and_its_prediction_follows_the_cap():
    step = _tap_step(0.25, 80.0, 5.0, 8.0, match_target_db=-10.0)
    assert step["next_feed_frac"] - 0.25 > _POST_BAR_TAP_STEP_FRAC  # the 0.15 cap
    post = _post_bar_tap_step(step, feed_frac=0.25, arm_mm=80.0, height_mm=5.0)
    assert post["next_feed_frac"] == pytest.approx(0.25 + _POST_BAR_TAP_STEP_FRAC)
    assert post["post_bar_capped"] is True
    assert 8.0 < post["r_predicted_ohm"] < step["r_predicted_ohm"]


def test_e_s_post_bar_step_is_inside_the_cap_and_untouched():
    """SR-2192's own case: R = 94.6 Ω, 0.25 → 0.1797 — not capped."""
    step = _tap_step(0.25, 100.2644, 6.0, 94.595, match_target_db=-10.0)
    post = _post_bar_tap_step(step, feed_frac=0.25, arm_mm=100.2644,
                              height_mm=6.0)
    assert post["next_feed_frac"] == step["next_feed_frac"] == pytest.approx(
        0.1797, abs=1e-3)
    assert post["post_bar"] is True and "post_bar_capped" not in post


# --- 2. the probe grade -----------------------------------------------------

def test_the_744_probe_is_a_mode_change():
    why = _grade_post_bar_probe(ANCHOR_744, PROBE_744, tol_pct=1.5)
    assert why and "changed mode" in why and "im_z_series_crossing" in why


@pytest.mark.parametrize("probe, needle", [
    # same mode, R falls further from 50
    ({"detuning_pct": -0.8, "r_at_res_ohm": 30.0, "f_res_from": "s11_minimum"},
     "moved R away"),
    # same mode, R overshoots past 50 by more than it was short
    ({"detuning_pct": -0.8, "r_at_res_ohm": 70.0, "f_res_from": "s11_minimum"},
     "moved R away"),
    # same detector, resonance jumped far past the tolerance
    ({"detuning_pct": +6.0, "r_at_res_ohm": 45.0, "f_res_from": "s11_minimum"},
     "jumped off frequency"),
])
def test_a_probe_that_did_not_help_is_graded_for_revert(probe, needle):
    why = _grade_post_bar_probe(ANCHOR_744, probe, tol_pct=1.5)
    assert why and needle in why


def test_a_probe_that_centres_r_passes():
    probe = {"detuning_pct": -2.0, "r_at_res_ohm": 44.0, "f_res_from": "s11_minimum"}
    assert _grade_post_bar_probe(ANCHOR_744, probe, tol_pct=1.5) is None


# --- 3. through tune_ifa, solves stubbed ------------------------------------

def _run(res: dict, *, arm: float, iter_: int, tap_arc: float | None = None):
    r = {"f_res_hz": F0 * (1 + res["detuning_pct"] / 100), "s11_min_db": -13.0,
         "bw_10db_hz": 0.0, "s11_at_f0_db": -12.0, **res}
    run = {"ok": True, "iter": iter_, "dims": {"arm_mm": arm, "height_mm": 5.0},
           "resonance": r}
    if tap_arc is not None:
        run["layout"] = {"feed_arc_mm": tap_arc}
    return run


def _serve(monkeypatch, rows):
    served = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        i = len(served)
        served.append({"arm_mm": arm_mm, "feed_frac": feed_frac})
        if i >= len(rows):
            pytest.fail(f"solve {i} requested; only {len(rows)} stubbed")
        return rows[i](i, arm_mm, feed_frac)

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    return served


KW = {"f0_hz": F0, "tol_pct": 1.5, "tune_tap": True, "match_target_db": -10.0,
      "arm_iter_per_tap": 3, "height_mm": 5.0, "gnd_len_mm": 60.0,
      "gnd_width_mm": 90.0}


def test_the_744_fold_stops_on_the_bar_met_solve_instead_of_crossing(monkeypatch):
    """The SR-744 call's first pass, replayed: iter 1 meets the bar with R off
    50; the step would cross a limb boundary, so the search stops there —
    2 solves, converged, R stated — rather than spending 6 more."""
    rows = [
        lambda i, a, ff: _run({"detuning_pct": -4.6, "s11_at_f0_db": -4.31,
                               "r_at_res_ohm": 30.7, "f_res_from": "s11_minimum"},
                              arm=76.56, iter_=i, tap_arc=TAP_ARC_744),
        lambda i, a, ff: _run(ANCHOR_744, arm=ARM_744, iter_=i,
                              tap_arc=TAP_ARC_744),
    ]
    served = _serve(monkeypatch, rows)
    t = tune_ifa(max_iter=8, meander=FOLD, arm_mm=76.56, **KW)
    assert t["ok"], t.get("error")
    assert len(served) == 2
    assert t["converged"] is True
    assert t["best"]["iter"] == 1
    (step,) = t["tap_steps"]
    assert step["post_bar_refused"] == "segment_cross"
    assert "REFUSED PAST THE BAR" in t["stop_reason"]
    assert "R = 36.4" in t["stop_reason"], "the R left off 50 is said"
    assert t["match"]["r_within_tol"] is False


def test_a_post_bar_probe_that_changes_mode_is_reverted(monkeypatch):
    """A straight arm (no segment to refuse): the post-bar step is taken, its
    probe lands on another mode, and the search reverts — it does not hand
    the off-mode solve to the arm loop to chase."""
    rows = [
        lambda i, a, ff: _run(ANCHOR_744, arm=73.62, iter_=i),
        lambda i, a, ff: _run(PROBE_744, arm=a, iter_=i),
    ]
    served = _serve(monkeypatch, rows)
    t = tune_ifa(max_iter=8, arm_mm=73.62, **KW)
    assert t["ok"], t.get("error")
    assert len(served) == 2, "no arm step was taken on the off-mode probe"
    assert served[1]["arm_mm"] == served[0]["arm_mm"] == 73.62
    assert served[1]["feed_frac"] > 0.25
    assert t["converged"] is True
    assert t["best"]["iter"] == 0, "the bar-met solve ships, not the probe"
    (step,) = t["tap_steps"]
    assert step["reverted"] is True and step["probe_iter"] == 1
    assert step["r_measured_ohm"] == 5.6
    assert t["history"][1]["reverted_tap_probe"] is True
    assert "changed mode" in t["stop_reason"]
    assert "reverted to the bar-met solve (iter 0" in t["stop_reason"]


def test_a_post_bar_probe_that_centres_r_is_kept(monkeypatch):
    """SR-2192's goal survives: the probe moves R toward 50 and the search
    carries on from it, here straight to 'resonance and match both met'."""
    rows = [
        lambda i, a, ff: _run(ANCHOR_744, arm=73.62, iter_=i),
        lambda i, a, ff: _run({"detuning_pct": -0.5, "s11_at_f0_db": -22.0,
                               "r_at_res_ohm": 47.0,
                               "f_res_from": "s11_minimum"}, arm=a, iter_=i),
    ]
    served = _serve(monkeypatch, rows)
    t = tune_ifa(max_iter=8, arm_mm=73.62, **KW)
    assert t["ok"], t.get("error")
    assert len(served) == 2
    assert t["converged"] is True and t["match"]["met"] is True
    assert t["best"]["iter"] == 1
    assert t["stop_reason"] == "resonance and match both met"
    assert "reverted" not in t["tap_steps"][0]
