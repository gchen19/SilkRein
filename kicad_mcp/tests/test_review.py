"""Phase 4c-text-4 self-review tests.

Tests the closed-loop reviewer **without hitting the real Claude API** —
a fake client returns deterministic mismatch lists keyed on what the
prompt asks. Mirrors the 10b-extractor test pattern (FakeAnthropic +
FakeMessages.parse).

Two parallel paths exercised:

1. **Deterministic structural pre-check** (no API): runs even when
   ``skip_llm=True``. Catches consumer/driver mismatches.

2. **Fuzzy rubric pass** (mocked API): the FakeAnthropic returns a
   pre-baked list of :class:`Mismatch` rows; we assert the
   post-processor categorizes / filters / thresholds correctly.

A real-API benchmark lives behind an env-var gate in
``test_review_corpus.py`` — that's where token-cost numbers come from
once a live key is set.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from kicad_mcp.review import (
    DEFAULT_STRICTNESS, Mismatch, ReviewResult,
    compute_threshold, render_json, render_markdown,
    self_review, structural_consumers_check,
)
from kicad_mcp.review.models import _LLMRubricOutput


# --- fake Anthropic client --------------------------------------------------


@dataclass
class FakeUsage:
    """Duck-typed stand-in for ``anthropic.types.Usage`` — only the fields
    the reviewer reads."""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: Optional[int] = None
    cache_creation_input_tokens: Optional[int] = None


@dataclass
class FakeParsedResponse:
    """Duck-typed stand-in for ``anthropic.ParsedMessage``."""
    parsed_output: Optional[_LLMRubricOutput]
    usage: FakeUsage


# A resolver maps the user-prompt text to a list of Mismatch rows the
# rubric LLM should pretend to return. Keeps each test self-contained.
Resolver = Callable[[str], list[Mismatch]]


class FakeMessages:
    def __init__(self, resolver: Resolver, capture: Optional[list] = None):
        self._resolver = resolver
        self._capture = capture
        self._calls = 0

    def parse(
        self, *, model: str, max_tokens: int, system: Any, messages: list,
        **kwargs,
    ) -> FakeParsedResponse:
        content = messages[0]["content"]
        prompt_text = next(
            b["text"] for b in content if b["type"] == "text"
        )
        if self._capture is not None:
            self._capture.append(prompt_text)
        rows = self._resolver(prompt_text)
        self._calls += 1
        return FakeParsedResponse(
            parsed_output=_LLMRubricOutput(mismatches=rows),
            usage=FakeUsage(
                input_tokens=1500, output_tokens=400,
                cache_read_input_tokens=0,
                cache_creation_input_tokens=1100,
            ),
        )


class FakeAnthropic:
    def __init__(self, resolver: Resolver, capture: Optional[list] = None):
        self.messages = FakeMessages(resolver, capture=capture)


def fixed(rows: list[Mismatch]) -> Resolver:
    """Resolver that always returns the given rows — most tests use this."""
    def resolve(_prompt: str) -> list[Mismatch]:
        return rows
    return resolve


# --- helpers to materialize a project on disk ------------------------------


def _make_project(
    tmp_path: Path,
    *,
    name: str = "demo",
    purpose: Optional[str] = None,
    review_strictness: Optional[str] = None,
) -> tuple[Path, dict]:
    """Build + write a minimal project so the reviewer can read it.

    Returns ``(project_dir, spec_dict)``. The spec is intentionally
    skinny so test failures are easy to attribute. Note: ``parse_spec``
    enforces consumer/driver-must-be-in-nodes upstream, so introducing a
    structural mismatch requires patching ``_load_spec`` rather than
    smuggling a bad spec through ``build_project``.
    """
    from kicad_mcp.authoring import build_project

    spec: dict = {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "QFN-32"},
            {"ref": "R2", "value": "10k", "footprint": "0603"},
            {"ref": "C1", "value": "100n", "footprint": "0603"},
        ],
        "nets": [
            {"name": "SDA", "nodes": [["R2", "1"], ["U1", "5"]]},
        ],
    }
    if purpose is not None:
        spec["parts"][2]["purpose"] = purpose  # C1 carries the purpose
    if review_strictness is not None:
        spec["review_strictness"] = review_strictness

    project_dir = tmp_path / name
    project_dir.mkdir()
    build_project(spec, project_dir, project_name=name)
    return project_dir, spec


def _patch_load_spec(monkeypatch, spec_dict: dict, project_name: str = "demo"):
    """Override the reviewer's ``_load_spec`` so tests can feed a synthetic
    spec dict that wouldn't survive ``parse_spec`` (e.g. a consumers/driver
    mismatch). The on-disk project still needs to exist so PNG / extract
    paths don't trip — but its contents are bypassed."""
    from kicad_mcp.review import reviewer as _reviewer

    def fake_load(_path: Path):
        return project_name, spec_dict

    monkeypatch.setattr(_reviewer, "_load_spec", fake_load)


