"""#116 — the longest arm a fold fits (``arm_max_fit_mm``), known before the
first solve.

Round 9 brief D (LTE low, 829 MHz, 50 mm counterpoise edge) found the edge
by walking the arm into ``_ifa_layout``'s SR-2194 refusal. Every number below
is that run's: calls 1 and 5 of ``20261127_053426Z`` (6 limbs × 6 mm on a
1 mm trace; 14 limbs × 6.5 mm on a 0.6 mm trace), with their measured start
solves. No solver: stand-ins lay the real copper out, so a refusal still
comes from the layout.
"""
from __future__ import annotations

import pytest
from silkroute.em.openems.ifa_fit import (
    FIT_REFUSE_MARGIN_PCT,
    arm_max_fit_mm,
    fit_the_step,
)

import kicad_mcp.openems.ifa_tune as _IFA
from kicad_mcp.openems.ifa_geometry import (
    _feed_width_mm,
    _ifa_layout,
    ifa_dimensions_mm,
    meander_arm_mm,
)
from kicad_mcp.openems.ifa_tune import _arm_loop, tune_ifa
from tests.util.rebind import rebind_everywhere

F0 = 829e6                 # round 9 D's centre
D = {"gnd_width_mm": 50.0, "gnd_len_mm": 80.0, "eps_r": 4.4, "h_mm": 1.6}
CALL1 = {**D, "trace_width_mm": 1.0, "height_mm": 10.0,
         "meander": {"n_limbs": 6, "amplitude_mm": 6.0}}
CALL5 = {**D, "trace_width_mm": 0.6, "height_mm": 12.0,
         "meander": {"n_limbs": 14, "amplitude_mm": 6.5}}


def _layout(arm_mm: float, kw: dict) -> dict:
    """``simulate_ifa``'s own layout step, for ``arm_mm`` on ``kw``'s board."""
    w, m = kw["trace_width_mm"], kw.get("meander")
    d = ifa_dimensions_mm(F0, kw["eps_r"], kw["h_mm"],
                          height_mm=kw["height_mm"], trace_width_mm=w)
    d = {**d, "arm_mm": arm_mm, "feed_offset_mm": 0.25 * arm_mm}
    fold = (meander_arm_mm(arm_mm, w, n_limbs=m["n_limbs"],
                           amplitude_mm=m["amplitude_mm"]) if m else None)
    return _ifa_layout(d, gnd_len_mm=kw["gnd_len_mm"],
                       gnd_width_mm=kw["gnd_width_mm"],
                       feed_width_mm=_feed_width_mm(50.0, kw["h_mm"], 4.4),
                       edge_gap_mm=1.0, meander=fold)


@pytest.mark.parametrize(("kw", "expect"), [
    (CALL1, 83.0),                      # refused at 102.12, "19.12 mm short"
    (CALL5, 138.4),                     # refused at 146.14, "7.74 mm short"
    ({**D, "trace_width_mm": 1.0, "height_mm": 10.0}, 47.0),   # straight
])
def test_the_limit_is_the_layout_refusal_inverted(kw, expect):
    """The arm AT the limit builds on the declared edge; 10 µm past it is
    refused by the layout itself. The two refused arms of round 9 D sit
    exactly their recorded shortfall past it (102.12 − 19.12 = 83.00)."""
    fit = arm_max_fit_mm(kw)
    assert fit == pytest.approx(expect, abs=1e-4)
    _layout(fit, kw)
    with pytest.raises(ValueError, match="counterpoise edge"):
        _layout(fit + 0.01, kw)


