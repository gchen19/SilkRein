"""``plan_rf_frontend``: poses, keepout and targets against hand arithmetic, and refusals.

The catalog's 2450AT18A clearance is 6.5 mm along the antenna body by 4.0 mm
across it; with the body along the short edge that is a 4.0 x 6.5 mm corner.
"""
from __future__ import annotations

import copy
import json
import math
from itertools import pairwise

import pytest
from silkrein.authoring.authoring.rf_frontend import plan_rf_frontend
from silkrein.authoring.authoring.templates import synthesize_from_template

ALONG, ACROSS = 6.5, 4.0


def _case(antenna="ceramic", **params) -> tuple[dict, dict]:
    out = synthesize_from_template("ble_soc_antenna", {"antenna": antenna, **params})
    return out["spec"], out["achieved"]["plan_args"]


def _plan(antenna="ceramic", spec_edit=None, **kw) -> dict:
    spec, args = _case(antenna)
    if spec_edit is not None:
        spec_edit(spec)
    return plan_rf_frontend(spec, **{**args, **kw})


@pytest.fixture(scope="module")
def ceramic() -> dict:
    out = _plan()
    assert out["ok"], out
    return out


@pytest.mark.parametrize(("corner", "rect"), [
    ("bottom_right", [46 - ACROSS, 20 - ALONG, 46, 20]),
    ("bottom_left", [0, 20 - ALONG, ACROSS, 20]),
    ("top_right", [46 - ACROSS, 0, 46, ALONG]),
    ("top_left", [0, 0, ACROSS, ALONG]),
])
def test_clearance_sits_in_the_named_corner(corner, rect):
    out = _plan(corner=corner, run="x")
    assert out["ok"], out
    assert out["plan"]["corner"] == corner
    area = out["spec"]["board"]["keepouts"][0]
    assert area["rect_mm"] == pytest.approx(rect)
    assert (area["layers"], area["copperpour"], area["vias"]) == (
        "all_copper", "not_allowed", "not_allowed")
    x, y = out["plan"]["poses"]["AE1"]["at_mm"]
    assert x == pytest.approx((rect[0] + rect[2]) / 2)
    assert rect[1] < y < rect[3]


def test_only_a_lane_around_the_feed_admits_tracks(ceramic):
    bars = [k for k in ceramic["spec"]["board"]["keepouts"] if k["tracks"] == "not_allowed"]
    spans = sorted((k["rect_mm"][0], k["rect_mm"][2]) for k in bars)
    assert spans == [pytest.approx((42.0, 43.5)), pytest.approx((44.5, 46.0))]
    assert all(k["allow_nets"] == ["ANT_FEED"] for k in bars)


def test_origin_moves_the_block_with_the_board(ceramic):
    moved = _plan(spec_edit=lambda s: s["board"].update(origin_mm=[100.0, 50.0]))
    for ref, pose in ceramic["plan"]["poses"].items():
        want = [pose["at_mm"][0] + 100.0, pose["at_mm"][1] + 50.0]
        assert moved["plan"]["poses"][ref]["at_mm"] == pytest.approx(want), ref


def test_row_is_one_straight_line_that_bends_once_at_the_feed(ceramic):
    lines = {ln["net"]: ln["points"] for ln in ceramic["plan"]["lines"]}
    row = {round(p[1], 4) for net, pts in lines.items() if net != "ANT_FEED" for p in pts}
    assert len(row) == 1
    feed, bend, *rest = lines["ANT_FEED"]
    assert feed[0] == bend[0] == 44.0
    assert {bend[1], *(p[1] for p in rest)} == row
    # antenna at the right end, radio at the left, in the order of the chain
    xs = [max(p[0] for p in lines[n]) for n in ceramic["plan"]["chain"]["nets"]]
    assert xs == sorted(xs)
    # the row clears the bare corner
    assert row.pop() < 20 - ALONG


def test_feed_length_is_the_sum_of_the_drawn_runs(ceramic):
    total = sum(math.dist(a, b) for ln in ceramic["plan"]["lines"]
                for a, b in pairwise(ln["points"]))
    assert ceramic["plan"]["feed_length_mm"] == pytest.approx(total, abs=0.01)
    assert total < 15.0


def test_crystal_pins_are_turned_away_from_the_antenna(ceramic):
    plan = ceramic["plan"]
    assert plan["crystal"]["ref"] == "Y1"
    assert plan["crystal"]["side"] == "far"
    poses = plan["poses"]
    assert math.dist(poses["Y1"]["at_mm"], poses["AE1"]["at_mm"]) > 10.0
    best = max(c["crystal"]["pins_to_antenna_mm"] for c in plan["candidates"]
               if c["fits"] and c["vendor_orientation"] and not c["satellites_left_out"])
    assert plan["crystal"]["pins_to_antenna_mm"] == best


