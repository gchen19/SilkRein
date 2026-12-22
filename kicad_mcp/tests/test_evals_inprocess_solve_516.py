"""#516: a running openEMS solve is seen although no process is named openEMS.

The engine runs inside the Python process that called it, so the old count of
processes by name read 0 in every antenna round. A solve is now a process with
the engine library mapped and its output going to the engine's log.
"""
from __future__ import annotations

import mmap
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from tests.conftest import requires_openems_bindings

EVALS = Path(__file__).resolve().parents[2] / "evals"
sys.path.insert(0, str(EVALS))
import box_health  # noqa: E402

LIB = "7f00-7f01 r-xp 00000000 08:01 42  /opt/openEMS/lib/libopenEMS.so.0.0.36\n"
needs_proc = pytest.mark.skipif(not Path("/proc/self/maps").exists(),
                                reason="needs a Linux /proc")


def _fake(proc: Path, pid: int, *, comm="python", maps="", fds=(), cmd="python x.py",
          cpu_ticks=0) -> Path:
    """One /proc entry; ``fds`` are the targets of descriptors 0, 1, 2, …"""
    d = proc / str(pid)
    (d / "fd").mkdir(parents=True)
    (d / "comm").write_text(comm + "\n")
    (d / "maps").write_text(maps)
    (d / "cmdline").write_text(cmd.replace(" ", "\0"))
    (d / "stat").write_text(f"{pid} (a) b) S " + "0 " * 10 + f"{cpu_ticks} 0 0 0\n")
    for i, target in enumerate(fds):
        (d / "fd" / str(i)).symlink_to(target)
    return d


@pytest.fixture
def proc(tmp_path):
    root = tmp_path / "proc"
    (root / "self").mkdir(parents=True)
    (root / "self" / "maps").write_text("")
    return root


def test_only_a_process_inside_the_engine_counts_as_solving(proc):
    _fake(proc, 10, maps=LIB, fds=["/dev/null"] + ["/w/sim/openems_engine.log"] * 2)
    _fake(proc, 11, maps=LIB, fds=["/dev/null"] + ["/w/sim/setup_probe.log"] * 2)
    _fake(proc, 13, comm="openEMS")                            # the stand-alone binary
    # Busy, and past its solve: the engine still holds its port file open.
    _fake(proc, 20, maps=LIB, fds=["/dev/null", "/w/out", "/w/out", "/w/sim/port_ut_1"],
          cpu_ticks=10**7)
    _fake(proc, 21, maps=LIB)                                  # no stdout at all
    _fake(proc, 22, comm="tail", fds=["/dev/null", "/w/sim/openems_engine.log"])
    _fake(proc, 23, comm="bash")
    got = box_health.openems_solves(proc)
    assert {k: sorted(v) for k, v in got.items()} == {
        "solving": [10, 11, 13], "loaded": [20, 21], "unreadable": []}


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0,
                    reason="root can read everything")
def test_another_users_process_is_unknown_not_idle(proc):
    busy = 100 * os.sysconf("SC_CLK_TCK")
    for pid, kw in ((30, {"cpu_ticks": busy}), (31, {"cpu_ticks": 0}),
                    (32, {"cmd": "nginx", "cpu_ticks": busy})):
        (_fake(proc, pid, maps=LIB, **kw) / "maps").chmod(0)
    # 31 is a daemon that never ran; 32 could not host the engine.
    assert box_health.openems_solves(proc) == {
        "solving": [], "loaded": [], "unreadable": [30]}


def test_a_process_that_exits_while_being_read_is_skipped(proc):
    (proc / "40").mkdir()
    assert box_health.openems_solves(proc)["solving"] == []


def test_without_proc_the_answer_is_unknown(tmp_path, monkeypatch, capsys):
    assert box_health.openems_solves(tmp_path / "none") is None
    monkeypatch.setattr(box_health, "openems_solves", lambda: None)
    with box_health.BoxSampler(period_s=0.01) as box:
        pass
    assert box.summary()["openems_max"] is None
    assert box_health.main([]) == 2 and capsys.readouterr().out == "null\n"


@pytest.mark.parametrize(("seen", "code"), [
    ({"solving": [], "loaded": [7], "unreadable": []}, 0),
    ({"solving": [5], "loaded": [], "unreadable": [6]}, 1),
    ({"solving": [], "loaded": [], "unreadable": [6]}, 2)])