# --- structural pre-check (no LLM) ------------------------------------------


def test_structural_consumers_mismatch_detected():
    """Spec.consumers references R1/1 but the net only has R2/1.

    Skip the LLM entirely (``skip_llm=True``); the deterministic
    structural pre-check should still produce a
    ``connectivity_violation`` Mismatch with confidence=1.0.
    """
    spec = {
        "nets": [{
            "name": "SDA",
            "nodes": [["R2", "1"]],
            "consumers": ["R1/1"],
        }],
    }
    rows = structural_consumers_check(spec)
    cats = [r["category"] for r in rows]
    assert "connectivity_violation" in cats
    assert all(r["confidence"] == 1.0 for r in rows)
    # The "documented endpoint not in net's nodes" row should mention R1/1
    assert any("R1/1" in r["observed"] for r in rows)


def test_structural_check_clean_when_consumers_match():
    spec = {
        "nets": [{
            "name": "SDA",
            "nodes": [["R1", "1"], ["U1", "5"]],
            "driver": "U1/5",
            "consumers": ["R1/1"],
        }],
    }
    rows = structural_consumers_check(spec)
    assert rows == []


def test_structural_check_skips_undocumented_nets():
    """Nets with no driver and no consumers shouldn't generate noise — only
    nets the agent has documented should be cross-checked."""
    spec = {
        "nets": [{
            "name": "SDA",
            "nodes": [["R1", "1"], ["U1", "5"]],
        }],
    }
    rows = structural_consumers_check(spec)
    assert rows == []


# --- threshold filtering ---------------------------------------------------


def test_compute_threshold_connectivity_always_acts():
    for sev in ("low", "medium", "high"):
        assert compute_threshold(sev, "connectivity_violation") == 0.0


def test_compute_threshold_strictness_axis():
    """At ``high`` strictness the floor drops; at ``low`` it rises.
    Confirms Decision #3 Tier 1 is wired correctly."""
    assert (
        compute_threshold("high", "placement_critical")
        < compute_threshold("medium", "placement_critical")
        < compute_threshold("low", "placement_critical")
    )


# --- self_review end-to-end (with mocked LLM) ------------------------------


def test_self_review_consumers_mismatch_surfaces(tmp_path, monkeypatch):
    """End-to-end: consumers list contains R1/1 but net only has R2/1.

    ``parse_spec`` would normally reject this, so we patch ``_load_spec``
    to feed the reviewer a synthetic spec — simulates a project whose
    schematic has drifted (consumers prop says one thing, the actual
    wires another).

    The deterministic structural pre-check should produce a
    ``connectivity_violation`` Mismatch with confidence=1.0.
    """
    project_dir, _spec = _make_project(tmp_path)
    bad_spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603"},
            {"ref": "R2", "value": "5k", "footprint": "0603"},
        ],
        "nets": [{
            "name": "SDA",
            "nodes": [["R2", "1"]],
            "consumers": ["R1/1"],
        }],
    }
    _patch_load_spec(monkeypatch, bad_spec, project_name="demo")

    client = FakeAnthropic(fixed([]))
    result = self_review(project_dir, client=client)
    assert result.ok
    conn = [m for m in result.mismatches if m.category == "connectivity_violation"]
    assert conn, "structural pre-check should surface a connectivity_violation"
    assert all(m.confidence == 1.0 for m in conn)


