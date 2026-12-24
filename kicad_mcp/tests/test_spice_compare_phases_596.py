"""#596 — a run that is too short, a limit met on the way only, and pulses at the edge.

What the tool made up, or a phase that ends too soon, is no failure of the part. The figures
are worked out by hand where they are used.
"""
from __future__ import annotations

import shutil
from pathlib import Path, PureWindowsPath

import numpy as np
import pytest
from silkrein.analysis import spice_models
from silkrein.analysis.spice_compare import compare as cmp
from silkrein.analysis.spice_compare import opamp, rows, switchers
from silkrein.analysis.spice_compare.benches import Times, plan, read_bench

needs_ngspice = pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not on PATH")

LOW = frozenset({"low"})
SPACE = {"settle_s": 2e-4, "high_s": 2e-4, "recover_s": 1e-4}


def _numbers(bench, **given):
    b = read_bench(bench)
    return cmp.read_candidate(b, {"name": "PART", "parameters": given}, 0).numbers, b


def _row(bench, out, mode=None, **given):
    more = {"mode": mode} if mode else {}
    return cmp.compare_candidates(bench, [{"name": "PART", "parameters": given, **more}],
                                  out_dir=out)["rows"][0]


# --- a given current limit beside an assumed resistance ---------------------

BOOST = {"kind": "boost", "vin_v": 1.8, "vout_v": 5, "load_low_a": 0.05, "load_high_a": 1,
         "l_h": 2.2e-6, "cout_f": 44e-6, "l_dcr_ohm": 0}
AT = {"switching_frequency_hz": 1e6, "min_on_time_s": 5e-8, "min_off_time_s": 5e-8}


@pytest.mark.parametrize("limit", [3.2, 3.4, 3.6])
def test_a_limit_that_only_assumed_resistances_make_too_low_is_not_a_failure(limit):
    # 5 W need 2.78 A from 1.8 V, and 0.26 A of ripple go on top: 3.04 A without a loss. With
    # 0.1 ohm on the way 1.8 V * i - 0.1 ohm * i^2 = 5 W needs 3.43 A, and 3.7 A at the peak
    p, b = _numbers(BOOST, **AT, peak_current_limit_a=limit)
    at_limit = {"il": np.array([limit])}
    assert switchers.certain(p, b.numbers()) is None
    assert switchers.suspects(p, b.numbers(), at_limit, LOW) == [
        "rds_on_high_ohm", "rds_on_low_ohm"]
    # given ones are no assumption
    p, b = _numbers(BOOST, **AT, peak_current_limit_a=limit, rds_on_high_ohm=0.1,
                    rds_on_low_ohm=0.1)
    assert switchers.suspects(p, b.numbers(), at_limit, LOW) == []


def test_a_limit_too_low_for_any_resistance_is_not_laid_on_one():
    # 4.85 V at 1 A, the end of the band, are 2.69 A from 1.8 V
    p, b = _numbers(BOOST, **AT, peak_current_limit_a=2.65)
    assert switchers.certain(p, b.numbers())
    # between the mean and the peak that the load takes: the ripple alone meets the limit
    p, b = _numbers(BOOST, **AT, peak_current_limit_a=2.85)
    assert switchers.suspects(p, b.numbers(), {"il": np.array([2.85])}, LOW) == []


# --- still on its way when the phase ends -----------------------------------

FLAT = {"kind": "ldo", "vin_v": 5, "vout_v": 3.3, "load_low_a": 0.01, "load_high_a": 0.3,
        "cout_f": 1e-6}


def _judged(high, suspects=(), p=None, **more):
    """What is said of an output that has the shape ``high(x)``, x from 0 to 1, in the second
    half of the high load, and its level before."""
    b = read_bench(FLAT)
    t = np.linspace(0, 4, 40001)
    out = np.full(t.size, 3.3)
    part = (t >= 1.5) & (t <= 2)
    out[part] = high((t[part] - 1.5) / 0.5)
    times = Times(step=1, back=2, end=4, max_step=1e-4, **more)
    with pytest.raises(rows.Failed) as found:
        rows._regulated(b, t, out, None, times)
    return rows.on_assumptions(found.value, None, list(suspects), p)


