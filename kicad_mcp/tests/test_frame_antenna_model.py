"""The metal-frame antenna's geometry: what is drawn, and what is refused.

The expected numbers are worked by hand from the device's own dimensions, on a
150 x 72 x 8 mm phone with a 2 mm rim and a 2 mm slot: chassis x 4..68, y 4..146.
"""
from __future__ import annotations

import copy
import itertools

import pytest
from silkroute.em.openems import frame_antenna as fa
from silkroute.em.openems.bodies import parse_bodies
from silkroute.em.openems.frame_antenna_tool import openems_frame_antenna

BASE = {
    "device": {"length_mm": 150, "width_mm": 72, "thickness_mm": 8},
    "frame": {"height_mm": 5, "width_mm": 2, "clearance_mm": 2},
    "cuts": [{"side": "bottom", "at_mm": 14}, {"side": "bottom", "at_mm": 62}],
    "feed": {"side": "bottom", "at_mm": 26},
    "tuners": [{"side": "bottom", "at_mm": 45, "states": ["open", "8.2nH"]}],
    "grounds": [{"side": "bottom", "at_mm": 18.5}],
    "extras": {"battery": True, "screen": True, "back_glass": True},
}
BANDS = {"mid": [1.71e9, 2.17e9]}


def _spec(**over) -> fa.FrameSpec:
    return fa.parse_spec(**{**copy.deepcopy(BASE), **over})


def _metal_at(layout: fa.Layout, x: float, y: float, z: float) -> list[str]:
    """Names of the metal boxes holding a point."""
    return [b["name"] for b in layout.bodies if b["material"] == "metal" and all(
        b[f"{ax}_mm"][0] <= v <= b[f"{ax}_mm"][1]
        for ax, v in (("x", x), ("y", y), ("z", z)))]


def test_segment_and_arm_lengths_are_the_ones_on_the_drawing():
    lay = fa.build_layout(_spec())
    # cuts are 1.5 wide: the fed piece runs 14.75 .. 61.25, the rest of the rim
    # is the 444 mm perimeter less that and less both gaps
    assert lay.antenna["length_mm"] == 46.5
    other = [s for s in lay.segments if not s["ports"]]
    assert [s["length_mm"] for s in other] == [444 - 46.5 - 3.0]
    arms = {a["to"]: a for a in lay.antenna["arms"]}
    assert arms["cuts[1]"]["length_mm"] == 61.25 - 18.5
    assert arms["cuts[1]"]["quarter_wave_in_air_hz"] == pytest.approx(
        299792458 / (4 * 0.04275), abs=1e6)
    assert arms["cuts[0]"]["length_mm"] == 18.5 - 14.75


def test_cuts_are_open_and_the_unused_rim_is_bonded():
    lay = fa.build_layout(_spec())
    mid = -0.75                                      # middle of the chassis plate
    assert not _metal_at(lay, 14, 149, mid)          # in the cut
    assert _metal_at(lay, 13, 149, mid)
    assert _metal_at(lay, 40, 149, mid)              # the arm
    assert not _metal_at(lay, 40, 147, mid)          # its slot
    assert _metal_at(lay, 18.5, 147, mid) == ["grounds[0]"]
    for x, y in ((3, 75), (69, 75), (36, 3), (8, 147), (66, 147)):   # bonds
        assert _metal_at(lay, x, y, mid), (x, y)


def test_ports_bridge_the_slot_across_every_side():
    lay = fa.build_layout(_spec(
        cuts=[{"side": "bottom", "at_mm": 62}, {"side": "left", "at_mm": 40}],
        frame={"height_mm": 5, "width_mm": 2,
               "clearance_mm": {"top": 1, "bottom": 3, "left": 1.5, "right": 1}},
        tuners=[{"side": "left", "at_mm": 90, "states": ["open"]}]))
    feed, tuner = lay.ports
    assert (feed["at"], feed["gap_mm"], feed["direction"]) == ([26, 146.5], 3, "y")
    assert (tuner["at"], tuner["gap_mm"], tuner["direction"]) == ([2.75, 90], 1.5, "x")
    # the segment runs round the bottom-left corner: 61.25 along the bottom, 109.25 up
    assert lay.antenna["length_mm"] == pytest.approx(61.25 + 150 - 40.75)


def _joined_to(layout: fa.Layout, first: str) -> set[str]:
    """Names of the metal boxes in contact with ``first``, box to box, an edge
    in common counting: two boxes that share a mesh line are one conductor."""
    metal = {b["name"]: b for b in layout.bodies if b["material"] == "metal"}
    found, todo = {first}, [first]
    while todo:
        a = metal[todo.pop()]
        for name, b in metal.items():
            if name not in found and all(
                    min(a[k][1], b[k][1]) >= max(a[k][0], b[k][0]) - 1e-9
                    for k in ("x_mm", "y_mm", "z_mm")):
                found.add(name)
                todo.append(name)
    return found


