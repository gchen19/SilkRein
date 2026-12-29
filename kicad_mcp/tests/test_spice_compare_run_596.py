"""#596 — candidates through ngspice, checked against figures worked out by hand.

Every margin is stated where it is used. The hand calculations are the textbook ones: inductor
ripple into an ideal capacitor, conduction loss, the charge of one pulse, and the closed form of
a second-order loop. Figures of a waveform made in Python are in test_spice_compare_596.py.
"""
from __future__ import annotations

import asyncio
import json
import math
import shutil
from pathlib import Path

import numpy as np
import pytest
from silkrein.analysis import spice_models
from silkrein.analysis.spice_compare import compare as cmp
from silkrein.analysis.spice_compare import curves, switchers
from silkrein.analysis.spice_compare.benches import read_bench
from silkrein.server import server

pytestmark = pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not on PATH")

VIN, VOUT, LOW, HIGH, IND, COUT = 3.6, 1.8, 0.01, 0.5, 2.2e-6, 10e-6
#: No resistance in the capacitor: then the ripple is dI/(8 f C) and nothing else.
BUCK = {"kind": "buck", "vin_v": VIN, "vout_v": VOUT, "load_low_a": LOW, "load_high_a": HIGH,
        "l_h": IND, "cout_f": COUT, "cout_esr_ohm": 0, "l_dcr_ohm": 0}
FSW = 2.25e6
P = {"switching_frequency_hz": FSW, "rds_on_high_ohm": 0.10, "rds_on_low_ohm": 0.07,
     "peak_current_limit_a": 1.5, "light_load_peak_a": 0.25, "quiescent_current_a": 20e-6,
     "switching_charge_c": 0, "crossover_hz": 2e5, "loop_zero_hz": 2e4,
     "slope_compensation_a_per_s": 0.75 * VOUT / IND}
LDO = {"kind": "ldo", "vin_v": 3.6, "vout_v": 3.3, "load_low_a": 1e-3, "load_high_a": 0.2,
       "cout_f": 4.7e-6, "cout_esr_ohm": 0, "load_edge_s": 1e-8}


def _call(name, args):
    out = asyncio.run(server.mcp.call_tool(name, args))
    if isinstance(out, tuple):
        return out[1].get("result", out[1])
    return json.loads(out[0].text)


def _values(row):
    return {k: m["value"] for k, m in row["metrics"].items()}


@pytest.fixture(scope="module")
def bucks(tmp_path_factory):
    """Two parameter sets through one bench: the first item of the issue's done-when."""
    out = tmp_path_factory.mktemp("bucks")
    slow = {**P, "switching_frequency_hz": 1e6, "crossover_hz": 1e5, "loop_zero_hz": 1e4,
            "rds_on_high_ohm": 0.25, "rds_on_low_ohm": 0.2}
    return cmp.compare_candidates(BUCK, [
        {"name": "skips", "parameters": P, "mode": "pulse_skipping", "source": "datasheet"},
        {"name": "forced", "parameters": P, "mode": "forced_pwm", "source": "datasheet"},
        {"name": "slow", "parameters": slow, "mode": "forced_pwm", "source": "datasheet"},
    ], out_dir=out)


def _ripple_a(hz):
    return (VIN - VOUT) * (VOUT / VIN) / (IND * hz)


