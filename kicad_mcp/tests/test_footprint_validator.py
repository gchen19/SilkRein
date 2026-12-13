"""Tests for kicad_mcp.footprints.validate_footprint + tier 4/5 integration.

The validator runs on every LCSC / DigiKey fetch — third-party CAD bundles
vary in quality. These tests cover both the validator's own logic and its
integration with ``_try_lcsc`` / ``_try_digikey`` in generate_part.

Fixture footprints are minimal hand-authored ``.kicad_mod`` strings —
small enough to read at a glance, each one targeting a specific failure
mode (pad overlap, no pads, stacked-at-origin, missing copper layer, etc.).
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kicad_mcp.footprints import (
    FootprintArtifact, FootprintValidationReport, validate_footprint,
)


# --- fixture builders ------------------------------------------------------


def _clean_two_pad(path: Path, pitch_mm: float = 2.54) -> Path:
    """A minimal 2-pad through-hole footprint: no issues."""
    half = pitch_mm / 2
    path.write_text(
        f'''(footprint "TWO_PAD"
  (version 20241229)
  (generator test_validator)
  (layer "F.Cu")
  (pad "1" thru_hole circle (at -{half} 0) (size 1.6 1.6)
    (drill 0.8) (layers "*.Cu" "*.Mask"))
  (pad "2" thru_hole circle (at {half} 0) (size 1.6 1.6)
    (drill 0.8) (layers "*.Cu" "*.Mask"))
)
'''
    )
    return path


def _overlapping_pads(path: Path) -> Path:
    """Two pads at the same coords on different numbers — pad-overlap error."""
    path.write_text(
        '''(footprint "OVERLAP"
  (version 20241229)
  (generator test_validator)
  (layer "F.Cu")
  (pad "1" smd rect (at 0 0) (size 2 2) (layers "F.Cu" "F.Mask"))
  (pad "2" smd rect (at 0.5 0.5) (size 2 2) (layers "F.Cu" "F.Mask"))
)
'''
    )
    return path


def _no_pads(path: Path) -> Path:
    """Parseable footprint with zero pads — error."""
    path.write_text(
        '''(footprint "EMPTY"
  (version 20241229)
  (generator test_validator)
  (layer "F.Cu")
)
'''
    )
    return path


def _stacked_at_origin(path: Path) -> Path:
    """4 pads all at (0, 0) — extractor-crashed signature, warning."""
    path.write_text(
        '''(footprint "STACKED"
  (version 20241229)
  (generator test_validator)
  (layer "F.Cu")
  (pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu" "F.Mask"))
  (pad "2" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu" "F.Mask"))
  (pad "3" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu" "F.Mask"))
  (pad "4" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu" "F.Mask"))
)
'''
    )
    return path


def _blank_numbered_pads(path: Path) -> Path:
    """One real pad + one fiducial with blank number — warning."""
    path.write_text(
        '''(footprint "FIDUCIAL"
  (version 20241229)
  (generator test_validator)
  (layer "F.Cu")
  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Mask"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask"))
  (pad "" smd circle (at 0 -2) (size 1 1) (layers "F.Cu" "F.Mask"))
)
'''
    )
    return path


def _smd_no_copper(path: Path) -> Path:
    """SMD pad with no copper layer in the layers list — error.

    KiCad would silently exclude this pad from the netlist.
    """
    path.write_text(
        '''(footprint "NOCU"
  (version 20241229)
  (generator test_validator)
  (layer "F.Cu")
  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Mask" "F.Paste"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask"))
)
'''
    )
    return path


def _unparseable(path: Path) -> Path:
    """Not actually a .kicad_mod — parse_kicad_mod should raise."""
    path.write_text("this is not a kicad footprint S-expression")
    return path


# --- direct validator tests -----------------------------------------------


def test_validate_clean_footprint_ok(tmp_path: Path):
    rep = validate_footprint(_clean_two_pad(tmp_path / "clean.kicad_mod"))
    assert isinstance(rep, FootprintValidationReport)
    assert rep.ok is True
    assert rep.parse_error is None
    assert rep.pad_count == 2
    assert rep.issues == ()


def test_validate_pad_overlap_is_error(tmp_path: Path):
    rep = validate_footprint(_overlapping_pads(tmp_path / "overlap.kicad_mod"))
    assert rep.ok is False
    errors = rep.errors()
    assert len(errors) == 1
    assert errors[0].kind == "pad_overlap"
    # The overlap report references both pad numbers.
    assert errors[0].pad_a == "1"
    assert errors[0].pad_b == "2"


def test_validate_no_pads_is_error(tmp_path: Path):
    rep = validate_footprint(_no_pads(tmp_path / "empty.kicad_mod"))
    assert rep.ok is False
    assert rep.pad_count == 0
    kinds = {i.kind for i in rep.errors()}
    assert "no_pads" in kinds


def test_validate_stacked_at_origin_is_warning(tmp_path: Path):
    """Stacked pads imply broken extraction but the file is still parseable —
    warning, not error."""
    rep = validate_footprint(_stacked_at_origin(tmp_path / "stacked.kicad_mod"))
    # 4 pads at same coords also produces pad_overlap errors. Both should
    # appear: stacked-at-origin warning AND overlap errors. The report
    # surfaces both so the agent sees the root cause + the consequence.
    warning_kinds = {i.kind for i in rep.warnings()}
    error_kinds = {i.kind for i in rep.errors()}
    assert "stacked_at_origin" in warning_kinds
    assert "pad_overlap" in error_kinds


def test_validate_blank_pad_numbers_is_warning(tmp_path: Path):
    rep = validate_footprint(_blank_numbered_pads(tmp_path / "fid.kicad_mod"))
    warning_kinds = {i.kind for i in rep.warnings()}
    assert "blank_pad_numbers" in warning_kinds
    # The file IS usable — KiCad accepts blank-number fiducials. ok stays True.
    assert rep.ok is True
    assert rep.pad_count == 3


def test_validate_smd_no_copper_layer_is_error(tmp_path: Path):
    rep = validate_footprint(_smd_no_copper(tmp_path / "nocu.kicad_mod"))
    assert rep.ok is False
    error_kinds = {i.kind for i in rep.errors()}
    assert "smd_pad_no_copper_layer" in error_kinds


def test_validate_unparseable_returns_structured_error(tmp_path: Path):
    rep = validate_footprint(_unparseable(tmp_path / "junk.kicad_mod"))
    assert rep.ok is False
    assert rep.parse_error is not None
    assert rep.issues
    assert rep.issues[0].kind == "unparseable"


def test_validate_missing_file_returns_structured_error(tmp_path: Path):
    rep = validate_footprint(tmp_path / "does-not-exist.kicad_mod")
    assert rep.ok is False
    assert rep.parse_error is not None
    assert "No such file" in rep.parse_error or "does-not-exist" in rep.parse_error


def test_validate_expected_pad_count_mismatch_warns(tmp_path: Path):
    """When the caller passes expected_pad_count and it disagrees, warn."""
    rep = validate_footprint(
        _clean_two_pad(tmp_path / "two.kicad_mod"),
        expected_pad_count=8,
    )
    # Still OK (no errors), but a warning fires.
    assert rep.ok is True
    warning_kinds = {i.kind for i in rep.warnings()}
    assert "pad_count_mismatch" in warning_kinds


def test_validate_expected_pad_count_matches_is_silent(tmp_path: Path):
    rep = validate_footprint(
        _clean_two_pad(tmp_path / "two.kicad_mod"),
        expected_pad_count=2,
    )
    warning_kinds = {i.kind for i in rep.warnings()}
    assert "pad_count_mismatch" not in warning_kinds


def test_report_summary_lines_orders_errors_first(tmp_path: Path):
    """A footprint with both error and warning issues should list errors
    first in the summary — agents tend to look at the first few lines."""
    rep = validate_footprint(_stacked_at_origin(tmp_path / "x.kicad_mod"))
    lines = rep.summary_lines()
    assert any("[error]" in lines[0] for _ in [None])  # at least one error first
    # Error appears before warning in the ordered list.
    first_error_idx = next(i for i, line in enumerate(lines) if "[error]" in line)
    first_warning_idx = next(
        (i for i, line in enumerate(lines) if "[warning]" in line), None
    )
    if first_warning_idx is not None:
        assert first_error_idx < first_warning_idx


# --- integration: validator runs on LCSC fetches -------------------------


def test_lcsc_fetch_runs_validator_and_surfaces_errors(tmp_path: Path):
    """When the LCSC backend returns a broken .kicad_mod, generate_part
    should still succeed (we don't reject the part) but loudly warn."""
    from kicad_mcp.extraction import generate_part

    mod_path = _overlapping_pads(tmp_path / "broken.kicad_mod")
    sym_path = tmp_path / "sym.kicad_sym"
    sym_path.write_text("(kicad_symbol_lib (version 20251024))\n")

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=True, source="lcsc",
        kicad_mod_path=mod_path,
        symbol_path=sym_path,
        raw_metadata={"lcsc_id": "C123", "matched_name": "TEST"},
    )

    with patch("silkroute.parts.footprints.LCSCBackend", return_value=fake_lcsc):
        result = generate_part(
            "TEST_PART",
            out_dir=tmp_path / "out",
            corpus_root=tmp_path / "empty_corpus",
            allow_fetch=False,
        )

    assert result.ok is True  # broken footprint doesn't fail the call
    # But the validator's error landed in warnings.
    assert any("validator-ERROR" in w and "pad_overlap" in w for w in result.warnings)


