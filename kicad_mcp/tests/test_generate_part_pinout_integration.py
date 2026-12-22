"""Tests for the BGA pinout-extractor second pass wired into generate_part.

Mocks the two LLM passes at their function boundaries
(``extract_footprint_dims`` and ``extract_pinout_table``) so the
orchestration logic exercises end-to-end without any real API calls.

Three things this file is verifying:
  1. **Trigger logic** — pinout pass fires for BGAs with sparse pins[],
     skips for non-BGAs or when pins[] is already complete.
  2. **Merge + cost rollup** — pinout pins land in the extraction, token
     counts sum across both passes, checkpoint reflects merged state.
  3. **Opt-out + failure handling** — allow_pinout_pass=False blocks the
     second pass cleanly; pinout pass failures emit warnings but don't
     fail the overall generate_part call.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from kicad_mcp.extraction import (
    BallGrid, BodyDimensions, ExtractionResult, FootprintExtraction, Pad,
    Pin, PinoutExtraction, PinoutExtractionResult, generate_part,
)
from kicad_mcp.extraction.generate_part import (
    _estimate_ball_count, _should_run_pinout_pass,
)

from ._no_network import lcsc_has_no_match


@pytest.fixture(autouse=True)
def _offline():
    with lcsc_has_no_match():
        yield


# --- _estimate_ball_count helper -----------------------------------------


def test_estimate_ball_count_simple_grid():
    bg = BallGrid(rows="A-H", cols="1-16", pitch_mm=0.8, ball_diameter_mm=0.4)
    assert _estimate_ball_count(bg) == 8 * 16


def test_estimate_ball_count_jedec_skips_letters():
    """A-P should be 14 rows because JEDEC skips I and O."""
    bg = BallGrid(rows="A-P", cols="1-16", pitch_mm=0.8, ball_diameter_mm=0.4)
    assert _estimate_ball_count(bg) == 14 * 16


def test_estimate_ball_count_subtracts_depopulated():
    bg = BallGrid(
        rows="A-H", cols="1-8", pitch_mm=0.8, ball_diameter_mm=0.4,
        depopulated_balls=["A1", "A8", "H1", "H8"],
    )
    assert _estimate_ball_count(bg) == 8 * 8 - 4


def test_estimate_ball_count_returns_none_on_malformed_range():
    bg = BallGrid(rows="WUT?", cols="1-8", pitch_mm=0.8, ball_diameter_mm=0.4)
    assert _estimate_ball_count(bg) is None


def test_estimate_ball_count_single_col_value():
    """A column spec like '16' (no range) should be treated as 16 cols."""
    bg = BallGrid(rows="A-H", cols="16", pitch_mm=0.8, ball_diameter_mm=0.4)
    assert _estimate_ball_count(bg) == 8 * 16


# --- _should_run_pinout_pass helper --------------------------------------


def _make_soic_extraction() -> FootprintExtraction:
    """8-pin SOIC with all pins already classified — no second pass."""
    return FootprintExtraction(
        part_number="LM358", package_family="SOIC-8", pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9, height=1.27),
        pitch_mm=1.27,
        pads=[
            Pad(number=str(i), position_mm=[
                    -2.7 if i < 5 else 2.7, 1.27 * (i - 2.5 if i < 5 else 6.5 - i)],
                size_mm=[1.5, 0.6], shape="roundrect") for i in range(1, 9)
        ],
        pins=[
            Pin(number=str(i), name=f"P{i}", function="unclassified")
            for i in range(1, 9)
        ],
    )


def _make_empty_bga_extraction(rows: str = "A-H", cols: str = "1-16") -> FootprintExtraction:
    """BGA with ball_grid but no pins[] — should trigger pinout pass."""
    return FootprintExtraction(
        part_number="XC7A35T", package_family="FBGA-128", pin_count=128,
        body_mm=BodyDimensions(width=8.0, length=8.0, height=1.0),
        ball_grid=BallGrid(
            rows=rows, cols=cols, pitch_mm=0.8, ball_diameter_mm=0.4,
        ),
        pins=[],
    )


def _make_full_bga_extraction(rows: str = "A-H", cols: str = "1-16") -> FootprintExtraction:
    """BGA with ball_grid AND a complete pins[] — should NOT trigger second pass."""
    ext = _make_empty_bga_extraction(rows=rows, cols=cols)
    # Synthesize a complete pin list matching the grid.
    from kicad_mcp.footprints.generators import parse_jedec_row_range
    n_rows = parse_jedec_row_range(rows)
    a, _, b = cols.partition("-")
    n_cols = int(b) - int(a) + 1
    ext.pins = []
    # JEDEC letters skip I/O/Q/S/X/Z.
    letters = "ABCDEFGHJKLMNPRTUVWY"
    for r in letters[:n_rows]:
        for c in range(1, n_cols + 1):
            ext.pins.append(Pin(number=f"{r}{c}", name="signal",
                                function="unclassified"))
    return ext


def test_should_run_for_empty_bga():
    assert _should_run_pinout_pass(_make_empty_bga_extraction()) is True


def test_should_skip_for_non_bga():
    assert _should_run_pinout_pass(_make_soic_extraction()) is False


def test_should_skip_for_complete_bga():
    """If geometry pass already returned all 128 pins, no second pass."""
    assert _should_run_pinout_pass(_make_full_bga_extraction()) is False


def test_should_run_for_partial_bga():
    """Geometry pass returned SOME pins but not the full count → still fire."""
    ext = _make_empty_bga_extraction()
    ext.pins = [Pin(number=f"A{i}", name="x", function="unclassified")
                for i in range(1, 11)]  # 10 of 128
    assert _should_run_pinout_pass(ext) is True


def test_should_run_when_ball_grid_unparseable_and_pins_empty():
    """Malformed ball_grid + empty pins → fire (defensive: spend $0.50)."""
    ext = _make_empty_bga_extraction(rows="GARBAGE")
    assert _should_run_pinout_pass(ext) is True


def test_pin_count_decides_when_ball_grid_is_unparseable():
    """Malformed ball_grid: ``pin_count`` still says that one pin of 128 is not
    a pinout (#576; this used to skip the second pass)."""
    ext = _make_empty_bga_extraction(rows="GARBAGE")
    ext.pins = [Pin(number="A1", name="x", function="unclassified")]
    assert _should_run_pinout_pass(ext) is True
    ext.pin_count = 1
    assert _should_run_pinout_pass(ext) is False


# --- generate_part orchestration tests -----------------------------------


def _patch_extract_footprint(extraction: FootprintExtraction, *,
                              input_tokens: int = 2000, output_tokens: int = 500,
                              cache_read: int = 1500, cache_creation: int = 0):
    # ``_extract_and_build`` resolves the extractor via a lazy
    # ``from . import extract_footprint_dims`` (avoids importing the
    # anthropic SDK at module load). The lookup goes through the package
    # __init__.py, so we patch at the package level — patching on
    # generate_part directly fails because the attribute doesn't exist
    # until the lazy import runs.
    return patch(
        "silkroute.parts.extraction.extract_footprint_dims",
        return_value=ExtractionResult(
            ok=True, pdf_path="fake.pdf", extraction=extraction,
            input_tokens=input_tokens, output_tokens=output_tokens,
            cache_read_tokens=cache_read,
            cache_creation_tokens=cache_creation,
            wall_seconds=5.0,
        ),
    )


def _patch_pinout(pinout: PinoutExtraction, *,
                  input_tokens: int = 1500, output_tokens: int = 800,
                  cache_read: int = 2200, cache_creation: int = 0,
                  sliced_pages=None):
    return patch(
        "kicad_mcp.extraction.pinout_extractor.extract_pinout_table",
        return_value=PinoutExtractionResult(
            ok=True, pdf_path="fake.pdf", extraction=pinout,
            input_tokens=input_tokens, output_tokens=output_tokens,
            cache_read_tokens=cache_read,
            cache_creation_tokens=cache_creation,
            wall_seconds=3.0, sliced_pages=sliced_pages,
        ),
    )


def _make_pdf(path: Path) -> Path:
    """A minimal local-PDF the corpus walker will pick up."""
    pytest.importorskip("pypdf")  # optional dep — skip pdf-backed test if absent
    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=400, height=400)
    with path.open("wb") as f:
        w.write(f)
    return path


