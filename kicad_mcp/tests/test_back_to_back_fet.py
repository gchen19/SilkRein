"""back_to_back_fet_switch motif — recognizer (Tier-B, research note #9).

The STRICT fingerprint is same-channel FETs + common source/drain + gates tied.
These tests pin that the detector fires on the switch and stays a NO-OP on every
other transistor fixture (including the current mirror, the closest cousin).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import _back_to_back_fet_pair

_FX = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"


def _circuit_parts(fx):
    spec = json.loads((_FX / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    return circuit, {p.ref: p for p in circuit.parts}


def test_detects_the_back_to_back_pair():
    if not (_FX / "back_to_back_fet" / "spec.json").exists():
        pytest.skip("corpus not available")
    circuit, parts = _circuit_parts("back_to_back_fet")
    assert _back_to_back_fet_pair(circuit, parts) == ("Q1", "Q2")


@pytest.mark.parametrize("fx", [
    "bjt_current_mirror",      # bases tied but diode-connected, separate paths
    "current_source",
    "push_pull_output",        # complementary, opposite channel
    "common_source_amp",
    "source_follower",
    "level_shifter",
    "mosfet_low_side_switch",
    "mosfet_high_side_switch",
    "mosfet_gate_drive",
])
def test_no_false_positive_on_other_transistor_fixtures(fx):
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    circuit, parts = _circuit_parts(fx)
    assert _back_to_back_fet_pair(circuit, parts) is None
