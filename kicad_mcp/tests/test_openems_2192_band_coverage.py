"""Issue SR-2192 — the IFA synthesizer had no band-coverage objective.

Three things the 2026-10-21 eval could not do through the tools, each pinned
here on the eval's own recorded numbers (``tests/fixtures/openems_2192``):

1. **Read coverage.** The −6 dB / −10 dB edges were computed by hand from
   ``port_ut_1`` / ``port_it_1``; ``band_coverage`` must reproduce them, and
   the tuner, the gate and the MCP tool must carry the block.
2. **Rank on it.** With ``band_hz`` set, ``_joint_cost`` ranks coverage ahead
   of resonance-at-f0, and the tap loop keeps stepping while R is off 50 Ω
   even when the dB bar is met — case E stopped at −10.21 dB with R = 94.6 Ω
   and 902–906 MHz uncovered; replayed solve-for-solve, the search must ask
   for a third solve with the tap moved toward the short.
3. **What moves X.** The pure-arithmetic lever (a series element at the port)
   is here; the geometric knobs are measured by
   ``scripts/openems_2192_x_sweep.py``.

No solver runs.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import numpy as np
import pytest
from silkroute.server.tool_descriptions import as_sent

import kicad_mcp.openems.ifa as ifa_facade
import kicad_mcp.openems.server as srv
from kicad_mcp.openems import ifa_tune as _IFA
from kicad_mcp.openems.antenna_gate import antenna_verdict
from kicad_mcp.openems.farfield import _port_resonance
from kicad_mcp.openems.ifa_coverage import (
    band_coverage,
    coverage_rank,
    describe_coverage,
    series_element_for_x,
    with_series_element,
)
from kicad_mcp.openems.ifa_laws import _joint_cost
from kicad_mcp.openems.ifa_sim import simulate_ifa
from kicad_mcp.openems.ifa_tune import R_TOL_OHM_DEFAULT, _match_objective, tune_ifa
from tests.util.ifa_edge import no_edge_limit
from tests.util.rebind import rebind_everywhere

FIX = Path(__file__).resolve().parent / "fixtures" / "openems_2192"
LORA = (902e6, 928e6)
LTE_MID = (1.71e9, 2.17e9)
BLE = (2.4e9, 2.4835e9)


def _sweep(name: str) -> dict:
    return json.loads((FIX / f"{name}_sweep.json").read_text())


# --- 1. coverage as a result ------------------------------------------------

def test_e_lora_915_coverage_reproduces_the_hand_computed_gap():
    """The eval: |S11| at 902 MHz = −9.83 dB, −10 dB band 906.1–929.6 MHz,
    so 902–906 MHz of 902–928 is uncovered."""
    sw = _sweep("E_lora_915_iter1")
    cov = band_coverage(sw["f_hz"], sw["s11_db"], bar_db=-10.0, band_hz=LORA,
                        f0_hz=915e6)
    assert cov["declared"] is True and cov["covered"] is False
    (gap,) = cov["uncovered_spans_hz"]
    assert gap[0] == 902e6
    assert gap[1] == pytest.approx(906.1e6, abs=0.3e6)
    assert cov["covered_frac"] == pytest.approx(0.842, abs=0.01)
    assert cov["worst_db"] == -9.83 and cov["worst_f_hz"] == 902e6
    # The edges at the bar around f0 are the hand-computed −10 dB band,
    # 906.1–929.6 MHz: past the brief's 928 MHz (#287). Coverage stops at it.
    lo, hi = cov["edges_at_bar_hz"]
    assert lo == pytest.approx(906.1e6, abs=0.3e6)
    assert hi == pytest.approx(929.6e6, abs=0.3e6)
    assert cov["covered_spans_hz"][0][1] == 928e6
    assert cov["bandwidth_clipped_by_sweep"] is False
    assert cov["bandwidth_at_bar_hz"] == pytest.approx(hi - lo)
    assert "uncovered 902.0-905.9 MHz" in describe_coverage(cov)


def test_c_lte_mid_coverage_at_minus_6_db_reproduces_the_hand_edges():
    """The eval: −6 dB band 1.8048–2.0885 GHz, 284 of the 460 MHz brief."""
    sw = _sweep("C_lte_mid_iter2")
    cov = band_coverage(sw["f_hz"], sw["s11_db"], bar_db=-6.0, band_hz=LTE_MID)
    (span,) = cov["covered_spans_hz"]
    assert span[0] == pytest.approx(1.8048e9, abs=2e6)
    assert span[1] == pytest.approx(2.0885e9, abs=2e6)
    assert cov["covered_frac"] == pytest.approx(284 / 460, abs=0.01)
    assert [g[0] for g in cov["uncovered_spans_hz"]] == [1.71e9, pytest.approx(2.0885e9, abs=2e6)]
    assert cov["worst_db"] == -3.61 and cov["worst_f_hz"] == 1.71e9


def test_no_band_declared_still_reports_the_edges_at_the_bar():
    sw = _sweep("E_lora_915_iter1")
    cov = band_coverage(sw["f_hz"], sw["s11_db"], bar_db=-10.0, f0_hz=915e6)
    assert cov["declared"] is False and cov["band_hz"] is None
    assert cov["covered_frac"] is None and cov["worst_db"] is None
    lo, hi = cov["edges_at_bar_hz"]
    assert lo == pytest.approx(906.1e6, abs=0.3e6)
    assert hi == pytest.approx(929.6e6, abs=0.3e6)
    assert describe_coverage(cov) == "no band declared"


def test_a_band_the_sweep_does_not_reach_is_said_not_graded():
    sw = _sweep("E_lora_915_iter1")
    cov = band_coverage(sw["f_hz"], sw["s11_db"], bar_db=-10.0, band_hz=(2e9, 3e9))
    assert cov["n_points_in_band"] == 0 and cov["covered"] is None
    assert cov["uncovered_spans_hz"] == [[2e9, 3e9]] and "no point" in cov["note"]
    assert cov["band_clipped_by_sweep"] is True


def test_edges_are_interpolated_between_grid_points_not_snapped():
    f = [1e9, 2e9, 3e9, 4e9, 5e9]
    s = [0.0, -20.0, -20.0, 0.0, 0.0]
    cov = band_coverage(f, s, bar_db=-10.0, band_hz=(1e9, 5e9))
    assert cov["covered_spans_hz"] == [[1.5e9, 3.5e9]]
    assert cov["uncovered_spans_hz"] == [[1e9, 1.5e9], [3.5e9, 5e9]]
    assert cov["covered_frac"] == 0.5
    # A span is clipped to the band, and a fully covered band says so.
    full = band_coverage(f, s, bar_db=-10.0, band_hz=(1.6e9, 3.4e9))
    assert full["covered"] is True and full["covered_frac"] == 1.0
    assert full["uncovered_spans_hz"] == []


def test_a_covered_band_reports_the_antennas_width_not_the_bands():
    """#287: every passing antenna reported exactly the band it was asked
    for, so its margin against detuning read as zero."""
    f = [1e9, 2e9, 3e9, 4e9, 5e9]
    s = [0.0, -20.0, -20.0, 0.0, 0.0]
    cov = band_coverage(f, s, bar_db=-10.0, band_hz=(1.8e9, 3.2e9))
    assert cov["covered"] is True and cov["covered_spans_hz"] == [[1.8e9, 3.2e9]]
    assert cov["edges_at_bar_hz"] == [1.5e9, 3.5e9]
    assert cov["bandwidth_at_bar_hz"] == 2e9
    assert cov["bandwidth_clipped_by_sweep"] is False
    # f0 still picks the span when the band holds two.
    two = band_coverage([1, 2, 3, 4, 5, 6, 7], [0, -20, 0, 0, -30, 0, 0], bar_db=-10.0,
                        band_hz=(1.8, 5.2), f0_hz=2.0)
    assert two["edges_at_bar_hz"] == [1.5, 2.5]


@pytest.mark.parametrize(("s", "edges"), [
    ([-20.0, -20.0, 0.0, 0.0], [1e9, 2.5e9]),
    ([0.0, 0.0, -20.0, -20.0], [2.5e9, 4e9]),
])
def test_a_width_that_runs_into_the_sweeps_end_is_flagged(s, edges):
    band = (1.5e9, 2e9) if edges[0] == 1e9 else (3e9, 3.5e9)
    cov = band_coverage([1e9, 2e9, 3e9, 4e9], s, bar_db=-10.0, band_hz=band)
    assert cov["edges_at_bar_hz"] == edges
    assert cov["bandwidth_clipped_by_sweep"] is True
    assert cov["band_clipped_by_sweep"] is False       # the band itself was swept


# --- 2. coverage as the objective -------------------------------------------

def _run(det, s11_f0, *, r=50.0, cov=None, iter_=0):
    res = {"f_res_hz": 915e6 * (1 + det / 100), "detuning_pct": det,
           "s11_at_f0_db": s11_f0, "s11_min_db": s11_f0, "r_at_res_ohm": r,
           "bw_10db_hz": 0.0, "f_res_from": "s11_minimum"}
    if cov is not None:
        res["coverage"] = cov
    return {"ok": True, "iter": iter_, "dims": {"arm_mm": 100.0, "height_mm": 6.0},
            "resonance": res}


def test_the_joint_cost_ranks_coverage_ahead_of_resonance_at_f0():
    e_cov = {"declared": True, "covered": False, "covered_frac": 0.842,
             "worst_db": -9.83, "band_hz": list(LORA), "bar_db": -10.0,
             "uncovered_spans_hz": [[902e6, 906.1e6]], "worst_f_hz": 902e6}
    full = {**e_cov, "covered": True, "covered_frac": 1.0, "worst_db": -10.4,
            "uncovered_spans_hz": []}
    on_f0 = _run(0.4, -10.21, r=94.6, cov=e_cov)       # the eval's E best
    off_f0 = _run(2.0, -10.5, r=60.0, cov=full)        # covers the band, 2 % off
    assert _joint_cost(on_f0, 1.0, -10.0) < _joint_cost(off_f0, 1.0, -10.0)
    assert _joint_cost(off_f0, 1.0, -10.0, LORA) < _joint_cost(on_f0, 1.0, -10.0, LORA)
    # Arm-only mode with a band: the band still leads.
    assert _joint_cost(off_f0, 1.0, None, LORA) < _joint_cost(on_f0, 1.0, None, LORA)
    # A solve with no coverage block ranks last on the band.
    assert coverage_rank(None) > coverage_rank(e_cov) > coverage_rank(full)


E_ROWS = [
    # (arm_mm, feed_frac, detuning_pct, s11_at_f0_db, s11_min_db, r_at_res_ohm)
    (77.7717, 0.25, +35.2, -1.68, -20.98, 56.801),
    (100.2644, 0.25, +0.4, -10.21, -10.22, 94.595),
]
E_KW = {"f0_hz": 915e6, "tol_pct": 1.0, "tune_tap": True, "match_target_db": -10.0,
        "height_mm": 6.0, "arm_mm": 77.7717, "trace_width_mm": 1.0,
        "gnd_len_mm": 90.0, "gnd_width_mm": 60.0}


def _replay_e(monkeypatch, *, extra=None):
    """E's two recorded solves, then ``extra`` for any solve the search asks
    for beyond them (the eval's run never asked)."""
    served = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, **kw):
        i = len(served)
        served.append({"arm_mm": arm_mm, "feed_frac": feed_frac, **kw})
        if i < len(E_ROWS):
            arm, _ff, det, s11, s11min, r = E_ROWS[i]
            run = _run(det, s11, r=r, iter_=i)
            run["dims"]["arm_mm"] = arm
            run["resonance"]["s11_min_db"] = s11min
            return run
        if extra is None:
            pytest.fail(f"solve {i} requested; the run had {len(E_ROWS)}")
        return extra(i, arm_mm, feed_frac)

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    return served


