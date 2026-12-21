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
* the overrun is about one candidate build (the build already running when the
  deadline passes), plus the build that is written.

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


class Deadline:
    """One open deadline: when it started, when it ends, and what it stopped."""

    __slots__ = ("end", "seconds", "start", "stopped")

    def __init__(self, seconds: float):
        self.seconds = float(seconds)
        self.start = _clock()
        self.end = self.start + self.seconds
        self.stopped: list[str] = []

    def passed(self) -> bool:
        return _clock() >= self.end

    def stop(self, stage: str) -> bool:
        """Has the deadline passed? Records ``stage`` as stopped when it has."""
        if not self.passed():
            return False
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
            "hit": bool(d.stopped), "stopped": list(d.stopped)}
