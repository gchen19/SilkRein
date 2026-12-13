"""Issue SR-2321 — the tuner walked its own tap into ``_ifa_layout``'s
tap-to-short refusal (feed copper under 0.2 mm from the short) and returned
``ok: False`` with no ``best``: the SR-2272 A/B on SR-2184's Wi-Fi 5 board, both
arms, seven solves each. The tap bound was a fraction of the arm, blind to
the trace width; the arm floor was the meander's only (0.0 on a straight arm).

Now the floor is a bound in both steps — the tap step clamps at it (and stops
there with the reason when it is already on it), the arm step clamps at the
arm the current tap can still be built at — and the search keeps the best
solve it found. The replay below lays every solve out with the REAL
``_ifa_layout`` under a fake solver, so a tune that still walked into the
guard would raise exactly as production did. No solver runs.
"""
from __future__ import annotations

import math

import pytest

import kicad_mcp.openems.ifa_tune as _IFA
from kicad_mcp.openems.ifa_geometry import (
    _MIN_TAP_GAP_MM,
    _feed_width_mm,
    _ifa_layout,
    ifa_dimensions_mm,
)
from kicad_mcp.openems.ifa_tap_floor import (
    TAP_FLOOR_MARGIN_MM,
    apply_tap_floor,
    arm_floor_mm,
    tap_floor_frac,
    tap_floor_offset_mm,
)
from kicad_mcp.openems.ifa_tune import _arm_step, tune_ifa
from tests.util.rebind import rebind_everywhere

FW = _feed_width_mm(50.0, 1.0, 4.4)   # the B board's 50 Ohm feed on 1.0 mm FR4

# SR-2184 run B / the SR-2272 A/B's B board: 5.5 GHz on 1.0 mm FR4, 0.6 mm trace,
# 50 x 30 mm counterpoise, height 4 mm, tap at 0.3 of the arm.
B = {"f0_hz": 5.5e9, "eps_r": 4.4, "h_mm": 1.0, "trace_width_mm": 0.6,
     "gnd_width_mm": 50.0, "gnd_len_mm": 30.0, "height_mm": 4.0,
     "feed_frac": 0.3}


# --- the floor itself -------------------------------------------------------

def test_the_floor_is_the_layout_guard_plus_a_margin():
    assert tap_floor_offset_mm(0.6) == pytest.approx(0.6 + _MIN_TAP_GAP_MM + TAP_FLOOR_MARGIN_MM)
    # The A/B's refused point: arm 5.2398 mm, feed_frac 0.1466 (offset 0.768,
    # gap 0.168). The floor there is 0.155 — three times _TAP_FRAC_BOUNDS' 0.05.
    assert tap_floor_frac(5.2398, 0.6) == pytest.approx(0.81 / 5.2398)
    assert tap_floor_frac(5.2398, 0.6) > 0.1466
    # The arm the refused tap could still be built at.
    assert arm_floor_mm(0.1466, 0.6) == pytest.approx(0.81 / 0.1466)
    # A 20 mm arm at 2.4 GHz: the floor is 0.04, inside the 0.05 bound — which
    # is why the bound looked sufficient until a 5 mm arm.
    assert tap_floor_frac(20.0, 0.6) < 0.05


def test_folds_and_missing_geometry_have_no_straight_arm_floor():
    fold = {"n_limbs": 6, "amplitude_mm": 6.0}
    assert tap_floor_frac(5.0, 0.6, fold) == 0.0
    assert arm_floor_mm(0.2, 0.6, fold) == 0.0
    assert tap_floor_frac(None, 0.6) == 0.0 and tap_floor_frac(0.0, 0.6) == 0.0
    assert arm_floor_mm(None, 0.6) == 0.0 and arm_floor_mm(0.0, 0.6) == 0.0


def test_a_floored_tap_lands_exactly_above_the_guard():
    """The point of the margin: a tap AT the floor must build."""
    for arm in (5.0, 5.2398, 8.15):
        d = ifa_dimensions_mm(5.5e9, 4.4, 1.0, height_mm=4.0,
                              trace_width_mm=0.6, feed_frac=0.3)
        ff = tap_floor_frac(arm, 0.6)
        d = {**d, "arm_mm": arm, "feed_offset_mm": round(ff * arm, 4),
             "total_length_mm": arm + 4.0}
        lay = _ifa_layout(d, gnd_len_mm=30.0, gnd_width_mm=50.0,
                          feed_width_mm=FW, edge_gap_mm=1.0, meander=None)
        assert lay["x_feed_mm"] - lay["x_short_mm"] - 0.6 >= _MIN_TAP_GAP_MM