def _make_corpus_with_pdf(corpus_root: Path, slug: str, part_number: str) -> Path:
    """Set up a minimal corpus tree with one part."""
    tier_dir = corpus_root / "tier_test"
    part_dir = tier_dir / slug
    part_dir.mkdir(parents=True)
    (part_dir / "meta.json").write_text(json.dumps({"part_number": part_number}))
    return _make_pdf(part_dir / "datasheet.pdf")


def test_bga_pinout_pass_fires_and_merges_pins(tmp_path: Path):
    """The full happy path: BGA + empty pins → pinout pass runs → pins[]
    in the final extraction reflects the pinout extractor's output."""
    corpus = tmp_path / "corpus"
    _make_corpus_with_pdf(corpus, "TEST_BGA", "TEST_BGA")

    bga_ext = _make_empty_bga_extraction()
    bga_ext.part_number = "TEST_BGA"
    pinout = PinoutExtraction(
        part_number="TEST_BGA", package_family="FBGA-128",
        pin_count=4,
        pins=[
            Pin(number="A1", name="VCC", function="power_in"),
            Pin(number="A2", name="GND", function="ground"),
            Pin(number="B1", name="RESET_n", function="reset"),
            Pin(number="B2", name="GPIO_0", function="digital_io"),
        ],
        source_pages=[45, 46, 47], overall_confidence="high",
    )

    with _patch_extract_footprint(bga_ext), \
         _patch_pinout(pinout, sliced_pages=[45, 46, 47]):
        result = generate_part(
            "TEST_BGA", out_dir=tmp_path / "out",
            corpus_root=corpus, save_checkpoint=False,
        )

    assert result.ok is True, result.error
    # Cost rolled up across BOTH passes.
    assert result.input_tokens == 2000 + 1500
    assert result.output_tokens == 500 + 800
    # Warning mentions the pinout pass landed.
    assert any("pinout pass: merged 4 pin" in w for w in result.warnings)


