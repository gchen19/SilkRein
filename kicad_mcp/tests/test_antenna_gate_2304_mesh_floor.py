"""SR-2304: the SR-767 gate warns when its CFL floor is a large share of the
radiator's narrowest trace.

The board is brief D's 14-limb fold (0.5 mm trace) whose verdict the issue
found flipping: at ``min_gap_mm`` 0.25 with a 0.5 mm cell the gate covered 0 %
of 698-960 MHz; at the 0.10 default it covered 33-40 % at either cell. The
ladder is recorded on SR-2304.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.antenna_rules import (
    _narrowest_rectangle,
    antenna_keepout_report,
)
from kicad_mcp.openems import antenna_gate as gate_mod
from kicad_mcp.openems.antenna_gate import (
    MESH_FLOOR_MAX_FRACTION,
    antenna_gate,
    mesh_floor_check,
)

BOARD = (Path(__file__).resolve().parents[2] / "evals" / "examples"
         / "antenna_ifa_lte_low" / "20261027_032652Z_default_091b7cc8_799xy5jr"
         / "workdir" / "lte_low_ifa.kicad_pcb")
PORT = {"at": [10.0826, 40], "width_mm": 2.949273, "axis": "x"}


def test_the_radiators_narrowest_trace_is_read_off_the_board():
    geo = antenna_keepout_report(BOARD, antenna_ref="AE1")["geometry"]
    assert geo["radiator_min_feature_mm"] == pytest.approx(0.5)


def test_only_axis_aligned_rectangles_count():
    rect = [(0, 0), (3, 0), (3, 0.4), (0, 0.4)]
    closed = [*rect, rect[0]]
    tri = [(0, 0), (0.1, 0), (0, 5)]
    assert _narrowest_rectangle([rect]) == pytest.approx(0.4)
    assert _narrowest_rectangle([closed]) == pytest.approx(0.4)
    assert _narrowest_rectangle([tri]) is None
    assert _narrowest_rectangle([]) is None


@pytest.mark.parametrize("floor, warns", [
    (0.10, False),   # the default: 20 % of 0.5 mm, the verdict reproduces
    (0.125, False),  # exactly the limit
    (0.25, True),    # 50 %: the floor that flipped D's verdict
])
def test_the_floor_is_graded_against_the_trace(floor, warns):
    r = mesh_floor_check(floor, 0.5)
    assert r["checked"] is True
    assert r["fraction"] == pytest.approx(floor / 0.5, abs=1e-3)
    assert (r["warning"] is not None) is warns
    if warns:
        assert "SR-2304" not in r["warning"]
        assert f"{MESH_FLOOR_MAX_FRACTION * 0.5:.3g}" in r["warning"]


def test_an_unknown_trace_is_reported_unchecked_not_passed():
    r = mesh_floor_check(0.25, None)
    assert r["checked"] is False and r["warning"] is None


def _stop_before_the_solve(monkeypatch):
    def fake(*a, **k):
        return {"ok": False, "error": "stopped by test"}, {
            "control": {"passed": True, "note": ""}}
    monkeypatch.setattr(gate_mod, "_solve_within_budget", fake)


def test_the_gate_carries_the_warning_for_an_explicit_coarse_floor(monkeypatch):
    _stop_before_the_solve(monkeypatch)
    rep = antenna_gate(BOARD, antenna_ref="AE1", f0_hz=829e6,
                       band_hz=[698e6, 960e6], s11_max_db=-6, port=PORT,
                       write_verdict=False, min_gap_mm=0.25)
    assert rep["mesh_floor"]["checked"] is True
    assert rep["mesh_floor"]["fraction"] == pytest.approx(0.5)
    assert any("Use min_gap_mm <=" in w and "SR-2304" not in w for w in rep["warnings"])


def test_the_gate_default_floor_is_silent_on_this_board(monkeypatch):
    _stop_before_the_solve(monkeypatch)
    rep = antenna_gate(BOARD, antenna_ref="AE1", f0_hz=829e6,
                       band_hz=[698e6, 960e6], s11_max_db=-6, port=PORT,
                       write_verdict=False)
    assert rep["mesh_floor"]["warning"] is None
    assert not any("SR-2304" in w for w in rep["warnings"])
