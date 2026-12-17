"""Issue SR-2198 — ``tune_ifa`` bisected solves that could not differ. Two
quantizations it did not know about: ``f_res`` is read off the sweep grid
(0.40 % of f0 at the defaults, coarser than the 0.3 % it was tuning to), and
an arm step of 17 µm on a 1.5 mm cell does not change the meshed copper. A
run 5 of the eval read 2471.051 MHz three times at 18.911 / 18.928 /
18.937 mm and spent its budget on it.

The history below is that run's. It is replayed solve-for-solve through a
stub ``simulate_ifa``; no solver.
"""
from __future__ import annotations

import inspect

import pytest

import kicad_mcp.openems.ifa_tune as _IFA
from kicad_mcp.openems.ifa_sim import simulate_ifa
from kicad_mcp.openems.ifa_tune import _N_BAND_CAP, _SWEEP_DEFAULTS, _sweep_grid, tune_ifa
from tests.test_openems_ifa import _fake_antenna
from tests.util.ifa_edge import no_edge_limit
from tests.util.rebind import rebind_everywhere

F0 = 2.44175e9
# (arm_mm, f_res_hz, detuning_pct, s11_at_f0_db) — A run 5, tol 0.3 %, 1.5 mm trace
A_RUN5 = [
    (18.9452, 2412.449e6, -1.20, -9.74),
    (18.6579, 2490.585e6, +2.00, -9.97),
    (18.8360, 2461.284e6, +0.80, -10.70),
    (18.9110, 2471.051e6, +1.20, -9.63),
    (18.9281, 2471.051e6, +1.20, -9.60),   # the first repeat
    (18.9367, 2471.051e6, +1.20, -9.59),   # never solved any more
]


def test_the_sweep_defaults_are_simulate_ifa_s():
    prm = inspect.signature(simulate_ifa).parameters
    assert dict(_SWEEP_DEFAULTS) == {"band_span": prm["band_span"].default,
                                     "n_band": prm["n_band"].default}


def test_the_grid_is_placed_at_or_below_half_the_tolerance():
    g = _sweep_grid(0.3, 0.4, 201)
    assert g["n_band_requested"] == 201 and g["raised"] is True
    assert g["n_band"] == 535
    assert g["sweep_grid_pct"] <= 0.15 and g["resolves_tol"] is True
    # The defaults already resolve a 1 % tolerance: nothing is raised.
    g1 = _sweep_grid(1.0, 0.4, 201)
    assert g1["n_band"] == 201 and g1["raised"] is False
    assert g1["sweep_grid_pct"] == pytest.approx(0.4)
    # A caller's finer request is kept.
    assert _sweep_grid(1.0, 0.4, 801)["n_band"] == 801
    # The cap binds, and says so, rather than asking for a million points.
    gc = _sweep_grid(0.001, 0.4, 201)
    assert gc["n_band"] == _N_BAND_CAP and gc["capped"] is True
    assert gc["resolves_tol"] is False


def _replay(monkeypatch, rows):
    calls = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        i = len(calls)
        if i >= len(rows):
            pytest.fail(f"solve {i} requested; the run had {len(rows)}")
        calls.append({"arm_mm": arm_mm, **kw})
        arm, f_res, det, s11 = rows[i]
        return {"ok": True,
                "dims": {"arm_mm": arm, "height_mm": 5.0},
                "setup": {"res_fine_mm": 1.5, "res_bg_mm": 4.09},
                "resonance": {"f_res_hz": f_res, "detuning_pct": det,
                              "s11_at_f0_db": s11, "s11_min_db": s11,
                              "r_at_res_ohm": 42.0, "bw_10db_hz": 0.0,
                              "f_res_from": "s11_minimum"}}

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    return calls


