"""#636: the quick tier refuses the runs the antenna gate refuses, and the tools on
top of it say what was left out. ``rising`` by 40 dB, ``undersampled`` and the like
counted as healthy."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from silkrein.em.openems import antenna_gate as ag
from silkrein.em.openems import product_tool, quick_solve, run_ports
from silkrein.em.openems.antenna_estimate import _quick_sweep
from silkrein.em.openems.match_tool import antenna_to_touchstone, tune_antenna_match
from silkrein.em.openems.planar_antenna_tool import openems_synthesize_antenna
from silkrein.em.openems.planar_antenna_tune import tune_planar_antenna

FIXTURES = Path(__file__).parent / "fixtures"
BOARD = FIXTURES / "openems_2442" / "ble_ifa.kicad_pcb"
MATCHED = FIXTURES / "openems_2624" / "wifi5_matched.kicad_pcb"
PORT = {"at": [5.7838, 10.0], "width_mm": 2.949, "axis": "x"}
F0 = 2.44e9
GOOD = {"parsed": True, "verdict": "decayed", "healthy": True, "tail_slope_db": -20.0}
SKIPPED = "2 pads at an angle were skipped"
#: The exporter's census of copper it drew: it warned on every synthesized IFA board.
DRAWN = "5 copper-layer graphic item(s) drawn as netless metal (owners: <board>, AE1)"
#: The loss model's standing note: ``simulate_ports`` warns it on every lossy laminate.
LOSS_NOTE = "constant_kappa holds κ fixed, so tan δ rolls as 1/f"
#: What :func:`~.health.parse_engine_log` returns for each, short of the numbers.
BAD = {
    "rising": {**GOOD, "verdict": "rising", "healthy": None, "tail_slope_db": 40.0},
    "undersampled": {**GOOD, "verdict": "undersampled", "healthy": None, "tail_slope_db": None},
    "coverage_unknown": {**GOOD, "verdict": "coverage_unknown", "healthy": None},
    "no_samples": {"parsed": False, "verdict": "no_samples", "healthy": None},
    "dropped": {**GOOD, "dropped_primitives": ["metal_RF_ANT (Box)"]},
}


@pytest.fixture
def sim(monkeypatch):
    """``simulate_ports`` replaced: a 45 ohm resonator at f0, each run's health taken
    from ``state["health"]`` in turn (the last one repeats)."""
    state = {"health": [GOOD], "r": 45.0, "f": F0}

    def simulate(_pcb, _ports, **kw):
        health = state["health"].pop(0) if len(state["health"]) > 1 else state["health"][0]
        f = np.linspace(kw["f_min_hz"], kw["f_max_hz"], 801)
        z = {"freq_hz": f.tolist(), "re": [state["r"]] * f.size,
             "im": (2 * np.pi * 8e-9 * (f - state["f"]**2 / f)).tolist()}
        return {"ok": True, "z_in_freq_ohm": z, "engine_health": health, "mesh": {},
                "warnings": [DRAWN, SKIPPED, LOSS_NOTE],
                "loss_model": {"caveat": LOSS_NOTE}, "farfield": [{"radiation_efficiency": 0.8,
                                                     "total_efficiency": 0.8}]}

    monkeypatch.setattr(run_ports, "simulate_ports", simulate)
    monkeypatch.setattr(product_tool, "_board_frame", lambda _p: ((0, 0, 40, 40), (-1.6, 0.0)))
    return state


def _solve():
    return quick_solve.solve_case(BOARD, [PORT], f0_hz=F0)


def test_a_run_that_decayed_is_healthy_and_passes_the_exporters_words_on(sim):
    r = _solve()
    assert r["healthy"] is True and r["health_reasons"] == [] and r["warnings"] == [SKIPPED]


@pytest.mark.parametrize("ok", [
    {**GOOD, "verdict": "ringing", "tail_slope_db": 0.2},          # flat tail, high Q
    {**GOOD, "verdict": "rising", "healthy": None, "tail_slope_db": 3.0},   # wobble, SR-3352
    {**GOOD, "healthy": None, "conductor_fallback": {"fell_back": True}}])
def test_what_the_gate_accepts_the_quick_tier_accepts(sim, ok):
    sim["health"] = [ok]
    assert _solve()["healthy"] is True


@pytest.mark.parametrize("name", list(BAD))
def test_what_the_gate_refuses_the_quick_tier_refuses(sim, name):
    sim["health"] = [BAD[name]]
    r = _solve()
    assert r["healthy"] is False and r["health_reasons"]
    got = _quick_sweep(r)
    assert got["refused"] == "unhealthy_run"
    if name != "dropped":
        assert r["health_reasons"][0] in got["error"]


def test_a_port_that_returns_more_than_it_got_is_not_healthy(sim):
    sim["r"] = -5.0
    r = _solve()
    assert r["healthy"] is False and "non-passive" in r["health_reasons"][0]


CASES = [{"name": "abs", "bodies": [{"shape": "housing", "material": "abs"}]}]


def _in_product(pcb=BOARD, **kw):
    out = product_tool.openems_antenna_in_product(str(pcb), F0, CASES, port=PORT, **kw)
    assert out["ok"], out
    json.dumps(out)
    return out


def test_the_exporters_warning_reaches_the_in_product_result_once(sim):
    assert _in_product()["warnings"] == [SKIPPED]


def test_the_loss_models_note_is_a_caveat_and_not_a_warning(sim):
    """#662: it holds for every lossy laminate, so as a warning it was on every run."""
    r = _solve()
    assert LOSS_NOTE not in r["warnings"] and r["caveats"] == [LOSS_NOTE]
    assert _quick_sweep(r)["caveats"] == [LOSS_NOTE]
    out = _in_product()
    assert LOSS_NOTE not in out["warnings"] and out["caveats"].count(LOSS_NOTE) == 1