def test_purpose_layout_drift_filters_at_medium_strictness(tmp_path):
    """Mock the LLM to return a placement_critical with confidence 0.65.

    At medium strictness (base 0.70, offset -0.10 → final 0.60) it
    survives. At low strictness (base 0.85, offset -0.10 → final
    0.75) it gets filtered.
    """
    project_dir, _ = _make_project(
        tmp_path, purpose="decoupling near U1, short trace",
    )
    rubric_row = Mismatch(
        category="placement_critical", severity="warning",
        confidence=0.65, subject="C1",
        claim="purpose says decoupling near U1",
        observed="C1 is 30 mm away from U1 in the rendered PNG",
        recommendation="move C1 within 5 mm of U1",
    )

    medium = self_review(
        project_dir, strictness="medium",
        client=FakeAnthropic(fixed([rubric_row])),
    )
    assert any(m.category == "placement_critical" for m in medium.mismatches)

    low = self_review(
        project_dir, strictness="low",
        client=FakeAnthropic(fixed([rubric_row])),
    )
    assert not any(m.category == "placement_critical" for m in low.mismatches)


def test_low_strictness_filters_minor_mismatches(tmp_path):
    """A placement_cosmetic at confidence 0.85 survives at high (0.55+0.20=0.75)
    but is filtered at low (0.85+0.20=1.05 clamps to 1.0)."""
    project_dir, _ = _make_project(tmp_path)
    cosmetic = Mismatch(
        category="placement_cosmetic", severity="info",
        confidence=0.85, subject="C1",
        claim="C1 label centered", observed="label is 1mm off-center",
    )
    high = self_review(
        project_dir, strictness="high",
        client=FakeAnthropic(fixed([cosmetic])),
    )
    assert any(m.category == "placement_cosmetic" for m in high.mismatches)

    low = self_review(
        project_dir, strictness="low",
        client=FakeAnthropic(fixed([cosmetic])),
    )
    assert not any(m.category == "placement_cosmetic" for m in low.mismatches)


def test_low_confidence_refs_appear_in_rubric_prompt(tmp_path):
    """The rubric prompt should call out subsystem-inference's
    low_confidence_refs so the LLM pays them extra attention.

    We capture the prompt the FakeAnthropic sees and check the
    LOW_CONFIDENCE_REFS section is populated when the inference
    module flags refs."""
    project_dir, _ = _make_project(tmp_path)
    captured: list[str] = []
    client = FakeAnthropic(fixed([]), capture=captured)
    self_review(project_dir, client=client)
    assert captured, "rubric LLM was not called"
    # The prompt either lists refs or an empty list — the section
    # header must always be present so the rubric system prompt
    # stays in sync.
    assert "LOW_CONFIDENCE_REFS" in captured[0]


