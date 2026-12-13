"""SR-2115 — placer passes must leave every catalog footprint's envelope clear of
every other's.

SR-2085 draws the placer's envelope (pads, plus the drawn body, + 0.25 mm) as a
KiCad courtyard, so an overlap the placer leaves is a ``courtyards_overlap``
error. Two passes left them:

* the final grid snap, on a pair of two-pad parts (the SR-2062 repair only took
  pairs with a multi-pin part) -- on the bq25622 recipe board C1/C2 met pad
  on pad, and on the tps61235 board a repair chain pushed C1 0.82 mm into R1
  with nowhere to step (one grid step was all a part could take).
  The refine then traded that overlap for another one of its own choosing
  (its overlap tier is a count);
* the output-cap row, laid by PAD at one gap past the inductor's output pad
  and frozen: 0.225 mm into the inductor (lmr33630 C5/C6 against L1).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import (
    _penetration,
    _snap_to_grid_keeping_courtyards,
)
from kicad_mcp.authoring.pcb_writer import parse_spec
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))

GRID = 0.5
CORPUS = Path(__file__).parent / "datasets/hand_authored_references"
LIB = Path(__file__).parent.parent / ("../packages/silkroute-layout/src/"
                                      "silkroute/layout/authoring/recipes/library")


def _parts(*footprints):
    spec = {"parts": [{"ref": f"X{i + 1}", "value": "x", "footprint": fp}
                      for i, fp in enumerate(footprints)], "nets": []}
    return parse_spec(spec).parts


def _snap(before):
    return {r: (round(x / GRID) * GRID, round(y / GRID) * GRID)
            for r, (x, y) in before.items()}


def _overlaps(parts, positions, rotations=None):
    rot = rotations or {}
    rects = {p.ref: geom.courtyard_rect_world(p, at=positions[p.ref],
                                              rot_deg=rot.get(p.ref, 0.0))
             for p in parts if p.ref in positions}
    refs = sorted(rects)
    return [(a, b) for i, a in enumerate(refs) for b in refs[i + 1:]
            if _penetration(rects[a], rects[b]) > 1e-3]


# --- the snap repair, opted in ----------------------------------------------

def test_two_pad_margins_rounded_together_are_left_even_when_asked():
    """Scope: ``two_pad`` repairs a two-pad pair only when the snap brought
    its PADS within a clearance. Two 0402s rounded margin into margin (pads
    0.4 mm apart) are SR-2115's open remainder: stepping those a whole grid
    costs a neighbour its return via on the bq25622 golden board."""
    parts = _parts("0402", "0402")
    before = {"X1": (0.0, 0.26), "X2": (0.0, 1.405)}       # legal by 5 um
    assert _overlaps(parts, _snap(before)) == [("X1", "X2")]
    positions = _snap(before)
    assert _snap_to_grid_keeping_courtyards(
        parts, before, positions, {"X1": 0.0, "X2": 0.0}, GRID, set(before),
        two_pad=True) == []
    assert positions == _snap(before)


def test_without_the_opt_in_the_pair_is_left_as_before():
    parts = _parts("0402", "0402")
    before = {"X1": (0.0, 0.26), "X2": (0.0, 1.405)}
    positions = _snap(before)
    assert _snap_to_grid_keeping_courtyards(
        parts, before, positions, {"X1": 0.0, "X2": 0.0}, GRID, set(before)) == []
    assert positions == _snap(before)


# --- the boards the issue found ----------------------------------------------

def _poses(pcb_text: str):
    out = {}
    for blk in pcb_text.split("\n\t(footprint ")[1:]:
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", blk)
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
        out[ref.group(1)] = ((float(at.group(1)), float(at.group(2))),
                             float(at.group(3) or 0.0))
    return out


def _board_overlaps(spec, pcb):
    poses = _poses(Path(pcb).read_text())
    parts = [p for p in parse_spec(spec, strict=True).parts if p.ref in poses]
    return _overlaps(parts, {r: at for r, (at, _rot) in poses.items()},
                     {r: rot for r, (_at, rot) in poses.items()})


def test_bq25622_recipe_input_caps_do_not_meet(tmp_path):
    """build_project(layout_recipes=["bq25622"]): C1/C2 came out 0.64 mm into
    each other, pads overlapping."""
    spec = json.loads((CORPUS / "bq25622_charger/spec.json").read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    res = build_project(spec, tmp_path / "p", project_name="bq", schematic=False,
                        place_board=True, layout_recipes=["bq25622"])
    assert _board_overlaps(spec, res["files"]["pcb"]) == []


def test_tps61235_2layer_recipe_board_has_no_envelope_overlap(tmp_path):
    import test_tps61235_2layer as t2

    with seeded_footprints(t2._FP):
        t2._register()
        spec = t2._spec()
        res = build_project(spec, tmp_path / "p", project_name="t", schematic=False,
                            place_board=True, layout_recipes=["tps61235_2layer"],
                            extra_lib_symbols=t2.LIB_SYMBOLS)
        assert _board_overlaps(spec, res["files"]["pcb"]) == []


def test_lmr33630_output_caps_clear_the_inductor(tmp_path):
    spec = json.loads((CORPUS / "lmr33630/spec.json").read_text())
    lib = json.loads((LIB / "lmr33630.json").read_text())
    res = build_project(spec, tmp_path / "p", project_name="lmr", schematic=False,
                        place_board=True, layout_recipes=[lib])
    assert _board_overlaps(spec, res["files"]["pcb"]) == []
