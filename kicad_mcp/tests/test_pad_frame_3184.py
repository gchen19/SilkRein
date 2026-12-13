"""SR-3184: dual-row footprint extractions are put in the KiCad frame.

The saved Opus 4.7 extractions in ``tests/datasets/phase_10b`` are the
evidence: SN7400 (rows on ±Y), LM358 (rows on ±Y, numbered the other way) and
SN74LVC245 (+Y up) had every pad right except its frame. These tests rescore
those saved extractions, so they cost nothing and need no API key.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.corpus.score import score_extraction
from kicad_mcp.extraction.extractor import SYSTEM_PROMPT
from kicad_mcp.extraction.models import FootprintExtraction
from kicad_mcp.extraction.pad_frame import (
    find_kicad_transform,
    is_dual_row_family,
    normalize_extraction,
    normalize_extraction_dict,
)

BENCH = Path(__file__).parent / "datasets" / "phase_10b"
#: The May 2026 bench extractions that came back in the wrong frame. The live
#: checkpoints were re-run after SR-3184 (SR-3203) and are in the KiCad frame now,
#: so the wrong-frame inputs are kept here, frozen.
WRONG_FRAME = Path(__file__).parent / "fixtures" / "pad_frame_3184"


def _saved(slug: str, folder: Path | None = None) -> tuple[dict, dict]:
    folder = folder or BENCH / "extraction_checkpoints"
    raw = json.loads((folder / f"{slug}.extraction.json").read_text())
    (gt_path,) = BENCH.glob(f"*/{slug}/groundtruth.json")
    return raw.get("extraction", raw), json.loads(gt_path.read_text())


@pytest.mark.parametrize("slug", ["SN7400_DIP14", "LM358_SOIC8", "SN74LVC245_TSSOP20"])
def test_saved_wrong_frame_extractions_score_full_geometry_once_normalized(slug):
    extraction, gt = _saved(slug, WRONG_FRAME)
    before = score_extraction(gt, extraction, part_slug=slug)
    fixed, note = normalize_extraction_dict(extraction)
    after = score_extraction(gt, fixed, part_slug=slug)
    assert before.geometric_pass_rate < 0.8    # the bug is present in the saved run
    assert note and "SR-3184" not in note
    assert after.geometric_pass_rate == 1.0
    assert after.passed


@pytest.mark.parametrize("slug", ["NE555_DIP8", "MMBT3904_SOT23", "2N3904_TO92"])
def test_extractions_already_right_or_not_dual_row_are_untouched(slug):
    extraction, _ = _saved(slug)
    fixed, note = normalize_extraction_dict(extraction)
    assert note is None
    assert fixed is extraction


def _dual_row(n: int, pitch: float = 1.27, row_x: float = 2.7) -> list[dict]:
    """A KiCad-frame DIP-numbered package: pins down -X, back up +X."""
    half = n // 2
    top = -(half - 1) * pitch / 2
    left = [{"number": str(i + 1), "position_mm": [-row_x, top + i * pitch],
             "size_mm": [1.55, 0.6]} for i in range(half)]
    right = [{"number": str(half + i + 1),
              "position_mm": [row_x, top + (half - 1 - i) * pitch],
              "size_mm": [1.55, 0.6]} for i in range(half)]
    return left + right


@pytest.mark.parametrize("xform", [
    lambda x, y: (-x, y), lambda x, y: (x, -y), lambda x, y: (-x, -y),
    lambda x, y: (y, x), lambda x, y: (-y, x), lambda x, y: (y, -x), lambda x, y: (-y, -x),
])
def test_every_rotation_and_mirror_comes_back_to_the_kicad_frame(xform):
    want = _dual_row(14)
    broken = [{**p, "position_mm": list(xform(*p["position_mm"])),
               "size_mm": p["size_mm"][::-1]} for p in want]
    fixed, note = normalize_extraction_dict({"package_family": "SOIC-14", "pads": broken,
                                             "notes": "kept"})
    assert note is not None
    assert fixed["notes"].startswith("kept | ")
    for got, exp in zip(fixed["pads"], want, strict=True):
        assert got["position_mm"] == pytest.approx(exp["position_mm"])
        assert got["size_mm"] == exp["size_mm"]     # long side along X


def test_header_numbered_across_rows_is_not_touched():
    # a 2x5 pin header numbers 1-2 across, then down: not a DIP numbering
    pads = [{"number": str(2 * r + c + 1), "position_mm": [c * 2.54, r * 2.54],
             "size_mm": [1.7, 1.7]} for r in range(5) for c in range(2)]
    assert find_kicad_transform(pads) is None
    assert normalize_extraction_dict({"package_family": "PDIP-10", "pads": pads})[1] is None


def test_non_numeric_or_odd_pads_are_not_touched():
    assert find_kicad_transform([{"number": "A1", "position_mm": [0, 0]}]) is None
    odd = _dual_row(8)[:7]
    assert find_kicad_transform(odd) is None


def test_exposed_pad_moves_with_the_pads():
    want = _dual_row(8)
    broken = [{**p, "position_mm": [p["position_mm"][1], p["position_mm"][0]]} for p in want]
    fixed, _ = normalize_extraction_dict({
        "package_family": "DFN-8", "pads": broken,
        "exposed_pad": {"position_mm": [0.2, 0.0], "size_mm": [3.0, 1.6]}})
    assert fixed["exposed_pad"]["position_mm"] == pytest.approx([0.0, 0.2])
    assert fixed["exposed_pad"]["size_mm"] == [3.0, 1.6]


def test_pydantic_wrapper_round_trips():
    extraction, _ = _saved("SN7400_DIP14")
    model = FootprintExtraction.model_validate(extraction)
    fixed = normalize_extraction(model)
    assert isinstance(fixed, FootprintExtraction)
    assert fixed.pads[0].position_mm == pytest.approx([-3.81, -7.62])
    same, _ = _saved("NE555_DIP8")
    model = FootprintExtraction.model_validate(same)
    assert normalize_extraction(model) is model


def test_prompt_states_the_kicad_frame_not_x_along_the_length():
    assert "X along the length" not in SYSTEM_PROMPT
    assert "+Y DOWN" in SYSTEM_PROMPT
    assert "rows sit on -X and +X" in SYSTEM_PROMPT


def test_sot23_6_with_rows_on_y_is_not_rotated():
    # same geometry as a DIP-6 turned 90 degrees, but a SOT-23-6 keeps its rows on ±Y
    pads = [{"number": str(i + 1), "position_mm": [x, 1.1], "size_mm": [0.6, 0.7]}
            for i, x in enumerate((-0.95, 0.0, 0.95))]
    pads += [{"number": str(i + 4), "position_mm": [x, -1.1], "size_mm": [0.6, 0.7]}
             for i, x in enumerate((0.95, 0.0, -0.95))]
    assert find_kicad_transform(pads) is not None      # geometry alone would rotate it
    for family in ("SOT-23-6", "SC-70-6", "SOT-363", None, ""):
        fixed, note = normalize_extraction_dict({"package_family": family, "pads": pads})
        assert note is None
        assert fixed["pads"] == pads


@pytest.mark.parametrize(("family", "dual"), [
    ("PDIP-14", True), ("DIP-8", True), ("SOIC-8", True), ("SO-8", True),
    ("TSSOP-20", True), ("MSOP-10", True), ("VSSOP-8", True), ("WSON-6", True),
    ("DFN-8", True), ("TDFN-10", True), ("SOT-23-6", False), ("SC-70", False),
    ("TO-92-3", False), ("QFN-32", False), ("TQFP-44", False), ("BGA-256", False),
    (None, False),
])
def test_dual_row_family(family, dual):
    assert is_dual_row_family(family) is dual
