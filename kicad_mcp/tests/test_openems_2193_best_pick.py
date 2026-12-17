"""SR-2193 — ``tune_ifa`` returned the iterate nearest f0 as ``best`` even when
another iterate in the same run met the match bar. ``emit_ifa_board`` writes
``best``, so the eval's LTE-low agent shipped a −1.58 dB board while a
−10.07 dB one sat four solves earlier in ``history``.

The histories below are the eval's own (scratchpad ``antenna_eval/results``,
2026-10-21): D run 2 (829 MHz meander, ``tol_pct=1``, ``match_target_db=-10``)
and A run 4 (2.44 GHz, ``tol_pct=0.3``). They are replayed solve-for-solve
through a stub ``simulate_ifa``, so the test grades the selection the real
search made on real numbers, not a selection on invented ones.
"""
from __future__ import annotations

import pytest

from kicad_mcp.openems import ifa_tune as _IFA
from kicad_mcp.openems.ifa_laws import _joint_cost
from kicad_mcp.openems.ifa_tune import _arm_loop, tune_ifa
from tests.util.ifa_edge import no_edge_limit
from tests.util.rebind import rebind_everywhere

# (arm_mm, feed_frac, detuning_pct, s11_at_f0_db, s11_min_db, r_at_res_ohm, bw_10db_hz)
D_RUN2 = [
    (117.521, 0.25000, +2.68, -1.36, -13.84, 4.580, 26.528e6),
    (119.408, 0.25000, -0.61, -1.58, -49.59, 4.304, 89.532e6),
    (119.408, 0.26225, +35.60, -1.41, -15.86, 37.641, 92.848e6),
    (145.189, 0.26225, -12.00, -3.92, -6.71, 126.135, 0.0),
    (136.733, 0.26225, -2.00, -10.07, -10.56, 92.014, 29.844e6),
    (119.408, 0.26862, -1.86, -1.44, -18.03, 3.693, 46.424e6),
]
A_RUN4 = [
    (18.945, 0.25000, -1.20, -9.74, -9.82, 37.552, 0.0),
    (18.658, 0.25000, +2.00, -9.97, -10.21, 43.375, 78.136e6),
    (18.836, 0.25000, +0.80, -10.70, -10.80, 41.509, 136.738e6),
    (18.836, 0.27533, +4.00, -10.02, -11.66, 48.517, 214.874e6),
    (19.789, 0.27533, +1.60, -9.45, -9.63, 45.512, 0.0),
    (20.459, 0.27533, +0.00, -7.91, -7.91, 42.467, 0.0),
    (20.459, 0.29989, +1.20, -8.08, -8.15, 45.625, 0.0),
    (20.765, 0.29989, +2.00, -8.39, -8.60, 48.006, 0.0),
]


def _run(row, f0_hz, height_mm):
    arm, _ff, det, s11, s11min, r, bw = row
    return {
        "ok": True,
        "dims": {"arm_mm": arm, "height_mm": height_mm},
        "resonance": {
            "f_res_hz": f0_hz * (1.0 + det / 100.0), "f_res_from": "s11_minimum",
            "detuning_pct": det, "s11_at_f0_db": s11, "s11_min_db": s11min,
            "r_at_res_ohm": r, "bw_10db_hz": bw,
        },
    }


