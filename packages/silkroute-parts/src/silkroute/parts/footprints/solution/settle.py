"""#595 — the parts chosen again where the first choice breaks a limit.

A place takes the cheapest part that does the job. That choice is this tool's, so a limit it
breaks is not yet out of reach: the parts are chosen once more for each broken limit, with
its own figure first. The first solution that keeps every limit is taken. If there is none, a
limit **fails** only where the choice made for it breaks it too, a part of unknown figure
counted as nothing; otherwise it is *not shown*, since a mix of the choices was not looked for.
"""
from __future__ import annotations

from collections.abc import Callable

from .choose import Prefer
from .verdict import WORDS, Check, Solution, in_order


def _broken(s: Solution) -> list[Check]:
    return [c for c in s.checks if c.status == "fails"]


def settle(attempt: Callable[[Prefer | None], Solution], priorities: tuple[str, ...]) -> Solution:
    """The solution to show; ``attempt`` builds it by one preference."""
    first = attempt(None)
    broken = _broken(first)
    if not broken:
        return first
    again: dict[str, list[Solution]] = {c.metric: [] for c in broken}
    for unknown_first in (False, True):
        for metric, runs in again.items():
            runs.append(attempt(Prefer(metric, unknown_first)))
        fits = [(m, runs[-1]) for m, runs in again.items() if not _broken(runs[-1])]
        if fits:
            best = in_order([s for _, s in fits], priorities)[0]
            metric = next(m for m, s in fits if s is best)
            best.findings.notes.append(f"its parts are chosen for the {WORDS[metric]} first, "
                                       f"which the cheapest ones take over its limit")
            return best
    for c in broken:
        other = next((s for s in again[c.metric]
                      if all(x.metric != c.metric for x in _broken(s))), None)
        if other is not None:
            c.status = "marginal"
            c.text += (f", with the parts chosen here; others of those given keep it, and with "
                       f"them {_broken(other)[0].text}. A mix of the two was not looked for")
    return first


__all__ = ["settle"]
