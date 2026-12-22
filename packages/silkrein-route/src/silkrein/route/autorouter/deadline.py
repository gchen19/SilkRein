"""One wall-clock budget for a whole multi-stage route (SR-2700).

``timeout_s`` used to be handed, whole, to every router run a call made: the
cooperative route gave it to Freerouting, then again to the KRT diagnosis, the
KRT finish and the per-net fallback (whose own default was 900 s), and
``autoroute`` gave it again to the walled re-route and the short repair. A
``cooperative_route(timeout_s=600)`` could take a multiple of 600 s.

A :class:`Deadline` is started once per call and threaded through every stage.
Each stage asks it for a :meth:`~Deadline.grant` — what is left of the budget,
capped by the stage's own limit — and a stage that would get less than
:data:`STAGE_MIN_S` is not started (the grant is ``None``, and the ledger says
so). Grading (DRC, zone refills) runs on the same clock but is never refused:
the contract is ``wall <= timeout_s + the grading after the last stage``.

The ledger (:meth:`Deadline.to_dict`) goes on the result as ``budget`` so a
caller can see which stage got how much, and which were skipped.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

#: A router stage is not started with less of the budget left than this — a
#: KRT finish or a Freerouting re-route in a few seconds is a wasted subprocess.
STAGE_MIN_S = 20.0
#: The share of the budget a Freerouting stage leaves for the KRT finish that
#: follows it. Handed the whole budget, FR spent it and the finish was skipped
#: (bga100 5 -> 15 unconnected, bga216 17 -> 60 at T=300, PR SR-2749).
FINISH_SHARE = 0.3


class Deadline:
    """``budget_s`` of wall clock from construction (``clock`` is injectable
    for tests)."""

    def __init__(self, budget_s: float, *, clock: Callable[[], float] = time.monotonic):
        self.budget_s = float(budget_s)
        self._clock = clock
        self._t0 = clock()
        self.stages: list[dict[str, Any]] = []

    def elapsed(self) -> float:
        return self._clock() - self._t0

    def remaining(self) -> float:
        return max(0.0, self.budget_s - self.elapsed())

    def grant(self, stage: str, cap_s: float | None = None, *,
              min_s: float = STAGE_MIN_S, reserve_s: float | None = 0.0) -> float | None:
        """Seconds ``stage`` may run: what is left less ``reserve_s`` (kept for
        the stages after it), at most ``cap_s``; ``None`` (recorded as skipped)
        when that is under ``min_s`` — or under ``cap_s`` itself, when the stage
        asked for less than ``min_s``."""
        left = self.remaining()
        reserve_s = float(reserve_s or 0.0)                 # None/False: nothing kept
        avail = max(0.0, left - max(0.0, reserve_s))
        want = avail if cap_s is None else min(float(cap_s), avail)
        want = round(want, 1)
        row = {"stage": stage, "at_s": round(self.elapsed(), 1), "left_s": round(left, 1)}
        if reserve_s:
            row["reserved_s"] = round(reserve_s, 1)
        if want < (min_s if cap_s is None else min(min_s, float(cap_s))):
            row.update(granted_s=None, skipped=True)
            self.stages.append(row)
            return None
        row["granted_s"] = want
        self.stages.append(row)
        return want

    def finish_reserve(self) -> float:
        """What a router stage leaves for a KRT finish after it:
        :data:`FINISH_SHARE` of the budget, never less than :data:`STAGE_MIN_S`."""
        return max(STAGE_MIN_S, FINISH_SHARE * self.budget_s)

    def spent_reason(self, stage: str) -> str:
        """The sentence a skipped stage carries."""
        return (f"{stage} not started: {self.remaining():.0f}s of the "
                f"{self.budget_s:g}s budget left (needs {STAGE_MIN_S:g}s)")

    def to_dict(self) -> dict[str, Any]:
        return {"budget_s": self.budget_s, "elapsed_s": round(self.elapsed(), 1),
                "remaining_s": round(self.remaining(), 1), "stages": list(self.stages)}


def start(timeout_s: float, deadline: Deadline | None = None) -> Deadline:
    """The caller's deadline when it handed one down, else a fresh one."""
    return deadline if deadline is not None else Deadline(timeout_s)


def cap_per_net(option: Any, deadline: Deadline) -> Any:
    """The ``per_net_finish`` option with its ``budget_s`` held inside what is
    left of ``deadline`` — ``False`` (off) when nothing useful is left."""
    from .per_net_finish import settings
    cfg = settings(option)
    if cfg is None:
        return option
    granted = deadline.grant("per_net_finish", cfg["budget_s"])
    if granted is None:
        return False
    return {**cfg, "budget_s": granted,
            "net_timeout_s": min(float(cfg["net_timeout_s"]), granted)}
