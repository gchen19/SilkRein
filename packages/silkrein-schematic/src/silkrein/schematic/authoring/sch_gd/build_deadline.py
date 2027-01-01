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

**The last repair (#669).** The sheet that is written gets one bounded legibility ladder
(``stopped_rescue``), and its time comes out of the deadline: :meth:`Deadline.stop` also
holds back :meth:`Deadline.repair_reserve`, so the search ends that much sooner. Inside the
repair (:func:`finishing`) each rung asks the clock again (:meth:`Deadline.rung_too_late`),
so a repair the box runs slower than reserved is cut, never the deadline.
:func:`repair_report` says what was reserved, what it took and what it did not try.

A pick with levers is also checked on the sheet it ships before it is written, which the
default sheet is not: 45 s on that board, and a 300 s build ran 314 s for want of it. So a
lever is taken only while there is room for those checks too (``taking``), and they are held
back from then on. A complete search may also probe other picks when one is refused; that
took 60 s and with it the time of the repair. So with less room than that (:func:`checks_cut`)
a refused pick, or one there is no time to check, gives way to the default sheet, which the
repair then works on.

Some levers are judged on the sheets as they ship before they are taken (#960): four full
builds with no check between them, 56 s against 6-7 s stretches, after a check that had
allowed for one stretch. They left the repair one rung of two, or the written build none of
its label passes. So such a comparison starts only with room for it (:func:`no_room_to_ship`).
The same board on a faster box got further and lost the repair two other ways: most stretches
were then checks with no build between them, so the typical one said nothing of a build's cost
(:meth:`Deadline.typical`), and the selection's lane search asked no clock at all.

**The passes over the sheet that is written (#768).** A sheet above the selector's size
gate is built once, with no search to stop, and the label passes that follow that build
score the whole sheet per trial: on a 56-part root sheet of a hierarchy the one build took
70 s and those passes 285 s, none of it under any check, so a 150 s budget ran 390 s.
Inside :func:`writing` — the passes over the sheet being written, never a frame the search
judges or memoises — ``work_bound`` asks :func:`overdue` before each trial of the stages
it names there, and once the clock has passed they stop offering work: the sheet keeps
what it had accepted. One build of a sheet is still never interrupted;
:meth:`Deadline.unchecked` is the longest stretch that ran with no check, and on which
sheet, for the result to name.

A cut-short pick is never memoised, recorded for reuse or served to a later
caller: it depends on how fast the box was. With no deadline open nothing here is
read and nothing changes.

**Nor the other way round (#941).** The memos of finished answers (the selector's combo,
the rescue ladder's, the lane search's) are keyed on the spec and outlive the build. A
build under a clock that read one shipped the full search's pick where the same call in a
fresh process ships what its budget reached, and called it the best found so far. So such
a build is served only what it answered itself: they are written with :func:`keep` and read
with :func:`recall`. What a complete search under a clock answers is still kept for the
builds without one. The memos of single builds and of their scores are served to all: they
hold what one build would give again, so they change how far a search gets, not its answer.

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
#: (the pick's build, then the shipped one with the member-body repair on, and its label
#: pass). Measured on the issue's board at seven speeds (#960): 2, 2.8 and 0.8, as each has
#: passes on that a candidate's has off. At 3 the deadline passed in the last of them, and a
#: sheet without its label passes shipped a LETHAL.
FINAL_UNITS = 6
#: What of them is behind the search when its last repair starts: the pick's build, which
#: the repair works on. It costs 2; counted short because the second rung runs half a stretch
#: longer than the first, which is what it is judged by.
REPAIRED_UNITS = 1.5

#: How many typical stretches the search holds back for the last repair (#669): on the
#: issue's board two rungs, each a build with every repair pass on (twice a candidate's)
#: and the reading of its sheet, clear its five HARD findings.
REPAIR_UNITS = 6
#: What the first rung is taken to cost. After it, the longest rung seen.
RUNG_UNITS = 3

#: What the checks of a pick with levers cost, in typical stretches: the pick and the
#: default sheet, each built and read as shipped. Measured: 44 s against 7-8 s stretches.
CHECK_UNITS = 6
#: The same with the probes of other picks a complete search makes when one is refused.
FULL_CHECK_UNITS = 12

#: What building and reading ONE sheet as it ships is taken to cost, when a lever is judged
#: on a pair of them (#960). Measured: 8 to 11 for the pair, in the stretch as it is known
#: when the question is asked.
SHIPPED_SHEET_UNITS = 6
#: The same against the sheet's own candidate build, where that is more. A candidate of the
#: orientation gate makes several builds, and so does its shipped sheet: 45 s after a
#: candidate of 16.7 s, 32 s after one of 11.9 s.
SHIPPED_SHEET_OWN = 3

#: ``Deadline.why``: what cut the search short.
DEADLINE = "deadline"
REQUESTED = "stop_requested"


def _median(seconds: list[float]) -> float:
    return sorted(seconds)[len(seconds) // 2] if seconds else 0.0


class Deadline:
    """One open deadline: when it started, when it ends (``seconds=None``: never), who
    may ask for a stop before that, and what it stopped."""

    __slots__ = ("answers", "asked", "built", "end", "finishing", "gaps", "last", "levers",
                 "picked", "quiet", "repair", "rung_at", "rungs", "seconds", "seen_at", "sheet",
                 "sheets_left", "start", "stopped", "why", "writing")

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
        self.built: dict = {}                   # seconds each candidate build took, by key
        self.levers = False                     # does the pick so far have levers?
        self.sheets_left = 0                    # of a hierarchy, after the one being drawn
        self.repair: dict | None = None         # what the last repair did
        self.rung_at: float | None = None       # when the repair last asked
        self.rungs: list[float] = []            # the stretches between its checks
        self.writing = 0                        # inside the passes of the written sheet
        self.sheet: str | None = None           # of a hierarchy, the one being drawn
        self.seen_at = self.start               # when anything last asked the clock
        self.quiet: dict | None = None          # the longest stretch nothing asked in
        self.answers: dict = {}                 # what this build kept in the answer memos

    def seen(self, now: float, stage: str) -> None:
        """A check at ``now``: keep the longest stretch that ran without one (#768)."""
        gap = now - self.seen_at
        self.seen_at = now
        if self.quiet is None or gap > self.quiet["seconds"]:
            self.quiet = {"seconds": gap, "ended_at": stage,
                          **({"sheet": self.sheet} if self.sheet is not None else {})}

    def overdue(self, stage: str) -> bool:
        """Has the clock passed, for a pass over the sheet that is written (#768), or
        will it have once the sheets still to come are built? Only inside
        :func:`writing`; a True records ``stage`` as stopped."""
        if self.seconds is None or not self.writing:
            return False
        now = _clock()
        self.seen(now, stage)
        # each sheet of a hierarchy still to come costs at least one build
        ahead = self.sheets_left * (self.warm() or self.typical())
        return now + ahead >= self.end and self._record(stage)

    def unchecked(self) -> dict | None:
        """``{seconds, ended_at[, sheet]}``: the longest stretch of this build in which
        nothing asked the clock, the check that ended it (or the end of the build, for
        what ran after the last one: the last sheet's passes and the board) and the
        sheet it was on. ``None`` before the first check."""
        if self.quiet is None:
            return None
        tail = _clock() - self.seen_at          # what ran after the last check
        longest = self.quiet if self.quiet["seconds"] >= tail else {
            "seconds": tail, "ended_at": "the end of the build",
            **({"sheet": self.sheet} if self.sheet is not None else {})}
        return {**longest, "seconds": round(longest["seconds"], 1)}

    def passed(self) -> bool:
        return _clock() >= self.end

    def lookahead(self) -> float:
        """Seconds the search still needs if it goes on: the longest stretch it has
        run between two checks, plus :data:`FINAL_UNITS` typical (median) ones for the
        builds that are written. 0.0 until one stretch has been seen."""
        if not self.gaps:
            return 0.0
        return max(self.gaps) + FINAL_UNITS * self.typical()

    def typical(self) -> float:
        """The median stretch between two checks, and no less than the median candidate
        build (0.0 until one has been seen). The stretches alone do not hold (#960): one in
        which nothing was built takes 0.1 s, and once those were the most, a search on the
        issue's board held back 0.6 s for a repair of 9 s."""
        return max(_median(self.gaps), _median(list(self.built.values())))

    def warm(self) -> float:
        """:meth:`typical` without the first stretch, which also fills the caches (twice a
        later one on the issue's board): held back at that price, a 100 s search ended
        after one candidate."""
        return max(_median(self.gaps[1:]), _median(list(self.built.values())[1:]))

    def repair_reserve(self) -> float:
        """Seconds the search leaves for the last repair of the sheet that is written."""
        return REPAIR_UNITS * self.warm()

    def rung_too_late(self) -> bool:
        """Would one more rung of the last repair run into the builds that are written
        after it: this sheet's, and those of a hierarchy's sheets still to come?"""
        if self.seconds is None:
            return False
        now = _clock()
        if self.rung_at is not None:
            self.rungs.append(now - self.rung_at)
        self.rung_at = now
        unit = self.warm() or self.typical()
        rung = max(self.rungs, default=RUNG_UNITS * unit)
        # the first of this sheet's written builds is the one being repaired
        written = unit * (FINAL_UNITS * (1 + self.sheets_left) - REPAIRED_UNITS)
        return now + rung + written >= self.end

    def rung_stop(self, stage: str) -> bool:
        """:meth:`stop` inside the last repair: may it build another rung? The search's
        own reserves do not count here, the repair is what they were held back for."""
        if not self.stopped and self.interrupted(stage):
            return True                         # asked to stop during a complete search's
        if self.rung_too_late():
            self.repair["complete"] = False
            return self._record(stage)
        self.repair["builds"] += 1
        return False

    def check_reserve(self) -> float:
        """Seconds the checks of a pick with levers take before it is written."""
        return CHECK_UNITS * self.warm()

    def stop(self, stage: str, *, taking: bool = False) -> bool:
        """Will the deadline have passed by the next check, the checks of the pick, its
        repair and the written builds? Records ``stage`` as stopped when it will.
        ``taking``: the stage may give the pick a lever."""
        if self.interrupted(stage):
            return self._record(stage)
        if self.seconds is None:
            return False
        now = _clock()
        self.seen(now, stage)
        if self.last is not None and now > self.last:
            self.gaps.append(now - self.last)
        self.last = now
        after = self.repair_reserve() + (self.check_reserve() if taking or self.levers else 0.0)
        if now + self.lookahead() + after < self.end:
            return False
        return self._record(stage)

    def interrupted(self, stage: str) -> bool:
        """Has the search been stopped, or been asked to since the last check? Reads no
        clock: a deadline is judged only by :meth:`stop`."""
        if self.stopped:
            return True
        return self.asked() and self._record(stage, REQUESTED)

    def cut(self, stage: str) -> bool:
        """End ``stage`` on the clock. Always True."""
        return self._record(stage)

    def _record(self, stage: str, why: str = DEADLINE) -> bool:
        self.why = self.why or why
        if stage not in self.stopped:
            self.stopped.append(stage)
        if self.why == REQUESTED:
            search_stops.note(stage, REQUESTED, whole_build=True)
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


def stop(stage: str, *, taking: bool = False) -> bool:
    """Should ``stage`` stop offering work? False when no deadline is open."""
    d = _ACTIVE.get()
    return d is not None and (d.rung_stop(stage) if d.finishing else d.stop(stage, taking=taking))


@contextmanager
def finishing() -> Iterator[None]:
    """The last repair of the sheet a stopped build writes (``stopped_rescue``): for the
    block :func:`stop` lets work through while the clock has room for it. The search stays
    cut short."""
    d = _ACTIVE.get()
    if d is None:
        yield
        return
    began, before = _clock(), d.finishing
    d.finishing, d.rung_at = True, None
    if d.repair is None:
        d.repair = {"seconds": 0.0, "builds": 0, "complete": True}
    try:
        yield
    finally:
        if d.rung_at is not None:               # the last rung had no check after it
            d.rungs.append(_clock() - d.rung_at)
        d.finishing, d.rung_at = before, None
        d.repair["seconds"] += _clock() - began


@contextmanager
def writing() -> Iterator[None]:
    """The passes over the sheet that is written, for the block: the only place
    :func:`overdue` can end a stage (#768). A frame the search judges, or a memo keeps,
    is never built inside one, so no such frame depends on the clock."""
    d = _ACTIVE.get()
    if d is None:
        yield
        return
    d.writing += 1
    try:
        yield
    finally:
        d.writing -= 1


def written(fn, *args, **kwargs):
    """``fn(*args, **kwargs)`` inside :func:`writing`."""
    with writing():
        return fn(*args, **kwargs)


def overdue(stage: str) -> bool:
    """Should ``stage``, a pass over the sheet that is written, stop offering work
    because the clock has passed? False when no timed deadline is open, and outside
    :func:`writing`."""
    d = _ACTIVE.get()
    return d is not None and d.overdue(stage)


def holds(combo: dict) -> None:
    """The search holds this pick."""
    d = _ACTIVE.get()
    if d is not None:
        d.levers = bool(combo)


def _no_room(d: Deadline, seconds: float) -> bool:
    """Would ``seconds`` more run into the repair and the builds that are written?"""
    after = d.repair_reserve() + FINAL_UNITS * d.typical()
    return _clock() + seconds + after >= d.end


def checks_cut() -> bool:
    """Has a clock cut the search short, or is there no room for every check a complete
    search makes of its pick (then it is cut here)?"""
    d = _ACTIVE.get()
    if d is None or d.seconds is None:
        return False
    if d.stopped:
        return d.why == DEADLINE
    return _no_room(d, FULL_CHECK_UNITS * d.warm()) and d.cut("ship_checks")


def no_room_to_check() -> bool:
    """After :func:`checks_cut`: not even room to check the pick itself?"""
    d = _ACTIVE.get()
    return d is not None and _no_room(d, d.check_reserve())


@contextmanager
def building(key) -> Iterator[None]:
    """The block builds the candidate ``key``: an open deadline keeps the seconds it took."""
    d = _ACTIVE.get()
    if d is None or d.seconds is None:
        yield
        return
    began = _clock()
    yield
    d.built[key] = _clock() - began


def no_room_to_ship(sheets) -> bool:
    """Would building the ``sheets`` (keys, as :func:`building` takes them) as they ship, to
    judge a lever on them, run into the repair and the builds that are written? Then the
    search is cut here (#960)."""
    d = _ACTIVE.get()
    if d is None or d.seconds is None or not sheets:
        return False
    if d.stopped:
        return d.why == DEADLINE
    seconds = sum(max(SHIPPED_SHEET_UNITS * d.warm(), SHIPPED_SHEET_OWN * d.built.get(k, 0.0))
                  for k in sheets)
    return _no_room(d, seconds) and d.cut("shipped_comparison")


def room_for_repair() -> bool:
    """Was the search cut short, with time left for a first rung of the last repair?"""
    d = _ACTIVE.get()
    if d is None or not d.stopped:
        return False
    d.rung_at = None
    return not d.rung_too_late()


def repair_incomplete() -> None:
    """The last repair left a rung untried, for its allowance of builds."""
    d = _ACTIVE.get()
    if d is not None and d.repair is not None:
        d.repair["complete"] = False


def timed() -> bool:
    """Is a deadline with a clock open?"""
    d = _ACTIVE.get()
    return d is not None and d.seconds is not None


def keep(memo: dict, key, answer) -> None:
    """``memo[key] = answer``, a finished answer of this build (#941)."""
    memo[key] = answer
    d = _ACTIVE.get()
    if d is not None:
        d.answers[id(memo), key] = answer


def recall(memo: dict, key):
    """``memo.get(key)``; under a clock only the very answer this build kept there, never
    an earlier build's (#941)."""
    answer = memo.get(key)
    if answer is None or not timed():
        return answer
    return answer if _ACTIVE.get().answers.get((id(memo), key)) is answer else None


def sheets(names: list[str]) -> Iterator[tuple[int, str]]:
    """``enumerate(names, 1)`` over a hierarchy's sheets. The open deadline knows how many
    are still to be written, so one sheet's repair does not spend their time."""
    d = _ACTIVE.get()
    for number, name in enumerate(names, 1):
        if d is not None:
            if d.seconds is not None and number > 1:    # #768: a stretch is one sheet's
                d.seen(_clock(), "the end of the sheet")
            d.sheets_left, d.levers, d.sheet = len(names) - number, False, name
        yield number, name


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


def why() -> str:
    """What cut the search short: :data:`DEADLINE` or :data:`REQUESTED` (``""``: nothing)."""
    d = _ACTIVE.get()
    return (d.why or "") if d is not None else ""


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


def repair_report(d: Deadline | None) -> dict | None:
    """``{reserved_seconds, seconds, builds, complete}`` of the last repair: what the
    search held back for it, what it took, the candidate builds it made, and whether every
    rung that applied was tried. ``None`` for a search that was not cut short."""
    if d is None or d.seconds is None or not d.stopped:
        return None
    did = d.repair or {"seconds": 0.0, "builds": 0, "complete": False}
    return {"reserved_seconds": round(d.repair_reserve(), 1),
            **did, "seconds": round(did["seconds"], 1)}


def report(d: Deadline | None) -> dict | None:
    """``{seconds, elapsed_seconds, hit, stopped}`` of a deadline (``None`` for none)."""
    if d is None or d.seconds is None:
        return None
    return {"seconds": d.seconds, "elapsed_seconds": round(_clock() - d.start, 1),
            "hit": bool(d.stopped), "stopped": list(d.stopped),
            "lookahead_seconds": round(d.lookahead(), 1)}


def unchecked(d: Deadline | None) -> dict | None:
    """:meth:`Deadline.unchecked` of a timed deadline (``None`` for none)."""
    return d.unchecked() if d is not None and d.seconds is not None else None