def test_an_output_that_still_rises_is_a_run_that_is_too_short():
    said = _judged(lambda x: 3.3 - 0.6 * np.exp(-x))
    assert said.status == "too_short"
    assert "has not reached regulation at the high load" in said.reasons[0]
    assert "give a longer high_s" in said.reasons[-1]
    # in the band at the end, and not on average
    assert _judged(lambda x: 3.3 - 0.6 * np.exp(-4 * x)).status == "too_short"


@pytest.mark.parametrize("high", [
    lambda x: np.full(x.shape, 2.9),                                    # stays there
    lambda x: 3.1 - 0.2 * np.exp(-3 * x),                               # ends at 3.1 V
    lambda x: 2.9 - 0.1 * x,                                            # goes away
    lambda x: 2.9 + 0.05 * np.sin(2 * np.pi * 20 * x),                  # ripple alone
    lambda x: 2.9 + 1e-4 * x])                                          # as good as at rest
def test_an_output_that_will_not_get_there_is_a_failure(high):
    said = _judged(high)
    assert said.status == "no_regulation"
    assert "never reaches" in said.reasons[0]


SHORT = {"short": frozenset({"high_s"})}


@pytest.mark.parametrize("fall", [
    lambda x: 2.9 + 0.2 * (1 - x) ** 2,                 # the trough is where the phase ends
    lambda x: 2.9 + 0.2 * (1.3 - x) ** 2,               # or somewhat later
    lambda x: 2.9 + 0.2 * (0.5 - x) ** 2])              # or earlier
def test_an_output_that_ends_in_the_trough_of_the_step_says_nothing_yet(fall):
    said = _judged(fall)
    assert said.status == "too_short"
    assert "give a longer high_s" in said.reasons[-1]


@pytest.mark.parametrize("high", [
    lambda x: 2.9 - 0.1 * x,                            # the loop has not begun to act
    lambda x: 2.9 + 0.01 * x])
def test_in_a_phase_shorter_than_the_loop_needs_any_movement_counts(high):
    assert _judged(high, **SHORT).status == "too_short"
    assert _judged(high).status == "no_regulation"


def test_an_output_that_rests_is_a_failure_in_a_short_phase_too():
    for high in (lambda x: np.full(x.shape, 2.9),
                 lambda x: 2.9 + 0.05 * np.sin(2 * np.pi * 20 * x)):
        assert _judged(high, **SHORT).status == "no_regulation"


def test_a_fall_beside_an_assumed_number_names_both():
    p, _ = _numbers(FLAT)
    said = _judged(lambda x: 2.9 + 0.2 * (1 - x) ** 2, ["dropout_v"], p)
    assert said.status == "not_known"
    assert "dropout_v" in said.reasons[1]
    assert "longer high_s" in said.reasons[-1]
    # one that comes nearer needs time alone
    assert _judged(lambda x: 3.3 - 0.6 * np.exp(-x), ["dropout_v"], p).status == "too_short"


def test_a_given_time_is_short_against_what_the_part_needs():
    # 16 / (2 pi 2 kHz) = 1.27 ms for a buck and 24 / (2 pi 2 kHz) = 1.91 ms for an LDO
    ldo = {"crossover_hz": 2e4, "loop_zero_hz": 2e3}
    for high_s, short in ((None, False), (1.8e-3, True), (2e-3, False)):
        p, b = _numbers({**FLAT, **({"high_s": high_s} if high_s else {})}, **ldo)
        assert ("high_s" in plan(b, [p])[0].short) is short
    p, b = _numbers({**FLAT, "settle_s": 1e-5}, **ldo)
    assert plan(b, [p])[0].short == {"settle_s"}