def _law_antenna(monkeypatch, *, f_start: float, kw: dict, m: float = 1.0,
                 tap_gain: float = 0.0):
    """A stand-in on the quarter-wave law ``f ∝ (L_eff + H)^-m``, anchored
    so the FIRST solve reads ``f_start`` (the recorded start). ``tap_gain``
    raises f by that fraction per unit of ``feed_frac`` above 0.25 — call 5's
    tap step 0.25 → 0.297 moved 815 → 935 MHz, i.e. ~3.1. Lays the copper
    out first, as the real one does."""
    hidden = 0.552 * kw["meander"]["n_limbs"] * kw["meander"]["amplitude_mm"]
    solved: list[float] = []
    anchor: dict = {}

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, height_mm=10.0, **k):
        _layout(arm_mm, {**kw, "height_mm": height_mm})
        solved.append(arm_mm)
        total = arm_mm - hidden + height_mm
        anchor.setdefault("t", total)
        f = f_start * (anchor["t"] / total) ** m * (1 + tap_gain * (feed_frac - 0.25))
        return {"ok": True, "layout": {"feed_arc_mm": feed_frac * arm_mm},
                "dims": {"arm_mm": arm_mm, "height_mm": height_mm},
                "resonance": {"f_res_hz": f,
                              "detuning_pct": round(100 * (f / f0_hz - 1), 3),
                              "s11_at_f0_db": -3.0, "s11_min_db": -12.0,
                              "r_at_res_ohm": 30.0, "bw_10db_hz": 0.0,
                              "f_res_from": "s11_minimum",
                              "resonance_in_window": True}}

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    return solved


def _tune(kw: dict, **extra) -> dict:
    return tune_ifa(f0_hz=F0, max_iter=6, tol_pct=0.5, **kw, **extra)


def test_a_fold_that_cannot_reach_the_bracket_is_refused_with_zero_solves(
        monkeypatch):
    """A straight arm at 829 MHz on the 50 mm edge holds 47.00 mm; at a 6 mm
    height the bracket's shortest arm is 49.02 mm (λ0/4 / √2.7 − H). Nothing
    that fits can resonate, so nothing is solved."""
    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa",
                      lambda **k: pytest.fail("no solve should run"))
    t = _tune({**D, "trace_width_mm": 1.0, "height_mm": 6.0})
    assert t["ok"] is False and t["history"] == [] and t["solves"] == 0
    assert t["arm_max_fit_mm"] == pytest.approx(47.0)
    assert "nothing was solved" in t["error"]
    assert "arm_max_fit_mm=47.00" in t["error"] and "49.02 mm" in t["error"]


def test_call_1_is_refused_after_its_one_solve_with_what_would_fit(monkeypatch):
    """Call 1: start 80.40 mm (fits; limit 83.00) read 1084 MHz. The law puts
    the limit ~25 % above f0, past ``FIT_REFUSE_MARGIN_PCT``, so the tune is
    refused after that one solve — and now says which fold would fit."""
    solved = _law_antenna(monkeypatch, f_start=1084.3e6, kw=CALL1)
    t = _tune(CALL1, tune_tap=False)
    assert t["ok"] is False
    assert len(solved) == 1 and solved[0] == pytest.approx(80.40, abs=0.05)
    assert t["arm_max_fit_mm"] == pytest.approx(83.0)
    err = t["error"]
    assert "geometry refused" not in err and "arm_max_fit_mm=83.00" in err
    pct = float(err.split("the limit ")[1].split(" %")[0])
    assert pct > FIT_REFUSE_MARGIN_PCT
    # What would fit, on the η model: n·A ≥ (82.2 − 47.0) / 0.448 ≈ 79 mm.
    assert "amplitude ≥ 7" in err and "14 limbs at 6 mm" in err
    # antenna_depth_max_mm is not declared here, so no depth-capped option.
    assert "antenna_depth_max_mm" not in err


def test_the_depth_cap_names_the_amplitude_the_region_allows(monkeypatch):
    """With D's declared 20 mm region, the deepest fold is 20 − 10 − 0.5 − 1
    = 8.5 mm, and the advice names the limb count at that amplitude."""
    _law_antenna(monkeypatch, f_start=1084.3e6, kw=CALL1)
    t = _tune({**CALL1, "antenna_depth_max_mm": 20.0}, tune_tap=False)
    assert t["ok"] is False
    assert "at the 8.50 mm amplitude the antenna_depth_max_mm=20" in t["error"]