@pytest.mark.parametrize("cuts", [
    BASE["cuts"],
    [{"side": "bottom", "at_mm": 2.75}, {"side": "bottom", "at_mm": 62}],       # at the corner
    [{"side": "bottom", "at_mm": 2.75}, {"side": "bottom", "at_mm": 69.25}],
    [{"side": "left", "at_mm": 147.25}, {"side": "right", "at_mm": 130}],
    [{"side": "right", "at_mm": 147.25}, {"side": "left", "at_mm": 100}],
])
@pytest.mark.parametrize("clearance", [2, {"top": 1, "bottom": 6, "left": 1, "right": 3}])
def test_only_a_strap_joins_the_fed_segment_to_the_chassis(cuts, clearance):
    frame = {**BASE["frame"], "clearance_mm": clearance}
    extras = {"battery": True, "screen": {"metal_inset_mm": 3}, "back_glass": True}
    bare = fa.build_layout(_spec(cuts=cuts, frame=frame, grounds=None, extras=extras))
    arm = next(n for n in _metal_at(bare, 40, 149, -0.75) if n.startswith("rim"))
    joined = _joined_to(bare, arm)
    assert all(n.startswith(arm.split(".")[0] + ".") for n in joined), joined
    strapped = fa.build_layout(_spec(cuts=cuts, frame=frame, extras=extras))
    assert "chassis" in _joined_to(strapped, arm)


def test_uncut_rim_is_a_closed_slot_between_its_straps():
    lay = fa.build_layout(_spec(
        cuts=None, grounds=[{"side": "bottom", "at_mm": 10}, {"side": "bottom", "at_mm": 62}]))
    assert lay.antenna["kind"].startswith("closed slot")
    assert not _metal_at(lay, 40, 147, -0.75)
    assert _metal_at(lay, 3, 75, -0.75)
    # bonded the long way round, strap centre to strap centre
    assert lay.segments[0]["bonded_mm"] == 444 - 52


def test_run_between_two_straps_without_a_port_is_bonded():
    lay = fa.build_layout(_spec(
        tuners=None, grounds=[{"side": "bottom", "at_mm": 35}, {"side": "bottom", "at_mm": 50}]))
    assert _metal_at(lay, 42, 147, -0.75)
    assert not _metal_at(lay, 30, 147, -0.75)
    assert not _metal_at(lay, 57, 147, -0.75)


def test_every_metal_face_near_the_slot_has_a_mesh_line():
    lay = fa.build_layout(_spec())
    for v in (0, 2, 4, 13.25, 14.75, 61.25, 62.75, 25, 27, 44, 46, 17, 20, 68, 70, 72):
        assert v in lay.keep["x"], v
    for v in (4, 146, 148, 150):
        assert v in lay.keep["y"], v
    for vals in lay.keep.values():
        assert min(b - a for a, b in itertools.pairwise(vals)) >= 0.35 - 1e-9


def test_bodies_are_ones_the_solver_accepts():
    spec = _spec(extras={"screen": {"metal_inset_mm": 3}, "battery": {
        "size_mm": [40, 80], "center_mm": [30, 70], "thickness_mm": 2}})
    prims = parse_bodies(fa.build_layout(spec).bodies, board_bbox_mm=(31, 70, 41, 80),
                         z_board_mm=(0.0, 1.5), f_hz=2e9)
    names = {p["name"]: p for p in prims}
    assert names["battery"]["z"] == (-2.0, 0.0)          # hangs under the chassis
    assert names["screen_back"]["z"][0] == 1.5
    assert names["cover_glass"]["material"]["eps_r"] == 7.0
    # 8 mm of device centred on the 1.5 mm chassis
    assert names["cover_glass"]["z"][1] == pytest.approx(0.75 + 4.0)


def test_coupon_is_a_board_the_reader_takes(tmp_path):
    text = fa.write_coupon(_spec(), tmp_path / "c.kicad_pcb").read_text()
    assert text.count("(") == text.count(")")
    assert text.count("gr_poly") == 2 and text.count("gr_line") == 4
    assert "(xy 31 70)" in text and "(xy 41 80)" in text


