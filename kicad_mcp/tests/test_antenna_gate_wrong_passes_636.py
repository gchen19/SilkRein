"""#636: the antenna gate passed bands it had not swept, matches it could not read and
boards saved under a running solve, and fab repeated the PASS. No solver."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from silkrein.em.openems import antenna_gate as ag
from silkrein.em.openems import run as run_mod

from tests.test_antenna_gate import BLE, F0, _fake_pcb, _report, _series, _sweep, _sweep_result
from tests.util.rebind import rebind_everywhere

FIXTURES = Path(__file__).parent / "fixtures"
MATCHED = FIXTURES / "openems_2624" / "wifi5_matched.kicad_pcb"
PORT = {"at": [1.0, 1.0], "width_mm": 0.5, "axis": "x"}
F5, WIFI5 = 5.5e9, [5.15e9, 5.85e9]
FR4 = {"copper_conductivity_s_per_m": 5.8e7, "loss_tangent": 0.02}    # what MATCHED declares


@pytest.fixture
def solve(monkeypatch):
    """``simulate_ports`` replaced by a good sweep over the window asked for;
    ``state["during"]`` runs inside it, as an edit of the board would."""
    state = {"calls": 0, "during": lambda _pcb: None, "health": None}

    def simulate(pcb, _ports, **kw):
        state["calls"] += 1
        state["during"](Path(pcb))
        f0 = (kw["f_min_hz"] + kw["f_max_hz"]) / 2.0
        f = np.linspace(kw["f_min_hz"], kw["f_max_hz"], 401)
        z = np.array([_series(f0, 45.0, q=0.2)(x) for x in f])
        sim = _sweep_result(_series(f0, 45.0), f0)
        sim["z_in_freq_ohm"] = {"freq_hz": f.tolist(), "re": z.real.tolist(),
                                "im": z.imag.tolist()}
        sim["engine_health"] = state["health"] or sim["engine_health"]
        return sim

    rebind_everywhere(monkeypatch, run_mod, "simulate_ports", simulate)
    return state


def _gate(pcb, **kw):
    return ag.antenna_gate(pcb, **{"antenna_ref": "E1", "f0_hz": F0, "band_hz": BLE,
                                   "port": PORT, **kw})


# --- the band -----------------------------------------------------------------

@pytest.mark.parametrize("lo, hi, missed", [
    (2.41e9, 3.5e9, "2.4-2.41 GHz not swept"),
    (1.0e9, 2.45e9, "2.45-2.4835 GHz not swept"),
    (2.41e9, 2.45e9, "2.4-2.41 and 2.45-2.4835 GHz not swept"),
    (3.0e9, 3.5e9, "2.4-2.4835 GHz not swept"),
])
def test_a_band_swept_in_part_does_not_pass(lo, hi, missed):
    """Only a sweep that missed the whole band was refused; half a band passed."""
    v = ag.antenna_verdict(*_sweep(_series(F0, 50.0, q=0.2), lo=lo, hi=hi),
                           f0_hz=F0, band_hz=BLE)
    assert v["passed"] is False
    gap = [r for r in v["reasons"] if "does not cover the declared band" in r]
    assert len(gap) == 1 and missed in gap[0]


def test_a_sweep_of_exactly_the_band_covers_it():
    f = np.linspace(BLE[0] * (1 + 1e-12), BLE[1] * (1 - 1e-12), 201)
    v = ag.antenna_verdict(f, np.full(f.size, 50.0), np.zeros(f.size), f0_hz=F0, band_hz=BLE)
    assert v["passed"] is True and v["coverage"]["band_clipped_by_sweep"] is False


def test_a_band_between_two_points_of_the_sweep_does_not_pass():
    """No point fell in it, so nothing was graded, and it passed at any bar."""
    f = np.linspace(0.55 * 868e6, 1.45 * 868e6, 401)
    v = ag.antenna_verdict(f, np.full(f.size, 50.0), 200 * (f / 868e6 - 868e6 / f),
                           f0_hz=868e6, band_hz=[868.7e6, 869.2e6])
    assert v["passed"] is False and v["s11"]["in_band_max_db"] is None
    assert len(v["reasons"]) == 1 and ag.SWEEP_GAP_MARK in v["reasons"][0]


@pytest.mark.parametrize("kw", [
    {"f0_hz": 2.45e9, "band_hz": [2.4e9, 5.8e9]},                 # 1.45 f0 is 3.55 GHz
    {"f_min_hz": 2.42e9},
    {"f_max_hz": 2.45e9},
])
def test_a_window_too_narrow_for_the_band_is_refused_before_the_solve(tmp_path, solve, kw):
    """Hours of solve ended in a PASS on the part of the band the window held."""
    r = _gate(_fake_pcb(tmp_path), **kw)
    assert solve["calls"] == 0
    assert r["ok"] is False and r["passed"] is None and r["stage"] == "rules"
    assert "near the middle of the band" in r["error"] and "f_max_hz" in r["error"]
    assert not ag.verdict_path_for(tmp_path / "tag.kicad_pcb").exists()


def test_a_widened_window_is_solved(tmp_path, solve):
    r = _gate(_fake_pcb(tmp_path), f0_hz=3.0e9, band_hz=[2.4e9, 4.5e9], f_max_hz=4.6e9,
              resonance_tol_pct=20.0)
    assert solve["calls"] == 1 and not any("not swept" in x for x in r["reasons"])


# --- the board under the solve, and the record of the sweep ---------------------

def test_a_board_saved_during_the_solve_does_not_pass(tmp_path, solve):
    """The sweep of the old board was filed under the new one's hash, as current."""
    solve["during"] = lambda pcb: pcb.write_text(pcb.read_text() + "\n")
    pcb = _fake_pcb(tmp_path)
    r = _gate(pcb)
    assert r["passed"] is False and r["refused_on"] == "rig"
    assert any("changed during the solve" in x for x in r["reasons"])
    zin = ag.load_zin_sweep(pcb, "E1")
    assert zin["stale"] is True and any("changed during" in x for x in zin["rig_reasons"])
    assert ag.check_antenna_verdicts(pcb, [{"ref": "E1", "f0_hz": F0}])["antennas"][0][
        "status"] == "stale"


