"""A wall-clock deadline over the schematic search (#498).

Every other bound in sch_gd counts work (``work_bound``) or meters a seconds budget
the caller gave the lever search (``lever_budget``). Neither stops a default build:
a 15-part MCU sheet measured 979 s, nearly all of it lever selection, its rescue
ladder and the lane search after it, and a caller with a 120 s limit got nothing.

:func:`deadline` opens a deadline for everything run inside it. The search asks
:func:`stop` between candidate builds — never inside one — so:

* a search that finishes before the deadline is untouched: it reads the clock but
  no branch depends on it, and the sheet is the one the build without a deadline
  emits;
* a search the deadline cuts short keeps the best pick it had reached (every phase
  is keep-or-decline, as under the work bound), the rescue ladder and the lane
  search are skipped, and :func:`report` names each stage that stopped;
* the search stops EARLY enough to finish on time. Measured on the issue's board with
  a plain "has the time passed" test: the deadline passed at 60 s, the next check
  came at 84 s (two ship-frame builds run between checks, 13 s each), and the two
  builds that are written took 18 s more; through the MCP server one build of that
  board ran 159 s against a 100 s budget. So each check asks whether the time will
  have passed by the NEXT check and the written builds after it (:meth:`Deadline.
  lookahead`): the longest stretch seen between two checks, plus
  :data:`FINAL_UNITS` typical stretches. Both are measured on this build, on this
  box; before any stretch is known the test is the plain one.

A cut-short pick is never memoised, recorded for reuse or served to a later
caller: it depends on how fast the box was. With no deadline open nothing here is
read and nothing changes.
"""
from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: The clock the deadline reads. Tests replace it.
_clock = time.monotonic

#: How many typical stretches the builds that are written cost once the search stops
#: (the shipped build, then the same combo with the member-body repair on). Measured on
#: the issue's board: 17.5 s of written builds against a 4.3-6 s candidate build.
FINAL_UNITS = 3


class Deadline:
    """One open deadline: when it started, when it ends, and what it stopped."""

    __slots__ = ("end", "gaps", "last", "seconds", "start", "stopped")

    def __init__(self, seconds: float):
        self.seconds = float(seconds)
        self.start = _clock()
        self.end = self.start + self.seconds
        self.stopped: list[str] = []
        self.last: float | None = None          # when the search last asked
        self.gaps: list[float] = []             # the stretches between its checks

    def passed(self) -> bool:
        return _clock() >= self.end

    def lookahead(self) -> float:
        """Seconds the search still needs if it goes on: the longest stretch it has
        run between two checks, plus :data:`FINAL_UNITS` typical (median) ones for the
        builds that are written. 0.0 until one stretch has been seen."""
        if not self.gaps:
            return 0.0
        ordered = sorted(self.gaps)
        return ordered[-1] + FINAL_UNITS * ordered[len(ordered) // 2]

    def stop(self, stage: str) -> bool:
        """Will the deadline have passed by the next check and the written builds?
        Records ``stage`` as stopped when it will."""
        now = _clock()
        if self.stopped:
            return self._record(stage)
        if self.last is not None and now > self.last:
            self.gaps.append(now - self.last)
        self.last = now
        if now + self.lookahead() < self.end:
            return False
        return self._record(stage)

    def _record(self, stage: str) -> bool:
        if stage not in self.stopped:
            self.stopped.append(stage)
        return True


_ACTIVE: ContextVar[Deadline | None] = ContextVar("sch_gd_build_deadline", default=None)


@contextmanager
def deadline(seconds: float | None) -> Iterator[Deadline | None]:
    """Open a deadline ``seconds`` from now (``None``: none, and nothing changes)."""
    if seconds is None:
        yield None
        return
    d = Deadline(seconds)
    token = _ACTIVE.set(d)
    try:
        yield d
    finally:
        _ACTIVE.reset(token)


def active() -> Deadline | None:
    return _ACTIVE.get()


def stop(stage: str) -> bool:
    """Should ``stage`` stop offering work? False when no deadline is open."""
    d = _ACTIVE.get()
    return d is not None and d.stop(stage)


def cut_short() -> bool:
    """Did the open deadline stop any stage? False when none is open."""
    d = _ACTIVE.get()
    return d is not None and bool(d.stopped)


def report(d: Deadline | None) -> dict | None:
    """``{seconds, elapsed_seconds, hit, stopped}`` of a deadline (``None`` for none)."""
    if d is None:
        return None
    return {"seconds": d.seconds, "elapsed_seconds": round(_clock() - d.start, 1),
            "hit": bool(d.stopped), "stopped": list(d.stopped),
            "lookahead_seconds": round(d.lookahead(), 1)}
