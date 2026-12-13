"""Phase 4c-text-4 live-API benchmark.

This module is **gated by ``ANTHROPIC_API_KEY``** — every test skips
when the env var is unset. CI runs with no key, so this file is
silently a no-op there. Local runs with a key burn real tokens.

The single benchmark exercise:

1. Build a project from ``solar_charger/extracted_with_purposes.json``
   (the annotated 115-part corpus 4c-annotate produced).
2. Render the schematic.
3. Call :func:`kicad_mcp.review.self_review` against the live API.
4. Write the markdown + JSON reports to
   ``kicad_mcp/tests/datasets/phase_4c_text_4/`` so future sessions
   can diff against this baseline.

The first version of the rubric is a baseline to iterate on. We don't
gate the slice on hit rate or false-positive count; this file is
infrastructure for tuning, not a pass/fail check.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
SOLAR_CORPUS = REPO_ROOT / "solar_charger" / "extracted_with_purposes.json"
DATASETS_DIR = Path(__file__).resolve().parent / "datasets" / "phase_4c_text_4"


def _require_live_api():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        pytest.skip("ANTHROPIC_API_KEY not set; skipping live-API benchmark")
    if not SOLAR_CORPUS.is_file():
        pytest.skip(f"corpus not committed: {SOLAR_CORPUS}")


@pytest.mark.skipif(
    not os.environ.get("ANTHROPIC_API_KEY"),
    reason="ANTHROPIC_API_KEY not set",
)
def test_solar_charger_review_baseline(tmp_path):
    """Build solar_charger from the annotated corpus, run self-review,
    write the baseline reports.

    Tokens are real. Cost: ~1 review call per project. The rubric is
    a v1 baseline; the report's content evolves with the prompt.
    """
    _require_live_api()

    from kicad_mcp.authoring import build_project
    from kicad_mcp.review import (
        render_json, render_markdown, self_review,
    )

    spec = json.loads(SOLAR_CORPUS.read_text())
    project_dir = tmp_path / "solar_charger"
    project_dir.mkdir()
    build_project(
        spec, project_dir, project_name="solar_charger",
        # Multi-sheet specs without subsystem hints partition fine; just
        # let the default path fall through.
        strict_footprints=False,
    )

    result = self_review(
        project_dir,
        strictness="medium",
    )

    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    (DATASETS_DIR / "review_sample.md").write_text(render_markdown(result))
    (DATASETS_DIR / "review_sample.json").write_text(render_json(result))

    # Soft assertions — the rubric is v1 baseline; we just want the
    # call to complete cleanly.
    assert result.ok, f"self_review failed: {result.error}"
    assert result.meta is not None
    assert result.meta.input_tokens > 0
    assert result.meta.output_tokens > 0
