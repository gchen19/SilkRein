"""SR-3199 — the Opus 5.5 extraction regression on the Phase 10b bench.

Three scorer/ground-truth fixes and the prompt rules behind them:

* a ``digital_io`` ground-truth pin accepts the more specific
  ``digital_input`` / ``digital_output`` (and nothing coarser the other way);
* a value exactly at the tolerance passes despite float error (1.00 - 0.95);
* the MMBT3904 SOT-23 ground truth is in KiCad's frame, pins 1 and 2 on -X;
* the prompt names the allowed function values and classes discrete
  semiconductor terminals as ``analog_io``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.corpus import score
from kicad_mcp.extraction import extractor

BENCH = Path(__file__).parent / "datasets" / "phase_10b"


def _pin(function, confidence="high", number="1"):
    return {"number": number, "function": function, "confidence": confidence}


@pytest.mark.parametrize("actual", ["digital_input", "digital_output", "digital_io"])
def test_digital_io_accepts_a_direction(actual):
    verdict = score._score_pin(_pin("digital_io"), _pin(actual))
    assert verdict.points == score.PTS_CORRECT_HIGH


def test_a_direction_does_not_accept_digital_io():
    verdict = score._score_pin(_pin("digital_input"), _pin("digital_io"))
    assert verdict.points == score.PTS_WRONG_HIGH_CONF


def test_digital_direction_is_not_analog():
    verdict = score._score_pin(_pin("analog_io"), _pin("digital_input"))
    assert verdict.points == score.PTS_WRONG_HIGH_CONF


def test_value_exactly_at_tolerance_passes():
    assert score._close(1.00, 0.95, 0.05)
    assert not score._close(1.01, 0.95, 0.05)
    d = score._compare_scalar("pad", "w", 0.95, 1.00, 0.05)
    assert d.passed


def test_sot23_ground_truth_is_in_the_kicad_frame():
    gt = json.loads((BENCH / "tier2_smt_jellybean" / "MMBT3904_SOT23" /
                     "groundtruth.json").read_text())
    pads = {p["number"]: p for p in gt["pads"]}
    assert pads["1"]["position_mm"][0] < 0 and pads["2"]["position_mm"][0] < 0
    assert pads["3"]["position_mm"][0] > 0
    assert pads["1"]["position_mm"][1] < pads["2"]["position_mm"][1]
    for p in pads.values():
        w, h = p["size_mm"]
        assert w > h  # a land is longer in X once pins 1,2 sit on -X


def test_kicad_frame_sot23_extraction_gets_full_geometry():
    gt = json.loads((BENCH / "tier2_smt_jellybean" / "MMBT3904_SOT23" /
                     "groundtruth.json").read_text())
    pads = [{"number": n, "position_mm": xy, "size_mm": [1.4, 1.0], "shape": "roundrect"}
            for n, xy in (("1", [-1.1, -0.95]), ("2", [-1.1, 0.95]), ("3", [1.1, 0.0]))]
    ex = {**{k: gt[k] for k in ("part_number", "package_family", "pin_count",
                                "body_mm", "pitch_mm")},
          "pads": pads,
          "pins": [_pin("analog_io", number=n) for n in ("1", "2", "3")]}
    card = score.score_extraction(gt, ex, part_slug="MMBT3904_SOT23")
    assert card.geometric_pass_rate == 1.0
    assert card.summary()["passed"]


def test_prompt_names_function_values_and_discrete_terminals():
    prompt = extractor.SYSTEM_PROMPT
    assert "Use exactly these function values" in prompt
    assert '"digital_input"' in prompt
    assert "BJT emitter/base/collector" in prompt and "analog_io" in prompt
    assert "3-pin SOT-23" in prompt
