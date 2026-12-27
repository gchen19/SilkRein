"""#924: a second gate run on the other band of a dual-band antenna overwrote the first
one's record. ``also_bands`` grades every band on one solve. No solver: the sweeps are made
up, and no solve has confirmed the window or any figure here."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
from silkrein.authoring.authoring.rf_antennas_block import _antenna_rules_block, rf_spec_problems
from silkrein.em.openems import antenna_cross_check as cc
from silkrein.em.openems import antenna_gate as ag
from silkrein.em.openems import gate_bands as gb
from silkrein.em.openems import run as run_mod
from silkrein.em.openems import server as em_server
from silkrein.em.openems.match_tool import _sweep_from_board
from silkrein.fab import manufacturing
from silkrein.fab.fab_antenna_refill import antenna_regions
from silkrein.server import design_record_writers as writers

from tests.test_antenna_gate import _series, _sweep_result
from tests.test_antenna_gate_stackup_717 import JLC, _core, board  # noqa: F401  (fixture)
from tests.test_antenna_gate_wrong_passes_636 import MATCHED
from tests.test_design_record_writers_471 import _index, _own_index
from tests.util.rebind import rebind_everywhere

LOW, HIGH = [2.4e9, 2.4835e9], [5.15e9, 5.85e9]
F_LOW, F_HIGH = 2.44e9, 5.5e9
ALSO = [{"band_hz": HIGH}]
PORT = {"at": [6.0, 15.0], "width_mm": 1.5, "axis": "x"}
NOMINAL, THIN = 0.73, 0.63
LOSS = {"copper_conductivity_s_per_m": 5.8e7, "loss_tangent": 0.02}
OFF = lambda _f: complex(8.0, 90.0)  # noqa: E731  no feature, and no match


def _dual(low=None, high=None):
    """A port with one resonance under 3.7 GHz and one over it."""
    low = low or _series(F_LOW, 45.0, q=2.0)
    high = high or _series(F_HIGH, 45.0, q=1.0)
    return lambda f: (low if f < 3.7e9 else high)(f)


@pytest.fixture
def solve(monkeypatch):
    """``simulate_ports`` replaced: ``state["z"]``, or ``state["by_core"][mm]``'s, over the
    window it was asked for."""
    state = {"z": _dual(), "by_core": {}, "seen": [], "health": {}}

    def simulate(pcb, _ports, **kw):
        state["seen"].append(kw)
        z_of = state["by_core"].get(_core(pcb)[0], state["z"]) if state["by_core"] else state["z"]
        f = np.linspace(kw["f_min_hz"], kw["f_max_hz"], kw["n_freq"])
        z = np.array([z_of(x) for x in f])
        out = _sweep_result(z_of, F_LOW, **state["health"])
        out["z_in_freq_ohm"] = {"freq_hz": f.tolist(), "re": z.real.tolist(),
                                "im": z.imag.tolist()}
        out["loss_model"] = {**LOSS, "dielectric_model": kw["dielectric_model"]}
        out["mesh"]["vias"]["one_line_wide"] = state.get("thin", [])
        return out

    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", simulate)
    return state


def _gate(pcb, **kw):
    return ag.antenna_gate(pcb, **{"antenna_ref": "AE1", "f0_hz": F_LOW, "band_hz": LOW,
                                   "port": PORT, "also_bands": ALSO, **kw})


def _fab(pcb, *entries):
    out = ag.check_antenna_verdicts(pcb, [{"ref": "AE1", **e} for e in entries])
    return out, [r["status"] for r in out["antennas"]]


def _record(pcb):
    return json.loads(ag.verdict_path_for(pcb).read_text())["antennas"]["AE1"]


# --- one solve, two bands -----------------------------------------------------------

def test_both_bands_are_graded_on_one_solve_and_recorded(board, solve):  # noqa: F811
    r = _gate(board)
    assert len(solve["seen"]) == 1
    assert r["passed"] is True, r["reasons"]
    low, high = r["bands"]
    assert (low["band_hz"], high["band_hz"]) == (LOW, HIGH)
    assert (low["f0_hz"], high["f0_hz"]) == (F_LOW, F_HIGH)
    assert {b["passed"] for b in r["bands"]} == {True}
    assert {b["s11_max_db"] for b in r["bands"]} == {ag.DEFAULT_S11_MAX_DB}
    assert low["in_band_max_db"] == r["s11"]["in_band_max_db"] < -10
    assert low["at_f0_db"] == r["s11"]["at_f0_db"]
    assert low["resonance"]["f_hz"] == pytest.approx(F_LOW, rel=5e-3)
    assert high["resonance"]["f_hz"] == pytest.approx(F_HIGH, rel=5e-3)
    assert high["coverage"]["covered"] is True and high["coverage"]["band_hz"] == HIGH
    assert _record(board)["bands"] == r["bands"]


def test_without_also_bands_there_is_no_trace_of_them(board, solve):  # noqa: F811
    r = _gate(board, also_bands=None)
    knobs = solve["seen"][0]
    assert "bands" not in r and "bands" not in _record(board)
    assert (knobs["f_min_hz"], knobs["f_max_hz"]) == (0.55 * F_LOW, 1.45 * F_LOW)
    assert knobs["n_freq"] == 701 and knobs["excitation_multiple"] == 4.0
    assert "df_f0_hz" not in knobs
    assert _gate(board, also_bands=[])["s11"] == r["s11"]


def test_one_band_that_misses_refuses_the_antenna_by_name(board, solve):  # noqa: F811
    solve["z"] = _dual(high=OFF)
    r = _gate(board)
    assert (r["passed"], r["refused_on"], r["passed_on"]) == (False, "antenna", None)
    assert [b["passed"] for b in r["bands"]] == [True, False]
    assert r["reasons"] and all(x.startswith("5.15-5.85 GHz: ") for x in r["reasons"])
    assert r["s11"]["in_band_max_db"] < -10                  # the main band's own figure
    solve["z"] = _dual(low=OFF)
    r = _gate(board)
    assert r["passed"] is False and [b["passed"] for b in r["bands"]] == [False, True]
    assert not any(x.startswith("5.15") for x in r["reasons"])


def test_each_band_has_its_own_bar_and_f0(board, solve):  # noqa: F811
    r = _gate(board, also_bands=[{"band_hz": HIGH, "f0_hz": 5.3e9, "s11_max_db": -40.0}])
    assert r["bands"][1]["f0_hz"] == 5.3e9 and r["bands"][1]["s11_max_db"] == -40.0
    assert [b["passed"] for b in r["bands"]] == [True, False]
    assert "-40.0 dB bar" in r["reasons"][0] and r["thresholds"]["s11_max_db"] == -6.0


def test_a_dip_anywhere_inside_a_wide_band_is_on_target(board, solve):  # noqa: F811
    """5.8 GHz is 5.5 % from the middle of 5.15-5.85, past the tolerance."""
    solve["z"] = _dual(high=_series(5.8e9, 45.0, q=0.6))
    r = _gate(board)
    assert r["bands"][1]["resonance"]["detuning_pct"] > ag.DEFAULT_RESONANCE_TOL_PCT
    assert r["passed"] is True, r["reasons"]
    solve["z"] = _dual(high=_series(6.1e9, 45.0, q=0.3))     # matched, resonant outside
    r = _gate(board)
    assert [b["passed"] for b in r["bands"]] == [True, False]
    assert len(r["reasons"]) == 1 and "outside ±5 %" in r["reasons"][0]


def test_the_other_bands_dip_is_not_a_bands_resonance(board, solve):  # noqa: F811
    """On the whole sweep the only real dip, 5.5 GHz, was the 2.4 GHz band's resonance."""
    solve["z"] = _dual(low=_series(F_LOW, 3.0, q=20.0))      # a crossing at 3 ohm, no dip
    low, high = _gate(board)["bands"]
    assert low["resonance"]["f_hz"] < 3e9 < high["resonance"]["f_hz"]