def test_poses_are_written_as_held_board_poses(ceramic):
    parts = {p["ref"]: p for p in ceramic["spec"]["parts"]}
    for ref, pose in ceramic["plan"]["poses"].items():
        assert parts[ref]["pcb_at_mm"] == pose["at_mm"]
        assert parts[ref]["pcb_rotation_deg"] == pose["rotation_deg"]
        assert pose["rotation_deg"] % 90 == 0
    assert set(ceramic["plan"]["poses"]) == set(parts)
    assert ceramic["warnings"] == []


def test_fifty_ohms_on_the_line_but_not_on_the_ant_pin(ceramic):
    board = ceramic["spec"]["board"]
    assert {t["net"]: t["z0"] for t in board["impedance_targets"]} == dict.fromkeys(
        ("RF_50", "RF_OUT", "RF_TEE", "ANT_FEED"), 50.0)
    assert board["controlled_impedance"] is True
    line = ceramic["plan"]["line"]
    assert line["z0_ohm"] == pytest.approx(50.0, abs=0.5)
    # a 50 ohm microstrip on FR-4 is 1.5 to 2 times as wide as its dielectric is thick
    ratio = line["width_mm"] / 0.2104
    assert 1.4 < ratio < 2.1


def test_rf_antennas_row_carries_the_catalog_part(ceramic):
    (row,) = ceramic["spec"]["rf"]["antennas"]
    assert (row["ref"], row["mpn"]) == ("AE1", "2450AT18A0100001E")
    lo, hi = row["band_hz"]
    assert 2.3e9 < lo < row["f0_hz"] < hi < 2.6e9


def test_planning_a_planned_spec_changes_nothing(ceramic):
    _, args = _case()
    again = plan_rf_frontend(ceramic["spec"], **args)
    assert json.dumps(again, sort_keys=True) == json.dumps(ceramic, sort_keys=True)


def test_the_callers_spec_is_not_touched():
    spec, args = _case()
    before = copy.deepcopy(spec)
    assert plan_rf_frontend(spec, **args)["ok"]
    assert spec == before


def test_connector_has_no_clearance_and_no_antenna_row():
    out = _plan("ufl")
    assert out["ok"], out
    assert out["plan"]["antenna"] == {"ref": "J2", "kind": "connector", "mpn": None}
    assert not out["spec"]["board"].get("keepouts")
    assert "rf" not in out["spec"]


def test_both_poses_the_branch_and_keeps_its_connector_off_the_bare_corner():
    out = _plan("both")
    assert out["ok"], out
    assert out["plan"]["chain"]["branches"] == ["R3"]
    x, _ = out["plan"]["poses"]["J2"]["at_mm"]
    assert x < 46 - ACROSS


def test_run_y_puts_the_row_along_the_short_edge_and_warns():
    out = _plan(corner="top_left", run="y",
                spec_edit=lambda s: s["board"].update(size_mm=[46.0, 40.0]))
    assert out["ok"], out
    assert out["spec"]["board"]["keepouts"][0]["rect_mm"] == pytest.approx(
        [0, 0, ALONG, ACROSS])
    assert any("long edge" in w for w in out["warnings"])


def test_a_satellite_that_does_not_fit_is_left_to_the_placer():
    _, args = _case()
    sats = {**args["satellites"], "C8": [0.0, 0.0, 0]}       # on top of the radio
    out = _plan(satellites=sats)
    assert out["ok"], out
    assert "C8" not in out["plan"]["poses"]
    assert sum("C8" in w for w in out["warnings"]) == 2
    assert out["build_args"] == {"place_board": True}


def test_board_size_argument_fills_a_missing_size_only():
    out = _plan(spec_edit=lambda s: s["board"].pop("size_mm"), board_size_mm=[46, 20])
    assert out["ok"], out
    assert out["spec"]["board"]["size_mm"] == [46, 20]
    clash = _plan(board_size_mm=[50, 20])
    assert not clash["ok"]
    assert "contradicts" in clash["error"]


def test_an_existing_target_is_kept():
    out = _plan(spec_edit=lambda s: s["board"].update(
        impedance_targets=[{"net": "RF_50", "z0": 47.0}]))
    targets = {t["net"]: t["z0"] for t in out["spec"]["board"]["impedance_targets"]}
    assert targets["RF_50"] == 47.0
    assert targets["RF_OUT"] == 50.0


def _fem(spec: dict) -> None:
    """R1 becomes a three-terminal part, as an amplifier or switch would be."""
    part = next(p for p in spec["parts"] if p["ref"] == "R1")
    part.update(symbol="Transistor_BJT:BC847", footprint="Package_TO_SOT_SMD:SOT-23")
    next(n for n in spec["nets"] if n["name"] == "VDD")["nodes"].append(["R1", "3"])


