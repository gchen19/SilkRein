"""#596 — the figures of the candidate comparison, from waveforms made here. No ngspice."""
from __future__ import annotations

import itertools
import json
import math

import numpy as np
import pytest
from silkrein.analysis.spice_compare import (
    curves,
    figures,
    opamp,
    overlay,
    ranking,
    rows,
    switchers,
    vendor,
)
from silkrein.analysis.spice_compare.benches import Times, plan, read_bench
from silkrein.analysis.spice_compare.compare import compare_candidates, read_candidate
from silkrein.analysis.spice_compare.decks import deck
from silkrein.analysis.spice_compare.waveform import (
    as_waves,
    find_cycles,
    integral,
    mean,
    rising_edges,
    steady_window,
)

BUCK = {"kind": "buck", "vin_v": 3.6, "vout_v": 1.8, "load_low_a": 0.01, "load_high_a": 0.5,
        "l_h": 2.2e-6, "cout_f": 10e-6}
OPAMP = {"kind": "opamp", "vcc_v": 3.3, "vee_v": 0, "input_low_v": 1, "input_high_v": 2}


def uneven(end: float, n: int, seed: int = 1) -> np.ndarray:
    """Time steps that differ a hundredfold, as a simulator's do."""
    steps = 10 ** np.random.default_rng(seed).uniform(-2, 0, n)
    t = np.concatenate(([0.0], np.cumsum(steps)))
    return t / t[-1] * end


# --- uneven steps -----------------------------------------------------------

def test_the_mean_is_over_time_and_not_over_samples():
    t = np.concatenate((np.linspace(0, 1, 1001), [10.0]))   # 1001 samples in the first tenth
    y = t.copy()
    assert mean(t, y, 0, 10) == pytest.approx(5.0)
    assert y.mean() < 1                                     # what a plain mean would say
    assert integral(t, y, 2, 4) == pytest.approx(6.0)       # between samples


def test_a_waveform_with_a_value_that_is_no_number_is_refused():
    with pytest.raises(ValueError, match="not a number"):
        as_waves([0, 1, 2], [1.0, float("nan"), 2.0])


# --- first-order step: the closed form --------------------------------------

def _step(tau=1e-5, swing=0.5):
    t = np.unique(np.concatenate((uneven(1e-3, 4000), [2e-4])))
    y = np.where(t < 2e-4, 1.0, 1.0 + swing * (1 - np.exp(-(np.maximum(t, 2e-4) - 2e-4) / tau)))
    return t, y


def test_settling_of_an_rc_step_is_its_closed_form():
    t, y = _step()
    end = steady_window(t, y, 6e-4, 1e-3, None, 1.0)
    got = figures.settling(t, y, 2e-4, 1e-3, end, 0.01 * 0.5)
    assert got["value"] == pytest.approx(1e-5 * math.log(100), rel=0.02)
    assert got["settled"] is True


def test_droop_is_measured_from_the_level_before_the_step():
    t = uneven(1e-3, 5000)
    after = np.maximum(t - 3e-4, 0)
    y = 1.8 - 0.05 * np.where(t > 3e-4, np.exp(-after / 2e-5) * np.sin(after / 1e-5), 0)
    before = steady_window(t, y, 0, 3e-4, None, 1.8)
    got = figures.droop(t, y, before, 3e-4, 1e-3)
    peak = math.exp(-math.atan(2) / 2) * math.sin(math.atan(2))
    assert got["value"] == pytest.approx(0.05 * peak, rel=0.02)
    assert got["from_v"] == pytest.approx(1.8)


def test_an_output_that_rings_to_the_end_did_not_settle():
    t = uneven(1e-3, 8000)
    y = 1.0 + 0.1 * np.sin(2 * np.pi * 5e4 * t)
    end = steady_window(t, y, 5e-4, 1e-3, None, 1.0)
    got = figures.settling(t, y, 0, 1e-3, end, 0.01)
    assert got["value"] is None and got["settled"] is False
    assert "did not settle" in got["reason"]


