"""SR-810 — a test that HANGS must be named in the job log while it is hanging.

The `remainder` shard of nightly-heavy was cancelled at its 180-min cap on
seven consecutive nights (08-16..08-22) with no verdict for ANY of its 95
tests, because two of them never returned from ``pytest_runtest_protocol``
(SR-1084). SR-810's exit criterion is "no shard cancelled-at-cap with nothing to
show", and the session-exit watchdog shipped in SR-1072 cannot deliver it: with
a worker stuck inside a test, ``pytest_sessionfinish`` is never reached, so
that watchdog never arms.

The per-test watchdog in ``conftest.py`` (``KICAD_MCP_TEST_WATCHDOG_S``) is
the instrument that can. These tests hold it to the three properties it has
to have, and each one would fail if the instrument were quietly broken:

  * it FIRES, naming the hung test's node id — and does so LIVE, proven by
    reading the log of a run that is killed while the test is still hanging
    (the assertion that separates a real instrument from one whose output is
    stuck in pytest's per-test capture buffer, where nobody will ever see it);
  * it fires the same way under ``pytest-xdist``, carrying the worker id —
    the shard runs ``-n 4 --dist=loadfile``, and every worker is its own
    process with its own capture;
  * it is OFF unless the env var is set, and silent on tests that finish in
    time — so neither local runs nor the PR lane change at all.

The deliberately-hanging test only ever exists inside a ``tmp_path`` project
written at run time, so it cannot be collected by this suite (or any other).
Each case is bounded to seconds by a short watchdog setting.
"""
from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

_CONFTEST = Path(__file__).resolve().parent / "conftest.py"

#: The hang under test. 600 s is "forever" relative to every bound below; the
#: cases either kill the run or rely on the SHORT variant to finish on its own.
_PROJECT = {
    "test_hang.py": textwrap.dedent("""
        import time

        def test_finishes_immediately():
            assert True

        def test_deliberately_hangs():
            time.sleep(int(__import__("os").environ["HANG_S"]))
    """),
}


def _project(root: Path) -> Path:
    d = root / "proj"
    d.mkdir(parents=True, exist_ok=True)
    # The conftest under test must be the one shipping in this repo, not a
    # paraphrase of it — copy the real file.
    (d / "conftest.py").write_text(_CONFTEST.read_text())
    for name, body in _PROJECT.items():
        (d / name).write_text(body)
    return d


def _run(root: Path, *, watchdog: str | None, hang_s: int, timeout: float,
         extra: list[str] | None = None) -> tuple[str, bool]:
    """Run the toy project's pytest in a subprocess; return (log, was_killed).

    stderr is merged into stdout so the watchdog's writes and pytest's own
    reporting land in ONE ordered stream. On ``timeout`` the child is killed
    and the partial log is returned — that is how the "did it appear while the
    test was still hanging?" question gets answered.
    """
    env = {k: v for k, v in os.environ.items()
           if k != "KICAD_MCP_TEST_WATCHDOG_S"}
    env.pop("PYTEST_CURRENT_TEST", None)
    env["HANG_S"] = str(hang_s)
    if watchdog is not None:
        env["KICAD_MCP_TEST_WATCHDOG_S"] = watchdog
    cmd = [sys.executable, "-m", "pytest", "test_hang.py", "-v",
           "-p", "no:cacheprovider", "-o", "addopts=", *(extra or [])]
    # `start_new_session` puts the pytest master AND any xdist workers it
    # spawns into one process group, so the timeout path below can kill all of
    # them. Killing only the master would leave a worker sleeping inside the
    # hang for the rest of its 600 s — an orphan python per run, on a box that
    # has been bitten by exactly that before.
    proc = subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True,
                            start_new_session=True)
    try:
        return proc.communicate(timeout=timeout)[0], False
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        return proc.communicate()[0], True


def test_watchdog_names_the_hung_test_while_it_is_still_hanging(tmp_path):
    """The load-bearing case: kill the run mid-hang and read what reached the
    log. Everything asserted here had to arrive BEFORE the process died — a
    dump written to ``sys.stderr`` (or to raw fd 2) would sit in pytest's
    per-test capture buffer and be lost, which is precisely how the nightly
    shard produced a cancelled job with nothing in it.
    """
    log, killed = _run(_project(tmp_path), watchdog="2", hang_s=600, timeout=12)
    assert killed, ("the hang fixture returned on its own — this case proves "
                    "nothing unless the run is still hanging when it is killed")
    assert "SR-810: per-test watchdog armed (2s)" in log, log[-4000:]
    assert "SR-810: per-test watchdog FIRED" in log, log[-4000:]
    assert "test_hang.py::test_deliberately_hangs" in log, log[-4000:]
    # The all-thread dump, from faulthandler's GIL-free C thread.
    assert "Thread 0x" in log, log[-4000:]
    assert "in test_deliberately_hangs" in log, log[-4000:]
    # Repeating, so a reader can tell "stuck" from "slow": >= 2 dumps in 12 s
    # at a 2 s interval.
    assert log.count("SR-810: per-test watchdog FIRED") >= 2, log[-4000:]
    # And it did NOT take the process down with it: pytest was still running
    # (it had to be killed), i.e. no exit=True / os._exit behind our back.


def test_watchdog_fires_under_xdist_and_names_the_worker(tmp_path):
    """``--dist=loadfile -n 2`` mirrors the shard. Each worker is a separate
    process with its own capture, so this is a genuinely different code path
    from the serial case above — the worker's write has to survive its own
    capture AND reach the master's stderr.
    """
    log, killed = _run(_project(tmp_path), watchdog="2", hang_s=600, timeout=20,
                       extra=["-n", "2", "--dist=loadfile"])
    assert killed, "the xdist run finished; it was supposed to still be hanging"
    fired = [ln for ln in log.splitlines()
             if "SR-810: per-test watchdog FIRED" in ln]
    assert fired, log[-6000:]
    assert any("[gw" in ln for ln in fired), (
        f"the watchdog fired but named no xdist worker: {fired}")
    assert any("test_hang.py::test_deliberately_hangs" in ln for ln in fired), (
        f"the watchdog fired but named no test: {fired}")


def test_watchdog_is_silent_without_the_env_var(tmp_path):
    """The control. Same project, same hang, no env var: not one SR-810 line.

    This is what keeps local runs and the PR lane unaffected, and it is also
    the sabotage arm for the cases above — if the banner appeared here, their
    assertions would be measuring something other than the watchdog.
    """
    log, killed = _run(_project(tmp_path), watchdog=None, hang_s=600, timeout=8)
    assert killed, "the hang fixture stopped hanging; the control is vacuous"
    assert "SR-810" not in log, log[-4000:]


@pytest.mark.parametrize("dist", [[], ["-n", "2", "--dist=loadfile"]])
def test_watchdog_does_not_fire_on_a_test_that_finishes_in_time(tmp_path, dist):
    """No false positives: armed at 30 s against a 1 s "hang", the run passes
    clean and the log carries the armed banner but no FIRED line. A watchdog
    that barked on every slow-but-honest test would be worse than none — the
    nightly's slowest LEGITIMATE test is 2856 s.
    """
    log, killed = _run(_project(tmp_path), watchdog="30", hang_s=1, timeout=90,
                       extra=dist)
    assert not killed, log[-4000:]
    assert "2 passed" in log, log[-4000:]
    assert "SR-810: per-test watchdog armed (30s)" in log, log[-4000:]
    assert "SR-810: per-test watchdog FIRED" not in log, log[-4000:]
