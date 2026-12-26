"""#825: GND stitch vias stay on a board that is not a rectangle.

The field was cut to the outline's bounding box, so an L-shaped board got vias in its
notch. KiCad's DRC reports only the ones near the edge: a via well off the board passes,
which is why every board here is measured as well as graded.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.authoring.board_spec import parse_board_spec
from silkrein.core.authoring.outline_shape import (
    circle_edges,
    circle_polygon,
    distance_to_edges,
    distance_to_polygon,
    point_in_polygon,
)
from silkrein.layout.authoring.pcb.board_shape import edge_keep

from kicad_mcp.authoring.pcb_writer import build_pcb

KICAD = shutil.which("kicad-cli")
#: the 0.5 mm edge clearance and the via's own radius
ROOM = 0.5 + 0.3

L_SHAPE = [[0, 0], [40, 0], [40, 14], [18, 14], [18, 30], [0, 30]]
HOLES = [{"at_mm": [9, 24], "diameter_mm": 5}, {"rect_mm": [30, 4, 35, 9]}]
SHAPES = {
    "L": {"outline_polygon": L_SHAPE},
    "slanted": {"outline_polygon": [[0, 0], [40, 0], [30, 30], [0, 30]]},
    "rounded L": {"outline_polygon": L_SHAPE, "corner_radius_mm": 3},
    "arcs": {"outline_polygon": [[0, 0], [30, 0], {"mid": [40, 10], "end": [30, 20]}, [18, 20],
                                 {"mid": [13, 25], "end": [18, 30]}, [0, 30]]},
    "L with cutouts": {"outline_polygon": L_SHAPE, "cutouts": HOLES},
    "rectangle with cutouts": {"size_mm": [40, 30], "cutouts": HOLES},
}


def _build(pcb: Path, board: dict, pitch: float, style: str = "grid") -> dict:
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [8, 8]},
            {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [25, 8]}],
        "nets": [{"name": "VIN", "nodes": [["R1", "1"]]},
                 {"name": "OUT", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"]]}],
        "board": board}
    return build_pcb(spec, pcb, generate_pours=True, generate_stitching=True,
                     stitch_pitch_mm=pitch, stitch_style=style, emit_project=True)


def _vias(pcb: Path) -> list[tuple[float, float]]:
    return [tuple(map(float, sexpr.first(v, "at")[1:3]))
            for v in sexpr.find_all(sexpr.load(pcb), "via")]


def _drc_errors(pcb: Path) -> list[str]:
    out = pcb.with_suffix(".drc.json")
    subprocess.run([KICAD, "pcb", "drc", "--refill-zones", "--format", "json", "--severity-error",
                    "-o", str(out), str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    return [v["type"] for v in json.loads(out.read_text())["violations"]]


@pytest.mark.parametrize("style", ["grid", "targeted"])
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("pitch", [1.5, 2.7])
def test_every_via_is_on_the_board_and_clear_of_its_edges(tmp_path, shape, style, pitch):
    pcb = tmp_path / "b.kicad_pcb"
    _build(pcb, SHAPES[shape], pitch, style)
    board = parse_board_spec(SHAPES[shape])
    vias = _vias(pcb)
    assert len(vias) > 25
    outline = board.outline_polygon or [(0, 0), (40, 0), (40, 30), (0, 30)]
    # 0.011: the polygon may be a chord's 0.01 mm nearer than the arc it stands for
    assert not [v for v in vias if not point_in_polygon(v, outline)
                or distance_to_polygon(v, outline) < ROOM - 0.011]
    assert not [v for v in vias for c in board.cutouts if point_in_polygon(v, c.polygon)
                or distance_to_polygon(v, c.polygon) < ROOM - 1e-4]
    if KICAD:
        assert _drc_errors(pcb) == []


def test_only_the_vias_off_the_l_are_lost(tmp_path):
    """The grid is the rectangle's, less what the notch and its clearance take."""
    box, ell = tmp_path / "box.kicad_pcb", tmp_path / "ell.kicad_pcb"
    _build(box, {"size_mm": [40, 30]}, 2.0)
    _build(ell, SHAPES["L"], 2.0)
    kept = {v for v in _vias(box) if v[0] <= 18 - ROOM or v[1] <= 14 - ROOM}
    assert len(kept) > 200
    assert set(_vias(ell)) == kept


def test_the_perimeter_on_the_inset_line_is_kept(tmp_path):
    """39.2 mm on a 40 mm board computes a rounding short of 0.8 mm from the edge."""
    pcb = tmp_path / "b.kicad_pcb"
    _build(pcb, SHAPES["L"], 2.0, "targeted")
    assert len([v for v in _vias(pcb) if v[0] == pytest.approx(39.2)]) >= 5


@pytest.mark.parametrize("style", ["grid", "targeted"])
def test_a_rectangle_written_as_a_polygon_is_the_same_board(tmp_path, style):
    sized, drawn = tmp_path / "a" / "b.kicad_pcb", tmp_path / "b" / "b.kicad_pcb"
    for pcb, board in ((sized, {"size_mm": [40, 30]}),
                       (drawn, {"outline_polygon": [[0, 0], [20, 0], [40, 0], [40, 30], [0, 30]]})):
        pcb.parent.mkdir()
        _build(pcb, board, 1.5, style)
    assert _vias(sized) == _vias(drawn)


def test_a_round_cutout_is_measured_as_a_circle():
    """Its polygon is inside the hole: a via 0.49 mm from the hole read as 0.5."""
    board = parse_board_spec({"size_mm": [40, 30], "cutouts": [
        {"at_mm": [27.8, 13.05], "diameter_mm": 3.85}]})
    via = (27.5, 15.75)
    gap = math.dist(via, (27.8, 13.05)) - 3.85 / 2
    assert gap < ROOM - 0.008
    assert distance_to_polygon(via, circle_polygon((27.8, 13.05), 3.85)) >= ROOM
    assert distance_to_edges(via, circle_edges((27.8, 13.05), 3.85)) == pytest.approx(gap)
    assert not edge_keep(board, ROOM)(*via)


def test_an_arc_is_measured_only_where_it_is_drawn():
    half = circle_edges((0, 0), 10)[:1]                    # the half with y < 0
    assert distance_to_edges((0, -7), half) == pytest.approx(2)
    assert distance_to_edges((0, 7), half) == pytest.approx(math.hypot(5, 7))