HEALTHY = {
    "buck": ({"kind": "buck", "vin_v": 12, "vout_v": 3.3, "load_low_a": 0.1, "load_high_a": 3,
              "l_h": 4.7e-6, "cout_f": 44e-6, "recover_s": 1e-4}, "forced_pwm",
             {"switching_frequency_hz": 5e5, "min_on_time_s": 5e-8, "min_off_time_s": 1e-7,
              "rds_on_high_ohm": 0.05, "rds_on_low_ohm": 0.03, "peak_current_limit_a": 6,
              "crossover_hz": 2e4, "loop_zero_hz": 2e3}),
    "ldo": ({"kind": "ldo", "vin_v": 5, "vout_v": 1.2, "load_low_a": 0.001, "load_high_a": 0.45,
             "cout_f": 4.7e-6}, None,
            {"dropout_v": 0.3, "dropout_current_a": 0.5, "output_current_limit_a": 0.6,
             "crossover_hz": 2e4, "loop_zero_hz": 2e3, "quiescent_current_a": 2e-5})}


@needs_ngspice
@pytest.mark.parametrize("kind", HEALTHY)
def test_a_healthy_part_does_not_fail_for_a_short_step(tmp_path, kind):
    bench, mode, given = HEALTHY[kind]
    for i, high_s in enumerate((5e-6, 1e-5, 2e-5, 2.6e-5)):     # the trough is at some 25 us
        row = _row({**bench, "high_s": high_s}, tmp_path / str(i), mode, **given)
        assert row["status"] == "too_short", (high_s, row["reasons"])
        assert "give a longer high_s" in row["reasons"][-1]
    assert _row(bench, tmp_path / "own", mode, **given)["status"] == "ok"


@needs_ngspice
def test_a_part_that_cannot_carry_the_load_fails_in_a_short_step_too(tmp_path):
    bench, _, given = HEALTHY["ldo"]
    row = _row({**bench, "high_s": 2e-5}, tmp_path, **{**given, "output_current_limit_a": 0.3})
    assert row["status"] == "no_regulation"
    assert "is below the load of 0.45 A" in row["reasons"][-1]


def test_numbers_that_make_it_certain_need_no_longer_run():
    found = rows.Failed("no_regulation", ["never reaches it"], LOW, ("high_s",))
    assert rows.on_assumptions(found, "too little current", [], None).status == "no_regulation"


@needs_ngspice
def test_a_buck_that_recovers_slowly_is_not_called_a_failure(tmp_path):
    # near dropout the current rises by 0.2 V / 4.7 uH: the dip takes longer than 0.4 ms
    b = {"kind": "buck", "vin_v": 2.024, "vout_v": 1.8, "load_low_a": 0.477,
         "load_high_a": 2.385, "l_h": 4.7e-6, "cout_f": 47e-6, "settle_s": 3e-4,
         "high_s": 4e-4, "recover_s": 1e-4}
    given = {"switching_frequency_hz": 5e5, "rds_on_high_ohm": 0.042, "min_off_time_s": 0,
             "rds_on_low_ohm": 0.1, "peak_current_limit_a": 2.695}
    row = _row(b, tmp_path / "a", "forced_pwm", **given)
    assert (row["status"], row["metrics"]) == ("too_short", None)
    assert "give a longer high_s" in row["reasons"][-1]
    longer = _row({**b, "high_s": 4e-3}, tmp_path / "b", "forced_pwm", **given)
    assert longer["status"] == "ok", longer["reasons"]


START = {**FLAT, "cout_f": 470e-6, "startup": True}
STARTED = {"dropout_v": 0.3, "dropout_current_a": 0.5, "output_current_limit_a": 0.5,
           "crossover_hz": 1e5, "loop_zero_hz": 1e4, "quiescent_current_a": 2e-5}


@needs_ngspice
def test_a_large_capacitor_is_given_the_time_to_charge(tmp_path):
    # 470 uF * 3.3 V at 0.5 A less the load of 10 mA: 3.2 ms
    row = _row(START, tmp_path, **STARTED)
    assert row["status"] == "ok", row["reasons"]
    assert row["metrics"]["startup_time_s"]["value"] == pytest.approx(
        470e-6 * 3.3 / 0.49, rel=0.05)


