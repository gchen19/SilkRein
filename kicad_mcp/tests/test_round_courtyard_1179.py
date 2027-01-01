"""#1179: a build compares the round or slanted courtyard of a fixed part as it is drawn.

Two fixed parts whose 0.25 mm margins touch were "legality not established" when one of them drew
a circle, an arc or a slanted side, or stood at an odd angle, in every pose: a good pair looked
the same as a bad one. ``check_placement`` compared the same file without trouble.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess

import pytest

from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.outline_fit import unjudged_courtyard_pairs
from kicad_mcp.authoring.pcb.placer_types import CASCADE
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._tight_courtyard_footprint import library_footprint

# The courtyard of a radial capacitor of 8 mm: a circle round x = 1.75, off the origin.
_ROUND = "(fp_circle (center 1.75 0) (end 6 0)"
_BOX = "(fp_rect (start -1.48 -0.73) (end 1.48 0.73)"
_TRIANGLE = "(fp_poly (pts (xy 0 -3) (xy 3 0) (xy 0 3))"     # its box is free above and below x = 3
_LOPSIDED = "(fp_poly (pts (xy 0 -3) (xy 3 3) (xy 0 3))"     # free at the top right only
_HALF_ROUND = ("(fp_line (start 0 -4) (end 0 4)", "(fp_arc (start 0 -4) (mid 4 0) (end 0 4)")


@pytest.fixture(scope="module", autouse=True)
def keys(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("fp_1179")
    with (library_footprint(tmp, "Round", _ROUND) as a, library_footprint(tmp, "Box", _BOX) as b,
          library_footprint(tmp, "Triangle", _TRIANGLE) as c,
          library_footprint(tmp, "HalfRound", *_HALF_ROUND) as d,
          library_footprint(tmp, "Lopsided", _LOPSIDED) as e):
        yield {"round": a, "box": b, "triangle": c, "half": d, "lopsided": e}


def _build(out, first, second, dx, dy, turn=(0.0, 90.0), layer="F.Cu"):
    """``first`` at (15, 15) and ``second`` ``(dx, dy)`` from it, both fixed."""
    parts = [{"ref": r, "value": "x", "footprint": f, "pcb_at_mm": at, "pcb_rotation_deg": t,
              "layer": layer}
             for r, f, at, t in (("C1", first, [15, 15], turn[0]),
                                 ("C2", second, [round(15 + dx, 4), round(15 + dy, 4)], turn[1]))]
    return build_pcb({"board": {"size_mm": [40, 30]}, "parts": parts, "nets": []},
                     out, place_board=True, placer=CASCADE)


def _verdict(res):
    p = res["placement"]
    return (p["legal"], p["locked_overlaps"]["collisions"], p["locked_overlaps"]["unjudged"],
            [w[:34] for w in res["warnings"] if "LEGAL" in w])


CLEAR = (True, 0, 0, [])
OVERLAP = (False, 1, 0, ["PLACEMENT IS NOT LEGAL — 1 pair(s)"])


@pytest.mark.parametrize(("dx", "dy", "want"), [
    (6.74, 0.0, CLEAR),           # 0.01 mm beside the circle, where the boxes are apart
    (5.556, 4.556, CLEAR),        # 0.1 mm off it on the diagonal, inside the box round it
    (6.23, 0.0, OVERLAP),         # 0.5 mm in it
], ids=["beside", "diagonal", "overlap"])
def test_a_round_courtyard_is_compared_as_drawn(tmp_path, keys, dx, dy, want):
    res = _build(tmp_path / "b.kicad_pcb", keys["round"], keys["box"], dx, dy)
    assert _verdict(res) == want
    if want is OVERLAP:
        assert res["placement"]["locked_collisions"] == [
            {"refs": ["C1", "C2"], "kind": "courtyards_overlap"}]


@pytest.mark.parametrize(("dx", "dy", "want"), [
    (2.9, 2.4, CLEAR), (2.9, -2.4, CLEAR), (2.2, 1.5, OVERLAP)])
def test_a_slanted_side_is_compared_as_drawn(tmp_path, keys, dx, dy, want):
    """The neighbour stands in the corner the triangle leaves free in its box."""
    assert _verdict(_build(tmp_path / "b.kicad_pcb", keys["triangle"], keys["box"], dx, dy)) == want


@pytest.mark.parametrize(("dx", "dy", "want"), [(2.78, 2.03, CLEAR), (0.0, 1.9, OVERLAP)])
def test_a_library_part_at_45_degrees_is_compared(tmp_path, keys, dx, dy, want):
    """The box round the turned part has two free corners; the other part stands in one."""
    res = _build(tmp_path / "b.kicad_pcb", keys["box"], keys["box"], dx, dy, turn=(0.0, 45.0))
    assert _verdict(res) == want


@pytest.mark.parametrize("layer", ["F.Cu", "B.Cu"])
def test_a_part_on_the_back_is_compared_as_it_is_flipped(tmp_path, keys, layer):
    """The corner that is free at the top on the front is free at the bottom on the back."""
    got = [_verdict(_build(tmp_path / "b.kicad_pcb", keys["lopsided"], keys["box"], 2.73, dy,
                           layer=layer)) for dy in (-3.48, 3.48)]
    assert got == ([CLEAR, OVERLAP] if layer == "F.Cu" else [OVERLAP, CLEAR])


def test_an_arc_too_near_to_tell_is_not_called_legal(tmp_path, keys):
    """An arc is cut in chords, up to 0.015 mm inside one of 4 mm radius: 0.012 mm deep, between
    two corners of the chords, is an overlap to KiCad and nothing to the chords."""
    a = math.radians(5)                     # the middle of the first chord beside the x axis
    got = {}
    for gap in (-0.012, 0.1, -0.5):
        away = 4 + gap + 0.73               # the neighbour's long side faces the arc
        res = _build(tmp_path / "b.kicad_pcb", keys["half"], keys["box"],
                     away * math.cos(a), away * math.sin(a), turn=(0.0, 85.0))
        got[gap] = _verdict(res)
    assert got[0.1] == CLEAR and got[-0.5] == OVERLAP
    assert got[-0.012] == (False, 0, 1, ["PLACEMENT LEGALITY NOT ESTABLISHED"])


def test_a_movable_pair_is_labelled_the_same_way(keys):
    """For parts the placer may move the label says what KiCad would; nothing is unjudged."""
    c = parse_spec({"board": {}, "nets": [], "parts": [
        {"ref": "C1", "value": "x", "footprint": keys["round"], "pcb_at_mm": [15, 15]},
        {"ref": "C2", "value": "x", "footprint": keys["box"], "pcb_at_mm": [20.556, 19.556]}]})
    assert unjudged_courtyard_pairs(c.parts, [["C1", "C2"]]) == []


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
@pytest.mark.parametrize("turn", [0.0, 5.0])
def test_kicad_drc_agrees_to_a_hundredth(tmp_path, keys, turn):
    """A neighbour from 0.005 mm clear of the circle to 0.03 mm in it. Cut into chords, the
    circle turned by 5 degrees was up to 0.016 mm short, where KiCad reports an overlap."""
    a = math.radians(turn)
    got, want = [], []
    for depth in (-0.005, 0.005, 0.0115, 0.03):
        pcb = tmp_path / "b.kicad_pcb"
        res = _build(pcb, keys["round"], keys["box"], 1.75 * math.cos(a) + 4.98 - depth,
                     -1.75 * math.sin(a), turn=(turn, 90.0))
        got.append(res["placement"]["legal"])
        rep = tmp_path / "drc.json"
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                        "-o", str(rep), str(pcb)], capture_output=True, check=False)
        want.append(not re.search("courtyards_overlap", json.dumps(
            json.loads(rep.read_text())["violations"])))
    assert got == want == [True, True, False, False]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
@pytest.mark.parametrize(("first", "second", "dx", "dy", "turn"), [
    ("round", "round", 8.492, 0.0, (0.0, 0.0)),
    ("round", "box", 1.75 + 4.972 * math.cos(math.radians(36)),
     4.972 * math.sin(math.radians(36)), (0.0, 54.0)),
    ("half", "box", 4.722 * math.cos(math.radians(35.2)),
     -4.722 * math.sin(math.radians(35.2)), (0.0, 125.2)),
], ids=["two circles", "circle and side", "arc and side"])
def test_what_kicad_reports_beside_a_curve_is_not_called_legal(
        tmp_path, keys, first, second, dx, dy, turn):
    """0.008 mm in each other. Straight sides may be 0.01 mm; KiCad's outline of a curve reaches
    a little past it, and it reports these."""
    pcb, rep = tmp_path / "b.kicad_pcb", tmp_path / "drc.json"
    res = _build(pcb, keys[first], keys[second], dx, dy, turn=turn)
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), str(pcb)], capture_output=True, check=False)
    assert "courtyards_overlap" in {
        v["type"] for v in json.loads(rep.read_text())["violations"]}
    assert _verdict(res) == (False, 0, 1, ["PLACEMENT LEGALITY NOT ESTABLISHED"])


def test_two_circles_that_just_touch_are_clear(tmp_path, keys):
    res = _build(tmp_path / "b.kicad_pcb", keys["round"], keys["round"], 8.5, 0.0, turn=(0.0, 0.0))
    assert _verdict(res) == CLEAR