def test_a_step_just_past_the_limit_solves_the_limit_once_then_refuses(
        monkeypatch):
    """Inside the margin the law is not trusted to refuse: the limit itself
    is solved once (the truth test), and only a step past it AFTER that solve
    refuses. Call 5's fold, 10 mm short of the limit, on a law that puts the
    limit itself 4 % above f0 (L_eff + H: 90.17 mm at the start, 100.17 at
    the limit)."""
    fit = arm_max_fit_mm(CALL5)
    solved = _law_antenna(monkeypatch, f_start=F0 * 1.04 * 100.17 / 90.17,
                          kw=CALL5, m=1.0)
    t = _tune(CALL5, tune_tap=False, arm_mm=fit - 10.0)
    assert t["ok"] is False
    assert solved[-1] == pytest.approx(fit) and max(solved) <= fit
    assert "already measured above f0" in t["error"]


def test_a_later_pass_stops_at_the_limit_and_keeps_its_best():
    """Call 5's loss, on ``_arm_loop`` directly: a TAP pass whose step asks
    past the limit is clamped to it and then STOPS — ``ok`` True, the pass's
    solves kept — where the layout used to refuse the whole tune and discard
    the start pass's solve 1.7 % from f0."""
    fit = arm_max_fit_mm(CALL5)
    calls: list[float] = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, **k):
        _layout(arm_mm, CALL5)
        calls.append(arm_mm)
        f = 935e6 * (95.66 / (arm_mm - 50.23 + 12.0))   # reads high everywhere
        return {"ok": True, "layout": {"feed_arc_mm": 0.297 * arm_mm},
                "dims": {"arm_mm": arm_mm, "height_mm": 12.0},
                "resonance": {"f_res_hz": f,
                              "detuning_pct": round(100 * (f / f0_hz - 1), 3),
                              "s11_at_f0_db": -3.0, "s11_min_db": -12.0,
                              "r_at_res_ohm": 30.0, "bw_10db_hz": 0.0,
                              "f_res_from": "s11_minimum",
                              "resonance_in_window": True}}

    mp = pytest.MonkeyPatch()
    try:
        rebind_everywhere(mp, _IFA, "simulate_ifa", fake)
        kw = {k: v for k, v in CALL5.items() if k != "height_mm"}
        inner = _arm_loop(f0_hz=F0, max_iter=4, tol_pct=0.5, sim_dir=None,
                          tag="_t1", arm=133.8923, height=12.0,
                          feed_frac=0.297, iter0=3, kw=kw, knob0="tap")
    finally:
        mp.undo()
    assert inner["ok"] is True and inner["best"] is not None
    assert calls == [pytest.approx(133.8923), pytest.approx(fit)]
    assert "arm_max_fit_mm=138.40" in inner["stop_reason"]
    assert inner["arm_steps"][0].get("clamped_long") is True


def test_the_step_is_clamped_in_place_with_the_prediction_at_the_limit():
    """``fit_the_step`` on call 5's last row (935 MHz at 133.89 mm, the arm
    law asking 146.14 mm): the law at the limit is ~7.7 % high — inside the
    margin even in the start pass — so the step is clamped, not refused."""
    hist = [{"arm_mm": 133.8923, "f_res_hz": 935.112e6,
             "resonance_in_window": True}]
    step = {"arm_mm": 146.1368, "how": "quarter-wave law", "m": 1.0}
    assert fit_the_step(step, hist, f0_hz=F0, height=12.0, kw=CALL5,
                        start_pass=True) is None
    assert step["arm_mm"] == pytest.approx(138.4)
    assert step["clamped_long"] is True and "asked 146.14" in step["how"]
    assert step["f_predicted_hz"] == pytest.approx(
        935.112e6 * 95.66 / 100.17, rel=2e-3)


def test_an_arm_that_fits_is_not_touched():
    step = {"arm_mm": 120.0, "how": "x", "m": 1.0}
    assert fit_the_step(dict(step), [], f0_hz=F0, height=12.0, kw=CALL5,
                        start_pass=True) is None


def test_the_result_carries_the_limit(monkeypatch):
    """A tune that converges inside the edge still reports the limit."""
    _law_antenna(monkeypatch, f_start=F0 * 1.02, kw=CALL5)
    t = _tune(CALL5, tune_tap=False, arm_mm=120.0)
    assert t["ok"] is True and t["converged"] is True
    assert t["arm_max_fit_mm"] == pytest.approx(138.4)
    assert "start_clamped_to_fit_from_mm" not in t
