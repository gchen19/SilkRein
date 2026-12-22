"""Phase 4c-text-4 self-review orchestration.

End-to-end shape, mirroring the 10b extractor:

    project_path
        ├── extract_spec / extract_multi_sheet_spec  (read schematic)
        ├── render_schematic                          (PNG must exist; render if missing)
        ├── infer_subsystems_from_nets                (low_confidence_refs)
        ├── structural_consumers_check                (deterministic mismatches)
        ├── rubric prompt + Claude API call           (fuzzy mismatches)
        ├── filter by per-category threshold
        └── ReviewResult

Lazy-imports ``anthropic`` so the package can be imported without the
``[extract]`` extra installed (matches the extractor's pattern).
"""
from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from silkrein.authoring.review.models import (
    CATEGORY_TO_SEVERITY,
    Mismatch,
    ReviewMeta,
    ReviewResult,
    _LLMRubricOutput,
)
from silkrein.authoring.review.rubric import (
    DEFAULT_STRICTNESS,
    RUBRIC_VERSION,
    STRICTNESS_BASE_THRESHOLD,
    SYSTEM_PROMPT,
    build_user_prompt,
    compute_threshold,
    structural_consumers_check,
    summarize_spec_for_rubric,
)


# SR-3179: Opus 5.5. Effort is set explicitly — its default is ``medium``.
DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "high"
# Non-streaming ceiling. Adaptive thinking (always on for Opus 5.5) spends
# from the same budget as the ≤ 30-row answer, so 8K risked a truncated reply.
DEFAULT_MAX_TOKENS = 16000

# The rubric schema as JSON Schema for the batch path, which has no ``parse``
# helper. Mirrors :class:`Mismatch`; range checks the structured-output
# grammar does not support (``confidence`` in [0, 1]) are enforced by the
# pydantic validation in :func:`parse_rubric_message`.
RUBRIC_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "mismatches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": list(CATEGORY_TO_SEVERITY)},
                    "severity": {"type": "string", "enum": ["error", "warning", "info"]},
                    "confidence": {"type": "number"},
                    "subject": {"type": "string"},
                    "claim": {"type": "string"},
                    "observed": {"type": "string"},
                    "recommendation": {"type": "string"},
                },
                "required": [
                    "category", "severity", "confidence", "subject",
                    "claim", "observed", "recommendation",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["mismatches"],
    "additionalProperties": False,
}


def _load_spec(project_path: Path) -> tuple[str, dict[str, Any]]:
    """Find the project's primary ``.kicad_sch`` and extract its spec.

    Picks the first ``<dir>/<name>.kicad_sch`` whose stem matches the
    directory name (the conventional 4b-3 layout). Falls back to any
    single ``.kicad_sch`` in the directory if nothing matches.

    Returns ``(project_name, spec_dict)``. Raises ``FileNotFoundError``
    when no schematic is found.
    """
    from silkrein.schematic.authoring.sch_extractor import (
        extract_multi_sheet_spec, extract_spec,
    )

    sch_candidates = sorted(project_path.glob("*.kicad_sch"))
    if not sch_candidates:
        raise FileNotFoundError(
            f"no .kicad_sch in {project_path}"
        )
    name_match = [
        s for s in sch_candidates if s.stem == project_path.name
    ]
    chosen = name_match[0] if name_match else sch_candidates[0]
    project_name = chosen.stem

    # Multi-sheet projects are detected by the presence of a (sheet ...)
    # block on the root; extract_multi_sheet_spec falls through to
    # extract_spec when there isn't one. Always prefer the multi-sheet
    # variant — it's a no-op for flat projects.
    spec = extract_multi_sheet_spec(chosen)
    return project_name, spec


def _ensure_png(project_path: Path, project_name: str) -> Optional[Path]:
    """Make sure ``<project>/<name>.png`` exists. Render it if missing.

    Returns the path on success; ``None`` if neither the PNG exists nor
    can be rendered. Render failures aren't fatal — the rubric runs
    text-only at reduced fidelity.
    """
    png_path = project_path / f"{project_name}.png"
    if png_path.is_file():
        return png_path

    sch_path = project_path / f"{project_name}.kicad_sch"
    if not sch_path.is_file():
        return None

    try:
        from silkrein.core.rendering import render_schematic
        result = render_schematic(sch_path, png_path)
    except Exception:
        return None
    if not result.get("ok"):
        return None
    return png_path if png_path.is_file() else None


def _build_image_block(png_path: Path) -> dict[str, Any]:
    """Inline the PNG as a base64 image content block. The Anthropic
    Files API would also work but base64 keeps the test path simple."""
    data = base64.standard_b64encode(png_path.read_bytes()).decode("ascii")
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": data,
        },
    }


