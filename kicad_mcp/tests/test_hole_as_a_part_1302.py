"""#1302: a mounting hole or a fiducial that is a part of the spec.

Without a ``symbol`` it is drawn as what it is, not as a resistor, and ``keepout_diameter_mm`` on
the part keeps the same things off it as the field of ``board.mounting_holes`` does (#705).
"""
from __future__ import annotations

import json
import math
import subprocess

import pytest
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.core import sexpr
from silkrein.layout.authoring.pcb import footprint_geom as geom
from silkrein.layout.authoring.pcb.board_placer import place_board
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.parts.authoring import library_footprint as lf
from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from tests.test_board_outline_shapes_705 import KICAD, _build, _drc, _gap, _spec, needs_kicad

M3 = "MountingHole:MountingHole_3.2mm_M3"
DOT = "Fiducial:Fiducial_1mm_Mask2mm"
AT = (12, 10)

pytestmark = pytest.mark.skipif(
    lf.resolve_library_footprint_path(M3)[0] is None, reason="KiCad libraries not installed")


def _with_hole(n=4, board=None, ref="H1", **hole) -> dict:
    spec = _spec(n, {"size_mm": [30, 24], **(board or {})})
    spec["parts"].append({"ref": ref, "value": "M3", "footprint": M3,
                          "pcb_at_mm": list(AT), **hole})
    return spec


# --- the symbol -------------------------------------------------------------------

@pytest.mark.parametrize("ref", ["H1", "MH1", "R1", "C1"])
@pytest.mark.parametrize("footprint, symbol", [
    (M3, "MountingHole"), (M3 + "_Pad", "MountingHole_Pad"), (M3 + "_Pad_Via", "MountingHole_Pad"),
    (M3 + "_Pad_TopBottom", "MountingHole_Pad"), (DOT, "Fiducial")])
def test_the_library_of_the_footprint_says_what_it_is(ref, footprint, symbol):
    assert default_symbol_for(ref, footprint) == f"Mechanical:{symbol}"


def test_every_footprint_of_the_two_libraries_gets_a_symbol_with_its_pads():
    from silkrein.parts.authoring.pcb.pin_pad_map import footprint_pad_names
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
    catalog, seen = SymbolCatalog(), set()
    for lib in ("MountingHole", "Fiducial"):
        folder = lf.resolve_library_footprint_path(M3 if lib == "MountingHole" else DOT)[0].parent
        for path in sorted(folder.glob("*.kicad_mod")):
            fp = f"{lib}:{path.stem}"
            (part,) = parse_spec({"parts": [{"ref": "H1", "value": "x", "footprint": fp}],
                                  "nets": []}).parts
            symbol = default_symbol_for("H1", fp)
            catalog.ensure(symbol)
            assert set(catalog.pin_numbers(symbol)) == footprint_pad_names(part), fp
            seen.add(symbol)
    assert len(seen) == 3


def test_the_symbol_of_the_spec_still_wins_and_others_are_as_before():
    assert default_symbol_for("H1", "0603") == "Device:R"
    assert default_symbol_for("C1", "Capacitor_SMD:C_0603_1608Metric") == "Device:C"


@needs_kicad
@pytest.mark.parametrize("how", ["rule", "search"])
def test_the_sheet_shows_them_and_kicad_finds_the_board_alike(tmp_path, how):
    """A plain hole, one on GND and a fiducial, by either engine."""
    spec = _with_hole(2, pcb_at_mm=[5, 5])
    spec["parts"] += [
        {"ref": "H2", "value": "M3", "footprint": M3 + "_Pad", "pcb_at_mm": [25, 5]},
        {"ref": "FID1", "value": "dot", "footprint": DOT, "pcb_at_mm": [25, 19]}]
    spec["nets"][0]["nodes"].append(["H2", "1"])
    res = build_project(spec, tmp_path, project_name="p", sheet_layout=how, place_board=True)
    assert res["ok"] is True and res["netlist_partition"]["ok"] is True
    assert not [w for w in res["warnings"] if "pin/pad" in w]
    assert res["schematic_erc"]["errors_by_type"] == {}
    sheet = sexpr.load(tmp_path / "p.kicad_sch")
    drawn = {sexpr.value_of(s, "lib_id") for s in sexpr.find_all(sheet, "symbol")}
    assert {"Mechanical:MountingHole", "Mechanical:MountingHole_Pad",
            "Mechanical:Fiducial"} <= drawn
    out = tmp_path / "drc.json"
    subprocess.run([KICAD, "pcb", "drc", "--schematic-parity", "--severity-all", "--format",
                    "json", "-o", out, tmp_path / "p.kicad_pcb"], check=True, capture_output=True)
    assert json.loads(out.read_text())["schematic_parity"] == []


# --- the screw head ---------------------------------------------------------------

def _nearest(spec: dict) -> float:
    """How near to the hole the placer puts another part."""
    circuit = parse_spec(spec)
    placed = place_board(circuit)
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)
    at = placed.positions["H1"]
    return min(_gap(geom.courtyard_rect_world(
        p, at=placed.positions[p.ref], rot_deg=placed.rotations.get(p.ref, 0.0)), at)
        for p in circuit.parts if p.ref != "H1")


