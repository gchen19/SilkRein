"""SR-1550 — a driver PWR_FLAG anchored on a chip PIN goes past the net's label.

The SR-1092 completeness pass injects a flag for a net that needs a driver but
has no rail glyph (``power_in`` pins, zero ``power_out``, a name the rail table
does not know — VBUS, +VSYS, +3V0 …). It anchors the flag on the pin tip, and
the legacy stub then went +X blind: on a left-facing pin that is the pin trunk
at the body edge (``power_glyph_on_body``), on a right-facing pin it is the
label's own anchor inside a wired pin column (``wire_over_power_glyph``).
solar_charger's charger sheet shipped three of those LETHALs.

The flag now rides the net's own label stub, past the text, diamond along the
row::

    body ]──pin──────+3V0──────◇
"""
from __future__ import annotations


import pytest

from kicad_mcp.authoring.sch.power_symbols import (
    find_pwr_flag_position_past_label,
    pwr_flag_glyph_bbox,
)

GRID = 1.27
TIP = (100.0, 50.0)
LEFT = (-1.0, 0.0)
LABEL = ("+3V0", (TIP[0] - 3 * 2.54, TIP[1]), 180)   # 7.62 mm stub, text -X


def _place(**kw):
    args = {"labels": [LABEL], "hard_bboxes": [], "wire_segments": [],
            "point_obstacles": [], "grid": GRID}
    args.update(kw)
    return find_pwr_flag_position_past_label("+3V0", TIP, LEFT, **args)


def test_flag_lands_past_the_label_text_along_the_row():
    pos, rot, wire_from = _place()
    anchor = LABEL[1]
    assert wire_from == anchor
    # Past the text: ``len("+3V0") * 1.27 * 0.85 + 1.0`` = 5.3 mm -> 5 grid.
    assert pos == (pytest.approx(anchor[0] - 5 * GRID), anchor[1])
    assert rot == 90, "the diamond continues the row (extends -X)"
    # And the glyph really is clear of the text.
    text = (anchor[0] - 4 * 1.27 * 0.85, anchor[1] - 1.4, anchor[0], anchor[1] + 0.3)
    bb = pwr_flag_glyph_bbox(pos, rot)
    assert bb[2] <= text[0] + 0.01


def test_a_wired_pin_gets_the_flag_two_grids_out_from_the_tip():
    # No label of this net on the stub: the pin tip is the wire start.
    for labels in ([], [("+3V0", (TIP[0] - 5.0, TIP[1] + 2.54), 180)],
                   [("VBUS", LABEL[1], 180)]):
        pos, rot, wire_from = _place(labels=labels)
        assert wire_from == TIP
        assert pos == (pytest.approx(TIP[0] - 2 * GRID), TIP[1])
        assert rot == 90


def test_a_body_past_the_text_pushes_the_flag_out_or_turns_it():
    anchor = LABEL[1]
    first = (anchor[0] - 5 * GRID, anchor[1])
    blocker = pwr_flag_glyph_bbox(first, 90)          # exactly where it would go
    res = _place(hard_bboxes=[blocker])
    assert res is not None
    pos, rot, _ = res
    assert not _overlaps(pwr_flag_glyph_bbox(pos, rot), blocker)


def test_a_foreign_wire_through_the_diamond_is_rejected():
    anchor = LABEL[1]
    first = (anchor[0] - 5 * GRID, anchor[1])
    x = first[0] - 1.5                                 # vertical wire through the diamond
    res = _place(wire_segments=[((x, anchor[1] - 6), (x, anchor[1] + 6))])
    assert res is not None
    pos, rot, _ = res
    bb = pwr_flag_glyph_bbox(pos, rot)
    assert not (bb[0] < x < bb[2] and bb[1] < anchor[1] < bb[3])
    # The net's OWN stub (colinear with the ray) is not a crossing.
    own = ((TIP[0], TIP[1]), (anchor[0] - 20.0, anchor[1]))
    assert _place(wire_segments=[own]) == _place()


def test_the_extension_wire_may_not_thread_a_pin_tip():
    anchor = LABEL[1]
    foreign_tip = (anchor[0] - 2 * GRID, anchor[1])   # on the row, past the label
    res = _place(point_obstacles=[foreign_tip])
    assert res is None, "no candidate on this row is legal — the caller keeps its fallback"


def _overlaps(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


# --- end to end on the SR-319 / SR-1092 fixture through the legacy engine --------

_SPEC = {
    "parts": [
        {"ref": "U1", "value": "AP2112K-3.3", "footprint": "SOT-23-5",
         "symbol": "Regulator_Linear:AP2112K-3.3"},
        {"ref": "U3", "value": "AP2112K-3.3", "footprint": "SOT-23-5",
         "symbol": "Regulator_Linear:AP2112K-3.3"},
        {"ref": "FB1", "value": "FerriteBead", "footprint": "0603",
         "symbol": "Device:FerriteBead"},
        {"ref": "C1", "value": "10uF", "footprint": "0805", "symbol": "Device:C"},
        {"ref": "C2", "value": "1uF", "footprint": "0402", "symbol": "Device:C"},
        {"ref": "C3", "value": "1uF", "footprint": "0402", "symbol": "Device:C"},
    ],
    "nets": [
        {"name": "VBUS", "nodes": [["U1", "1"], ["C1", "1"]]},
        {"name": "+3V3", "nodes": [["U1", "5"], ["FB1", "1"], ["C2", "1"]]},
        {"name": "+3V3A", "nodes": [["FB1", "2"], ["U3", "1"], ["C3", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["U3", "2"], ["C1", "2"],
                                  ["C2", "2"], ["C3", "2"]]},
    ],
}


