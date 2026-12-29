"""The schematic-regeneration benchmark's own tests, run where CI looks (#1032).

``experiments/`` is outside the suite, so its frozen scorer could misread a newer KiCad and nothing
went red. Each file runs in a process of its own: the experiment's modules have names (``run``,
``collect``, ``corpus``) that must not be imported into the suite.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

HOME = Path(__file__).resolve().parents[2] / "experiments" / "schematic_regen_812"


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-ins for kicad-cli are POSIX scripts")
@pytest.mark.parametrize("name", ["test_harness.py", "test_scorer.py"])
def test_the_benchmarks_own_tests_pass(name: str) -> None:
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", name],
                          cwd=HOME, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-1000:]
    assert " passed" in done.stdout