def _normalize_mismatch(raw: Mismatch) -> Mismatch:
    """Canonicalize the ``severity`` from the category map.

    The rubric LLM may emit any severity; we trust the category and
    look up the canonical severity. Keeps the threshold logic simple
    (one source of truth) and protects against the rubric drifting on
    severity over time.
    """
    canonical = CATEGORY_TO_SEVERITY.get(raw.category, raw.severity)
    if canonical == raw.severity:
        return raw
    return raw.model_copy(update={"severity": canonical})


def _filter_by_threshold(
    mismatches: list[Mismatch], strictness: str,
) -> list[Mismatch]:
    """Drop mismatches whose confidence falls below the per-category
    threshold (Decision #3 Tier 2). Returns a stable-sorted copy."""
    out: list[Mismatch] = []
    for m in mismatches:
        thr = compute_threshold(strictness, m.category)
        if m.confidence + 1e-9 >= thr:
            out.append(m)
    out.sort(
        key=lambda m: (
            {"error": 0, "warning": 1, "info": 2}.get(m.severity, 3),
            -m.confidence,
            m.subject,
        )
    )
    return out


def _resolve_strictness(
    explicit: Optional[str], spec: dict[str, Any],
) -> str:
    """Resolve effective strictness with kwarg → spec-field → default
    precedence. Validates against the enum; falls back to default on
    unexpected values rather than raising (the field round-trips
    only via in-memory dicts today, so a corrupt value should
    degrade gracefully)."""
    candidate = explicit or spec.get("review_strictness") or DEFAULT_STRICTNESS
    if candidate not in STRICTNESS_BASE_THRESHOLD:
        return DEFAULT_STRICTNESS
    return candidate


@dataclass
class ReviewInputs:
    """Everything one rubric call needs, gathered before any model call.

    :func:`self_review` builds one and calls the model at once; the
    calibration runner (SR-3179) builds one per case and sends them all as one
    Message Batches request, then turns each result back into a
    :class:`ReviewResult` through :func:`finalize_review`.
    """

    project_path: Path
    project_name: str
    spec: dict[str, Any]
    strictness: str
    structural_rows: list[dict[str, Any]]
    low_confidence_refs: list[str]
    png_path: Path | None


def _infer_low_confidence_refs(spec: dict[str, Any]) -> list[str]:
    """Refs the subsystem-inference module is uncertain about. Advisory:
    any failure (missing extra, odd spec) yields an empty list."""
    try:
        from silkrein.authoring.authoring import (
            infer_subsystems_from_nets, parse_spec,
        )
        circuit = parse_spec(spec, strict=False)
        return list(infer_subsystems_from_nets(circuit).low_confidence_refs)
    except Exception:
        # The rubric simply doesn't get the attention-cue list.
        return []


def prepare_review(
    project_path: Path | str,
    *,
    strictness: str | None = None,
    render_png: bool = True,
) -> ReviewInputs:
    """Steps 1-2 of the loop plus the PNG: read the schematic, run the
    deterministic structural pre-check, collect the low-confidence refs and
    (when ``render_png``) make sure ``<name>.png`` exists.

    Raises ``FileNotFoundError`` when ``project_path`` is not a directory or
    holds no schematic.
    """
    project_path = Path(project_path)
    if not project_path.is_dir():
        msg = f"project_path is not a directory: {project_path}"
        raise FileNotFoundError(msg)
    project_name, spec = _load_spec(project_path)
    return ReviewInputs(
        project_path=project_path,
        project_name=project_name,
        spec=spec,
        strictness=_resolve_strictness(strictness, spec),
        structural_rows=structural_consumers_check(spec),
        low_confidence_refs=_infer_low_confidence_refs(spec),
        png_path=_ensure_png(project_path, project_name) if render_png else None,
    )