def test_e_run_replayed_keeps_tapping_when_r_is_off_50(monkeypatch):
    """The eval stopped on 'resonance and match both met' after solve 2 at
    R = 94.6 Ω. Now the loop steps the tap toward the short and asks for a
    third solve; given a centred one it converges."""
    served = _replay_e(monkeypatch, extra=lambda i, arm, ff: _run(
        0.0, -20.0, r=50.0, iter_=i))
    t = tune_ifa(max_iter=6, **E_KW)
    assert t["ok"], t.get("error")
    assert len(served) == 3, [h["r_at_res_ohm"] for h in t["history"]]
    # The tap moved toward the short on the sin² law from R = 94.6 Ω.
    assert served[2]["feed_frac"] == pytest.approx(0.1797, abs=1e-3)
    assert served[2]["arm_mm"] == 100.2644
    (step,) = t["tap_steps"]
    assert "R = 94.595" in step["why"] and "tap keeps stepping" in step["why"]
    assert t["converged"] is True
    assert t["match"]["met"] is True and t["match"]["r_within_tol"] is True
    assert t["stop_reason"] == "resonance and match both met"


def test_a_wide_r_tolerance_restores_the_two_solve_stop(monkeypatch):
    served = _replay_e(monkeypatch)
    t = tune_ifa(max_iter=6, r_tol_ohm=50.0, **E_KW)
    assert t["ok"] and len(served) == 2 and t["converged"] is True
    assert t["stop_reason"] == "resonance and match both met"
    assert t["tap_steps"] == []


