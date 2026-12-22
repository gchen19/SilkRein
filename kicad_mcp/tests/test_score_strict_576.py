"""#576: a card passes only with right copper, and finer pin words are right."""
from __future__ import annotations

import copy

import pytest
from silkroute.parts.corpus import score
from silkroute.parts.corpus.score import score_extraction


def _groundtruth() -> dict:
    pads = [{"number": str(i + 1), "position_mm": [-2.7, -1.905 + 1.27 * i],
             "size_mm": [1.55, 0.6], "shape": "roundrect", "drill_mm": None} for i in range(4)]
    pads += [{"number": str(i + 5), "position_mm": [2.7, 1.905 - 1.27 * i],
              "size_mm": [1.55, 0.6], "shape": "roundrect", "drill_mm": None} for i in range(4)]
    return {"part_number": "X", "package_family": "SOIC-8", "pin_count": 8,
            "body_mm": {"width": 3.9, "length": 4.9}, "pitch_mm": 1.27, "pads": pads,
            "exposed_pad": {"size_mm": [2.4, 3.1], "position_mm": [0.0, 0.0]},
            "pins": [{"number": str(n), "function": "digital_io", "confidence": "high"}
                     for n in range(1, 9)]}


@pytest.fixture
def gt():
    return _groundtruth()


def test_identical_passes(gt):
    assert score_extraction(gt, copy.deepcopy(gt)).passed


def test_one_wrong_pad_fails_a_card_the_average_passes(gt):
    ex = copy.deepcopy(gt)
    ex["pads"][3]["position_mm"][1] += 0.3
    card = score_extraction(gt, ex)
    assert card.total > score.PASS_THRESHOLD
    assert [d.label for d in card.hard_failures] == ["pad 4.position_mm.y"]
    assert not card.passed
    assert card.summary()["hard_failures"] == ["pad 4.position_mm.y"]


def test_wrong_pitch_everywhere_used_to_pass_on_the_pin_names(gt):
    ex = copy.deepcopy(gt)
    ex["pitch_mm"] = 1.0
    for p in ex["pads"]:
        p["position_mm"][1] *= 1.0 / 1.27
    card = score_extraction(gt, ex)
    assert card.total >= score.PASS_THRESHOLD
    assert not card.passed


def test_body_outline_alone_does_not_fail_a_part(gt):
    ex = copy.deepcopy(gt)
    ex["body_mm"]["length"] = 5.2
    card = score_extraction(gt, ex)
    assert len(card.geometric_failures()) == 1
    assert card.passed


def test_exposed_pad_position_is_scored(gt):
    ex = copy.deepcopy(gt)
    ex["exposed_pad"]["position_mm"] = [0.0, 0.5]
    card = score_extraction(gt, ex)
    assert [d.label for d in card.hard_failures] == ["exposed_pad.position.y"]


@pytest.mark.parametrize(("want", "got", "passes"), [
    (1.0, 0.8, True), (0.8, 0.8, True), (1.0, 0.7, False), (1.0, None, False), (None, 0.8, False)])
def test_drill_is_scored(gt, want, got, passes):
    ex = copy.deepcopy(gt)
    gt["pads"][0]["drill_mm"], ex["pads"][0]["drill_mm"] = want, got
    assert score_extraction(gt, ex).passed is passes


def test_another_package_fails_even_without_pads_to_compare(gt):
    gt["pads"], gt["exposed_pad"], gt["pitch_mm"] = [], None, None
    ex = copy.deepcopy(gt)
    ex["package_family"] = "MSOP-8"
    assert [d.category for d in score_extraction(gt, ex).hard_failures] == ["package_family"]
    ex["package_family"] = "SO-8"
    assert score_extraction(gt, ex).passed


def test_two_pads_of_one_number_are_two_pads(gt):
    gt["pads"].append({**gt["pads"][7], "position_mm": [0.0, 3.0]})
    ex = copy.deepcopy(gt)
    ex["pads"].reverse()
    assert score_extraction(gt, ex).passed
    ex["pads"].pop(0)
    assert not score_extraction(gt, ex).passed


@pytest.mark.parametrize(("expected", "actual", "points"), [
    ("digital_io", "digital_in", 1), ("digital_io", "open_drain", 1),
    ("digital_io", "clock_in", 1), ("digital_io", "tri_state", 1),
    ("analog_io", "analog_out", 1), ("analog_io", "passive", 1),
    ("clock", "clock_in", 1), ("reset", "reset_in", 1), ("nc", "reserved", 1),
    ("digital_input", "digital_in", 1),
    ("digital_in", "digital_io", -1), ("digital_io", "analog_in", -1),
    ("analog_io", "digital_in", -1), ("power_in", "power_out", -1),
    ("power_in", "banana", -1), ("unclassified", "digital_in", -1)])
def test_finer_words(expected, actual, points):
    verdict = score._score_pin({"number": "1", "function": expected},
                               {"number": "1", "function": actual, "confidence": "high"})
    assert verdict.points == points
    assert (verdict.expected, verdict.actual) == (expected, actual)