def test_an_output_still_moving_at_the_end_did_not_settle():
    t = uneven(1e-3, 4000)
    y = 1.0 - np.exp(-t / 1e-3)
    end = steady_window(t, y, 5e-4, 1e-3, None, 1.0)
    assert not end.ok
    assert figures.settling(t, y, 0, 1e-3, end, 0.01)["value"] is None


def test_no_settling_time_beats_any_settling_time():
    never = figures.missing("s", "did not settle: it rings")
    got = figures.slower(figures.figure(1e-6, "s"), never, ("rise", "fall"))
    assert got["value"] is None and got["after"] == "fall"


# --- ripple and frequency ---------------------------------------------------

def _pulses(starts, end, width=1e-7, step=5e-9):
    """A gate-like signal that rises at each of ``starts``."""
    t = np.arange(0, end, step)
    y = np.zeros_like(t)
    for s in starts:
        y[(t >= s) & (t < s + width)] = 1.0
    return t, y


def test_ripple_of_a_triangle_over_whole_periods_only():
    # 1 us period in a window of 20.6 periods: the odd part must not count
    t = np.linspace(0, 20.6e-6, 20601)
    phase = (t * 1e6) % 1
    y = 1.0 + 0.02 * np.abs(phase - 0.5)
    _, gate = t, (phase < 0.3).astype(float)
    at = steady_window(t, y, 0, t[-1], rising_edges(t, gate, 0.5, 0.1), 1.0)
    got = figures.ripple(at)
    assert got["value"] == pytest.approx(0.01, rel=0.01)
    assert got["cycles"] in (19, 20)
    assert figures.switching_frequency(at, 1e6)["value"] == pytest.approx(1e6, rel=0.01)
    assert figures.switching_frequency(at, 1e6)["pulses_skipped"] is False


def test_ripple_is_refused_while_the_output_still_moves():
    t = np.linspace(0, 20e-6, 20001)
    phase = (t * 1e6) % 1
    y = 1.0 + 0.02 * np.abs(phase - 0.5) + 2e3 * t       # 40 mV of drift under 10 mV of ripple
    at = steady_window(t, y, 0, t[-1], rising_edges(t, (phase < 0.3) * 1.0, 0.5, 0.1), 1.0)
    got = figures.ripple(at)
    assert got["value"] is None and got["reason"]


def test_too_few_periods_give_no_ripple():
    t, gate = _pulses([1e-6, 11e-6], 20e-6)
    at = steady_window(t, 1.8 + 0.01 * gate, 0, 20e-6, rising_edges(t, gate, 0.5, 0.1), 1.8)
    assert "periods" in figures.ripple(at)["reason"]
    assert figures.switching_frequency(at)["value"] is None


def test_bursts_have_a_burst_rate_and_a_rate_inside_the_burst():
    starts = [b * 10e-6 + k * 0.5e-6 for b in range(8) for k in range(3)]
    t, gate = _pulses(starts, 80e-6)
    at = steady_window(t, 1.8 + 0.01 * gate, 0, 80e-6, rising_edges(t, gate, 0.5, 0.1), 1.8)
    got = figures.switching_frequency(at, 2e6)
    assert got["value"] == pytest.approx(3e5, rel=0.02)      # pulses per second
    assert got["burst_hz"] == pytest.approx(1e5, rel=0.02)
    assert got["in_burst_hz"] == pytest.approx(2e6, rel=0.02)
    assert got["pulses_per_burst"] == 3 and got["pulses_skipped"] is True


def test_a_burst_cut_by_the_window_does_not_count():
    starts = [b * 10e-6 + k * 0.5e-6 for b in range(6) for k in range(3)]
    found = find_cycles(np.asarray(starts[1:]))              # the first burst lost a pulse
    assert found.bursts and found.start == pytest.approx(10e-6)
    assert found.pulses.size == 3 * found.count


# --- efficiency -------------------------------------------------------------

