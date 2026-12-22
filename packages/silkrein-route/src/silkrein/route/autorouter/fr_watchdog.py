"""Run the Freerouting JVM under a fatal-exception watchdog (SR-2089).

Freerouting 2.2.4 can lose its routing thread to an exception — e.g. a
``NullPointerException`` in ``BasicBoard.normalize_traces`` on a re-route of a
mostly-routed board — and then never exit: no ``.ses`` is written and the JVM
idles until our ``timeout_s``. ``subprocess.run(timeout=...)`` waits all of
that out (2 x 1200 s in SR-2089, with the margin fallback) while holding the
box's single-user Freerouting slot.

:func:`run_watched` streams the JVM's stdout/stderr while it runs. Once a
*routing* exception has been logged (see :func:`is_fatal_exception`) and no
progress line (any ``INFO`` line) follows for a grace period, it kills the
process it spawned — never anything else — and reports the exception line.

The grace adapts to the board: ``max(fatal_grace_s, 3 x the longest
"Auto-router pass #N ... completed in S seconds" seen so far)``, so a dense
board whose passes legitimately run for minutes is not cut short by a short
floor. A healthy run never logs a routing exception (0 of 103 logged FR runs
in the SR-2071 scratch did), so the watchdog cannot touch it.
"""
from __future__ import annotations

import contextlib
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field

#: Floor of the no-progress grace after a routing exception, seconds.
DEFAULT_FATAL_GRACE_S = 90.0

#: A Java throwable header: ``java.lang.NullPointerException: ...``,
#: ``Exception in thread "x" java.lang.StackOverflowError``.
_THROWABLE_RE = re.compile(
    r'^(?:Exception in thread "[^"]*"\s+)?'
    r'((?:[a-z_$][\w$]*\.)+[A-Z][\w$]*(?:Exception|Error))\b(?::.*)?$')
#: Freerouting's own wrapper line for a dead routing pass.
_ROUTING_ERROR_RE = re.compile(r"\bERROR\b.*\brout(?:ing|er)\b", re.IGNORECASE)
#: A stack frame inside Freerouting's board model / autorouter.
_ROUTING_FRAME_RE = re.compile(r"^\s*at app\.freerouting\.(?:autoroute|board)\.")
#: Exceptions that are fatal wherever they are thrown.
_ALWAYS_FATAL = ("StackOverflowError", "OutOfMemoryError")
#: 2.2.4 logs "Auto-router pass #1"; 2.4+ "Auto-routing pass #1" (SR-2569 — the
#: old pattern never matched there, so the grace never scaled on 2.5.0).
_PASS_RE = re.compile(r"Auto-rout(?:er|ing) pass #?\d+.*?completed in ([\d.]+) seconds")
_PROGRESS_RE = re.compile(r"\bINFO\b")


def is_fatal_exception(header: str, context: list[str]) -> bool:
    """Is the throwable ``header`` a routing-thread death?

    ``context`` is the log lines around it: the line before (Freerouting's
    ``ERROR  Error during routing passes`` wrapper) and its stack frames. A
    benign startup exception (an offline version check, say) has neither a
    routing wrapper nor a frame in ``app.freerouting.autoroute|board`` and is
    not fatal.
    """
    m = _THROWABLE_RE.match(header.strip())
    if not m:
        return False
    if m.group(1).rsplit(".", 1)[-1] in _ALWAYS_FATAL:
        return True
    return any(_ROUTING_ERROR_RE.search(c) or _ROUTING_FRAME_RE.match(c)
               for c in context)


@dataclass
class WatchedRun:
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    #: The exception header line the watchdog killed the JVM for, if it did.
    fatal: str | None = None
    elapsed_s: float = 0.0
    grace_s: float = 0.0
    stats: dict = field(default_factory=dict)


class _Monitor:
    """Thread-safe log accumulator + fatal/progress state."""

    def __init__(self):
        self.lock = threading.Lock()
        self.out: list[str] = []
        self.err: list[str] = []
        self.recent: list[str] = []      # interleaved tail, for context
        self.pending: list[tuple[str, int]] = []   # (header, index in recent)
        self.fatal: str | None = None
        self.last_progress = time.monotonic()
        self.max_pass_s = 0.0

    def feed(self, line: str, is_err: bool) -> None:
        now = time.monotonic()
        with self.lock:
            (self.err if is_err else self.out).append(line)
            s = line.rstrip("\n")
            self.recent.append(s)
            if _THROWABLE_RE.match(s.strip()):
                self.pending.append((s.strip(), len(self.recent) - 1))
            if _PROGRESS_RE.search(s):
                self.last_progress = now
                if (pm := _PASS_RE.search(s)):
                    self.max_pass_s = max(self.max_pass_s, float(pm.group(1)))
            self._classify()

    def _classify(self) -> None:
        keep = []
        for header, idx in self.pending:
            ctx = self.recent[max(0, idx - 1):idx + 12]
            if is_fatal_exception(header, ctx):
                if self.fatal is None:
                    self.fatal = header
                    # The no-progress clock starts at the exception, not at
                    # the last INFO line before it.
                    self.last_progress = time.monotonic()
            elif len(self.recent) - idx < 12:
                keep.append((header, idx))   # frames may still be arriving
        self.pending = keep
        if len(self.recent) > 4000:
            drop = len(self.recent) - 2000
            self.recent = self.recent[drop:]
            self.pending = [(h, i - drop) for h, i in self.pending if i >= drop]


def _pump(stream, mon: _Monitor, is_err: bool) -> None:
    try:
        for line in iter(stream.readline, ""):
            mon.feed(line, is_err)
    except (ValueError, OSError):
        pass                                  # stream closed under us


def run_watched(cmd: list[str], timeout_s: float,
                fatal_grace_s: float = DEFAULT_FATAL_GRACE_S,
                poll_s: float = 0.25) -> WatchedRun:
    """Run ``cmd``; kill it on ``timeout_s`` or on a routing exception that
    is followed by ``grace`` seconds without an ``INFO`` line.

    Only the process this call spawned is ever signalled.
    """
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace")
    mon = _Monitor()
    readers = [threading.Thread(target=_pump, args=(proc.stdout, mon, False), daemon=True),
               threading.Thread(target=_pump, args=(proc.stderr, mon, True), daemon=True)]
    for r in readers:
        r.start()
    timed_out, killed_for, grace = False, None, float(fatal_grace_s)
    try:
        while proc.poll() is None:
            now = time.monotonic()
            if now - t0 >= timeout_s:
                timed_out = True
                break
            with mon.lock:
                grace = max(float(fatal_grace_s), 3.0 * mon.max_pass_s)
                if mon.fatal is not None and now - mon.last_progress >= grace:
                    killed_for = mon.fatal
                    break
            time.sleep(poll_s)
    finally:
        if proc.poll() is None:
            proc.kill()                       # our own child, by its handle
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=30)
        for r in readers:
            r.join(timeout=5)
    with mon.lock:
        return WatchedRun(
            returncode=proc.returncode, stdout="".join(mon.out),
            stderr="".join(mon.err), timed_out=timed_out, fatal=killed_for,
            elapsed_s=round(time.monotonic() - t0, 1), grace_s=grace,
            stats={"fatal_exception_seen": mon.fatal} if mon.fatal else {})