# --- the tap step ------------------------------------------------------------

def _step(nxt, r_ref=1000.0):
    return {"next_feed_frac": nxt, "r_ref_ohm": r_ref, "r_ceiling_ohm": 500.0,
            "saturated": False, "clamped": False, "step_capped": False,
            "r_predicted_ohm": 50.0, "detail": f"tap 0.2 -> {nxt}"}


def test_a_step_above_the_floor_passes_through_untouched():
    s = _step(0.2)
    assert apply_tap_floor(s, feed_frac=0.3, arm_mm=8.15, height_mm=4.0,
                           trace_width_mm=0.6, meander=None) is s


def test_a_step_below_the_floor_is_clamped_and_re_predicted():
    out = apply_tap_floor(_step(0.08), feed_frac=0.2, arm_mm=8.15,
                          height_mm=4.0, trace_width_mm=0.6, meander=None)
    floor = tap_floor_frac(8.15, 0.6)
    assert out["floor_clamped"] is True
    assert out["next_feed_frac"] == pytest.approx(floor, abs=1e-5)
    assert out["tap_floor_frac"] == pytest.approx(floor, abs=1e-5)
    # r_predicted re-evaluated at the clamped tap, so the in-flight law
    # grading judges the move taken (the SR-1094 pattern).
    want = 1000.0 * math.sin(0.5 * math.pi * floor * 8.15 / 12.15) ** 2
    assert out["r_predicted_ohm"] == pytest.approx(want, abs=0.02)
    assert "CLAMPED AT THE TAP FLOOR" in out["detail"]
    assert "NARROWER trace" in out["detail"]


def test_a_tap_already_on_the_floor_stops_with_the_reason():
    floor = tap_floor_frac(5.5, 0.6)
    out = apply_tap_floor(_step(0.05), feed_frac=floor, arm_mm=5.5,
                          height_mm=4.0, trace_width_mm=0.6, meander=None)
    assert out["next_feed_frac"] is None and out["floor_clamped"] is True
    assert "AT THE TAP FLOOR" in out["detail"]


def test_a_refused_step_and_a_fold_pass_through():
    s = _step(None)
    assert apply_tap_floor(s, feed_frac=0.2, arm_mm=5.0, height_mm=4.0,
                           trace_width_mm=0.6, meander=None) is s
    s = _step(0.02)
    assert apply_tap_floor(s, feed_frac=0.2, arm_mm=5.0, height_mm=4.0,
                           trace_width_mm=0.6,
                           meander={"n_limbs": 4, "amplitude_mm": 3.0}) is s


# --- the arm step ------------------------------------------------------------

def test_the_arm_step_clamps_at_the_tap_floor_and_says_why():
    # f_res well BELOW f0 at a short arm: the law asks for a shorter arm than
    # the tap at feed_frac 0.1466 can be built at.
    hist = [{"arm_mm": 6.0, "feed_frac": 0.1466, "f_res_hz": 4.6e9,
             "f_res_from": "s11_minimum", "resonance_in_window": True}]
    floor = arm_floor_mm(0.1466, 0.6)
    step = _arm_step(hist, f0_hz=5.5e9, height_mm=4.0, min_arm_mm=floor,
                     min_arm_why="below it the feed tap sits under 0.2 mm "
                                 "from the short (SR-2321)")
    assert step["clamped_short"] is True
    assert step["arm_mm"] == pytest.approx(floor)
    assert "SR-2321" in step["how"] and "limb-to-limb" not in step["how"]


def test_the_meander_clamp_keeps_its_own_reason():
    hist = [{"arm_mm": 60.0, "feed_frac": 0.25, "f_res_hz": 0.7e9,
             "f_res_from": "s11_minimum", "resonance_in_window": True}]
    step = _arm_step(hist, f0_hz=915e6, height_mm=6.0, min_arm_mm=70.0)
    assert step["clamped_short"] is True and "limb-to-limb" in step["how"]


# --- the replay --------------------------------------------------------------

