"""What the schematic search left untried, and why (#498).

``work_bound`` reports the stages it counts, and ``lever_selection.reason`` names a search
that its budget, deadline or work bound ended. The searches with a trial limit of their
own (the lane, comb and pin-pose searches, the fallback probes of the ship-frame floors)
stopped without a word, as did a candidate that failed to build and a lane search or
rescue ladder that did not run. Each now says so with :func:`note`, and
``lever_selection["stopped_early"]`` lists them: ``{stage, reason, count, limit, unit,
detail}``, absent when nothing was left untried.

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


def note(stage: str, reason: str, *, count: int | None = None, limit: int | None = None,
         unit: str = "", detail: str = "") -> None:
    """``stage`` left work untried because of ``reason``. One row per (stage, reason):
    the last note stands."""
    row = {"stage": stage, "reason": reason}
    row.update({k: v for k, v in (("count", count), ("limit", limit)) if v is not None})
    row.update({k: v for k, v in (("unit", unit), ("detail", detail)) if v})
    replay([row])


def at_limit(stage: str, spent: int, limit: int, unit: str) -> bool:
    """Has ``stage`` spent its trials? A True is on record as a stop."""
    if spent < limit:
        return False
    note(stage, "trial_limit", count=spent, limit=limit, unit=unit)
    return True


def replay(rows: Iterable[dict]) -> None:
    for row in rows:
        for got in _OPEN.get():
            got[row["stage"], row["reason"]] = dict(row)


@contextmanager
def collecting() -> Iterator[dict]:
    """Collect every note made inside. ``list(d.values())`` is the rows."""
    got: dict = {}
    token = _OPEN.set((*_OPEN.get(), got))
    try:
        yield got
    finally:
        _OPEN.reset(token)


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
