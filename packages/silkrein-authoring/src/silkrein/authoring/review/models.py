"""Pydantic models for the Phase 4c-text-4 self-review sub-agent output.

Two layers:

* :class:`Mismatch` is the unit the rubric LLM emits — one row per claim
  the spec makes that the rendered output (or the structural cross-check)
  contradicts. Categorization is the rubric's job; the post-processor
  filters by category-specific threshold (Decision #3 Tier 2).

* :class:`ReviewResult` wraps the list with metadata: project path,
  model, token cost, rubric version. Lets the calling agent compare
  runs and budget cost.

Categories (Decision #3):

- ``connectivity_violation`` — spec.consumers / spec.driver disagrees with
  actual nodes. Always actionable; threshold 0.0.
- ``placement_critical`` — purpose claims geometry that the layout
  doesn't honor (e.g. "decoupling near U7" but cap is 30 mm away).
- ``placement_cosmetic`` — small geometric drift the human would barely
  notice. Higher threshold.
- ``purpose_drift`` — purpose text describes behavior the layout no
  longer matches.
- ``style_drift`` — vibes-level cosmetic concern, near-certainty only.
"""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


CategoryLiteral = Literal[
    "connectivity_violation",
    "placement_critical",
    "placement_cosmetic",
    "purpose_drift",
    "style_drift",
]
SeverityLiteral = Literal["error", "warning", "info"]


# Severity is *derived from* category — kept as a static map so the
# rubric prompt can stay focused on the category decision and not have
# to also reason about severity. Connectivity violations are always
# errors; placement_critical is the "this could matter for SI/EMC"
# tier; everything else is warning/info.
CATEGORY_TO_SEVERITY: dict[str, SeverityLiteral] = {
    "connectivity_violation": "error",
    "placement_critical": "warning",
    "placement_cosmetic": "info",
    "purpose_drift": "warning",
    "style_drift": "info",
}


class Mismatch(BaseModel):
    """One row of the self-review report.

    The rubric LLM produces these from the spec + rendered PNG. The
    deterministic structural check (consumers/driver) also produces them
    with confidence=1.0. Downstream code shouldn't care which path
    produced a given mismatch — they share the same shape.
    """
    category: CategoryLiteral = Field(
        description=(
            "Which rubric category this mismatch falls in. "
            "Determines the confidence threshold used by the post-processor."
        ),
    )
    severity: SeverityLiteral = Field(
        description=(
            "Derived from category via CATEGORY_TO_SEVERITY. The rubric "
            "may emit any value; the post-processor canonicalizes it."
        ),
    )
    confidence: float = Field(
        ge=0.0, le=1.0,
        description=(
            "Sub-agent's confidence the mismatch is real, on [0, 1]. "
            "1.0 for deterministic checks (structural consumers/driver). "
            "Filtered against per-category thresholds during post-process."
        ),
    )
    subject: str = Field(
        description="Ref ('U7') or net name ('VBUS') the mismatch refers to.",
    )
    claim: str = Field(
        description=(
            "What the spec / purpose / consumers list claims. Free-form "
            "but should be specific enough to act on."
        ),
    )
    observed: str = Field(
        description=(
            "What the rendered output / actual nodes show. Same level of "
            "specificity as ``claim``."
        ),
    )
    recommendation: Optional[str] = Field(
        default=None,
        description=(
            "What the calling agent should change. Optional — some "
            "mismatches are flags for the agent to think about, not "
            "always a direct edit."
        ),
    )


class ReviewMeta(BaseModel):
    """Bookkeeping for a single review pass — keeps the report
    reproducible without bloating each :class:`Mismatch` with the
    same project/model context."""
    project_path: str
    project_name: str
    model: str
    rubric_version: str
    strictness: str  # "low" | "medium" | "high"
    base_threshold: float
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    wall_seconds: float = 0.0
    png_present: bool = True
    # #174: which circuit was scored. ``nets_from`` is "drawing" or "kicad";
    # ``netlist_checked`` is False when there was no KiCad netlist to compare
    # with. ``None`` = not recorded (an older report, a synthetic spec).
    nets_from: str | None = None
    netlist_checked: bool | None = None
    netlist_note: str | None = None


class ReviewResult(BaseModel):
    """Top-level self-review output.

    ``mismatches`` is the post-filtered list (already passed the
    category-specific threshold). ``raw_count`` is how many the rubric
    emitted before filtering — useful for tuning thresholds in
    follow-up work.
    """
    ok: bool
    mismatches: list[Mismatch] = Field(default_factory=list)
    raw_count: int = 0
    error: Optional[str] = None
    meta: Optional[ReviewMeta] = None

    @property
    def errors(self) -> list[Mismatch]:
        return [m for m in self.mismatches if m.severity == "error"]

    @property
    def warnings(self) -> list[Mismatch]:
        return [m for m in self.mismatches if m.severity == "warning"]

    @property
    def infos(self) -> list[Mismatch]:
        return [m for m in self.mismatches if m.severity == "info"]

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class _LLMRubricOutput(BaseModel):
    """Schema the rubric LLM is asked to populate.

    Kept distinct from :class:`ReviewResult` because the LLM only
    produces mismatches; the meta + filtering happens in the
    post-processor. The rubric version may emit ``severity`` but the
    post-processor canonicalizes via :data:`CATEGORY_TO_SEVERITY`.
    """
    mismatches: list[Mismatch] = Field(default_factory=list)
