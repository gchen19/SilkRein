"""#596 — what a run, a limit and an assumed number may and may not say.

Each figure is held to a hand calculation, or to the waveform it was read from. The tests that
need ngspice are marked; the others work on waveforms made here.
"""
from __future__ import annotations

import math
import shutil
from hashlib import sha256

import numpy as np
import pytest
from silkroute.analysis import simulation, spice_models
from silkroute.analysis.spice_compare import compare as cmp
from silkroute.analysis.spice_compare import figures, overlay, ranking, result, rows
from silkroute.analysis.spice_compare.benches import Times, plan, read_bench
from silkroute.analysis.spice_compare.waveform import Steady

needs_ngspice = pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not on PATH")

LDO = {"kind": "ldo", "vin_v": 3.6, "vout_v": 3.3, "load_low_a": 1e-3, "load_high_a": 0.2,
       "cout_f": 4.7e-6, "cout_esr_ohm": 0, "load_edge_s": 1e-8}
PASS = {"crossover_hz": 2e4, "loop_zero_hz": 2e3, "dropout_v": 0.1, "dropout_current_a": 0.2,
        "output_current_limit_a": 0.5, "quiescent_current_a": 20e-6}
BUCK = {"kind": "buck", "vin_v": 3.6, "vout_v": 1.8, "load_low_a": 0.01, "load_high_a": 0.5,
        "l_h": 2.2e-6, "cout_f": 10e-6, "cout_esr_ohm": 0, "l_dcr_ohm": 0,
        "settle_s": 2e-4, "high_s": 1e-4, "recover_s": 1e-4}
FSW = 2.25e6
SWITCH = {"switching_frequency_hz": FSW, "rds_on_high_ohm": 0.1, "rds_on_low_ohm": 0.1,
          "peak_current_limit_a": 1.5, "light_load_peak_a": 0.25, "quiescent_current_a": 0,
          "crossover_hz": 2e5, "loop_zero_hz": 2e4, "slope_compensation_a_per_s": 6e5}
OPAMP = {"kind": "opamp", "vcc_v": 5, "vee_v": 0, "input_low_v": 1, "input_high_v": 2}


def _one(bench, parameters, out, **more):
    res = cmp.compare_candidates(bench, [{"name": "PART", "parameters": parameters,
                                          "source": "datasheet", **more}], out_dir=out)
    return res["rows"][0], res


def _value(row, key):
    return row["metrics"][key]["value"]


def _wave(row):
    """``(time, output)`` of the whole run, from the file the row names."""
    data = np.loadtxt(row["files"]["waveform"], skiprows=1)
    return data[:, 0], data[:, 1]


# --- a run that is over too soon --------------------------------------------

@pytest.mark.parametrize("ripple", [0.0, 0.002])
@pytest.mark.parametrize("band", [1, 2, 5])
@pytest.mark.parametrize("taus", [1, 2, 3, 4])
def test_a_run_of_a_few_time_constants_is_not_settled(taus, band, ripple):
    """1 V to 2 V with 1 ms; after four time constants 18 mV are still to come."""
    t = np.linspace(0, 1e-3 * (1 + taus), 20_001)
    y = 2 - np.exp(-np.maximum(t - 1e-3, 0) / 1e-3) + ripple * np.sin(2 * math.pi * 1e5 * t)
    got = result._after_step(t, y, 1e-3, band)
    assert got["settling"]["value"] is None and got["overshoot_v"]["value"] is None
    assert "still moves" in got["settling"]["reason"] and got["level_after_v"] is None


@pytest.mark.parametrize("taus, band", [(8, 1), (8, 2), (6, 5), (30, 1)])
def test_a_run_that_is_long_enough_gives_the_closed_form(taus, band):
    t = np.linspace(0, 1e-3 * (1 + taus), 40_001)
    y = 2 - np.exp(-np.maximum(t - 1e-3, 0) / 1e-3)
    got = result._after_step(t, y, 1e-3, band)
    assert got["settling"]["value"] == pytest.approx(1e-3 * math.log(100 / band), rel=0.03)
    assert got["overshoot_v"]["value"] < 2e-3


