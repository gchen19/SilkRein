"""#596 — why an output is not where it belongs, and what a slow ripple or no load may say.

A failure that the given numbers make certain is never laid on an assumed one, and one that
only an assumed number makes is never called a failure. The limits are worked out by hand.
"""
from __future__ import annotations

import shutil

import numpy as np
import pytest
from silkroute.analysis.spice_compare import compare as cmp
from silkroute.analysis.spice_compare import linear, result, rows, switchers
from silkroute.analysis.spice_compare.benches import Times, read_bench

needs_ngspice = pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not on PATH")

LDO = {"kind": "ldo", "vin_v": 3.4, "vout_v": 3.3, "load_low_a": 0.01, "load_high_a": 0.3,
       "cout_f": 1e-6}
BUCK = {"kind": "buck", "vin_v": 3.4, "vout_v": 3.3, "load_low_a": 0.05, "load_high_a": 1,
        "l_h": 2.2e-6, "cout_f": 22e-6, "l_dcr_ohm": 0}
BOOST = {"kind": "boost", "vin_v": 1.8, "vout_v": 5, "load_low_a": 0.02, "load_high_a": 0.7,
         "l_h": 2.2e-6, "cout_f": 22e-6, "l_dcr_ohm": 0}
LOW, HIGH = frozenset({"low"}), frozenset({"high"})
SPACE = {"settle_s": 2e-4, "high_s": 2e-4, "recover_s": 1e-4}


def _numbers(bench, **given):
    b = read_bench(bench)
    c = cmp.read_candidate(b, {"name": "PART", "parameters": given}, 0)
    return c.numbers, b.numbers()


def _row(bench, out, mode=None, **given):
    more = {"mode": mode} if mode else {}
    return cmp.compare_candidates(bench, [{"name": "PART", "parameters": given, **more}],
                                  out_dir=out)["rows"][0]


# --- certain from what was given --------------------------------------------

def test_a_bucks_given_resistance_can_be_reason_enough():
    # at 100 % duty 3.4 V - 0.25 ohm * 1 A = 3.15 V; the band ends at 3.201 V
    why = switchers.certain(*_numbers(BUCK, rds_on_high_ohm=0.25, peak_current_limit_a=3))
    assert "at most 3.15 V at 1 A" in why
    # the bench's own resistance counts, an assumed one does not
    assert "3.13 V" in switchers.certain(*_numbers({**BUCK, "l_dcr_ohm": 0.02},
                                                   rds_on_high_ohm=0.25))
    assert switchers.certain(*_numbers(BUCK, rds_on_high_ohm=0.19)) is None
    assert switchers.certain(*_numbers(BUCK)) is None


def test_a_given_off_time_takes_its_share_only_with_a_given_frequency():
    # 10 % of the period off: 0.9 * 3.4 V = 3.06 V
    assert "3.06 V" in switchers.certain(*_numbers(BUCK, min_off_time_s=100e-9,
                                                   switching_frequency_hz=1e6))
    # with no frequency given, a slower clock would do
    p, b = _numbers(BUCK, min_off_time_s=100e-9, rds_on_high_ohm=0.01, rds_on_low_ohm=0.01)
    assert switchers.certain(p, b) is None
    assert switchers.suspects(p, b, {"il": np.array([1.2])}, LOW) == ["switching_frequency_hz"]


def test_a_boost_passes_no_more_than_its_resistance_lets_it():
    # 1.8 V squared over 4 * 0.25 ohm = 3.24 W, and 3.5 W are asked for
    both = {"rds_on_high_ohm": 0.25, "rds_on_low_ohm": 0.25}
    assert f"at most {3.24 / 0.7:.4g} V" in switchers.certain(*_numbers(BOOST, **both))
    assert switchers.certain(*_numbers({**BOOST, "load_high_a": 0.6}, **both)) is None
    # 1.9 A in at 1.8 V are 3.42 W, less 1.9 A squared * 0.05 ohm in the switches
    most = (1.9 * 1.8 - 1.9 ** 2 * 0.05) / 0.7
    assert f"at most {most:.4g} V" in switchers.certain(*_numbers(
        BOOST, rds_on_high_ohm=0.05, rds_on_low_ohm=0.05, peak_current_limit_a=1.9))
    # 0.5 A through the rectifier cost 0.1 ohm more of it than through the switch
    b = {**BOOST, "load_high_a": 0.5}
    lift = 1.8 - (0.5 - 0.4) * 0.5
    assert f"at most {lift ** 2 / (4 * 0.4) / 0.5:.4g} V" in switchers.certain(*_numbers(
        b, rds_on_high_ohm=0.5, rds_on_low_ohm=0.4))