def test_the_sweeps_record_says_whether_the_run_can_be_used(tmp_path, solve):
    """The sweep of a diverged run was kept beside the board with no mark on it."""
    pcb = _fake_pcb(tmp_path)
    assert _gate(pcb)["passed"] is True
    assert ag.load_zin_sweep(pcb, "E1")["rig_reasons"] == []
    solve["health"] = {"parsed": True, "verdict": "rising", "healthy": None,
                       "tail_slope_db": 40.0}
    _gate(pcb)
    got = ag.load_zin_sweep(pcb, "E1")
    assert len(got["rig_reasons"]) == 1 and "engine health 'rising'" in got["rig_reasons"][0]
    assert got["pcb_sha256"] == ag.pcb_sha256(pcb) and got["stale"] is False


def test_a_detuned_antenna_leaves_a_usable_sweep(tmp_path, solve):
    pcb = _fake_pcb(tmp_path)
    r = _gate(pcb, f0_hz=2.2e9, band_hz=[2.1e9, 2.3e9], f_max_hz=4.4e9)
    assert r["passed"] is False and r["refused_on"] == "antenna"
    assert ag.load_zin_sweep(pcb, "E1")["rig_reasons"] == []


def test_a_sweep_recorded_before_636_does_not_say(tmp_path):
    pcb = _fake_pcb(tmp_path)
    ag.write_zin_sidecar(pcb, "E1", {"freq_hz": [1.0], "re": [2.0], "im": [3.0]}, z0=50.0)
    assert ag.load_zin_sweep(pcb, "E1")["rig_reasons"] is None


# --- the match the board carries ------------------------------------------------

def _matched(tmp_path, *swaps):
    text = MATCHED.read_text()
    for old, new in swaps:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    pcb = tmp_path / "m.kicad_pcb"
    pcb.write_text(text)
    return pcb