def test_the_budget_still_bounds_the_tap_loop_and_the_verdict_says_so(monkeypatch):
    """Out of budget with the bar met at f0: the pre-SR-2192 verdict stands,
    and ``match`` / ``stop_reason`` say R stayed off."""
    served = _replay_e(monkeypatch)
    t = tune_ifa(max_iter=2, **E_KW)
    assert t["ok"] and len(served) == 2
    assert t["converged"] is True
    assert t["match"]["met"] is False and t["match"]["r_within_tol"] is False
    assert t["match"]["bar_met_at_f0"] is True and t["match"]["on_frequency"] is True
    assert "R = 94.595" in t["stop_reason"] and "SR-2192" not in t["stop_reason"]
    assert t["best_pick"]["bar_met"] is True


def test_a_declared_band_makes_converged_mean_covered(monkeypatch):
    """Replayed with E's own sweep graded against 902–928 MHz: the best
    solve covers 84 % of it, so with the band declared the run is NOT
    converged and ``coverage`` says exactly what is missing."""
    sw = _sweep("E_lora_915_iter1")
    served = []

    def fake(*, f0_hz, arm_mm=None, feed_frac=0.25, sim_dir=None, band_hz=None,
             s11_max_db=None, **kw):
        i = len(served)
        served.append({"band_hz": band_hz, "s11_max_db": s11_max_db})
        arm, _ff, det, s11, _s11min, r = E_ROWS[min(i, 1)]
        cov = band_coverage(sw["f_hz"], sw["s11_db"], bar_db=s11_max_db,
                            band_hz=band_hz, f0_hz=f0_hz)
        run = _run(det, s11, r=r, cov=cov, iter_=i)
        run["dims"]["arm_mm"] = arm
        return run

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    no_edge_limit(monkeypatch)   # #116: no copper laid out
    t = tune_ifa(max_iter=2, band_hz=LORA, **E_KW)
    assert t["ok"]
    # The band and bar reached every solve.
    assert served[0] == {"band_hz": LORA, "s11_max_db": -10.0}
    assert t["converged"] is False
    assert t["match"]["band_covered"] is False
    cov = t["coverage"]
    assert cov["objective"] == "band_coverage" and cov["covered"] is False
    assert cov["uncovered_spans_hz"][0][0] == 902e6
    assert "uncovered 902.0-905.9 MHz" in cov["summary"]
    assert t["best_pick"]["objective"] == "band_coverage"
    assert t["best_pick"]["covered_frac"] == pytest.approx(0.842, abs=0.01)
    assert t["history"][-1]["covered_frac"] == pytest.approx(0.842, abs=0.01)
    assert t["history"][-1]["worst_db"] == -9.83


