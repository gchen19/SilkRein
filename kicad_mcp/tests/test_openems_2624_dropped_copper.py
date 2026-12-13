"""SR-2624 — the SR-767 gate and the copper openEMS discards.

Measured on the round-5 boards (SR-2539) with a 50-timestep run of the gate's
own recipe: every board carrying the L match lost one ``metal_RF_ANT``
LinPoly, and deleting the series part's antenna-side pad — which lies wholly
inside the feed strip — was the one edit that made the warning go (deleting
the shunt's pad left it). The pad owned no cell, so the solve WAS of the
board's copper; the warning meant nothing, and it masked the one that means a
radiator went missing. With the fix the exporter does not draw such a pad but
keeps its edges: the engine reported the same grid (234×190×71 and
182×223×66) and the same CFL timestep (7.91564e-14 s, 1.00693e-13 s) with no
dropped primitive on either board.

The fixtures are the round-5 B (Wi-Fi 5, shunt at the antenna) and E (LoRa,
shunt at the source) boards as the synthesizer emitted them.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.openems.antenna_gate import _dropped_copper
from kicad_mcp.openems.export_geometry import _rect_inside_polygon
from kicad_mcp.openems.ifa_lumped_match import behind_plane_nets
from tests.conftest import requires_openems_bindings

requires_openems = requires_openems_bindings

FIX = Path(__file__).parent / "fixtures" / "openems_2624"
B_BOARD = FIX / "wifi5_matched.kicad_pcb"
E_BOARD = FIX / "lora_matched.kicad_pcb"


# --- the containment test the exporter uses ---------------------------------

def test_a_rect_inside_a_rect_counts_boundary_contact_as_inside():
    strip = ([2.496755, 4.323645, 4.323645, 2.496755], [15.0, 15.0, 30.0, 30.0])
    # round-5 B's C1 pad 2: its lower edge is ON the strip's lower edge
    assert _rect_inside_polygon(3.1102, 15.0, 3.7102, 15.6, *strip)
    # round-5 B's L1 pad 1 hangs 0.2 mm past the strip's right edge
    assert not _rect_inside_polygon(3.923645, 15.6, 4.523645, 16.2, *strip)


def test_a_notch_between_the_corners_is_not_containment():
    # A U whose slot (x 4..6, y 2..10) runs through the middle of the rect.
    u = ([0, 10, 10, 6, 6, 4, 4, 0], [0, 0, 10, 10, 2, 2, 10, 10])
    assert not _rect_inside_polygon(1, 3, 9, 5, *u)   # every corner is inside
    assert _rect_inside_polygon(1, 3, 3, 5, *u)       # the left arm alone
    assert not _rect_inside_polygon(1, 3, 3, 5, [0, 10], [0, 0])  # not a polygon


# --- which nets sit behind the match's reference plane ----------------------

def test_behind_plane_nets_is_the_source_side_net():
    assert behind_plane_nets(B_BOARD, "AE1") == ["RF_IN"]
    assert behind_plane_nets(E_BOARD, "AE1") == ["RF_IN"]
    assert behind_plane_nets(B_BOARD, "AE9") == []


# --- what the gate does with a dropped primitive ----------------------------

def _health(*dropped):
    return {"healthy": True, "dropped_primitives": list(dropped)}


def test_no_drop_says_nothing():
    assert _dropped_copper(_health(), B_BOARD, "AE1", matched=True) == ([], [])
    assert _dropped_copper({}, B_BOARD, "AE1", matched=False) == ([], [])


def test_dropped_radiator_copper_voids_the_verdict_as_a_rig_reason():
    from kicad_mcp.openems.antenna_gate import _RIG_REASON_MARKS
    reasons, notes = _dropped_copper(_health("metal_RF_ANT (LinPoly)"), B_BOARD, "AE1",
                                     matched=True)
    assert len(reasons) == 1 and notes == []
    assert "metal_RF_ANT (LinPoly)" in reasons[0]
    # the gate's refused_on reads "rig" off these marks: the board is not
    # detuned, the measurement is void
    assert any(mark in reasons[0] for mark in _RIG_REASON_MARKS)


def test_copper_behind_a_matched_boards_plane_is_recorded_not_refused():
    reasons, notes = _dropped_copper(
        _health("metal_RF_IN (LinPoly)", "metal_RF_ANT (LinPoly)"), E_BOARD, "AE1",
        matched=True)
    assert len(reasons) == 1 and "metal_RF_ANT" in reasons[0] and "RF_IN" not in reasons[0]
    assert len(notes) == 1 and "metal_RF_IN (LinPoly)" in notes[0]
    # graded bare, nothing is cascaded, so the same copper IS the measurement
    reasons, notes = _dropped_copper(_health("metal_RF_IN (LinPoly)"), E_BOARD, "AE1",
                                     matched=False)
    assert len(reasons) == 1 and notes == []


# --- the exporter stops producing the benign drop ---------------------------

@requires_openems
@pytest.mark.parametrize("board, covered", [(B_BOARD, 1), (E_BOARD, 1)])
def test_a_pad_inside_the_feed_strip_is_not_drawn_but_its_edges_stay(board, covered):
    from kicad_mcp.openems import export_to_csxcad
    m = export_to_csxcad(board, draw_pads=True)
    assert m.summary["pads_covered"] == covered
    # the series part's antenna-side pad is the covered one; its corners are
    # still mesh hints, so the grid the engine builds does not move
    if board == B_BOARD:
        assert {3.1102, 3.7102} <= {round(x, 4) for x in m.metal_edges_x}
        assert {15.0, 15.6} <= {round(y, 4) for y in m.metal_edges_y}
    rf_ant = [p for p in m.csx.GetAllProperties() if p.GetName() == "metal_RF_ANT"]
    assert rf_ant, "the antenna net still has its own copper"
