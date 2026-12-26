"""The last repair of a sheet whose search was cut short (#619, #669).

The search judges its picks in a frame that is not the shipped sheet's, and the unselected
build is what the ship guards fall back to, so without the legibility ladder a search cut
short can write the sheet it started from. Measured on the 15-part board of #498: every pick
the search held between 4 and 15 minutes ships a net merge, the guard falls back to ``{}``
(5 HARD in the eyeball lens), and two rungs of the ladder clear all five.

So a search cut short, by a caller's request or by a deadline, walks the ladder once on the
pick, and once more on ``{}`` only when the pick ships a LETHAL. Its allowance is one plain
build per rung; an orient-priced rung does not fit and is reported as left untried. Under a
deadline the time is part of the deadline too: the search held it back
(``Deadline.repair_reserve``) and each rung is tried only while the clock has room for it.
There is time for one walk, not two, so the pick's sheet is read before the walk instead of
only after it, and a pick with a LETHAL gives way to ``{}`` there (:func:`start`). A search
that ran out of work (its work bound) gets none of this.
"""
from __future__ import annotations

from collections.abc import Iterator

from silkrein.core import build_status

from . import build_deadline, search_stops


def rescue_kwargs(stats: dict, allowance: int | None = None) -> dict:
    """``rescue_levers``' meter once the search was cut short: the plain ladder after a
    request or a deadline with room for a rung, else no build. ``allowance``: what a lever
    budget of the caller's leaves, which a deadline does not raise."""
    if not build_deadline.room_for_repair():
        return {"max_builds": 0, "stats": stats}
    from .registry_rescue import _LEGIBILITY_RESCUE_LADDER
    rungs = len(_LEGIBILITY_RESCUE_LADDER)
    if allowance is not None and not build_deadline.requested():
        rungs = min(rungs, allowance)
    return {"max_builds": rungs, "stats": stats}


def start(spec, combo: dict, res, diag, context: dict):
    """``(combo, build)`` the last repair works on: the pick, or under a deadline ``{}``
    when the pick's sheet carries a LETHAL. The ship guard still weighs the pick against
    the sheet the repair leaves. The build is handed to the memo the first rung is judged
    from, which would otherwise make it again."""
    if not build_deadline.cut_short() or build_deadline.requested():
        return combo, res
    from .verification.emit_cache import remember
    if combo:
        from .ship_lethal_guard import said, shipped_lethal_kinds
        kinds = shipped_lethal_kinds(spec, res)
        if kinds:
            from .glue import _run_once
            build_status.best({}, (), displaced_by=said(kinds))
            combo, res = {}, _run_once(spec, diag=diag, **context)
    remember(spec, combo, context, res)
    return combo, res


def finish(rescue, stats: dict):
    """``rescue()``, its rungs offered although the search was stopped. A rung that did
    not fit the allowance or the time is on record. Under a clock it is the same ladder
    after a search that ended by itself: the time held back is there for it."""
    before = build_deadline.cut_short()
    if not before and not build_deadline.timed():
        return rescue()
    with build_deadline.finishing():
        out = rescue()
        if stats.get("rescue_truncated"):
            build_deadline.repair_incomplete()
    if stats.get("rescue_truncated") or build_deadline.cut_short() != before:
        search_stops.note("legibility_rescue", build_deadline.why(),
                          detail="a rung over the allowance or the time of the last repair")
    return out


def incumbents(spec, pre_rescue: dict, context: dict, rescued) -> Iterator[dict]:
    """The ship guard's fallbacks: the pre-rescue pick, once the search was cut short ``{}``
    as the ladder repairs it, and ``{}``. Lazy: the guard asks only when the pick ships a
    LETHAL."""
    yield pre_rescue
    if build_deadline.room_for_repair():
        from .glue import _run_once
        stats: dict = {}
        base = _run_once(spec, **context)
        combo, _ = finish(lambda: rescued(spec, {}, base, None,
                                          {**rescue_kwargs(stats), **context}), stats)
        yield combo
    yield {}
