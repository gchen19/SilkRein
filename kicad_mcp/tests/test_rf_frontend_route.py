"""The planned block survives a build, and ``route_rf_chain`` draws its line.

Pad positions are read back from the emitted board, so the poses are checked by a
parser that has no part in choosing them.
"""
from __future__ import annotations

import copy
import json
import math
import shutil
import subprocess

import pytest
from silkroute.analysis.analysis.pdn import _parse_pcb
from silkroute.authoring.authoring.project_builder import build_project
from silkroute.authoring.authoring.rf_frontend import plan_rf_frontend
from silkroute.authoring.authoring.rf_frontend_ground import (
    _box_gap,
    _outline_gap,
    segment_gap,
)
from silkroute.authoring.authoring.rf_frontend_route import _net_field, route_rf_chain
from silkroute.authoring.authoring.templates import synthesize_from_template


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tpl = synthesize_from_template("ble_soc_antenna", {"antenna": "ceramic"})
    out = plan_rf_frontend(tpl["spec"], **tpl["achieved"]["plan_args"])
    assert out["ok"], out
    where = tmp_path_factory.mktemp("rf_frontend")
    result = build_project(out["spec"], where, project_name="ble", schematic=False,
                           **out["build_args"])
    return where, out["plan"], result


@pytest.fixture
def board(built, tmp_path):
    where, plan, _ = built
    for f in where.glob("ble.kicad_*"):
        if f.is_file():
            shutil.copy(f, tmp_path / f.name)
    return tmp_path / "ble.kicad_pcb", copy.deepcopy(plan)


def test_every_line_point_is_a_pad_of_its_net_except_the_bend(built):
    where, plan, _ = built
    pcb = _parse_pcb(where / "ble.kicad_pcb")
    pads = [(pcb["net_names"].get(p.net_id), p.world_at) for p in pcb["pads"].values()]
    missing = [(ln["net"], pt) for ln in plan["lines"] for pt in ln["points"]
               if not any(n == ln["net"] and math.dist(at, pt) < 0.01 for n, at in pads)]
    assert [m[0] for m in missing] == ["ANT_FEED"]


def test_build_grades_the_antenna_and_leaves_only_the_feed_open(built):
    _, _, result = built
    rules = result["antenna"]["antennas"]["AE1"]["rules"]
    status = {k: v["status"] for k, v in rules.items()}
    assert "fail" not in status.values()
    assert status["chip_clearance_vs_catalog"] == "pass"
    assert status["chip_mounting_location"] == "pass"
    assert status["antenna_keepout_clear"] == "pass"
    assert status["chip_feed_impedance"] == "unverified"
    assert result["outline_ok"] is True


def test_route_draws_the_plan_and_nothing_else(board):
    pcb, plan = board
    out = route_rf_chain(str(pcb), plan)
    assert out["ok"], out
    tracks = _parse_pcb(pcb)["tracks"]
    line = [t for t in tracks if _parse_pcb(pcb)["net_names"][t.net_id] != "GND"]
    assert len(line) == out["tracks"] == sum(len(ln["points"]) - 1 for ln in plan["lines"])
    assert out["length_mm"] == pytest.approx(plan["feed_length_mm"], abs=0.02)
    assert set(out["nets"]) == set(plan["chain"]["nets"])
    assert out["widths_mm"]["ANT_FEED"] == plan["line"]["width_mm"]
    # a 0.4 mm pitch pin is 0.2 mm wide, which leaves 0.2 mm to the pin beside it
    assert out["widths_mm"]["RF_ANT_PIN"] == pytest.approx(0.2)
    assert out["min_clearance_mm"] == pytest.approx(0.2, abs=0.001)
    assert pcb.read_text(encoding="utf-8").count("(locked yes)") >= out["tracks"]


def test_every_shunt_and_the_radio_reach_the_ground_plane_at_once(board):
    pcb, plan = board
    out = route_rf_chain(str(pcb), plan)
    parsed = _parse_pcb(pcb)
    vias = [v.at for v in parsed["vias"] if parsed["net_names"][v.net_id] == "GND"]
    assert len(vias) == len(parsed["vias"]) == out["ground_vias"]
    assert out["warnings"] == []

    def nearest(ref, num):
        at = parsed["pads"][ref, num].world_at
        return min(math.dist(at, v) for v in vias)
    # pad half length 0.28 + gap 0.1 + via radius 0.3, or on the diagonal a little more
    assert all(nearest(ref, "2") < 0.9 for ref in ("C13", "C14", "L5", "C7"))
    x, y = parsed["pads"]["U1", "49"].world_at
    assert sum(abs(v[0] - x) < 2.0 and abs(v[1] - y) < 2.0 for v in vias) == 9
    # C3 returns to the radio's own ground pin (31), which a stub joins to that pad
    c3, pin = (parsed["pads"][k].world_at for k in (("C3", "2"), ("U1", "31")))
    ends = [{tuple(t.start), tuple(t.end)} for t in parsed["tracks"]]
    assert any(any(math.dist(e, c3) < 0.01 for e in pair) for pair in ends)
    assert sum(any(math.dist(e, pin) < 0.01 for e in pair) for pair in ends) == 2


def test_ground_vias_can_be_left_out(board):
    pcb, plan = board
    out = route_rf_chain(str(pcb), plan, ground_vias=False)
    assert out["ok"], out
    assert out["ground_vias"] == 0
    assert _parse_pcb(pcb)["vias"] == []


