"""Tests for kicad_mcp.extraction.inspect.list_corpus_parts +
inspect_checkpoint.

Builds synthetic corpus trees in tmp_path so each test isolates a
specific behavior. Real-corpus smoke tests live alongside in
test_describe_part.py / test_phase_10b_corpus.py.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.extraction import inspect_checkpoint, list_corpus_parts


# --- corpus-tree builder -------------------------------------------------


def _make_corpus_root(tmp_path: Path) -> Path:
    """An empty but well-formed corpus tree (corpus.json present)."""
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "corpus.json").write_text(json.dumps({
        "tiers": {"smt_jellybean": "control group", "bga": "BGAs"},
        "parts": [],
    }))
    return root


def _add_part(
    root: Path, slug: str, part_number: str, *,
    tier: str = "smt_jellybean", package_family: str = "SOIC-8",
    pin_count: int = 8, edge_case_tags: list[str] | None = None,
    with_pdf: bool = False, with_checkpoint: bool = False,
    with_ul: bool = False,
) -> Path:
    """Drop a part into the corpus root, optionally including each cache layer."""
    part_dir = root / f"{tier}" / slug
    part_dir.mkdir(parents=True)
    (part_dir / "meta.json").write_text(json.dumps({
        "tier": tier,
        "part_number": part_number,
        "package_family": package_family,
        "pin_count": pin_count,
        "edge_case_tags": edge_case_tags or [],
    }))
    (part_dir / "groundtruth.json").write_text("{}")
    (part_dir / "ultralibrarian").mkdir()
    if with_pdf:
        # A non-empty file is enough for has_datasheet().
        (part_dir / "datasheet.pdf").write_bytes(b"%PDF-1.4\nfake\n")
    if with_ul:
        (part_dir / "ultralibrarian" / f"{slug}.kicad_mod").write_text(
            f"(module {slug} (layer F.Cu))"
        )

    # Update corpus.json with this part.
    manifest = json.loads((root / "corpus.json").read_text())
    manifest["parts"].append({"path": f"{tier}/{slug}"})
    (root / "corpus.json").write_text(json.dumps(manifest))

    if with_checkpoint:
        ckpt_dir = root / "extraction_checkpoints"
        ckpt_dir.mkdir(exist_ok=True)
        (ckpt_dir / f"{slug}.extraction.json").write_text(json.dumps({
            "ok": True,
            "extraction": {
                "part_number": part_number,
                "package_family": package_family,
                "pin_count": pin_count,
                "pins": [],
            },
            "input_tokens": 1000, "output_tokens": 500,
        }))
    return part_dir


# --- list_corpus_parts tests -------------------------------------------


def test_list_corpus_parts_empty_corpus(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    result = list_corpus_parts(corpus_root=root)
    assert result["ok"] is True
    assert result["total_parts"] == 0
    assert result["parts"] == []


def test_list_corpus_parts_missing_corpus(tmp_path: Path):
    """Pointing at a directory without corpus.json should fail cleanly."""
    result = list_corpus_parts(corpus_root=tmp_path / "does-not-exist")
    assert result["ok"] is False
    assert "could not load" in result["error"]


def test_list_corpus_parts_lists_all(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    _add_part(root, "LM358_SOIC8", "LM358", tier="smt_jellybean", with_pdf=True)
    _add_part(root, "BGA_X", "XC7A35T", tier="bga", with_pdf=True, with_ul=True)

    result = list_corpus_parts(corpus_root=root)
    assert result["ok"] is True
    assert result["total_parts"] == 2
    assert result["filtered_count"] == 2
    slugs = {p["slug"] for p in result["parts"]}
    assert slugs == {"LM358_SOIC8", "BGA_X"}
    by_slug = {p["slug"]: p for p in result["parts"]}
    assert by_slug["LM358_SOIC8"]["has_datasheet_pdf"] is True
    assert by_slug["LM358_SOIC8"]["has_ultralibrarian"] is False
    assert by_slug["BGA_X"]["has_ultralibrarian"] is True


def test_list_corpus_parts_filter_by_tier(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    _add_part(root, "LM358_SOIC8", "LM358", tier="smt_jellybean")
    _add_part(root, "BGA_X", "XC7A35T", tier="bga")
    _add_part(root, "BGA_Y", "XC7A200T", tier="bga")

    result = list_corpus_parts(corpus_root=root, tier="bga")
    assert result["total_parts"] == 3  # unfiltered count survives
    assert result["filtered_count"] == 2
    assert all(p["tier"] == "bga" for p in result["parts"])


def test_list_corpus_parts_filter_with_pdf_only(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    _add_part(root, "WITH_PDF", "P1", with_pdf=True)
    _add_part(root, "NO_PDF", "P2", with_pdf=False)
    result = list_corpus_parts(corpus_root=root, with_pdf_only=True)
    assert result["filtered_count"] == 1
    assert result["parts"][0]["slug"] == "WITH_PDF"


def test_list_corpus_parts_filter_with_checkpoint_only(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    _add_part(root, "CKPT_HIT", "P1", with_checkpoint=True)
    _add_part(root, "NO_CKPT", "P2", with_checkpoint=False)
    result = list_corpus_parts(corpus_root=root, with_checkpoint_only=True)
    assert result["filtered_count"] == 1
    assert result["parts"][0]["slug"] == "CKPT_HIT"
    assert result["parts"][0]["has_checkpoint"] is True


def test_list_corpus_parts_checkpoint_flag_matches_extraction_part_number(tmp_path: Path):
    """has_checkpoint must match on the checkpoint JSON's extraction.part_number,
    not on the slug. Tests the case-insensitive normalization too."""
    root = _make_corpus_root(tmp_path)
    # Slug uses package suffix; checkpoint stores just the MPN.
    _add_part(root, "lm358_soic8", "lm358",   # lowercase to test normalization
              with_checkpoint=True)
    result = list_corpus_parts(corpus_root=root)
    assert result["parts"][0]["has_checkpoint"] is True


def test_list_corpus_parts_returns_tiers_dict(tmp_path: Path):
    """The corpus.json's tiers metadata should propagate to the result."""
    root = _make_corpus_root(tmp_path)
    result = list_corpus_parts(corpus_root=root)
    assert "smt_jellybean" in result["tiers"]
    assert "bga" in result["tiers"]