def build_rubric_request(
    inputs: ReviewInputs,
    *,
    model: str = DEFAULT_MODEL,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> dict[str, Any]:
    """The Messages API parameters for one rubric call, without the output
    schema (``messages.parse`` adds it as a pydantic model; the batch path adds
    it as :data:`RUBRIC_JSON_SCHEMA`).

    Opus-5.5-safe by construction (SR-3179): no ``temperature`` / ``top_p``, no
    ``budget_tokens``, thinking left adaptive (it cannot be disabled on Opus
    5.5), no forced ``tool_choice``, no assistant prefill, and ``effort`` set
    explicitly because Opus 5.5 defaults to ``medium``. The large invariant
    system prompt carries the cache breakpoint.
    """
    user_text = build_user_prompt(
        spec_summary=summarize_spec_for_rubric(inputs.spec),
        structural_findings=inputs.structural_rows,
        low_confidence_refs=inputs.low_confidence_refs,
        strictness=inputs.strictness,
        project_name=inputs.project_name,
    )
    content: list[dict[str, Any]] = []
    if inputs.png_path is not None and inputs.png_path.is_file():
        content.append(_build_image_block(inputs.png_path))
    content.append({"type": "text", "text": user_text})
    return {
        "model": model,
        "max_tokens": max_tokens,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": DEFAULT_EFFORT},
        "system": [
            {
                "type": "text",
                "text": SYSTEM_PROMPT,
                "cache_control": {"type": "ephemeral"},
            },
        ],
        "messages": [{"role": "user", "content": content}],
    }


def build_batch_request(
    inputs: ReviewInputs,
    *,
    custom_id: str,
    model: str = DEFAULT_MODEL,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> dict[str, Any]:
    """One Message Batches request (``{custom_id, params}``) for ``inputs``.

    The batch endpoint has no ``parse`` helper, so the schema goes in
    ``output_config.format`` as JSON Schema and :func:`parse_rubric_message`
    validates the reply against :class:`_LLMRubricOutput`.
    """
    params = build_rubric_request(inputs, model=model, max_tokens=max_tokens)
    params["output_config"] = {
        **params["output_config"],
        "format": {"type": "json_schema", "schema": RUBRIC_JSON_SCHEMA},
    }
    return {"custom_id": custom_id, "params": params}


def _usage_tuple(usage: Any) -> tuple[int, int, int, int]:
    def _get(name: str) -> int:
        return (getattr(usage, name, 0) or 0) if usage is not None else 0
    return (
        _get("input_tokens"), _get("output_tokens"),
        _get("cache_read_input_tokens"), _get("cache_creation_input_tokens"),
    )


def parse_rubric_message(
    message: Any,
) -> tuple[list[Mismatch], tuple[int, int, int, int]]:
    """Turn one ``Message`` from the batch path into ``(mismatches, usage)``.

    Raises ``RuntimeError`` on a refusal, a truncated reply, no text block or
    JSON that does not match the rubric schema.
    """
    stop = getattr(message, "stop_reason", None)
    if stop in ("refusal", "max_tokens"):
        msg = f"rubric reply stopped with stop_reason={stop}"
        raise RuntimeError(msg)
    text = next(
        (getattr(b, "text", "") for b in getattr(message, "content", None) or []
         if getattr(b, "type", None) == "text"),
        None,
    )
    if not text:
        msg = f"rubric reply has no text block (stop_reason={stop})"
        raise RuntimeError(msg)
    try:
        parsed = _LLMRubricOutput.model_validate_json(text)
    except Exception as e:
        msg = f"rubric reply does not match the schema: {type(e).__name__}: {e}"
        raise RuntimeError(msg) from e
    rows = [
        m.model_copy(update={"recommendation": None}) if m.recommendation == "" else m
        for m in parsed.mismatches
    ]
    return rows, _usage_tuple(getattr(message, "usage", None))


def finalize_review(
    inputs: ReviewInputs,
    llm_mismatches: list[Mismatch],
    usage: tuple[int, int, int, int] = (0, 0, 0, 0),
    *,
    model: str = DEFAULT_MODEL,
    rubric_version: str = RUBRIC_VERSION,
    max_mismatches: int = 30,
    wall_seconds: float = 0.0,
) -> ReviewResult:
    """Merge the structural rows with the rubric's, canonicalize severity,
    filter by the per-category threshold and wrap the result."""
    structural = [Mismatch(**row) for row in inputs.structural_rows]
    raw = structural + list(llm_mismatches)
    normalized = [_normalize_mismatch(m) for m in raw]
    filtered = _filter_by_threshold(normalized, inputs.strictness)[:max_mismatches]
    input_tokens, output_tokens, cache_read, cache_creation = usage
    return ReviewResult(
        ok=True,
        mismatches=filtered,
        raw_count=len(raw),
        meta=_meta(
            inputs, model=model, rubric_version=rubric_version,
            wall_seconds=wall_seconds, input_tokens=input_tokens,
            output_tokens=output_tokens, cache_read_tokens=cache_read,
            cache_creation_tokens=cache_creation,
        ),
    )


def _meta(
    inputs: ReviewInputs, *, model: str, rubric_version: str,
    wall_seconds: float, **tokens: int,
) -> ReviewMeta:
    return ReviewMeta(
        project_path=str(inputs.project_path),
        project_name=inputs.project_name,
        model=model,
        rubric_version=rubric_version,
        strictness=inputs.strictness,
        base_threshold=STRICTNESS_BASE_THRESHOLD[inputs.strictness],
        wall_seconds=round(wall_seconds, 2),
        png_present=inputs.png_path is not None and inputs.png_path.is_file(),
        **tokens,
    )


def self_review(
    project_path: Path | str,
    *,
    model: str = DEFAULT_MODEL,
    strictness: str | None = None,
    rubric_version: str = RUBRIC_VERSION,
    client: Any = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    max_mismatches: int = 30,
    skip_llm: bool = False,
) -> ReviewResult:
    """Run the self-review loop against a project on disk.

    Args:
        project_path: directory holding ``<name>.kicad_sch`` /
            ``<name>.kicad_pcb`` / ``<name>.png``.
        model: Claude model id to use. Defaults to :data:`DEFAULT_MODEL`.
        strictness: ``"low" | "medium" | "high"``. Falls back to
            the spec's ``review_strictness`` field, then ``"medium"``.
        rubric_version: stamped into ``ReviewMeta`` so historical
            reports stay interpretable when the prompt evolves.
        client: pre-configured ``anthropic.Anthropic`` instance. When
            ``None``, one is constructed lazily and pulls
            ``ANTHROPIC_API_KEY`` from the environment.
        max_tokens: API call's ``max_tokens``. Adaptive thinking counts
            against it, so it is sized for thinking plus ≤ 30 mismatches.
        max_mismatches: post-process truncation cap.
        skip_llm: when True, only the deterministic structural pre-
            check runs. Lets tests exercise the consumers/driver
            comparator without a mock client. The rubric LLM still
            handles fuzzy claims when this is False.

    Returns a :class:`ReviewResult`. ``ok=True`` even with mismatches
    — ``ok=False`` only when the loop itself failed (no schematic, no
    spec, API error). Empty mismatches with ``ok=True`` is the happy
    path.
    """
    started = time.monotonic()
    try:
        inputs = prepare_review(
            project_path, strictness=strictness, render_png=not skip_llm,
        )
    except FileNotFoundError as e:
        return ReviewResult(ok=False, error=str(e))

    llm_mismatches: list[Mismatch] = []
    usage = (0, 0, 0, 0)
    if not skip_llm:
        try:
            llm_mismatches, usage = _call_rubric_llm(
                client=client,
                params=build_rubric_request(
                    inputs, model=model, max_tokens=max_tokens,
                ),
            )
        except RuntimeError as e:
            # Anthropic SDK missing / bad API key / API error — surface
            # as a structured error rather than crashing the caller.
            return ReviewResult(
                ok=False,
                error=str(e),
                meta=_meta(
                    inputs, model=model, rubric_version=rubric_version,
                    wall_seconds=time.monotonic() - started,
                ),
            )

    return finalize_review(
        inputs, llm_mismatches, usage,
        model=model, rubric_version=rubric_version,
        max_mismatches=max_mismatches,
        wall_seconds=time.monotonic() - started,
    )


def _make_client() -> Any:
    """Lazily construct an ``anthropic.Anthropic`` client.

    Raises ``RuntimeError`` when the SDK is missing or no key is set.
    """
    try:
        import anthropic
    except ImportError as e:  # pragma: no cover — extras-not-installed
        raise RuntimeError(
            "anthropic SDK not installed. Install the [extract] extra: "
            "`pip install -e './kicad_mcp[extract]'`."
        ) from e
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError(
            "ANTHROPIC_API_KEY not set. Either export it or pass a "
            "pre-configured client."
        )
    return anthropic.Anthropic()


def _call_rubric_llm(
    *,
    client: Any,
    params: dict[str, Any],
) -> tuple[list[Mismatch], tuple[int, int, int, int]]:
    """Invoke the Claude rubric and return ``(mismatches, usage_tuple)``.

    Raises ``RuntimeError`` on any client-side failure (missing SDK,
    no API key, API error). The orchestration layer catches that and
    surfaces a structured error.
    """
    if client is None:
        client = _make_client()

    try:
        response = client.messages.parse(**params, output_format=_LLMRubricOutput)
    except Exception as e:
        raise RuntimeError(f"rubric API call failed: {type(e).__name__}: {e}") from e

    parsed: _LLMRubricOutput | None = getattr(response, "parsed_output", None)
    if parsed is None:
        raise RuntimeError(
            "rubric returned non-schema output (parsed_output is None); "
            "check response.stop_reason"
        )
    return parsed.mismatches, _usage_tuple(getattr(response, "usage", None))


__all__ = [
    "DEFAULT_EFFORT", "DEFAULT_MAX_TOKENS", "DEFAULT_MODEL",
    "RUBRIC_JSON_SCHEMA", "ReviewInputs",
    "build_batch_request", "build_rubric_request", "finalize_review",
    "parse_rubric_message", "prepare_review", "self_review",
]
