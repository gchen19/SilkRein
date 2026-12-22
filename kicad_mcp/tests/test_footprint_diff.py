"""Tests for kicad_mcp.footprints.diff — the datasheet-fidelity comparator
(issue SR-86 session 1) and its wiring into generate_part.

Fixture pairs live in ``tests/datasets/fidelity_diff/``: one correct
vendor-style reference per package family (SOIC-8, QFN-16 with EP, 0603)
plus one deliberately-corrupted variant per known VLM extraction failure
mode. Every failure mode must be (a) caught and (b) attributed to the right
dimension — an unexplained "mismatch" is not enough.

The quality bar is the RWL0009A lesson (design/phase17_c0): a footprint
with the RIGHT pad count and RIGHT pitch but the WRONG pin map passed every
structural check we had. ``test_rwl0009a_plausible_but_wrong_pinmap_is_caught``
reproduces exactly that shape of failure against the genuine vendor
footprint and requires the pin-assignment diff to catch it.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kicad_mcp.footprints import FootprintArtifact
from kicad_mcp.footprints.diff import (
    DimensionCheck, FidelityTolerances, FootprintFidelityDiff, diff_footprint,
)

FIXTURES = Path(__file__).parent / "datasets" / "fidelity_diff"
RWL_REAL = (
    Path(__file__).parent / "datasets" / "phase17_tps61235"
    / "footprints.pretty" / "RWL0009A.kicad_mod"
)

SOIC_REF = FIXTURES / "SOIC8_reference.kicad_mod"
QFN_REF = FIXTURES / "QFN16EP_reference.kicad_mod"
R0603_REF = FIXTURES / "R0603_reference.kicad_mod"


def _check(diff: FootprintFidelityDiff, dimension: str) -> DimensionCheck:
    c = diff.check(dimension)
    assert c is not None, f"no {dimension} check in {[x.dimension for x in diff.checks]}"
    return c


# --- exact matches -----------------------------------------------------------


def test_exact_regeneration_grades_exact():
    """Byte-different but geometrically identical emit → 'exact', no mismatches."""
    diff = diff_footprint(FIXTURES / "SOIC8_exact_regen.kicad_mod", SOIC_REF)
    assert diff.fidelity == "exact"
    assert diff.mismatches() == []
    # Every critical check actually ran (not silently skipped).
    for dim in ("pad_count", "pin_numbers", "pitch_y", "pin_assignment"):
        assert _check(diff, dim).status == "match"


def test_self_diff_qfn_with_ep_is_exact():
    diff = diff_footprint(QFN_REF, QFN_REF)
    assert diff.fidelity == "exact"
    ep = _check(diff, "thermal_ep")
    assert ep.status == "match"
    assert ep.generated is True and ep.reference is True
    assert _check(diff, "thermal_ep_size").status == "match"


# --- failure modes: one fixture per known VLM extraction error ---------------


def test_wrong_pitch_is_caught_and_named():
    diff = diff_footprint(FIXTURES / "SOIC8_wrong_pitch.kicad_mod", SOIC_REF)
    assert diff.fidelity == "mismatch"
    c = _check(diff, "pitch_y")
    assert c.status == "mismatch"
    assert c.severity == "critical"
    # Explainable: both measured values are in the verdict.
    assert c.generated == pytest.approx(1.0)
    assert c.reference == pytest.approx(1.27)
    # The rows facing each other are no pitch, and their distance is unchanged.
    assert _check(diff, "pitch_x").status == "skipped"
    span = _check(diff, "row_span")
    assert span.generated[0] == span.reference[0]


def test_missing_pad_is_caught_and_named():
    diff = diff_footprint(FIXTURES / "SOIC8_missing_pad.kicad_mod", SOIC_REF)
    assert diff.fidelity == "mismatch"
    assert _check(diff, "pad_count").status == "mismatch"
    c = _check(diff, "pin_numbers")
    assert c.status == "mismatch"
    assert "missing from generated: ['5']" in c.detail
    # A single missing pad must NOT corrupt the pitch estimate.
    assert _check(diff, "pitch_y").status == "match"


def test_extra_pad_is_caught_and_named():
    diff = diff_footprint(FIXTURES / "SOIC8_extra_pad.kicad_mod", SOIC_REF)
    assert diff.fidelity == "mismatch"
    c = _check(diff, "pin_numbers")
    assert c.status == "mismatch"
    assert "extra in generated: ['9']" in c.detail


def test_mirrored_pinmap_is_caught_and_named_as_mirrored():
    """Numbering flipped across the horizontal axis — geometry is identical,
    so only the pin-assignment transform search can see it."""
    diff = diff_footprint(FIXTURES / "SOIC8_mirrored_pinmap.kicad_mod", SOIC_REF)
    assert diff.fidelity == "mismatch"
    c = _check(diff, "pin_assignment")
    assert c.status == "mismatch"
    assert "MIRRORED" in c.detail
    # Geometry checks all pass — only the map is wrong.
    assert _check(diff, "pad_count").status == "match"
    assert _check(diff, "pitch_y").status == "match"


def test_rotated_pinmap_is_caught_and_named_as_rotated():
    """QFN numbering ring rotated 90° on the same square land pattern."""
    diff = diff_footprint(FIXTURES / "QFN16EP_rotated90.kicad_mod", QFN_REF)
    assert diff.fidelity == "mismatch"
    c = _check(diff, "pin_assignment")
    assert c.status == "mismatch"
    assert "ROTATED" in c.detail
    assert _check(diff, "pad_count").status == "match"
    assert _check(diff, "pitch_x").status == "match"
    assert _check(diff, "thermal_ep").status == "match"


def test_wrong_pinmap_single_row_reversal_is_caught():
    """One row's numbering reversed (no global transform fits) → WRONG PIN
    MAP with the offending pins named."""
    diff = diff_footprint(FIXTURES / "SOIC8_wrong_pinmap.kicad_mod", SOIC_REF)
    assert diff.fidelity == "mismatch"
    c = _check(diff, "pin_assignment")
    assert c.status == "mismatch"
    assert "WRONG PIN MAP" in c.detail
    # The two worst-offset pins (5 and 8 swapped ends of the column) are named.
    assert "pin 5:" in c.detail
    assert "pin 8:" in c.detail


def test_ep_omitted_is_caught_and_named():
    diff = diff_footprint(FIXTURES / "QFN16EP_no_ep.kicad_mod", QFN_REF)
    assert diff.fidelity == "mismatch"
    c = _check(diff, "thermal_ep")
    assert c.status == "mismatch"
    assert c.severity == "critical"
    assert c.generated is False and c.reference is True
    assert "exposed pad" in c.detail


# --- soft mismatches grade "close", not "mismatch" ---------------------------


def test_oversized_pads_grade_close():
    diff = diff_footprint(FIXTURES / "R0603_oversize_pads.kicad_mod", R0603_REF)
    assert diff.fidelity == "close"
    c = _check(diff, "pad_size")
    assert c.status == "mismatch"
    assert c.severity == "soft"
    # No critical mismatch anywhere.
    assert diff.mismatches("critical") == []


def test_pad_size_within_tolerance_matches():
    """±0.15 mm default absorbs legitimate IPC density-level differences."""
    diff = diff_footprint(FIXTURES / "R0603_oversize_pads.kicad_mod", R0603_REF,
                          tolerances=FidelityTolerances(pad_size_mm=0.3))
    assert diff.fidelity == "exact"


# --- the RWL0009A lesson (the quality bar) -----------------------------------


def test_rwl0009a_plausible_but_wrong_pinmap_is_caught():
    """The exact failure shape that burned us (design/phase17_c0): a
    generated footprint with the RIGHT pad count and RIGHT pitch on the
    genuine RWL0009A pad sites, but pin numbers assigned in naive row-major
    order. Every structural check passes — only the pin-assignment diff can
    catch it, and it MUST."""
    diff = diff_footprint(FIXTURES / "RWL0009A_wrong_pinmap.kicad_mod", RWL_REAL)
    # Plausible geometry: these all pass...
    assert _check(diff, "pad_count").status == "match"
    assert _check(diff, "pin_numbers").status == "match"
    assert _check(diff, "pitch_x").status == "match"
    assert _check(diff, "pitch_x").generated == pytest.approx(0.5, abs=0.01)
    # ...but the pin map is wrong, and the verdict says so by name.
    assert diff.fidelity == "mismatch"
    c = _check(diff, "pin_assignment")
    assert c.status == "mismatch"
    assert "WRONG PIN MAP" in c.detail
    assert "pin " in c.detail  # offenders listed with coordinates


def test_rwl0009a_self_diff_is_exact():
    """The genuine vendor footprint diffed against itself: exact, and the
    split pad '2' (two same-numbered pads) doesn't false-alarm."""
    diff = diff_footprint(RWL_REAL, RWL_REAL)
    assert diff.fidelity == "exact"


