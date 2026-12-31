"""#1181 — KiCad's plain mounting hole and its fiducial are parts like any other.

Their footprints have pads (the hole, the dot) but none has a number, and the build refused
the whole spec: a hole could be on the board (``board.mounting_holes``) or in the schematic,
not in both.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from silkrein.core import sexpr
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.parts.authoring import library_footprint as lf
from silkrein.parts.authoring.pcb.pin_pad_map import footprint_pad_names
from silkrein.parts.authoring.pcb.spec_parse import describe_circuit, parse_spec

from kicad_mcp.authoring import build_pcb, build_project

HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"
HOLE = "MountingHole:MountingHole_3.2mm_M3"
FIDUCIAL = "Fiducial:Fiducial_1mm_Mask2mm"

pytestmark = pytest.mark.skipif(
    lf.resolve_library_footprint_path(HOLE)[0] is None, reason="KiCad libraries not installed")
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _spec(*parts, nets=()):
    return {
        "parts": [*({"ref": r, "value": r, "footprint": HEADER,
                     "symbol": "Connector_Generic:Conn_01x02", "pcb_at_mm": [x, 12]}
                    for r, x in (("J1", 20), ("J2", 35))), *parts],
        "nets": [{"name": "+5V", "nodes": [["J1", "1"], ["J2", "1"]]},
                 {"name": "GND", "nodes": [["J1", "2"], ["J2", "2"], *nets]}],
        "board": {"size_mm": [50, 30], "layers": 2}}


def _hole(ref="H1", at=(6, 6), **more):
    return {"ref": ref, "value": "M3", "footprint": HOLE, "symbol": "Mechanical:MountingHole",
            "pcb_at_mm": list(at), **more}


def _footprints(path) -> dict:
    return {next(p[2] for p in sexpr.find_all(f, "property") if p[1] == "Reference"): f
            for f in sexpr.find_all(sexpr.load(path), "footprint")}


@pytest.mark.parametrize("fp_id, size", [(HOLE, (3.2, 3.2)), (FIDUCIAL, (1.0, 1.0))])
def test_the_unnumbered_pads_are_the_part_where_none_has_a_number(fp_id, size):
    path = lf.resolve_library_footprint_path(fp_id)[0]
    entry = lf.build_catalog_entry(fp_id, path)
    assert entry["pads"] == [("", (0.0, 0.0), size)]


def test_beside_numbered_pads_the_others_are_left_out_as_before():
    """The pegs of a USB receptacle: no net is on them, and no reader knew them."""
    fp_id = "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"
    path = lf.resolve_library_footprint_path(fp_id)[0]
    assert '(pad "" np_thru_hole' in path.read_text()
    assert all(num for num, _at, _size in lf.build_catalog_entry(fp_id, path)["pads"])


@needs_kicad
@pytest.mark.parametrize("part", [
    _hole(), _hole(layer="B.Cu"),
    {"ref": "FID1", "value": "Fiducial", "footprint": FIDUCIAL,
     "symbol": "Mechanical:Fiducial", "pcb_at_mm": [6, 6]}], ids=["hole", "back", "fiducial"])
def test_it_is_on_the_sheet_and_on_the_board_and_kicad_finds_them_alike(part, tmp_path):
    res = build_project(_spec(part), tmp_path, project_name="p", place_board=True)
    assert res["ok"], res
    board, ref = tmp_path / "p.kicad_pcb", part["ref"]
    placed = _footprints(board)[ref]
    assert [float(v) for v in sexpr.first(placed, "at")[1:3]] == [6.0, 6.0]
    if part["footprint"] == HOLE:
        assert float(sexpr.value_of(sexpr.first(placed, "pad"), "drill")) == 3.2
    assert f'"Reference" "{ref}"' in (tmp_path / "p.kicad_sch").read_text()
    report = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--schematic-parity", "--severity-all",
                    "--format", "json", "-o", report, board], check=True, capture_output=True)
    drc = json.loads(report.read_text())
    assert drc["schematic_parity"] == []        # no missing part, and the BOM mark agrees
    assert not [v for v in drc["violations"]
                if any(ref in i["description"] for i in v["items"])]


def test_a_net_on_it_is_refused_and_says_there_is_no_pad_for_one(tmp_path):
    with pytest.raises(SchematicBuildError) as got:
        build_project(_spec(_hole(), nets=[["H1", "1"]]), tmp_path / "p", project_name="p")
    said = str(got.value)
    assert "H1" in said and HOLE in said and "1 (GND)" in said
    assert "no pad that a net can be on" in said
    assert "pin_map" not in said and "pads are" not in said     # advice for numbered pads
    assert "pin_map" not in got.value.hint
    assert not list(tmp_path.rglob("*.kicad_pcb"))


def test_a_board_without_a_schematic_warns_of_that_net_as_for_any_part(tmp_path):
    res = build_pcb(_spec(_hole(), nets=[["H1", "1"]]), tmp_path / "p.kicad_pcb")
    assert [w for w in res["warnings"] if w.startswith("H1: ") and "1 (GND)" in w]


def test_the_net_check_of_a_numbered_footprint_reads_as_before(tmp_path):
    with pytest.raises(SchematicBuildError, match=r"pads are 1,2;.*pin_map"):
        build_project(_spec(nets=[["J1", "9"]]), tmp_path, project_name="p")


def test_it_has_no_pad_name_and_nothing_left_open():
    circuit = parse_spec(_spec(_hole()))
    assert footprint_pad_names(circuit.parts[-1]) == set()
    assert describe_circuit(circuit)["floating_pads"] == []


def test_two_holes_in_each_other_and_a_hole_over_the_edge_are_found(tmp_path):
    """The checks before KiCad's see the hole, not an empty footprint."""
    res = build_pcb(_spec(_hole(), _hole("H2", (8, 6))), tmp_path / "two.kicad_pcb",
                    place_board=True)
    assert any("H1/H2" in w and "NOT LEGAL" in w for w in res["warnings"])
    res = build_pcb(_spec(_hole(at=(1, 6))), tmp_path / "edge.kicad_pcb")
    assert res["outline_fit"]["refs_pads_over_edge"] == ["H1"]


def test_a_hole_without_a_position_gets_one_clear_of_the_others(tmp_path):
    part = _hole()
    del part["pcb_at_mm"]
    res = build_pcb(_spec(part), tmp_path / "p.kicad_pcb", place_board=True)
    assert res["ok"], res
    assert not [w for w in res.get("warnings", ()) if "NOT LEGAL" in w]
    x, y = (float(v) for v in sexpr.first(_footprints(tmp_path / "p.kicad_pcb")["H1"], "at")[1:3])
    assert 1.6 <= x <= 48.4 and 1.6 <= y <= 28.4