def _value(old, new):
    return f'(property "Value" "{old}"', f'(property "Value" "{new}"'


def _gate_matched(pcb, **kw):
    return _gate(pcb, **{"antenna_ref": "AE1", "f0_hz": F5, "band_hz": WIFI5,
                         "matching": "board", "s11_max_db": -0.5, "resonance_tol_pct": 40.0, **kw})


def test_a_match_that_cannot_be_read_is_not_graded_without_it(tmp_path, solve):
    """The part was dropped and what was left was graded as the board's match."""
    pcb = _matched(tmp_path, ('"Antenna_Match_Role" "series"', '"Antenna_Match_Role" "?"'))
    r = _gate_matched(pcb)
    assert r["passed"] is False
    assert any("match cannot be graded" in x and "C1" in x for x in r["reasons"])


def test_an_unreadable_match_says_nothing_of_the_antenna(tmp_path, solve):
    """It read ``refused_on: "antenna"``, a detuned board, with the antenna behind the
    match never graded. The bare sweep is good, and a tune starts from it."""
    pcb = _matched(tmp_path, _value("3nH", "10R"))
    r = _gate_matched(pcb, s11_max_db=-30.0)               # the bare port misses this bar
    assert r["passed"] is False and r["refused_on"] == "rig"
    assert len(r["reasons"]) == 1 and "L1" in r["reasons"][0] and "10R" in r["reasons"][0]
    assert ag.load_zin_sweep(pcb, "AE1")["rig_reasons"] == []


def test_the_matchs_warnings_are_at_the_top_and_in_the_record(tmp_path, solve):
    pcb = _matched(tmp_path, _value("3nH", "3.3nH"))
    r = _gate_matched(pcb)
    assert any("3.3nH" in w for w in r["warnings"])
    fab = ag.check_antenna_verdicts(pcb, [{"ref": "AE1", "f0_hz": F5, "band_hz": WIFI5}])
    assert any("3.3nH" in w for w in fab["warnings"])


def test_a_bare_verdict_does_not_read_the_match(tmp_path, solve):
    r = _gate_matched(_matched(tmp_path, _value("3nH", "3.3nH")), matching=None)
    assert r["match_warnings"] == [] and not any("3.3nH" in w for w in r["warnings"])


@pytest.mark.parametrize("matching", ["board", None, "0.51 pF series, 3 nH shunt"])
def test_untagged_parts_on_the_feed_are_named_whatever_is_graded(tmp_path, solve, matching):
    """Only a gate asked for the board's match named them, and fab only then."""
    pcb = tmp_path / "hand.kicad_pcb"
    pcb.write_text(MATCHED.read_text().replace('"Antenna_Match_Of" "AE1"', '"Note" "AE1"'))
    r = _gate_matched(pcb, matching=matching)
    assert any("C1 (0.51pF)" in w and "L1 (3nH)" in w for w in r["warnings"])
    side = ag.verdict_path_for(pcb)
    rec = json.loads(side.read_text())["antennas"]["AE1"] | {"loss_model": FR4}
    assert rec["match_warnings"]
    for old in (rec, {k: v for k, v in rec.items() if k != "match_warnings"}):    # before #636
        side.write_text(json.dumps({"schema": ag.VERDICT_SCHEMA, "antennas": {"AE1": old}}))
        fab = ag.check_antenna_verdicts(pcb, [{"ref": "AE1", "f0_hz": F5}])
        assert any("C1 (0.51pF)" in w for w in fab["warnings"]), fab


# --- what fab makes of a recorded verdict ---------------------------------------

def _recorded(pcb, spec=None, **extra):
    ag.write_verdict_sidecar(pcb, {**_report(pcb), **extra})
    return ag.check_antenna_verdicts(pcb, [{"ref": "E1", "f0_hz": F0, **(spec or {})}])


