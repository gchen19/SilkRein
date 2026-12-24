"""An op-amp that is outside its limits because of what the bench assumes (#726)."""
from __future__ import annotations

import shutil

import pytest
from silkrein.analysis.spice_compare import compare as cmp
from silkrein.analysis.spice_compare import opamp
from silkrein.analysis.spice_compare.benches import read_bench
from silkrein.server.tools.spice import spice_compare_candidates

needs_ngspice = pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not on PATH")

#: A low-side current sense: 5 to 50 mV across a shunt to ground, amplified 50 times.
SENSE = {"kind": "opamp", "vcc_v": 3.0, "vee_v": 0, "input_low_v": 0.005, "input_high_v": 0.05,
         "gain": 50, "load_ohm": 10e3, "load_f": 100e-12}
PART = {"gbw_hz": 5e6, "slew_v_per_s": 2e6, "phase_margin_deg": 60, "supply_min_v": 1.8,
        "common_mode_from_vcc_v": 0, "output_high_from_vcc_v": -0.05}


def _run(bench, tmp_path, *parts):
    return cmp.compare_candidates(bench, [
        {"name": f"P{n}", "source": "datasheet", "parameters": {**PART, **p}}
        for n, p in enumerate(parts or [{}])], out_dir=tmp_path / "out")


def _assumed(res, key):
    return next(a for a in res["bench"]["assumed"] if a["parameter"] == key)


@needs_ngspice
def test_a_ground_referenced_circuit_names_the_reference_that_was_assumed(tmp_path):
    res = _run(SENSE, tmp_path, {}, {"gbw_hz": 4e5, "slew_v_per_s": 2e5})
    for row in res["rows"]:
        assert row["status"] == "not_known" and row["metrics"] is None
        assert row["reasons"][0].startswith("output reaches 0 V")
        assert "vref_v 1.5 V" in row["reasons"][1] and "give vref_v 0" in row["reasons"][1]
    assert set(_assumed(res, "vref_v")["decides"]) >= {"overshoot_v", "settling_s"}
    assert _assumed(res, "feedback_ohm")["decides"] == []
    assert any("P0" in w and "vref_v 1.5 V" in w for w in res["warnings"])


@needs_ngspice
def test_a_failure_that_no_reference_prevents_is_still_one(tmp_path):
    # 45 mV times 100 are 4.5 V, more than the supply; then a reference that is given
    for bench, more in (({**SENSE, "gain": 100}, {}), ({**SENSE, "vref_v": 1.5}, {})):
        res = _run(bench, tmp_path, more)
        [row] = res["rows"]
        assert row["status"] == "outside_limits"
        assert not any("assumes" in r for r in row["reasons"])
    # the input is below the range whatever the reference is; the output is not
    res = _run(SENSE, tmp_path, {"common_mode_from_vee_v": 0.1})
    [row] = res["rows"]
    assert row["status"] == "outside_limits" and len(row["reasons"]) == 3
    assert "vref_v 1.5 V" in row["reasons"][-1] and "not all of them" in row["reasons"][-1]
    assert _assumed(res, "vref_v")["decides"] == []


@needs_ngspice
def test_one_part_outside_does_not_mark_the_figures_of_another(tmp_path):
    # 1 V to 2 V, and 1.5 mA at the most: the first part cannot give it from mid supply
    bench = {"kind": "opamp", "vcc_v": 5, "vee_v": 0, "input_low_v": 1, "input_high_v": 2,
             "load_ohm": 1e3}
    res = _run(bench, tmp_path, {"output_current_limit_a": 1.2e-3}, {})
    weak, good = res["rows"]
    assert weak["status"] == "not_known" and "vref_v 2.5 V" in weak["reasons"][-1]
    assert good["status"] == "ok"
    assert not any("bench.vref_v" in m["assumed"] for m in good["metrics"].values())
    assert _assumed(res, "vref_v")["decides"]


def _numbers(bench, **parameters):
    b = read_bench(bench)
    c = cmp.read_candidate(b, {"name": "A", "parameters": {**PART, **parameters}}, 0)
    return c.values, b.numbers(), b.values.assumed


def test_the_reference_that_would_do_lies_between_the_rails():
    # 2 V to 3 V times 10 between 0 and 5 V would take a reference of 2.78 V and one of 2.22 V
    b = {"kind": "opamp", "vcc_v": 5, "vee_v": 0, "input_low_v": 2, "input_high_v": 3}
    assert opamp.hangs_on(*_numbers({**b, "gain": 10})) == ([], False)
    # 2.6 V to 2.9 V times 10: from 2.67 to 2.88 V, and 2.5 V is assumed
    b |= {"input_low_v": 2.6, "input_high_v": 2.9}
    assert opamp.hangs_on(*_numbers({**b, "gain": 10})) == (["vref_v"], True)
    # below ground, with a gain of 2, only a reference below ground would do
    b |= {"vcc_v": 5, "input_low_v": -1, "input_high_v": -0.5}
    assert opamp.hangs_on(*_numbers({**b, "gain": 2})) == ([], False)


def test_an_inverting_stage_has_its_input_at_the_reference():
    # the inputs work up to VCC - 3.5 V = 1.5 V, and the reference is assumed at 2.5 V
    b = {"kind": "opamp", "vcc_v": 5, "vee_v": 0, "configuration": "inverting",
         "input_low_v": 0.5, "input_high_v": 1, "gain": 1}
    part = {"common_mode_from_vcc_v": -3.5}
    assert opamp.hangs_on(*_numbers(b, **part)) == (["vref_v"], True)
    assert opamp.hangs_on(*_numbers({**b, "vref_v": 2.5}, **part)) == ([], False)


@pytest.mark.parametrize("given, limit, names", [
    ({"vref_v": 0}, 1e-4, ["load_ohm"]),                    # 2 V across the assumed 10 kohm
    ({"vref_v": 0, "load_ohm": 1e6}, 1e-4, []),             # 2 uA: nothing is broken
    ({"vref_v": 0, "load_ohm": 1e3}, 1e-3, [])])            # 2 mA, by numbers that are given
def test_a_load_that_was_assumed_is_named(given, limit, names):
    b = {"kind": "opamp", "vcc_v": 5, "vee_v": 0, "input_low_v": 1, "input_high_v": 2,
         "gain": 1, **given}
    keys, _ = opamp.hangs_on(*_numbers(b, output_current_limit_a=limit))
    assert keys == names


def test_the_tool_says_when_to_give_the_reference():
    said = " ".join(spice_compare_candidates.__doc__.split())
    assert "``vref_v``" in said and "give 0 for a circuit referenced to ground" in said
