"""Tests for kicad_mcp.threed.resolve — spec → candidate stems → ModelEntry."""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.threed.index import ModelEntry, build_index, detect_kicad_3dmodel_dir
from kicad_mcp.threed.resolve import (
    FootprintSpec,
    _canonicalize_family,
    _count_col_range,
    _count_row_range,
    _fmt,
    resolve,
)


# --- formatter contract ---------------------------------------------------


@pytest.mark.parametrize("inp,expected", [
    (1.27, "1.27"),
    (4.0, "4"),
    (3.90, "3.9"),
    (0.50, "0.5"),
    (0.0, "0"),
    (10.000, "10"),
])
def test_fmt_matches_kicad_naming_convention(inp: float, expected: str) -> None:
    assert _fmt(inp) == expected


# --- family canonicalization mirrors generate.py --------------------------


@pytest.mark.parametrize("raw,expected", [
    ("SOIC8", "SOIC-8"),
    ("SOIC-8", "SOIC-8"),
    ("soic 8", "SOIC-8"),
    ("QFN-20-1EP", "QFN-20-1EP"),
    ("0603 (Metric)", "0603"),
    ("0603 Metric", "0603"),
    ("0603_Metric", "0603"),
    ("", ""),
    (None, ""),
])
def test_canonicalize_family(raw, expected: str) -> None:
    assert _canonicalize_family(raw) == expected


# --- BGA row / column parsing --------------------------------------------


@pytest.mark.parametrize("rng,expected", [
    ("A-H", 8),
    ("A-P", 14),    # skip I/O
    ("A-Y", 20),    # skip I/O/Q/S/X (and Z is last so X excluded)
    ("A-A", 1),
])
def test_count_row_range(rng: str, expected: int) -> None:
    assert _count_row_range(rng) == expected


def test_count_row_range_handles_unparseable() -> None:
    assert _count_row_range("not a range") is None


@pytest.mark.parametrize("rng,expected", [
    ("1-16", 16),
    ("1-1", 1),
    ("3-7", 5),
])
def test_count_col_range(rng: str, expected: int) -> None:
    assert _count_col_range(rng) == expected


# --- resolve happy paths against synthetic index -------------------------


def _idx(stems_by_source: dict[str, list[str]]) -> dict[str, list[ModelEntry]]:
    """Build a minimal synthetic index from {source: [stems]}."""
    idx: dict[str, list[ModelEntry]] = {}
    for source, stems in stems_by_source.items():
        for stem in stems:
            entry = ModelEntry(
                path=Path(f"/fake/{stem}.step"),
                stem=stem,
                library="L",
                source=source,
            )
            idx.setdefault(stem, []).append(entry)
    return idx


def test_resolve_twopad_picks_R_stem_when_present() -> None:
    idx = _idx({"kicad_bundled": ["R_0603_1608Metric"]})
    r = resolve(FootprintSpec("0603"), idx)
    assert r.entry is not None
    assert r.entry.stem == "R_0603_1608Metric"


def test_resolve_soic_exact_dim_match() -> None:
    idx = _idx({"kicad_bundled": ["SOIC-8_3.9x4.9mm_P1.27mm"]})
    spec = FootprintSpec("SOIC-8", pincount=8, pitch_mm=1.27, body_w_mm=3.9, body_l_mm=4.9)
    r = resolve(spec, idx)
    assert r.entry is not None
    assert r.entry.stem == "SOIC-8_3.9x4.9mm_P1.27mm"


def test_resolve_qfn_with_ep() -> None:
    idx = _idx({"kicad_bundled": ["QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm"]})
    spec = FootprintSpec("QFN-20-1EP", pincount=20, pitch_mm=0.5,
                         body_w_mm=4, body_l_mm=4, ep_w_mm=2.5, ep_l_mm=2.5)
    r = resolve(spec, idx)
    assert r.entry is not None
    assert r.entry.stem == "QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm"


def test_resolve_prefix_candidate_for_bga() -> None:
    """BGA bundled stems carry extra _Ball/_Pad/_NSMD suffix that our spec
    doesn't model. The trailing-underscore prefix candidate handles this."""
    idx = _idx({"kicad_bundled": [
        "BGA-256_17.0x17.0mm_Layout16x16_P1.0mm_Ball0.5mm_Pad0.4mm_NSMD",
    ]})
    spec = FootprintSpec("BGA-256", pincount=256, pitch_mm=1.0,
                         body_w_mm=17.0, body_l_mm=17.0,
                         bga_rows=16, bga_cols=16)
    r = resolve(spec, idx)
    assert r.entry is not None
    assert r.entry.stem.startswith("BGA-256_17.0x17.0mm_Layout16x16_P1.0mm")