def test_non_bga_does_not_trigger_pinout_pass(tmp_path: Path):
    """SOIC extraction → pinout pass MUST NOT be called."""
    corpus = tmp_path / "corpus"
    _make_corpus_with_pdf(corpus, "LM358_X", "LM358_X")

    with _patch_extract_footprint(_make_soic_extraction()), \
         patch("kicad_mcp.extraction.pinout_extractor.extract_pinout_table") \
              as mock_pinout:
        result = generate_part(
            "LM358_X", out_dir=tmp_path / "out",
            corpus_root=corpus, save_checkpoint=False,
        )

    assert result.ok is True, result.error
    mock_pinout.assert_not_called()


def test_complete_bga_does_not_trigger_pinout_pass(tmp_path: Path):
    """BGA but geometry pass already filled pins[] → no second pass."""
    corpus = tmp_path / "corpus"
    _make_corpus_with_pdf(corpus, "FULL_BGA", "FULL_BGA")

    with _patch_extract_footprint(_make_full_bga_extraction()), \
         patch("kicad_mcp.extraction.pinout_extractor.extract_pinout_table") \
              as mock_pinout:
        result = generate_part(
            "FULL_BGA", out_dir=tmp_path / "out",
            corpus_root=corpus, save_checkpoint=False,
        )

    assert result.ok is True, result.error
    mock_pinout.assert_not_called()


def test_allow_pinout_pass_false_skips_second_pass(tmp_path: Path):
    """User opted out — even on a BGA, the pinout extractor is never called."""
    corpus = tmp_path / "corpus"
    _make_corpus_with_pdf(corpus, "OPTOUT_BGA", "OPTOUT_BGA")

    with _patch_extract_footprint(_make_empty_bga_extraction()), \
         patch("kicad_mcp.extraction.pinout_extractor.extract_pinout_table") \
              as mock_pinout:
        result = generate_part(
            "OPTOUT_BGA", out_dir=tmp_path / "out",
            corpus_root=corpus, save_checkpoint=False,
            allow_pinout_pass=False,
        )

    assert result.ok is True, result.error
    mock_pinout.assert_not_called()


def test_pinout_pass_failure_warns_but_does_not_fail_overall(tmp_path: Path):
    """The pinout extractor returns ok=False → emit warning, keep going with
    geometry-only pins[] (which is empty but the symbol builder will note
    the missing pins via its own warning path)."""
    corpus = tmp_path / "corpus"
    _make_corpus_with_pdf(corpus, "BGA_FAIL", "BGA_FAIL")

    failing_pinout = PinoutExtractionResult(
        ok=False, pdf_path="fake.pdf",
        error="parsed_output is None — model refused",
        input_tokens=1500, output_tokens=0,
        cache_read_tokens=2200, cache_creation_tokens=0,
        wall_seconds=2.0,
    )

    with _patch_extract_footprint(_make_empty_bga_extraction()), \
         patch("kicad_mcp.extraction.pinout_extractor.extract_pinout_table",
               return_value=failing_pinout):
        result = generate_part(
            "BGA_FAIL", out_dir=tmp_path / "out",
            corpus_root=corpus, save_checkpoint=False,
        )

    # Cost was still incurred — surface it.
    assert result.input_tokens == 2000 + 1500
    assert any("pinout pass failed" in w for w in result.warnings)


