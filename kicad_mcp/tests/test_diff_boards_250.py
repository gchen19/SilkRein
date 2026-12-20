"""#250 — ``diff_boards`` sees arcs, zones, pad nets, footprint swaps and the outline.

It compared footprint positions, segments (as a set) and vias, and answered
``ok: true`` with zero counts for everything else. Each test makes one edit and
checks that its section, and no other, reports it.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkroute.core.queries import diff_boards

TESTS = Path(__file__).parent
SOLAR = TESTS.parents[1] / "solar_charger" / "solar_charger.kicad_pcb"
DIALECTS = TESTS / "datasets" / "net_dialects_1905"


def _fp(ref: str, uid: int, x: float, nets: tuple[str, str]) -> str:
    return f"""	(footprint "Resistor_SMD:R_0402"
		(layer "F.Cu")
		(uuid "00000000-0000-4000-8000-0000000000{uid:02d}")
		(at {x} 10 90)
		(property "Reference" "{ref}" (at 0 -1 90) (layer "F.SilkS"))
		(property "Value" "10k" (at 0 1 90) (layer "F.Fab"))
		(attr smd)
		(pad "1" smd rect (at -0.5 0 90) (size 0.5 0.6) (layers "F.Cu" "F.Mask")
			(net "{nets[0]}"))
		(pad "2" smd rect (at 0.5 0 90) (size 0.5 0.6) (layers "F.Cu" "F.Mask")
			(net "{nets[1]}"))
	)