def test_review_round_trips_to_json_and_markdown(tmp_path):
    """Render a result to both JSON and Markdown; the JSON should
    deserialize back to a ReviewResult and the Markdown should contain
    the per-severity sections we expect."""
    project_dir, _ = _make_project(tmp_path)
    rows = [
        Mismatch(category="connectivity_violation", severity="error",
                 confidence=1.0, subject="VBUS",
                 claim="driver=U1/5", observed="endpoint U1/5 not in net's nodes"),
        Mismatch(category="placement_critical", severity="warning",
                 confidence=0.80, subject="C1",
                 claim="decoupling near U1", observed="C1 30 mm away"),
        Mismatch(category="placement_cosmetic", severity="info",
                 confidence=0.99, subject="R2",
                 claim="ref label clear", observed="label overlaps body"),
    ]
    result = self_review(
        project_dir, strictness="high",
        client=FakeAnthropic(fixed(rows)),
    )
    md = render_markdown(result)
    assert "Errors" in md
    assert "Warnings" in md
    assert "## Counts" in md

    js = render_json(result)
    doc = json.loads(js)
    assert doc["ok"] is True
    assert isinstance(doc["mismatches"], list)
    assert any(m["category"] == "connectivity_violation" for m in doc["mismatches"])
    # Round-trip back through pydantic to confirm shape.
    rt = ReviewResult.model_validate(doc)
    assert rt.ok == result.ok
    assert len(rt.mismatches) == len(result.mismatches)


def test_anthropic_extra_not_installed_raises_clearly(tmp_path, monkeypatch):
    """When the user runs self_review with no client and the anthropic SDK
    can't be imported, the result.error should mention installing the
    extra rather than blowing up with an opaque ImportError."""
    project_dir, _ = _make_project(tmp_path)

    import builtins
    real_import = builtins.__import__

    def bad_import(name, *args, **kwargs):
        if name == "anthropic":
            raise ImportError("simulated missing anthropic")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", bad_import)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    result = self_review(project_dir)  # no client passed → must lazy-import
    assert not result.ok
    assert "anthropic" in (result.error or "").lower()
    assert "extract" in (result.error or "")


def test_skip_llm_runs_only_structural_pass(tmp_path, monkeypatch):
    """``skip_llm=True`` should produce a result without ever instantiating
    the Anthropic client. Tests the deterministic-only path used by CI
    and pre-flight checks."""
    project_dir, _ = _make_project(tmp_path)
    bad_spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603"},
            {"ref": "R2", "value": "5k", "footprint": "0603"},
        ],
        "nets": [{
            "name": "SDA",
            "nodes": [["R2", "1"]],
            "consumers": ["R1/1"],
        }],
    }
    _patch_load_spec(monkeypatch, bad_spec, project_name="demo")

    result = self_review(project_dir, skip_llm=True)
    assert result.ok
    assert any(
        m.category == "connectivity_violation"
        for m in result.mismatches
    )
    # No LLM tokens since the API was never called.
    assert result.meta is not None
    assert result.meta.input_tokens == 0
    assert result.meta.output_tokens == 0


def test_review_strictness_round_trips_through_parse_spec():
    """Spec-level ``review_strictness`` validates + reaches CircuitSpec."""
    from kicad_mcp.authoring import parse_spec

    circuit = parse_spec({
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"}],
        "nets": [],
        "review_strictness": "high",
    })
    assert circuit.review_strictness == "high"


def test_review_strictness_invalid_raises():
    from kicad_mcp.authoring import parse_spec

    with pytest.raises(ValueError, match="REVIEW_STRICTNESS_ENUM"):
        parse_spec({
            "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"}],
            "nets": [],
            "review_strictness": "bogus",
        })


def test_review_project_returncode(tmp_path, monkeypatch):
    """review_project (was KiCadCli.review, SR-3087) returns rc=2 on errors."""
    from kicad_mcp.review import review_project

    project_dir, _ = _make_project(tmp_path)
    bad_spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603"},
            {"ref": "R2", "value": "5k", "footprint": "0603"},
        ],
        "nets": [{
            "name": "SDA",
            "nodes": [["R2", "1"]],
            "consumers": ["R1/1"],
        }],
    }
    _patch_load_spec(monkeypatch, bad_spec, project_name="demo")

    res = review_project(
        project_dir, skip_llm=True,
        out_json=tmp_path / "review.json",
    )
    assert res.returncode == 2  # errors present
    assert res.report["ok"] is True
    assert (tmp_path / "review.json").is_file()