def test_lcsc_fetch_with_clean_footprint_emits_no_validator_warnings(tmp_path: Path):
    from kicad_mcp.extraction import generate_part

    mod_path = _clean_two_pad(tmp_path / "clean.kicad_mod")
    sym_path = tmp_path / "sym.kicad_sym"
    sym_path.write_text("(kicad_symbol_lib (version 20251024))\n")

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=True, source="lcsc",
        kicad_mod_path=mod_path,
        symbol_path=sym_path,
        raw_metadata={"lcsc_id": "C456"},
    )

    with patch("silkroute.parts.footprints.LCSCBackend", return_value=fake_lcsc):
        result = generate_part(
            "CLEAN_PART",
            out_dir=tmp_path / "out",
            corpus_root=tmp_path / "empty_corpus",
            allow_fetch=False,
        )

    assert result.ok is True
    # No validator-* warnings means the clean fixture passed all checks.
    validator_warnings = [w for w in result.warnings if w.startswith("validator")]
    assert validator_warnings == []


def test_lcsc_fetch_skips_validation_when_no_kicad_mod(tmp_path: Path):
    """Symbol-only artifact (partial-success case) — validator should
    silently skip rather than choke on the missing path."""
    from kicad_mcp.extraction import generate_part

    sym_path = tmp_path / "sym-only.kicad_sym"
    sym_path.write_text("(kicad_symbol_lib (version 20251024))\n")

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=True, source="lcsc",
        kicad_mod_path=None,  # symbol only
        symbol_path=sym_path,
        raw_metadata={"lcsc_id": "C789"},
    )

    with patch("silkroute.parts.footprints.LCSCBackend", return_value=fake_lcsc):
        result = generate_part(
            "SYM_ONLY",
            out_dir=tmp_path / "out",
            corpus_root=tmp_path / "empty_corpus",
            allow_fetch=False,
        )

    assert result.ok is True
    # No validator-* warnings.
    assert not any(w.startswith("validator-") for w in result.warnings)