def test_a_given_current_limit_below_the_load_is_reason_enough():
    p, b = _numbers(LDO, output_current_limit_a=0.25)
    assert "0.25 A is below the load of 0.3 A" in linear.certain(p, b)
    assert linear.certain(*_numbers(LDO, output_current_limit_a=0.3)) is None
    assert linear.certain(*_numbers(LDO)) is None
    assert "0.9 A is below the load of 1 A" in switchers.certain(
        *_numbers(BUCK, peak_current_limit_a=0.9))


@needs_ngspice
@pytest.mark.parametrize("bench, given, level", [
    (BUCK, {"switching_frequency_hz": 1e6, "rds_on_high_ohm": 0.25, "rds_on_low_ohm": 0.1,
            "peak_current_limit_a": 3}, "3.15 V"),
    (BOOST, {"switching_frequency_hz": 1e6, "rds_on_high_ohm": 0.25, "rds_on_low_ohm": 0.25},
     "4.629 V"),
    (LDO, {"output_current_limit_a": 0.25}, "below the load of 0.3 A")])
def test_a_certain_failure_is_not_laid_on_an_assumed_number(tmp_path, bench, given, level):
    row = _row({**bench, **SPACE}, tmp_path, **given)
    assert row["status"] == "no_regulation"
    assert level in row["reasons"][-1]
    assert not any("assumed" in r for r in row["reasons"])


# --- what an assumed number can explain -------------------------------------

def test_a_number_is_blamed_only_for_the_side_it_can_move_the_output_to():
    """48 V to 1.2 V at 10 uH: the shortest pulse of 50 ns reaches 0.234 A, and the pulse of
    the ripple's height, 0.117 A, is within it."""
    b = {**BUCK, "vin_v": 48, "vout_v": 1.2, "l_h": 10e-6}
    p, n = _numbers(b, switching_frequency_hz=1e6)
    waves = {"il": np.array([p["peak_current_limit_a"]])}
    assert switchers.suspects(p, n, waves, HIGH) == ["min_on_time_s"]
    assert switchers.suspects(p, n, waves, LOW) == ["peak_current_limit_a"]
    p, n = _numbers(b, switching_frequency_hz=1e6, min_on_time_s=10e-9)
    assert switchers.suspects(p, n, waves, HIGH) == ["light_load_peak_a"]
    # what sets the pulse was given: that is reason enough
    p, n = _numbers(b, switching_frequency_hz=1e6, min_on_time_s=100e-9)
    assert switchers.suspects(p, n, waves, HIGH) == []
    p, n = _numbers(LDO)
    assert linear.suspects(p, n, {"iin": np.array([9.0])}, HIGH) == []
    assert linear.suspects(p, n, {"iin": np.array([9.0])}, LOW) == [
        "dropout_v", "output_current_limit_a"]


def test_an_assumed_resistance_that_starves_a_boost_is_named():
    # 0.1 ohm assumed twice: 8.1 W at most, and 9 W are asked for
    p, b = _numbers({**BOOST, "load_high_a": 1.8}, switching_frequency_hz=1e6,
                    peak_current_limit_a=20)
    assert switchers.certain(p, b) is None
    named = switchers.suspects(p, b, {"il": np.array([9.0])}, LOW)
    assert {"rds_on_high_ohm", "rds_on_low_ohm"} <= set(named)