def test_checkpoint_persists_merged_pins(tmp_path: Path):
    """Saved checkpoint should carry the merged extraction so tier-1 hits
    next call skip BOTH passes — the whole point of caching."""
    corpus = tmp_path / "corpus"
    _make_corpus_with_pdf(corpus, "CKPT_BGA", "CKPT_BGA")

    bga_ext = _make_empty_bga_extraction()
    bga_ext.part_number = "CKPT_BGA"
    pinout = PinoutExtraction(
        part_number="CKPT_BGA", pin_count=2,
        pins=[
            Pin(number="A1", name="VCC", function="power_in"),
            Pin(number="A2", name="GND", function="ground"),
        ],
    )

    with _patch_extract_footprint(bga_ext), _patch_pinout(pinout):
        result = generate_part(
            "CKPT_BGA", out_dir=tmp_path / "out",
            corpus_root=corpus, save_checkpoint=True,
        )

    assert result.ok is True, result.error
    assert result.checkpoint_path is not None
    ckpt = json.loads(result.checkpoint_path.read_text())
    assert ckpt["extraction"]["part_number"] == "CKPT_BGA"
    # Merged pins from the pinout pass live in the saved checkpoint.
    saved_pins = ckpt["extraction"]["pins"]
    assert len(saved_pins) == 2
    assert saved_pins[0]["name"] == "VCC"
    # The pinout-pass result is also saved for cost-audit forensics.
    assert "pinout_pass" in ckpt
    assert ckpt["pinout_pass"]["ok"] is True


def test_checkpoint_replay_skips_pinout_pass(tmp_path: Path):
    """A second call after a successful first call should be a tier-1 hit
    and never invoke EITHER extractor."""
    corpus = tmp_path / "corpus"
    _make_corpus_with_pdf(corpus, "REPLAY_BGA", "REPLAY_BGA")

    bga_ext = _make_empty_bga_extraction()
    bga_ext.part_number = "REPLAY_BGA"
    pinout = PinoutExtraction(
        part_number="REPLAY_BGA", pin_count=1,
        pins=[Pin(number="A1", name="VCC", function="power_in")],
    )

    # First call: populates the checkpoint.
    with _patch_extract_footprint(bga_ext), _patch_pinout(pinout):
        result = generate_part(
            "REPLAY_BGA", out_dir=tmp_path / "out1",
            corpus_root=corpus, save_checkpoint=True,
        )
    assert result.ok is True, result.error
    assert result.source != "checkpoint"  # first call was an extraction

    # Second call: should be a tier-1 hit. Mocks asserted via call counts.
    with patch("silkroute.parts.extraction.extract_footprint_dims") as mock_fp, \
         patch("kicad_mcp.extraction.pinout_extractor.extract_pinout_table") \
              as mock_pn:
        result2 = generate_part(
            "REPLAY_BGA", out_dir=tmp_path / "out2",
            corpus_root=corpus, save_checkpoint=True,
        )
    assert result2.ok is True, result2.error
    assert result2.source == "checkpoint"
    mock_fp.assert_not_called()
    mock_pn.assert_not_called()
    # The checkpointed pin lands in the result.
    assert result2.pin_count == 1


def test_pinout_pass_uses_part_and_package_hints(tmp_path: Path):
    """The pinout extractor should be called with the part_number AND the
    extraction's package_family for variant disambiguation."""
    corpus = tmp_path / "corpus"
    _make_corpus_with_pdf(corpus, "HINTED_BGA", "HINTED_BGA")

    bga_ext = _make_empty_bga_extraction()
    bga_ext.part_number = "HINTED_BGA"
    bga_ext.package_family = "UFBGA64"  # specific variant
    pinout = PinoutExtraction(
        part_number="HINTED_BGA", pin_count=None, pins=[],
    )

    with _patch_extract_footprint(bga_ext), \
         patch("kicad_mcp.extraction.pinout_extractor.extract_pinout_table",
               return_value=PinoutExtractionResult(
                   ok=True, pdf_path="fake.pdf", extraction=pinout,
               )) as mock_pinout:
        generate_part(
            "HINTED_BGA", out_dir=tmp_path / "out",
            corpus_root=corpus, save_checkpoint=False,
        )

    kwargs = mock_pinout.call_args.kwargs
    assert kwargs["part_number_hint"] == "HINTED_BGA"
    assert kwargs["package_hint"] == "UFBGA64"