def test_an_undeclared_band_still_yields_a_coverage_block(monkeypatch):
    _replay_e(monkeypatch)
    t = tune_ifa(max_iter=2, r_tol_ohm=50.0, **E_KW)
    assert t["coverage"]["declared"] is False and t["coverage"]["bar_db"] == -10.0
    assert t["best_pick"]["objective"] == "match_at_f0"


def test_the_match_objective_reads_each_part():
    cand = _run(0.4, -10.21, r=94.595)
    m = _match_objective(cand, cand, tol_pct=1.0, match_target_db=-10.0,
                         r_tol_ohm=R_TOL_OHM_DEFAULT, band_hz=None)
    assert m["on_frequency"] and m["bar_met_at_f0"] and not m["r_within_tol"]
    assert m["met"] is False and m["band_covered"] is None
    assert "44.6 Ω off 50" in m["why"]
    ok = _run(0.0, -20.0, r=55.0)
    assert _match_objective(ok, ok, tol_pct=1.0, match_target_db=-10.0,
                            r_tol_ohm=10.0, band_hz=None)["met"] is True
    assert R_TOL_OHM_DEFAULT == 10.0


# --- the gate and the sweep share the arithmetic ----------------------------

def test_the_gate_verdict_carries_coverage_and_the_old_width_agrees():
    sw = _sweep("E_lora_915_iter1")
    v = antenna_verdict(sw["f_hz"], sw["re_z_ohm"], sw["im_z_ohm"], f0_hz=915e6,
                        band_hz=list(LORA), s11_max_db=-10.0)
    assert v["passed"] is False
    cov = v["coverage"]
    assert cov["uncovered_spans_hz"][0][0] == 902e6
    assert cov["worst_db"] == v["s11"]["in_band_max_db"] == -9.83
    assert v["s11"]["bandwidth_at_bar_hz"] == cov["bandwidth_at_bar_hz"]
    # 905.9-929.6 MHz: the antenna's own width, past the 928 MHz band edge.
    assert cov["bandwidth_at_bar_hz"] == pytest.approx(23.7e6, abs=0.5e6)
    assert v["s11"]["bandwidth_clipped_by_sweep"] is False