@needs_ngspice
def test_a_short_rc_run_says_so_in_a_warning(tmp_path):
    deck = tmp_path / "rc.cir"
    deck.write_text("* rc\nV1 in 0 PULSE(1 2 1m 1n 1n 1 2)\nR1 in out 1k\nC1 out 0 1u\n.end\n")
    raw = simulation.simulate(deck, {"kind": "tran", "step_s": 1e-5, "stop_s": 4e-3},
                              probes=["out"], out_dir=tmp_path / "o")
    out = result.summarize(raw, step_at_s=1e-3, settle_band_pct=1, stop_s=4e-3)
    assert out["metrics"]["out"]["after_step"]["settling"]["value"] is None
    assert any(w.startswith("out:") and "longer run" in w for w in out["warnings"])


@needs_ngspice
def test_a_measurement_without_a_value_is_named(tmp_path):
    deck = tmp_path / "rc.cir"
    deck.write_text("* rc\nV1 in 0 PULSE(0 1 1u 1n 1n 1 2)\nR1 in out 1k\nC1 out 0 1n\n"
                    ".meas tran vmax MAX v(out)\n.meas tran t9 WHEN v(out)=5\n"
                    ".meas tran twice PARAM='t9*2'\n.end\n")
    raw = simulation.simulate(deck, {"kind": "tran", "step_s": 1e-8, "stop_s": 1e-5},
                              probes=["out"], out_dir=tmp_path / "o")
    out = result.summarize(raw)
    assert set(out["measured"]) == {"vmax"}
    assert out["measured_failed"] == ["t9", "twice"]
    assert any("t9, twice" in w for w in out["warnings"])


# --- a regulator outside what it can do -------------------------------------

@needs_ngspice
def test_an_output_that_stays_high_after_the_load_falls_did_not_settle(tmp_path):
    row, res = _one({**LDO, "load_low_a": 0}, PASS, tmp_path)
    settling = row["metrics"]["settling_s"]
    assert settling["value"] is None and settling["after"] == "load fall"
    level = _wave(row)[1][-1]
    assert level > 1.03 * 3.3 and f"{level:.3g}"[:4] in settling["reason"]
    assert any("PART" in w and "does not come back" in w for w in res["warnings"])
    assert res["complete"] is False


@needs_ngspice
def test_a_given_dropout_that_the_bench_does_not_leave_is_outside_the_limits(tmp_path):
    bench = {**LDO, "vin_v": 3.35}
    p = {**PASS, "dropout_v": 0.06, "dropout_current_a": 0.1}      # 120 mV at 0.2 A
    row, _ = _one(bench, p, tmp_path)
    assert row["status"] == "outside_limits" and row["metrics"] is None
    assert "leaves 50 mV" in row["reasons"][0] and "takes 120 mV" in row["reasons"][0]
    enough, _ = _one({**bench, "vin_v": 3.43}, p, tmp_path)
    assert enough["status"] == "ok"


@needs_ngspice
@pytest.mark.parametrize("vin", [3.4, 3.35])
def test_a_part_does_not_fail_on_a_dropout_nobody_gave(tmp_path, vin):
    p = {k: v for k, v in PASS.items() if "dropout" not in k}
    row, res = _one({**LDO, "vin_v": vin}, p, tmp_path)
    assert row["status"] == "not_known" and row["metrics"] is None
    # the assumed 0.2 V at 0.2 A is what the output is short of the input
    assert f"{vin - 0.2:.4g} V on average" in row["reasons"][0]
    assert "dropout_v 0.2 V" in row["reasons"][1]
    assert "dropout_v" not in row["not_checked"]
    assert any("PART" in w and "dropout_v 0.2 V" in w for w in res["warnings"])


@needs_ngspice
def test_a_given_current_limit_below_the_load_is_a_plain_failure(tmp_path):
    p = {k: v for k, v in PASS.items() if "dropout" not in k} | {"output_current_limit_a": 0.15}
    row, _ = _one(LDO, p, tmp_path)
    assert row["status"] == "no_regulation"
    # 50 mA short for the whole load phase, whatever the dropout is
    assert not any("dropout" in r for r in row["reasons"])