def _power(rise_j=0.0):
    t = np.linspace(0, 1e-4, 1001)
    p_in, p_out = np.full(t.size, 1.0), np.full(t.size, 0.9)
    stored = 1e-6 + rise_j * t / t[-1]
    gate = ((t * 1e5) % 1 < 0.5) * 1.0
    at = steady_window(t, 1.8 + 0.001 * gate, 0, t[-1], rising_edges(t, gate, 0.5, 0.1), 1.8)
    return figures.efficiency(t, p_in, p_out, stored, at)


def test_efficiency_does_not_count_energy_that_went_into_the_capacitor():
    assert _power()["value"] == pytest.approx(0.9, rel=1e-3)
    assert _power(5e-6)["value"] == pytest.approx(0.9 / 0.95, rel=1e-3)      # 5 of 100 uJ
    assert _power(4e-5)["value"] is None                                     # 40 of them


def test_efficiency_above_one_is_a_fault_and_not_a_figure():
    got = _power(2e-5)
    assert got["value"] is None and "makes energy" in got["reason"]


# --- numbers of a request ---------------------------------------------------

@pytest.mark.parametrize("bad, said", [
    ({"switching_frequency_hz": "2.25M"}, "number in Hz"),
    ({"switching_frequency_hz": True}, "number"),
    ({"switching_frequency_hz": float("inf")}, "finite"),
    ({"switching_frequency_hz": -1}, "above 0"),
    ({"switching_frequency": 2e6}, "switching_frequency_hz"),
    ({"rds_on_high_ohm": "0.1\n.control\nshell id"}, "number in ohm"),
    ({"rds_on_high_ohm": {"value": 0.1, "cond": "25 C"}}, "takes a number"),
])
def test_a_number_without_its_unit_or_a_text_is_refused(bad, said):
    with pytest.raises(ValueError, match=said):
        read_candidate(read_bench(BUCK), {"name": "A", "parameters": bad}, 0)


def test_numbers_that_contradict_each_other_are_refused():
    bad = {"switching_frequency_hz": 2e6, "on_time_s": 2e-7}
    with pytest.raises(ValueError, match="on_time_s"):
        read_candidate(read_bench(BUCK), {"name": "A", "parameters": bad}, 0)


def test_an_on_time_gives_the_frequency_of_this_bench():
    c = read_candidate(read_bench(BUCK), {"name": "A", "parameters": {"on_time_s": 2e-7}}, 0)
    assert c.values["switching_frequency_hz"] == pytest.approx(0.5 / 2e-7)


@pytest.mark.parametrize("change", [
    {"vout_v": 5}, {"load_high_a": 0.001}, {"kind": "buckboost"}, {"cout_uf": 10},
    {"vin_v": None}])
def test_a_bench_that_cannot_be_is_refused(change):
    with pytest.raises(ValueError, match="bench"):
        read_bench({**BUCK, **change})


def test_every_assumed_number_is_listed_with_its_value_and_reason():
    c = read_candidate(read_bench(BUCK), {"name": "A", "parameters": {}}, 0)
    listed = {a["parameter"]: a for a in c.values.listed()}
    assert {"switching_frequency_hz", "rds_on_high_ohm", "peak_current_limit_a",
            "crossover_hz", "mode"} <= set(listed)
    assert all(a["why"] and a["value"] is not None for a in listed.values())
    assert any("no source" in n for n in read_candidate(
        read_bench(BUCK), {"name": "A", "parameters": {"rds_on_high_ohm": 0.1}}, 0).notes)


def test_two_candidates_may_not_share_a_name(tmp_path):
    with pytest.raises(ValueError, match="two candidates"):
        compare_candidates(BUCK, [{"name": "A"}, {"name": "A"}], out_dir=tmp_path)
    with pytest.raises(ValueError, match="1 to 8"):
        compare_candidates(BUCK, [{"name": str(i)} for i in range(9)], out_dir=tmp_path)


def test_a_deck_holds_no_text_of_the_request():
    bench = read_bench(BUCK)
    c = read_candidate(bench, {"name": "X .include /etc/passwd", "mpn": "`id`",
                               "source": ".control shell"}, 0)
    text = deck(bench, plan(bench, [c.numbers])[0], c.numbers, c.mode, None)
    assert not any(w in text for w in ("passwd", "`", ".control", ".include", "shell"))


