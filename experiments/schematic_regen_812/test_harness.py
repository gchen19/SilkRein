"""Tests of run.py and collect.py: no build may vanish, and none may be read back from an earlier run.

    python -m pytest test_harness.py

No KiCad and no pipeline: a small script stands in for the child process that builds.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect
import run

DIES = "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
REFUSES = ("import json, pathlib, sys\n(pathlib.Path(sys.argv[3]) / 'build.json').write_text("
           "json.dumps({'arm': sys.argv[4], 'stage': 'build_project', 'error': 'refused'}))\n")


@pytest.fixture
def child(tmp_path, monkeypatch):
    """Put a script of ours in the place of ``run.py one``."""
    def use(code: str) -> None:
        script = tmp_path / "child.py"
        script.write_text(code)
        monkeypatch.setattr(run, "__file__", str(script))
    return use


def _collect(out: Path, results: Path, monkeypatch) -> list[dict]:
    monkeypatch.setattr(sys, "argv", ["collect.py", str(out), str(results)])
    collect.main()
    return json.loads((results / "results.json").read_text())


def _run_all(out: Path, monkeypatch, *more: str) -> None:
    monkeypatch.setattr(sys, "argv", ["run.py", "all", str(out.parent), str(out), *more])
    run.main()


def test_a_build_that_dies_is_a_row_of_the_results(tmp_path, child, monkeypatch):
    child(DIES)
    out = tmp_path / "out"
    _run_all(out, monkeypatch, "--only", "S", "--repeats", "1")
    rows = _collect(out, tmp_path / "results", monkeypatch)
    assert [(r["arm"], r["stage"], r["delivered"]) for r in rows] == [
        (arm, "died", False) for arm in ("shipped", "relaxed", "open")]
    assert all(r["refusal"] == "exit code -9" for r in rows)


def test_a_second_run_into_the_same_folder_is_refused_and_changes_nothing(tmp_path, child, monkeypatch):
    child(REFUSES)
    out = tmp_path / "out"
    _run_all(out, monkeypatch, "--only", "S", "--repeats", "1")
    before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
    child(DIES)
    with pytest.raises(SystemExit, match="S/shipped_1"):
        _run_all(out, monkeypatch, "--repeats", "1")
    assert {p: p.read_bytes() for p in out.rglob("*") if p.is_file()} == before


def test_another_project_may_go_into_the_same_folder(tmp_path, child, monkeypatch):
    child(REFUSES)
    out = tmp_path / "out"
    for slot in ("S", "M1"):
        _run_all(out, monkeypatch, "--only", slot, "--repeats", "1")
    rows = _collect(out, tmp_path / "results", monkeypatch)
    assert [r["slot"] for r in rows] == ["S"] * 3 + ["M1"] * 3


def test_a_build_folder_without_a_record_stops_the_collection(tmp_path, monkeypatch):
    (tmp_path / "out" / "S" / "shipped_1").mkdir(parents=True)
    with pytest.raises(SystemExit, match="S/shipped_1"):
        _collect(tmp_path / "out", tmp_path / "results", monkeypatch)
    assert not (tmp_path / "results").exists()