@pytest.mark.parametrize(("over", "says"), [
    ({"device": {"length_mm": 150, "width_mm": 72}}, "missing ['thickness_mm']"),
    ({"device": {**BASE["device"], "weight": 1}}, "unknown ['weight']"),
    ({"frame": {**BASE["frame"], "gap": 1}}, "unknown ['gap']"),
    ({"frame": {**BASE["frame"], "height_mm": 9}}, "frame.height_mm"),
    ({"frame": {**BASE["frame"], "clearance_mm": {"top": 1}}}, "missing"),
    ({"cuts": [{"side": "bottom", "at_mm": 14, "gap": 2}]}, "unknown ['gap']"),
    ({"cuts": [{"side": "south", "at_mm": 14}]}, "cuts[0].side"),
    ({"cuts": [{"side": "bottom", "at_mm": 1}]}, "clear of the corner"),
    ({"cuts": [{"side": "bottom", "at_mm": 14, "gap_mm": 0.4}]}, "cuts[0].gap_mm"),
    ({"frame": {**BASE["frame"], "fill": "metal"}}, "frame.fill"),
    ({"frame": {**BASE["frame"], "fill": {"eps_r": 3.7, "tan_d": 0.01}}}, "unknown ['tan_d']"),
    ({"frame": {**BASE["frame"], "fill": {"eps_r": float("nan")}}}, "frame.fill.eps_r"),
    ({"feed": {"side": "bottom", "at_mm": 14}}, "overlap"),
    ({"feed": {"side": "bottom", "at_mm": 45}}, "feed"),
    ({"feed": {"side": "bottom", "at_mm": "26"}}, "must be a number"),
    ({"feed": {"side": "bottom", "at_mm": True}}, "must be a number"),
    ({"cuts": None}, "at least two grounds"),
    ({"tuners": [{"side": "bottom", "at_mm": 45, "states": []}]}, "non-empty"),
    ({"tuners": [{"side": "bottom", "at_mm": 45, "states": ["8 ohm"]}]}, "8 ohm"),
    ({"tuners": [{"side": "bottom", "at_mm": 45, "states": ["1nH", {"l_nh": 1}]}]}, "repeats"),
    ({"tuners": [{"side": "bottom", "at_mm": 45, "states": ["open"],
                  "switch": {"ron": 1}}]}, "unknown ['ron']"),
    ({"tuners": [BASE["tuners"][0]] * 3}, "at most 2 tuners"),
    ({"extras": {"camera": True}}, "unknown ['camera']"),
    ({"extras": {"battery": {"size_mm": [66, 80]}}}, "past the chassis"),
    ({"extras": {"battery": {"size_mm": [float("nan"), 80]}}}, "size_mm[0]"),
    ({"extras": ["battery"]}, "extras must be a dict"),
    ({"extras": {"battery": {"thickness_mm": 5}}}, "under the chassis"),
    ({"extras": {"back_glass": {"material": "unobtainium"}}}, "unobtainium"),
    ({"bands": {"mid": [2.17e9, 1.71e9]}}, "bands['mid']"),
    ({"bands": {"mid": [1710, 2170]}}, "bands['mid']"),
    ({"bands": {}}, "bands must be"),
    ({"bar_db": 6}, "bar_db"),
    ({"cell_mm": 20}, "cell_mm"),
    ({"cell_mm": "2"}, "cell_mm"),
])
def test_bad_input_is_refused_by_name(over, says):
    out = openems_frame_antenna(**{**copy.deepcopy(BASE), "bands": BANDS,
                                   "preview": True, **over})
    assert out["ok"] is False
    assert says in out["error"]


def test_preview_describes_without_solving():
    out = openems_frame_antenna(**copy.deepcopy(BASE), bands=BANDS, preview=True)
    assert out["ok"] and out["runs_needed"] == 2 and out["ports"] == ["feed", "t1"]
    assert ["feed", "t1"] in [s["ports"] for s in out["segments"]]
    assert "assumed" in out["switches"]["t1"]["basis"]
    assert {"chassis", "battery", "cover_glass"} <= {b["name"] for b in out["bodies"]}


def test_an_empty_dict_of_sizes_is_the_defaults_and_false_is_off():
    def drawn(extras):
        return {b["name"] for b in fa.build_layout(_spec(extras=extras)).bodies}
    assert drawn({"battery": {}, "screen": {}, "back_glass": {}}) == drawn(BASE["extras"])
    assert not {"battery", "cover_glass"} & drawn({"battery": False, "screen": None})


def test_things_a_reader_would_miss_are_said():
    top = fa.build_layout(_spec(feed={"side": "top", "at_mm": 26}, tuners=None))
    assert any("grounds[0] is not on the fed segment" in w for w in top.warnings)
    wide = fa.build_layout(_spec(device={"length_mm": 72, "width_mm": 150, "thickness_mm": 8},
                                 extras=None))
    assert any("150 mm wide and 72 mm long" in w for w in wide.warnings)


def test_ungrounded_and_misplaced_ports_are_said():
    lay = fa.build_layout(_spec(grounds=None, tuners=[
        {"side": "top", "at_mm": 36, "states": ["open"]}]))
    assert any("no ground strap" in w for w in lay.warnings)
    assert any("not on the fed segment" in w for w in lay.warnings)