class _FakePort:
    """A lumped port whose recorded signals are the E fixture's Z(f)."""

    def __init__(self, sw):
        self._f = np.asarray(sw["f_hz"])
        self._z = np.asarray(sw["re_z_ohm"]) + 1j * np.asarray(sw["im_z_ohm"])

    def CalcPort(self, path, band, ref_impedance=50.0):  # openEMS API spelling
        z = np.interp(band, self._f, self._z.real) + 1j * np.interp(band, self._f, self._z.imag)
        self.uf_tot, self.if_tot = z, np.ones_like(z)
        self.uf_inc = 0.5 * (z + ref_impedance)
        self.uf_ref = z - self.uf_inc
        self.if_inc = self.uf_inc / ref_impedance


def test_port_resonance_grades_its_own_sweep_against_the_band():
    res, _s11, _p = _port_resonance(_FakePort(_sweep("E_lora_915_iter1")), "",
                                    915e6, span=0.03, n_freq=221,
                                    band_hz=LORA, bar_db=-10.0)
    cov = res["coverage"]
    assert cov["covered"] is False and cov["band_hz"] == [902e6, 928e6]
    assert cov["uncovered_spans_hz"][0][0] == 902e6
    assert cov["uncovered_spans_hz"][0][1] == pytest.approx(906.1e6, abs=0.5e6)
    # Without a band: the −10 dB edges around f0, interpolated.
    res2, _s, _p = _port_resonance(_FakePort(_sweep("E_lora_915_iter1")), "",
                                   915e6, span=0.03, n_freq=221)
    assert res2["coverage"]["declared"] is False
    assert res2["coverage"]["edges_at_bar_hz"][0] == pytest.approx(906.1e6, abs=0.5e6)


