"""Let the router judge: a few distinct floorplans, then rounds aimed at the nets that failed.

No route-free score ranks good placements (``design/router_bench/2026-09-27-1723-ranker.md``), so
the choice is made on routed boards. The number of routings is fixed by the arguments, so the
result does not depend on how fast the machine is.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from .brief import Brief
from .problem import Problem
from .solve import Solution, solve

#: How much more a millimetre of a failed net costs in the next round.
RAISE = 2.0


@dataclass(frozen=True)
class Verdict:
    """What the router and DRC said of one placement. ``score`` sorts, lowest best;
    ``failed_nets`` are the signal nets left open or in error."""

    score: tuple
    failed_nets: tuple[str, ...] = ()

    @property
    def clean(self) -> bool:
        return not any(self.score[:2])


def place_and_route(
    problem: Problem,
    brief: Brief | dict | None,
    judge: Callable[[Solution, str], Verdict],
    *,
    variants: int = 3,
    rounds: int = 2,
    **solve_kw,
) -> tuple[Solution, list[dict]]:
    """The best floorplan by ``judge(solution, name)`` and a row per try.

    Variants ``0 .. variants - 1`` are judged until one is clean. If none is, each round starts from
    the best so far, with every net that failed there costing :data:`RAISE` times more."""
    log: list[dict] = []
    best: tuple[Solution, Verdict] | None = None

    def judged(sol: Solution, name: str) -> Verdict:
        nonlocal best
        verdict = judge(sol, name)
        better = best is None or verdict.score < best[1].score
        log.append(
            {
                "try": name,
                "score": list(verdict.score),
                "failed_nets": list(verdict.failed_nets),
                "kept": better,
            }
        )
        if better:
            best = (sol, verdict)
        return verdict

    for k in range(variants):
        if judged(solve(problem, brief, variant=k, **solve_kw), f"variant {k}").clean:
            return best[0], log
    cost: dict[str, float] = {}
    for n in range(rounds):
        start, verdict = best
        if not verdict.failed_nets:
            break
        for net in verdict.failed_nets:
            cost[net] = cost.get(net, 1.0) * RAISE
        here = replace(
            problem,
            parts=[
                replace(p, at=start.positions[p.ref], rot=start.rotations[p.ref])
                for p in problem.parts
            ],
        )
        again = solve(
            here, brief, variant=100 + n, warm=True, weights={"nets": dict(cost)}, **solve_kw
        )
        if judged(again, f"round {n + 1}").clean:
            break
    return best[0], log
