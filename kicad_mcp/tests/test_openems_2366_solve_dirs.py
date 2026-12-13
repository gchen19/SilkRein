"""SR-2366: ``openems_synthesize_ifa``'s ``sim_dir`` is a directory, and every
solve's cost survives the pruning.

Two accounting gaps the round-2 eval (SR-2362) hit on its first recorded run:

1. ``sim_dir`` was a NAME PREFIX — ``sim_dir=…/sim`` wrote ``…/sim_t0_i0`` and
   ``…/sim_polish_i0`` beside ``sim/`` while the gate's files landed inside it.
2. With the default ``keep_sim_dirs="best"`` (SR-2199) the losing solves' folders
   and logs were deleted, and no history row carried a wall time, so "how much
   solver time did this cost" was answerable for the kept solve only.

Solver-free: ``simulate_ifa`` is stubbed (it makes the directory it is given,
the way the real one does) and the engine log is canned text.
"""
from __future__ import annotations

from pathlib import Path

import kicad_mcp.openems.health as health
import kicad_mcp.openems.ifa as _IFA
import kicad_mcp.openems.server as srv
from kicad_mcp.openems.health import engine_timing, run_engine_logged
from kicad_mcp.openems.ifa_tune import solve_cost, solve_dir, solver_time, tune_ifa
from tests.test_openems_ifa import _fake_antenna
from tests.util.rebind import rebind_everywhere

F0 = 2.45e9

_LOG = ("[@        4s] Timestep:         5000 || Speed:  120.0 MC/s "
        "(1.0e-02 s/TS) || Energy: ~1.0e-10 (-35.00dB)\n"
        "Time for 48300 iterations with 334482.00 cells : 57.8 sec\n"
        "Speed: 279.52 MCells/s\n")


def test_solve_dir_joins_inside_sim_dir():
    assert solve_dir(None, "_polish", 0) is None
    assert solve_dir("/w/sim", "", 0) == "/w/sim/tune_i0"
    assert solve_dir("/w/sim", "_t1h2", 3) == "/w/sim/t1h2_i3"
    assert solve_dir("/w/sim", "_polish", 1) == "/w/sim/polish_i1"
    # A trailing slash on the caller's path changes nothing.
    assert solve_dir("/w/sim/", "_polish", 1) == "/w/sim/polish_i1"


def test_engine_timing_reads_the_completion_lines():
    t = engine_timing(_LOG)
    assert t == {"engine_s": 57.8, "engine_cells": 334482,
                 "engine_mcells_per_s": 279.52}
    # An aborted / truncated log says nothing rather than something made up.
    assert engine_timing("Timestep: 10 || Energy: ~1e-3 (- 0.00dB)\n") == {
        "engine_s": None, "engine_cells": None, "engine_mcells_per_s": None}


def test_run_engine_logged_carries_the_engine_timing(tmp_path, monkeypatch):
    def fake_call(fdtd, sim_path, *, log_path, verbose=0, **kw):
        Path(log_path).write_text(_LOG)
        return {}

    monkeypatch.setattr(health, "engine_call", fake_call)
    h = run_engine_logged(object(), tmp_path / "s", nr_timesteps=60000)
    assert h["engine_s"] == 57.8 and h["engine_mcells_per_s"] == 279.52
    assert h["run_timesteps"] == 48300


def test_solve_cost_reads_the_run():
    run = {"engine_health": {"engine_s": 57.8, "engine_mcells_per_s": 279.5,
                             "run_timesteps": 48300},
           "setup": {"cells": 334482}}
    assert solve_cost(run, 61.234) == {
        "wall_s": 61.23, "engine_s": 57.8, "engine_mcells_per_s": 279.5,
        "run_timesteps": 48300, "cells": 334482}
    # A stub without health still gets its wall time.
    assert solve_cost({}, 0.5)["wall_s"] == 0.5