# --- a vendor's library -----------------------------------------------------

GOOD = ".subckt PART IN OUT GND\nR1 IN OUT 1\n+ TC=0\n.ends\n"


@pytest.mark.parametrize("body, said", [
    (GOOD + ".include other.lib\n", "outside the library"),
    (".SUBCKT P A B\n.lib '/etc/x' TT\n.ends", "outside the library"),
    (GOOD + ".control\nshell id\n.endc\n", "outside the library"),
    (GOOD + "V1 out 0 5\n", "outside any .subckt"),
    (GOOD + ".tran 1n 1u\n", "outside any .subckt"),
    (GOOD.replace("TC=0", "x=`id`"), "backquote"),
    (".subckt P A\nA1 A src\n.model src filesource (\n+ file=\"/etc/passwd\")\n.ends",
     "names a file"),
    ("*ng_script\necho hi\n", "ngspice script"),
])
def test_a_library_that_is_more_than_a_library_is_kept_out(body, said):
    assert said in "; ".join(vendor.library_faults(body))


def test_a_plain_library_is_let_in():
    assert vendor.library_faults("* text\n" + GOOD + ".model D1 D\n") == []


@pytest.mark.parametrize("nodes", [
    {}, {"IN": "VIN\n.control"}, {"IN": "a b"}, {"IN": 3}, {"IN": "VIN", "FB": "LONELY"}])
def test_a_vendor_pin_goes_to_a_plain_net_with_two_ends(nodes):
    with pytest.raises(ValueError):
        vendor.read_model({"lib_path": "x.lib", "nodes": nodes}, ("VIN", "OUT", "GND"), "A")


def test_a_vendor_candidate_takes_no_behavioural_numbers():
    raw = {"name": "A", "model": {"lib_path": "x.lib", "nodes": {"IN": "VIN"}},
           "parameters": {"rds_on_high_ohm": 0.1}}
    with pytest.raises(ValueError, match="behavioural model"):
        read_candidate(read_bench(BUCK), raw, 0)


# --- the op-amp's limits ----------------------------------------------------

def _opamp(bench=OPAMP, **p):
    b = read_bench(bench)
    return b, read_candidate(b, {"name": "A", "parameters": p}, 0).values


def _waves(inp=(1.0, 2.0), out=(1.0, 2.0), iload=(0.0, 1e-4)):
    return {k: np.asarray(v, dtype=float) for k, v in (("inp", inp), ("out", out),
                                                       ("iload", iload))}


@pytest.mark.parametrize("limit, waves, said", [
    ({"common_mode_from_vcc_v": -1.5}, _waves(), "common-mode"),
    ({"common_mode_from_vee_v": 1.2}, _waves(), "common-mode"),
    ({"output_high_from_vcc_v": -0.1}, _waves(out=(1.0, 3.2)), "highest"),
    ({"output_low_from_vee_v": 0.05}, _waves(out=(0.05, 2.0)), "lowest"),
    ({"output_current_limit_a": 1e-4}, _waves(), "output current"),
])
def test_a_run_outside_a_limit_is_named(limit, waves, said):
    b, p = _opamp(**limit)
    assert said in "; ".join(opamp.violations(p, b.numbers(), waves))
    b, p = _opamp()
    assert opamp.violations(p, b.numbers(), _waves()) == []


def test_a_negative_supply_counts_from_rail_to_rail():
    b, p = _opamp({**OPAMP, "vcc_v": 0.9, "vee_v": -0.9, "input_low_v": -0.1,
                   "input_high_v": 0.1}, supply_min_v=1.8, supply_max_v=5.5)
    assert opamp.supply_violations(p, b.numbers()) == []
    b, p = _opamp({**OPAMP, "vcc_v": 3, "vee_v": -3}, supply_max_v=5.5)
    assert "above the maximum" in opamp.supply_violations(p, b.numbers())[0]


def test_a_limit_nobody_gave_is_listed_as_not_checked():
    _, p = _opamp(gbw_hz=1e6)
    assert {"supply_min_v", "common_mode_from_vcc_v", "output_current_limit_a",
            "output_high_from_vcc_v"} <= set(p.not_checked)


