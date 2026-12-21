"""#117 — a run a loaded box decided graded as a plain FAIL.

Round 9's brief A timed out in a gate solve at 21 MCells/s; on a quiet box the
same scenario passed at 183. ``box_health`` records the load and the solver's
speed, and flags the run beside its verdict. ``A_GATE_LOG`` is the archived
run's own gate log, cut to the lines the parser reads.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

EVALS = Path(__file__).resolve().parents[2] / "evals"
sys.path.insert(0, str(EVALS))
import box_health  # noqa: E402
import grade  # noqa: E402
import report  # noqa: E402

A_GATE_LOG = """\
FDTD simulation size: 181x161x75 --> 2185575.00 FDTD cells
[@     1m29s] Timestep:          413 || Speed:   10.1 MC/s (2.169e-01 s/TS)
[@     2m07s] Timestep:          826 || Speed:   23.9 MC/s (9.143e-02 s/TS)
Multithreaded Engine: Best performance found using 2 threads.
[@     3m47s] Timestep:         1652 || Speed:   20.5 MC/s (1.066e-01 s/TS)
Time for 48734 iterations with 2185575.00 cells : 5045.54 sec
Speed: 21.11 MCells/s
"""
QUIET = {"samples": 20, "cores": 24, "max": 10.0, "p50": 6.0}


def _run_dir(tmp_path: Path, *, log: str | None = None, speed=None, cells=None) -> Path:
    run = tmp_path / "run"
    (run / "workdir" / "sim" / "gate").mkdir(parents=True)
    if log:
        (run / "workdir" / "sim" / "gate" / "openems_engine.log").write_text(log)
    if speed:
        (run / "workdir" / "b.antenna_verdict.json").write_text(json.dumps(
            {"antennas": {"AE1": {"engine_health": {
                "engine_mcells_per_s": speed, "engine_cells": cells}}}}))
    return run


def test_round9_a_is_flagged_from_its_log(tmp_path):
    h = box_health.attach({"pass": True}, _run_dir(tmp_path, log=A_GATE_LOG))
    assert h["pass"] is True                         # flagged, verdict untouched
    assert h["solver_speed"]["min"] == 21.11
    assert h["infra_suspect"]["suspect"] is True
    assert "2.2 M cell" in h["infra_suspect"]["reasons"][0]
    assert "21.11 MCells/s" in h["infra_suspect"]["reasons"][0]


def test_a_log_cut_before_its_summary_uses_the_running_speed(tmp_path):
    cut = A_GATE_LOG.split("Time for")[0]
    s = box_health.solver_speed(_run_dir(tmp_path, log=cut))
    assert s["min"] == 20.5 and s["slow"][0]["complete"] is False


@pytest.mark.parametrize("speed, cells, suspect", [
    (183.0, 2_038_500, False),      # the quiet re-run of A
    (41.6, 2_038_500, False),       # round 4 A's gate: slow, and it passed
    (27.83, 353_280, False),        # a small solve: set-up dominates
    (21.11, 2_185_575, True),
])
def test_the_floor_applies_to_full_size_solves(tmp_path, speed, cells, suspect):
    h = box_health.attach({}, _run_dir(tmp_path, speed=speed, cells=cells), QUIET)
    assert h["infra_suspect"]["suspect"] is suspect


def test_one_solve_in_three_places_counts_once(tmp_path):
    run = _run_dir(tmp_path, log=A_GATE_LOG, speed=21.11, cells=2_185_575)
    body = json.dumps({"engine_health": {"engine_mcells_per_s": 21.11,
                                         "engine_cells": 2_185_575}})
    (run / "transcript.jsonl").write_text(json.dumps({"type": "user", "message": {
        "content": [{"type": "tool_result", "content": [
            {"type": "text", "text": body}]}]}}) + "\nnot json engine_mcells_per_s\n")
    assert box_health.solver_speed(run)["n_solves"] == 1


def test_a_solve_only_in_the_transcript_is_found(tmp_path):
    run = _run_dir(tmp_path)
    body = json.dumps({"history": [{"engine_mcells_per_s": 18.0, "cells": 1_500_000}]})
    (run / "transcript.jsonl").write_text(json.dumps({"type": "user", "message": {
        "content": [{"type": "tool_result", "content": body}]}}) + "\n")
    assert box_health.attach({}, run)["infra_suspect"]["suspect"] is True


def test_the_load_rule_and_a_run_with_no_solver(tmp_path):
    run = _run_dir(tmp_path)
    assert box_health.attach({}, run, QUIET)["infra_suspect"] == {
        "suspect": False, "reasons": []}
    busy = box_health.attach({}, run, {**QUIET, "p50": 31.0})
    assert busy["solver_speed"] is None
    assert busy["infra_suspect"]["reasons"] == [
        "median load 31 on 24 cores during the session"]


def test_a_regrade_reads_the_recorded_load(tmp_path):
    run = _run_dir(tmp_path)
    (run / "meta.json").write_text(json.dumps({"box_load": {**QUIET, "p50": 40.0}}))
    card = grade.grade_run(run, {"id": "x"})
    assert card["harness"]["infra_suspect"]["suspect"] is True
    assert "solver_speed" in card["harness"]


def test_the_sampler_samples_while_the_body_runs():
    with box_health.BoxSampler(period_s=0.02) as box:
        time.sleep(0.2)
    s = box.summary()
    assert s["samples"] >= 3                         # entry, exit, and between
    assert 0 <= s["p50"] <= s["max"] and s["cores"] >= 1


def test_a_failing_sample_does_not_end_the_run(monkeypatch):
    def boom():
        raise OSError
    monkeypatch.setattr(box_health.os, "getloadavg", boom)
    with box_health.BoxSampler(period_s=0.01) as box:
        pass
    assert box.summary()["p50"] is None


def test_the_trend_names_suspect_runs_apart(tmp_path, capsys):
    runs = []
    for label, reasons in (("bad", ["slow solve"]), ("good", [])):
        d = tmp_path / "antenna" / label
        d.mkdir(parents=True)
        (d / "scorecard.json").write_text(json.dumps({
            "scenario": "antenna", "pass": False, "layers": {},
            "harness": {"infra_suspect": {"suspect": bool(reasons), "reasons": reasons}}}))
        runs.append(report.load_run(d))
    report.print_trend(runs)
    out = capsys.readouterr().out
    assert "1 infra-suspect run(s) (marked !infra), 1 of them FAIL" in out
    assert "antenna bad: slow solve" in out and "antenna good:" not in out
