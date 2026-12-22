"""SR-2377 — is the nightly ``openems-solver`` CI job running on this box?

The self-hosted runner shares the box with every agent. SR-2376 drops local
trains and ``-n`` runs to ``nice 10``, but a niced process still takes the
cores the runner leaves idle, and its memory bandwidth and cache: on 11-01 the
job took 6 h 40 min of its 7 h cap (5 h 41 min on the quiet 10-31). Heavy
local work consults :func:`solver_job_busy` before it starts — the gate train
waits on it, an ad-hoc ``-n`` pytest run warns.

Two signals, both local (no network, no ``gh`` account — which can flip
box-wide, SR-1316):

1. **The job's lock.** The ``Run the openEMS solver tier`` step of
   ``nightly-heavy.yml`` holds an exclusive ``flock`` on
   :data:`SOLVER_JOB_LOCK` for the life of its pytest. The kernel drops a
   flock when its holder dies, so a cancelled or killed job never leaves a
   stale lock behind — the failure a "write a file, remove it at the end"
   marker has.
2. **The job's processes**, for a runner checkout that predates (1): a
   ``pytest -m openems`` whose working directory is inside an
   ``actions-runner`` tree. A local agent's ``pytest -m openems`` is not the
   job and is not counted.

Stdlib only, so the bash gate train can run this file by path with any
``python3``::

    python kicad_mcp/ci_solver_job.py            # exit 1 + reason when busy
    python kicad_mcp/ci_solver_job.py --wait     # block until the job is gone
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

#: Held (``flock -x``) by the nightly-heavy ``openems-solver`` pytest step.
SOLVER_JOB_LOCK = "/tmp/silkroute-openems-solver-job.lock"
#: Path fragment of a self-hosted runner's working tree on this box.
RUNNER_MARK = "actions-runner"
_PGREP_PATTERN = r"pytest.* -m openems"


def _setting(name: str) -> str | None:
    """``SILKREIN_<name>``, or its old name: run by path, nothing here loads
    ``silkrein.core``, which copies the old names over."""
    new = os.environ.get(f"SILKREIN_{name}")
    return new if new is not None else os.environ.get(f"SILKROUTE_{name}")  # legacy-name


def _lock_path() -> str:
    return _setting("SOLVER_JOB_LOCK") or SOLVER_JOB_LOCK


def lock_holder(path: str | None = None) -> str | None:
    """The lock's holder line when the lock is held, else None.

    Probes with a non-blocking SHARED lock and lets go at once; the job takes
    its exclusive lock blocking, so a probe at that instant delays it by
    microseconds and never makes it fail."""
    try:
        import fcntl
    except ImportError:                  # Windows: no runner job here
        return None
    path = path or _lock_path()
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return None                      # never created: no job since boot
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                text = os.read(fd, 4096).decode("utf-8", "replace").strip()
            except OSError:
                text = ""
            return text or "holder unknown"
        except OSError:
            return None
        fcntl.flock(fd, fcntl.LOCK_UN)
        return None
    finally:
        os.close(fd)


def _pgrep() -> str:
    try:
        return subprocess.run(["pgrep", "-a", "-f", _PGREP_PATTERN],
                              stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, check=False,
                              timeout=10).stdout
    except Exception:
        return ""


def _cwd(pid: str) -> str:
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""


def runner_openems_processes(pgrep_out: str | None = None, cwd_of=_cwd) -> list[str]:
    """``pid cmdline`` of the job's ``pytest -m openems`` processes.

    Only processes running inside a runner tree count: an agent's own
    ``pytest -m openems`` in a worktree is not the job."""
    out = _pgrep() if pgrep_out is None else pgrep_out
    me = str(os.getpid())
    hits = []
    for ln in out.splitlines():
        pid, _, cmd = ln.strip().partition(" ")
        if not pid.isdigit() or pid == me or "pgrep" in cmd:
            continue
        if RUNNER_MARK in cwd_of(pid):
            hits.append(f"{pid} {cmd}")
    return hits


def solver_job_busy() -> str:
    """Why the nightly ``openems-solver`` job looks live ('' when it is not).

    ``SILKREIN_SOLVER_JOB_PROBE_PROCS=0`` drops the process scan (tests do,
    so a real nightly on the box cannot leak into them)."""
    reasons = []
    holder = lock_holder()
    if holder is not None:
        reasons.append(f"{_lock_path()} held: {holder}")
    if _setting("SOLVER_JOB_PROBE_PROCS") != "0":
        reasons += [f"runner process {p}" for p in runner_openems_processes()]
    return "\n".join(reasons)


def wait_until_free(poll_s: float = 60.0, timeout_s: float | None = None,
                    say=print) -> bool:
    """Block while the job is live. True once free, False on ``timeout_s``."""
    start = time.monotonic()
    last_note = None
    while True:
        busy = solver_job_busy()
        if not busy:
            return True
        now = time.monotonic()
        if timeout_s is not None and now - start >= timeout_s:
            return False
        if last_note is None or now - last_note >= 600:
            say(f"[{time.strftime('%H:%M:%S')}] nightly openems-solver job is "
                f"running (SR-2377); waiting:\n  {busy.replace(chr(10), chr(10) + '  ')}")
            last_note = now
        time.sleep(poll_s)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--wait", action="store_true",
                    help="block until the job is gone (exit 0), instead of exit 1")
    ap.add_argument("--poll", type=float, default=60.0, help="seconds between probes")
    ap.add_argument("--timeout", type=float, default=None,
                    help="with --wait: give up after this many seconds (exit 1)")
    a = ap.parse_args(argv)
    if a.wait:
        return 0 if wait_until_free(a.poll, a.timeout,
                                    say=lambda m: print(m, flush=True)) else 1
    busy = solver_job_busy()
    if busy:
        print(busy)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
