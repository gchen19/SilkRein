"""What the schematic search left untried, and why (#498).

``work_bound`` reports the stages it counts, and ``lever_selection.reason`` names a search
that its budget, deadline or work bound ended. The searches with a trial limit of their
own (the lane, comb and pin-pose searches, the fallback probes of the ship-frame floors)
stopped without a word, as did a candidate that failed to build and a lane search or
rescue ladder that did not run. Each now says so with :func:`note`, and
``lever_selection["stopped_early"]`` lists them: ``{stage, reason, count, limit, unit,
detail, candidate}``, absent when nothing was left untried. ``candidate`` is the lever combo
whose sheet was being searched (:func:`about`), which need not be the one that shipped; a
row without it is about the whole search.

Report only: nothing in the search reads a note, so no selection depends on one. A memo
that answers for a search replays the notes that search made (:func:`replay`).
"""
from __future__ import annotations

import functools
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

#: every open collector; a note goes to all of them
_OPEN: ContextVar[tuple[dict, ...]] = ContextVar("sch_gd_search_stops", default=())
#: the candidate the notes are about (:func:`about`)
_ABOUT: ContextVar[str | None] = ContextVar("sch_gd_search_stops_about", default=None)
#: the reason of a sheet the last guard's readers could not measure (``ship_guard``)
NOT_MEASURED = "shipped_sheet_not_measured"


def note(stage: str, reason: str, *, count: int | None = None, limit: int | None = None,
         unit: str = "", detail: str = "", whole_build: bool = False) -> None:
    """``stage`` left work untried because of ``reason``. One row per (stage, reason):
    the last note stands (:func:`_slot` has the exception). ``whole_build``: the build
    stopped, whatever candidate it was on."""
    row = {"stage": stage, "reason": reason}
    row.update({k: v for k, v in (("count", count), ("limit", limit)) if v is not None})
    row.update({k: v for k, v in (("unit", unit), ("detail", detail)) if v})
    candidate = _ABOUT.get()
    if candidate is not None and not whole_build:
        row["candidate"] = candidate
    replay([row])


def at_limit(stage: str, spent: int, limit: int, unit: str) -> bool:
    """Has ``stage`` spent its trials? A True is on record as a stop."""
    if spent < limit:
        return False
    note(stage, "trial_limit", count=spent, limit=limit, unit=unit)
    return True


def _slot(row: dict) -> tuple:
    """What a later row replaces. A sheet that could not be measured keeps its own, per
    lens: one of them may be the guard's baseline, and its row says why the guard was off."""
    slot = (row["stage"], row["reason"])
    if row["reason"] != NOT_MEASURED:
        return slot
    lens = row.get("detail", "").partition(":")[0]
    return (*slot, row.get("candidate"), lens)


def replay(rows: Iterable[dict]) -> None:
    for row in rows:
        for got in _OPEN.get():
            got[_slot(row)] = dict(row)


@contextmanager
def collecting() -> Iterator[dict]:
    """Collect every note made inside. ``list(d.values())`` is the rows."""
    got: dict = {}
    token = _OPEN.set((*_OPEN.get(), got))
    try:
        yield got
    finally:
        _OPEN.reset(token)


@contextmanager
def about(combo: dict) -> Iterator[None]:
    """Notes made inside belong to the sheet of ``combo`` and say so."""
    token = _ABOUT.set("+".join(sorted(combo or {})) or "{}")
    try:
        yield
    finally:
        _ABOUT.reset(token)


@contextmanager
def only_compared() -> Iterator[None]:
    """The block searches sheets to compare them, and the one that ships is searched (or its
    notes replayed) again when it does. So a note about a candidate goes no further than
    this block; one about the whole build does."""
    got: dict = {}
    token = _OPEN.set((got,))
    try:
        yield
    finally:
        _OPEN.reset(token)
        replay(row for row in got.values() if "candidate" not in row)


def reported(select):
    """A selection whose ``RunResult.lever_selection`` lists what was left untried."""
    @functools.wraps(select)
    def run(*args, **kwargs):
        with collecting() as got:
            res = select(*args, **kwargs)
        if got:
            res.lever_selection["stopped_early"] = list(got.values())
        return res
    return run