@needs_ngspice
def test_a_pass_current_at_its_limit_is_named(tmp_path):
    row, res = _one(LDO, {**PASS, "output_current_limit_a": 0.21}, tmp_path)
    assert row["status"] == "ok"
    assert any("PART" in w and "output_current_limit_a (0.21 A)" in w for w in res["warnings"])


@needs_ngspice
def test_the_longest_duty_cycle_is_set_by_the_shortest_off_time(tmp_path):
    # 200 ns of each microsecond off: at most 0.8 * 2.1 V, less 10 mohm * 0.5 A
    p = {**SWITCH, "switching_frequency_hz": 1e6, "min_off_time_s": 200e-9,
         "rds_on_high_ohm": 0.01, "rds_on_low_ohm": 0.01, "crossover_hz": 1e5,
         "loop_zero_hz": 1e4, "peak_current_limit_a": 3}
    row, _ = _one({**BUCK, "vin_v": 2.1}, p, tmp_path, mode="forced_pwm")
    assert row["status"] == "no_regulation"
    level = float(row["reasons"][0].split("the output is ")[1].split()[0])
    assert level == pytest.approx(0.8 * 2.1 - 0.005, abs=0.01)
    unknown, _ = _one({**BUCK, "vin_v": 2.1}, {k: v for k, v in p.items() if "rds" not in k} | {
        "min_off_time_s": 150e-9}, tmp_path, mode="forced_pwm")
    assert unknown["status"] == "not_known" and "rds_on_high_ohm 0.1 ohm" in unknown["reasons"][1]


@needs_ngspice
def test_an_inductor_current_at_its_limit_is_named(tmp_path):
    # 0.5 A and half of the 0.18 A ripple: 0.59 A in the steady state, more after the step
    row, res = _one(BUCK, {**SWITCH, "peak_current_limit_a": 0.62}, tmp_path, mode="forced_pwm")
    assert row["status"] == "ok"
    assert any("met peak_current_limit_a (0.62 A)" in w for w in res["warnings"])


def _flat(bench, levels):
    """The waves of an LDO that sits at three levels."""
    b = read_bench(bench)
    times = Times(1e-3, 2e-3, 3e-3, 1e-6, 0.0)
    t = np.linspace(0, 3e-3, 3001)
    out = np.select([t <= 1e-3, t <= 2e-3], levels[:2], levels[2])
    amps = np.where((t > 1e-3) & (t <= 2e-3), 0.2, 1e-3)
    return b, times, {"time": t, "out": out, "vcap": out, "iload": amps, "iin": amps}


@pytest.mark.parametrize("levels, said", [
    ((3.5, 3.3, 3.3), "before the step"), ((3.3, 3.1, 3.3), "at the high load")])
def test_regulation_is_asked_at_both_loads(levels, said):
    with pytest.raises(rows.Failed, match=said) as caught:
        rows.converter_metrics(*_flat(LDO, levels), None)
    assert caught.value.status == "no_regulation"


def test_a_level_outside_the_band_after_the_load_falls_has_no_settling_time():
    good = rows.converter_metrics(*_flat(LDO, (3.3, 3.29, 3.3)), None)
    assert good["settling_s"]["value"] is not None
    bad = rows.converter_metrics(*_flat(LDO, (3.3, 3.29, 3.5)), None)
    assert bad["settling_s"]["value"] is None and "3.5 V" in bad["settling_s"]["reason"]


def test_a_waveform_that_ends_early_is_no_run():
    probes = ["out"]
    times = Times(1e-3, 2e-3, 3e-3, 1e-6, 0.0)
    t = np.linspace(0, 2.9e-3, 100)
    with pytest.raises(rows.Failed, match="ended at 2900 us of 3000 us") as caught:
        rows.waves_of({"time_s": t, "data": {"out": t}}, probes, times)
    assert caught.value.status == "stopped_early"