# --- verdict structure ---------------------------------------------------------


def test_to_dict_is_json_serializable_and_complete():
    diff = diff_footprint(FIXTURES / "SOIC8_wrong_pitch.kicad_mod", SOIC_REF)
    d = json.loads(json.dumps(diff.to_dict()))
    assert d["fidelity"] == "mismatch"
    assert d["generated_name"] == "SOIC8_WRONG_PITCH"
    assert d["reference_name"] == "SOIC8_REF"
    dims = {c["dimension"] for c in d["checks"]}
    assert {"pad_count", "pin_numbers", "pitch_x", "pitch_y", "pin_assignment",
            "pad_size", "thermal_ep", "body_extent",
            "courtyard_extent"} <= dims
    # Every check names its dimension, status, and both values.
    for c in d["checks"]:
        assert c["status"] in ("match", "mismatch", "skipped")
        assert c["severity"] in ("critical", "soft")
    assert any("pitch_y" in line for line in d["summary"])


def test_body_and_courtyard_extents_compared_when_present():
    diff = diff_footprint(FIXTURES / "SOIC8_exact_regen.kicad_mod", SOIC_REF)
    assert _check(diff, "body_extent").status == "match"
    assert _check(diff, "courtyard_extent").status == "match"


def test_missing_courtyard_is_skipped_not_failed(tmp_path: Path):
    """The minimal emitter may not draw courtyards — absence is 'skipped'
    (presence gating is session-3 IPC/DRC scope), never a grade hit."""
    bare = tmp_path / "bare.kicad_mod"
    # Reference geometry without any graphics.
    text = SOIC_REF.read_text()
    lines = [ln for ln in text.splitlines() if "fp_rect" not in ln and "stroke" not in ln]
    bare.write_text("\n".join(lines) + "\n")
    diff = diff_footprint(bare, SOIC_REF)
    assert _check(diff, "courtyard_extent").status == "skipped"
    assert _check(diff, "body_extent").status == "skipped"
    assert diff.fidelity == "exact"  # skipped never affects the grade


