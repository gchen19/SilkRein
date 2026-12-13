"""The SR-931 working-directory guard, exercised against a real deletion.

Issue SR-931: three nightlies on the same head produced three different failure
sets, all path errors, all passing serially. The cause is not in any of the
failing tests — ``os.getcwd()`` raises ``FileNotFoundError`` on its own, so the
directory the worker was standing in had been unlinked. Whatever unlinks it,
the run afterwards reports whichever CWD-sensitive tests happened to be
scheduled onto that worker, which is why three nights named three different
sets and none of them named the event.

``tests/conftest.py`` now turns that into ONE attributed failure and puts the
worker back. This file proves both halves the only way that means anything:
by actually deleting a running pytest's working directory.

The inner run is a real ``pytest`` in a subprocess over a copy of the guard, so
the thing under test is the hook as it ships, not a re-implementation. Copying
the conftest (rather than pointing the inner run at the suite) keeps the inner
session free of this suite's collection cost and plugins.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_CONFTEST = Path(__file__).with_name("conftest.py")

#: Two tests. The first walks into a directory and deletes it — the shape of
#: the accident, without needing to know who commits it in CI. The second is an
#: ordinary test that would fail with a bare `FileNotFoundError` (and take
#: every later CWD-sensitive test with it) if the guard were not there.
_INNER = '''
import os
import shutil
from pathlib import Path


def test_a_poisons_the_cwd(tmp_path):
    doomed = tmp_path / "doomed"
    doomed.mkdir()
    os.chdir(doomed)
    shutil.rmtree(doomed)


def test_b_is_the_messenger(monkeypatch, tmp_path):
    # The victim shape from the nightly, verbatim: monkeypatch.chdir() reads
    # os.getcwd() before it moves anywhere, so it raises on a dead CWD.
    monkeypatch.chdir(tmp_path)
    assert Path.cwd() == tmp_path


def test_c_runs_in_a_healthy_cwd():
    assert os.getcwd()
'''


def _run_inner(tmp_path: Path, *, guard: bool = True) -> subprocess.CompletedProcess:
    if guard:
        shutil.copy(_CONFTEST, tmp_path / "conftest.py")
    else:
        (tmp_path / "conftest.py").write_text("")
    (tmp_path / "test_inner_931.py").write_text(_INNER)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "no:randomly",
         "-q", "test_inner_931.py"],
        cwd=tmp_path, capture_output=True, text=True, timeout=300, check=False)


@pytest.fixture(scope="module")
def inner(tmp_path_factory) -> subprocess.CompletedProcess:
    return _run_inner(tmp_path_factory.mktemp("cwd_guard"))


def test_exactly_one_test_is_lost(inner):
    """The cascade is the bug. One deletion must cost one test, not the tail of
    the run — three nightlies lost 2, 4 and 6 tests to a single event.

    It reports as an ERROR, not a failure, and that is the honest shape: the
    guard runs in ``pytest_runtest_setup``, so the test never executed and its
    own verdict is unknown.
    """
    assert "2 passed" in inner.stdout and "1 error" in inner.stdout, inner.stdout[-3000:]


def test_the_failure_names_the_event_and_the_previous_test(inner):
    """An unattributable red is what SR-931 already had. The message has to carry
    enough to bisect from: that the CWD died, and what ran immediately before
    it on this worker."""
    out = inner.stdout
    assert "SR-931" in out, out[-3000:]
    assert "working directory was deleted out from under it" in out, out[-3000:]
    assert "test_a_poisons_the_cwd" in out, (
        "the failure must name the previous test on this worker — that name is "
        f"the only lead the nightly gets:\n{out[-3000:]}")


def test_the_messenger_is_not_blamed_for_a_real_failure(inner):
    """It failed before it ran; the report must say so rather than reading as a
    defect in ``test_b``."""
    assert "This test is the messenger, not the cause" in inner.stdout


def test_the_worker_is_put_back(inner):
    """``test_c`` runs after the recovery and must see a live CWD. Without the
    restore it fails the same way, and so does everything after it."""
    out = inner.stdout
    assert "test_c_runs_in_a_healthy_cwd" not in out.split("short test summary")[-1], (
        f"test_c should have passed after the recovery:\n{out[-3000:]}")


def test_the_recovery_is_visible_as_a_warning(inner):
    """Under xdist the worker's terminal summary never reaches the master, so
    the warning is what carries a *second* or later recovery into the log."""
    assert "CWD died before" in inner.stdout, inner.stdout[-3000:]


def test_without_the_guard_the_same_deletion_cascades(tmp_path):
    """The control. Run the identical scenario with an EMPTY conftest: the
    deletion must take BOTH later tests down with a bare `FileNotFoundError`
    and name nothing — the 08-10/08-11/08-12 shape exactly.

    Without this arm the guard's own tests would pass just as well if pytest
    happened to recover on its own, and the claim "this is what stops the
    cascade" would be untested.
    """
    out = _run_inner(tmp_path, guard=False).stdout
    assert "2 failed" in out or "2 errors" in out, (
        f"expected the unguarded run to lose both later tests:\n{out[-3000:]}")
    assert "FileNotFoundError" in out, out[-3000:]
    assert "SR-931" not in out, "the empty-conftest control must not load the guard"