# --- fidelity and order -----------------------------------------------------

def _row(name, value, fidelity):
    return {"name": name, "metrics": {"droop_v": {"value": value, "unit": "V",
                                                  "fidelity": fidelity, "assumed": []}}}


def test_no_order_across_fidelities_and_none_among_generic_ones():
    groups = ranking.rank([
        _row("V", 0.03, rows.VENDOR), _row("D1", 0.02, rows.DATASHEET),
        _row("D2", 0.01, rows.DATASHEET), _row("G", 0.001, rows.GENERIC),
        _row("D3", None, rows.DATASHEET)])["by_metric"]["droop_v"]
    by = {g["fidelity"]: g for g in groups}
    assert by[rows.VENDOR] == {"fidelity": rows.VENDOR, "alone": "V"}
    assert [e["name"] for e in by[rows.DATASHEET]["order"]] == ["D2", "D1"]
    assert by[rows.DATASHEET]["without_a_figure"] == ["D3"]
    assert by[rows.GENERIC] == {"fidelity": rows.GENERIC, "not_ranked": ["G"],
                                "why": "a number this figure hangs on was assumed, "
                                       "or the model is a generic one"}


def test_figures_closer_than_the_margin_tie_in_any_order():
    held = [_row("A", 0.0100, rows.DATASHEET), _row("B", 0.01005, rows.DATASHEET),
            _row("C", 0.0200, rows.DATASHEET)]
    said = [ranking.rank(list(p)) for p in itertools.permutations(held)]
    assert all(s == said[0] for s in said)
    order = said[0]["by_metric"]["droop_v"][0]["order"]
    assert [(e["name"], e["rank"], e.get("tie", False)) for e in order] == [
        ("A", 1, True), ("B", 1, True), ("C", 3, False)]


def test_a_figure_is_generic_when_a_number_it_hangs_on_was_assumed():
    bench = read_bench(BUCK)
    full = {"rds_on_high_ohm": 0.1, "rds_on_low_ohm": 0.1, "switching_frequency_hz": 2e6}
    c = read_candidate(bench, {"name": "A", "mode": "forced_pwm", "parameters": full}, 0)
    metrics = {"ripple_high_load_v": {"value": 1e-3}, "droop_v": {"value": 1e-2}}
    got, whole = rows.with_fidelity(metrics, (c.numbers, bench.values))
    assert got["ripple_high_load_v"]["fidelity"] == rows.DATASHEET
    assert got["ripple_high_load_v"]["assumed"] == ["bench.cout_esr_ohm"]
    assert got["droop_v"]["fidelity"] == rows.GENERIC
    assert "crossover_hz" in got["droop_v"]["assumed"]
    assert whole == rows.GENERIC
    assert rows.with_fidelity(metrics, (rows.VENDOR, bench.values))[1] == rows.VENDOR


def test_a_mode_does_not_hang_on_the_other_modes_numbers():
    bench = read_bench(BUCK)
    for mode, used in (("forced_pwm", False), ("pulse_skipping", True)):
        c = read_candidate(bench, {"name": "A", "mode": mode, "parameters": {}}, 0)
        assert ("light_load_peak_a" in c.values.assumed) is used
        assert ("negative_current_limit_a" in c.values.assumed) is not used
        assert "mode" not in c.values.assumed


# --- a short curve ----------------------------------------------------------

def test_a_short_curve_keeps_a_spike_one_sample_wide():
    t = uneven(1e-3, 50_000)
    a, b = np.sin(t * 1e4), np.cos(t * 1e4)
    a[31_234], b[777] = 9.0, -9.0
    x, ys, note = curves.shorten(t, {"a": a, "b": b}, 400, axis="time")
    assert note["reduced"] and note["points"] == len(x) <= 402 and note["of"] == t.size
    assert max(ys["a"]) == 9.0 and min(ys["b"]) == -9.0
    assert x[0] == t[0] and x[-1] == pytest.approx(t[-1]) and x == sorted(x)


