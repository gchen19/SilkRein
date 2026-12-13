"""The binary correctness gate (migration Step 1).

Splits the existing ``BoundaryScore`` into the part that is a hard invariant
(LETHAL + HARD) versus the part that is taste (SOFT + COSMETIC, handled by
``legibility.py``). This is the seam the current ``(lex_tuple, HPWL)`` accept
key lacks: it ranks *equal-violation* layouts purely by Manhattan wirelength,
fusing "this is broken" with "this is tighter".

This module is intentionally tiny and pure: given a ``BoundaryScore`` (produced
by the existing detectors), it answers pass/fail. No geometry, no taste.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ...sch.boundary_score import BoundaryScore, Violation


@dataclass
class InvariantReport:
    """Result of the correctness gate. ``ok`` is the only thing a gate needs."""

    ok: bool
    lethal: list[Violation] = field(default_factory=list)
    hard: list[Violation] = field(default_factory=list)

    def gate_tuple(self) -> tuple[int, int]:
        """``(n_lethal, n_hard)`` — the gate's lexicographic comparison key.

        Kept as a 2-tuple (not a sum) so a LETHAL always dominates a HARD: one
        lethal is worse than any number of hards, matching the existing
        ``BoundaryScore.lex_tuple`` tier ordering. Crucially this excludes SOFT
        and COSMETIC, which are taste and belong to ``legibility_score``.
        """
        return (len(self.lethal), len(self.hard))

    def summary(self) -> str:
        if self.ok:
            return "invariants OK (0 lethal, 0 hard)"
        return f"INVARIANTS FAILED: {len(self.lethal)} lethal, {len(self.hard)} hard"


def validate_invariants(score: BoundaryScore) -> InvariantReport:
    """Gate a candidate layout on its hard-correctness tiers only.

    A layout passes iff it has zero LETHAL and zero HARD violations. SOFT and
    COSMETIC tiers are explicitly ignored here — they belong to
    :func:`legibility_score`, which *ranks* among layouts that already pass.

    Note: this takes an already-computed ``BoundaryScore`` (from
    ``boundary_score.score_pool`` / ``score_schematic``) so the existing
    detectors remain the single source of truth for *what* a violation is.
    """

    lethal = list(score.lethal)
    hard = list(score.hard)
    return InvariantReport(ok=(not lethal and not hard), lethal=lethal, hard=hard)
