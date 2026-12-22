"""The tuner and the MCP tool of the planar antennas, on a stand-in solver whose
resonance is a known function of the copper it is handed."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkroute.em.openems.planar_antenna import FEED_AT, gap_port_from_board
from silkroute.em.openems.planar_antenna_tool import openems_synthesize_antenna
from silkroute.em.openems.planar_antenna_tune import next_length_mm, tune_planar_antenna

from tests._fdtd_gate_health import assert_run_healthy

F0 = 2.45e9
C = 299_792_458e3
WALL = [{"shape": "wall", "material": "abs", "thickness_mm": 1.5, "side": "bottom"}]


class Solver:
    """``f = c / (2 k L)`` of the tip-to-tip copper in the FILE; a body slows it
    by ``wall``. Coverage is 1 when the dip is within 1.5 % of f0."""

    def __init__(self, k=1.0, wall=1.10, power=1.0, efficiency=0.9, dead=False, depth=-15.0,
                 worst=-11.5):
        self.depth, self.worst = depth, worst
        self.k, self.wall, self.power, self.dead = k, wall, power, dead
        self.efficiency, self.calls = efficiency, []

    def __call__(self, pcb, ports, *, f0_hz, band_hz=None, bar_db=-10.0, bodies=None, **_kw):
        from silkroute.core import sexpr
        doc = sexpr.load(pcb)
        ae1 = next(c for c in doc if sexpr.tag_of(c) == "footprint")
        xs = [float(p[1]) for poly in ae1 if sexpr.tag_of(poly) == "fp_poly"
              and "F.Cu" in str(poly) for p in sexpr.first(poly, "pts")[1:]]
        tip = max(xs) - min(xs)
        f = C / (2 * self.k * tip ** self.power * (C / 2 / F0) ** (1 - self.power))
        f /= self.wall if bodies else 1.0
        self.calls.append({"tip": tip, "bodies": bodies, "port": ports[0], "f": f})
        near = abs(f / f0_hz - 1)
        return {"ok": True, "f_dip_hz": f, "s11_min_db": self.depth, "s11_at_f0_db": -14.0,
                "z_at_f0_ohm": [70.0, 0.0], "worst_in_band_db": self.worst, "wall_s": 1.0,
                "covered_frac": (1.0 if near < 0.015 else 0.0) if band_hz else None,
                "healthy": not self.dead, "health": "x", "cell_mm": 0.8,
                "dip_at_sweep_edge": False,
                "farfield": [{"radiation_efficiency": self.efficiency,
                              "total_efficiency": self.efficiency - 0.02}]}


def _tune(solver, **kw):
    return tune_planar_antenna("dipole", F0, solve=solver, **kw)


def test_it_lands_on_the_length_the_physics_asks_for():
    s = Solver(k=1.08)
    got = _tune(s, tol_pct=0.2)
    assert got["met"] and len(s.calls) <= 3
    lay = got["layout"]
    tip = lay["outline"][2] - lay["outline"][0] - 1.0            # 0.5 mm of edge each side
    assert tip == pytest.approx(C / F0 / 2 / 1.08, rel=0.003)
    assert got["bare"] is None


def test_it_tunes_on_the_wall_and_then_reports_the_bare_board():
    s = Solver(wall=1.12)
    got = _tune(s, environment=WALL, tol_pct=0.5)
    assert got["met"]
    assert all(c["bodies"] for c in s.calls[:-1]) and s.calls[-1]["bodies"] is None
    assert got["best"]["f_dip_hz"] == pytest.approx(F0, rel=0.005)
    assert got["bare"]["f_dip_hz"] == pytest.approx(1.12 * F0, rel=0.005)
    # the wall follows the outline and keeps 5 mm of margin round it
    last, box = got["layout"]["outline"], s.calls[-2]["bodies"][0]
    assert box["x_mm"] == pytest.approx([last[0] - 5, last[2] + 5])


def test_a_part_that_follows_its_length_slowly_gets_a_measured_exponent():
    rows = [{"length_mm": 20.0, "f_dip_hz": 3.0e9}]
    first, p = next_length_mm(rows, F0, 0.0)
    assert p == 1.0 and first == pytest.approx(20 * 3.0 / 2.45)
    # f ~ L^-0.5: 3.0 GHz at 20 mm is 2.7106 at 24.4898
    rows.append({"length_mm": first, "f_dip_hz": 3.0e9 * (20 / first) ** 0.5})
    second, p = next_length_mm(rows, F0, 0.0)
    assert p == pytest.approx(0.5, abs=1e-3)
    assert second == pytest.approx(20 * (3.0 / 2.45) ** 2, rel=1e-3)


def test_two_solves_either_side_of_f0_bracket_the_next():
    """The two dips of a small-ground monopole: 3.1 GHz, then 1.9 GHz 30 % longer."""
    rows = [{"length_mm": 24.5, "f_dip_hz": 1.911e9}, {"length_mm": 18.8, "f_dip_hz": 3.076e9},
            {"length_mm": 22.0, "f_dip_hz": 2.897e9}]
    length, _p = next_length_mm(rows, F0, 0.0)
    assert 22.0 < length < 24.5
    # log interpolation: ln(2.897/2.45) / ln(2.897/1.911) = 0.403 of the way
    assert length == pytest.approx(22.0 * (24.5 / 22.0) ** 0.403, rel=1e-3)


def test_a_covered_band_ends_the_search_and_states_its_margin():
    got = _tune(Solver(k=1.0), band_hz=[2.44e9, 2.46e9])
    assert got["met"] and "1.5 dB to spare" in got["stop_reason"]


def test_a_centred_dip_that_is_not_a_match_is_not_met():
    """No band given: a -4 dB dip exactly on f0 radiates nothing useful."""
    got = _tune(Solver(depth=-4.0), tol_pct=1.0)
    assert got["ok"] and not got["met"]


def test_best_is_a_solved_length_and_out_of_solves_says_so():
    s = Solver(k=1.3)
    got = _tune(s, max_solves=1)
    assert got["ok"] and not got["met"] and got["stop_reason"] == "max_solves"
    tip = got["layout"]["outline"][2] - got["layout"]["outline"][0] - 1.0
    assert tip == pytest.approx(s.calls[0]["tip"], abs=1e-3)


def test_a_run_that_did_not_ring_down_is_never_met():
    got = _tune(Solver(dead=True), max_solves=2)
    assert got["ok"] and not got["met"] and "not healthy" in got["stop_reason"]


def test_a_failed_solve_is_an_error():
    got = _tune(lambda *a, **k: {"ok": False, "error": "mesh budget"})
    assert got == {"ok": False, "error": "mesh budget", "history": []}


def test_the_solver_reads_the_port_from_the_file():
    s = Solver()
    _tune(s, max_solves=1)
    assert s.calls[0]["port"]["gap_mm"] == 1.0
    assert s.calls[0]["port"]["at"] == list(FEED_AT)


@pytest.fixture
def _stand_in(monkeypatch):
    from silkroute.em.openems import quick_solve
    from silkroute.em.openems.backend import OpenEMSBackend
    monkeypatch.setattr(OpenEMSBackend, "available", lambda self: {"available": True})
    solver = Solver(k=1.05)
    monkeypatch.setattr(quick_solve, "solve_case", solver)
    return solver


def test_the_tool_writes_the_board_it_tuned(tmp_path, _stand_in):
    pcb = tmp_path / "flex.kicad_pcb"
    got = openems_synthesize_antenna("dipole", F0, str(pcb), environment=WALL, feed="ufl",
                                     band_hz=[2.40e9, 2.48e9])
    assert got["ok"] and got["met"], got
    assert got["wall_shift_pct"] == pytest.approx(100 * (1 / 1.10 - 1), abs=0.1)
    assert got["in_place"]["radiation_efficiency"] == 0.9 and got["bare"]
    assert gap_port_from_board(pcb) == got["board"]["port"]
    # the shipped file holds the flex, not the solver's stand-in slab
    text = pcb.read_text()
    assert "(thickness 0.05)" in text and "Polyimide" in text and '"J1"' in text
    side = json.loads(Path(got["result_file"]).read_text())
    assert side["result"]["length_mm"] == got["length_mm"] and side["environment"] == WALL
    assert json.loads(json.dumps(got)) == got


def test_a_hair_of_margin_is_said(tmp_path, _stand_in):
    _stand_in.worst = -10.2
    kw = {"environment": WALL, "band_hz": [2.44e9, 2.46e9]}
    got = openems_synthesize_antenna("dipole", F0, str(tmp_path / "a.kicad_pcb"), **kw)
    assert got["met"] and any("only 0.2 dB" in n for n in got["notes"])
    _stand_in.worst = -13.0
    got = openems_synthesize_antenna("dipole", F0, str(tmp_path / "b.kicad_pcb"), **kw)
    assert got["met"] and not any("met by only" in n for n in got["notes"])


def test_a_board_already_there_is_kept(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text("(kicad_pcb mine)")
    (tmp_path / "a.antenna_result.json").write_text("{}")
    got = openems_synthesize_antenna("dipole", F0, str(pcb), max_solves=0)
    assert got["ok"] and Path(got["replaced"]["path"]).read_text() == "(kicad_pcb mine)"
    assert (tmp_path / "a.replaced-1.antenna_result.json").read_text() == "{}"


def test_without_a_wall_a_flex_result_says_it_needs_one(tmp_path, _stand_in):
    got = openems_synthesize_antenna("dipole", F0, str(tmp_path / "a.kicad_pcb"))
    assert "free_space" in got and any("wall" in n for n in got["notes"])


def test_zero_solves_writes_the_start_and_calls_it_untuned(tmp_path):
    pcb = tmp_path / "a.kicad_pcb"
    got = openems_synthesize_antenna("slot", F0, str(pcb), substrate="fr4", max_solves=0)
    assert got["ok"] and not got["met"] and pcb.is_file()
    assert any(n.startswith("NOT SOLVED") for n in got["notes"])


@pytest.mark.parametrize(("kw", "word"), [
    ({"structure": "yagi"}, "structure"), ({"f0_hz": 13.56e6}, "design_nfc_coil"),
    ({"f0_hz": 2.45}, "hertz"), ({"out_pcb": "a.txt"}, "kicad_pcb"),
    ({"band_hz": [2.48e9, 2.40e9]}, "band_hz"), ({"band_hz": ["2.4e9", 2.5e9]}, "band_hz"),
    ({"band_hz": [2.5e9, 2.6e9]}, "inside it"), ({"band_hz": [2.4e9, None]}, "band_hz"),
    ({"s11_max_db": 10}, "s11_max_db"), ({"s11_max_db": float("nan")}, "s11_max_db"),
    ({"tol_pct": float("nan")}, "tol_pct"), ({"max_solves": True}, "max_solves"),
    ({"out_pcb": "no/such/dir/a.kicad_pcb"}, "no such directory"),
    ({"trace_width_mm": 0}, "trace_width_mm"), ({"trace_width_mm": 0.01}, "etches"),
    ({"substrate": {"base": "flex", "loss_tangent": "x"}}, "loss_tangent"),
    ({"environment": [{**WALL[0], "gap_mm": "x"}]}, "gap_mm"), ({"max_solves": 99}, "max_solves"),
    ({"substrate": {"base": "flex", "er": 3}}, "'er'"),
    ({"environment": [{"shape": "wall", "material": "wood", "thickness_mm": 2}]}, "wood"),
    ({"environment": [{"shape": "box", "materiel": "abs"}]}, "materiel"),
    ({"ground_mm": [30, 40]}, "no ground plane"),
])
def test_bad_input_is_an_error_that_names_it(tmp_path, kw, word):
    base = {"structure": "dipole", "f0_hz": F0, "out_pcb": str(tmp_path / "a.kicad_pcb"),
            "max_solves": 0}
    got = openems_synthesize_antenna(**{**base, **kw})
    assert got["ok"] is False and word in got["error"]
    assert not list(tmp_path.iterdir())


def test_the_docstring_fits_the_tool_list():
    assert len(openems_synthesize_antenna.__doc__) < 2000


# --- the engine ------------------------------------------------------------------

def _figures(pcb, sub, **knobs):
    from silkroute.em.openems.planar_antenna import (
        antenna_layout,
        emit_planar_antenna_board,
        expand_environment,
        solver_substrate,
    )
    from silkroute.em.openems.quick_solve import solve_case
    env = knobs.pop("environment", None)
    lay = antenna_layout("dipole", F0, sub, **knobs)
    slab, bodies, _ = solver_substrate(sub, expand_environment(env, lay["outline"]),
                                       tuple(lay["outline"]), F0)
    emit_planar_antenna_board(lay, slab, pcb)
    got = solve_case(pcb, [gap_port_from_board(pcb)], f0_hz=F0, bodies=bodies or None)
    assert got["ok"] and got["healthy"], got
    return lay, got


@pytest.mark.openems
def test_a_strip_dipole_is_the_textbook_one_and_a_wall_slows_it(tmp_path):
    """Half-wave dipole: resonant at 0.46-0.48 wavelengths, 65-80 ohm, 2.15 dBi."""
    from silkroute.em.openems.backend import OpenEMSBackend
    if not OpenEMSBackend().available()["available"]:
        pytest.skip("openEMS not installed")
    import numpy as np
    from silkroute.em.openems.planar_antenna import resolve_substrate
    air = resolve_substrate({"base": "flex", "thickness_mm": 0.3, "eps_r": 1.0,
                             "loss_tangent": 0, "coverlay": None})
    lay, got = _figures(tmp_path / "air.kicad_pcb", air)
    assert_run_healthy(got["sim"])
    z = got["sim"]["z_in_freq_ohm"]
    f, x = np.array(z["freq_hz"]), np.array(z["im"])
    i = int(np.flatnonzero((x[:-1] < 0) & (x[1:] >= 0))[0])
    tip = lay["outline"][2] - lay["outline"][0] - 1.0
    assert 0.455 < tip * f[i] / C < 0.485
    assert 65 < z["re"][i] < 80
    assert got["farfield"][0]["directivity_dbi"] == pytest.approx(2.15, abs=0.15)
    assert got["farfield"][0]["radiation_efficiency"] > 0.95

    _, wall = _figures(tmp_path / "wall.kicad_pcb", resolve_substrate("flex"),
                       environment=WALL, length_mm=lay["length_mm"])
    assert_run_healthy(wall["sim"])
    assert 0.80 < wall["f_dip_hz"] / got["f_dip_hz"] < 0.95