@pytest.mark.parametrize("name, hz, r_on", [("forced", FSW, 0.085), ("slow", 1e6, 0.225)])
def test_two_parameter_sets_match_the_hand_calculation(bucks, name, hz, r_on):
    row = next(r for r in bucks["rows"] if r["name"] == name)
    got = _values(row)
    assert row["status"] == "ok" and row["fidelity"] == "from_datasheet"
    # frequency: the clock, within 0.5 %
    assert got["switching_frequency_high_load_hz"] == pytest.approx(hz, rel=0.005)
    # ripple: dI / (8 f C), within 5 %
    hand = _ripple_a(hz) / (8 * hz * COUT)
    assert got["ripple_high_load_v"] == pytest.approx(hand, rel=0.05)
    assert got["ripple_low_load_v"] == pytest.approx(hand, rel=0.05)     # forced PWM: the same
    # efficiency: conduction loss at half duty and the quiescent current, within 0.3 points
    for load, key in ((HIGH, "efficiency_high_load"), (LOW, "efficiency_low_load")):
        loss = r_on * (load ** 2 + _ripple_a(hz) ** 2 / 12) + 20e-6 * VIN
        assert got[key] == pytest.approx(VOUT * load / (VOUT * load + loss), abs=0.003)


def test_a_part_that_skips_pulses_matches_the_charge_of_one_pulse(bucks):
    row = next(r for r in bucks["rows"] if r["name"] == "skips")
    got = _values(row)
    long = 2 * IND * 0.25 / VOUT                    # up and down at the same 1.8 V
    charge = 0.5 * 0.25 * long
    # each pulse pays for the time to the next, within 3 %
    assert got["switching_frequency_low_load_hz"] == pytest.approx(LOW / charge, rel=0.03)
    # the part of the triangle above the load current goes into the capacitor, within 5 %
    assert got["ripple_low_load_v"] == pytest.approx(
        charge * (1 - LOW / 0.25) ** 2 / COUT, rel=0.05)
    assert row["metrics"]["switching_frequency_low_load_hz"]["pulses_skipped"] is True
    assert got["switching_frequency_high_load_hz"] == pytest.approx(FSW, rel=0.005)
    forced = _values(next(r for r in bucks["rows"] if r["name"] == "forced"))
    assert got["efficiency_low_load"] > forced["efficiency_low_load"]


def test_the_result_is_small_and_every_point_is_on_disk(bucks):
    assert curves.json_size(bucks) < 100_000
    for row in bucks["rows"]:
        assert row["curve"]["reduced"] and row["curve"]["of"] > 10_000
        full = np.loadtxt(row["files"]["waveform"], skiprows=1)
        assert len(full) >= row["curve"]["of"]
        # the shortened curve has the lowest and the highest point of the whole run
        assert min(row["curve"]["out_v"]) == pytest.approx(full[:, 1].min(), rel=1e-6)
        assert max(row["curve"]["out_v"]) == pytest.approx(full[:, 1].max(), rel=1e-6)
    assert json.loads(Path(bucks["files"]["comparison"]).read_text())["rows"]
    assert Path(bucks["files"]["overlay"]).read_text().count("<svg") == 4


def test_each_part_has_its_own_deck_with_its_own_numbers(bucks):
    decks = {r["name"]: Path(r["files"]["deck"]) for r in bucks["rows"]}
    assert len({p.parent for p in decks.values()}) == 3
    text = {n: p.read_text() for n, p in decks.items()}
    assert text["slow"] != text["forced"] != text["skips"]
    for t in text.values():
        assert t.lower().count(".subckt silkrein_buck") == 1


def test_the_order_of_the_candidates_changes_nothing(tmp_path):
    bench = {**LDO, "settle_s": 1e-4, "high_s": 2e-4, "recover_s": 1e-3}
    cands = [{"name": n, "source": "datasheet", "parameters": {
        "crossover_hz": f, "dropout_v": 0.1, "dropout_current_a": 0.2}}
        for n, f in (("a", 5e4), ("b", 1e5), ("c", 2e5))]
    one = cmp.compare_candidates(bench, cands, out_dir=tmp_path)
    two = cmp.compare_candidates(bench, cands[::-1], out_dir=tmp_path)
    alone = cmp.compare_candidates(bench, cands[1:2], out_dir=tmp_path)
    figures = [{r["name"]: r["metrics"] for r in res["rows"]} for res in (one, two, alone)]
    assert figures[0] == figures[1]
    assert figures[2]["b"] == figures[0]["b"]              # nor does the company it is in
    assert one["ranking"] == two["ranking"]
    assert one["files"]["folder"] != two["files"]["folder"]


