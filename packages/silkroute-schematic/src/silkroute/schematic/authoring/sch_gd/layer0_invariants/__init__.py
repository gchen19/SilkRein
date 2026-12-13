"""Layer 0 — invariants (pure correctness gate) + legibility (taste score).

The architectural keystone: these are TWO separate things and must never be
fused into one objective.

  - ``validate_invariants`` → binary pass/fail on LETHAL + HARD violations.
    A layout that fails is *broken* (electrically or visually unreadable).
  - ``legibility_score`` → a float *preference* over SOFT/COSMETIC violations
    plus flow / whitespace / crossing / bend terms. Used to *rank* valid
    layouts, never to gate them.

Both wrap the existing ``authoring/sch/boundary_score.BoundaryScore`` rather
than reimplementing detection — the current detectors stay the source of truth.
"""

from __future__ import annotations

from .gate import Evaluation, evaluate, is_better
from .invariants import InvariantReport, validate_invariants
from .legibility import (
    LegibilityCost,
    LegibilityScore,
    LegibilityWeights,
    area_weighted_legibility_cost,
    legibility_score,
)

__all__ = [
    "InvariantReport",
    "validate_invariants",
    "LegibilityScore",
    "legibility_score",
    "LegibilityCost",
    "LegibilityWeights",
    "area_weighted_legibility_cost",
    "Evaluation",
    "evaluate",
    "is_better",
]
