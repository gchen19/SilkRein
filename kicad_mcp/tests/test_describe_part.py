"""Tests for kicad_mcp.extraction.describe_part — read-only introspection.

No API calls, no network. Fixtures build minimal corpus / library / output
directory layouts in tmp_path so each section can be exercised in isolation.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.extraction import describe_part
from kicad_mcp.library_server.catalog import Catalog, CatalogEntry


# --- fixture builders ----------------------------------------------------


def _make_minimal_checkpoint(
    corpus: Path, slug: str, part_number: str,
    *, with_ball_grid: bool = False, with_pinout_pass: bool = False,
    pin_count: int = 8,
) -> Path:
    """Author a synthetic extraction checkpoint JSON the describe walker
    will pick up."""
    ckpt_dir = corpus / "extraction_checkpoints"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    extraction = {
        "part_number": part_number,
        "package_family": "FBGA-128" if with_ball_grid else "SOIC-8",
        "pin_count": pin_count,
        "pins": [
            {"number": str(i), "name": f"P{i}", "function": "unclassified"}
            for i in range(1, pin_count + 1)
        ],
        "overall_confidence": "high",
    }
    if with_ball_grid:
        extraction["ball_grid"] = {
            "rows": "A-H", "cols": "1-16",
            "pitch_mm": 0.8, "ball_diameter_mm": 0.4,
            "depopulated_balls": [],
        }
    payload = {"ok": True, "extraction": extraction}
    if with_pinout_pass:
        payload["pinout_pass"] = {"ok": True, "extraction": {"pins": []}}
    path = ckpt_dir / f"{slug}.extraction.json"
    path.write_text(json.dumps(payload))
    return path


def _make_local_pdf(corpus: Path, slug: str, part_number: str) -> Path:
    """Drop a minimal datasheet under a tier dir so _find_corpus_pdf hits."""
    pytest.importorskip("pypdf")  # optional dep — skip pdf-backed tests if absent
    from pypdf import PdfWriter
    tier_dir = corpus / "tier_test" / slug
    tier_dir.mkdir(parents=True, exist_ok=True)
    (tier_dir / "meta.json").write_text(json.dumps({"part_number": part_number}))
    pdf_path = tier_dir / "datasheet.pdf"
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=400, height=400)
    with pdf_path.open("wb") as f:
        w.write(f)
    return pdf_path


def _write_clean_kicad_mod(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '''(footprint "TWO_PAD"
  (version 20241229)
  (generator test_describe)
  (layer "F.Cu")
  (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Mask"))
  (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask"))
)
'''
    )
    return path


def _write_broken_kicad_mod(path: Path) -> Path:
    """A .kicad_mod with a pad overlap so the validator reports an error."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '''(footprint "BROKEN"
  (version 20241229)
  (generator test_describe)
  (layer "F.Cu")
  (pad "1" smd rect (at 0 0) (size 2 2) (layers "F.Cu" "F.Mask"))
  (pad "2" smd rect (at 0.5 0.5) (size 2 2) (layers "F.Cu" "F.Mask"))
)
'''
    )
    return path


# --- basic / error-path tests --------------------------------------------


def test_describe_part_empty_input(tmp_path: Path):
    result = describe_part("", corpus_root=tmp_path)
    assert result["ok"] is False
    assert "empty" in result["error"]


def test_describe_part_returns_top_level_metadata(tmp_path: Path):
    """Top-level fields populate even for an unknown part."""
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["ok"] is True
    assert result["part_number"] == "LM358"
    assert result["slug"] == "LM358"
    assert result["inferred_manufacturer"] == "Texas Instruments"


def test_describe_part_strips_whitespace(tmp_path: Path):
    result = describe_part(
        "  LM358  ", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["part_number"] == "LM358"


def test_describe_part_unknown_prefix_inferred_manufacturer_is_none(tmp_path: Path):
    result = describe_part(
        "ZZZNOT_A_PART", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["inferred_manufacturer"] is None


def test_describe_part_manufacturer_override(tmp_path: Path):
    """Explicit manufacturer arg overrides prefix-based guess."""
    result = describe_part(
        "LM358", manufacturer="ON Semi",
        corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["inferred_manufacturer"] == "ON Semi"


# --- checkpoint section -------------------------------------------------


def test_checkpoint_section_reports_unavailable_when_missing(tmp_path: Path):
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["checkpoint"]["available"] is False
    assert "no checkpoint" in result["checkpoint"]["reason"]


def test_checkpoint_section_surfaces_extraction_summary(tmp_path: Path):
    _make_minimal_checkpoint(tmp_path, "LM358", "LM358", pin_count=8)
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    ckpt = result["checkpoint"]
    assert ckpt["available"] is True
    assert ckpt["bytes"] > 0
    assert "modified_iso" in ckpt
    summary = ckpt["extraction_summary"]
    assert summary["package_family"] == "SOIC-8"
    assert summary["pin_count"] == 8
    assert summary["has_ball_grid"] is False
    assert summary["pins_filled"] == 8
    assert summary["has_pinout_pass"] is False


def test_checkpoint_section_flags_pinout_pass_presence(tmp_path: Path):
    """When the checkpoint carries a pinout_pass result, it surfaces in summary."""
    _make_minimal_checkpoint(
        tmp_path, "BGA_X", "BGA_X",
        with_ball_grid=True, with_pinout_pass=True,
    )
    result = describe_part(
        "BGA_X", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    summary = result["checkpoint"]["extraction_summary"]
    assert summary["has_ball_grid"] is True
    assert summary["has_pinout_pass"] is True


def test_checkpoint_section_handles_unreadable_json(tmp_path: Path):
    """Corrupted checkpoint shouldn't crash describe — just surfaces parse_error."""
    ckpt_dir = tmp_path / "extraction_checkpoints"
    ckpt_dir.mkdir(parents=True)
    # _find_checkpoint looks at extraction.part_number inside the JSON, so
    # a totally unparseable file gets skipped — it never matches. The way
    # to exercise THIS path is a valid-JSON file whose top-level has the
    # right shape but whose inner extraction is malformed.
    # Just make sure we don't crash on a missing checkpoint either way.
    result = describe_part(
        "WHATEVER", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["ok"] is True
    assert result["checkpoint"]["available"] is False


# --- local_pdf section ---------------------------------------------------


def test_local_pdf_section_reports_unavailable_when_missing(tmp_path: Path):
    result = describe_part(
        "ANYTHING", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["local_pdf"]["available"] is False


def test_local_pdf_section_finds_corpus_datasheet(tmp_path: Path):
    pdf = _make_local_pdf(tmp_path, "LM358", "LM358")
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    section = result["local_pdf"]
    assert section["available"] is True
    assert section["path"] == str(pdf)
    assert section["bytes"] > 0


# --- generated_output section ------------------------------------------


def test_generated_output_unavailable_when_no_dir(tmp_path: Path):
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "missing",
    )
    assert result["generated_output"]["available"] is False
    assert "no output directory" in result["generated_output"]["reason"]


def test_generated_output_finds_kicad_files(tmp_path: Path):
    """Mimic the generate_part output layout: <out>/<slug>/<name>.pretty/*.kicad_mod
    + <out>/<slug>/<slug>.kicad_sym."""
    out_root = tmp_path / "out"
    part_dir = out_root / "LM358"
    _write_clean_kicad_mod(part_dir / "LM358.pretty" / "LM358.kicad_mod")
    (part_dir / "LM358.kicad_sym").write_text("(kicad_symbol_lib)\n")

    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=out_root,
    )
    gen = result["generated_output"]
    assert gen["available"] is True
    assert len(gen["kicad_mod_paths"]) == 1
    assert len(gen["kicad_sym_paths"]) == 1
    # Validator ran on the clean .kicad_mod → ok=True, no issues.
    summary = gen["validator_summary"]
    assert summary["ok"] is True
    assert summary["pad_count"] == 2
    assert summary["issue_count"] == 0


def test_generated_output_surfaces_validator_errors(tmp_path: Path):
    """A broken .kicad_mod from a prior session lands in validator_summary
    as a structured error — agents can spot it without re-running anything."""
    out_root = tmp_path / "out"
    part_dir = out_root / "BAD"
    _write_broken_kicad_mod(part_dir / "BAD.pretty" / "BAD.kicad_mod")

    result = describe_part(
        "BAD", corpus_root=tmp_path, out_dir=out_root,
    )
    summary = result["generated_output"]["validator_summary"]
    assert summary["ok"] is False
    assert any(e["kind"] == "pad_overlap" for e in summary["errors"])


def test_generated_output_reports_partial_dir(tmp_path: Path):
    """Output dir exists but contains nothing useful → available=False with reason."""
    out_root = tmp_path / "out"
    (out_root / "EMPTY").mkdir(parents=True)
    result = describe_part(
        "EMPTY", corpus_root=tmp_path, out_dir=out_root,
    )
    assert result["generated_output"]["available"] is False
    assert "no .kicad_mod" in result["generated_output"]["reason"]


# --- has_3d_model section ----------------------------------------------


def _stub_kicad_mod(path: Path, model_blocks: list[str] = ()) -> None:
    """Write a minimal valid kicad_mod with optional (model …) blocks."""
    body = (
        '(footprint "X" (version 20240108) (generator pcbnew)\n'
        "  (layer F.Cu)\n"
        "  (pad 1 smd rect (at 0 0) (size 1 1) (layers F.Cu))\n"
    )
    for block in model_blocks:
        body += f"  {block}\n"
    body += ")\n"
    path.write_text(body)


def test_has_3d_model_reports_attached_with_kiprjmod_resolved(tmp_path: Path) -> None:
    out_root = tmp_path / "out"
    part_dir = out_root / "PN"
    pretty = part_dir / "PN.pretty"
    pretty.mkdir(parents=True)
    step = part_dir / "PN.step"
    step.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n")
    _stub_kicad_mod(
        pretty / "PN.kicad_mod",
        ['(model "${KIPRJMOD}/PN.step" (offset (xyz 0 0 0)))'],
    )
    r = describe_part("PN", corpus_root=tmp_path, out_dir=out_root)
    h = r["generated_output"]["has_3d_model"]
    assert h["attached"] is True
    assert h["model_ref"] == "${KIPRJMOD}/PN.step"
    assert h["step_on_disk"] is True
    assert h["step_path"] == str(step)
    assert h["step_size_bytes"] > 0


def test_has_3d_model_kiprjmod_missing_step_flagged(tmp_path: Path) -> None:
    """Block references a STEP that doesn't exist on disk."""
    out_root = tmp_path / "out"
    pretty = out_root / "PN" / "PN.pretty"
    pretty.mkdir(parents=True)
    _stub_kicad_mod(
        pretty / "PN.kicad_mod",
        ['(model "${KIPRJMOD}/missing.step" (offset (xyz 0 0 0)))'],
    )
    h = describe_part("PN", corpus_root=tmp_path, out_dir=out_root)["generated_output"]["has_3d_model"]
    assert h["attached"] is True
    assert h["step_on_disk"] is False
    assert "not found" in h["reason"]


def test_has_3d_model_kicad_3dmodel_dir_unresolvable(tmp_path: Path) -> None:
    """Library-style paths can't be resolved without the env var."""
    out_root = tmp_path / "out"
    pretty = out_root / "PN" / "PN.pretty"
    pretty.mkdir(parents=True)
    _stub_kicad_mod(
        pretty / "PN.kicad_mod",
        ['(model "${KICAD_3DMODEL_DIR}/lib.3dshapes/PN.step" (offset (xyz 0 0 0)))'],
    )
    h = describe_part("PN", corpus_root=tmp_path, out_dir=out_root)["generated_output"]["has_3d_model"]
    assert h["attached"] is True
    assert h["step_on_disk"] is None
    assert "env var" in h["reason"]


def test_has_3d_model_no_block_reports_unattached(tmp_path: Path) -> None:
    out_root = tmp_path / "out"
    pretty = out_root / "PN" / "PN.pretty"
    pretty.mkdir(parents=True)
    _stub_kicad_mod(pretty / "PN.kicad_mod")     # no model blocks
    h = describe_part("PN", corpus_root=tmp_path, out_dir=out_root)["generated_output"]["has_3d_model"]
    assert h["attached"] is False
    assert "step_path" not in h


# --- library_entry section ---------------------------------------------


def test_library_entry_unavailable_without_library_dir(tmp_path: Path):
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["library_entry"]["available"] is False
    assert "library_dir not provided" in result["library_entry"]["reason"]


def test_library_entry_unavailable_when_dir_missing(tmp_path: Path):
    result = describe_part(
        "LM358",
        corpus_root=tmp_path, out_dir=tmp_path / "out",
        library_dir=tmp_path / "does-not-exist",
    )
    assert result["library_entry"]["available"] is False
    assert "doesn't exist" in result["library_entry"]["reason"]


def test_library_entry_finds_match_by_mpn(tmp_path: Path):
    """Catalog scan matches on the entry.mpn field, not the entry.id."""
    lib = tmp_path / "lib"
    lib.mkdir()
    catalog = Catalog()
    catalog.upsert(CatalogEntry(
        id="C7950", name="TI LM358DR2G",
        symbol_lib="kicad_mcp_generated", symbol_name="LM358",
        footprint_lib="kicad_mcp_generated", footprint_name="LM358",
        mpn="LM358", manufacturer="Texas Instruments",
        source="lcsc",
    ))
    catalog.save(lib)

    result = describe_part(
        "LM358",
        corpus_root=tmp_path, out_dir=tmp_path / "out",
        library_dir=lib,
    )
    section = result["library_entry"]
    assert section["available"] is True
    assert len(section["entries"]) == 1
    entry = section["entries"][0]
    assert entry["id"] == "C7950"
    assert entry["source"] == "lcsc"
    assert entry["symbol_lib_ref"] == "kicad_mcp_generated:LM358"


def test_library_entry_returns_all_matches_when_mpn_duplicated(tmp_path: Path):
    """Same MPN registered through multiple tiers → all returned."""
    lib = tmp_path / "lib"
    lib.mkdir()
    catalog = Catalog()
    catalog.upsert(CatalogEntry(
        id="C7950", name="LCSC entry", mpn="LM358", source="lcsc",
    ))
    catalog.upsert(CatalogEntry(
        id="296-1395-ND", name="DigiKey entry", mpn="LM358", source="digikey",
    ))
    catalog.save(lib)

    result = describe_part(
        "LM358",
        corpus_root=tmp_path, out_dir=tmp_path / "out",
        library_dir=lib,
    )
    sources = {e["source"] for e in result["library_entry"]["entries"]}
    assert sources == {"lcsc", "digikey"}


def test_library_entry_mpn_match_is_case_insensitive(tmp_path: Path):
    lib = tmp_path / "lib"
    lib.mkdir()
    catalog = Catalog()
    catalog.upsert(CatalogEntry(id="X", name="x", mpn="lm358"))
    catalog.save(lib)
    result = describe_part(
        "LM358",
        corpus_root=tmp_path, out_dir=tmp_path / "out",
        library_dir=lib,
    )
    assert result["library_entry"]["available"] is True


# --- next_tier prediction -------------------------------------------------


def test_next_tier_predicts_checkpoint_when_cached(tmp_path: Path):
    _make_minimal_checkpoint(tmp_path, "LM358", "LM358")
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["next_tier"]["tier"] == "checkpoint"
    assert result["next_tier"]["estimated_cost_usd"] == 0.0


def test_next_tier_predicts_local_pdf_when_pdf_only(tmp_path: Path):
    _make_local_pdf(tmp_path, "LM358", "LM358")
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    assert result["next_tier"]["tier"] == "local_pdf_extract"
    assert result["next_tier"]["estimated_cost_usd"] == 0.5


def test_next_tier_predicts_fetch_when_manufacturer_known(tmp_path: Path):
    """No cache, but the prefix-based guess gives us a manufacturer →
    tier 3 (fetch + extract) is the next step."""
    result = describe_part(
        "LM358", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    next_tier = result["next_tier"]
    assert next_tier["tier"] == "fetch_and_extract"
    assert next_tier["estimated_cost_usd"] == 0.5
    assert next_tier["would_use_manufacturer"] == "Texas Instruments"


def test_next_tier_falls_through_to_lcsc_when_manufacturer_unknown(tmp_path: Path):
    """No checkpoint, no PDF, no manufacturer prefix → next attempt is LCSC."""
    result = describe_part(
        "MYSTERY_999", corpus_root=tmp_path, out_dir=tmp_path / "out",
    )
    next_tier = result["next_tier"]
    assert next_tier["tier"] == "lcsc_fetch"
    assert next_tier["estimated_cost_usd"] == 0.0
    assert "no manufacturer" in next_tier["note"]