@pytest.mark.parametrize("health, z, says", [
    ({"healthy": False, "health_verdict": "under_integrated"}, _dual(), "engine health"),
    ({}, lambda f: complex(-5.0, 1.0) if 3.6e9 < f < 3.7e9 else _dual()(f), "rig failure"),
])
def test_a_run_that_cannot_be_trusted_is_said_once_and_passes_no_band(
        board, solve, health, z, says):  # noqa: F811
    """The second: an active port between the bands, on neither band's part of the sweep."""
    solve.update(health=health, z=z)
    r = _gate(board)
    assert (r["passed"], r["refused_on"]) == (False, "rig")
    assert len([x for x in r["reasons"] if says in x]) == len(r["reasons"]) == 1
    assert [b["passed"] for b in r["bands"]] == [None, None]
    assert ag.load_zin_sweep(board, "AE1")["rig_reasons"] == r["reasons"]


def test_an_active_port_shows_in_the_main_figures(board, solve):  # noqa: F811
    solve["z"] = lambda f: complex(-5.0, 1.0) if f > 6.0e9 else _dual()(f)
    s11 = _gate(board)["s11"]
    assert s11["passive_ok"] is False and s11["max_db"] > 0 and s11["f_max_db_hz"] > 6e9


# --- the solve ----------------------------------------------------------------------