def _bridge(spec: dict) -> None:
    next(n for n in spec["nets"] if n["name"] == "GND")["nodes"].remove(["C13", "2"])
    next(n for n in spec["nets"] if n["name"] == "RF_OUT")["nodes"].append(["C13", "2"])


@pytest.mark.parametrize(("edit", "kw", "words"), [
    (_fem, {}, ["R1", "two-terminal"]),
    (_bridge, {}, ["C13", "bridges"]),
    (lambda s: s["board"].update(size_mm=[20.0, 12.0]), {}, ["does not fit", "at least"]),
    (lambda s: s["board"].pop("size_mm"), {}, ["board_size_mm"]),
    (lambda s: s["board"].update(outline_polygon=[[0, 0], [9, 0], [9, 9]]), {},
     ["outline_polygon"]),
    (lambda s: s.update(rf={"antennas": ["AE1"]}), {}, ["rf"]),
    (None, {"antenna_ref": "AE9"}, ["AE9"]),
    (None, {"soc_ref": "U9"}, ["U9"]),
    (None, {"ant_pin": None}, ["ant_pin"]),
    (None, {"ant_pin": "99"}, ["99"]),
    (None, {"ant_net": "RF_50"}, ["RF_ANT_PIN", "RF_50"]),
    (None, {"ant_pin": None, "ant_net": "NOPE"}, ["NOPE"]),
    (None, {"antenna_mpn": "NOPE123"}, ["NOPE123"]),
    (None, {"corner": "middle"}, ["corner", "middle"]),
    (None, {"run": "z"}, ["run"]),
    (None, {"ground_nets": ["AGND"]}, ["AGND"]),
    (None, {"f0_hz": -1}, ["f0_hz"]),
    (None, {"band_hz": [2.5e9, 2.4e9]}, ["band_hz"]),
    (None, {"satellites": {"Q7": [0, 0, 0]}}, ["Q7"]),
    (None, {"satellites": {"L1": [0, 0, 0]}}, ["L1", "plan itself"]),
    (None, {"satellites": {"C8": [0, 0, 45]}}, ["C8", "90"]),
])
def test_refusals_name_the_cause(edit, kw, words):
    out = _plan(spec_edit=edit, **kw)
    assert out["ok"] is False
    assert set(out) == {"ok", "error"}
    for word in words:
        assert word in out["error"], out["error"]


def test_a_part_the_vendor_does_not_put_in_a_corner_is_refused():
    from silkrein.em.openems.chip_antenna import ChipAntenna, load_catalog
    entry = next(e for e in map(ChipAntenna.from_dict, load_catalog()["entries"])
                 if (e.mounting or {}).get("locations") and e.ground_clearance is not None
                 and "corner" not in [str(x).lower() for x in e.mounting["locations"]])
    out = _plan(antenna_mpn=entry.mpn)
    assert not out["ok"]
    assert entry.mpn in out["error"]
    assert "corner" in out["error"]


def test_a_part_the_vendor_feeds_at_the_corner_is_refused():
    """The plan feeds a chip from its inner end: 45 mm of line through the bare strip here."""
    out = _plan(antenna_mpn="0830AT54A2200001E")
    assert not out["ok"] and "feeds it at the board's corner" in out["error"]


@pytest.mark.parametrize(("kw", "words"), [
    ({"f0_hz": 2450}, ["Hz", "2450AT18A0100001E"]),              # typed in MHz
    ({"f0_hz": 5.8e9}, ["does not lie"]),
    ({"band_hz": [2400, 2483.5]}, ["does not lie"]),
    ({"band_hz": [2.4e9, 2.44e9], "f0_hz": 2.45e9}, ["f0_hz must lie in band_hz"]),
    ({"antenna_mpn": "1575AT43A0040001E"}, ["land mismatch", "7 mm"]),
    ({"antenna_mpn": "u.fl"}, ["shell", "ground"]),
    ({"antenna_mpn": 5}, ["antenna_mpn"]),
    ({"soc_ref": "L1", "ant_pin": "1"}, ["L1", "not a radio"]),
    ({"soc_ref": "AE1"}, ["both"]),
    ({"ground_nets": "GND"}, ["list of net names"]),
    ({"ground_nets": []}, ["list of net names"]),
    ({"board_size_mm": 46}, ["board_size_mm"]),
])
def test_wrong_units_and_swapped_arguments_are_refused(kw, words):
    out = _plan(**kw)
    assert out["ok"] is False, out["warnings"]
    for word in words:
        assert word in out["error"], out["error"]