def test_a_pad_with_no_room_for_a_via_is_named(board):
    pcb, plan = board
    plan["ground"]["outline_mm"] = [0, 0, 46, 14.0]      # the shunts hang over this edge
    out = route_rf_chain(str(pcb), plan)
    assert out["ok"], out
    assert any("C13.2" in w and "by hand" in w for w in out["warnings"])


def test_distances_between_runs_and_shapes():
    assert segment_gap((0, 0), (10, 0), (5, -1), (5, 1)) == 0.0
    assert segment_gap((0, 0), (10, 0), (0, 2), (10, 2)) == pytest.approx(2.0)
    assert segment_gap((0, 0), (1, 0), (4, 4), (4, 4)) == pytest.approx(5.0)
    assert _box_gap((3, 0), (3, 4), (0, 0, 2, 2)) == pytest.approx(1.0)
    assert _box_gap((-1, 1), (3, 1), (0, 0, 2, 2)) == 0.0
    ell = [(0, 0), (4, 0), (4, 1), (1, 1), (1, 4), (0, 4)]
    assert _outline_gap((0.5, 3), ell) == 0.0
    assert _outline_gap((2, 2), ell) == pytest.approx(1.0)


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_drc_has_no_error_after_the_line_is_drawn(board):
    pcb, plan = board
    assert route_rf_chain(str(pcb), plan)["ok"]
    report = pcb.parent / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--severity-error", "--format", "json",
                    "-o", str(report), str(pcb)], check=True, capture_output=True)
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["violations"] == []
    line = set(plan["chain"]["nets"])
    text = json.dumps(data["unconnected_items"])
    assert not [n for n in line if f"[{n}]" in text]


def test_a_second_call_refuses_and_writes_nothing(board):
    pcb, plan = board
    assert route_rf_chain(str(pcb), plan)["ok"]
    before = pcb.read_bytes()
    out = route_rf_chain(str(pcb), plan)
    assert not out["ok"]
    assert "already have tracks" in out["error"]
    assert pcb.read_bytes() == before


def test_out_path_leaves_the_input_alone(board, tmp_path):
    pcb, plan = board
    before = pcb.read_bytes()
    out = route_rf_chain(str(pcb), plan, out_path=str(tmp_path / "routed.kicad_pcb"))
    assert out["ok"], out
    assert pcb.read_bytes() == before
    assert (tmp_path / "routed.kicad_pcb").exists()


@pytest.mark.parametrize("item", [
    '(segment (start 44 14) (end 45.5 14) (width 0.2) (layer "F.Cu") {net} (uuid "{uid}"))',
    '(segment (start 43 14.5) (end 45 14.5) (width 0.2) (layer "F.Cu") {net} (uuid "{uid}"))',
    '(via (at 44.3 14.5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") {net} (uuid "{uid}"))',
])
def test_a_line_across_other_copper_is_refused(board, item):
    pcb, plan = board
    text = pcb.read_text(encoding="utf-8")
    row = item.format(net=_net_field(text, "VDD"), uid="00000000-0000-4000-8000-000000000001")
    pcb.write_text(text.rstrip()[:-1] + row + "\n)\n", encoding="utf-8")
    before = pcb.read_bytes()
    out = route_rf_chain(str(pcb), plan)
    assert out["ok"] is False, out
    assert "of net 'VDD'" in out["error"]
    assert pcb.read_bytes() == before


def test_each_net_is_drawn_at_its_own_width(board):
    pcb, plan = board
    plan["line"]["widths_mm"]["RF_50"] = 0.4
    out = route_rf_chain(str(pcb), plan)
    assert out["ok"], out
    assert (out["widths_mm"]["RF_50"], out["widths_mm"]["RF_OUT"]) == (0.4, 0.348)


def _shift(plan: dict) -> None:
    for ln in plan["lines"]:
        ln["points"] = [[x + 1.0, y] for x, y in ln["points"]]


@pytest.mark.parametrize(("edit", "width", "word"), [
    (_shift, None, "plan it again"),
    (lambda p: p.pop("lines"), None, "plan_rf_frontend"),
    (lambda p: p["lines"][0].update(points=["a", "b"]), None, "plan_rf_frontend"),
    (lambda p: p["lines"][0].update(points=[[math.nan, 1.0], [2.0, 1.0]]), None,
     "plan_rf_frontend"),
    (None, math.nan, "width_mm"),
    (lambda p: p.update(line={"width_mm": None}), None, "width_mm"),
    (None, 0.0, "width_mm"),
    (lambda p: p.update(ground={"radio": 5}), None, "'ground' block"),
    (None, True, "width_mm"),
    (None, 5.0, "of another net"),
])
def test_route_refusals(board, edit, width, word):
    pcb, plan = board
    before = pcb.read_bytes()
    if edit is not None:
        edit(plan)
    out = route_rf_chain(str(pcb), plan, width_mm=width)
    assert out["ok"] is False
    assert word in out["error"], out["error"]
    assert pcb.read_bytes() == before


def test_a_missing_board_is_an_error_not_a_crash(built, tmp_path):
    out = route_rf_chain(str(tmp_path / "none.kicad_pcb"), built[1])
    assert out["ok"] is False