def test_a_vendor_part_is_read_only_after_half_of_its_settling_time():
    b = read_bench(LDO)
    times = plan(b, [None])[0]
    assert times.ready == pytest.approx(times.step / 2)
    t = np.linspace(0, times.end, 6001)
    # off until its own start is over at 0.6 of the settling time
    out = np.where(t < 0.6 * times.step, 0.0, 3.3)
    amps = np.where((t >= times.step) & (t < times.back), 0.2, 1e-3)
    waves = {"time": t, "out": out, "vcap": out, "iload": amps, "iin": amps}
    assert rows.converter_metrics(b, times, waves, None)["droop_v"]["value"] == pytest.approx(0)


# --- losses, resistances and the start --------------------------------------

@needs_ngspice
def test_each_loss_takes_its_share_of_the_efficiency(tmp_path):
    """0.9 W out; the ripple current is 0.18 A."""
    amps2 = 0.5 ** 2 + ((3.6 - 1.8) * 0.5 / (2.2e-6 * FSW)) ** 2 / 12
    for bench, more, ohm, extra in (
            (BUCK, {}, 0.1, 0.0),
            (BUCK, {"switching_charge_c": 5e-9}, 0.1, 5e-9 * 3.6 * FSW),      # 40 mW
            ({**BUCK, "l_dcr_ohm": 0.15}, {}, 0.25, 0.0)):
        row, _ = _one(bench, {**SWITCH, **more}, tmp_path, mode="forced_pwm")
        assert _value(row, "efficiency_high_load") == pytest.approx(
            0.9 / (0.9 + ohm * amps2 + extra), abs=0.003)


@needs_ngspice
def test_the_resistance_of_the_output_capacitor_shows_at_the_edge(tmp_path):
    row, _ = _one({**LDO, "cout_esr_ohm": 0.1}, PASS, tmp_path)
    t, y = _wave(row)
    step = row["times_s"]["step_up"]
    drop = np.interp(step, t, y) - np.interp(step + 1e-8, t, y)
    # 0.1 ohm * 0.199 A, less what the loop's gain of 2 pi * 20 kHz * 4.7 uF A/V gives back at
    # once; and 0.2 mV from the charge that left during the edge
    hand = 0.1 * 0.199 / (1 + 0.1 * 2 * math.pi * 2e4 * 4.7e-6) + 0.5e-8 * 0.199 / 4.7e-6
    assert drop == pytest.approx(hand, rel=0.02)
    assert _value(row, "droop_v") >= drop


@needs_ngspice
def test_the_start_is_read_from_the_waveform(tmp_path):
    p = {**PASS, "soft_start_s": 1e-3}
    row, _ = _one({**LDO, "startup": True}, p, tmp_path)
    # the ramp enters the 3 % band at 0.97 of its length; the loop lags by some us
    assert _value(row, "startup_time_s") == pytest.approx(0.97e-3, rel=0.02)
    t, y = _wave(row)
    before = t < row["times_s"]["step_up"]
    # against the mean of the steady part, which is 3.3 V within 0.3 mV
    assert _value(row, "startup_overshoot_v") == pytest.approx(y[before].max() - 3.3, abs=3e-4)
    assert _value(row, "startup_overshoot_v") > 0.005


# --- the op-amp -------------------------------------------------------------

@needs_ngspice
def test_an_op_amp_gives_no_more_than_its_limit_current(tmp_path):
    bench = {**OPAMP, "input_low_v": 0.5, "vref_v": 0, "load_ohm": 100}
    row, _ = _one(bench, {"gbw_hz": 1e6, "output_current_limit_a": 0.01}, tmp_path)
    assert row["status"] == "outside_limits" and "0.01 A" in row["reasons"][0]
    assert _wave(row)[1].max() == pytest.approx(0.01 * 100, rel=0.02)     # not the 2 V asked for


def test_an_inverting_stage_overshoots_downwards():
    b = read_bench({**OPAMP, "configuration": "inverting", "vref_v": 2.5})
    times = Times(1e-4, 2e-4, 3e-4, 1e-7, 0.0)
    t = np.linspace(0, 3e-4, 30_001)
    # 4 V to 3 V: 60 mV below it at first, and 10 mV above 4 V on the way back
    out = np.select([t < 1e-4, t < 1.1e-4, t < 2e-4, t < 2.1e-4], [4.0, 2.94, 3.0, 4.01], 4.0)
    waves = {"time": t, "out": out, "icc": out * 0, "iload": out * 0}
    assert rows.opamp_metrics(b, times, waves, None)["overshoot_v"]["value"] == \
        pytest.approx(0.06, abs=1e-6)