# --- 3. what moves X: the arithmetic lever ----------------------------------

def test_a_series_capacitor_cancels_the_a_board_s_plus_j35():
    """A run 1 sat at 50 + j35 Ω at 2.44 GHz: that is a 1.86 pF series C,
    and with it the BLE band at −10 dB goes from nothing to all of it."""
    sw = _sweep("A_ble_2g4_iter3")
    f0 = 2.44175e9
    k0 = int(np.argmin(np.abs(np.asarray(sw["f_hz"]) - f0)))
    el = series_element_for_x(sw["f_hz"][k0], sw["im_z_ohm"][k0])
    assert el["kind"] == "capacitor"
    assert el["value"] == pytest.approx(1.88e-12, rel=0.03)
    before = band_coverage(sw["f_hz"], sw["s11_db"], bar_db=-10.0, band_hz=BLE)
    assert before["covered_frac"] == 0.0
    after_z = with_series_element(sw["f_hz"], sw["re_z_ohm"], sw["im_z_ohm"],
                                  kind=el["kind"], value=el["value"])
    assert abs(after_z["im_z_ohm"][k0]) < 1e-9
    after = band_coverage(after_z["f_hz"], after_z["s11_db"], bar_db=-10.0,
                          band_hz=BLE)
    assert after["covered"] is True
    assert series_element_for_x(f0, -20.0)["kind"] == "inductor"
    with pytest.raises(ValueError, match="kind"):
        with_series_element(sw["f_hz"], sw["re_z_ohm"], sw["im_z_ohm"],
                            kind="resistor", value=1.0)


# --- the MCP surface --------------------------------------------------------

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


def test_the_tool_forwards_band_bar_and_r_tolerance_only_when_set(recorded_tune):
    assert srv.openems_synthesize_ifa(f0_hz=915e6)["ok"]
    assert srv.openems_synthesize_ifa(f0_hz=915e6, band_hz=[902e6, 928e6],
                                      s11_max_db=-10.0, r_tol_ohm=5.0)["ok"]
    unset, set_ = recorded_tune
    for k in ("band_hz", "s11_max_db", "r_tol_ohm"):
        assert k not in unset, k
    assert set_["band_hz"] == (902e6, 928e6)
    assert set_["s11_max_db"] == -10.0 and set_["r_tol_ohm"] == 5.0
    # They are real library knobs, by name.
    lib = set(inspect.signature(tune_ifa).parameters) | set(
        inspect.signature(simulate_ifa).parameters)
    assert {"band_hz", "s11_max_db", "r_tol_ohm"} <= lib


def test_both_tool_docstrings_warn_in_the_head_and_did_not_grow():
    """SR-2196: Claude Code truncates a description at 2048 characters; every
    ⚠ sits inside the first 2000, and neither docstring is longer than it
    was on main (8209 / 4011 chars) — the coverage text paid for itself."""
    for fn, ceiling in ((srv.openems_synthesize_ifa, 8209),
                        (srv.openems_antenna_gate, 4011)):
        doc = as_sent(fn.__doc__)        # what the client receives
        late = [i for i, c in enumerate(doc) if c == "⚠" and i >= 2000]
        assert not late, (fn.__name__, late)
        assert len(doc) <= ceiling, (fn.__name__, len(doc))
        assert "SR-2192" in doc and "coverage" in doc