def test_resolve_falls_through_to_family_fallback() -> None:
    """When the exact-dim candidate misses, the bare family stem hits."""
    idx = _idx({"kicad_bundled": ["DIP-8_W7.62mm"]})
    spec = FootprintSpec("DIP-8", pincount=8)
    r = resolve(spec, idx)
    assert r.entry is not None
    assert r.entry.stem == "DIP-8_W7.62mm"


# --- source priority -----------------------------------------------------


def test_resolve_prefers_ul_over_bundled_for_same_stem() -> None:
    idx = _idx({
        "kicad_bundled": ["SOIC-8_3.9x4.9mm_P1.27mm"],
        "ul_on_disk":    ["SOIC-8_3.9x4.9mm_P1.27mm"],
    })
    spec = FootprintSpec("SOIC-8", pincount=8, pitch_mm=1.27,
                         body_w_mm=3.9, body_l_mm=4.9)
    r = resolve(spec, idx)
    assert r.entry is not None
    assert r.entry.source == "ul_on_disk"


def test_resolve_user_beats_bundled_but_loses_to_ul() -> None:
    idx = _idx({
        "kicad_bundled": ["X"],
        "user":          ["X"],
        "ul_on_disk":    ["X"],
    })
    spec = FootprintSpec("0603")     # any spec — we'll force the candidate
    r = resolve(spec, idx, extra_candidates=["X"])
    assert r.entry is not None
    assert r.entry.source == "ul_on_disk"

    # Drop UL — should pick user
    idx2 = _idx({"kicad_bundled": ["X"], "user": ["X"]})
    r2 = resolve(spec, idx2, extra_candidates=["X"])
    assert r2.entry is not None
    assert r2.entry.source == "user"


# --- miss paths ----------------------------------------------------------


def test_resolve_miss_reports_candidates_tried() -> None:
    idx = _idx({"kicad_bundled": ["something_else"]})
    spec = FootprintSpec("SOIC-8", pincount=8, pitch_mm=1.27,
                         body_w_mm=3.9, body_l_mm=4.9)
    r = resolve(spec, idx)
    assert r.entry is None
    assert len(r.candidates_tried) >= 1
    assert "SOIC-8" in r.candidates_tried[0]
    assert "no index hit" in r.reason


def test_resolve_no_dispatch_for_unknown_family() -> None:
    idx = _idx({"kicad_bundled": []})
    spec = FootprintSpec("WEIRD-INVENTED-PACKAGE")
    r = resolve(spec, idx)
    assert r.entry is None
    # No candidate generator → empty candidates, reason mentions family
    assert r.candidates_tried == ()
    assert "no candidate-generator" in r.reason


def test_resolve_extra_candidates_run_first() -> None:
    idx = _idx({"kicad_bundled": [
        "my_custom_stem",
        "SOIC-8_3.9x4.9mm_P1.27mm",
    ]})
    spec = FootprintSpec("SOIC-8", pincount=8, pitch_mm=1.27,
                         body_w_mm=3.9, body_l_mm=4.9)
    r = resolve(spec, idx, extra_candidates=["my_custom_stem"])
    assert r.entry is not None
    assert r.entry.stem == "my_custom_stem"


# --- live bundled-tree integration (skipped when KiCad not installed) ----


_BUNDLED = detect_kicad_3dmodel_dir()
_BUNDLED_AVAILABLE = pytest.mark.skipif(
    _BUNDLED is None,
    reason="no bundled KiCad 3D models found (set KICAD_3DMODEL_DIR or install KiCad)",
)


@_BUNDLED_AVAILABLE
def test_live_bundled_coverage_on_solar_charger_families() -> None:
    """Sanity check against the real bundled tree — every footprint family
    solar_charger actually uses must resolve."""
    idx = build_index(kicad_3dmodel_dir=_BUNDLED, use_cache=False)
    cases = [
        FootprintSpec("0402"),
        FootprintSpec("0603"),
        FootprintSpec("SOIC-8", pincount=8, pitch_mm=1.27, body_w_mm=3.9, body_l_mm=4.9),
        FootprintSpec("SOT-23-5", pincount=5),
        FootprintSpec("SOT-23-6", pincount=6),
        FootprintSpec("TO-220-3", pincount=3),
        FootprintSpec("BGA-100", pincount=100, pitch_mm=0.8,
                      body_w_mm=9.0, body_l_mm=9.0, bga_rows=10, bga_cols=10),
    ]
    misses = [s for s in cases if resolve(s, idx).entry is None]
    assert not misses, f"unexpected misses: {misses}"
