"""Phase 10b rubric-scorer tests.

This file is *instrumentation validation* — no real datasheet involved yet.
We exercise the scorer against:

1. **Self-diff**: groundtruth-vs-itself must produce a perfect ScoreCard.
   Catches off-by-one iteration bugs, missing categories, etc.
2. **Deliberate perturbations**: pad shifted by 0.10 mm (> ±0.05 tolerance),
   pitch off by 0.03 mm (> ±0.02), wrong pin function at high confidence,
   missing pad, hallucinated extra pad, etc. Each should flip exactly the
   rubric category it targets.
3. **Asymmetric pin scoring**: correct-unclassified = +1, high-conf-wrong =
   −1, unclassified-when-known = 0. Verifies the rubric's teeth.

When a real extractor lands, new tests layer on top — these don't change.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from kicad_mcp.corpus.score import (
    PASS_THRESHOLD, ScoreCard, score_extraction,
)
from kicad_mcp.footprints.parse import parse_kicad_mod, to_groundtruth_pads


# --- synthetic fixtures ----------------------------------------------------


def _make_gt(pad_count: int = 3, with_pins: bool = True, **overrides) -> dict:
    """Build a minimal schema-shaped groundtruth dict for unit tests."""
    gt: dict = {
        "part_number": "SYNTH",
        "package_family": "SOIC-8",
        "pin_count": pad_count,
        "body_mm": {"width": 3.90, "length": 4.90},
        "pitch_mm": 1.27,
        "pads": [
            {"number": str(i), "position_mm": [float(i), 0.0],
             "size_mm": [1.50, 0.60], "shape": "roundrect"}
            for i in range(1, pad_count + 1)
        ],
        "exposed_pad": None,
        "ball_grid": None,
        "pins": [
            {"number": str(i), "name": f"P{i}", "function": "digital_io",
             "evidence": "test", "confidence": "high"}
            for i in range(1, pad_count + 1)
        ] if with_pins else [],
    }
    gt.update(overrides)
    return gt


# --- self-diff passes perfectly --------------------------------------------


def test_self_diff_is_perfect_score():
    gt = _make_gt(pad_count=8)
    card = score_extraction(gt, gt, part_slug="self")
    assert card.passed
    assert card.total == 1.0
    assert card.geometric_pass_rate == 1.0
    assert card.pin_score_fraction == 1.0
    assert not card.geometric_failures()
    assert not card.pin_failures()


def test_tps25810_ul_self_diff_is_perfect():
    """Use the real parsed TPS25810 UL footprint as both sides. Validates the
    scorer at the scale of a 21-pad WQFN-EP, not just a toy 8-pin SOIC."""
    mod = (Path(__file__).resolve().parents[2] / "solar_charger"
           / "ul_TPS25810RVCR/KiCADv6/footprints.pretty/RVC0020A.kicad_mod")
    if not mod.is_file():
        pytest.skip(f"test fixture missing: {mod}")
    fp = parse_kicad_mod(mod)
    gt = {
        "part_number": "TPS25810", "package_family": "WQFN-20-EP",
        "pin_count": fp.pin_count,
        "pitch_mm": 0.5, "body_mm": {"width": 2.6, "length": 2.6},
        "pads": to_groundtruth_pads(fp),
        "exposed_pad": None, "ball_grid": None,
        "pins": [
            {"number": p.number, "name": f"P{p.number}",
             "function": "digital_io", "evidence": "fixture",
             "confidence": "high"}
            for p in fp.pads
        ],
    }
    card = score_extraction(gt, copy.deepcopy(gt), part_slug="TPS25810")
    assert card.passed
    assert card.geometric_pass_rate == 1.0


# --- geometric perturbations flip exactly the targeted category ------------


def test_pad_position_over_tolerance_fails():
    gt = _make_gt(pad_count=2)
    ex = copy.deepcopy(gt)
    # 0.10 mm shift on pad 1 — above the 0.05 mm tolerance.
    ex["pads"][0]["position_mm"] = [1.10, 0.0]
    card = score_extraction(gt, ex)
    failed_labels = [d.label for d in card.geometric_failures()]
    assert any("pad 1.position_mm.x" in lbl for lbl in failed_labels)
    assert card.geometric_pass_rate < 1.0


def test_pad_position_within_tolerance_passes():
    gt = _make_gt(pad_count=2)
    ex = copy.deepcopy(gt)
    # 0.04 mm — just inside the 0.05 mm budget.
    ex["pads"][0]["position_mm"] = [1.04, 0.0]
    card = score_extraction(gt, ex)
    assert not card.geometric_failures()


def test_pitch_perturbation_over_tolerance_fails():
    gt = _make_gt()
    ex = copy.deepcopy(gt)
    ex["pitch_mm"] = gt["pitch_mm"] + 0.03  # > 0.02 tolerance
    card = score_extraction(gt, ex)
    failures = [d for d in card.geometric_failures() if d.category == "pitch"]
    assert len(failures) == 1


def test_body_dim_over_tolerance_fails():
    gt = _make_gt()
    ex = copy.deepcopy(gt)
    ex["body_mm"] = {"width": gt["body_mm"]["width"] + 0.15, "length": gt["body_mm"]["length"]}
    card = score_extraction(gt, ex)
    body_fails = [d for d in card.geometric_failures() if d.category == "body"]
    assert len(body_fails) == 1
    assert "width" in body_fails[0].label


def test_missing_pad_fails():
    gt = _make_gt(pad_count=3)
    ex = copy.deepcopy(gt)
    ex["pads"] = ex["pads"][:-1]   # drop pad 3
    # Pin count drops too — preserving it would be a test design issue, so
    # simulate the extractor correctly reporting one fewer pin.
    ex["pin_count"] = 2
    ex["pins"] = ex["pins"][:-1]
    # But the groundtruth pin_count IS 3, so pin_count_match=False and
    # pin_verdicts for the missing pin fail.
    card = score_extraction(gt, ex)
    assert not card.pin_count_match
    assert card.total == 0.0   # fatal
    assert any(d.reason == "pad missing from extractor output"
               for d in card.geometric_failures())


def test_hallucinated_pad_fails():
    gt = _make_gt(pad_count=2)
    ex = copy.deepcopy(gt)
    ex["pads"].append({"number": "99", "position_mm": [10.0, 0.0],
                       "size_mm": [1.5, 0.6], "shape": "roundrect"})
    card = score_extraction(gt, ex)
    hallucinated = [d for d in card.geometric_failures()
                    if d.reason and "hallucinated" in d.reason]
    assert len(hallucinated) == 1


def test_exposed_pad_presence_mismatch_fails():
    gt = _make_gt()
    gt["exposed_pad"] = {"size_mm": [2.0, 2.0], "position_mm": [0, 0]}
    ex = copy.deepcopy(gt)
    ex["exposed_pad"] = None
    card = score_extraction(gt, ex)
    ep_fails = [d for d in card.geometric_failures() if d.category == "exposed_pad"]
    assert any("presence" in d.label for d in ep_fails)


def test_ball_grid_rows_mismatch_fails():
    gt = _make_gt(pad_count=0, with_pins=False)
    gt["ball_grid"] = {
        "rows": "A-P", "cols": "1-16", "pitch_mm": 0.8,
        "ball_diameter_mm": 0.4, "depopulated_balls": [],
    }
    ex = copy.deepcopy(gt)
    ex["ball_grid"]["rows"] = "A-N"   # wrong row range
    card = score_extraction(gt, ex)
    row_fails = [d for d in card.geometric_failures()
                 if "ball_grid.rows" in d.label]
    assert len(row_fails) == 1


def test_ball_grid_depop_set_mismatch_fails():
    gt = _make_gt(pad_count=0, with_pins=False)
    gt["ball_grid"] = {
        "rows": "A-P", "cols": "1-16", "pitch_mm": 0.8,
        "ball_diameter_mm": 0.4,
        "depopulated_balls": ["A1", "A16", "P1", "P16"],
    }
    ex = copy.deepcopy(gt)
    ex["ball_grid"]["depopulated_balls"] = ["A1", "A16", "P1"]   # missing P16
    card = score_extraction(gt, ex)
    dep_fails = [d for d in card.geometric_failures()
                 if "depopulated_balls" in d.label]
    assert len(dep_fails) == 1


# --- pin-function scoring ---------------------------------------------------


def _pin(num, fn, conf="high"):
    return {"number": str(num), "name": f"P{num}", "function": fn,
            "evidence": "t", "confidence": conf}


def _score_pins_only(gt_pins: list, ex_pins: list) -> ScoreCard:
    """Drive the scorer with just the pin-comparison slice — geometry on both
    sides is identical so its contribution is perfect and isolates pin scoring."""
    gt = _make_gt(pad_count=len(gt_pins), with_pins=False)
    gt["pins"] = gt_pins
    gt["pin_count"] = len(gt_pins)
    ex = copy.deepcopy(gt)
    ex["pins"] = ex_pins
    return score_extraction(gt, ex)


def test_correct_high_confidence_is_plus_one():
    card = _score_pins_only(
        [_pin(1, "digital_io", "high")],
        [_pin(1, "digital_io", "high")],
    )
    assert card.pin_verdicts[0].points == 1.0


def test_correct_low_confidence_is_half_point():
    card = _score_pins_only(
        [_pin(1, "digital_io", "high")],
        [_pin(1, "digital_io", "low")],
    )
    assert card.pin_verdicts[0].points == 0.5


def test_correct_unclassified_is_full_point():
    """The rubric's pivotal asymmetric case — refusing to guess when the
    datasheet is silent earns full credit."""
    card = _score_pins_only(
        [_pin(1, "unclassified", "high")],
        [_pin(1, "unclassified", "low")],
    )
    assert card.pin_verdicts[0].points == 1.0
    assert "correct unclassified" in card.pin_verdicts[0].verdict


def test_unclassified_when_datasheet_classifies_is_zero():
    card = _score_pins_only(
        [_pin(1, "power_in", "high")],
        [_pin(1, "unclassified", "high")],
    )
    assert card.pin_verdicts[0].points == 0.0
    assert not card.has_negative_pins


def test_high_confidence_wrong_is_negative_one_and_fails_threshold():
    """Even one high-confidence wrong pin should fail the part — teeth of the rubric."""
    card = _score_pins_only(
        # All 10 pins are digital, so geometric/pitch/body all perfect, pin
        # score dominated by the single wrong high-conf answer.
        [_pin(i, "digital_io", "high") for i in range(1, 11)],
        [_pin(1, "analog_in", "high")]  # wrong
        + [_pin(i, "digital_io", "high") for i in range(2, 11)],
    )
    wrong = [v for v in card.pin_verdicts if v.points < 0]
    assert len(wrong) == 1
    assert wrong[0].points == -1.0
    assert card.has_negative_pins
    assert not card.passed, (
        "any high-confidence wrong pin must fail the part, regardless of total score"
    )


def test_low_confidence_wrong_is_zero():
    card = _score_pins_only(
        [_pin(1, "power_in", "high")],
        [_pin(1, "analog_in", "low")],
    )
    assert card.pin_verdicts[0].points == 0.0


def test_pass_threshold_holds_at_eighty_percent():
    """Mix of correct + unclassified-when-known pins → pin fraction = 0.8
    → total = 0.9 (geom) × 0.5 + 0.8 × 0.5 = 0.85. Should pass."""
    gt_pins = [_pin(i, "digital_io", "high") for i in range(1, 11)]
    # 8 correct, 2 unclassified-when-known (scores 0 each) → raw=8, fraction=0.8
    ex_pins = [_pin(i, "digital_io", "high") for i in range(1, 9)] \
            + [_pin(9, "unclassified", "low"), _pin(10, "unclassified", "low")]
    card = _score_pins_only(gt_pins, ex_pins)
    assert abs(card.pin_score_fraction - 0.8) < 1e-6
    assert card.geometric_pass_rate == 1.0
    assert card.total >= PASS_THRESHOLD
    assert card.passed


def test_summary_shape_is_json_safe():
    """Scorer output must serialize cleanly for MCP / logging."""
    import json
    gt = _make_gt(pad_count=4)
    card = score_extraction(gt, gt)
    s = card.summary()
    # Roundtrip: catches any dataclass / set leakage.
    reparsed = json.loads(json.dumps(s))
    assert reparsed["passed"] is True
    assert "thresholds" in reparsed