def test_a_boost_matches_the_hand_calculation(tmp_path):
    bench = {"kind": "boost", "vin_v": 3.3, "vout_v": 5, "load_low_a": 0.05,
             "load_high_a": 0.4, "l_h": 2.2e-6, "cout_f": 22e-6, "cout_esr_ohm": 0,
             "l_dcr_ohm": 0}
    row = cmp.compare_candidates(bench, [{"name": "A", "mode": "forced_pwm", "parameters": {
        "switching_frequency_hz": 1.5e6, "rds_on_high_ohm": 0.08, "rds_on_low_ohm": 0.08,
        "quiescent_current_a": 0, "peak_current_limit_a": 2}}], out_dir=tmp_path)["rows"][0]
    got = _values(row)
    duty = 1 - 3.3 / 5
    # the capacitor feeds the load while the low switch is on, within 5 %
    assert got["ripple_high_load_v"] == pytest.approx(0.4 * duty / (1.5e6 * 22e-6), rel=0.05)
    # conduction loss of the inductor current, within 0.3 points
    amps, wave = 0.4 / (1 - duty), 3.3 * duty / (2.2e-6 * 1.5e6)
    loss = 0.08 * (amps ** 2 + wave ** 2 / 12)
    assert got["efficiency_high_load"] == pytest.approx(2 / (2 + loss), abs=0.003)


def test_an_ldo_step_follows_the_closed_form_of_its_loop(tmp_path):
    p = {"crossover_hz": 5e4, "loop_zero_hz": 5e3, "dropout_v": 0.15,
         "dropout_current_a": 0.2, "quiescent_current_a": 100e-6, "output_current_limit_a": 0.5}
    row = cmp.compare_candidates(LDO, [{"name": "A", "parameters": p, "source": "datasheet"}],
                                 out_dir=tmp_path)["rows"][0]
    got = _values(row)
    wc, wz, amps = 2 * math.pi * 5e4, 2 * math.pi * 5e3, 0.199
    root = math.sqrt(wc ** 2 / 4 - wc * wz)
    fast, slow = wc / 2 + root, wc / 2 - root
    t = np.linspace(0, 1e-3, 200_001)
    v = amps / 4.7e-6 * (np.exp(-slow * t) - np.exp(-fast * t)) / (fast - slow)
    assert got["droop_v"] == pytest.approx(v.max(), rel=0.02)              # within 2 %
    # after the load falls the pass device is off and 1 mA empties the capacitor, within 3 %
    hand = t[v.argmax()] + (v.max() - 0.033) * 4.7e-6 / 1e-3
    assert row["metrics"]["settling_s"]["after"] == "load fall"
    assert got["settling_s"] == pytest.approx(hand, rel=0.03)
    assert got["efficiency_high_load"] == pytest.approx(3.3 * 0.2 / (3.6 * 0.2001), abs=0.001)
    assert got["ripple_high_load_v"] is None and "does not switch" in row["metrics"][
        "ripple_high_load_v"]["reason"]


def test_an_op_amp_step_follows_its_second_order_form(tmp_path):
    bench = {"kind": "opamp", "vcc_v": 3.3, "vee_v": 0, "input_low_v": 1.6,
             "input_high_v": 1.7}
    row = cmp.compare_candidates(bench, [{"name": "A", "parameters": {
        "gbw_hz": 1e6, "phase_margin_deg": 60}}], out_dir=tmp_path)["rows"][0]
    # two poles with 60 degrees left at the crossover, where the loop gain is 1
    k = math.tan(math.radians(30))
    zeta = 0.5 / math.sqrt(k * math.sqrt(1 + k * k))
    hand = 0.1 * math.exp(-math.pi * zeta / math.sqrt(1 - zeta ** 2))
    assert row["metrics"]["overshoot_v"]["value"] == pytest.approx(hand, rel=0.03)  # 3 %