# --- generate_part wiring -------------------------------------------------------


def test_generate_part_attaches_diffed_fidelity_block(tmp_path: Path):
    """Extraction-built part (LM358 checkpoint) + a resolvable reference →
    a structured 'diffed' fidelity block in the tool result."""
    from kicad_mcp.extraction import generate_part

    with patch(
        "kicad_mcp.extraction.generate_part_checks._resolve_reference_footprint",
        return_value=(SOIC_REF, "kicad_builtin", []),
    ):
        result = generate_part("LM358", out_dir=tmp_path, allow_fetch=False)

    assert result.ok, result.error
    assert result.source == "checkpoint"
    fid = result.fidelity
    assert fid is not None
    assert fid["status"] == "diffed"
    assert fid["reference_source"] == "kicad_builtin"
    assert fid["reference_path"] == str(SOIC_REF)
    assert fid["fidelity"] in ("exact", "close", "mismatch")
    assert isinstance(fid["checks"], list) and fid["checks"]
    # And it round-trips through to_dict / JSON.
    d = json.loads(json.dumps(result.to_dict()))
    assert d["fidelity"]["status"] == "diffed"


def test_generate_part_fidelity_mismatch_lands_in_warnings(tmp_path: Path):
    """A mismatch verdict is loud: agents that only read warnings see it."""
    from kicad_mcp.extraction import generate_part

    # QFN reference against an LM358 SOIC-8 emit — guaranteed mismatch.
    with patch(
        "kicad_mcp.extraction.generate_part_checks._resolve_reference_footprint",
        return_value=(QFN_REF, "lcsc", []),
    ):
        result = generate_part("LM358", out_dir=tmp_path, allow_fetch=False)

    assert result.ok
    assert result.fidelity["status"] == "diffed"
    assert result.fidelity["fidelity"] == "mismatch"
    assert any(w.startswith("fidelity-MISMATCH") for w in result.warnings)


def test_generate_part_no_reference_emits_abstain_hook(tmp_path: Path):
    """No reference tiers enabled → {'status': 'no_reference'} — the hook
    the later confidence/abstain session builds on."""
    from kicad_mcp.extraction import generate_part

    result = generate_part(
        "LM358", out_dir=tmp_path,
        allow_fetch=False, allow_kicad_lib=False, allow_lcsc_fallback=False,
    )
    assert result.ok, result.error
    assert result.fidelity is not None
    assert result.fidelity["status"] == "no_reference"
    assert result.to_dict()["fidelity"]["status"] == "no_reference"


def test_generate_part_vendor_tier_is_reference_is_source(tmp_path: Path):
    """LCSC-sourced footprints ARE vendor CAD — fidelity says so instead of
    diffing the reference against itself."""
    from kicad_mcp.extraction import generate_part

    mod_path = tmp_path / "clean.kicad_mod"
    mod_path.write_text(R0603_REF.read_text())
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
            "FIDELITY_TEST_PART",
            out_dir=tmp_path / "out",
            corpus_root=tmp_path / "empty_corpus",
            allow_fetch=False, allow_kicad_lib=False,
        )

    assert result.ok
    assert result.source == "lcsc"
    assert result.fidelity == {
        "status": "reference_is_source", "reference_source": "lcsc",
    }


def test_generate_part_fidelity_never_breaks_the_build(tmp_path: Path):
    """A reference that fails to parse degrades to status='error', not a
    failed generate_part call."""
    from kicad_mcp.extraction import generate_part

    junk = tmp_path / "junk.kicad_mod"
    junk.write_text("(not_a_footprint)")
    with patch(
        "kicad_mcp.extraction.generate_part_checks._resolve_reference_footprint",
        return_value=(junk, "kicad_builtin", []),
    ):
        result = generate_part("LM358", out_dir=tmp_path / "out", allow_fetch=False)

    assert result.ok, result.error
    assert result.fidelity["status"] == "error"
    assert "not a .kicad_mod" in result.fidelity["detail"]