@pytest.mark.parametrize("runs", [[GOOD, BAD["dropped"]], [BAD["dropped"], GOOD]])
def test_no_shift_is_stated_from_a_run_that_is_not_usable(sim, runs):
    """The reading was 'abs: +0.0 % in frequency' beside 'the run is not usable'."""
    sim["health"] = runs
    out = _in_product()
    assert "%" not in out["reading"][0] and "no shift is given" in out["reading"][0]
    assert not {"delta_f_pct", "delta_f_hz", "length_scale_to_retune"} & set(out["cases"][0])
    assert any("metal_RF_ANT" in w and "not usable" in w for w in out["warnings"])


def test_the_reading_says_which_figure_is_without_the_boards_match(sim, monkeypatch):
    from silkrein.em.openems import ifa_lumped_match
    shunt = {"role": "shunt", "kind": "C", "value_si": 2e-12, "label": "2pF"}
    found = {"network": {"elements": [shunt]}, "warnings": ["L1: edited"], "problems": []}
    monkeypatch.setattr(ifa_lumped_match, "board_match_findings", lambda *_a: found)
    out = _in_product(band_hz=[2.4e9, 2.4835e9])
    case = out["cases"][0]
    assert "without the match" in out["reading"][0]
    assert f"with the match {100 * case['with_board_match']['covered_frac']:.0f} %" \
        in out["reading"][0]
    assert "L1: edited" in out["warnings"] and any("length_scale" in c for c in out["caveats"])
    found.update(network=None, problems=["L1: unreadable"])
    out = _in_product()
    assert "with_board_match" not in out["cases"][0] and "without the match" in out["reading"][0]
    assert any("L1: unreadable" in w for w in out["warnings"])


def test_isolation_names_the_bad_run_and_what_was_skipped(sim, monkeypatch, tmp_path):
    from silkrein.em.openems.board_farfield import FIELDS_FILE
    inner = run_ports.simulate_ports

    def simulate(pcb, ports, **kw):
        got, k, n = inner(pcb, ports, **kw), kw["driven_port"] + 1, len(kw["farfield_hz"])
        f, th, ph = got["z_in_freq_ohm"]["freq_hz"], np.linspace(0, np.pi, 7), np.linspace(0, 6, 9)
        np.savez(Path(kw["sim_dir"]) / FIELDS_FILE.format(port=k), freq_hz=kw["farfield_hz"],
                 theta=th, phi=ph, e_theta=np.ones((n, 7, 9)), e_phi=np.ones((n, 7, 9)))
        names = (f"S1{k}", f"S2{k}")
        return {**got, "freq_hz": f, "farfield": got["farfield"] * n,
                "s_db": {s: [-20.0] * len(f) for s in names},
                "s_deg": {s: [0.0] * len(f) for s in names}}

    monkeypatch.setattr(run_ports, "simulate_ports", simulate)
    sim["health"] = [GOOD, BAD["dropped"]]
    ants = [{"name": n, "port": {**PORT, "at": [x, 10.0]}, "band_hz": [2.4e9, 2.48e9]}
            for n, x in (("a", 5.0), ("b", 20.0))]
    out = product_tool.openems_antenna_isolation(str(BOARD), ants)
    assert out["ok"], out
    [bad, said] = out["warnings"]
    assert bad.startswith("b: the run is not usable") and "metal_RF_ANT" in bad and said == SKIPPED
    assert "not usable" in out["pairs"][0]["note"]


@pytest.mark.parametrize("name", list(BAD))
def test_a_tune_is_never_met_on_a_run_the_gate_would_refuse(sim, name):
    """It returned met=True and wrote the board, from a run up 40 dB."""
    sim["health"] = [BAD[name]]
    assert tune_planar_antenna("dipole", F0)["met"] is False
    sim["health"] = [GOOD]
    assert tune_planar_antenna("dipole", F0)["met"] is True


def test_the_synthesis_keeps_the_health_words_and_gives_no_wall_shift(sim, monkeypatch, tmp_path):
    from silkrein.em.openems.backend import OpenEMSBackend
    monkeypatch.setattr(OpenEMSBackend, "available", lambda self: {"available": True})
    wall = [{"shape": "wall", "material": "abs", "thickness_mm": 1.5, "side": "bottom"}]
    sim["health"] = [GOOD, BAD["rising"]]
    out = openems_synthesize_antenna("dipole", F0, str(tmp_path / "a.kicad_pcb"), environment=wall)
    assert out["ok"] and out["met"] and "wall_shift_pct" not in out
    assert out["bare"]["health"] == "rising" and "40.0 dB" in out["bare"]["health_reasons"][0]
    assert any("bare run is not healthy" in n for n in out["notes"])