def test_air_of_the_lowest_band_cell_of_the_highest(board, solve):  # noqa: F811
    r = _gate(board, f0_hz=5.5e9, band_hz=HIGH, also_bands=[
        {"band_hz": [2.0e9, 2.1e9], "f0_hz": 2.04e9}])
    knobs = solve["seen"][0]
    for key in ("air_margin_mm", "z_air_above_mm", "z_air_below_mm"):
        assert knobs[key] == pytest.approx(0.25 * 299_792.458e6 / 2.04e9)
    assert knobs["resolution_mm"] == 0.30 == ag.verdict_cell_mm(5.5e9)
    assert ag.verdict_cell_mm(2.04e9) > 0.30
    assert r["mesh_cell"]["control"]["passed"] is True
    assert r["mesh_cell"]["lambda0_mm"] == pytest.approx(54.508, abs=1e-3)
    # the step and the ring-down time are the lowest band's too, though it is not the main one
    lo, hi = knobs["f_min_hz"], knobs["f_max_hz"]
    assert (hi - lo) / (knobs["n_freq"] - 1) <= 0.9 * 2.04e9 / 700
    assert knobs["excitation_multiple"] / hi == pytest.approx(4.0 / (1.45 * 2.04e9))
    r = _gate(board, resolution_mm=0.4, air_margin_mm=12.0)
    assert (solve["seen"][1]["resolution_mm"], solve["seen"][1]["air_margin_mm"]) == (0.4, 12.0)
    assert r["mesh_cell"]["lambda0_mm"] == pytest.approx(54.508, abs=1e-3)   # 5.5 GHz here too


def test_the_window_holds_every_band_and_its_low_end_is_driven(board, solve):  # noqa: F811
    r = _gate(board)
    knobs = solve["seen"][0]
    lo, hi = knobs["f_min_hz"], knobs["f_max_hz"]
    assert lo < 0.9 * LOW[0] and hi > 1.1 * HIGH[1]
    assert lo / hi == pytest.approx(gb.LOW_END_OF_TOP)
    # the 2.4 GHz band on the step, and with the ring-down time, its own gate would have
    assert (hi - lo) / (knobs["n_freq"] - 1) <= 0.9 * F_LOW / 700
    assert knobs["excitation_multiple"] / hi == pytest.approx(4.0 / (1.45 * F_LOW))
    assert knobs["df_f0_hz"] == pytest.approx(math.sqrt(F_LOW * F_HIGH))
    assert any("1.50x at 2.44 GHz, 0.67x at 5.5 GHz" in c for c in r["caveats"])
    r = _gate(board, dielectric_model="djordjevic")
    assert not any("one solve for" in c for c in r["caveats"])


def test_the_window_of_near_bands_is_one_bands_own():
    lo, hi = gb.window([[2.4e9, 2.45e9], [2.5e9, 2.69e9]])
    assert (lo, hi) == pytest.approx((0.55 * 2.4e9, 1.45 * 2.69e9))
    lo, hi = gb.window([LOW, [5.925e9, 7.125e9]])
    assert lo < 0.95 * LOW[0] and hi > 1.05 * 7.125e9
    assert gb.window([[863e6, 870e6], HIGH]) is None


def test_bands_too_far_apart_are_refused_before_the_solve(board, solve):  # noqa: F811
    ask = {"f0_hz": 868e6, "band_hz": [863e6, 870e6]}
    r = _gate(board, **ask)
    assert solve["seen"] == [] and r["ok"] is False and r["passed"] is None
    assert "too far apart for one solve" in r["error"] and "f_min_hz" in r["error"]
    assert not ag.verdict_path_for(board).exists()
    _gate(board, **ask, f_min_hz=0.6e9, f_max_hz=7e9)         # the caller's to decide
    assert (solve["seen"][0]["f_min_hz"], solve["seen"][0]["f_max_hz"]) == (0.6e9, 7e9)


def test_a_window_that_misses_a_band_is_refused_before_the_solve(board, solve):  # noqa: F811
    r = _gate(board, f_max_hz=5.5e9)
    assert solve["seen"] == [] and r["ok"] is False
    assert "5.5-5.85 GHz not swept" in r["error"] and "f_max_hz" in r["error"]