"""


SEGMENT = '	(segment (start 1 1) (end 5 1) (width 0.2) (layer "F.Cu") (net "A"))\n'
ARC = '	(arc (start 5 1) (mid 6 1.5) (end 7 1) (width 0.2) (layer "F.Cu") (net "A"))\n'
BOARD = f"""(kicad_pcb
	(version 20241229)
	(generator "pcbnew")
	(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
	(setup (pad_to_mask_clearance 0))
{_fp("R1", 1, 10, ("A", "GND"))}{_fp("R2", 2, 20, ("B", "GND"))}\
	(gr_rect (start 0 0) (end 30 20) (stroke (width 0.1) (type solid)) (fill no)
		(layer "Edge.Cuts") (uuid "o"))
	(gr_line (start 1 18) (end 9 18) (stroke (width 0.3) (type solid))
		(layer "B.Cu") (net "GND") (uuid "g"))
{SEGMENT}	(via (at 5 1) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "A"))
	(zone
		(net "GND")
		(layer "B.Cu")
		(uuid "z1")
		(priority 1)
		(connect_pads (clearance 0.2))
		(min_thickness 0.25)
		(fill yes (thermal_gap 0.3) (thermal_bridge_width 0.3))
		(polygon (pts (xy 0 0) (xy 30 0) (xy 30 20) (xy 0 20)))
		(filled_polygon (layer "B.Cu")
			(pts (xy 0.2 0.2) (xy 29.8 0.2) (xy 29.8 19.8) (xy 0.2 19.8)))
	)
)
"""


@pytest.fixture()
def diff(tmp_path):
    def run(*edits: tuple[str, str]) -> dict:
        text = BOARD
        for old, new in edits:
            assert old in text, old
            text = text.replace(old, new, 1)
        a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
        a.write_text(BOARD)
        b.write_text(text)
        return diff_boards(str(a), str(b))
    return run


def _only(res: dict, section: str) -> dict:
    assert res["changed_sections"] == [section]
    assert res["other_changed"] == []
    return res[section]


def test_an_unchanged_board_is_empty_and_every_section_was_checked(diff):
    res = diff()
    assert res["changed_sections"] == [] and res["other_changed"] == []
    sections = [v for v in res.values() if isinstance(v, dict)]
    assert len(sections) == 8 and all(s["checked"] for s in sections)
    assert res["not_compared"]


def test_solar_charger_against_itself_is_empty():
    if not SOLAR.exists():
        pytest.skip("fixture missing")
    res = diff_boards(str(SOLAR), str(SOLAR))
    assert res["changed_sections"] == [] and res["other_changed"] == []
    assert res["zones"]["fill"]["identical_count"] == 19
    assert res["zones"]["fill"]["jitter_count"] == 0


def test_a_kicad_save_of_the_same_board_is_not_a_change():
    res = diff_boards(str(DIALECTS / "boxed_pad_routed.emitted.kicad_pcb"),
                      str(DIALECTS / "boxed_pad_routed.kicad10.kicad_pcb"))
    assert res["changed_sections"] == []
    assert res["other_changed"] == ["setup"]     # KiCad writes its defaults out


# --- copper ---------------------------------------------------------------------


def test_an_added_arc(diff):
    arcs = _only(diff((SEGMENT, SEGMENT + ARC)), "arcs")
    assert (arcs["added_count"], arcs["removed_count"]) == (1, 0)
    assert arcs["added"] == [{"layer": "F.Cu", "start": (5, 1), "mid": (6, 1.5),
                              "end": (7, 1), "width": 0.2, "net": "A"}]


def test_a_duplicated_segment(diff):
    tracks = _only(diff((SEGMENT, SEGMENT * 2)), "tracks")
    assert (tracks["added_count"], tracks["removed_count"]) == (1, 0)


def test_a_segment_drawn_the_other_way_is_the_same_copper(diff):
    assert diff(("(start 1 1) (end 5 1)", "(start 5 1) (end 1 1)"))["changed_sections"] == []


def test_a_via_that_became_blind(diff):
    vias = _only(diff(("(via (at", "(via blind (at")), "vias")
    assert [v["type"] for v in vias["added"]] == ["blind"]


# --- footprints and pads -----------------------------------------------------------


def test_a_renetted_pad_with_nothing_moved(diff):
    pads = _only(diff(('(net "B")', '(net "C")')), "pads")
    assert pads["changed"] == [{"ref": "R2", "pad": "1", "before": "B", "after": "C"}]


def test_a_swapped_footprint(diff):
    fps = _only(diff(("Resistor_SMD:R_0402", "Resistor_SMD:R_0603")), "footprints")
    assert fps["changed"] == [{"ref": "R1", "fields": {"footprint": {
        "before": "Resistor_SMD:R_0402", "after": "Resistor_SMD:R_0603"}}}]
    assert fps["moved_count"] == 0


@pytest.mark.parametrize(("edit", "fields"), [
    (('"Value" "10k"', '"Value" "22k"'), {"value": {"before": "10k", "after": "22k"}}),
    (("(attr smd)", "(attr smd dnp)"),
     {"attributes": {"before": ("smd",), "after": ("dnp", "smd")}}),
    (("(attr smd)", '(property "MPN" "X1") (attr smd)'),
     {"properties": {"MPN": {"before": None, "after": "X1"}}}),
    (("(size 0.5 0.6)", "(size 0.5 0.7)"),
     {"pad_shapes": {"before": "1 differ of 2", "after": "1 differ of 2"}}),
])
def test_a_part_changed_in_place(diff, edit, fields):
    fps = _only(diff(edit), "footprints")
    assert fps["changed"] == [{"ref": "R1", "fields": fields}]


def test_a_renamed_reference_on_the_same_uuid(diff):
    fps = _only(diff(('"Reference" "R2"', '"Reference" "R99"')), "footprints")
    assert [(r["before"], r["after"]) for r in fps["renamed"]] == [("R2", "R99")]
    assert (fps["added_count"], fps["removed_count"]) == (0, 0)


def test_a_rebuilt_footprint_with_a_new_uuid_still_pairs_by_reference(diff):
    res = diff(("0000000002", "0000000077"), ("(at 20 10 90)", "(at 21 10 90)"))
    fps = _only(res, "footprints")
    assert [m["ref"] for m in fps["moved"]] == ["R2"]
    assert (fps["added_count"], fps["removed_count"], fps["renamed_count"]) == (0, 0, 0)


def test_turning_a_footprint_does_not_change_its_pad_shapes(diff):
    old = _fp("R2", 2, 20, ("B", "GND"))
    new = old.replace(" 90)", " 180)")        # pad angles include the footprint's
    fps = _only(diff((old, new)), "footprints")
    assert (fps["moved_count"], fps["changed_count"]) == (1, 0)


def test_a_removed_footprint(diff):
    fps = _only(diff((_fp("R2", 2, 20, ("B", "GND")), "")), "footprints")
    assert fps["removed"] == ["R2"]


# --- zones --------------------------------------------------------------------------


def test_a_zone_on_another_net(diff):
    zones = _only(diff(('(zone\n\t\t(net "GND")', '(zone\n\t\t(net "A")')), "zones")
    assert [(z["id"], z["fields"]) for z in zones["changed"]] == [
        ("z1", {"net": {"before": "GND", "after": "A"}})]
    assert (zones["added_count"], zones["removed_count"]) == (0, 0)


@pytest.mark.parametrize(("edit", "name"), [
    (("(priority 1)", "(priority 2)"), "priority"),
    (('(layer "B.Cu")\n\t\t(uuid "z1")', '(layers "F.Cu" "B.Cu")\n\t\t(uuid "z1")'), "layers"),
    (("(clearance 0.2)", "(clearance 0.3)"), "connect_pads"),
    (("(thermal_gap 0.3)", "(thermal_gap 0.5)"), "fill_settings"),
    (("(xy 30 20)", "(xy 29 20)"), "outline"),
])
def test_a_zone_setting(diff, edit, name):
    zones = _only(diff(edit), "zones")
    assert [list(z["fields"]) for z in zones["changed"]] == [[name]]


def test_fill_jitter_is_not_a_change_and_lost_copper_is(diff):
    res = diff(("(xy 29.8 0.2)", "(xy 29.8 0.2005)"))
    assert res["changed_sections"] == []
    assert [z["zone"] for z in res["zones"]["fill"]["jitter"]] == ["z1"]
    zones = _only(diff(("(xy 29.8 0.2)", "(xy 25 0.2)")), "zones")
    assert zones["changed_count"] == 0 and zones["fill"]["changed_count"] == 1


# --- drawings and the rest --------------------------------------------------------------


def test_a_moved_board_edge(diff):
    outline = _only(diff(("(end 30 20)", "(end 31 20)")), "outline")
    assert (outline["added_count"], outline["removed_count"]) == (1, 1)
    assert outline["added"][0]["end"] == (31, 20)


def test_a_copper_drawing(diff):
    graphics = _only(diff(("(end 9 18)", "(end 8 18)")), "graphics")
    assert graphics["added"][0]["layer"] == "B.Cu"


def test_an_item_outside_the_sections_is_named(diff):
    res = diff(("(pad_to_mask_clearance 0)", "(pad_to_mask_clearance 0.1)"))
    assert res["changed_sections"] == [] and res["other_changed"] == ["setup"]