@pytest.mark.parametrize("key, bad, said, good", [
    ("common_mode_from_vcc_v", 1.5, "-1.5 means", (-1.5, 0, 0.1)),
    ("common_mode_from_vee_v", -1.5, "1.5 means", (1.5, 0, -0.1, -0.5))])
def test_an_input_range_with_the_sign_the_wrong_way_round_is_refused(key, bad, said, good):
    b = read_bench(OPAMP)
    with pytest.raises(ValueError, match=f"{key}.*{said}"):
        cmp.read_candidate(b, {"name": "A", "parameters": {key: bad}}, 0)
    for value in good:
        assert cmp.read_candidate(b, {"name": "A", "parameters": {key: value}}, 0).values[
            key] == value
    vendor = {"name": "A", "parameters": {key: bad}, "model": {
        "lib_path": "/x.lib", "nodes": {"a": "INP", "b": "INN", "c": "VCC", "d": "OUT",
                                        "e": "VEE"}}}
    with pytest.raises(ValueError, match=said):
        cmp.read_candidate(b, vendor, 0)


# --- which figures hang on an assumed number --------------------------------

#: What a run differs by without any cause: the place of the step in a clock cycle.
_NOISE = 0.04


@needs_ngspice
@pytest.mark.parametrize("bench, mode, tries", [
    (BUCK, "pulse_skipping", {"light_load_peak_a": 0.5, "loop_zero_hz": 4,
                              "slope_compensation_a_per_s": 2, "crossover_hz": 0.5}),
    (BUCK, "forced_pwm", {"slope_compensation_a_per_s": 2, "switching_frequency_hz": 2,
                          "rds_on_high_ohm": 3}),
    ({**LDO, "startup": True}, None, {"loop_zero_hz": 0.5, "crossover_hz": 0.5,
                                      "quiescent_current_a": 50, "soft_start_s": 2}),
    ({**OPAMP, "load_f": 1e-9}, None, {"gbw_hz": 0.5, "phase_margin_deg": 0.75,
                                       "output_resistance_ohm": 5}),
])
def test_a_figure_that_moves_with_an_assumed_number_names_it(tmp_path, bench, mode, tries):
    more = {"mode": mode} if mode else {}
    base, _ = _one(bench, {}, tmp_path, **more)
    assumed = {a["parameter"]: a for a in base["assumed"]}
    taken = {k: a["value"] for k, a in assumed.items() if a["value"] is not None
             and k != "switching_charge_c"}
    for key, factor in tries.items():
        # every other number stays, whatever it was worked out from
        row, _ = _one(bench, {**taken, key: taken[key] * factor}, tmp_path, **more)
        assert row["status"] == "ok", row["reasons"]
        moved = {k for k, m in row["metrics"].items() if m["value"] is not None
                 and (was := _value(base, k)) is not None
                 and abs(m["value"] - was) > max(_NOISE * max(abs(was), abs(m["value"])), 5e-5
                                                 if k.endswith("_v") else 0)}
        assert moved, key
        named = {k for k, m in base["metrics"].items() if key in m["assumed"]}
        assert moved <= named, f"{key} moves {moved - named}"
        assert all(base["metrics"][k]["fidelity"] == "generic" for k in moved)


def test_the_slew_rate_hangs_on_the_slew_limit_alone_where_that_sets_it():
    b = read_bench(OPAMP)
    # 1 V at 10 MHz asks for 63 V/us
    slow = cmp.read_candidate(b, {"name": "A", "parameters": {
        "gbw_hz": 1e7, "slew_v_per_s": 1e6}}, 0).values.assumed["phase_margin_deg"]
    fast = cmp.read_candidate(b, {"name": "A", "parameters": {
        "gbw_hz": 1e7, "slew_v_per_s": 4e7}}, 0).values.assumed["phase_margin_deg"]
    assert "slew_rate_v_per_s" not in slow["decides"]
    assert "slew_rate_v_per_s" in fast["decides"] and "overshoot_v" in slow["decides"]