@pytest.mark.parametrize("bad, says", [
    ({"band_hz": HIGH}, "must be a list"),
    ({}, "must be a list"),
    ("5 GHz", "must be a list"),
    ([HIGH], "must be an object"),
    ([{}], "band_hz must be"),
    ([{"band_hz": HIGH, "f0": 5.5e9}], "unknown key"),
    ([{"band_hz": HIGH[::-1]}], "low first"),
    ([{"band_hz": [5.15e9, float("nan")]}], "band_hz must be"),
    ([{"band_hz": [True, 5.85e9]}], "band_hz must be"),
    ([{"band_hz": [5.15, 5.85]}], "in Hz"),
    ([{"band_hz": [5.15e9]}], "band_hz must be"),
    ([{"band_hz": HIGH, "f0_hz": float("nan")}], "f0_hz must be"),
    ([{"band_hz": HIGH, "f0_hz": True}], "f0_hz must be"),
    ([{"band_hz": HIGH, "f0_hz": 6e9}], "inside band_hz"),
    ([{"band_hz": HIGH, "s11_max_db": 0}], "below 0 dB"),
    ([{"band_hz": HIGH, "s11_max_db": 10.0}], "below 0 dB"),
    ([{"band_hz": HIGH, "s11_max_db": float("nan")}], "below 0 dB"),
    ([{"band_hz": HIGH, "s11_max_db": False}], "below 0 dB"),
    ([{"band_hz": [2.48e9, 2.6e9]}], "overlap"),
    ([{"band_hz": HIGH}, {"band_hz": [5.8e9, 6e9]}], "overlap"),
    ([{"band_hz": [2e9, 6e9]}], "overlap"),
])
def test_malformed_bands_are_refused_before_the_solve(board, solve, bad, says):  # noqa: F811
    with pytest.raises(ValueError, match=says):
        _gate(board, also_bands=bad)
    out = em_server.openems_antenna_gate.__wrapped__(
        str(board), "AE1", F_LOW, band_hz=LOW, also_bands=bad, rules_only=True)
    assert out["ok"] is False and says in out["error"]
    assert solve["seen"] == []


def test_a_main_band_that_cannot_stand_beside_another_is_refused(board, solve):  # noqa: F811
    for kw in ({"s11_max_db": 0.0}, {"f0_hz": 2.6e9}, {"band_hz": [2.4e9, float("nan")]}):
        with pytest.raises(ValueError, match="the main band's"):
            _gate(board, **kw)
    assert solve["seen"] == []


def test_rules_only_names_the_bands_it_did_not_grade(board, solve):  # noqa: F811
    r = _gate(board, rules_only=True)
    assert r["passed"] is None and solve["seen"] == []
    assert [(b["band_hz"], b["passed"]) for b in r["bands"]] == [(LOW, None), (HIGH, None)]


# --- behind a match -----------------------------------------------------------------

def _matched(tmp_path, *changes) -> Path:
    pcb = tmp_path / "m.kicad_pcb"
    text = MATCHED.read_text()
    for old, new in changes:
        assert old in text
        text = text.replace(old, new)
    pcb.write_text(text)
    return pcb


def _gate_matched(pcb, **kw):
    return _gate(pcb, **{"f0_hz": F_HIGH, "band_hz": HIGH, "also_bands": [{"band_hz": LOW}],
                         "port": {"at": [1.0, 1.0], "width_mm": 0.5, "axis": "x"},
                         "s11_max_db": -0.5, "resonance_tol_pct": 60.0, **kw})


def test_every_band_is_graded_behind_the_boards_match(tmp_path, solve):
    r = _gate_matched(_matched(tmp_path))
    assert r["match"] == "lumped"
    main, low = r["bands"]
    alone = _gate_matched(_matched(tmp_path), f0_hz=low["f0_hz"], band_hz=LOW, also_bands=None)
    assert alone["match"] == "lumped"
    assert low["in_band_max_db"] == pytest.approx(alone["s11"]["in_band_max_db"], abs=0.05)
    assert low["bare"]["in_band_max_db"] < low["in_band_max_db"]     # the match costs 2.4 GHz
    assert main["bare"]["in_band_max_db"] == r["bare"]["s11"]["in_band_max_db"]


def test_a_wide_band_is_on_target_behind_a_match_too(board, solve):  # noqa: F811
    solve["z"] = _dual(high=_series(5.84e9, 45.0, q=0.6))
    r = _gate(board, matching="0.01 nH series", parts_model="typical_0402")
    assert r["match"] == "lumped" and r["passed"] is True, r["reasons"]
    assert r["bands"][1]["resonance"]["detuning_pct"] > ag.DEFAULT_RESONANCE_TOL_PCT