def test_solver_time_totals_the_rows_and_marks_what_was_kept():
    rows = [{"iter": 0, "wall_s": 10.0, "engine_s": 8.0, "sim_path": "/s/tune_i0"},
            {"iter": 1, "wall_s": 12.5, "engine_s": None, "sim_path": "/s/tune_i1"},
            {"iter": 2, "wall_s": 30.0, "engine_s": 25.0, "sim_path": "/s/polish_i0",
             "rig": "polish"}]
    # Without a prune list the rows are read, not written.
    t = solver_time(rows)
    assert t["solves"] == 3 and t["wall_s"] == 52.5 and t["engine_s"] == 33.0
    assert t["engine_rows"] == 2 and t["kept"] is None
    assert t["by_rig"] == {"tune": {"solves": 2, "wall_s": 22.5, "engine_s": 8.0},
                           "polish": {"solves": 1, "wall_s": 30.0, "engine_s": 25.0}}
    assert "kept" not in rows[0]
    # With one, each row says whether its files survived.
    t = solver_time(rows, removed=["/s/tune_i0", "/s/tune_i1"])
    assert [r["kept"] for r in rows] == [False, False, True] and t["kept"] == 1
    # No engine log anywhere: `engine_s` is None rather than 0.
    assert solver_time([{"wall_s": 1.0}])["engine_s"] is None


def _fake_on_disk(monkeypatch):
    """`_fake_antenna`'s physics, plus what the real solver leaves: the
    directory it was handed, a log in it, and the engine's timing."""
    calls = _fake_antenna(monkeypatch, r_ref_ohm=500.0, c_mm_hz=6.9e10)
    inner = _IFA.simulate_ifa

    def fake(*, sim_dir=None, **kw):
        run = inner(sim_dir=sim_dir, **kw)
        if sim_dir is not None:
            Path(sim_dir).mkdir(parents=True, exist_ok=True)
            (Path(sim_dir) / "openems_engine.log").write_text(_LOG)
            run["sim_path"] = sim_dir
        run["engine_health"] = engine_timing(_LOG)
        run["setup"] = {"cells": 334482}
        return run

    rebind_everywhere(monkeypatch, _IFA, "simulate_ifa", fake)
    return calls


def test_every_history_row_records_its_cost(tmp_path, monkeypatch):
    _fake_on_disk(monkeypatch)
    t = tune_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0,
                 sim_dir=str(tmp_path / "run"), height_mm=5.0)
    assert t["ok"] and t["history"]
    for row in t["history"]:
        assert row["wall_s"] >= 0.0
        assert row["engine_s"] == 57.8
        assert row["engine_mcells_per_s"] == 279.52
        assert row["cells"] == 334482


def test_mcp_tool_keeps_solves_inside_sim_dir_and_their_cost_after_pruning(
        tmp_path, monkeypatch):
    _fake_on_disk(monkeypatch)
    monkeypatch.setattr(srv.OpenEMSBackend, "available",
                        lambda self: {"available": True})
    sim = tmp_path / "sim"
    # SR-2442: the row ledger (every row's sim_path, pruned or not) is the FULL
    # record's contract; the compact default keeps sim_path on kept rows only.
    r = srv.openems_synthesize_ifa(f0_hz=F0, max_iter=6, tol_pct=1.0,
                                   height_mm=5.0, sim_dir=str(sim), detail="full")
    assert r["ok"], r.get("error")
    paths = [Path(h["sim_path"]) for h in r["history"]]
    assert len(paths) >= 2
    # Every solve's folder is INSIDE sim/, and nothing was written beside it
    # (the full record itself lands inside sim/ when there is no out_pcb).
    assert all(p.parent == sim for p in paths), paths
    assert sorted(x.name for x in tmp_path.iterdir()) == ["sim"]
    assert r["full_record"] == str(sim / "ifa_result.json")
    assert any(p.name.startswith("polish_i") for p in paths)
    # `best` pruned the losers' folders — and their rows still say what they
    # cost.
    sd = r["sim_dirs"]
    assert sd["policy"] == "best" and sd["removed"]
    gone = {h["iter"] for h in r["history"] if h["sim_path"] in sd["removed"]}
    assert gone
    for h in r["history"]:
        assert h["wall_s"] >= 0.0 and h["engine_s"] == 57.8
    # ... and the result answers "how much solver time" in one field, with
    # each row saying whether its files are still there.
    st = r["solver_time"]
    assert st["solves"] == len(r["history"]) == r["solves"]
    assert st["wall_s"] == round(sum(h["wall_s"] for h in r["history"]), 2)
    assert st["engine_s"] == round(57.8 * len(r["history"]), 2)
    assert st["engine_rows"] == len(r["history"])
    assert st["kept"] == len(sd["kept"]) == 1
    assert [h["iter"] for h in r["history"] if not h["kept"]] == sorted(gone)
    assert set(st["by_rig"]) == {"tune", "polish"}
