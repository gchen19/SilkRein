"""SR-1788: direct tests for generate_part helpers that no test named before the split.

Each test imports from the OWNING sibling (not the ``generate_part`` façade), so a
monkeypatch here lands on the binding the code actually calls. Values are
hand-checkable: pricing arithmetic, regex normalizations, one-line parses, and
the warning each best-effort path leaves behind.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.parts.extraction import bench_cost, pin_limits_run
from silkrein.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL

from kicad_mcp.extraction import generate_part_build as gp_build
from kicad_mcp.extraction import generate_part_sources as gp_sources
from kicad_mcp.extraction.generate_part_result import (
    GeneratePartResult,
    _estimate_cost_usd,
    _slugify_part_number,
)
from kicad_mcp.footprints.backends import FootprintArtifact


@pytest.mark.parametrize("raw, slug", [
    ("STM32F407VET6", "STM32F407VET6"),
    ("LM358 (SOIC)", "LM358_SOIC"),
    ("  TPS-5430/DDA  ", "TPS-5430_DDA"),
    ("///", "part"),
])
def test_slugify_part_number(raw, slug):
    assert _slugify_part_number(raw) == slug


def test_estimate_cost_usd_is_list_price_per_million_tokens():
    # 1 M of each at the default model's $4 / $20 / $0.20 / $5 per MTok.
    million = dict.fromkeys(("input_tokens", "output_tokens", "cache_read_tokens",
                             "cache_creation_tokens"), 1_000_000)
    assert _estimate_cost_usd(**million, model="claude-opus-5-5") == pytest.approx(29.2)
    assert _estimate_cost_usd(**million, model="claude-opus-5-6") == pytest.approx(29.2)
    assert _estimate_cost_usd(input_tokens=0, output_tokens=2_000, cache_read_tokens=0,
                              cache_creation_tokens=0,
                              model="claude-opus-5-5") == pytest.approx(0.04)


def test_every_cost_estimate_uses_one_price_table():
    """generate_part kept the prices of an older model and told 3.75 times the cost."""
    prices = bench_cost.PRICES_USD_PER_MTOK
    assert DEFAULT_EXTRACTION_MODEL in prices
    tokens = {"input_tokens": 50_000, "output_tokens": 32_000}
    none = {"cache_read_tokens": 0, "cache_creation_tokens": 0}
    dollars_in, dollars_out, *_ = prices[DEFAULT_EXTRACTION_MODEL]
    assert _estimate_cost_usd(**tokens, **none) == pytest.approx(
        0.05 * dollars_in + 0.032 * dollars_out)
    assert not hasattr(pin_limits_run, "PRICES")
    for model in prices:
        assert pin_limits_run.measured_usd(tokens, model) == pytest.approx(
            _estimate_cost_usd(**tokens, **none, model=model), abs=1e-4)
    # a model without a price is never reported as free
    assert _estimate_cost_usd(**tokens, **none, model="claude-next") >= max(
        _estimate_cost_usd(**tokens, **none, model=m) for m in prices)


@pytest.mark.parametrize("raw, norm", [
    ("LM358-DR", "lm358dr"),
    ("  STM32 F4 ", "stm32f4"),
    ("", ""),
    (None, ""),
])
def test_ul_norm_token(raw, norm):
    assert gp_sources._ul_norm_token(raw) == norm


def test_extract_first_symbol_name(tmp_path: Path):
    sym = tmp_path / "x.kicad_sym"
    sym.write_text('(kicad_symbol_lib\n  (version 20241209)\n'
                   '  (symbol "LM358_SOIC"\n    (symbol "LM358_SOIC_0_1"\n')
    assert gp_build._extract_first_symbol_name(sym) == "LM358_SOIC"
    empty = tmp_path / "empty.kicad_sym"
    empty.write_text("(kicad_symbol_lib)\n")
    assert gp_build._extract_first_symbol_name(empty) == ""


def _result() -> GeneratePartResult:
    return GeneratePartResult(ok=True, part_number="LM358")


def test_upgrade_legacy_footprint_leaves_a_modern_footprint_alone(tmp_path, monkeypatch):
    mod = tmp_path / "a.kicad_mod"
    mod.write_text('(footprint "a"\n)\n')

    class _Tripwire:
        def __init__(self):
            msg = "a modern footprint must not reach kicad-cli"
            raise AssertionError(msg)

    import kicad_mcp.cli as cli_mod
    monkeypatch.setattr(cli_mod, "KiCadCli", _Tripwire)
    res = _result()
    gp_build._upgrade_legacy_footprint_format(tmp_path, mod, res)
    assert res.warnings == []


def test_upgrade_legacy_footprint_warns_when_the_upgrade_cannot_run(tmp_path, monkeypatch):
    mod = tmp_path / "a.kicad_mod"
    mod.write_text('(module "a"\n)\n')

    class _NoCli:
        def __init__(self):
            msg = "kicad-cli not found"
            raise RuntimeError(msg)

    import kicad_mcp.cli as cli_mod
    monkeypatch.setattr(cli_mod, "KiCadCli", _NoCli)
    res = _result()
    gp_build._upgrade_legacy_footprint_format(tmp_path, mod, res)
    assert len(res.warnings) == 1
    assert "legacy '(module …)'" in res.warnings[0]
    assert "kicad-cli not found" in res.warnings[0]


def test_validate_fetched_footprint_no_path_is_a_no_op():
    res = _result()
    gp_sources._validate_fetched_footprint(res, FootprintArtifact(ok=True, source="lcsc"))
    assert res.warnings == []


def test_validate_fetched_footprint_missing_file_warns(tmp_path: Path):
    res = _result()
    art = FootprintArtifact(ok=True, source="lcsc", kicad_mod_path=tmp_path / "nope.kicad_mod")
    gp_sources._validate_fetched_footprint(res, art)
    assert len(res.warnings) == 1
    assert "doesn't exist on disk" in res.warnings[0]


def test_validate_fetched_footprint_surfaces_each_issue(tmp_path: Path, monkeypatch):
    mod = tmp_path / "a.kicad_mod"
    mod.write_text('(footprint "a"\n)\n')

    class _Issue:
        def __init__(self, severity, kind, description):
            self.severity, self.kind, self.description = severity, kind, description

    class _Report:
        parse_error = None
        issues = (_Issue("error", "pad_overlap", "pads 1 and 2 overlap"),
                  _Issue("warning", "courtyard", "no courtyard"))

    import silkrein.parts.footprints as fp_mod
    monkeypatch.setattr(fp_mod, "validate_footprint", lambda p: _Report())
    res = _result()
    gp_sources._validate_fetched_footprint(
        res, FootprintArtifact(ok=True, source="digikey", kicad_mod_path=mod))
    assert res.warnings == [
        "validator-ERROR (pad_overlap): pads 1 and 2 overlap",
        "validator-warning (courtyard): no courtyard",
    ]