def test_a_band_between_two_sweep_points_does_not_lose_the_solve(board, solve):  # noqa: F811
    """#990: the typical-part report, on by default now, met a band with no point in it."""
    r = em_server.openems_antenna_gate(
        str(board), antenna_ref="AE1", f0_hz=915e6, band_hz=[902e6, 928e6], port=PORT,
        also_bands=[{"band_hz": [868.0e6, 868.6e6]}], matching="1.5 nH series")
    assert r["ok"] and r["passed"] is False and len(solve["seen"]) == 1
    assert any("no point in it" in x for x in r["reasons"]), r["reasons"]


def test_a_real_part_warning_names_its_band(board, solve, monkeypatch):  # noqa: F811
    monkeypatch.setattr(ag, "_real_part_warning", lambda lumped: ["SENSITIVE"] if lumped else [])
    r = _gate(board, matching="0.01 nH series")
    assert [w for w in r["warnings"] if "SENSITIVE" in w] == [
        "SENSITIVE", "5.15-5.85 GHz: SENSITIVE"]


def test_the_bare_port_passes_only_in_every_band(tmp_path, solve):
    solve["z"] = _dual(low=OFF)
    r = _gate_matched(_matched(tmp_path), s11_max_db=-6.0)
    assert r["bands"][0]["bare"]["passed"] is True and r["bands"][1]["bare"]["passed"] is False
    assert r["bare"]["passed"] is False
    assert any(x.startswith("2.4-2.4835 GHz: ") for x in r["bare"]["reasons"])


def test_an_unreadable_match_grades_no_band(tmp_path, solve):
    solve["z"] = _dual(low=OFF)
    r = _gate_matched(_matched(tmp_path, ('(property "Value" "3nH"', '(property "Value" "10R"')),
                      s11_max_db=-30.0)
    assert r["refused_on"] == "rig" and len(r["reasons"]) == 1 and "10R" in r["reasons"][0]
    assert [(b["passed"], b["reasons"]) for b in r["bands"]] == [(None, []), (None, [])]


# --- the corners --------------------------------------------------------------------

def _said(row):
    return [w for w in row["warnings"] if " FAILED" in w]


def test_a_corner_that_fails_one_band_names_band_figure_and_limit(board, solve):  # noqa: F811
    solve["by_core"][THIN] = _dual(high=OFF)
    r = _gate(board, stackup=JLC, corners=True)
    assert len(solve["seen"]) == 3
    assert (r["passed"], r["reasons"], r["corners"]["passed"]) == (True, [], False)
    thin, thick = r["corners"]["cases"]
    assert [b["passed"] for b in thin["bands"]] == [True, False]
    assert [b["passed"] for b in thick["bands"]] == [True, True]
    over = thin["bands"][1]["in_band_max_db"] + 6.0
    (said,) = _said(r)
    assert f"thin FAILED, {over:g} dB over the |S11| limit in 5.15-5.85 GHz: 5.15-5.85 GHz" in said
    assert f"{thin['bands'][1]['in_band_max_db']:+.2f} dB at" in said and "-6.0 dB bar" in said
    assert f"which reads {r['bands'][0]['in_band_max_db']:g} dB in 2.4-2.4835 GHz" in said
    out, status = _fab(board, {"f0_hz": F_LOW, "band_hz": LOW, "also_bands": ALSO})
    assert status == ["passed"] and out["ok"] is True and out["errors"] == []
    assert _said(out["antennas"][0]) == [said]


# --- what fab makes of the record ------------------------------------------------------

MAIN = {"f0_hz": F_LOW, "band_hz": LOW}
OTHER = {"f0_hz": F_HIGH, "band_hz": HIGH}


@pytest.mark.parametrize("also, status, says", [
    (ALSO, "passed", "5.15-5.85 GHz: in-band |S11| max"),
    ([{"band_hz": [5.2e9, 5.8e9], "s11_max_db": -6.0}], "passed", ""),
    ([{"band_hz": [5.15e9, 5.9e9]}], "stale", "did not grade 5.15-5.9 GHz"),
    ([{"band_hz": HIGH, "s11_max_db": -10.0}], "stale",
     "graded 5.15-5.85 GHz at a bar of -6 dB, the spec declares -10 dB"),
    ([{"band_hz": HIGH, "f0_hz": 5.3e9}], "stale", "at 5.5000 GHz, the spec declares 5.3000"),
    ([*ALSO, {"band_hz": [5.925e9, 7.125e9]}], "stale", "did not grade 5.925-7.125 GHz"),
    ([{"band_hz": HIGH[::-1]}], "stale", "correct the spec"),
    ("5 GHz", "stale", "correct the spec"),
])
def test_a_declared_band_must_be_in_the_record(board, solve, also, status, says):  # noqa: F811
    assert _gate(board)["passed"] is True
    out, got = _fab(board, {**MAIN, "also_bands": also})
    assert got == [status] and says in out["antennas"][0]["detail"]