# --- integration: validator runs on DigiKey fetches ----------------------


def test_digikey_fetch_runs_validator_and_surfaces_errors(tmp_path: Path):
    """Same pattern as the LCSC test but for tier-5 DigiKey/UL bundles."""
    from kicad_mcp.extraction import generate_part

    mod_path = _smd_no_copper(tmp_path / "nocu.kicad_mod")
    sym_path = tmp_path / "sym.kicad_sym"
    sym_path.write_text("(kicad_symbol_lib (version 20251024))\n")

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=False, source="lcsc", reason="no LCSC match",
    )
    fake_dk = MagicMock()
    fake_dk.available.return_value = (True, "ok")
    fake_dk.fetch.return_value = FootprintArtifact(
        ok=True, source="digikey",
        kicad_mod_path=mod_path,
        symbol_path=sym_path,
        raw_metadata={"digikey_pn": "AD-1-ND", "matched_mpn": "AD9361",
                      "source": "search"},
    )

    with patch("silkroute.parts.footprints.LCSCBackend", return_value=fake_lcsc), \
         patch("silkroute.parts.footprints.DigiKeyBackend", return_value=fake_dk):
        result = generate_part(
            "AD9361",
            out_dir=tmp_path / "out",
            corpus_root=tmp_path / "empty_corpus",
            allow_fetch=False,
            allow_digikey_fallback=True,  # tier 5 off by default; this test exercises it
            allow_kicad_lib=False,        # isolate the DigiKey path from the stock-lib tier
        )

    assert result.ok is True
    assert result.source == "digikey"
    assert any(
        "validator-ERROR" in w and "smd_pad_no_copper_layer" in w
        for w in result.warnings
    )


def test_digikey_fetch_with_clean_footprint_emits_no_validator_warnings(tmp_path: Path):
    from kicad_mcp.extraction import generate_part

    mod_path = _clean_two_pad(tmp_path / "clean.kicad_mod")
    sym_path = tmp_path / "sym.kicad_sym"
    sym_path.write_text("(kicad_symbol_lib (version 20251024))\n")

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=False, source="lcsc", reason="no LCSC match",
    )
    fake_dk = MagicMock()
    fake_dk.available.return_value = (True, "ok")
    fake_dk.fetch.return_value = FootprintArtifact(
        ok=True, source="digikey",
        kicad_mod_path=mod_path,
        symbol_path=sym_path,
        raw_metadata={"digikey_pn": "X-ND"},
    )

    with patch("silkroute.parts.footprints.LCSCBackend", return_value=fake_lcsc), \
         patch("silkroute.parts.footprints.DigiKeyBackend", return_value=fake_dk):
        result = generate_part(
            "CLEAN",
            out_dir=tmp_path / "out",
            corpus_root=tmp_path / "empty_corpus",
            allow_fetch=False,
            allow_digikey_fallback=True,  # tier 5 off by default; this test exercises it
            allow_kicad_lib=False,        # isolate the DigiKey path from the stock-lib tier
        )

    assert result.ok is True
    validator_warnings = [w for w in result.warnings if w.startswith("validator")]
    assert validator_warnings == []