# --- tuning on a sweep the gate refused -----------------------------------------

F = np.linspace(2.0e9, 3.0e9, 201)
BLE = [[2.4e9, 2.4835e9]]


def _recorded(tmp_path, monkeypatch, rig_reasons, verdict=None):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_bytes(BOARD.read_bytes())
    rec = {"freq_hz": F, "z": 18.0 + 162.0j * (F / 2.62e9 - 2.62e9 / F), "z0_ohm": 50.0,
           "stale": False, "rig_reasons": rig_reasons}
    monkeypatch.setattr(ag, "load_zin_sweep", lambda *_a: rec)
    if verdict:
        ag.verdict_path_for(pcb).write_text(json.dumps({"antennas": {"AE1": verdict}}))
    return str(pcb)


@pytest.mark.parametrize(("reasons", "verdict"), [
    (["engine health 'rising' 40 dB"], None),
    (None, {"refused_on": "rig", "reasons": ["engine health 'rising' 40 dB"]}),
    (None, {"refused_on": "antenna", "reasons": ["engine health 'rising' 40 dB",
                                                 "in-band |S11| reaches -2 dB"]})])
def test_part_values_are_not_picked_from_a_run_the_gate_refused(tmp_path, monkeypatch, reasons,
                                                                verdict):
    """verdict 'match_meets_bar' and no warning, from a diverged run."""
    pcb = _recorded(tmp_path, monkeypatch, reasons, verdict)
    for out in (tune_antenna_match(pcb, BLE, topology="l", antenna_ref="AE1"),
                antenna_to_touchstone(pcb, str(tmp_path / "o.s1p"), antenna_ref="AE1")):
        assert out["ok"] is False
        assert "'rising' 40 dB" in out["error"] and "openems_antenna_gate" in out["error"]


@pytest.mark.parametrize(("reasons", "says"), [([], False), (None, True)])
def test_an_older_record_that_cannot_say_is_used_with_a_warning(tmp_path, monkeypatch, reasons,
                                                                says):
    detuned = {"refused_on": "antenna", "reasons": ["in-band |S11| reaches -2 dB"]}
    pcb = _recorded(tmp_path, monkeypatch, reasons, detuned)
    out = tune_antenna_match(pcb, BLE, topology="l", antenna_ref="AE1")
    assert out["ok"] and any("does not say" in w for w in out["warnings"]) is says


@pytest.mark.parametrize("verdict", [
    {"passed": True, "reasons": []},
    {"passed": False, "refused_on": "antenna", "reasons": ["in-band |S11| reaches -2 dB"]}])
def test_a_verdict_on_the_same_board_says_the_older_records_run_was_usable(tmp_path, monkeypatch,
                                                                           verdict):
    """It asked for an hour's solve to learn what the verdict beside it states."""
    pcb = _recorded(tmp_path, monkeypatch, None)
    rec = ag.load_zin_sweep(pcb, "AE1")
    rec["pcb_sha256"] = ag.pcb_sha256(pcb)
    cases = {"same": ({"engine_health": GOOD}, rec["pcb_sha256"], False),
             "another board": ({"engine_health": GOOD}, "0" * 64, True),
             "an older run rule": ({"engine_health": BAD["undersampled"]}, rec["pcb_sha256"], True)}
    for name, (more, sha, says) in cases.items():
        ag.verdict_path_for(pcb).write_text(json.dumps(
            {"antennas": {"AE1": {**verdict, **more, "pcb_sha256": sha}}}))
        out = tune_antenna_match(pcb, BLE, topology="l", antenna_ref="AE1")
        assert out["ok"] and any("does not say" in w for w in out["warnings"]) is says, name


@pytest.mark.parametrize(("lo", "met"), [(2.2e9, True), (2.42e9, False)])
def test_a_chip_antennas_bar_is_not_met_on_part_of_the_band(lo, met):
    """The bar was read off the in-band samples there were, whatever the sweep held."""
    from silkrein.em.openems.antenna_gate import antenna_verdict
    from silkrein.em.openems.chip_matching import meets_bar, tune_l_section
    band, f = [2.4e9, 2.5e9], np.linspace(lo, 2.7e9, 401)
    v = antenna_verdict(f, np.full(401, 48.0), np.zeros(401), f0_hz=2.45e9, band_hz=band)
    assert v["s11"]["in_band_max_db"] < -20 and meets_bar(v, -9.5) is met
    t = tune_l_section(f, np.full(401, 30.0 + 10.0j), f0_hz=2.45e9, band_hz=band, bar_db=-9.5,
                       resonance_tol_pct=5.0, span=0.45)
    assert t["ok"] and t["in_band_max_db"] < -9.5 and t["meets_bar"] is met