def test_a_record_of_one_band_does_not_answer_for_two(board, solve):  # noqa: F811
    _gate(board, also_bands=None)
    assert _fab(board, MAIN)[1] == ["passed"]
    out, status = _fab(board, {**MAIN, "also_bands": ALSO})
    assert status == ["stale"] and "did not grade 5.15-5.85" in out["warnings"][0]
    # a record too old to say which band it graded
    path = ag.verdict_path_for(board)
    doc = json.loads(path.read_text())
    for key in ("band_hz", "thresholds"):
        del doc["antennas"]["AE1"][key]
    path.write_text(json.dumps(doc))
    assert _fab(board, {**MAIN, "also_bands": ALSO})[1] == ["stale"]


@pytest.mark.parametrize("entries", [
    [MAIN, OTHER], [OTHER, MAIN], [{"f0_hz": F_LOW}, {"f0_hz": F_HIGH}],
    [{**OTHER, "also_bands": [{"band_hz": LOW}]}]])
def test_each_listing_of_an_antenna_finds_its_band(board, solve, entries):  # noqa: F811
    _gate(board, dielectric_model="djordjevic")              # the loss is level: no note of it
    out, status = _fab(board, *entries)
    assert set(status) == {"passed"} and out["ok"] is True and out["warnings"] == []


def test_a_listing_for_each_band_is_answered_band_by_band(board, solve):  # noqa: F811
    solve["z"] = _dual(high=OFF)
    _gate(board)
    out, status = _fab(board, MAIN, OTHER)
    assert status == ["passed", "refused"] and out["ok"] is False
    assert len(out["errors"]) == 1 and "5.15-5.85 GHz: in-band" in out["errors"][0]
    solve["z"] = _dual(low=OFF)
    _gate(board)
    assert _fab(board, MAIN, OTHER)[1] == ["refused", "passed"]
    assert _fab(board, OTHER, MAIN)[1] == ["passed", "refused"]


def test_a_rules_only_record_is_no_pass_for_any_listing(board, solve):  # noqa: F811
    ag.write_verdict_sidecar(board, _gate(board, rules_only=True))
    assert _fab(board, MAIN, OTHER)[1] == ["rules_only", "rules_only"]


def test_a_listing_reads_its_own_bands_bar(board, solve):  # noqa: F811
    _gate(board, also_bands=[{"band_hz": HIGH, "s11_max_db": -9.0}])
    out, status = _fab(board, MAIN, OTHER)
    assert status == ["passed", "passed"]
    low, high = (r["detail"] for r in out["antennas"])
    assert "bar -6 dB" in low and "bar -9 dB" not in low
    assert "bar -9 dB" in high and "bar -6 dB" not in high


def test_a_listing_reads_its_own_bands_bare_port(tmp_path, solve):
    solve["z"] = _dual(low=OFF)
    pcb = _matched(tmp_path)
    _gate_matched(pcb, s11_max_db=-6.0)
    for entries, bare in (([MAIN, OTHER], [False, True]), ([OTHER, MAIN], [True, False])):
        out, _status = _fab(pcb, *entries)
        assert [r["bare_passed"] for r in out["antennas"]] == bare


def test_the_gate_and_the_fab_check_both_name_a_thin_via(board, solve):  # noqa: F811
    solve["thin"] = [[1.0, 19.5]]
    r = _gate(board)
    out, _status = _fab(board, {"f0_hz": F_LOW})
    assert r["passed"] is True
    for warnings in (r["warnings"], out["warnings"]):
        assert sum("thin wire, at (1, 19.5)" in w for w in warnings) == 1


# The substrate's loss is exact at one frequency between the bands. At 1.5x the declared tan δ
# an under-matched 2.4 GHz port reads better than in its own gate; the recorded tan δ is the
# declared one, so nothing at the fab said so.

def test_a_pass_on_the_wrong_loss_says_so_at_the_fab(board, solve):  # noqa: F811
    def port(tan_d_over_declared):
        return _dual(low=_series(F_LOW, 15.0 + 1.2 * tan_d_over_declared, q=1.0))

    solve["z"] = port(1.0)
    assert _gate(board, also_bands=None)["passed"] is False   # the band's own gate
    solve["z"] = port(math.sqrt(F_HIGH / F_LOW))
    assert _gate(board)["passed"] is True
    out, status = _fab(board, {**MAIN, "also_bands": ALSO})
    assert status == ["passed"] and out["ok"] is True
    (said,) = out["warnings"]
    assert "1.50x at 2.44 GHz, 0.67x at 5.5 GHz of the substrate loss" in said
    # listed once for each band, each reads its own factor
    low, high = (r["warnings"][0] for r in _fab(board, MAIN, OTHER)[0]["antennas"])
    assert "1.50x at 2.44 GHz" in low and "5.5 GHz" not in low
    assert "0.67x at 5.5 GHz" in high and "2.44 GHz" not in high


