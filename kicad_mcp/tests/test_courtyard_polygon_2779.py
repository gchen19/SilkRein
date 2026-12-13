"""SR-2779 — ``check_placement`` tests courtyards on the DRAWN outline, not its box.

A QFN/QFP courtyard has its corners cut back; its bounding box covers the
notches, so a part sitting in one was reported as overlapping while KiCad's
own ``courtyards_overlap`` said nothing. KiCad is the oracle: the toy boards
here are also run through ``kicad-cli pcb drc`` when it is on PATH.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.courtyard_outline import (
    _area2,
    _clean,
    _convex_pieces,
    _is_convex,
    courtyard_loops,
)
from kicad_mcp.authoring.pcb.placement_board import read_placed_board
from kicad_mcp.authoring.pcb.placement_check import check_placement

from .placement_1892_boards import chip, toy_board

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
AB = Path(__file__).resolve().parents[2] / "experiments" / "authoring_ab_1792"

# A 4 x 4 mm QFN-like courtyard with each corner cut back 0.5 x 0.5 mm.
_NOTCHED = [(-2, -1.5), (-1.5, -1.5), (-1.5, -2), (1.5, -2), (1.5, -1.5), (2, -1.5),
            (2, 1.5), (1.5, 1.5), (1.5, 2), (-1.5, 2), (-1.5, 1.5), (-2, 1.5)]
_TINY = (-0.2, -0.2, 0.2, 0.2)


def _segments(poly):
    return [(*poly[i], *poly[(i + 1) % len(poly)]) for i in range(len(poly))]


def _qfn(ref="U1", x=10.0, y=10.0, rot=0.0, *, as_poly=False):
    key = "crt_poly" if as_poly else "crt_lines"
    return {"ref": ref, "at": (x, y, rot), "crt": None,
            key: _NOTCHED if as_poly else _segments(_NOTCHED),
            "pads": [("1", 0, 0, 1.0, 1.0, "GND")]}


def _tiny(ref, x, y):
    return {"ref": ref, "at": (x, y, 0), "crt": _TINY, "pads": [("1", 0, 0, 0.2, 0.2, "A")]}


def _board(tmp_path, parts, name="toy"):
    pcb = tmp_path / f"{name}.kicad_pcb"
    pcb.write_text(toy_board(parts))
    return pcb


def _kicad_pairs(pcb: Path) -> list[list[str]]:
    rep = pcb.with_suffix(".drc.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), str(pcb)], capture_output=True, text=True, timeout=300,
                   check=False,
                   stdin=subprocess.DEVNULL)
    v = [x for x in json.loads(rep.read_text())["violations"] if x["type"] == "courtyards_overlap"]
    import re
    return sorted(sorted({m for it in x["items"]
                          for m in re.findall(r"\b([A-Z]+\d+)\b", it["description"])})
                  for x in v)


# --- the notch: clear on the outline, though inside the box ---------------

@pytest.mark.parametrize("as_poly", [False, True])
def test_a_part_in_the_corner_notch_is_not_an_overlap(tmp_path, as_poly):
    # C1's courtyard spans 1.65..2.05 from U1's centre on both axes: inside U1's
    # box (which reaches 2.0) by 0.35 mm, but in the notch the outline cuts at 1.5.
    pcb = _board(tmp_path, [_qfn(as_poly=as_poly), _tiny("C1", 11.85, 11.85)])
    u1 = read_placed_board(pcb).parts["U1"]
    assert u1.courtyard_method == "polygon"
    res = check_placement(pcb, run_drc=False)
    assert res["courtyard_overlaps"] == [] and res["counts"]["courtyard_overlaps"] == 0


@pytest.mark.parametrize("as_poly", [False, True])
def test_a_part_on_the_arm_still_overlaps(tmp_path, as_poly):
    # C1 at (+1.6, +1.3): x 1.4..1.8, y 1.1..1.5 — inside the arm that reaches x = 2
    # for |y| <= 1.5. The shallowest way out is up, 0.4 mm... or right, 0.6: 0.4.
    pcb = _board(tmp_path, [_qfn(as_poly=as_poly), _tiny("C1", 11.6, 11.3)])
    res = check_placement(pcb, run_drc=False)
    assert [(r["refs"], r["method"]) for r in res["courtyard_overlaps"]] \
        == [(["C1", "U1"], "polygon")]
    assert res["courtyard_overlaps"][0]["depth_mm"] > 0


def test_a_rotated_notched_courtyard_is_rotated_with_its_part(tmp_path):
    # The notch point, local (+1.85, +1.85), wherever 45 deg puts it on the board.
    # An axis-aligned 0.4 mm square there reaches 0.283 mm from its centre; the
    # outline's edges are 0.35 mm away. The rotated outline's box covers it.
    probe = _board(tmp_path, [_qfn(rot=45)], "rot_probe")
    u1 = read_placed_board(probe).parts["U1"]
    nx, ny = u1.to_world(1.85, 1.85)
    pcb = _board(tmp_path, [_qfn(rot=45), _tiny("C1", nx, ny)], "rot")
    assert check_placement(pcb, run_drc=False)["courtyard_overlaps"] == []
    ax, ay = u1.to_world(1.6, 0.0)
    pcb = _board(tmp_path, [_qfn(rot=45), _tiny("C1", ax, ay)], "rot_arm")
    rows = check_placement(pcb, run_drc=False)["courtyard_overlaps"]
    assert [r["refs"] for r in rows] == [["C1", "U1"]]


def test_an_outline_that_does_not_close_falls_back_to_the_box_and_says_so(tmp_path):
    part = _qfn()
    part["crt_lines"] = part["crt_lines"][:-1]          # one segment missing
    pcb = _board(tmp_path, [part, _tiny("C1", 11.85, 11.85)])
    assert read_placed_board(pcb).parts["U1"].courtyard_method == "bbox"
    res = check_placement(pcb, run_drc=False)
    assert [(r["refs"], r["method"]) for r in res["courtyard_overlaps"]] == [(["C1", "U1"], "bbox")]


def test_zero_length_segments_do_not_break_the_outline(tmp_path):
    """KiCad libraries carry zero-length CrtYd lines (solar_charger's U3,
    BQ25622 WQFN, has eight); they join nothing and must not open the outline."""
    part = _qfn()
    part["crt_lines"] = part["crt_lines"] + [(2, 0.5, 2, 0.5), (-1.5, 2, -1.5, 2)]
    pcb = _board(tmp_path, [part, _tiny("C1", 11.85, 11.85)])
    assert read_placed_board(pcb).parts["U1"].courtyard_method == "polygon"
    assert check_placement(pcb, run_drc=False)["courtyard_overlaps"] == []


def test_rectangles_give_the_depth_they_always_gave(tmp_path):
    pcb = _board(tmp_path, [chip("C1", 10, 10), chip("C2", 12, 10)])
    assert check_placement(pcb, run_drc=False)["courtyard_overlaps"] == [
        {"refs": ["C1", "C2"], "depth_mm": 0.96, "at": [11.0, 10.0], "method": "polygon"}]


def test_a_drilled_pad_in_the_notch_is_not_in_the_courtyard(tmp_path):
    hole = lambda x, y: {"ref": "J1", "at": (x, y, 0), "crt": None,  # noqa: E731
                         "pads": [("1", 0, 0, 0.3, 0.3, "A", 0.2)]}
    clear = check_placement(_board(tmp_path, [_qfn(), hole(11.85, 11.85)], "pth_c"), run_drc=False)
    assert clear["pth_in_courtyard"] == []
    inside = check_placement(_board(tmp_path, [_qfn(), hole(11.8, 11.0)], "pth_i"), run_drc=False)
    assert [(r["pad"], r["method"]) for r in inside["pth_in_courtyard"]] == [("J1.1", "polygon")]


# --- the decomposition ------------------------------------------------------

def test_convex_pieces_tile_the_outline():
    assert courtyard_loops([]) is None
    loop = _clean([(float(x), float(y)) for x, y in _NOTCHED])
    pieces = _convex_pieces(loop)
    assert all(_is_convex(p) for p in pieces)
    assert sum(_area2(p) for p in pieces) == pytest.approx(_area2(loop)) \
        == pytest.approx(2 * (16 - 4 * 0.25))
    assert _convex_pieces([(0, 0), (2, 0), (2, 1), (0, 1)]) == [[(0, 0), (2, 0), (2, 1), (0, 1)]]


# --- KiCad is the oracle ----------------------------------------------------

@needs_kicad
@pytest.mark.parametrize("pos,expect", [((11.85, 11.85), []), ((11.6, 11.3), [["C1", "U1"]])])
def test_kicad_agrees_on_the_toy_boards(tmp_path, pos, expect):
    pcb = _board(tmp_path, [_qfn(), _tiny("C1", *pos)])
    ours = [r["refs"] for r in check_placement(pcb, run_drc=False)["courtyard_overlaps"]]
    assert ours == _kicad_pairs(pcb) == expect


@needs_kicad
def test_the_issue_boards_report_only_what_kicad_confirms(tmp_path):
    """The three eval boards SR-2779 names: C11-U1 / C7-U1 sat in U1's notches."""
    for run in ("runs_r7/rp2040_min/E_opus", "runs_r5/rp2040_min/E_opus",
                "runs_r6/rp2040_min/E_sonnet"):
        src = AB / run / "rp2040_min.kicad_pcb"
        ours = sorted(r["refs"] for r in check_placement(src, run_drc=False)["courtyard_overlaps"])
        d = tmp_path / run.replace("/", "_")
        d.mkdir()
        shutil.copy(src, d)
        assert ours == _kicad_pairs(d / src.name), run


def test_the_depth_does_not_depend_on_where_the_outline_starts(tmp_path):
    """KiCad's own save starts U1's outline at a different vertex than our
    emitter did; the overlap depth must not move with it."""
    depths = set()
    for k in range(len(_NOTCHED)):
        part = _qfn(as_poly=True)
        part["crt_poly"] = _NOTCHED[k:] + _NOTCHED[:k]
        res = check_placement(_board(tmp_path, [part, _tiny("C1", 11.6, 11.3)], f"s{k}"),
                              run_drc=False)
        depths.add(res["courtyard_overlaps"][0]["depth_mm"])
    assert len(depths) == 1, depths
