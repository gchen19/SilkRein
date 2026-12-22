"""Decision tracing & diagnosis — the "second system" that monitors WHY each
layer made the choice it did.

Motivation: when a schematic comes out "almost right", the hard question is
*which* decision, in *which* component, on *which* subject, with *what* inputs,
produced the wrong output — and how close it was to going the other way. A lex
tuple or a render tells you the *what*, never the *why*. This module is the why.

Every threshold-driven or taste-laden decision in ``sch_gd`` can emit a
:class:`DecisionRecord` into a :class:`Diagnostics` recorder. The recorder is
**optional everywhere** (a ``None`` recorder is a no-op), so it is pure
observability — it never changes behavior, only explains it.

Workflow when something misbehaves:

    diag = Diagnostics()
    ...run the layer, passing diag...
    diag.explain("VDD")      # every decision touching net VDD, with rationale
    diag.summary()           # counts per (component, rule, decision)
    diag.anomalies()         # FRAGILE decisions — a feature within a small margin
                             # of the threshold that flipped it. The prime suspects.
    print(diag.report())     # human-readable dump

The ``margins`` on each record are the key diagnostic signal: for every
threshold a rule consulted, we store ``(slack, threshold)`` where ``slack`` is
how far the feature sat on the decided side. A near-zero slack means the
decision was a coin-flip — exactly where "didn't behave as intended" lives.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class DecisionRecord:
    """One decision, fully explained.

    ``margins`` maps a feature name to ``(slack, threshold)``: ``slack`` is the
    signed distance from the deciding threshold on the side that was chosen
    (positive = comfortably decided, near 0 = fragile, negative = decided
    against the threshold, which usually signals a bug).
    """

    component: str
    subject: str
    decision: str
    rule: str
    rationale: str = ""
    features: dict = field(default_factory=dict)
    margins: dict[str, tuple[float, float]] = field(default_factory=dict)

    def fragility(self) -> float:
        """Worst (smallest) normalized margin across this record's thresholds.

        0.0 = a coin-flip decision; 1.0 = no finite threshold was close. A record
        with no margins is treated as non-fragile (1.0).
        """
        worst = 1.0
        for slack, threshold in self.margins.values():
            if threshold and threshold != 0:
                worst = min(worst, abs(slack) / abs(threshold))
        return worst


class Diagnostics:
    """Collects :class:`DecisionRecord`s and answers questions about them.

    Cheap to construct; pass it down into the layers you want to observe. If you
    don't pass one, the layers skip recording entirely.
    """

    def __init__(self) -> None:
        self.records: list[DecisionRecord] = []

    # --- recording --------------------------------------------------------

    def record(
        self,
        *,
        component: str,
        subject: str,
        decision: str,
        rule: str,
        rationale: str = "",
        features: Optional[dict] = None,
        margins: Optional[dict[str, tuple[float, float]]] = None,
    ) -> DecisionRecord:
        rec = DecisionRecord(
            component=component,
            subject=subject,
            decision=decision,
            rule=rule,
            rationale=rationale,
            features=dict(features or {}),
            margins=dict(margins or {}),
        )
        self.records.append(rec)
        return rec

    # --- querying ---------------------------------------------------------

    def explain(self, subject: str) -> list[DecisionRecord]:
        """Every decision recorded for one subject (e.g. a net name)."""
        return [r for r in self.records if r.subject == subject]

    def for_component(self, component: str) -> list[DecisionRecord]:
        return [r for r in self.records if r.component == component]

    def summary(self) -> dict[tuple[str, str, str], int]:
        """Counts keyed by ``(component, rule, decision)``."""
        out: dict[tuple[str, str, str], int] = {}
        for r in self.records:
            key = (r.component, r.rule, r.decision)
            out[key] = out.get(key, 0) + 1
        return out

    def anomalies(self, frac: float = 0.15) -> list[DecisionRecord]:
        """Decisions whose fragility is ``<= frac`` — a feature sat within
        ``frac`` of the threshold that flipped it. These are the fragile,
        "could-have-gone-either-way" calls to inspect first when output looks
        almost-but-not-quite right. Sorted most-fragile first.
        """
        flagged = [r for r in self.records if r.fragility() <= frac]
        return sorted(flagged, key=lambda r: r.fragility())

    # --- presentation -----------------------------------------------------

    def report(self) -> str:
        """A human-readable dump grouped by component, anomalies marked ⚠."""
        if not self.records:
            return "(no decisions recorded)"
        anomalies = set(id(r) for r in self.anomalies())
        lines: list[str] = []
        comp = None
        for r in self.records:
            if r.component != comp:
                comp = r.component
                lines.append(f"[{comp}]")
            flag = " ⚠fragile" if id(r) in anomalies else ""
            lines.append(
                f"  {r.subject}: {r.decision}  ({r.rule}){flag} — {r.rationale}"
            )
        return "\n".join(lines)