def test_a_curve_that_is_short_already_is_not_touched():
    x, ys, note = curves.shorten([0, 1, 2], {"a": [1, 2, 3]}, 400, axis="time")
    assert (x, ys) == ([0, 1, 2], {"a": [1, 2, 3]}) and note["reduced"] is False


# --- the page ---------------------------------------------------------------

def _figure(value, unit="V", **more):
    return {"value": value, "unit": unit, "fidelity": "generic", "assumed": [],
            "window_s": [2e-6, 10e-6], "cycles": 8, **more}


def _page(name, reason="too bad"):
    bench = read_bench(OPAMP)
    t = np.linspace(0, 30e-6, 3000)
    good = {"name": name, "status": "ok", "reasons": [], "fidelity": "generic", "mode": None,
            "times_s": {"step_up": 1e-6, "step_down": 15e-6, "end": 30e-6},
            "metrics": {"overshoot_v": _figure(0.01), "settling_s": _figure(2e-6, "s")}}
    bad = {"name": "bad", "status": "outside_limits", "reasons": [reason], "metrics": None}
    waves = {name: {"time": t, "out": 1.5 + 0.5 * np.sin(t * 1e6)}, "bad": None}
    return overlay.page(bench, [good, bad], waves, {"note": "n"})


def test_the_page_shows_a_name_as_text_and_loads_nothing():
    page = _page("</script><img src=x onerror=alert(1)>", "<b>&</b>")
    assert "<img" not in page and "<b>" not in page
    assert page.count("</script>") == page.count("<script")
    assert "http" not in page.replace("http-equiv", "")
    assert "default-src 'none'" in page
    data = page.split('type="application/json">')[1].split("</script>")[0]
    assert json.loads(data)["series"][0]["name"].startswith("</script>")


def test_the_page_names_a_part_without_figures():
    page = _page("A", "supply of 0.9 V is below the minimum of 1.8 V")
    assert "bad: outside limits. supply of 0.9 V is below the minimum of 1.8 V" in page
    assert page.count('<polyline class="curve c1"') == 2      # one part in two panels


@pytest.mark.parametrize("value, unit, said", [
    (0.00713, "V", "7.13 mV"), (0.9999, "Hz", "1 Hz"), (2.25e6, "Hz", "2.25 MHz"),
    (-3.5e-6, "V", "-3.5 uV"), (0.0, "s", "0 s"), (0.9765, "1", "97.7 %"),
    (999.9e-6, "s", "1 ms")])
def test_a_quantity_as_people_write_it(value, unit, said):
    assert overlay.quantity(value, unit) == said


def test_ticks_are_round_and_inside():
    marks, digits = overlay.ticks(1.7634, 1.8021)
    assert marks == pytest.approx([1.77, 1.78, 1.79, 1.8]) and digits == 2


# --- the plan ---------------------------------------------------------------

def test_every_part_gets_load_phases_of_the_same_length():
    bench = read_bench(BUCK)
    cands = [read_candidate(bench, {"name": n, "parameters": {"switching_frequency_hz": f}}, 0)
             for n, f in (("slow", 3e5), ("fast", 3e6))]
    a, b = plan(bench, [c.numbers for c in cands])
    assert isinstance(a, Times)
    assert a.back - a.step == pytest.approx(b.back - b.step)
    assert a.end - a.back == pytest.approx(b.end - b.back)
    assert a.max_step > b.max_step


def test_the_pulse_rate_of_a_skipping_part_follows_the_charge_of_one_pulse():
    bench = read_bench(BUCK)
    c = read_candidate(bench, {"name": "A", "parameters": {
        "switching_frequency_hz": 2.25e6, "light_load_peak_a": 0.25}}, 0)
    # 0.25 A of peak, up in L*I/(3.6-1.8), down in L*I/1.8: one triangle
    charge = 0.5 * 0.25 * 2 * (2.2e-6 * 0.25 / 1.8)
    assert switchers.pulse_period(c.numbers, bench.numbers(), 0.01) == pytest.approx(
        charge / 0.01, rel=0.05)