@needs_ngspice
def test_an_assumed_on_time_that_lifts_the_output_is_named(tmp_path):
    # each 50 ns pulse brings 2.9 A into 1 uH, which is 3.6 uC for the 10 uF: 0.36 V
    b = {**BUCK, **SPACE, "vin_v": 60, "vout_v": 1.2, "l_h": 1e-6, "cout_f": 10e-6,
         "load_high_a": 0.5}
    row = _row(b, tmp_path, "forced_pwm", switching_frequency_hz=1e6, rds_on_high_ohm=0.1,
               rds_on_low_ohm=0.1)
    assert row["status"] == "not_known"
    assert "min_on_time_s 5e-08 s" in row["reasons"][-1]
    assert "peak_current" not in row["reasons"][-1] and "rds_on" not in row["reasons"][-1]


def test_a_failure_with_no_other_cause_says_that_its_loop_is_assumed():
    p, _ = _numbers(BUCK, switching_frequency_hz=1e6)
    found = rows.on_assumptions(rows.Failed("no_regulation", ["low"], LOW), None, [], p)
    assert found.status == "no_regulation" and "crossover_hz" in found.reasons[-1]
    other = rows.on_assumptions(rows.Failed("stopped_early", ["x"]), None, [], p)
    assert other.reasons == ["x"]


# --- which figures hang on it -----------------------------------------------

def _decides(bench, key, **given):
    p, _ = _numbers(bench, **given)
    return set(p.assumed[key]["decides"])


def test_an_assumed_shortest_time_near_the_duty_cycle_decides_the_ripple():
    wide = {**BUCK, "vin_v": 24, "vout_v": 1.2, "l_h": 4.7e-6}       # 50 ns of a microsecond
    seen = {"ripple_high_load_v", "ripple_low_load_v", "efficiency_high_load", "droop_v"}
    assert seen <= _decides(wide, "min_on_time_s", switching_frequency_hz=1e6)
    assert not _decides(wide, "min_on_time_s", switching_frequency_hz=1e5)
    assert not _decides({**wide, "vout_v": 5}, "min_on_time_s", switching_frequency_hz=1e6)
    # 29 ns are left of the period here
    assert seen <= _decides(BUCK, "min_off_time_s", switching_frequency_hz=1e6)


def test_an_assumed_light_load_pulse_near_the_peak_decides_the_ripple_at_full_load():
    b = {**BUCK, "vin_v": 24, "vout_v": 1.2, "load_high_a": 0.5}
    seen = {"ripple_high_load_v", "efficiency_high_load"}
    # 1.14 A of ripple at 1 uH, against a peak of 1.07 A; 0.11 A at 10 uH
    assert seen <= _decides({**b, "l_h": 1e-6}, "light_load_peak_a", switching_frequency_hz=1e6)
    assert not seen & _decides({**b, "l_h": 10e-6}, "light_load_peak_a",
                               switching_frequency_hz=1e6)


def test_an_assumed_dropout_near_the_headroom_decides_the_transient():
    seen = {"droop_v", "settling_s", "efficiency_high_load"}
    assert seen <= _decides({**LDO, "vin_v": 3.6}, "dropout_v")      # 0.3 V left, 0.2 V assumed
    assert not seen & _decides({**LDO, "vin_v": 5}, "dropout_v")


@needs_ngspice
def test_a_ripple_that_hangs_on_an_assumed_on_time_is_generic(tmp_path):
    b = {**BUCK, **SPACE, "vin_v": 24, "vout_v": 1.2, "l_h": 4.7e-6, "cout_f": 44e-6}
    row = _row(b, tmp_path, "forced_pwm", switching_frequency_hz=1e6, rds_on_high_ohm=0.1,
               rds_on_low_ohm=0.1)
    ripple = row["metrics"]["ripple_high_load_v"]
    assert (ripple["fidelity"], "min_on_time_s" in ripple["assumed"]) == ("generic", True)


# --- no load ----------------------------------------------------------------