def test_the_loss_note_follows_the_recipe_that_was_solved(board, solve):  # noqa: F811
    def notes(**kw):
        assert _gate(board, **kw)["passed"] is True
        return _fab(board, MAIN)[0]["warnings"]

    assert notes(dielectric_model="djordjevic") == []
    assert notes(also_bands=None) == []
    solve["z"] = _dual(low=_series(2.55e9, 45.0, q=0.5))
    assert notes(also_bands=[{"band_hz": [2.5e9, 2.69e9]}]) == []        # near: 1.03x, 0.97x
    solve["z"] = _dual()
    (said,) = notes(df_f0_hz=F_LOW)
    assert "with 0.44x at 5.5 GHz of" in said and "2.44" not in said
    solve["z"] = _dual(high=OFF)                              # a refusal is not flattered
    _gate(board)
    assert _fab(board, MAIN)[0]["warnings"] == []


def test_a_band_no_listing_names_still_refuses(board, solve):  # noqa: F811
    solve["z"] = _dual(high=OFF)
    _gate(board)
    out, status = _fab(board, MAIN)
    assert status == ["refused"] and "5.15-5.85 GHz" in out["errors"][0]


def test_a_void_run_passes_no_listing(board, solve):  # noqa: F811
    solve["health"] = {"healthy": False, "health_verdict": "under_integrated"}
    _gate(board)
    assert _fab(board, MAIN, OTHER)[1] == ["refused", "refused"]


def test_an_easy_bar_in_a_further_band_is_said(board, solve):  # noqa: F811
    _gate(board, also_bands=[{"band_hz": HIGH, "s11_max_db": -3.0}])
    out, status = _fab(board, {**MAIN, "also_bands": ALSO})
    assert status == ["passed"]
    assert any("5.15-5.85 GHz passed at a bar of -3 dB, easier" in w for w in out["warnings"])


def test_the_fab_package_reads_a_declared_second_band(board, solve, tmp_path):  # noqa: F811
    solve["z"] = _dual(high=OFF)
    _gate(board)
    pkg = manufacturing.FabPackage("ifa", tmp_path, tmp_path / "manifest.json")
    manufacturing._export_antenna_evidence(
        pkg, board, tmp_path, antennas=[{"ref": "AE1", **MAIN, "also_bands": ALSO}],
        checker=ag.check_antenna_verdicts)
    assert pkg.antenna_gate["ok"] is False and any("5.15-5.85 GHz" in e for e in pkg.errors)


# --- the other readers --------------------------------------------------------------------

def test_the_refill_region_reaches_as_far_as_the_lowest_band(board, solve):  # noqa: F811
    want = 299_792.458e6 / F_LOW / (2 * math.pi)
    for kw in ({}, {**OTHER, "also_bands": [{"band_hz": LOW, "f0_hz": F_LOW}]}):
        _gate(board, **kw)
        got = antenna_regions(board)["regions"]["AE1"]["margin_mm"]
        assert got == pytest.approx(want, abs=1e-3)


def test_the_match_tool_gets_the_whole_sweep(board, solve):  # noqa: F811
    solve["z"] = _dual(high=OFF)                     # refused for a band, not for its run
    _gate(board)
    f = _sweep_from_board(board, "AE1")[0]
    assert f[0] < LOW[0] and f[-1] > HIGH[1]


def test_the_cross_check_names_the_bands_it_leaves_out(board, solve, monkeypatch):  # noqa: F811
    _gate(board)
    monkeypatch.setattr(cc.est, "_request", lambda *_a: {"port": PORT, "timeout_s": 1})
    monkeypatch.setattr(cc, "_model_on", lambda *_a: {
        "layers": [], "warnings": [], "port": PORT, "drawn": []})
    monkeypatch.setattr(cc, "_class_of", lambda *_a: "x")
    monkeypatch.setattr(cc.est, "_left_out_of_antenna", lambda *_a: [])
    monkeypatch.setitem(cc.est.BENCH["emerge"], "x", {})
    f = np.linspace(0.6 * F_LOW, 1.4 * F_LOW, 201)
    z = np.array([_dual()(x) for x in f])
    monkeypatch.setattr(cc.est, "emerge_solve", lambda *_a, **_k: {
        "ok": True, "freq_hz": f.tolist(), "re": z.real.tolist(), "im": z.imag.tolist(),
        "engine_version": "x", "size": {}, "copper": "x", "left_out": []})
    out = cc.antenna_cross_check(str(board))
    assert out["ok"] is True, out
    assert out["band_hz"] == LOW and out["bands_not_compared"] == [HIGH]
    # the common range ends under the 5 GHz dip, which is not taken for this band's
    assert out["cross_check"]["agree"] is True
    assert out["cross_check"]["gate_f_s11_min_hz"] == pytest.approx(F_LOW, rel=5e-3)


