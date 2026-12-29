"""The kept reference sweeps say what their record says (#641). No solver needed."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[2]
KEPT = REPO / "design" / "antenna_reference_solves_641"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location(
        "openems_641_references", REPO / "kicad_mcp/scripts/openems_641_references.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_crossing_is_named_by_the_slope_of_the_reactance(script):
    f = np.array([1e9, 2e9, 3e9, 4e9])
    got = script.crossings(f, np.array([10 - 10j, 20 + 10j, 40 + 30j, 80 - 10j]))
    assert [(c["kind"], c["f_mhz"], c["r_ohm"]) for c in got] == [
        ("series", 1500.0, 15.0), ("anti", 3750.0, 70.0)]


@pytest.mark.parametrize(("board", "kind", "low", "high"), [
    ("lora", "series", 906.0, 909.9), ("wifi5", "anti", 5636.8, 5663.3)])
def test_the_stated_range_is_the_range_of_the_kept_sweeps(script, board, kind, low, high):
    sweeps = json.loads((KEPT / f"{board}.zin.json").read_text())
    assert set(sweeps) == {n for n, rung in script.RUNGS.items() if rung[0] == board}
    found = []
    for s in sweeps.values():
        z = np.array(s["re"]) + 1j * np.array(s["im"])
        found += [c["f_mhz"] for c in script.crossings(np.array(s["freq_hz"]), z)
                  if c["kind"] == kind]
    assert len(found) == len(sweeps)
    assert low <= min(found) <= max(found) <= high


def test_every_run_decayed_and_no_path_was_kept():
    rows = json.loads((KEPT / "figures.json").read_text())
    assert all(r["healthy"] and r["final_energy_db"] <= -50 for r in rows.values())
    for name in KEPT.glob("*.json"):
        assert "/home" not in name.read_text(), name.name
