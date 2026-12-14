"""SR-2377 — heavy local work sees the nightly openems-solver CI job and yields.

The job's pytest step holds an exclusive flock on the solver-job lock; the
probe reads it (and, for an older runner checkout, the job's processes). The
gate train waits on it, a local ``-n`` run warns. Every lock here is a tmp
path passed through ``SILKROUTE_SOLVER_JOB_LOCK`` and the process scan is off,
so a real nightly running on this box cannot leak into these tests.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

fcntl = pytest.importorskip("fcntl")

from kicad_mcp import ci_solver_job as sj  # noqa: E402
from tests.conftest import _warn_if_solver_job_running  # noqa: E402

PKG = Path(__file__).resolve().parents[1]
PROBE = PKG / "kicad_mcp" / "ci_solver_job.py"
TRAIN = PKG / "scripts" / "sch_gd_gate_train.sh"
WORKFLOW = PKG.parent / ".github" / "workflows" / "nightly-heavy.yml"


@pytest.fixture
def lock(tmp_path, monkeypatch):
    path = tmp_path / "solver-job.lock"
    monkeypatch.setenv("SILKROUTE_SOLVER_JOB_LOCK", str(path))
    monkeypatch.setenv("SILKROUTE_SOLVER_JOB_PROBE_PROCS", "0")
    return path


def _hold(path: Path, line: str = "nightly-heavy openems-solver run 1"):
    """Hold the lock the way the workflow step does (another process)."""
    code = ("import fcntl,os,sys,time\n"
            f"fd=os.open({str(path)!r},os.O_WRONLY|os.O_CREAT|os.O_TRUNC)\n"
            "fcntl.flock(fd,fcntl.LOCK_EX)\n"
            f"os.write(fd,{line!r}.encode())\n"
            "print('held',flush=True)\n"
            "sys.stdin.read()\n")
    p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"
    return p


def test_no_lock_file_and_a_released_lock_both_read_free(lock):
    assert sj.solver_job_busy() == ""
    holder = _hold(lock)
    holder.communicate("")                     # holder exits -> kernel drops it
    assert lock.exists() and sj.solver_job_busy() == ""


def test_a_held_lock_reads_busy_and_names_the_run(lock):
    holder = _hold(lock, "nightly-heavy openems-solver run 41863123777")
    try:
        busy = sj.solver_job_busy()
        assert "run 41863123777" in busy and str(lock) in busy
        # the probe let go of its shared lock: the holder is undisturbed and a
        # second probe still sees it
        assert sj.lock_holder(str(lock)) is not None
    finally:
        holder.communicate("")


def test_a_killed_job_leaves_no_stale_lock(lock):
    holder = _hold(lock)
    holder.kill()
    holder.wait()
    assert sj.solver_job_busy() == ""


def test_only_runner_processes_count():
    pg = ("111 /home/ci/actions-runner/_work/x/.venv/bin/python"
          " -m pytest -m openems -v\n"
          "222 /home/dev/SilkRoute/kicad_mcp/.venv/bin/python -m pytest -m openems\n"
          "333 pgrep -a -f pytest.* -m openems\n")
    cwds = {"111": "/home/ci/actions-runner/_work/SilkRoute/SilkRoute/kicad_mcp",
            "222": "/home/dev/SilkRoute/kicad_mcp",
            "333": "/home/ci/actions-runner"}
    hits = sj.runner_openems_processes(pg, cwd_of=cwds.get)
    assert hits == [pg.splitlines()[0]]


def test_wait_returns_once_the_job_ends(lock):
    holder = _hold(lock)
    notes = []
    t0 = time.monotonic()
    try:
        assert sj.wait_until_free(poll_s=0.05, timeout_s=0.3, say=notes.append) is False
        assert notes and "SR-2377" in notes[0]
    finally:
        holder.communicate("")
    assert sj.wait_until_free(poll_s=0.05, timeout_s=5, say=notes.append) is True
    assert time.monotonic() - t0 < 10


def test_the_cli_exit_codes(lock):
    env = {**os.environ}
    run = lambda *a: subprocess.run([sys.executable, str(PROBE), *a], env=env,  # noqa: E731
                                    capture_output=True, text=True, timeout=60, check=False)
    assert run().returncode == 0
    holder = _hold(lock)
    try:
        r = run()
        assert r.returncode == 1 and "openems-solver run 1" in r.stdout
        assert run("--wait", "--poll", "0.05", "--timeout", "0.2").returncode == 1
    finally:
        holder.communicate("")
    assert run("--wait", "--poll", "0.05", "--timeout", "5").returncode == 0


@pytest.mark.parametrize(("n", "env", "warns"), [
    (4, {}, True),
    (0, {}, False),
    (None, {}, False),
    (4, {"GITHUB_ACTIONS": "true"}, False),
    (4, {"SILKROUTE_NO_NICE": "1"}, False),
])
def test_a_local_xdist_run_warns_but_never_blocks(n, env, warns, capsys):
    msg = _warn_if_solver_job_running(n, env=env, busy="lock held: run 7")
    assert (msg is not None) is warns
    if warns:
        assert "run 7" in capsys.readouterr().err
    assert _warn_if_solver_job_running(4, env={}, busy="") is None


def _clean_env(lock: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("GITHUB_ACTIONS", "GATE_TRAIN_SOLVER_NOWAIT")}
    env.update(SILKROUTE_SOLVER_JOB_LOCK=str(lock), SILKROUTE_SOLVER_JOB_PROBE_PROCS="0",
               GATE_TRAIN_DRYRUN="1", SILKROUTE_NO_NICE="1", **extra)
    return env


def test_the_gate_train_probes_the_solver_job(tmp_path):
    lock = tmp_path / "solver-job.lock"
    quiet = subprocess.run(["bash", str(TRAIN), "smoke"], cwd=PKG, env=_clean_env(lock),
                           capture_output=True, text=True, timeout=300, check=False)
    assert quiet.returncode == 0 and "openems-solver" not in quiet.stderr
    holder = _hold(lock, "nightly-heavy openems-solver run 99")
    try:
        busy = subprocess.run(["bash", str(TRAIN), "smoke"], cwd=PKG, env=_clean_env(lock),
                              capture_output=True, text=True, timeout=300, check=False)
        ci = subprocess.run(["bash", str(TRAIN), "smoke"], cwd=PKG,
                            env=_clean_env(lock, GITHUB_ACTIONS="true"),
                            capture_output=True, text=True, timeout=300, check=False)
    finally:
        holder.communicate("")
    assert busy.returncode == 0 and "run 99" in busy.stderr, busy.stderr
    assert "openems-solver" not in ci.stderr     # CI never probes


def test_the_workflow_step_holds_the_lock_the_probe_reads():
    # The lock is a contract with the self-hosted nightly, which shares a box
    # with local work. A tree without that workflow (the public one: its
    # nightly is the hosted ``heavy.yml``, alone on its runner) has no step to
    # hold the lock, so there is nothing to check (#132).
    if not WORKFLOW.exists():
        pytest.skip(f"no self-hosted nightly workflow in this tree ({WORKFLOW.name})")
    text = WORKFLOW.read_text()
    step = text[text.index("- name: Run the openEMS solver tier"):]
    step = step[:step.index("\n      - name:") if "\n      - name:" in step else None]
    assert f"SOLVER_JOB_LOCK={sj.SOLVER_JOB_LOCK}" in step
    assert 'exec 8>"$SOLVER_JOB_LOCK"' in step and "flock -x 8" in step
    assert step.index("flock -x 8") < step.index("-m pytest -m openems")
