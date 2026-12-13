"""Phase 4c-text-4 — self-review sub-agent.

Public entry point is :func:`self_review`; the rest of the surface is
exposed for tests and the CLI.

Top-level imports stay cheap: the ``anthropic`` SDK is lazy-imported
inside :func:`reviewer._call_rubric_llm` so this package can be
imported without an API key and without the ``[extract]`` extra
installed (matches the 10b-extractor's pattern).
"""
from __future__ import annotations

from silkroute.authoring.review.cli_result import review_project
from silkroute.authoring.review.models import (
    CATEGORY_TO_SEVERITY,
    Mismatch,
    ReviewMeta,
    ReviewResult,
)
from silkroute.authoring.review.report import render_json, render_markdown
from silkroute.authoring.review.reviewer import (
    DEFAULT_EFFORT,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    RUBRIC_JSON_SCHEMA,
    ReviewInputs,
    build_batch_request,
    build_rubric_request,
    finalize_review,
    parse_rubric_message,
    prepare_review,
    self_review,
)
from silkroute.authoring.review.rubric import (
    CATEGORY_THRESHOLD_OFFSETS,
    DEFAULT_STRICTNESS,
    RUBRIC_VERSION,
    STRICTNESS_BASE_THRESHOLD,
    SYSTEM_PROMPT,
    build_user_prompt,
    compute_threshold,
    structural_consumers_check,
    summarize_spec_for_rubric,
)

__all__ = [
    "CATEGORY_THRESHOLD_OFFSETS",
    "CATEGORY_TO_SEVERITY",
    "DEFAULT_EFFORT",
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_MODEL",
    "DEFAULT_STRICTNESS",
    "RUBRIC_JSON_SCHEMA",
    "RUBRIC_VERSION",
    "STRICTNESS_BASE_THRESHOLD",
    "SYSTEM_PROMPT",
    "Mismatch",
    "ReviewInputs",
    "ReviewMeta",
    "ReviewResult",
    "build_batch_request",
    "build_rubric_request",
    "build_user_prompt",
    "compute_threshold",
    "finalize_review",
    "parse_rubric_message",
    "prepare_review",
    "render_json",
    "render_markdown",
    "review_project",
    "self_review",
    "structural_consumers_check",
    "summarize_spec_for_rubric",
]