@needs_ngspice
def test_no_load_has_no_efficiency_and_no_rank(tmp_path):
    full = {"dropout_v": 0.25, "dropout_current_a": 0.3, "output_current_limit_a": 0.5,
            "crossover_hz": 2e5, "loop_zero_hz": 2e4}
    b = {**LDO, "vin_v": 5, "load_low_a": 0, "cout_f": 2.2e-6}
    r = cmp.compare_candidates(b, [{"name": n, "parameters": {**full, "quiescent_current_a": i}}
                                   for n, i in (("a", 50e-6), ("b", 5e-6))], out_dir=tmp_path)
    for row in r["rows"]:
        low = row["metrics"]["efficiency_low_load"]
        assert low["value"] is None and "takes no energy" in low["reason"]
        assert row["metrics"]["efficiency_high_load"]["value"] == pytest.approx(0.66, abs=0.01)
    assert not any(g.get("order") for g in r["ranking"]["by_metric"].get(
        "efficiency_low_load", []))


# --- a slow ripple ----------------------------------------------------------

def _dip(hertz, end=200e-6, ripple=0.02, drift=0.0):
    """3.3 V with a triangle on it, 100 mV down at 50 us and back at 60 us."""
    t = np.linspace(0, end, 40_001)
    y = 3.3 + np.interp(t, [0, 50e-6, 50.1e-6, 60e-6, end], [0, 0, -0.1, 0, drift])
    return t, y + ripple * (2 * np.abs((t * hertz) % 1 - 0.5) - 0.5)


@pytest.mark.parametrize("hertz", [29e3, 41e3, 47.3e3, 55e3, 65e3, 93e3, 500e3])
def test_a_settled_output_with_a_slow_ripple_is_settled(hertz):
    got = result._after_step(*_dip(hertz), 50e-6, 1.0)
    assert got["level_after_v"] == pytest.approx(3.3, abs=2e-4)
    # within 33 mV, 10 mV of it ripple: back between 23 % and 43 % of the 9.9 us
    assert 5.5e-6 < got["settling"]["value"] < 7.8e-6


def test_a_slow_ripple_on_an_output_that_moves_is_not_settled():
    got = result._after_step(*_dip(47.3e3, drift=0.05), 50e-6, 1.0)
    assert got["level_after_v"] is None and got["settling"]["value"] is None


@pytest.mark.parametrize("hertz", [13e3, 20e3])
def test_too_few_periods_of_a_ripple_are_the_reason_given(hertz):
    got = result._after_step(*_dip(hertz), 50e-6, 1.0)
    assert got["settling"]["value"] is None
    assert "too few periods" in got["settling"]["reason"]
    assert "still moves at the end" not in got["settling"]["reason"]
    t, y = _dip(hertz)
    out = result.summarize({"ok": True, "kind": "tran", "time_s": list(t),
                            "data": {"out": list(y)}}, step_at_s=50e-6)
    assert any("out:" in w and "too few periods" in w and "longer run" in w
               for w in out["warnings"])


def test_an_output_that_creeps_on_at_one_rate_has_no_end_in_sight():
    # 0.8 % of the 0.5 V step in each tenth: under a tenth of the 10 % band, and never less
    t = np.linspace(0, 1e-3, 20_001)
    y = 1 + np.interp(t, [0, 1e-4, 1.1e-4, 1e-3], [0, 0, 0.5, 0.54])
    got = result._after_step(t, y, 1e-4, 10)
    assert got["level_after_v"] is None and "still moves" in got["settling"]["reason"]


def test_the_sides_of_a_miss_are_told_apart():
    b = read_bench({**LDO, "vin_v": 5})
    times = Times(1e-3, 2e-3, 3e-3, 1e-6, 0.0)
    t = np.linspace(0, 3e-3, 3001)
    for level, side in ((3.0, LOW), (3.6, HIGH)):
        out = np.full(t.size, level)
        waves = {"time": t, "out": out, "vcap": out, "iload": out * 0, "iin": out * 0}
        with pytest.raises(rows.Failed) as caught:
            rows.converter_metrics(b, times, waves, None)
        assert caught.value.sides == side