def test_a_run_5_stops_at_the_first_repeated_solve_and_says_why(monkeypatch):
    calls = _replay(monkeypatch, A_RUN5)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=0.3, height_mm=5.0,
                 trace_width_mm=1.5, arm_mm=18.9452)
    assert t["ok"], t.get("error")
    # Five solves, not six: 18.928 mm read 18.911 mm's f_res and the loop
    # stopped instead of bisecting 18.937 mm into the same number.
    assert t["solves"] == 5 and len(calls) == 5
    assert t["converged"] is False
    assert t["stop_reason"].startswith("mesh-limited:")
    assert "18.9110 and 18.9281 mm" in t["stop_reason"]
    assert "2471.051 MHz" in t["stop_reason"] and "1.5 mm cell" in t["stop_reason"]
    assert "tol_pct=0.3" in t["stop_reason"]
    # `best` is the solve nearest f0, 0.8 % off at −10.7 dB — the usable one.
    assert t["best"]["dims"]["arm_mm"] == 18.836
    r = t["resolution"]
    assert r["mesh_limited"] is True and r["res_fine_mm"] == 1.5
    assert r["n_band"] == 535 and r["raised"] is True and r["tol_pct"] == 0.3


def test_the_raised_grid_reaches_every_solve(monkeypatch):
    calls = _replay(monkeypatch, A_RUN5)
    tune_ifa(f0_hz=F0, max_iter=6, tol_pct=0.3, height_mm=5.0,
             trace_width_mm=1.5, arm_mm=18.9452)
    assert all(c["n_band"] == 535 for c in calls)


def test_a_tune_that_resolves_is_untouched(monkeypatch):
    """The synthetic antenna converges as before; the grid is reported, not
    raised, and nothing is mesh-limited."""
    calls = _fake_antenna(monkeypatch, r_ref_ohm=120.0, c_mm_hz=5.85e10,
                          tap_pull=6.0)
    t = tune_ifa(f0_hz=868e6, max_iter=6, tol_pct=1.0, height_mm=5.0)
    assert t["ok"] and t["converged"]
    assert t["stop_reason"] == "on frequency"
    assert t["resolution"]["mesh_limited"] is False
    assert t["resolution"]["n_band"] == 201 and t["resolution"]["raised"] is False
    assert len(calls) == t["solves"]


def test_two_arms_one_bin_apart_are_not_a_plateau(monkeypatch):
    """Only the SAME f_res (within half a bin) stops the tune; a neighbour
    bin is progress and the search continues."""
    rows = [(18.9452, 2412.449e6, -1.20, -9.74),
            (18.8360, 2461.284e6, +0.80, -10.70),
            (18.9110, 2461.284e6 + 0.9 * (0.8 * F0 / 534), +0.84, -10.5),
            (18.9000, F0, 0.0, -11.0)]
    calls = _replay(monkeypatch, rows)
    t = tune_ifa(f0_hz=F0, max_iter=4, tol_pct=0.3, height_mm=5.0,
                 trace_width_mm=1.5, arm_mm=18.9452)
    assert t["converged"] is True and len(calls) == 4
    assert t["resolution"]["mesh_limited"] is False


def test_the_two_d_search_reports_a_plateau_in_one_of_its_passes(monkeypatch):
    """With ``tune_tap=True`` the plateau is detected inside a tap pass and
    surfaces on the result through the history row that repeated."""
    rows = [(18.9452, 2412.449e6, -1.20, -9.74),
            (18.8360, 2461.284e6, +0.80, -10.70),
            (18.9110, 2471.051e6, +1.20, -9.63),
            (18.9281, 2471.051e6, +1.20, -9.60)]
    calls = _replay(monkeypatch, rows)
    t = tune_ifa(f0_hz=F0, max_iter=4, tol_pct=0.3, tune_tap=True,
                 arm_iter_per_tap=4, height_mm=5.0, trace_width_mm=1.5,
                 arm_mm=18.9452)
    assert t["ok"], t.get("error")
    assert len(calls) == 4
    assert t["mesh_limited"] is True and t["resolution"]["mesh_limited"] is True
    assert [h.get("mesh_limited") for h in t["history"]] == [None, None, None, True]
