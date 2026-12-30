"""A run without ngspice names the tests it left out (#1053).

Each case is a real ``pytest`` in a subprocess over a copy of the suite's conftest, with
a PATH that holds no ngspice (or a stand-in for one), so the result is the same on a
machine that has it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests._missing_tools import TITLE

_HERE = Path(__file__).parent

_OTHER = '''
import pytest


def test_passes():
    pass


@pytest.mark.skip(reason="needs openEMS")
def test_unrelated():
    pass


@pytest.mark.skip(reason="ngspice deck path")
def test_windows_only():
    pass


@pytest.mark.xfail(reason="ngspice is wrong here")
def test_known_red():
    raise AssertionError
'''

_SPICE = '''
import shutil

import pytest


@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not on PATH")
def test_by_mark():
    pass


def test_by_call():
    if not shutil.which("ngspice"):
        pytest.skip("needs ngspice + kicad-cli")
'''

_SPICE_MODULE = '''
import shutil

import pytest

if not shutil.which("ngspice"):
    pytest.skip("ngspice not available", allow_module_level=True)


def test_inside():
    pass
'''

_NO_KICAD = '''
import pytest


@pytest.mark.skip(reason="needs ngspice + kicad-cli to re-run the simulation")
def test_needs_both():
    pass
'''


def _run(tmp_path: Path, files: dict[str, str], *args: str, ngspice: bool = False,
         step_summary: bool = True) -> tuple[str, str]:
    """(stdout, job summary) of a scratch project holding ``files``."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "__init__.py").touch()
    for name in ("conftest.py", "_missing_tools.py", "_withheld_data.py", "_catalog_guard.py"):
        shutil.copy(_HERE / name, tests / name)
    for name, text in files.items():
        (tests / name).write_text(text)
    path = tmp_path / "bin"
    path.mkdir()
    if ngspice:
        binary = path / ("ngspice.exe" if sys.platform == "win32" else "ngspice")
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n")
    env = {k: v for k, v in os.environ.items()
           if k != "GITHUB_STEP_SUMMARY" and not k.startswith("PYTEST_")}
    env["PATH"] = str(path)
    if step_summary:
        env["GITHUB_STEP_SUMMARY"] = str(summary)
    ran = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *args, "tests"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=300, check=False)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    return ran.stdout, summary.read_text()


@pytest.mark.parametrize("args", [(), ("-n", "2")], ids=["plain", "xdist"])
def test_the_summary_names_the_ngspice_tests_and_only_those(tmp_path, args):
    out, summary = _run(tmp_path, {"test_other.py": _OTHER, "test_spice.py": _SPICE,
                                   "test_spice_module.py": _SPICE_MODULE}, *args)
    assert out.count(TITLE) == 1
    assert "tests/test_spice.py: 2" in out
    assert summary.startswith(f"earlier step\n### 3 skipped in 2 files, {TITLE}\n")
    assert summary.count(TITLE) == 1, "one section, not one per xdist worker"
    listed = summary.split("```")[1].split()
    assert listed == ["tests/test_spice.py::test_by_call", "tests/test_spice.py::test_by_mark",
                      "tests/test_spice_module.py"]


def test_no_ngspice_skip_writes_nothing(tmp_path):
    out, summary = _run(tmp_path, {"test_other.py": _OTHER})
    assert TITLE not in out
    assert summary == "earlier step\n"


def test_with_ngspice_installed_nothing_is_claimed(tmp_path):
    """Also not for a test that skips because the other tool it names is absent."""
    out, summary = _run(tmp_path, {"test_other.py": _OTHER, "test_spice.py": _SPICE,
                                   "test_no_kicad.py": _NO_KICAD}, ngspice=True)
    assert "3 passed, 3 skipped" in out
    assert TITLE not in out
    assert summary == "earlier step\n"


def test_outside_github_it_only_prints(tmp_path):
    out, summary = _run(tmp_path, {"test_spice.py": _SPICE}, step_summary=False)
    assert "tests/test_spice.py: 2" in out
    assert summary == "earlier step\n"