def _b_board_fake(solved: list):
    """The SR-2184 B board's behaviour, in closed form: f_res on the quarter
    wave with the tap pulling it down as it nears the short (0.3 -> 0.209
    read 5302 -> 4928 MHz), R above the -10 dB window at every reachable
    (arm, tap) — the eval measured 85-120 Ohm — so the tap keeps walking in,
    and every solve laid out by the REAL ``_ifa_layout`` so the tap-to-short
    guard fires exactly where production's would."""
    def fake(*, f0_hz, arm_mm=None, feed_frac=0.3, meander=None,
             gnd_width_mm=50.0, gnd_len_mm=30.0, height_mm=4.0,
             trace_width_mm=0.6, **kw):
        d = ifa_dimensions_mm(f0_hz, 4.4, 1.0, height_mm=height_mm,
                              trace_width_mm=trace_width_mm,
                              feed_frac=feed_frac)
        if arm_mm is None:          # the first solve starts on the closed form
            arm_mm = d["arm_mm"]
        d = {**d, "arm_mm": arm_mm, "feed_offset_mm": round(feed_frac * arm_mm, 4),
             "total_length_mm": arm_mm + height_mm}
        lay = _ifa_layout(d, gnd_len_mm=gnd_len_mm, gnd_width_mm=gnd_width_mm,
                          feed_width_mm=FW, edge_gap_mm=1.0, meander=None)
        solved.append((round(arm_mm, 4), round(feed_frac, 4)))
        total = arm_mm + height_mm
        f_res = 6.68e10 / total * (1.0 - 0.8 * (0.3 - feed_frac))
        # R rises as the tap moves out AND as the arm shortens (the eval read
        # 85 -> 101 -> 117 Ohm over 8.76 -> 8.15 -> 6.89 mm), so no reachable
        # (arm, tap) meets the -10 dB bar: the search has to walk the tap in.
        r = 60.0 + 150.0 * feed_frac + 25.0 * max(0.0, 8.15 - arm_mm)
        x = 2.0 * 10.0 * r * (f0_hz - f_res) / f_res
        z = complex(r, x)
        g_f0 = abs((z - 50) / (z + 50))
        g_min = abs((r - 50) / (r + 50))
        return {"ok": True, "layout": lay,
                "dims": {**d, "height_mm": height_mm, "trace_width_mm": trace_width_mm},
                "resonance": {"f_res_hz": f_res,
                              "detuning_pct": (f_res - f0_hz) / f0_hz * 100.0,
                              "s11_at_f0_db": 20 * math.log10(max(g_f0, 1e-6)),
                              "s11_min_db": 20 * math.log10(max(g_min, 1e-6)),
                              "r_at_res_ohm": r, "bw_10db_hz": 0.0,
                              "f_res_from": "s11_minimum",
                              "resonance_in_window": True, "passive_ok": True}}
    return fake


def test_the_b_board_tune_stops_at_the_floor_and_keeps_its_best(monkeypatch):
    solved: list = []
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", _b_board_fake(solved))
    t = tune_ifa(max_iter=12, tol_pct=1.0, tune_tap=True, match_target_db=-10.0,
                 **B)
    # Before SR-2321 this walk ended in `_ifa_layout`'s ValueError, surfaced as
    # ok: False / "geometry refused … from the short" with no best.
    assert t["ok"] is True, t.get("error")
    assert t["best"] is not None and t["dims"] is not None
    assert "from the short" not in (t.get("error") or "")
    # Every solve the search asked for was buildable: the tap never came
    # within the guard of the short.
    for arm, ff in solved:
        assert ff * arm >= 0.6 + _MIN_TAP_GAP_MM - 1e-6, (arm, ff)
    # The tap walked toward the short (R > 50 at every tap) and met the floor,
    # and the record says so.
    assert any(s.get("floor_clamped") for s in t["tap_steps"]), t["tap_steps"]
    assert min(ff for _a, ff in solved) < 0.3
    # The search stopped FOR the floor, not on budget, and named the lever.
    assert "SR-2321" not in t["stop_reason"], t["stop_reason"]
    assert t["converged"] is False
    assert len(solved) < 12


def test_the_counterpoise_refusal_on_the_first_solve_is_still_an_error(monkeypatch):
    """SR-2194's contract is untouched: a first solve that cannot be laid out is
    ok: False — the floor only governs steps the search itself takes."""
    msg = "geometry refused: the 6-limb fold spans 64 mm (SR-2194)"

    def refuse(**kw):
        raise ValueError(msg)
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", refuse)
    t = tune_ifa(f0_hz=915e6, max_iter=4, height_mm=6.0, gnd_width_mm=60.0,
                 meander={"n_limbs": 6, "amplitude_mm": 6.0})
    assert t["ok"] is False and "geometry refused" in t["error"]
