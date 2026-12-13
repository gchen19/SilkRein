"""Did the route run out of its budget in ANY stage? (SR-2970)

``stamp_budget`` (:mod:`.fr_budget`, SR-2569) sets ``timed_out`` / ``partial``
from the Freerouting run alone. Since SR-2700 one ``timeout_s`` is shared by
every stage, so the budget can just as well run out AFTER Freerouting
finished inside its grant: the cooperative KRT finish is killed at the
deadline (``cooperative.stage: "krt_finish_failed"``), or is not started at
all (``"budget_spent"``), or the per-net fallback stops on the clock. Measured
on daq_node at ``timeout_s=600`` (SR-2796): ``remaining_s`` 0.0, 14 unconnected,
and ``partial: False`` — a caller that trusted ``partial`` read a board cut off
by the clock as a finished route.

:func:`stamp_budget_spent` puts ``budget_spent`` on the result — the name of
the first stage the budget cut, or ``None`` — and makes ``partial`` true with
it. ``partial`` keeps its SR-2186 meaning ("this board is not the route's last
word"), now for every stage; ``timed_out`` stays Freerouting's own (the walled
re-route reads it as "FR used its whole grant").

The evidence is the stages' own, never the clock alone: ``remaining_s`` near 0
also happens after a stage that FINISHED, because grading (DRC, refills) runs
on the same clock and is never refused (:mod:`.deadline`).

* a ledger row ``skipped`` — a stage the remainder could not hold;
* Freerouting's ``timed_out`` — ``"freerouting"``;
* the cooperative finish's ``stage: "budget_spent"`` (its nested ledger names
  the stage, ``budget_stage``) or its KRT run's ``timed_out``;
* the per-net fallback ``stopped_by: "budget_s"`` with the route's own budget
  gone too (its own cap alone is a design limit, not the caller's clock).

Not covered: the SR-2071 short repair, which runs after the result is assembled;
a short it could not repair is on the DRC verdict.
"""
from __future__ import annotations

from typing import Any

from .deadline import STAGE_MIN_S, Deadline


def budget_spent_stage(result: dict[str, Any], deadline: Deadline | None) -> str | None:
    """The first stage of this route the budget cut, or ``None``."""
    for row in (deadline.stages if deadline is not None else []):
        if row.get("skipped"):
            return str(row.get("stage"))
    if result.get("timed_out"):
        return "freerouting"
    coop = result.get("cooperative") or {}
    if coop.get("stage") == "budget_spent":
        return str(coop.get("budget_stage") or "krt_finish")
    if coop.get("timed_out"):
        return "krt_finish"
    pn = coop.get("per_net_finish") or {}
    if (pn.get("stopped_by") == "budget_s" and deadline is not None
            and deadline.remaining() < STAGE_MIN_S):
        return "per_net_finish"
    return None


def stamp_budget_spent(result: dict[str, Any], deadline: Deadline | None) -> dict[str, Any]:
    """Put ``budget_spent`` on ``result``; a cut stage makes ``partial`` true,
    with a warning naming it (Freerouting's own cut already carries one)."""
    stage = budget_spent_stage(result, deadline)
    result["budget_spent"] = stage
    if stage is not None and not result.get("partial"):
        result["partial"] = True
        budget = f" {deadline.budget_s:g}s" if deadline is not None else ""
        result.setdefault("warnings", []).append(
            f"the route ran out of its{budget} budget in the {stage} stage: this is "
            f"a PARTIAL board (budget_spent), graded as it stands — see budget.stages.")
    return result
