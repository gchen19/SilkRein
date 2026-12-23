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

**A stop the caller asks for (#619)** is the same exit. A :class:`Deadline` can carry
``asked``, a function that says whether the build was told to stop; it is read at the
same checks, and at :func:`interrupted`, which the searches with loops of their own
read between trials. A deadline with ``asked`` and no ``seconds`` never passes: nothing
depends on the clock, and a build nobody asks to stop is the build without one. What
differs from the clock is that the caller can see whether there is a pick to write:
stopped before the first one the build is refused (:func:`refuse_without_pick`) instead
of shipping an unselected sheet.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from silkrein.core.sch_build_error import SchematicBuildError

from . import search_stops

#: The clock the deadline reads. Tests replace it.
_clock = time.monotonic

#: How many typical stretches the builds that are written cost once the search stops
#: (the shipped build, then the same combo with the member-body repair on). Measured on
#: the issue's board: 17.5 s of written builds against a 4.3-6 s candidate build.
FINAL_UNITS = 3

#: ``Deadline.why``: what cut the search short.
DEADLINE = "deadline"
REQUESTED = "stop_requested"


class Deadline:
    """One open deadline: when it started, when it ends (``seconds=None``: never), who
    may ask for a stop before that, and what it stopped."""

    __slots__ = ("asked", "end", "finishing", "gaps", "last", "picked", "seconds", "start",
                 "stopped", "why")

    def __init__(self, seconds: float | None, asked: Callable[[], bool] | None = None):
        self.seconds = None if seconds is None else float(seconds)
        self.asked = asked or (lambda: False)
        self.start = _clock()
        self.end = float("inf") if self.seconds is None else self.start + self.seconds
        self.stopped: list[str] = []
        self.why: str | None = None
        self.finishing = False                  # repairing the sheet that is written
        self.picked = False                     # has a sheet of this build been selected?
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
        if self.interrupted(stage):
            return self._record(stage)
        if self.seconds is None:
            return False
        now = _clock()
        if self.last is not None and now > self.last:
            self.gaps.append(now - self.last)
        self.last = now
        if now + self.lookahead() < self.end:
            return False
        return self._record(stage)

    def interrupted(self, stage: str) -> bool:
        """Has the search been stopped, or been asked to since the last check? Reads no
        clock: a deadline is judged only by :meth:`stop`."""
        if self.stopped:
            return True
        return self.asked() and self._record(stage, REQUESTED)

    def _record(self, stage: str, why: str = DEADLINE) -> bool:
        self.why = self.why or why
        if stage not in self.stopped:
            self.stopped.append(stage)
        if self.why == REQUESTED:
            search_stops.note(stage, REQUESTED)
        return True


_ACTIVE: ContextVar[Deadline | None] = ContextVar("sch_gd_build_deadline", default=None)


@contextmanager
def deadline(seconds: float | None, asked: Callable[[], bool] | None = None,
             ) -> Iterator[Deadline | None]:
    """Open a deadline ``seconds`` from now, that ``asked`` may bring forward (``None``
    and ``None``: none, and nothing changes)."""
    if seconds is None and asked is None:
        yield None
        return
    d = Deadline(seconds, asked)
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
    return d is not None and not d.finishing and d.stop(stage)


@contextmanager
def finishing() -> Iterator[None]:
    """The last repair of the sheet a stopped build writes (``stopped_rescue``): for the
    block :func:`stop` lets work through. The search stays cut short."""
    d = _ACTIVE.get()
    if d is None:
        yield
        return
    before, d.finishing = d.finishing, True
    try:
        yield
    finally:
        d.finishing = before


def cut_short() -> bool:
    """Did the open deadline stop any stage? False when none is open."""
    d = _ACTIVE.get()
    return d is not None and bool(d.stopped)


def interrupted(stage: str) -> bool:
    """:func:`cut_short`, or the caller has just asked for a stop: for a loop that has no
    :func:`stop` of its own between its trials."""
    d = _ACTIVE.get()
    return d is not None and d.interrupted(stage)


def asked() -> bool:
    """Has the caller asked for a stop? Unlike :func:`interrupted` this stops nothing."""
    d = _ACTIVE.get()
    return d is not None and (d.why == REQUESTED or d.asked())


def ended(stage: str, why: str) -> None:
    """``stage``, a search with a clock of its own, was cut short (``why``: :data:`DEADLINE` or
    :data:`REQUESTED`) and what it had is the sheet."""
    d = _ACTIVE.get()
    if d is not None:
        d._record(stage, why)


def requested() -> bool:
    """Was the search cut short because the caller asked?"""
    d = _ACTIVE.get()
    return d is not None and d.why == REQUESTED


def picked() -> None:
    """A sheet of this build has its lever combo: from here a stop writes what there is."""
    d = _ACTIVE.get()
    if d is not None:
        d.picked = True


def refuse_without_pick() -> None:
    """Refuse a build whose search was stopped on request before its first pick, which is
    made when the base candidates are built (``best_so_far`` is ``null`` until then). A
    later sheet of a hierarchy ships what it has, as under a deadline: the sheets before
    it are on disk already."""
    d = _ACTIVE.get()
    if d is not None and d.why == REQUESTED and not d.picked:
        msg = ("the build was stopped on request before the search had a first pick, so no "
               "schematic was written")
        raise SchematicBuildError(
            "stopped_on_request", msg, detail={"stopped": list(d.stopped)},
            hint="build again, and ask for the stop once build_status shows a best_so_far")


def selection_verdict() -> dict:
    """The ``lever_selection`` fields of a search that was cut short, or ``{}``."""
    d = _ACTIVE.get()
    if d is None or not d.stopped:
        return {}
    if d.why == REQUESTED:
        return {"reason": REQUESTED}
    return {"reason": DEADLINE, "deadline": report(d)}


def report(d: Deadline | None) -> dict | None:
    """``{seconds, elapsed_seconds, hit, stopped}`` of a deadline (``None`` for none)."""
    if d is None or d.seconds is None:
        return None
    return {"seconds": d.seconds, "elapsed_seconds": round(_clock() - d.start, 1),
            "hit": bool(d.stopped), "stopped": list(d.stopped),
            "lookahead_seconds": round(d.lookahead(), 1)}
