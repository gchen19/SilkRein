"""Issue SR-256 — the datasheet-extraction model is a single, current source.

All extraction passes must default to ``claude-opus-5-5`` (SR-3176) at an
explicit effort and route through one shared constant so a future bump is one
line. No network calls here — we only inspect module-level constants.
"""
from __future__ import annotations

import importlib

import pytest


def test_default_extraction_model_is_opus_5_5(monkeypatch):
    # Ensure no ambient override leaks in from the environment.
    monkeypatch.delenv("KICAD_MCP_EXTRACTION_MODEL", raising=False)
    mod = importlib.reload(
        importlib.import_module("kicad_mcp.extraction.model_config")
    )
    assert mod.DEFAULT_EXTRACTION_MODEL == "claude-opus-5-5"


def test_default_effort_is_high_and_env_overridable(monkeypatch):
    """Opus 5.5 defaults to ``medium``; the passes send ``high`` explicitly."""
    monkeypatch.delenv("KICAD_MCP_EXTRACTION_EFFORT", raising=False)
    mod = importlib.reload(
        importlib.import_module("kicad_mcp.extraction.model_config")
    )
    assert mod.DEFAULT_EXTRACTION_EFFORT == "high"
    monkeypatch.setenv("KICAD_MCP_EXTRACTION_EFFORT", "xhigh")
    try:
        assert importlib.reload(mod).DEFAULT_EXTRACTION_EFFORT == "xhigh"
    finally:
        monkeypatch.delenv("KICAD_MCP_EXTRACTION_EFFORT", raising=False)
        importlib.reload(mod)


def test_env_override_is_honored(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_EXTRACTION_MODEL", "claude-test-override")
    mod = importlib.reload(
        importlib.import_module("kicad_mcp.extraction.model_config")
    )
    try:
        assert mod.DEFAULT_EXTRACTION_MODEL == "claude-test-override"
    finally:
        # Restore the module to its unpatched default so other tests / imports
        # in the same session see the real constant.
        monkeypatch.delenv("KICAD_MCP_EXTRACTION_MODEL", raising=False)
        importlib.reload(mod)


@pytest.mark.parametrize(
    "module_name",
    [
        "kicad_mcp.extraction.extractor",
        "kicad_mcp.extraction.pinout_extractor",
        "kicad_mcp.extraction.circuit_extractor",
        "kicad_mcp.extraction.pin_limit_extractor",
        "silkroute.parts.extraction.electrical_characteristics_extractor",
    ],
)
def test_all_extractors_share_the_constant(module_name):
    from kicad_mcp.extraction.model_config import DEFAULT_EXTRACTION_MODEL

    mod = importlib.import_module(module_name)
    # Every pass exposes DEFAULT_MODEL and it must resolve to the shared source
    # rather than a hand-copied string — so a bump in one place propagates.
    assert mod.DEFAULT_MODEL == DEFAULT_EXTRACTION_MODEL
    assert mod.DEFAULT_MODEL == "claude-opus-5-5"


def test_no_stale_opus_4_7_string_in_extraction_sources():
    """Guard against a stale ``claude-opus-4-7`` creeping back into the pass
    modules (docstrings included)."""
    from tests.util.product_tree import product_files

    offenders = []
    # moved code too (SR-3087)
    for py in product_files("extraction", recursive=False).values():
        text = py.read_text(encoding="utf-8")
        if "opus-4-7" in text:
            offenders.append(py.name)
    assert not offenders, f"stale opus-4-7 reference in: {offenders}"


def test_no_pass_sends_a_literal_effort_or_a_rejected_parameter():
    """SR-3176: every pass takes its effort from the shared constant and sends
    nothing Opus 5.5 rejects with a 400."""
    from tests.util.product_tree import product_files

    offenders, passes = [], []
    for py in product_files("extraction", recursive=False).values():
        text = py.read_text(encoding="utf-8")
        if "messages.parse" not in text and " ask(" not in text:
            continue
        passes.append(py.name)
        offenders.extend(
            f"{py.name}: {bad}"
            for bad in ('{"effort": "', "temperature=", "budget_tokens",
                        '"disabled"', "tool_choice=")
            if bad in text)
    assert not offenders, offenders
    # model_reply and the seven passes: a renamed helper must not empty this check
    assert len(passes) >= 8, passes