def test_list_corpus_parts_surfaces_edge_case_tags(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    _add_part(
        root, "WEIRD", "P1", edge_case_tags=["scanned_bitmap", "imperial_units"],
    )
    result = list_corpus_parts(corpus_root=root)
    assert result["parts"][0]["edge_case_tags"] == [
        "scanned_bitmap", "imperial_units",
    ]


# --- inspect_checkpoint tests ----------------------------------------


def test_inspect_checkpoint_missing_dir(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    # No extraction_checkpoints dir created.
    result = inspect_checkpoint("LM358", corpus_root=root)
    assert result["ok"] is False
    assert "no extraction_checkpoints" in result["reason"]


def test_inspect_checkpoint_finds_by_slug(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    _add_part(root, "LM358_SOIC8", "LM358", with_checkpoint=True)

    result = inspect_checkpoint("LM358_SOIC8", corpus_root=root)
    assert result["ok"] is True
    assert result["path"].endswith("LM358_SOIC8.extraction.json")
    assert result["data"]["extraction"]["part_number"] == "LM358"


def test_inspect_checkpoint_falls_back_to_mpn_scan(tmp_path: Path):
    """When the slug doesn't match a file directly, scan checkpoints by MPN."""
    root = _make_corpus_root(tmp_path)
    _add_part(root, "LM358_SOIC8", "LM358", with_checkpoint=True)
    # Pass the MPN, not the slug — should still hit.
    result = inspect_checkpoint("LM358", corpus_root=root)
    assert result["ok"] is True
    assert result["path"].endswith("LM358_SOIC8.extraction.json")


def test_inspect_checkpoint_miss_returns_sample(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    _add_part(root, "LM358_SOIC8", "LM358", with_checkpoint=True)
    _add_part(root, "ATMEGA328P_DIP28", "ATMEGA328P", with_checkpoint=True)

    result = inspect_checkpoint("NOPE_999", corpus_root=root)
    assert result["ok"] is False
    assert "no checkpoint matching" in result["reason"]
    assert "LM358_SOIC8" in result["available_slugs_sample"]
    assert result["total_available"] == 2


def test_inspect_checkpoint_empty_input(tmp_path: Path):
    root = _make_corpus_root(tmp_path)
    (root / "extraction_checkpoints").mkdir()
    result = inspect_checkpoint("", corpus_root=root)
    assert result["ok"] is False
    assert "empty" in result["reason"]


def test_inspect_checkpoint_includes_token_metrics(tmp_path: Path):
    """The cached token totals should land in the returned payload — agents
    use them for cost auditing."""
    root = _make_corpus_root(tmp_path)
    _add_part(root, "LM358_SOIC8", "LM358", with_checkpoint=True)
    result = inspect_checkpoint("LM358_SOIC8", corpus_root=root)
    assert result["data"]["input_tokens"] == 1000
    assert result["data"]["output_tokens"] == 500


def test_inspect_checkpoint_handles_corrupt_json(tmp_path: Path):
    """A checkpoint that won't parse should return ok=False with reason."""
    root = _make_corpus_root(tmp_path)
    ckpt_dir = root / "extraction_checkpoints"
    ckpt_dir.mkdir()
    (ckpt_dir / "BAD.extraction.json").write_text("{ this is not valid json")
    result = inspect_checkpoint("BAD", corpus_root=root)
    assert result["ok"] is False
    assert "parse" in result["reason"]
