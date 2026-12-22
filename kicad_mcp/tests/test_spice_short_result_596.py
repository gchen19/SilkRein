"""#596 — ``spice_simulate`` and ``spice_sweep_parameter`` return figures and short curves."""
from __future__ import annotations

import asyncio
import json
import math
import shutil

import numpy as np
import pytest
from silkroute.analysis import simulation
from silkroute.analysis.spice_compare import curves, result
from silkroute.analysis.spice_netlist_parts import gave_up
from silkroute.server import server

ngspice = pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not on PATH")


def _call(name, args):
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


def _tran(n=60_000, end=1e-3, y=None):
    t = np.linspace(0, end, n)
    y = 1.8 + 0.01 * np.sin(2 * np.pi * 1e6 * t) if y is None else y(t)
    return {"ok": True, "kind": "tran", "time_s": t.tolist(), "data": {"VOUT": y.tolist()},
            "model_fidelity": {}, "artifacts": {"data": "/run/out.dat"}}


# --- without ngspice --------------------------------------------------------

def test_a_switching_run_is_figures_and_a_short_curve():
    full = _tran()
    assert curves.json_size(full) > 2_000_000
    got = result.summarize(full)
    assert curves.json_size(got) < 100_000
    m = got["metrics"]["VOUT"]
    assert m["mean"] == pytest.approx(1.8, abs=1e-5)
    assert m["rms"] == pytest.approx(math.sqrt(1.8 ** 2 + 0.01 ** 2 / 2), rel=1e-6)
    assert m["ripple_v"]["value"] == pytest.approx(0.02, rel=0.01)
    assert m["frequency_hz"]["value"] == pytest.approx(1e6, rel=0.01)
    assert got["curves"]["reduced"] and got["curves"]["every_point_in"] == "/run/out.dat"
    assert len(got["time_s"]) == len(got["data"]["VOUT"]) == got["curves"]["points"] < 5000
    assert max(got["data"]["VOUT"]) == pytest.approx(max(full["data"]["VOUT"]), rel=1e-6)
    assert set(got["metric_definitions"]) == {"min / max", "mean / rms", "ripple_v",
                                              "frequency_hz"}


def test_a_small_result_keeps_every_point():
    full = _tran(n=200)
    got = result.summarize(full)
    assert got["time_s"] == full["time_s"] and got["data"] == full["data"]
    assert got["curves"] == {"reduced": False, "points": 200}


def test_full_data_returns_all_up_to_its_cap():
    full = _tran(n=20_000)
    assert result.summarize(full)["curves"]["reduced"]
    got = result.summarize(full, full_data=True)
    assert got["data"] == full["data"] and not got["curves"]["reduced"]
    big = result.summarize(_tran(n=100_000), full_data=True)
    assert big["curves"]["reduced"] and curves.json_size(big) <= result.FULL_BYTES
    assert "/run/out.dat" in big["warnings"][0] and "cap" in big["warnings"][0]


def test_a_step_gives_overshoot_and_settling():
    def second_order(t):
        x = np.maximum(t - 2e-4, 0)
        w, z = 2 * np.pi * 2e4, 0.4
        wd = w * math.sqrt(1 - z * z)
        return 1 + np.where(t > 2e-4, 1 - np.exp(-z * w * x) * (
            np.cos(wd * x) + z / math.sqrt(1 - z * z) * np.sin(wd * x)), 0)
    got = result.summarize(_tran(y=second_order), step_at_s=2e-4)["metrics"]["VOUT"]["after_step"]
    assert got["level_before_v"] == pytest.approx(1) and got["level_after_v"] == pytest.approx(2)
    assert got["overshoot_v"]["value"] == pytest.approx(
        math.exp(-math.pi * 0.4 / math.sqrt(0.84)), rel=0.01)
    assert got["undershoot_v"]["value"] == pytest.approx(0, abs=1e-6)
    assert 0 < got["settling"]["value"] < 4.7 / (0.4 * 2 * math.pi * 2e4)