@pytest.mark.parametrize(("board", "word"), [
    ({"size_mm": [46000, 20000]}, "in mm"),
    ({"size_mm": [math.nan, 20]}, "size"),
    ({"origin_mm": 5}, "origin_mm"),
    ({"origin_mm": [math.nan, 0]}, "origin_mm"),
    ({"layers": "4"}, "layers"),
    ({"impedance_targets": ["RF_50"]}, "impedance_targets"),
])
def test_bad_board_values_are_refused(board, word):
    out = _plan(spec_edit=lambda s: s["board"].update(board))
    assert out["ok"] is False
    assert word in out["error"], out["error"]


def test_a_connector_refuses_the_band_it_would_ignore():
    out = _plan("ufl", f0_hz=2.45e9)
    assert not out["ok"]
    assert "connector" in out["error"]


def test_a_chain_part_on_the_back_is_refused():
    out = _plan(spec_edit=lambda s: next(
        p for p in s["parts"] if p["ref"] == "L1").update(layer="B.Cu"))
    assert not out["ok"]
    assert "['L1'] are on the back" in out["error"]


def test_a_radio_wired_straight_to_the_antenna_is_refused():
    spec, args = _case("ufl")
    nets = {n["name"]: n for n in spec["nets"]}
    nets["RF_ANT_PIN"]["nodes"].append(["J2", "1"])
    nets["RF_OUT"]["nodes"].remove(["J2", "1"])
    out = plan_rf_frontend(spec, **args)
    assert not out["ok"]
    assert "directly" in out["error"]


def test_a_band_inside_the_catalogs_is_kept():
    out = _plan(band_hz=[2.4e9, 2.4835e9])
    assert out["plan"]["rf_antenna"]["band_hz"] == [2.4e9, 2.4835e9]
    assert out["plan"]["rf_antenna"]["f0_hz"] == 2.45e9


def test_each_net_gets_the_width_of_its_own_target():
    line = _plan(spec_edit=lambda s: s["board"].update(
        impedance_targets=[{"net": "RF_50", "z0": 45.0}]))["plan"]["line"]
    # a lower impedance is a wider line; the feed keeps its 50 ohm
    assert line["widths_mm"]["RF_50"] > line["widths_mm"]["RF_OUT"]
    assert line["width_mm"] == line["widths_mm"]["ANT_FEED"]
    assert line["z0_ohm"] == pytest.approx(50.0, abs=0.5)


def test_a_grounded_solder_anchor_is_named():
    out = _plan(spec_edit=lambda s: next(
        n for n in s["nets"] if n["name"] == "GND")["nodes"].append(["AE1", "2"]))
    assert any("AE1 pad 2" in w and "NC" in w for w in out["warnings"])


def test_a_branch_back_to_the_radio_does_not_move_the_radio(ceramic):
    def sense(spec: dict) -> None:
        spec["parts"].append({"ref": "R9", "value": "1M", "symbol": "Device:R",
                              "footprint": "Resistor_SMD:R_0402_1005Metric"})
        next(n for n in spec["nets"] if n["name"] == "RF_OUT")["nodes"].append(["R9", "1"])
        spec["nets"].append({"name": "SENSE", "nodes": [["R9", "2"], ["U1", "4"]]})
    out = _plan(spec_edit=sense)
    assert out["ok"], out
    assert any("R9 branches off" in w for w in out["warnings"])
    # the radio still ends the row: its ANT pin is on the line
    row = out["plan"]["lines"][0]["points"][0][1]
    assert out["plan"]["poses"]["U1"]["at_mm"][1] == pytest.approx(row - 0.2)


def test_auto_does_not_recommend_auto():
    out = _plan(spec_edit=lambda s: s["board"].update(size_mm=[24.0, 14.0]))
    assert out["ok"], out
    note = next(w for w in out["warnings"] if "antenna's side" in w)
    assert "corner='auto'" not in note


def test_a_part_whose_vendor_prints_a_trace_on_the_far_pad_is_named(ceramic, monkeypatch):
    """The plan leaves that pad alone, and the trace is part of the antenna."""
    from silkrein.em.openems import chip_element
    assert not any("printed trace" in w for w in ceramic["warnings"])
    monkeypatch.setattr(chip_element, "has_far_pad_trace", lambda _id: True)
    assert any("AE1" in w and "printed trace" in w for w in _plan()["warnings"])


def test_which_parts_have_a_trace_on_the_far_pad():
    from silkrein.em.openems.chip_element import has_far_pad_trace
    assert has_far_pad_trace("johanson-0830at54a2200001e")
    assert not has_far_pad_trace("johanson-2450at18a0100001e")
    assert not has_far_pad_trace("nobody-knows-it")