# --- the file that ran ------------------------------------------------------

LIB = "* written for this test\n.subckt ACME VIN OUT\nR1 VIN OUT {}\n.ends\n"


@needs_ngspice
def test_a_library_that_is_not_there_is_not_replaced_by_a_kept_one(monkeypatch, tmp_path):
    monkeypatch.setattr(spice_models, "DEFAULT_MODEL_CACHE", tmp_path / "cache")
    lib = tmp_path / "acme.lib"
    lib.write_text(LIB.format(1))
    bench = {**LDO, "settle_s": 1e-4, "high_s": 1e-4, "recover_s": 1e-4}
    model = {"subckt": "ACME", "nodes": {"VIN": "VIN", "OUT": "OUT"}}
    first, _ = _one(bench, {}, tmp_path / "a", mpn="ACME-1", model={**model,
                                                                    "lib_path": str(lib)})
    assert first["status"] != "model_failed"
    data = lib.read_bytes()
    assert first["library"]["sha256"] == sha256(data).hexdigest()
    assert first["library"]["origin"] == str(lib)
    gone = str(tmp_path / "other.lib")
    second, _ = _one(bench, {}, tmp_path / "b", mpn="ACME-1", model={**model, "lib_path": gone})
    assert second["status"] == "model_failed" and second["metrics"] is None
    assert "other.lib does not exist" in second["reasons"][0]
    assert "library" not in second
    with pytest.raises(ValueError, match="does not exist"):
        spice_models.fetch_vendor_model("ACME-1", lib_path=gone, cache_dir=tmp_path / "cache")


# --- ripple and rank --------------------------------------------------------

class _Cycles:
    count = 20


def _ripple(one, whole):
    return figures.ripple(Steady(0.0, 1.0, mean=1.2, ripple=whole, cycle_ripple=one,
                                 cycles=_Cycles()))


def test_periods_that_differ_are_ranked_by_what_the_output_does():
    even, uneven = _ripple(9.06e-3, 10.96e-3), _ripple(5.46e-3, 14.97e-3)
    assert even["value"] == 9.06e-3 and "note" not in even
    assert uneven["value"] == 14.97e-3 and uneven["per_period_v"] == 5.46e-3
    table = [{"name": n, "metrics": {"ripple_high_load_v": {**m, "fidelity": "from_datasheet"}}}
             for n, m in (("skips some", uneven), ("even", even))]
    order = ranking.rank(table, 1.2)["by_metric"]["ripple_high_load_v"][0]["order"]
    assert [r["name"] for r in order] == ["even", "skips some"]
    cell = overlay._cell({**uneven, "fidelity": "from_datasheet", "assumed": []})
    assert "one period has 5.46 mV" in cell
    row = {"name": "PART", "status": "ok", "not_checked": [], "fidelity": "from_datasheet",
           "metrics": {"ripple_high_load_v": uneven}}
    assert any("PART: ripple_high_load_v" in w and "5.46 mV" in w
               for w in cmp._warnings(None, [], [row]))


def test_what_the_solver_cannot_tell_apart_is_a_tie():
    def order(metric, values, level=5.0):
        table = [{"name": n, "metrics": {metric: {"value": v, "fidelity": "vendor"}}}
                 for n, v in values.items()]
        got = ranking.rank(table, level)["by_metric"][metric][0]["order"]
        back = ranking.rank(table[::-1], level)["by_metric"][metric][0]["order"]
        assert got == back
        return {r["name"]: r["rank"] for r in got}

    assert order("overshoot_v", {"a": 0.0, "b": 4.4e-16, "c": 0.02}) == {"a": 1, "b": 1, "c": 3}
    assert order("overshoot_v", {"a": 0.0, "b": 1e-3}) == {"a": 1, "b": 2}
    assert order("settling_s", {"a": 0.0, "b": 1e-6}) == {"a": 1, "b": 2}
    assert order("settling_s", {"a": 0.0, "b": 1e-12}) == {"a": 1, "b": 1}
    assert order("efficiency_low_load", {"a": 0.90, "b": 0.85}) == {"a": 1, "b": 2}
