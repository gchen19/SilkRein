"""Tests for kicad_mcp.extraction.circuit_score (Phase 11 M3).

Validates the net-graph scorer: self-score is perfect, perturbations
degrade the right axis, and connectivity is name-agnostic (the headline
property — a renamed net must not cost connectivity points).
"""
from __future__ import annotations

import copy
import glob
import json
import os

import pytest

from kicad_mcp.extraction.circuit_score import (
    normalize_value, score_circuit, values_match,
)


CORPUS = os.path.join(os.path.dirname(__file__), "datasets", "phase_11")


# --- value normalization ---------------------------------------------------


@pytest.mark.parametrize("a,b", [
    ("10uF", "10 µF"),
    ("0.1uF", "100nF"),
    ("49.9k", "49900"),
    ("2.2uH", "2.2 uH"),
    ("1M", "1000k"),
    ("470", "470R"),
    ("Schottky", "schottky"),
])
def test_values_match_equivalent(a, b):
    assert values_match(a, b)


@pytest.mark.parametrize("a,b", [
    ("10uF", "22uF"),
    ("10uF", "10uH"),   # capacitance vs inductance — kind mismatch
    ("49.9k", "50k"),   # > 5% apart... actually 0.2% — see next test
    ("LED", "Schottky"),
])
def test_values_no_match(a, b):
    if (a, b) == ("49.9k", "50k"):
        # 49.9k vs 50k is within 5% -> they DO match; assert that instead.
        assert values_match(a, b)
        return
    assert not values_match(a, b)


def test_value_tolerance():
    assert values_match("49.9k", "49.9k")
    assert values_match("100uF", "104uF")        # 4% -> within tol
    assert not values_match("100uF", "120uF")    # 20% -> out


def test_unparseable_value_falls_back_to_string_eq():
    assert values_match("per_vset_table", "per_vset_table")
    assert not values_match("per_vset_table", "10k")


# --- small synthetic circuits ----------------------------------------------


def _boost_gt() -> dict:
    return {
        "parts": [
            {"ref": "U1", "type": "MT3608", "value": None},
            {"ref": "L1", "type": "inductor", "value": "4.7uH"},
            {"ref": "C1", "type": "capacitor", "value": "22uF"},
            {"ref": "R1", "type": "resistor", "value": "190k"},
            {"ref": "R2", "type": "resistor", "value": "10k"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "IN"], ["L1", "1"], ["C1", "1"]]},
            {"name": "SW", "nodes": [["U1", "SW"], ["L1", "2"]]},
            {"name": "FB", "nodes": [["U1", "FB"], ["R1", "2"], ["R2", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "GND"], ["C1", "2"], ["R2", "2"]]},
        ],
        "recommended_values": {"L1": "4.7uH", "C1": "22uF", "R1": "190k", "R2": "10k"},
        "design_dependent_values": ["R1", "R2"],
    }


def test_self_score_is_perfect():
    gt = _boost_gt()
    s = score_circuit(gt, gt)
    assert s["score"] == 1.0
    assert s["connectivity"]["f1"] == 1.0
    assert s["parts"]["f1"] == 1.0
    assert s["values"]["accuracy"] == 1.0


def test_connectivity_is_name_agnostic():
    """Renaming every net must NOT cost connectivity points — only the
    co-net pin pairs matter, not the labels."""
    gt = _boost_gt()
    ex = copy.deepcopy(gt)
    for i, net in enumerate(ex["nets"]):
        net["name"] = f"NET{i}"
    s = score_circuit(gt, ex)
    assert s["connectivity"]["f1"] == 1.0


def test_missing_node_drops_connectivity_recall():
    gt = _boost_gt()
    ex = copy.deepcopy(gt)
    # Drop C1 from the VIN net -> loses the VIN co-net edges touching C1.1.
    ex["nets"][0]["nodes"] = [["U1", "IN"], ["L1", "1"]]
    s = score_circuit(gt, ex)
    assert s["connectivity"]["recall"] < 1.0
    assert s["connectivity"]["f1"] < 1.0


def test_wrong_connection_drops_precision():
    gt = _boost_gt()
    ex = copy.deepcopy(gt)
    # Add a phantom pin into SW that isn't in GT -> false-positive edges.
    ex["nets"][1]["nodes"].append(["C1", "1"])
    s = score_circuit(gt, ex)
    assert s["connectivity"]["precision"] < 1.0


def test_phantom_part_drops_part_precision():
    gt = _boost_gt()
    ex = copy.deepcopy(gt)
    ex["parts"].append({"ref": "D9", "type": "diode", "value": "Schottky"})
    s = score_circuit(gt, ex)
    assert s["parts"]["precision"] < 1.0
    assert s["parts"]["recall"] == 1.0  # all GT parts still present


def test_wrong_value_drops_value_accuracy():
    gt = _boost_gt()
    ex = copy.deepcopy(gt)
    ex["recommended_values"] = dict(gt["recommended_values"])
    ex["recommended_values"]["C1"] = "1uF"   # wrong (GT 22uF, not design-dep)
    s = score_circuit(gt, ex)
    assert s["values"]["accuracy"] < 1.0


def test_design_dependent_values_not_scored():
    """R1/R2 are design-dependent -> a different divider value must NOT
    lower the value score."""
    gt = _boost_gt()
    ex = copy.deepcopy(gt)
    ex["recommended_values"] = dict(gt["recommended_values"])
    ex["recommended_values"]["R1"] = "47k"   # different but design-dependent
    ex["recommended_values"]["R2"] = "5k"
    s = score_circuit(gt, ex)
    assert s["values"]["accuracy"] == 1.0
    assert s["values"]["design_dependent_skipped"] == 2


def test_missing_net_reported_unmatched():
    gt = _boost_gt()
    ex = copy.deepcopy(gt)
    ex["nets"] = [n for n in ex["nets"] if n["name"] != "FB"]
    s = score_circuit(gt, ex)
    assert "FB" in s["nets"]["unmatched_gt"]


# --- corpus-wide self-score (scorer calibration guard) ---------------------


def test_all_ground_truths_self_score_perfect():
    files = sorted(glob.glob(os.path.join(CORPUS, "*", "*", "ground_truth.json")))
    assert files, "no ground_truth.json files found"
    for f in files:
        gt = json.load(open(f))
        s = score_circuit(gt, gt)
        assert s["score"] == 1.0, f"{f} self-score {s['score']} != 1.0"
