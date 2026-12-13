"""SR-810 — the session-exit watchdog must turn a shutdown HANG into an
attributed exit.

The nightly-heavy `remainder` shard finished its tests in ~55 min and then
hung until its cap on (at least) 08-20 and 08-22 — 5 orphan pythons, no
summary. The conftest watchdog (`KICAD_MCP_EXIT_WATCHDOG_S`) is the fix's
instrument half; these tests prove it end to end in a subprocess pytest run,
so the gate cannot be vacuous: the hanging control genuinely hangs without
the watchdog (sabotage arm), and with it the run exits with every thread's
stack dumped.
"""
from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

_CONFTEST = Path(__file__).resolve().parent / "conftest.py"

_HANGER = textwrap.dedent("""
    import threading
    import time

    def test_leaks_a_nondaemon_thread():
        threading.Thread(target=time.sleep, args=(600,), daemon=False).start()
        assert True
""")


def _run(tmp_path, env_extra: dict, timeout: float):
    d = tmp_path / "proj"
    d.mkdir()
    # A minimal tree carrying ONLY the real conftest under test: the watchdog
    # hook must be the one shipping in this repo, not a copy.
    (d / "conftest.py").write_text(_CONFTEST.read_text())
    (d / "test_hang.py").write_text(_HANGER)
    import os
    env = {**os.environ, **env_extra}
    env.pop("PYTEST_CURRENT_TEST", None)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "test_hang.py", "-q", "-p", "no:cacheprovider"],
        cwd=d, env=env, capture_output=True, text=True, timeout=timeout,
        check=False)


def test_watchdog_exits_a_hung_session_and_names_the_thread(tmp_path):
    """Armed at 2 s: the leaked non-daemon thread would hold the process for
    600 s; the watchdog must dump stacks and exit within seconds."""
    r = _run(tmp_path, {"KICAD_MCP_EXIT_WATCHDOG_S": "2"}, timeout=60)
    out = r.stdout + r.stderr
    assert "exit watchdog armed" in out
    assert "Thread 0x" in out, f"no faulthandler stack dump in output:\n{out}"
    # The guilty thread's stack is threading's _bootstrap/run frames (its
    # target is C-level time.sleep, which owns no Python frame of its own).
    assert "threading" in out, "the dump should show the hung thread's stack"


def test_unarmed_control_actually_hangs():
    """Sabotage arm for the gate above: without the env var the same session
    genuinely hangs past the window the armed run exits inside — proving the
    watchdog (not something else) is what ends the armed run. Bounded by
    killing the control after 8 s rather than waiting out the 600 s thread."""
    import os
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "proj"
        d.mkdir()
        (d / "conftest.py").write_text(_CONFTEST.read_text())
        (d / "test_hang.py").write_text(_HANGER)
        env = {k: v for k, v in os.environ.items()
               if k != "KICAD_MCP_EXIT_WATCHDOG_S"}
        env.pop("PYTEST_CURRENT_TEST", None)
        try:
            subprocess.run(
                [sys.executable, "-m", "pytest", "test_hang.py", "-q",
                 "-p", "no:cacheprovider"],
                cwd=d, env=env, capture_output=True, text=True,
                timeout=8, check=False)
        except subprocess.TimeoutExpired:
            return                              # hung, as the defect predicts
        msg = ("control exited without the watchdog — the hang fixture no "
               "longer hangs, so the watchdog test above proves nothing")
        raise AssertionError(msg)