def test_a_step_that_is_not_over_gives_no_settling_time():
    got = result.summarize(_tran(y=lambda t: 1 + np.maximum(t - 2e-4, 0) * 1e3),
                           step_at_s=2e-4)["metrics"]["VOUT"]["after_step"]
    assert got["settling"]["value"] is None and got["overshoot_v"]["value"] is None
    with pytest.raises(ValueError, match="not within the run"):
        result.summarize(_tran(), step_at_s=5)
    with pytest.raises(ValueError, match="tran"):
        result.summarize({"ok": True, "kind": "op", "data": {}}, step_at_s=1)


def test_a_flat_waveform_has_no_ripple_and_no_frequency():
    m = result.summarize(_tran(n=500, y=lambda t: np.full(t.size, 3.3)))["metrics"]["VOUT"]
    assert m["ripple_v"]["value"] is None and m["frequency_hz"]["value"] is None
    assert "flat" in m["ripple_v"]["reason"]


def test_a_run_shorter_than_asked_says_so():
    assert "before stop_s" in result.summarize(_tran(n=200), stop_s=2e-3)["warnings"][0]
    assert "warnings" not in result.summarize(_tran(n=200), stop_s=1e-3)


def test_ac_curves_keep_their_shape_and_a_resonance():
    f = np.logspace(1, 7, 40_000)
    db = -20 * np.log10(np.hypot(1 - (f / 1e4) ** 2, f / 1e6))
    full = {"ok": True, "kind": "ac", "freq_hz": f.tolist(), "artifacts": {},
            "data": {"OUT": {"magnitude_db": db.tolist(), "phase_deg": (0 * f).tolist()}}}
    got = result.summarize(full)
    assert curves.json_size(got) < 100_000
    assert max(got["data"]["OUT"]["magnitude_db"]) == pytest.approx(db.max(), rel=1e-6)
    peak = got["metrics"]["OUT"]["magnitude_db"]["max"]
    assert peak["at_hz"] == pytest.approx(1e4, rel=1e-3)
    # equal spans of the log axis: a third of the points in each two decades
    assert np.median(got["freq_hz"]) == pytest.approx(1e4, rel=0.2)


def test_the_decibels_of_nothing_give_a_reason_and_no_figure():
    full = {"ok": True, "kind": "ac", "freq_hz": [1.0, 10.0], "artifacts": {},
            "data": {"OUT": {"magnitude_db": [-math.inf, 0.0], "phase_deg": [0.0, 1.0]}}}
    got = result.summarize(full)
    assert got["data"] == full["data"]
    assert "not a finite number" in got["metrics"]["OUT"]["magnitude_db"]["reason"]
    assert got["metrics"]["OUT"]["phase_deg"]["last"] == 1.0


def test_a_failure_and_an_op_pass_unchanged():
    for r in ({"ok": False, "errors": ["x"]}, {"ok": True, "kind": "op", "data": {"a": 1.0}}):
        assert result.summarize(r) == r


def test_a_sweep_shares_one_size():
    res = {"ok": True, "failures": [], "points": [
        {"value": v, "result": _tran(n=20_000)} for v in range(6)]}
    got = result.summarize_sweep(res)
    assert curves.json_size(got) < 110_000
    assert len(got["points"]) == 6 and got["metric_definitions"]
    assert all(p["result"]["metrics"]["VOUT"]["mean"] for p in got["points"])


def test_measure_results_are_read_and_other_lines_are_not():
    log = ("Doing analysis at TEMP = 27.000000 and TNOM = 27.000000\n"
           "No. of Data Rows : 5012\n  Measurements for Transient Analysis\n\n"
           "vmax                =  1.832100e+00 at=  4.500000e-07\n"
           "tr                  =  2.10e-06 targ=  3.1e-06 trig=  1.0e-06\n"
           "plain               =  5.0e-01\n\n"
           "ngspice-42 done\nother = 3\n"
           "vpk                 =  2.5e+00 at=  1.0e-06\n--- stderr ---\nzz = 4 at= 1\n")
    assert result.measured(log) == {"vmax": 1.8321, "tr": 2.1e-6, "plain": 0.5, "vpk": 2.5}