@pytest.mark.parametrize("graded, status", [
    ([2.4e9, 2.5e9], "passed"), (BLE, "passed"),
    ([2.44e9, 2.46e9], "stale"), ([2.4e9, 2.48e9], "stale"), (None, "passed"),
])
def test_a_pass_on_a_narrower_band_does_not_answer_the_spec(tmp_path, graded, status):
    """Fab compared f0 alone: a 20 MHz PASS stood for the whole BLE band."""
    res = _recorded(_fake_pcb(tmp_path), {"band_hz": BLE},
                    **({"band_hz": graded} if graded else {}))
    row = res["antennas"][0]
    assert row["status"] == status and res["ok"] is (status == "passed")
    if status == "stale":
        assert "2.4-2.4835 GHz" in row["detail"] and "re-run the gate" in row["detail"]


def test_a_pass_on_a_clipped_sweep_is_stale(tmp_path):
    res = _recorded(_fake_pcb(tmp_path), coverage={"band_clipped_by_sweep": True})
    assert res["antennas"][0]["status"] == "stale" and res["ok"] is False


@pytest.mark.parametrize("bar, easy", [(-6.0, False), (-10.0, False), (-3.0, True)])
def test_fab_names_the_bar_and_warns_of_an_easy_one(tmp_path, bar, easy):
    """A PASS at -3 dB read as the PASS at the gate's own bar."""
    res = _recorded(_fake_pcb(tmp_path), thresholds={"s11_max_db": bar})
    assert res["ok"] is True and f"(bar {bar:g} dB)" in res["antennas"][0]["detail"]
    assert any("easier than" in w for w in res["warnings"]) is easy


@pytest.mark.parametrize("band", [83.5e6, [2.44e9], ["2.4e9", "2.4835e9"], [2.4e9, None],
                                  [2.4e9, 2.4e9], [0, 2.4e9], [], "2.4-2.4835 GHz"])
def test_a_band_that_is_no_band_costs_its_own_antenna_only(tmp_path, band):
    """A TypeError lost every antenna's row, and one number read as a band covered."""
    pcb = _fake_pcb(tmp_path)
    for ref in ("E1", "E2"):
        ag.write_verdict_sidecar(pcb, {**_report(pcb), "antenna_ref": ref})
    res = ag.check_antenna_verdicts(pcb, [{"ref": "E1", "f0_hz": F0, "band_hz": band},
                                          {"ref": "E2", "f0_hz": F0, "band_hz": BLE}])
    bad, good = res["antennas"]
    assert res["ok"] is False and bad["status"] == "stale" and good["status"] == "passed"
    assert "band_hz" in bad["detail"] and any("band_hz" in w for w in res["warnings"])


def _match_row(tmp_path, *swaps, **kw):
    """A PASS behind the board's match, then the board's hash brought up to date
    after ``swaps``: as a refill re-stamps it, or an older record that graded the
    hidden property."""
    pcb = tmp_path / "m.kicad_pcb"
    shutil.copy(MATCHED, pcb)
    assert _gate_matched(pcb, **kw)["passed"] is not None
    side = ag.verdict_path_for(pcb)
    doc = json.loads(side.read_text())
    _matched(tmp_path, *swaps)
    doc["antennas"]["AE1"].update(
        passed=True, reasons=[], pcb_sha256=ag.pcb_sha256(pcb),
        loss_model=FR4)
    side.write_text(json.dumps(doc))
    return ag.check_antenna_verdicts(pcb, [{"ref": "AE1", "f0_hz": F5}])["antennas"][0]


def test_a_pass_behind_the_boards_own_match_stands(tmp_path, solve):
    row = _match_row(tmp_path)
    assert row["status"] == "passed", row["detail"]


def test_a_pass_behind_another_match_is_stale(tmp_path, solve):
    row = _match_row(tmp_path, _value("3nH", "8.2nH"))
    assert row["status"] == "stale" and "8.2nH" in row["detail"] and "3nH" in row["detail"]