def test_an_op_amp_slews_at_its_rate(tmp_path):
    bench = {"kind": "opamp", "vcc_v": 5, "vee_v": 0, "input_low_v": 1, "input_high_v": 4}
    p = {"gbw_hz": 1e7, "slew_v_per_s": 1e6, "supply_current_a": 1e-4}
    row = cmp.compare_candidates(bench, [{"name": "A", "parameters": p}],
                                 out_dir=tmp_path)["rows"][0]
    got = _values(row)
    assert got["slew_rate_v_per_s"] == pytest.approx(1e6, rel=0.01)        # within 1 %
    assert got["supply_current_a"] == pytest.approx(1e-4, rel=0.01)


# --- rows without figures ---------------------------------------------------

def test_an_op_amp_at_half_its_supply_minimum_is_flagged_and_gives_no_figures(tmp_path):
    bench = {"kind": "opamp", "vcc_v": 0.9, "vee_v": 0, "input_low_v": 0.3,
             "input_high_v": 0.5}
    res = _call("spice_compare_candidates", {
        "bench": bench, "out_dir": str(tmp_path), "candidates": [
            {"name": "needs1V8", "parameters": {"gbw_hz": 1e6, "supply_min_v": 1.8}},
            {"name": "runs", "parameters": {"gbw_hz": 1e6, "supply_min_v": 0.8}}]})
    low, good = res["rows"]
    assert low["status"] == "outside_limits" and low["metrics"] is None
    assert low["reasons"] == ["supply of 0.9 V is below the minimum of 1.8 V"]
    assert "curve" not in low
    assert good["status"] == "ok"
    assert res["complete"] is False
    assert any("needs1V8" in w and "1.8 V" in w for w in res["warnings"])


def test_an_op_amp_that_cannot_reach_its_output_gives_no_figures(tmp_path):
    bench = {"kind": "opamp", "vcc_v": 3.3, "vee_v": 0, "input_low_v": 1, "input_high_v": 3.25}
    row = cmp.compare_candidates(bench, [{"name": "A", "parameters": {
        "output_high_from_vcc_v": -0.2}}], out_dir=tmp_path)["rows"][0]
    assert row["status"] == "outside_limits" and row["metrics"] is None
    assert "output reaches 3.1 V" in row["reasons"][0]


def test_a_part_too_weak_for_the_load_has_no_figures(tmp_path):
    res = cmp.compare_candidates(BUCK, [
        {"name": "weak", "parameters": {**P, "peak_current_limit_a": 0.4}}], out_dir=tmp_path)
    row = res["rows"][0]
    assert row["status"] == "no_regulation" and row["metrics"] is None
    assert "never reaches regulation at the high load" in row["reasons"][0]
    assert res["ok"] is False


def test_a_run_that_takes_too_long_has_no_figures(tmp_path):
    row = cmp.compare_candidates(BUCK, [{"name": "A", "parameters": P}], out_dir=tmp_path,
                                 timeout_s=0.05)["rows"][0]
    assert row["status"] == "timeout" and row["metrics"] is None
    assert "timeout_s" in row["reasons"][0]


def test_a_rating_is_checked_before_the_run(tmp_path):
    row = cmp.compare_candidates(BUCK, [{"name": "A", "parameters": {
        **P, "vin_max_v": 3.3, "load_max_a": 0.3}}], out_dir=tmp_path)["rows"][0]
    assert row["status"] == "outside_limits"
    assert len(row["reasons"]) == 2 and "deck" not in row["files"]


# --- vendor models ----------------------------------------------------------

@pytest.fixture
def cache(monkeypatch, tmp_path):
    monkeypatch.setattr(spice_models, "DEFAULT_MODEL_CACHE", tmp_path / "cache")
    return tmp_path