def test_the_placer_keeps_parts_out_from_under_the_head():
    assert _nearest(_with_hole(24, keepout_diameter_mm=11)) >= 5.5 - 1e-6
    assert _nearest(_with_hole(24)) < 5.5     # the test has something to see


def test_the_placement_by_rules_sees_the_head_too():
    from silkrein.layout.authoring.pcb.floorplan.spec_part import part_of
    bare, head = (part_of(parse_spec(_with_hole(1, **more)).parts[-1])
                  for more in ({}, {"keepout_diameter_mm": 11}))
    assert bare.bars is None
    assert head.bars == pytest.approx((-5.5, -5.5, 5.5, 5.5), abs=0.02)


@needs_kicad
@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_kicad_reports_a_part_under_the_head_on_either_side(tmp_path, layer):
    spec = _with_hole(3, keepout_diameter_mm=11, pcb_rotation_deg=30)
    spec["parts"][0].update(pcb_at_mm=[12, 15], layer=layer)
    res = _build(spec, tmp_path / "b.kicad_pcb", place_board=True)
    assert res["placement"]["legal"] is False
    hit = [v for v in _drc(tmp_path / "b.kicad_pcb") if v["type"] == "items_not_allowed"]
    assert [i["description"] for v in hit for i in v["items"]] == ["Footprint R1"]


@needs_kicad
@pytest.mark.parametrize("more", [
    {}, {"footprint": M3 + "_Pad"}, {"layer": "B.Cu", "pcb_rotation_deg": 30}],
    ids=["plain", "plated", "back"])
def test_the_hole_itself_is_clean_and_pours_and_stitching_stay_out(tmp_path, more):
    spec = _with_hole(4, {"layers": 4}, keepout_diameter_mm=11, **more)
    pcb = tmp_path / "b.kicad_pcb"
    _build(spec, pcb, place_board=True, generate_pours=True, generate_stitching=True,
           stitch_pitch_mm=1.5)
    assert _drc(pcb) == []
    vias = [sexpr.first(v, "at")[1:3] for v in sexpr.find_all(sexpr.load(pcb), "via")]
    assert len(vias) > 20
    assert min(math.dist(v, AT) for v in vias) >= 5.5 + 0.3
    (area,) = read_placed_board(pcb).keepouts
    assert (area.name, area.owner) == ("H1 keepout", "H1")
    assert area.bars == {"tracks", "vias", "copperpour", "footprints"}
    away = [math.dist(p, AT) for p in area.outline]
    assert min(away) >= 5.5 and max(away) < 5.7


def test_the_router_gets_the_area_on_every_layer(tmp_path):
    from silkrein.route.autorouter.dsn import export_dsn
    pcb, dsn = tmp_path / "b.kicad_pcb", tmp_path / "b.dsn"
    areas = []
    for more in ({}, {"keepout_diameter_mm": 11}):
        _build(_with_hole(2, **more), pcb, place_board=True)
        try:
            export_dsn(pcb, dsn)
        except Exception as exc:
            pytest.skip(f"no pcbnew: {exc}")
        areas.append(dsn.read_text().count('(keepout "" (polygon '))
    assert areas == [0, 2]


def test_no_more_room_than_the_hole_takes_changes_nothing(tmp_path):
    for i, more in enumerate(({}, {"keepout_diameter_mm": 3.2})):
        _build(_with_hole(2, **more), tmp_path / f"{i}.kicad_pcb", place_board=True)
    assert (tmp_path / "0.kicad_pcb").read_bytes() == (tmp_path / "1.kicad_pcb").read_bytes()


@pytest.mark.parametrize("more, said", [
    ({"keepout_diameter_mm": 3.0}, "at least the hole's own 3.2 mm"),
    ({"keepout_diameter_mm": 6.0, "footprint": M3 + "_Pad"}, "at least the hole's own 6.4 mm"),
    ({"keepout_diameter_mm": float("nan")}, "must be a number of mm above 0"),
    ({"keepout_diameter_mm": "7"}, "must be a number of mm above 0"),
    ({"keepout_diameter_mm": 7, "footprint": DOT}, "no hole"),
    ({"keepout_diameter_mm": 7, "footprint": "0805"}, "no hole"),
    ({"keepout_diameter_mm": 7,
      "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"}, "several alike"),
])
def test_a_value_that_cannot_be_is_refused(more, said):
    with pytest.raises(ValueError, match=r"parts\[2\]\.keepout_diameter_mm") as got:
        parse_spec(_with_hole(2, **more))
    assert said in str(got.value)


def test_a_hole_on_a_net_is_not_shut_off_from_it():
    spec = _with_hole(2, footprint=M3 + "_Pad", keepout_diameter_mm=9)
    spec["nets"][0]["nodes"].append(["H1", "1"])
    with pytest.raises(ValueError, match="H1 is in net 'GND' and has keepout_diameter_mm 9"):
        parse_spec(spec)
    (row,) = [f for f in check_spec(spec, forecast=False)["findings"]
              if f["rule"] == "structure.parse_error"]
    assert "as wide as the screw head" in row["message"]
    spec["parts"][-1]["keepout_diameter_mm"] = 6.4           # the pad itself
    assert parse_spec(spec).parts[-1].keepout_diameter_mm == 6.4
