"""The last repair of a sheet whose search was stopped on request (#619).

Past a deadline the legibility ladder is skipped: the time is up. A caller who asks for a
stop has no such clock, and wants the sheet that is written to be a good one. The search
judges its picks in a frame that is not the shipped sheet's, and the unselected build is
what the ship guards fall back to, so without the ladder a stop can write the sheet the
search started from. Measured on the 15-part board of #498: every pick the search held
between 4 and 15 minutes ships a net merge, the guard falls back to ``{}`` (5 HARD in the
eyeball lens), and two rungs of the ladder, 20 s, clear all five.

So a requested stop walks the ladder once on the pick, and once more on ``{}`` only when
the pick ships a LETHAL. Its allowance is one plain build per rung; an orient-priced rung
does not fit and is reported as left untried. A clock deadline gets none of this.
"""
from __future__ import annotations

from collections.abc import Iterator

from . import build_deadline, search_stops


def rescue_kwargs(stats: dict) -> dict:
    """``rescue_levers``' meter once the search was cut short: no build under a deadline
    or a spent work bound, the plain ladder after a request."""
    if not build_deadline.requested():
        return {"max_builds": 0, "stats": stats}
    from .registry_rescue import _LEGIBILITY_RESCUE_LADDER
    return {"max_builds": len(_LEGIBILITY_RESCUE_LADDER), "stats": stats}


def finish(rescue, stats: dict):
    """``rescue()``, its rungs offered although the search was stopped. A rung that did
    not fit the allowance is on record."""
    if not build_deadline.requested():
        return rescue()
    with build_deadline.finishing():
        out = rescue()
    if stats.get("rescue_truncated"):
        search_stops.note("legibility_rescue", build_deadline.REQUESTED,
                          detail="a rung over the allowance of a stopped build")
    return out


def incumbents(spec, pre_rescue: dict, context: dict, rescued) -> Iterator[dict]:
    """The ship guard's fallbacks: the pre-rescue pick, after a request ``{}`` as the
    ladder repairs it, and ``{}``. Lazy: the guard asks only when the pick ships a LETHAL."""
    yield pre_rescue
    if build_deadline.requested():
        from .glue import _run_once
        stats: dict = {}
        base = _run_once(spec, **context)
        combo, _ = finish(lambda: rescued(spec, {}, base, None,
                                          {**rescue_kwargs(stats), **context}), stats)
        yield combo
    yield {}