def test_what_ngspice_says_when_it_gives_up():
    said = ("doAnalyses: TRAN:  Timestep too small; time = 1.5e-06, timestep = 1e-18: "
            "trouble with node \"x\"\n\ntran simulation(s) aborted\n")
    assert "stopped at 1.5e-06 s, before its end" in gave_up(said)[0]
    assert gave_up("tran simulation(s) aborted") == [
        "the analysis was stopped before its end"]
    assert gave_up("Warning: vin: no DC value, transient time 0 value used\n") == []


# --- with ngspice -----------------------------------------------------------

RC = "* rc\nV1 in 0 PULSE(0 1 10u 1n 1n 1 2)\nR1 in out 1k\nC1 out 0 10n\n{}.end\n"


@ngspice
def test_an_rc_step_matches_its_closed_form(tmp_path):
    cir = tmp_path / "rc.cir"
    cir.write_text(RC.format(".meas tran t50 WHEN v(out)=0.5 RISE=1\n"))
    r = _call("spice_simulate", {"source": str(cir), "probes": ["out"], "step_at_s": 1e-5,
                                 "analysis": {"kind": "tran", "step_s": 5e-9,
                                              "stop_s": 2e-4}})
    r = r if isinstance(r, dict) else json.loads(r[0].text)
    step = r["metrics"]["out"]["after_step"]
    assert step["settling"]["value"] == pytest.approx(1e-5 * math.log(100), rel=0.01)
    assert step["overshoot_v"]["value"] == pytest.approx(0, abs=1e-6)
    assert r["measured"]["t50"] == pytest.approx(1e-5 + 1e-5 * math.log(2), rel=1e-3)
    assert r["curves"]["reduced"] and curves.json_size(r) < 100_000
    whole = simulation.simulate(cir, {"kind": "tran", "step_s": 5e-9, "stop_s": 2e-4},
                                probes=["out"])
    assert len(whole["time_s"]) == r["curves"]["of"]           # the library gives every point


@ngspice
def test_a_run_ngspice_gives_up_is_a_failure(tmp_path):
    cir = tmp_path / "bad.cir"
    # from 1.5 us on, a source that is 0 V when it is 1 V, and 1 V when it is 0 V
    cir.write_text("* gives up\nV1 a 0 PULSE(0 1 1u 1p 1p 1 2)\n"
                   "B1 out 0 V={V(out)>0.5 && time>1.5u ? 0 : (V(a)>0.5 ? 1 : 0)}\n"
                   "R1 out 0 1k\n.end\n")
    r = simulation.simulate(cir, {"kind": "tran", "step_s": 1e-8, "stop_s": 1e-5},
                            probes=["out"])
    assert r["ok"] is False and "time_s" not in r
    assert any("stopped at 1.5e-06 s, before its end" in e for e in r["errors"])


@ngspice
def test_a_sweep_gives_figures_for_each_point(tmp_path):
    cir = tmp_path / "rc.cir"
    cir.write_text(RC.format(""))
    r = _call("spice_sweep_parameter", {
        "source": str(cir), "probes": ["out"],
        "analysis": {"kind": "tran", "step_s": 5e-9, "stop_s": 1e-4},
        "parameter": {"kind": "component", "ref": "R1", "values": ["1k", "2k", "4k"]}})
    last = [p["result"]["metrics"]["out"]["last"] for p in r["points"]]
    assert last == pytest.approx([1 - math.exp(-90 / tau) for tau in (10, 20, 40)], rel=1e-3)
    assert curves.json_size(r) < 110_000