@pytest.mark.parametrize(("matching", "swaps", "status", "said"), [
    ("0.51 pF series, 3 nH shunt", (), "passed", "graded behind the caller's match"),
    ("0.51 pF series, 3 nH shunt", (_value("3nH", "8.2nH"),), "stale",
     "graded 0.51pF series, 3nH shunt, the board carries 0.51pF series, 8.2nH shunt"),
    (None, (), "stale", "graded no match, the board carries 0.51pF series, 3nH shunt"),
])
def test_a_pass_with_a_callers_match_or_none_answers_for_the_board_that_carries_it(
        tmp_path, solve, matching, swaps, status, said):
    """The board's own match was read only for a PASS graded behind it."""
    row = _match_row(tmp_path, *swaps, matching=matching)
    assert row["status"] == status and said in row["detail"], row["detail"]


JUMPER = ('(footprint "t:P" (layer "F.Cu") (at 20 8) (property "Reference" "R9") '
          '(property "Value" "0R") '
          '(pad "1" smd rect (at 1 0) (size 0.6 0.6) (layers "F.Cu") (net 3 "RF_IN")) '
          '(pad "2" smd rect (at 2 0) (size 0.6 0.6) (layers "F.Cu") (net 7 "RF_RADIO")))')


@pytest.mark.parametrize(("si", "more", "status"), [
    (3e-9, "", "passed"), (3e-9, JUMPER, "passed"), (3.3e-9, "", "stale")])
def test_a_callers_match_stands_when_the_untagged_parts_are_that_network(
        tmp_path, si, more, status):
    """Fab called it stale, and running the gate again gave the same."""
    text = MATCHED.read_text().replace('"Antenna_Match_Of" "AE1"', '"Note" "AE1"')
    pcb = tmp_path / "hand.kicad_pcb"
    pcb.write_text(f"{text.rstrip()[:-1]}{more})")
    ag.write_verdict_sidecar(pcb, {
        **_report(pcb), "antenna_ref": "AE1", "loss_model": FR4, "match": "lumped",
        "lumped_match": {"source": "caller", "elements": [
            {"role": "series", "kind": "C", "value_si": 5.1e-13, "label": "0.51 pF"},
            {"role": "shunt", "kind": "L", "value_si": si, "label": "L"}]}})
    fab = ag.check_antenna_verdicts(pcb, [{"ref": "AE1"}])
    assert fab["antennas"][0]["status"] == status
    assert any("Antenna_Match_Of" in w for w in fab["warnings"])


def test_a_callers_match_on_parts_with_no_tag_says_how_to_tag_them(tmp_path, solve):
    text = MATCHED.read_text().replace('"Antenna_Match_Of" "AE1"', '"Note" "AE1"')
    pcb = tmp_path / "hand.kicad_pcb"
    pcb.write_text(text)
    ag.write_verdict_sidecar(pcb, {
        **_report(pcb), "antenna_ref": "AE1", "loss_model": FR4, "match": "lumped",
        "lumped_match": {"source": "caller", "elements": [
            {"role": "series", "kind": "C", "value_si": 5.1e-13, "label": "0.51 pF"}]}})
    [row] = ag.check_antenna_verdicts(pcb, [{"ref": "AE1"}])["antennas"]
    assert row["status"] == "stale" and "the board carries no match" in row["detail"]
    assert all(w in row["detail"] for w in ("Antenna_Match_Of", "Antenna_Match_Role", "C1"))


def test_a_record_that_does_not_say_which_match_it_graded_keeps_its_status(tmp_path):
    pcb = _matched(tmp_path)
    ag.write_verdict_sidecar(pcb, {**_report(pcb), "antenna_ref": "AE1", "loss_model": FR4})
    assert ag.check_antenna_verdicts(pcb, [{"ref": "AE1"}])["ok"] is True


def test_a_pass_behind_a_match_that_cannot_be_read_is_stale(tmp_path, solve):
    row = _match_row(tmp_path, ('"Antenna_Match_Role" "series"', '"Antenna_Match_Role" "?"'))
    assert row["status"] == "stale" and "cannot be graded" in row["detail"]
