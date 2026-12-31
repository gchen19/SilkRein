"""#1236 — a finding of the comparison eval that needs KiCad's pcbnew is reported as not
run, with the reason in one line, when no Python that has it is named."""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_EVAL = Path(__file__).resolve().parents[2] / "experiments" / "mcp_vs_cli_1137"

#: A finding that needs pcbnew one way or the other, one that is there, one that is fixed.
_CHECKS = {
    "a-measures": "run.measure(run.tmp, None); raise KeyError('geom')",
    "b-own-script": "M.run([M.kpy(), '-c', 'pass']); raise KeyError('geom')",
    "c-there": "return {'fixed': False, 'measured': 1}",
    "d-fixed": "return {'fixed': True, 'measured': 1}",
}


@pytest.fixture
def backtest(tmp_path):
    """A copy of the runner whose findings are the ones above: ``(names) -> (exit code, rows)``."""
    for name in ("backtest.py", "measure.py"):
        shutil.copy(_EVAL / name, tmp_path)
    for name, body in _CHECKS.items():
        (tmp_path / "findings" / name).mkdir(parents=True)
        (tmp_path / "findings" / name / "check.py").write_text(
            f"import measure as M\nTITLE = 't'\ndef check(run):\n    {body}\n")

    def run(python, *names):
        got = subprocess.run([sys.executable, "backtest.py", *names], cwd=tmp_path, text=True,
                             capture_output=True, check=False,
                             env={"PATH": "/usr/bin:/bin", "KICAD_PY": str(python)})
        assert not got.stderr, got.stderr
        return got.returncode, got.stdout.splitlines()
    return run


@pytest.fixture(params=["no such file", "no pcbnew"])
def without(request, tmp_path):
    if request.param == "no such file":
        return tmp_path / "nowhere" / "python3"
    # -S: without the site-packages, which may hold one
    fake = tmp_path / "python-without"
    fake.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n')
    fake.chmod(0o755)
    return fake


def test_a_check_that_needs_pcbnew_is_not_run_and_says_why(backtest, without):
    code, lines = backtest(without)
    state = {ln[12:].split()[0]: ln[:12].strip() for ln in lines}
    assert state == {"a-measures": "NOT RUN", "b-own-script": "NOT RUN",
                     "c-there": "STILL THERE", "d-fixed": "fixed"}
    assert all("KICAD_PY" in ln for ln in lines[:2]) and code == 2


def test_not_run_is_not_everything_fixed(backtest, without, tmp_path):
    assert backtest(without, "a-measures", "d-fixed")[0] == 2
    rows = {r["finding"]: r for r in json.loads((tmp_path / "last_check.json").read_text())}
    assert "KICAD_PY" in rows["a-measures"]["not_run"] and "fixed" not in rows["a-measures"]
    assert backtest(without, "c-there", "d-fixed")[0] == 1      # neither needs it
    assert backtest(without, "d-fixed")[0] == 0


def test_every_committed_check_asks_for_the_python_first():
    """A check that takes ``measure.KPY`` as it is dies later, on what the script did not write."""
    checks = [d / "check.py" for d in sorted((_EVAL / "findings").iterdir())
              if (d / "check.py").exists()]
    assert checks and not [c.parent.name for c in checks if re.search(r"\bKPY\b", c.read_text())]


def test_a_python_that_has_pcbnew_is_used(monkeypatch, tmp_path):
    (tmp_path / "pcbnew.py").write_text("")
    monkeypatch.setenv("KICAD_PY", sys.executable)
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")                  # measure.py adds to it
    spec = importlib.util.spec_from_file_location("measure_1236", _EVAL / "measure.py")
    measure = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(measure)
    assert measure.kpy() == sys.executable
