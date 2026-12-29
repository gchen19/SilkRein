"""Tests of run.py and collect.py: no build may vanish, and none may be read back from an earlier run.

    python -m pytest test_harness.py

No KiCad and no pipeline: a small script stands in for the child process that builds.
The published builds are read from test_data/builds.json, which reduce_builds.py makes.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect
import reduce_builds
import run

HERE = Path(__file__).resolve().parent

DIES = "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
REFUSES = ("import json, pathlib, sys\n(pathlib.Path(sys.argv[3]) / 'build.json').write_text("
           "json.dumps({'arm': sys.argv[4], 'stage': 'build_project', 'error': 'refused'}))\n")


def test_the_scorer_is_the_frozen_one():
    assert run.check_frozen() == json.loads((HERE / "scorer.lock.json").read_text())["sha256"]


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


@pytest.fixture
def published(tmp_path) -> Path:
    """The published builds, reduced to numbers (reduce_builds.py), laid out as run.py leaves them."""
    out = tmp_path / "published"
    for build, files in json.loads((HERE / "test_data" / "builds.json").read_text()).items():
        (out / build).mkdir(parents=True)
        for name, said in files.items():
            (out / build / name).write_text(json.dumps(said))
    return out


def test_the_published_builds_still_give_the_published_results(published, tmp_path, monkeypatch):
    assert len(_collect(published, tmp_path / "results", monkeypatch)) == 26
    assert (tmp_path / "results" / "results.json").read_bytes() == (HERE / "results.json").read_bytes()


def test_the_test_data_holds_only_what_may_be_published(published):
    text = (HERE / "test_data" / "builds.json").read_text()
    assert reduce_builds.reduce_builds(published) == json.loads(text)
    assert not [word for word in ("/Users/", "/home/", "/private/", "traceback") if word in text]


def test_a_value_that_would_carry_a_circuit_is_refused(published):
    score = published / "S" / "relaxed_1" / "score.json"
    said = json.loads(score.read_text())
    said["netlist"]["parts_missing"] = ["R1"]
    score.write_text(json.dumps(said))
    with pytest.raises(SystemExit, match="parts_missing"):
        reduce_builds.reduce_builds(published)


DELIVERS = ("import json, pathlib, sys\nhome = pathlib.Path(sys.argv[3])\n(home / 'bundle').mkdir()\n"
            "(home / 'bundle' / 'regen.kicad_sch').write_text('(kicad_sch)')\n(home / 'build.json').write_text("
            "json.dumps({'arm': sys.argv[4], 'stage': 'done', 'seconds': 1.0}))\n")


def test_a_scorer_that_runs_too_long_is_a_failed_score_and_the_run_goes_on(tmp_path, child, monkeypatch):
    child(DELIVERS)
    monkeypatch.setattr(run, "SCORE_SECONDS", 0.001, raising=False)     # less than Python needs to start
    out = tmp_path / "out"
    _run_all(out, monkeypatch, "--only", "S", "M1", "--repeats", "1", "--jobs", "1")
    logged = [json.loads(line) for line in (out / "rows.jsonl").read_text().splitlines()]
    assert [(r["slot"], r["schematic"], r["score"]) for r in logged] == [
        (slot, True, {"scorer_failed": "stopped after 0.001 s"}) for slot in ("S", "M1")]
    for row in _collect(out, tmp_path / "results", monkeypatch):
        assert row["delivered"]
        assert not row["faithful"]
        assert not row["as_clean"]
        assert row["failures"] == {"netlist_unchecked": 1, "erc_unchecked": 1, "drawing_unchecked": 1}


def test_a_delivered_build_without_a_score_stops_the_collection(published, tmp_path, monkeypatch):
    (published / "S" / "relaxed_1" / "score.json").unlink()
    with pytest.raises(SystemExit, match=r"score\.json.*S/relaxed_1"):
        _collect(published, tmp_path / "results", monkeypatch)
    assert not (tmp_path / "results").exists()


def test_a_refusal_by_sch_to_spec_keeps_its_reason(tmp_path, monkeypatch, capsys):
    home = tmp_path / "out" / "S" / "shipped_1"
    home.mkdir(parents=True)
    (home / "build.json").write_text(json.dumps(
        {"arm": "shipped", "stage": "sch_to_spec", "seconds": 0.1,
         "intake": {"ok": False, "reason": "kicad-cli not found at /some/where/kicad-cli"}}))
    (row,) = _collect(tmp_path / "out", tmp_path / "results", monkeypatch)
    assert row["refusal"] == "kicad-cli not found at kicad-cli"
    assert "kicad-cli not found" in capsys.readouterr().out


def test_the_run_prints_the_reason_of_a_refusal_by_sch_to_spec(tmp_path, child, monkeypatch, capsys):
    child("import json, pathlib, sys\n(pathlib.Path(sys.argv[3]) / 'build.json').write_text(json.dumps({'arm':"
          " sys.argv[4], 'stage': 'sch_to_spec', 'intake': {'ok': False, 'reason': 'no netlist'}}))\n")
    _run_all(tmp_path / "out", monkeypatch, "--only", "S", "--repeats", "1")
    assert capsys.readouterr().out.count("no netlist") == 3


def test_a_failed_score_survives_the_reduction_without_what_the_scorer_said(published, tmp_path, monkeypatch):
    home = published / "S" / "relaxed_1"
    (home / "score.json").write_text(json.dumps({"scorer_failed": "Traceback: /some/where/sheet.kicad_sch"}))
    full = _collect(published, tmp_path / "full", monkeypatch)
    reduced = reduce_builds.reduce_builds(published)
    assert "/some/where" not in json.dumps(reduced)
    (home / "score.json").write_text(json.dumps(reduced["S/relaxed_1"]["score.json"]))
    assert _collect(published, tmp_path / "reduced", monkeypatch) == full
