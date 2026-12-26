"""``openems_antenna_in_product`` and ``openems_antenna_isolation`` over a stub
engine: one mesh for every case, the arithmetic of the shifts, the refusals."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("CSXCAD")
from silkrein.em.openems import product_tool, quick_solve

BOARD = Path(__file__).parent / "fixtures" / "openems_2442" / "ble_ifa.kicad_pcb"
PORT = {"at": [5.7838, 10.0], "width_mm": 2.949, "axis": "x"}
F0, BAND = 2.44e9, [2.4e9, 2.4835e9]


@pytest.fixture
def engine(monkeypatch):
    """A resonator whose frequency falls 5 % and efficiency by half under plastic."""
    calls = []

    def solve(pcb, ports, *, f0_hz, band_hz=None, bar_db=-10.0, bodies=None, **kw):
        calls.append(bodies)
        real = [b for b in bodies or [] if not b.get("ghost")]
        fr, eff = (0.95 * F0, 0.4) if real else (F0, 0.8)
        f = np.linspace(0.6 * F0, 1.4 * F0, 801)
        z = {"freq_hz": f, "re": np.full(f.size, 45.0), "im": 2 * np.pi * 8e-9 * (f - fr**2 / f)}
        return {"ok": True, **quick_solve.read_sweep(z["freq_hz"], z["re"], z["im"], f0_hz=f0_hz,
                                                     band_hz=band_hz, bar_db=bar_db),
                "healthy": True, "wall_s": 1.0, "cells": 10,
                "farfield": [{"total_efficiency": eff, "radiation_efficiency": eff,
                              "realized_gain_dbi": 0.0}],
                "sim": {"bodies": {"drawn": [{"name": b.get("name", "x")} for b in real]},
                        "z_in_freq_ohm": z}}

    monkeypatch.setattr(quick_solve, "solve_case", solve)
    return calls


CASE = {"name": "abs case", "bodies": [{"shape": "housing", "material": "abs"}]}
CELL = {"name": "cell", "bodies": [{"x_mm": [0, 9], "y_mm": [0, 9], "z_mm": [-5, -1],
                                    "z_ref": "bottom", "material": "battery"}]}


def test_every_case_is_solved_on_the_bodies_of_all_of_them(engine):
    r = product_tool.openems_antenna_in_product(str(BOARD), F0, [CASE, CELL], port=PORT,
                                                band_hz=BAND)
    assert r["ok"], r
    assert [[bool(b.get("ghost")) for b in c] for c in engine] == [
        [True, True], [False, True], [True, False]]
    assert len({json.dumps([{k: v for k, v in b.items() if k != "ghost"} for b in c])
                for c in engine}) == 1


def test_the_shift_the_efficiency_and_the_length_to_retune(engine):
    r = product_tool.openems_antenna_in_product(str(BOARD), F0, [CASE], port=PORT, band_hz=BAND)
    [c] = r["cases"]
    assert c["delta_f_pct"] == pytest.approx(-5, abs=0.15)
    assert c["delta_efficiency_db"] == pytest.approx(-3.01)
    assert c["length_scale_to_retune"] == pytest.approx(0.95, abs=0.002)
    assert "abs case: -5.0 %" in r["reading"][0]
    json.dumps(r)


@pytest.mark.parametrize(("cases", "says"), [
    ([], "non-empty"),
    ([{"name": "x"}], "no bodies"),
    ([{"name": "x", "body": []}], "body"),
    ([{"name": "x", "bodies": [{"shape": "housing", "material": "abs"}], "material": "pc"}],
     "go with 'enclosure'"),
    ([CASE] * 8, "over"),
])
def test_a_bad_case_is_refused_before_any_solve(engine, cases, says):
    r = product_tool.openems_antenna_in_product(str(BOARD), F0, cases, port=PORT)
    assert not r["ok"] and says in r["error"]
    assert engine == []


@pytest.mark.parametrize(("kw", "says"), [
    ({"f0_hz": 2440}, "in Hz"), ({"band_hz": [2400, 2483.5]}, "in Hz"),
    ({"f0_hz": float("nan")}, "in Hz"), ({"band_hz": [5.1e9, 5.2e9]}, "around f0"),
    ({"s11_max_db": 10}, "below 0 dB"), ({"cell_mm": 0}, "cell_mm"), ({"cell_mm": -1}, "cell_mm"),
    ({"port": {**PORT, "ref_lyr": "In1.Cu"}}, "ref_lyr"),
])
def test_a_misread_unit_or_bar_is_refused_before_any_solve(engine, kw, says):
    kw = {"f0_hz": F0, "port": PORT, **kw}
    r = product_tool.openems_antenna_in_product(str(BOARD), cases=[CASE], **kw)
    assert not r["ok"] and says in r["error"]
    assert engine == []


def test_a_board_match_changes_the_total_efficiency_it_is_given(engine, monkeypatch):
    from silkrein.em.openems import ifa_lumped_match
    shunt = {"role": "shunt", "kind": "C", "value_si": 2e-12, "label": "2 pF"}
    monkeypatch.setattr(ifa_lumped_match, "board_match_findings", lambda *a: {
        "network": {"elements": [shunt]}, "warnings": [], "problems": []})
    r = product_tool.openems_antenna_in_product(str(BOARD), F0, [CASE], port=PORT)
    [case] = r["cases"]
    s11 = 10 ** (case["with_board_match"]["s11_at_f0_db"] / 10)
    assert s11 > 0.1
    assert case["with_board_match"]["total_efficiency"] == pytest.approx(0.4 * (1 - s11), rel=1e-3)


def test_metal_through_the_board_in_a_later_case_costs_no_solve(engine):
    """The solves before it hold the body as a ghost, which may cross the board."""
    short = {"name": "short", "bodies": [{"x_mm": [0, 9], "y_mm": [0, 9], "z_mm": [-5, -1],
                                          "material": "battery"}]}
    r = product_tool.openems_antenna_in_product(str(BOARD), F0, [CASE, short], port=PORT)
    assert not r["ok"] and "passes through the board" in r["error"]
    assert engine == []


def test_a_bare_board_with_no_resonance_says_there_is_no_shift():
    bare = {"name": "bare", "f_dip_hz": 1.4 * F0, "dip_at_sweep_edge": True, "s11_min_db": -1.0}
    case = {"name": "abs", "f_dip_hz": F0, "dip_at_sweep_edge": False, "s11_min_db": -20.0}
    case.update(product_tool._reading(bare, case, F0))
    assert "not a shift" in product_tool._say([bare, case], -10.0)[0]


def test_an_antenna_without_a_port_says_what_to_pass(engine):
    r = product_tool.openems_antenna_in_product(str(BOARD), F0, [CASE], antenna_ref="ZZ9")
    assert not r["ok"] and "pass port=" in r["error"]


def _s_solver(s21_db: float):
    """Two matched antennas with a flat coupling and crossed-dipole patterns."""
    th, ph = np.radians(np.linspace(0, 180, 37)), np.radians(np.linspace(0, 360, 73))
    t, p = np.meshgrid(th, ph, indexing="ij")
    pats = [(np.cos(t) * np.cos(p), -np.sin(p)), (np.cos(t) * np.sin(p), np.cos(p))]

    def solve(pcb, ports, *, driven_port, f0_hz, farfield, sim_dir, **kw):
        solve.seen = kw
        f = np.linspace(kw["f_min_hz"], kw["f_max_hz"], 401)
        n = len(farfield)
        np.savez(Path(sim_dir) / f"farfield_port{driven_port + 1}.npz", freq_hz=farfield,
                 theta=th, phi=ph, e_theta=np.stack([pats[driven_port][0]] * n),
                 e_phi=np.stack([pats[driven_port][1]] * n))
        other = 2 - driven_port
        d = driven_port + 1
        z = {"freq_hz": f, "re": np.full(f.size, 50.0), "im": np.zeros(f.size)}
        return {"ok": True, "healthy": True, "wall_s": 1.0, "cells": 1, "sim": {
            "freq_hz": f, "z_in_freq_ohm": z,
            "s_db": {f"S{d}{d}": [-60.0] * 401,
                     f"S{other}{d}": [s21_db + 0.3 * driven_port] * 401},
            "s_deg": {f"S{d}{d}": [0.0] * 401, f"S{other}{d}": [10.0] * 401},
            "farfield": [{"radiation_efficiency": 0.7, "total_efficiency": 0.7}] * n}}
    return solve


ANTS = [{"name": "ble", "port": PORT, "band_hz": BAND},
        {"name": "gnss", "port": {**PORT, "at": [20.0, 10.0]}, "band_hz": [1.559e9, 1.591e9]}]


def test_isolation_is_the_worst_in_band_and_crossed_patterns_are_uncorrelated(monkeypatch):
    monkeypatch.setattr(quick_solve, "solve_case", _s_solver(-18.0))
    r = product_tool.openems_antenna_isolation(str(BOARD), ANTS)
    assert r["ok"], r
    [pair] = r["pairs"]
    assert [b["isolation_db"] for b in pair["bands"]] == [17.7, 17.7]
    assert pair["reciprocity_error_db"] == pytest.approx(0.3)
    assert all(b["ecc"] < 1e-6 for b in pair["bands"])
    monkeypatch.setattr(quick_solve, "solve_case", _s_solver(-70.0))
    [pair] = product_tool.openems_antenna_isolation(str(BOARD), ANTS)["pairs"]
    assert pair["bands"][0]["isolation_db"] == 45.0 and "at least" in pair["bands"][0]["note"]
    json.dumps(pair)


def test_a_band_narrower_than_the_sweep_step_and_a_wide_one_are_both_read_whole(monkeypatch):
    solver = _s_solver(-18.0)
    monkeypatch.setattr(quick_solve, "solve_case", solver)
    lora = {**ANTS[1], "band_hz": [868.0e6, 868.6e6]}
    [pair] = product_tool.openems_antenna_isolation(str(BOARD), [ANTS[0], lora])["pairs"]
    assert [b["isolation_db"] for b in pair["bands"]] == [17.7, 17.7]
    assert solver.seen["n_freq"] == 5001
    uwb = {**ANTS[1], "band_hz": [3.1e9, 10.6e9]}
    assert product_tool.openems_antenna_isolation(str(BOARD), [ANTS[0], uwb])["ok"]
    assert solver.seen["f_max_hz"] > 10.6e9
    product_tool.openems_antenna_isolation(str(BOARD), [uwb, {**uwb, "port": PORT}])
    assert solver.seen["f_min_hz"] < 3.1e9


@pytest.mark.parametrize(("ants", "says"), [
    (ANTS[:1], "2 to 4"),
    ([ANTS[0], {**ANTS[1], "bands": 1}], "bands"),
    ([ANTS[0], {"port": PORT}], "band_hz"),
    ([ANTS[0], {"name": "x", "band_hz": BAND}], "no port"),
    ([ANTS[0], {**ANTS[1], "band_hz": [1559, 1591]}], "in Hz"),
    ([ANTS[0], {**ANTS[1], "port": PORT}], "same point"),
    ([ANTS[0], {**ANTS[1], "port": {**ANTS[1]["port"], "z0": 75}}], "z0"),
])
def test_bad_antennas_are_refused(ants, says):
    r = product_tool.openems_antenna_isolation(str(BOARD), ants)
    assert not r["ok"] and says in r["error"]


def test_a_coarser_cell_gets_the_air_its_absorber_needs():
    """8 background cells of 5 x 1.6 mm are deeper than a quarter wave at 2.44 GHz."""
    from silkrein.em.openems.quick_solve import QUICK_CELL_MM, quick_recipe
    own = quick_recipe(2.44e9)
    assert own["resolution_mm"] == pytest.approx(QUICK_CELL_MM, abs=0.01)
    assert own["z_air_above_mm"] == pytest.approx(30.7, abs=0.1)
    coarse = quick_recipe(2.44e9, resolution_mm=1.6, z_air_above_mm=31.0)
    assert coarse["z_air_above_mm"] == coarse["z_air_below_mm"] == pytest.approx(72.0)


@pytest.mark.parametrize("feed", ["ufl", "coax_pads"])
def test_a_gap_fed_antenna_names_its_port_and_its_own_connector_is_no_intruder(tmp_path, feed):
    from silkrein.analysis.analysis.antenna_rules import antenna_keepout_report
    from silkrein.em.openems.ifa_result_view import port_from_board
    from silkrein.em.openems.planar_antenna_tool import openems_synthesize_antenna
    pcb = tmp_path / "dipole.kicad_pcb"
    out = openems_synthesize_antenna("dipole", 2.442e9, str(pcb), feed=feed, max_solves=0)
    assert out["ok"], out
    port = port_from_board(pcb, "AE1")
    assert port["source"] == "board" and port["port"]["gap_mm"] > 0
    clear = antenna_keepout_report(pcb, antenna_ref="AE1")["rules"]["antenna_keepout_clear"]
    assert clear["status"] == "pass", clear


def test_a_connector_on_the_boards_ground_is_still_an_intruder():
    from types import SimpleNamespace

    from silkrein.analysis.analysis.antenna_rules import _feed_connectors
    def pcb(*pads):
        return {"net_names": {1: "ANT", 2: "GND", 3: "ANT_RETURN"},
                "pads": {(r, str(i)): SimpleNamespace(net_id=n) for i, (r, n) in enumerate(pads)}}
    assert _feed_connectors(pcb(("AE1", 1), ("J1", 1), ("J1", 3)), {"ANT"}) == {"J1"}
    assert _feed_connectors(pcb(("AE1", 1), ("AE1", 2), ("J1", 1), ("J1", 2)), {"ANT"}) == set()
    assert _feed_connectors(pcb(("AE1", 1), ("J1", 1), ("J1", 2), ("U1", 2)), {"ANT"}) == set()
    assert _feed_connectors(pcb(("AE1", 1), ("C1", 1), ("C1", 3)), {"ANT"}) == set()


def test_the_gate_tool_takes_the_housing_the_docs_tell_callers_to_pass(monkeypatch):
    from silkrein.em.openems import antenna_gate, server
    seen = {}
    monkeypatch.setattr(antenna_gate, "antenna_gate",
                        lambda pcb, **kw: seen.update(kw) or {"ok": True})
    walls = [{"shape": "housing", "material": "abs"}]
    assert server.openems_antenna_gate("b.kicad_pcb", "AE1", 2.44e9, bodies=walls)["ok"]
    assert seen["bodies"] == walls