def _library(folder, name, body=None):
    """A library written here: this repository's own buck under another name."""
    if body is None:
        b = read_bench(BUCK)
        c = cmp.read_candidate(b, {"name": "x", "parameters": P, "mode": "forced_pwm"}, 0)
        body = "\n".join(switchers.subckt("buck", name, c.numbers, b.numbers(),
                                          mode="forced_pwm"))
    path = folder / f"{name}.lib"
    path.write_text(f"* written for this test\n{body}\n")
    return str(path)


def test_a_model_file_gives_the_figures_of_the_same_circuit(cache):
    lib = _library(cache, "ACMEBUCK")
    head = next(ln for ln in Path(lib).read_text().splitlines()
                if ln.lower().startswith(".subckt")).split()
    bench = {**BUCK, "settle_s": 0.2e-3, "high_s": 0.1e-3, "recover_s": 0.1e-3}
    res = cmp.compare_candidates(bench, [
        {"name": "file", "mpn": "ACME-1", "model": {
            "lib_path": lib, "nodes": dict(zip(head[2:], ("VIN", "SW", "OUT"), strict=True))}},
        {"name": "ours", "parameters": P, "mode": "forced_pwm", "source": "datasheet"},
    ], out_dir=cache / "out")
    file, ours = res["rows"]
    assert file["status"] == "ok", file["reasons"]
    assert (file["fidelity"], ours["fidelity"]) == ("user_supplied", "from_datasheet")
    assert "user-supplied model" in Path(res["files"]["overlay"]).read_text()
    a, b = _values(file), _values(ours)
    assert a["ripple_high_load_v"] == pytest.approx(b["ripple_high_load_v"], rel=0.05)
    assert a["efficiency_high_load"] == pytest.approx(b["efficiency_high_load"], abs=0.003)
    assert a["droop_v"] == pytest.approx(b["droop_v"], rel=0.05)
    assert any("different fidelity" in w for w in res["warnings"])
    for groups in res["ranking"]["by_metric"].values():
        assert all("order" not in g for g in groups)


@pytest.mark.parametrize("body, said", [
    (".subckt BAD VIN SW OUT\nXq VIN OUT NOSUCHPART\n.ends", ""),
    (".subckt BAD VIN SW OUT\nR1 VIN OUT 1\n.ends\nV9 out 0 1.8", "outside any .subckt"),
])
def test_a_library_that_does_not_load_fails_its_own_row_only(cache, body, said):
    lib = _library(cache, "BAD", body)
    res = cmp.compare_candidates(LDO, [
        {"name": "broken", "mpn": f"BAD-{len(body)}", "model": {
            "lib_path": lib, "nodes": {"VIN": "VIN", "SW": "SW", "OUT": "OUT"}}},
        {"name": "ours", "parameters": {}}], out_dir=cache / "out")
    broken, ours = res["rows"]
    assert broken["status"] == "model_failed" and broken["metrics"] is None
    assert said in broken["reasons"][0] and broken["reasons"][0]
    assert ours["status"] == "ok"


def test_out_dir_and_a_library_stay_in_the_workspace(monkeypatch, tmp_path):
    from silkrein.core import workspace
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(workspace.ENV_VAR, str(root))
    part = {"name": "A", "parameters": P}
    inside = _call("spice_compare_candidates", {
        "bench": BUCK, "candidates": [part], "out_dir": "runs"})
    assert Path(inside["files"]["folder"]).is_relative_to(root)
    for args in ({"out_dir": "/etc/runs", "candidates": [part]},
                 {"out_dir": "runs", "candidates": [
                     {"name": "A", "model": {"lib_path": "/etc/passwd", "nodes": {"a": "VIN"}}}]},
                 {"out_dir": "runs", "candidates": [
                     {"name": "A", "model": {"url": "file:///etc/passwd",
                                             "nodes": {"a": "VIN"}}}]}):
        got = _call("spice_compare_candidates", {"bench": BUCK, **args})
        assert got["ok"] is False and "rows" not in got
