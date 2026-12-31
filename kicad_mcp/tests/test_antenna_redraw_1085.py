"""The committed 2.4 GHz antenna drawn again with ``construct_antenna`` (#1085).

The solves are recorded in design/antenna_redraw_1085/; nothing here runs a solver."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "antenna_redraw_bench.py"
_spec = importlib.util.spec_from_file_location("antenna_redraw_bench", SCRIPT)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


@pytest.mark.parametrize("which", list(bench.RIMS))
def test_the_kit_writes_the_committed_boards_copper(tmp_path: Path, which: str) -> None:
    rim = bench.RIMS[which]
    pcb, port = bench.board("committed", tmp_path)
    first = bench.copper(pcb, port)
    pcb, at = bench.board(which, tmp_path)
    again = bench.copper(pcb, at, rim)
    assert set(first) == set(again) == {"F.Cu", "B.Cu"}
    assert sum(len(v) for v in first.values()) == 8
    for layer in first:
        assert bench.apart(first[layer], again[layer]) < 0.01
    assert at["at"] == pytest.approx([v + rim for v in port["at"]])
    assert at["width_mm"] == port["width_mm"]


def test_the_boards_have_one_laminate_and_one_via(tmp_path: Path) -> None:
    got = {}
    for which in bench.BOARDS:
        rim = bench.RIMS.get(which, 0.0)
        pcb, port = bench.board(which, tmp_path)
        model = bench.board_model(pcb, port, f0_hz=bench.F0_HZ)
        (slab,), (via,) = model["dielectrics"], model["vias"]
        got[which] = [slab["eps_r"], slab["tan_delta"], *slab["z_mm"], via["r_mm"], *via["z_mm"],
                      *(v - rim for v in via["at"]),
                      slab["x_mm"][1] - slab["x_mm"][0] - 2 * rim,
                      slab["y_mm"][1] - slab["y_mm"][0] - rim]
    for which in bench.RIMS:
        assert got[which] == pytest.approx(got["committed"])


def test_the_default_board_has_the_kits_own_margin() -> None:
    from silkrein.em.openems.planar_antenna import resolve_substrate
    assert bench.RIMS["default"] == resolve_substrate("fr4")["edge_mm"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_the_default_board_passes_drc_as_it_is_written(tmp_path: Path) -> None:
    from silkrein.authoring.project_file import ensure_project_file
    pcb, _port = bench.board("default", tmp_path)
    ensure_project_file(pcb, fab_profile="jlcpcb_2layer")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(tmp_path / "drc.json"), str(pcb)], check=True, capture_output=True)
    drc = json.loads((tmp_path / "drc.json").read_text())
    assert drc["violations"] == drc["unconnected_items"] == []


def test_a_triangle_is_no_rectangle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pcb, port = bench.board("flush", tmp_path)
    model = bench.board_model(pcb, port, f0_hz=bench.F0_HZ)
    top = next(layer for layer in model["layers"] if layer["name"] == "F.Cu")["top"]
    arm = max(top, key=lambda p: max(x for x, _y in p["outer"]))
    del arm["outer"][2]
    monkeypatch.setattr(bench, "board_model", lambda *_a, **_k: model)
    with pytest.raises(ValueError, match="no rectangle"):
        bench.copper(pcb, port, 0.001)


def test_apart_is_the_area_only_one_covers() -> None:
    whole, halves = [(0, 0, 4, 2)], [(0, 0, 2, 2), (1, 0, 4, 2)]
    assert bench.apart(whole, halves) == 0
    assert bench.apart(whole, [(0, 0, 4, 1.5)]) == 2
    assert bench.apart(whole, [(1, 0, 5, 2)]) == 4


def test_the_rule_allows_the_estimates_own_error() -> None:
    first = {"dip_hz": 2.47e9, "worst_db": -14.0, "efficiency": 0.93}
    off = bench.misses(first, {"dip_hz": 2.47e9 * 0.985, "worst_db": -12.5, "efficiency": 0.95})
    assert [(round(a, 2), bar) for a, bar in off.values()] == [(-1.5, 1.2), (1.5, 1.8), (2.0, 3.5)]
    assert len(bench.misses(first, {"dip_hz": 2.47e9, "worst_db": -14.0})) == 2


def test_the_report_says_what_fails(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    rows = tmp_path / "rows.jsonl"
    rows.write_text("".join(json.dumps(r) + "\n" for r in (
        {"board": "committed", "engine": "emerge", "ok": True, "dip_hz": 2.47e9, "worst_db": -14.0},
        {"board": "rim", "engine": "emerge", "ok": True, "dip_hz": 2.40e9, "worst_db": -13.0},
        {"board": "flush", "engine": "openems", "ok": False, "error": "no port"},
        *({"board": b, "engine": "openems", "ok": True, "dip_hz": 2.4e9, "worst_db": -13.0,
           "efficiency": 0.9} for b in ("committed", "rim")),
        {"board": "tuned", "engine": "t", "ok": False, "error": "no gain"},
        {"board": "tuned", "engine": "t", "ok": True, "met": False, "from": 1, "to": 2,
         "solves": 3, "bands": [{"dip_hz": 2.6e9, "worst_db": -4.0}]})))
    assert bench.main(["--rows", str(rows), "report"]) == 0
    out = capsys.readouterr().out
    assert "dip, %: -2.83, allowed 1.2: FAILS" in out
    assert "dB: +1.00, allowed 1.8: holds" in out
    assert "openems flush: REFUSED: no port" in out
    assert "tuned: REFUSED: no gain" in out
    assert "worst -4.0 dB, the bar is MISSED" in out
    assert out.count("efficiency: not compared") == 1          # neither emerge row has one
    assert out.count(", allowed ") == 5                        # the committed board has no line
    assert "NOT COMPARED" not in out


@pytest.mark.parametrize("first", [None, {"ok": False, "error": "busy"}])
def test_the_report_says_when_there_is_nothing_to_compare_with(
        tmp_path: Path, capsys: pytest.CaptureFixture, first: dict | None) -> None:
    rows = tmp_path / "rows.jsonl"
    rows.write_text("".join(json.dumps(r) + "\n" for r in (
        *([{"board": "committed", "engine": "openems", **first}] if first else []),
        {"board": "rim", "engine": "openems", "ok": True, "dip_hz": 2.4e9, "worst_db": -13.0},
        {"board": "tuned", "engine": "t", "ok": True, "met": False, "from": 1, "to": 2,
         "solves": 3, "bands": [{"dip_hz": None, "worst_db": -1.0}]})))
    assert bench.main(["--rows", str(rows), "report"]) == 0
    out = capsys.readouterr().out
    assert "NOT COMPARED" in out
    assert "holds" not in out
    assert "3 solves: no resonance, worst -1.0 dB, the bar is MISSED" in out


@pytest.mark.parametrize("engine", list(bench.ENGINES))
def test_a_solve_without_a_resonance_is_kept_and_the_next_board_solved(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture,
        engine: str) -> None:
    from silkrein.em.openems import server
    why = "no resonance feature anywhere in 1.343-3.541 GHz"
    monkeypatch.setattr(server, "openems_antenna_gate",
                        lambda *_a, **_k: {**_gate([why]), "resonance": None})
    monkeypatch.setattr(bench, "antenna_estimate", lambda *_a, **_k: {
        "ok": True, "f_dip_hz": None, "worst_in_band_db": -13.0, "structure_class": "trace",
        "efficiency": {"radiation_efficiency": 0.9}, "z_at_f0_ohm": [1, 2]})
    rows = tmp_path / "rows.jsonl"
    assert bench.main(["--rows", str(rows), "solve", "--engine", engine,
                       "--boards", "committed,rim"]) == 1
    got = [json.loads(line) for line in rows.read_text().splitlines()]
    assert [r["board"] for r in got] == ["committed", "rim"]
    assert all(not r["ok"] and "no resonance" in r["error"] and r["worst_db"] == -13.0
               for r in got)
    assert bench.main(["--rows", str(rows), "report"]) == 0
    assert capsys.readouterr().out.count("REFUSED: no resonance") == 2


def test_a_scatter_solve_without_a_resonance_is_kept(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bench, "emerge_solve", lambda *_a, **_k: {"ok": True})
    monkeypatch.setattr(bench, "_reading", lambda *_a: {
        "f_dip_hz": None, "worst_in_band_db": -1.0, "efficiency": {"radiation_efficiency": 0.9}})
    rows = tmp_path / "rows.jsonl"
    assert bench.main(["--rows", str(rows), "scatter"]) == 1
    assert [json.loads(line)["ok"] for line in rows.read_text().splitlines()] == [False] * 3


def _gate(reasons: list[str]) -> dict:
    return {"ok": True, "passed": not reasons, "reasons": reasons, "port": {},
            "resonance": {"f_hz": 2.48e9}, "s11": {"in_band_max_db": -13.0, "f_min_hz": 2.4e9},
            "mesh": {"estimated_cells": 7, "edges_off_line": {"count": 4}},
            "engine_health": {"last_timestep": 9, "final_energy_db": -50.0, "verdict": "decayed"}}


@pytest.mark.parametrize(("reasons", "code"), [
    ([], 0), (["in-band |S11| -9 dB is over the bar"], 0),
    (["rig failure: |S11| reaches +0.17 dB on a passive port"], 1)])
def test_a_gate_run_is_kept_unless_it_is_void(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                              reasons: list[str], code: int) -> None:
    from silkrein.em.openems import server
    asked = {}

    def gate(pcb: str, _ref: str, _f0: float, **kw: object) -> dict:
        asked.update(kw, pcb=Path(pcb))
        return _gate(reasons)

    monkeypatch.setattr(server, "openems_antenna_gate", gate)
    rows = tmp_path / "rows.jsonl"
    assert bench.main(["--rows", str(rows), "solve", "--engine", "openems",
                       "--boards", "committed"]) == code
    row = json.loads(rows.read_text())
    assert asked["port"] == bench.PORT["committed"]
    assert Path(asked["sim_dir"]) != asked["pcb"].parent       # the gate empties it
    if code:
        assert not row["ok"]
        assert "rig failure" in row["error"]
    else:
        assert (row["dip_hz"], row["worst_db"], row["edges_off_line"]) == (2.48e9, -13.0, 4)
        assert row["reasons"] == reasons


def test_nothing_is_solved_that_could_not_be_kept(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def never(*_a: object, **_k: object) -> dict:
        pytest.fail("it solved")

    monkeypatch.setitem(bench.ENGINES, "emerge", never)
    monkeypatch.setattr(bench, "emerge_solve", never)
    monkeypatch.setattr(bench, "construct_antenna", never)
    for command in (["solve", "--engine", "emerge"], ["scatter"], ["tune"]):
        with pytest.raises(FileNotFoundError):
            bench.main(["--rows", str(tmp_path / "none" / "rows.jsonl"), *command])
    assert bench.main(["--rows", str(tmp_path / "rows.jsonl"), "solve", "--engine", "emerge",
                       "--boards", "committed, flush"]) == 2


def test_the_tuner_starts_from_the_wrong_lengths(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def tuner(_pcb: str, _bands: list, *, drawing: dict, max_solves: int) -> dict:
        got = {k: drawing["params"][k]["value"] for k in bench.WRONG}
        assert got == bench.WRONG != {"arm": 18.1355, "tap": 4.2838}
        assert max_solves > 0
        return {"ok": True, "met": False, "stop_reason": "no further gain", "drawing": drawing,
                "history": [1, 2], "bands": []}

    monkeypatch.setattr(bench, "construct_antenna", tuner)
    rows = tmp_path / "rows.jsonl"
    assert bench.main(["--rows", str(rows), "tune"]) == 0
    row = json.loads(rows.read_text())
    assert (row["met"], row["stop_reason"], row["solves"]) == (False, "no further gain", 2)


def test_the_scatter_changes_what_it_names(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    def solver(model: dict, **_: object) -> dict:
        seen.append((round(model["dielectrics"][0]["x_mm"][1], 4), round(model["bbox_mm"][3], 4),
                     sum(len(layer["top"]) for layer in model["layers"])))
        return {"ok": True}

    monkeypatch.setattr(bench, "emerge_solve", solver)
    monkeypatch.setattr(bench, "_reading", lambda *_a: {
        "f_dip_hz": 2.47e9, "worst_in_band_db": -14.0,
        "efficiency": {"radiation_efficiency": 0.9}})
    assert bench.main(["--rows", str(tmp_path / "rows.jsonl"), "scatter"]) == 0
    assert seen == [(35.001, 28.9812, 8), (35.002, 28.9822, 8), (35.0, 28.9802, 7)]


def test_the_recorded_rows_hold_the_rule() -> None:
    rows = [json.loads(line) for line in (bench.HOME / "rows.jsonl").read_text().splitlines()]
    for engine, figures in (("emerge", 3), ("openems", 2)):
        mine = {r["board"]: r for r in rows if r["engine"] == engine}
        for which in bench.RIMS:
            off = bench.misses(mine["committed"], mine[which])
            assert len(off) == figures
            assert all(abs(a) <= bar for a, bar in off.values()), (engine, which, off)
    gate = [r for r in rows if r["engine"] == "openems"]
    assert len(gate) == len(bench.BOARDS)
    assert all(r["passed"] and r["health"]["verdict"] == "decayed" for r in gate)
    # What the page calls EMerge's scatter: the committed board, changed in nothing that matters.
    same = [r for r in rows if r["engine"] == "emerge" and r["board"].startswith("committed")]
    assert len(same) == 4
    dips, worst = [r["dip_hz"] for r in same], [r["worst_db"] for r in same]
    assert 100 * (max(dips) / min(dips) - 1) == pytest.approx(0.2, abs=0.02)
    assert max(worst) - min(worst) == pytest.approx(0.42, abs=0.005)
    (tuned,) = [r for r in rows if r["board"] == "tuned"]
    assert tuned["met"]
    assert tuned["bands"][0]["worst_db"] <= mine_rim(rows) + 1.8


def mine_rim(rows: list[dict]) -> float:
    return next(r["worst_db"] for r in rows if (r["board"], r["engine"]) == ("rim", "emerge"))
