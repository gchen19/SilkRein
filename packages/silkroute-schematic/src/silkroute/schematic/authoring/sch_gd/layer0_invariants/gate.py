"""The accept criterion (migration Step 1) — the replacement for ``(lex, HPWL)``.

The current optimizer accepts a candidate iff
``candidate.acceptance_key < best.acceptance_key`` where
``acceptance_key = (lex_tuple, HPWL)`` (``sch/cluster_autoplacer.py:149``). That
fuses two unlike things: a hard-correctness gate (LETHAL/HARD) and a compaction
*preference* (HPWL). Because the only tiebreak is "shorter wire", equal-violation
layouts are ranked purely by tightness — the over-compaction lever.

This module splits them:

    1. GATE  — compare ``(n_lethal, n_hard)`` lexicographically. Correctness
               dominates absolutely; a candidate that worsens it is rejected
               regardless of how pretty it is.
    2. RANK  — only when the gate tuples are EQUAL, prefer lower
               ``legibility_score`` (SOFT/COSMETIC + whitespace + flow). HPWL
               is not involved.

A candidate is accepted iff ``is_better(candidate, incumbent)``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ...sch.boundary_score import BoundaryScore
from ...sch.obstacle_pool import ObstaclePool
from .invariants import InvariantReport, validate_invariants
from .legibility import LegibilityScore, legibility_score


@dataclass
class Evaluation:
    """A layout's full quality: the hard gate result + the taste score."""

    invariants: InvariantReport
    legibility: LegibilityScore

    @property
    def ok(self) -> bool:
        return self.invariants.ok


def evaluate(score: BoundaryScore, pool: Optional[ObstaclePool] = None) -> Evaluation:
    """Evaluate a scored layout into the gate result + legibility score."""
    return Evaluation(
        invariants=validate_invariants(score),
        legibility=legibility_score(score, pool),
    )


def is_better(candidate: Evaluation, incumbent: Evaluation) -> bool:
    """True iff ``candidate`` should replace ``incumbent``.

    Correctness first (lexicographic ``(lethal, hard)``); legibility only breaks
    ties among layouts with identical gate tuples. Strict: an equal-gate,
    equal-legibility candidate is NOT better (no churn on ties).
    """
    cand_gate = candidate.invariants.gate_tuple()
    base_gate = incumbent.invariants.gate_tuple()
    if cand_gate != base_gate:
        return cand_gate < base_gate
    return candidate.legibility.total < incumbent.legibility.total