def test_the_exit_code_a_driver_reads(monkeypatch, seen, code):
    monkeypatch.setattr(box_health, "openems_solves", lambda: seen)
    assert box_health.main([]) == code


def test_the_watch_catches_a_solve_that_starts_between_samples(monkeypatch):
    idle = {"solving": [], "loaded": [5], "unreadable": []}
    feed = iter([idle, idle, {**idle, "solving": [5]}])
    monkeypatch.setattr(box_health, "openems_solves", lambda: next(feed))
    assert box_health.first_solve_within(30, period_s=0.001)["solving"] == [5]


# --- real processes -------------------------------------------------------------

def _state(pid: int) -> str | None:
    seen = box_health.openems_solves()
    return next((k for k, pids in seen.items() if pid in pids), None)


def _wait_state(pid: int, want: str | None, timeout_s: float = 60.0) -> None:
    end = time.monotonic() + timeout_s
    while (got := _state(pid)) != want:
        assert time.monotonic() < end, f"{pid} is {got}, wanted {want}"
        time.sleep(0.02)


HOLDER = """
import mmap, os, sys
lib = open(sys.argv[1], "rb")
held = mmap.mmap(lib.fileno(), 0, access=mmap.ACCESS_READ)
print("mapped", flush=True); sys.stdin.readline()
log = open(sys.argv[2], "w")
os.dup2(log.fileno(), 1)
print("open", file=sys.stderr, flush=True); sys.stdin.readline()
"""


@needs_proc
def test_the_sampler_counts_a_live_process_and_a_kill_leaves_nothing(tmp_path):
    lib = tmp_path / "libopenEMS.so.0"
    lib.write_bytes(b"\0" * mmap.PAGESIZE)
    child = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(lib), str(tmp_path / "openems_engine.log")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline() == "mapped\n"
        assert _state(child.pid) == "loaded"
        child.stdin.write("\n")
        child.stdin.flush()
        assert child.stderr.readline() == "open\n"
        with box_health.BoxSampler(period_s=30) as box:
            pass
        assert box.summary()["openems_max"] >= 1
        assert _state(child.pid) == "solving"
        child.send_signal(signal.SIGKILL)
        child.wait(timeout=10)
        assert _state(child.pid) is None          # the log file is still on disk
        assert (tmp_path / "openems_engine.log").exists()
    finally:
        child.kill()
        child.communicate()


SOLVE = textwrap.dedent("""
    import json, sys
    import numpy as np
    import kicad_mcp
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS
    from kicad_mcp.openems.health import run_engine_logged

    def model():
        fdtd = openEMS(NrTS=20000, EndCriteria=1e-12)
        fdtd.SetGaussExcite(2e9, 1e9)
        fdtd.SetBoundaryCond(["PEC"] * 6)
        csx = ContinuousStructure()
        fdtd.SetCSX(csx)
        grid = csx.GetGrid()
        grid.SetDeltaUnit(1e-3)
        for axis in "xyz":
            grid.AddLine(axis, np.linspace(0, 60, 41))
        fdtd.AddLumpedPort(1, 50, [30, 30, 0], [30, 30, 15], "z", 1.0)
        return fdtd

    say = lambda word: (print(word, file=sys.stderr, flush=True), sys.stdin.readline())
    say("imported")
    kept = model()                 # alive past the run, as in every caller
    run_engine_logged(kept, sys.argv[1], end_criteria=1e-12,
                      refuse_never_decayed=False)
    say("finished")
""")


@needs_proc
@pytest.mark.openems
@requires_openems_bindings
def test_a_real_solve_is_seen_only_while_the_engine_runs(tmp_path):
    """Through ``run_engine_logged``, as every tool calls the engine. The model
    stays alive after the run, so its port files are still open at the end."""
    child = subprocess.Popen(
        [sys.executable, "-c", SOLVE, str(tmp_path / "sim")],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        text=True, env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})

    def until(word):
        for line in child.stderr:
            if line.strip() == word:
                return
        pytest.fail(f"the child ended before {word!r}")

    try:
        until("imported")
        assert _state(child.pid) == "loaded"
        child.stdin.write("\n")
        child.stdin.flush()
        _wait_state(child.pid, "solving")
        until("finished")
        held = [os.readlink(p) for p in Path(f"/proc/{child.pid}/fd").iterdir()]
        assert any("port_ut" in h for h in held), held
        assert _state(child.pid) == "loaded"
    finally:
        child.kill()
        child.communicate()
