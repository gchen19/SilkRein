"""SR-3161 — no build writes a differential class below the fab's floors.

SR-2555 bounded a DECLARED target on a held stackup by the fab's track and
clearance floors. Two paths were left alone and still wrote a pair the fab
cannot make, measured on origin/main a0c3b823d (``jlcpcb_4layer``, floors
0.127 / 0.127 mm):

* the class's built-in 90 ohm target on JLC04161H-1080 (held stackup, no
  entry): ``DiffPair_USB`` 0.112 / 0.15 mm, a "NOT clamped" warning and a
  ``zdiff90`` rule;
* the default height solve, ``zdiff: 100`` on In1.Cu: 0.086 / 0.15 mm,
  ``zdiff100`` rule;
* the default height solve, ``gap_mm: 0.05``: solved to 0.033 mm at 0.05, then
  the gap clamped to 0.127 mm AFTER the solve — a 0.033 / 0.127 mm class beside
  a rule saying 90 ohm at 0.05 mm.

Now a solve that lands below a floor goes through SR-2555's bounded rule
(``diff_pair_held.bounded_class_target``): the class's template gap is widened
when it is not the caller's, a caller's sub-floor gap is refused, and a refusal
writes no solved geometry and no rule. A solve that lands on or above both
floors is written exactly as before (byte identity is measured in the PR).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.core.analysis.tline import layer_geometry
from silkrein.core.authoring.board_spec_mask import analysis_stack
from silkrein.core.authoring.diff_pair_held import pair_floors, solve_pair

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.board_spec_parse import parse_board_spec
from kicad_mcp.authoring.board_spec_validate import validate_against_fab
from kicad_mcp.authoring.diff_pair_impedance import diff_targets_from_dru

PAIR = ["USB_D+", "USB_D-"]
FLOOR = 0.127


def _board(*targets, solve: str | None = None, **extra) -> dict:
    b = {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
         "impedance_targets": list(targets), **extra}
    if solve:
        b["impedance_solve"] = solve
    return b


def _spec(*targets, solve: str | None = None, **extra) -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]}],
        "nets": [
            {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]},
            {"name": "USB_D+", "nodes": [["U1", "3"], ["J1", "3"]]},
            {"name": "USB_D-", "nodes": [["U1", "4"], ["J1", "4"]]}],
        "board": _board(*targets, solve=solve, **extra)}


def _build(tmp_path: Path, spec: dict) -> tuple[dict, dict, dict]:
    res = build_project(spec, str(tmp_path), project_name="b", schematic=False)
    assert res["ok"], res.get("reason")
    pro = json.loads((tmp_path / "b.kicad_pro").read_text())
    usb = {c["name"]: c for c in pro["net_settings"]["classes"]}["DiffPair_USB"]
    (rec,) = res["diff_pair_impedance"]
    return res, usb, rec


def _no_sub_floor_pair(usb: dict) -> None:
    assert usb["diff_pair_width"] >= FLOOR and usb["track_width"] >= FLOOR
    assert usb["diff_pair_gap"] >= FLOOR


def test_the_builtin_usb_target_on_a_held_stackup_widens_the_gap(tmp_path):
    """Row 1: was 0.112 / 0.15 mm with a 90 ohm rule."""
    res, usb, rec = _build(tmp_path, _spec(solve="width", fab_stackup="JLC04161H-1080"))
    assert (rec["source"], rec["status"], rec["floor_bounded"]) == ("default", "solved", True)
    assert (rec["gap_source"], rec["gap_widened_from"]) == ("widened", "class_template")
    # the same pair the declared 90 ohm entry gets on this stackup (SR-2555)
    assert (rec["width_mm"], rec["gap_mm"]) == (0.13, 0.25)
    assert (usb["diff_pair_width"], usb["track_width"], usb["diff_pair_gap"]) == (
        0.13, 0.13, 0.25)
    assert rec["achieved_zdiff_ohm"] == pytest.approx(90, rel=0.02)
    _no_sub_floor_pair(usb)
    assert not any("NOT clamped" in w for w in res["warnings"])
    assert any("0.15 mm class template gap" in w and "widened to 0.25 mm" in w
               for w in res["warnings"])
    assert diff_targets_from_dru(tmp_path / "b.kicad_dru") == {"DiffPair_USB": 90.0}
    assert "(constraint diff_pair_gap (opt 0.25mm))" in (tmp_path / "b.kicad_dru").read_text()


@pytest.mark.parametrize(("target", "status", "gap_source"), [
    # row 2: was 0.086 / 0.15 mm with a zdiff100 rule
    ({"pair": PAIR, "zdiff": 100, "layer": "In1.Cu"}, "below_width_floor", "class_template"),
    # row 3: was 0.033 / 0.127 mm with a rule saying 90 ohm at 0.05 mm
    ({"pair": PAIR, "zdiff": 90, "gap_mm": 0.05}, "below_gap_floor", "caller"),
], ids=["zdiff100_In1", "gap_0.05"])
def test_the_height_solve_refuses_a_pair_below_a_floor(tmp_path, target, status, gap_source):
    res, usb, rec = _build(tmp_path, _spec(target, solve="height"))
    assert (rec["feasible"], rec["status"], rec["floor_bounded"]) == (False, status, True)
    assert rec["gap_source"] == gap_source and "width_mm" not in rec
    assert (usb["diff_pair_width"], usb["track_width"], usb["diff_pair_gap"]) == (
        0.2, 0.2, 0.15)                   # the template, untouched
    _no_sub_floor_pair(usb)
    assert diff_targets_from_dru(tmp_path / "b.kicad_dru") == {}
    assert any("is NOT met" in w and status in w for w in res["warnings"])
    assert not any("NOT clamped" in w for w in res["warnings"])


def test_a_solve_on_or_above_the_floors_takes_the_old_path(tmp_path):
    """The control: the built-in target under the height solve is 0.138 mm at
    the 0.15 mm template gap, above both floors — written as before."""
    _, usb, rec = _build(tmp_path, _spec())
    assert (rec["width_mm"], rec["gap_mm"], rec["source"]) == (0.138, 0.15, "default")
    assert "floor_bounded" not in rec and "status" not in rec
    assert (usb["diff_pair_width"], usb["diff_pair_gap"]) == (0.138, 0.15)


def test_a_start_gap_is_widened_and_one_below_the_floor_falls_back():
    board = parse_board_spec(_board(solve="width", fab_stackup="JLC04161H-1080"),
                             validate_fab=False)
    geo, floors = layer_geometry(analysis_stack(board), "F.Cu"), pair_floors(board)
    fits = solve_pair(geo, 85, floors, start_gap_mm=0.2)
    assert fits["gap_source"] == "class_template" and fits["gap_mm"] == 0.2
    low = solve_pair(geo, 85, floors, start_gap_mm=0.1)
    assert low["gap_source"] == "fab_min_clearance" and low["gap_mm"] == 0.15


@pytest.mark.parametrize("solve", [None, "width"], ids=["height", "held"])
def test_validate_against_fab_lists_a_refused_pair(solve):
    """To-do 2: a refused differential entry is a warning, as a refused
    single-ended one is; a pair that fits adds nothing."""
    bad = [{"pair": PAIR, "zdiff": 90, "gap_mm": 0.05},
           {"netclass": "DiffPair_USB", "zdiff": 100, "layer": "In1.Cu"}]
    extra = {"fab_stackup": "JLC04161H-1080"} if solve else {}
    rep = validate_against_fab(parse_board_spec(
        _board(*bad, solve=solve, **extra), validate_fab=False))
    hits = [w for w in rep["warnings"] if w["rule"] == "impedance differential"]
    assert [(w["net"], w["status"]) for w in hits] == [
        ("USB_D+/USB_D-", "below_gap_floor"), ("DiffPair_USB", "below_width_floor")]
    assert all("is NOT met" in w["message"] for w in hits)
    good = validate_against_fab(parse_board_spec(
        _board({"pair": PAIR, "zdiff": 85, "gap_mm": 0.2}), validate_fab=False))
    assert not [w for w in good["warnings"] if w["rule"] == "impedance differential"]