def _replay(monkeypatch, rows, *, f0_hz, height_mm):
    """A ``simulate_ifa`` that hands back the recorded solves in order,
    whatever geometry is requested: the search's own steps decide how many
    it asks for, which is the part under test."""
    served = []

    def fake(*, f0_hz=f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        i = len(served)
        if i >= len(rows):
            pytest.fail(f"the search asked for solve {i}, the run had {len(rows)}")
        served.append({"arm_mm": arm_mm, "feed_frac": feed_frac})
        return _run(rows[i], f0_hz, height_mm)

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    return served


def _argmin(rows, tol, bar):
    runs = [_run(r, 1e9, 5.0) for r in rows]
    return min(range(len(runs)), key=lambda i: _joint_cost(runs[i], tol, bar))


def test_the_ranking_picks_the_matched_iterate_on_both_eval_histories():
    """Pure: on the recorded numbers the bar beats the detuning."""
    assert _argmin(D_RUN2, 1.0, -10.0) == 4      # −10.07 dB, 2 % off
    assert _argmin(A_RUN4, 0.3, -10.0) == 2      # −10.70 dB, 0.8 % off
    # Deepest-first among those that clear the bar only when none is on
    # frequency; A's iter 3 is deeper at the minimum but shallower AT f0.
    assert _argmin(A_RUN4, 5.0, -10.0) == 2
    # When nothing clears the bar, the deepest at f0 — not the one on f0.
    assert _argmin(A_RUN4, 0.3, -12.0) == 2
    assert _argmin(D_RUN2, 1.0, -20.0) == 4


def test_d_run_2_replayed_returns_the_minus_10_db_board(monkeypatch):
    """The eval's LTE-low run, solve for solve: ``best`` must be iterate 4."""
    served = _replay(monkeypatch, D_RUN2, f0_hz=829e6, height_mm=6.0)
    t = tune_ifa(f0_hz=829e6, max_iter=6, tol_pct=1.0, tune_tap=True,
                 match_target_db=-10.0, height_mm=6.0, arm_mm=117.521,
                 trace_width_mm=1.0, gnd_len_mm=100.0, gnd_width_mm=50.0)
    assert t["ok"], t.get("error")
    # The replay reaches iterate 4 (the straight-arm stand-in for the fold
    # stops a pass early on the tap law); the matched solve is visited.
    assert len(served) >= 5, [h["detuning_pct"] for h in t["history"]]
    assert t["best"]["iter"] == 4
    assert t["best"]["resonance"]["s11_at_f0_db"] == -10.07
    assert t["dims"]["arm_mm"] == 136.733
    pick = t["best_pick"]
    assert pick["objective"] == "match_at_f0" and pick["bar_met"] is True
    assert pick["on_frequency"] is False and pick["iter"] == 4
    assert "clears the -10 dB bar" in pick["reason"]
    # Not converged: nothing was on frequency AND matched.
    assert t["converged"] is False


def test_a_run_4_replayed_returns_the_minus_10p7_db_board(monkeypatch):
    """The BLE run at tol 0.3 %: iterate 5 sits on f0 at −7.91 dB and used to
    win; iterate 2 clears the bar 0.8 % off and is the antenna."""
    served = _replay(monkeypatch, A_RUN4, f0_hz=2.44175e9, height_mm=5.0)
    t = tune_ifa(f0_hz=2.44175e9, max_iter=8, tol_pct=0.3, tune_tap=True,
                 match_target_db=-10.0, height_mm=5.0, arm_mm=18.945,
                 trace_width_mm=1.5, gnd_len_mm=20.0, gnd_width_mm=35.0)
    assert t["ok"], t.get("error")
    assert len(served) >= 3, [h["detuning_pct"] for h in t["history"]]
    assert t["best"]["iter"] == 2
    assert t["best"]["resonance"]["s11_at_f0_db"] == -10.70
    assert t["best_pick"]["bar_met"] is True


def test_the_search_still_steps_from_the_solve_nearest_f0(monkeypatch):
    """What moved is the deliverable, not the search: a pass hands back the
    on-frequency solve as its state (the tap law is fitted at resonance) and
    the matched solve as its best."""
    rows = [D_RUN2[4], D_RUN2[1]]          # −10.07 dB 2 % off, then on f0 at −1.58
    _replay(monkeypatch, rows, f0_hz=829e6, height_mm=6.0)
    inner = _arm_loop(f0_hz=829e6, max_iter=3, tol_pct=1.0, sim_dir=None,
                      tag="", arm=136.733, height=6.0, feed_frac=0.25,
                      iter0=0, kw={}, match_target_db=-10.0)
    assert inner["ok"] and inner["converged"]
    assert inner["nearest"]["iter"] == 1
    assert inner["best"]["iter"] == 0
    assert inner["arm_mm"] == 119.408   # the state, not the deliverable


def test_arm_only_mode_keeps_the_nearest_to_f0_rule(monkeypatch):
    """No bar is stated in arm-only mode, so the objective is the resonance
    and ``best`` is the solve nearest f0, as before SR-2193."""
    rows = [D_RUN2[3], D_RUN2[4], D_RUN2[1]]   # −12 %, −2 % at −10.07 dB, −0.61 %
    _replay(monkeypatch, rows, f0_hz=829e6, height_mm=6.0)
    t = tune_ifa(f0_hz=829e6, max_iter=3, tol_pct=0.5, tune_tap=False,
                 height_mm=6.0, arm_mm=145.189)
    assert t["ok"], t.get("error")
    assert t["best"]["iter"] == 2
    assert t["best_pick"]["objective"] == "resonance"
    assert t["best_pick"]["bar_met"] is None