@pytest.mark.parametrize("kind, start, share", [("buck", 0, 1), ("boost", 3.3, 3.3 / 5)])
def test_a_converter_is_given_the_time_to_charge(kind, start, share):
    v = {"buck": (12, 3.3), "boost": (3.3, 5)}[kind]
    p, b = _numbers({"kind": kind, "vin_v": v[0], "vout_v": v[1], "load_low_a": 0.1,
                     "load_high_a": 1, "l_h": 4.7e-6, "cout_f": 1e-3, "startup": True},
                    switching_frequency_hz=1e6, peak_current_limit_a=3)
    duty = switchers.duty(kind, *v)
    ripple = (12 - 3.3 if kind == "buck" else 3.3) * duty / 4.7e-6 / 1e6
    needed = 1e-3 * (v[1] - start) / ((3 - ripple / 2) * share - 0.1)
    assert switchers.charging_s(p, b.numbers()) == pytest.approx(needed, rel=1e-3)
    assert plan(b, [p])[0].step > 1.2 * needed


# --- an op-amp's limit that only the step meets -----------------------------

FOLLOWER = {"kind": "opamp", "vcc_v": 5, "vee_v": 0, "input_low_v": 1, "input_high_v": 3,
            "load_f": 100e-12}
LIMITS = {"gbw_hz": 5e7, "phase_margin_deg": 70, "common_mode_from_vcc_v": 0.1,
          "common_mode_from_vee_v": -0.1, "output_high_from_vcc_v": -0.05,
          "output_low_from_vee_v": 0.05, "output_current_limit_a": 0.03}


@needs_ngspice
def test_a_current_that_an_unknown_slew_rate_takes_is_not_known(tmp_path):
    row = _row(FOLLOWER, tmp_path / "a", **LIMITS)
    assert row["status"] == "not_known", row
    assert "output current reaches its limit" in row["reasons"][0]
    assert "slew_v_per_s" in row["reasons"][-1]
    # 25 V/us into 100 pF are 2.5 mA
    assert _row(FOLLOWER, tmp_path / "b", **LIMITS, slew_v_per_s=25e6)["status"] == "ok"
    # 1 kV/us and 5 GHz are given, and 100 mA
    fast = _row(FOLLOWER, tmp_path / "c", **{**LIMITS, "gbw_hz": 5e9}, slew_v_per_s=1e9)
    assert fast["status"] == "outside_limits"


@needs_ngspice
def test_a_level_beyond_a_limit_is_outside_whatever_the_slew_rate(tmp_path):
    # 3 V across 50 ohm are 60 mA at rest
    row = _row({**FOLLOWER, "load_ohm": 50, "vref_v": 0}, tmp_path, **LIMITS)
    assert row["status"] == "outside_limits"


def test_what_an_op_amps_way_hangs_on():
    p, b = _numbers(FOLLOWER, **LIMITS)
    assert opamp.suspects(p, b.numbers(), 1e-9) == ["slew_v_per_s", "output_resistance_ohm"]
    p, b = _numbers({**FOLLOWER, "load_f": 0}, gbw_hz=5e7, slew_v_per_s=1e6)
    assert opamp.suspects(p, b.numbers(), 1e-9) == ["phase_margin_deg"]


# --- pulses -----------------------------------------------------------------

@needs_ngspice
def test_a_duty_below_two_percent_has_no_hidden_shortest_pulse(tmp_path):
    # 0.9 V from 60 V: 15 ns of 1 us, and the part can do 5 ns
    b = {"kind": "buck", "vin_v": 60, "vout_v": 0.9, "load_low_a": 1, "load_high_a": 2,
         "l_h": 4.7e-6, "cout_f": 47e-6, "cout_esr_ohm": 0, "l_dcr_ohm": 0, "settle_s": 1e-4,
         "high_s": 1e-4, "recover_s": 2e-5}
    row = _row(b, tmp_path, "forced_pwm", switching_frequency_hz=1e6, min_on_time_s=5e-9,
               rds_on_high_ohm=0.05, rds_on_low_ohm=0.03, peak_current_limit_a=5)
    assert row["status"] == "ok", row["reasons"]
    got = row["metrics"]
    assert got["switching_frequency_low_load_hz"]["value"] == pytest.approx(1e6, rel=1e-3)
    # dI / (8 f C), dI = 0.9 V * 0.985 / (4.7 uH * 1 MHz)
    assert got["ripple_low_load_v"]["value"] == pytest.approx(
        0.9 * 0.985 / 4.7 / 8 / 47, rel=0.1)


