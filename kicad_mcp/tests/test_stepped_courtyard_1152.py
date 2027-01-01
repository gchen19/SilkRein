"""#1152: the room beside a radio module's T-shaped courtyard is free to the default placer.

The courtyard is wide over the antenna and narrow beside the pads. The placer read the box
round it, so the module's bypass capacitor landed 16 to 19 mm from its supply pin and a
capacitor put beside the pads counted as an overlap, which KiCad does not report.
"""
from __future__ import annotations

import math
import shutil

import pytest
from silkrein.core.drc import run_drc
from silkrein.layout.authoring.pcb import stepped_shape
from silkrein.layout.authoring.pcb.board_score import score_board

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb.footprint_geom import courtyard_rect_world
from kicad_mcp.authoring.pcb.outline_fit import placement_collisions
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

#: module -> its supply pin and a ground pin
_MODULES = {"ESP32-S3-WROOM-1": ("2", "1"), "ESP32-WROOM-32E": ("2", "1"),
            "ESP32-C3-WROOM-02": ("1", "9")}
_BOARD = (0.0, 0.0, 80.0, 60.0)


def _spec(module="ESP32-C3-WROOM-02", caps=1, **board) -> dict:
    vcc, gnd = _MODULES[module]
    refs = [f"C{i + 1}" for i in range(caps)]
    parts = [{"ref": "U1", "value": module, "footprint": f"RF_Module:{module}"}]
    parts += [{"ref": r, "value": "100nF", "footprint": "Capacitor_SMD:C_0603_1608Metric",
               "decouples": f"U1.{vcc}"} for r in refs]
    return {"parts": parts, "board": {"layers": 2, "size_mm": [80, 60], **board},
            "nets": [{"name": "+3V3", "nodes": [["U1", vcc], *([r, "1"] for r in refs)]},
                     {"name": "GND", "nodes": [["U1", gnd], *([r, "2"] for r in refs)]}]}


def _overlaps(dx, dy, turn=0.0):
    """The overlap tier with the C3 module at (40, 30) turned by ``turn`` and a 0603, across it,
    ``dx`` right and ``dy`` below its origin in the module's own frame."""
    a = math.radians(turn)
    at = (40 + dx * math.cos(a) + dy * math.sin(a), 30 - dx * math.sin(a) + dy * math.cos(a))
    return score_board(parse_spec(_spec()).parts, {"U1": (40, 30), "C1": at},
                       {"U1": turn, "C1": 90.0 + turn}, _BOARD).courtyard_overlaps


@pytest.mark.parametrize("turn", [0.0, 90.0, 180.0, 270.0])
def test_beside_the_pads_is_free_and_on_the_module_is_not(turn):
    """The module's courtyard reaches 9.75 mm to each side below y = -6.85 and 14.25 mm above
    it; the capacitor's reaches 1.48 mm from its middle towards the module."""
    for side in (-1, 1):
        assert not _overlaps(side * 11.9, 0.0, turn)      # 0.7 mm clear of the narrow part
        assert _overlaps(side * 9.5, 0.0, turn)           # on the pads
        assert _overlaps(side * 11.9, -12.0, turn)        # beside the antenna, in the wide part


def test_only_a_courtyard_that_leaves_much_free_is_read_by_its_pieces():
    def pieces(footprint):
        part = parse_spec({"nets": [], "parts": [
            {"ref": "U1", "value": "U", "footprint": footprint}]}).parts[0]
        return stepped_shape.pieces_world(part, (0.0, 0.0), 0.0)
    assert len(pieces("RF_Module:ESP32-S3-WROOM-1")) == 2              # leads and thermal vias
    assert len(pieces("RF_Module:ESP32-S2-WROVER")) == 2               # surface mount only
    assert pieces("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm") is None       # notched corners
    assert pieces("RF_Module:ESP-12E") is None                         # a plain rectangle
    assert pieces("0603") is None


@pytest.mark.parametrize("module", ["ESP32-S3-WROOM-1", "ESP32-S2-WROVER", "RMC20452T"])
def test_the_pieces_are_inside_the_box(module):
    """A piece outside it would be an overlap on a board that was legal."""
    part = parse_spec({"nets": [], "parts": [
        {"ref": "U1", "value": "U", "footprint": f"RF_Module:{module}"}]}).parts[0]
    for turn in (0.0, 90.0, 180.0, 270.0):
        box = courtyard_rect_world(part, at=(0.0, 0.0), rot_deg=turn)
        got = stepped_shape.pieces_world(part, (0.0, 0.0), turn)
        for x0, y0, x1, y1 in got:
            assert x0 >= box[0] - 0.011 and y0 >= box[1] - 0.011
            assert x1 <= box[2] + 0.011 and y1 <= box[3] + 0.011


@pytest.mark.parametrize("module", _MODULES)
def test_the_capacitor_lands_at_the_supply_pin(module):
    circuit = parse_spec(_spec(module))
    placed = place_board(circuit)
    row = placed.report["decoupler_distances"]["C1"]
    assert row["distance_mm"] < 3.0 < placed.report["decoupler_reseat"]["reseated"]["C1"]["from_mm"]
    assert placed.score.lex_tuple() == (0, 0, 0, 0)
    done = placed.apply_to(circuit)
    assert placement_collisions(done.parts, done.nets, [("U1", "C1")]) == []


def test_it_does_not_land_on_a_mounting_hole():
    """Where the re-seat itself puts it then: ``test_reseat_holes_1251``."""
    free = place_board(parse_spec(_spec()))
    at = [round(v, 2) for v in free.positions["C1"]]
    placed = place_board(parse_spec(
        _spec(mounting_holes=[{"at_mm": at, "diameter_mm": 2.2}])))
    assert placed.score.lex_tuple() == (0, 0, 0, 0)
    assert not (placed.report.get("footprint_keepouts") or {}).get("unresolved")


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_kicad_finds_no_part_on_another(tmp_path):
    res = build_project(_spec("ESP32-S3-WROOM-1", caps=2), tmp_path, project_name="b",
                        place_board=True, schematic=False)
    assert res["ok"] is True and res["placement"]["legal"] is True
    assert res["placement"]["decouplers_far"] == {}
    found = run_drc(tmp_path / "b.kicad_pcb", schematic_parity=False,
                    report_path=tmp_path / "drc.json").report
    kinds = {v["type"] for v in found["violations"]}
    assert not kinds & {"courtyards_overlap", "shorting_items", "clearance"}