def test_the_eval_grader_finds_the_briefs_band(board, solve, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "evals"))
    import grade
    rubric = {"board": board.name, "f0_hz": F_HIGH, "band_hz": HIGH, "s11_max_db": -6.0,
              "require_control_checks": False}
    _gate(board)
    out = grade.grade_antenna(tmp_path, board.parent, rubric)
    assert out["pass"] is True, out["checks"]
    assert out["declared_band_hz"] == HIGH and out["coverage_source"] == "gate"
    solve["z"] = _dual(high=OFF)
    _gate(board)
    out = grade.grade_antenna(tmp_path, board.parent, rubric)
    assert out["verdict_status"] == "refused" and out["coverage_estimate"] == 0.0


def test_the_design_record_says_which_band_failed(tmp_path):
    p = _own_index(tmp_path, kicad_pcb="(kicad_pcb)")
    verdict = tmp_path / "demo.antenna_verdict.json"

    def openems_antenna_gate(pcb_path, antenna_ref):
        verdict.write_text("{}")
        return {"ok": True, "passed": False, "verdict_path": str(verdict), "bands": [
            {"band_hz": LOW, "passed": True, "reasons": []},
            {"band_hz": HIGH, "passed": False, "reasons": ["x"]}]}

    writers.keeps_openems_records(openems_antenna_gate)(str(tmp_path / "demo.kicad_pcb"), "AE1")
    assert _index(p)["antenna_verdict"]["outcome"] == {
        "antenna_ref": "AE1", "passed": False, "bands": [
            {"band_hz": LOW, "passed": True}, {"band_hz": HIGH, "passed": False}]}


# --- where antennas are declared ------------------------------------------------------------

def test_a_spec_may_declare_the_second_band():
    def problems(**a):
        return rf_spec_problems({"rf": {"antennas": [{"ref": "AE1", **a}]}})
    assert problems(**MAIN, also_bands=ALSO) == []
    assert "overlap" in problems(**MAIN, also_bands=[{"band_hz": LOW}])[0]
    assert "unknown key" in problems(**MAIN, also_bands=[{"band_hz": HIGH, "bar": -10}])[0]
    twice = rf_spec_problems({"rf": {"antennas": [{"ref": "AE1", **MAIN}] * 2}})
    assert "one entry with also_bands" in twice[0]


def test_the_build_hands_the_bands_to_the_gate(board):  # noqa: F811
    block = _antenna_rules_block(ag.antenna_gate, board, {"ref": "AE1", **MAIN,
                                                          "also_bands": ALSO})
    assert [b["band_hz"] for b in block["bands"]] == [LOW, HIGH]


def test_the_front_end_keeps_the_second_band_a_spec_declared():
    from types import SimpleNamespace

    from silkrein.authoring.authoring.rf_frontend import _write_antenna
    chip = SimpleNamespace(mpn="X")
    spec = {"rf": {"antennas": [{"ref": "AE1", "f0_hz": 1e9, "also_bands": ALSO}, {"ref": "B"}]}}
    assert _write_antenna(spec, "AE1", chip, F_LOW, LOW)["also_bands"] == ALSO
    assert len(spec["rf"]["antennas"]) == 2
    assert "also_bands" not in _write_antenna({}, "AE1", chip, F_LOW, LOW)


def test_a_chip_must_cover_the_second_band_too(tmp_path, monkeypatch):
    from silkrein.em.openems import chip_antenna_static as cs
    report = {"footprint": {"lib_id": "x"}, "ok": True, "stage": "rules", "passed": True,
              "reasons": [], "rules": {}, "counts": {}, "warnings": [], "mpn": "x", "chip": {},
              "note": ""}
    monkeypatch.setattr(cs, "evaluate_chip_antenna", lambda *_a, **_k: report)
    block = _antenna_rules_block(ag.antenna_gate, tmp_path / "b.kicad_pcb", {
        "ref": "AE1", "mpn": "2450AT18A0100001E", **MAIN, "also_bands": ALSO})
    assert block["passed"] is False
    assert "also_bands[0] 5150 to 5850 MHz" in block["reasons"][0]