@needs_ngspice
def test_forced_pwm_switches_at_no_load_from_the_start(tmp_path):
    b = {"kind": "buck", "vin_v": 12, "vout_v": 3.3, "load_low_a": 0, "load_high_a": 1,
         "l_h": 4.7e-6, "cout_f": 44e-6, **SPACE}
    none = _row(b, tmp_path / "a", "forced_pwm", switching_frequency_hz=1e6)["metrics"]
    some = _row({**b, "load_low_a": 1e-3}, tmp_path / "b", "forced_pwm",
                switching_frequency_hz=1e6)["metrics"]
    assert none["switching_frequency_low_load_hz"]["value"] == pytest.approx(1e6, rel=1e-3)
    for key in ("ripple_low_load_v", "droop_v"):
        assert none[key]["value"] == pytest.approx(some[key]["value"], rel=0.05)


# --- where files come from and go to ----------------------------------------

@needs_ngspice
def test_the_key_of_a_signed_link_is_in_no_file(monkeypatch, tmp_path):
    body = b".subckt REG VIN OUT GND\nR1 VIN OUT 1\nR2 OUT GND 1k\n.ends\n"
    asked = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return body
    monkeypatch.setattr(spice_models, "DEFAULT_MODEL_CACHE", tmp_path / "cache")
    monkeypatch.setattr(spice_models, "urlopen",
                        lambda req, timeout: asked.append(req.full_url) or Answer())
    url = "https://me:PASSWORD@models.example.com/a/reg.lib?X-Amz-Signature=SECRET#FRAGMENT"
    model = {"url": url, "subckt": "REG", "nodes": {"VIN": "VIN", "OUT": "OUT", "GND": "GND"}}
    for run in ("one", "two"):
        got = cmp.compare_candidates(FLAT, [{"name": "V", "mpn": "REG1", "model": model}],
                                     out_dir=tmp_path / run)
        library = got["rows"][0]["library"]
        assert library["origin"] == "https://models.example.com/a/reg.lib"
        assert len(library["sha256"]) == 64
    assert asked == [url]                       # the whole address is asked for, and once
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert any(p.name.startswith("probe") for p in files)
    for p in files:
        text = str(p) + p.read_text(errors="replace")
        assert not [w for w in ("SECRET", "PASSWORD", "FRAGMENT") if w in text], p


def test_another_query_is_another_file_and_an_error_names_no_key(tmp_path):
    def get(url):
        return f".subckt {url[-1]} A\nR1 A 0 1\n.ends\n".encode()

    def fails(url):
        raise OSError(f"cannot open {url}")
    base = "https://models.example.com/get?key=SECRET&part="
    first = spice_models.fetch_vendor_model("P", url=base + "X", cache_dir=tmp_path, http_get=get)
    second = spice_models.fetch_vendor_model("P", url=base + "Y", cache_dir=tmp_path,
                                             http_get=get)
    assert first["sha256"] != second["sha256"]
    none = spice_models.fetch_vendor_model("Q", url=base + "X", cache_dir=tmp_path,
                                           http_get=fails)
    assert none["ok"] is False
    assert "https://models.example.com/get" in none["error"]
    assert "SECRET" not in str(none)


@pytest.mark.parametrize("path, takes", [
    ("C:\\Users\\me\\board\\sim", True), ("D:/work/sim", True), ("sim\\out", True),
    ("C:\\My board\\sim", False), ("C:\\a:b", False), ("C:\\caf\u00e9", False)])
def test_a_windows_folder_is_judged_by_its_names(path, takes):
    assert cmp.ngspice_takes(PureWindowsPath(path)) is takes


def test_a_folder_here_with_a_colon_is_refused(tmp_path):
    assert cmp.ngspice_takes(Path("/tmp/sim"))
    assert not cmp.ngspice_takes(Path("/tmp/C:/sim"))
    with pytest.raises(ValueError, match="has a space or another character"):
        cmp._check_folder(tmp_path / "my sim")
