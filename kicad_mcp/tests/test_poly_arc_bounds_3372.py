"""SR-3372 — the placement reader bounds a polygon's ``arc`` edge, not only its corners.

``placement_board._graphic_points`` read a polygon's ``pts`` and kept only the
``xy`` children. An ``arc`` child (KiCad writes one for a polygon edge that is an
arc) added no point, so the courtyard box was the box of the straight corners,
and ``placement_check._courtyard_overlaps`` — which drops a pair on its boxes
before testing the drawn outline — never looked at a part against the arc edge.
SR-3355 fixed the same thing for a stand-alone ``fp_arc`` / ``gr_arc``.

Acceptance: the three-quarter disc of SR-3355 written as ONE polygon has the box of
the disc; on a board with parts inside that arc edge ``check_placement`` lists the
pairs, the same pairs as ``kicad-cli pcb drc``; and a lone Edge.Cuts ``gr_poly``
still hands its ``xy`` corners, and only those, on as the outline polygon.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess

import pytest
from silkroute.layout.authoring.pcb import placement_board
from silkroute.layout.authoring.pcb.placement_check import check_placement

from kicad_mcp import sexpr

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

REL = 1e-12
ABS = 3e-12
H = 3.0 * math.sqrt(0.5)                       # 2.1213203435596424

# The issue's polygon: the corners (0,-3), (0,0), (3,0), closed by an arc from
# (3,0) round through (-2.12, 2.12) back to (0,-3).
_POLY = (f"(pts (xy 0 -3) (xy 0 0) (xy 3 0) (arc (start 3 0) (mid {-H!r} {H!r}) (end 0 -3)))"
         " (stroke (width 0.05) (type default)) (fill no)")


def _poly_node(tag: str = "fp_poly", layer: str = "F.CrtYd"):
    return sexpr.loads(f'({tag} {_POLY} (layer "{layer}"))')


def _small(ref: str, x: float, y: float) -> str:
    return f"""
 (footprint "t:B" (layer "F.Cu") (at {x} {y})
  (property "Reference" "{ref}" (at 0 4) (layer "F.Fab")
   (effects (font (size 1 1) (thickness 0.15))))
  (fp_rect (start -0.1 -0.1) (end 0.1 0.1) (stroke (width 0.05) (type default)) (fill no)
   (layer "F.CrtYd"))
  (pad "1" smd rect (at 0 0) (size 0.1 0.1) (layers "F.Cu" "F.Mask") (net 2 "B"))
 )"""


# Same parts as SR-3355: B1 / B2 inside the disc and outside the corners' box,
# B3 outside the disc (control), B4 in the missing quarter (control).
_SMALL_PARTS = "".join(_small(ref, x, y) for ref, x, y in [
    ("B1", 97.4, 100), ("B2", 100, 102.6), ("B3", 96.7, 100), ("B4", 101.2, 98.8)])
_BOARD = f"""(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")
 (general (thickness 1.6))
 (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (1 "F.Mask" user) (25 "Edge.Cuts" user)
  (31 "F.CrtYd" user) (35 "F.Fab" user))
 (setup (pad_to_mask_clearance 0))
 (net 0 "")
 (net 1 "A")
 (net 2 "B")
 (gr_rect (start 80 80) (end 120 120) (stroke (width 0.1) (type default)) (fill no)
  (layer "Edge.Cuts"))
 (footprint "t:A" (layer "F.Cu") (at 100 100)
  (property "Reference" "A1" (at 0 -4) (layer "F.Fab")
   (effects (font (size 1 1) (thickness 0.15))))
  (fp_poly {_POLY} (layer "F.CrtYd"))
  (pad "1" smd rect (at -1 1) (size 0.5 0.5) (layers "F.Cu" "F.Mask") (net 1 "A"))
 ){_SMALL_PARTS}
)
"""
_WANT = [["A1", "B1"], ["A1", "B2"]]


def test_a_polygon_arc_edge_is_in_the_box():
    """On main the box was (0, -3, 3, 0): the three straight corners."""
    box = placement_board._bbox(placement_board._graphic_points(_poly_node()))
    assert box == pytest.approx((-3.0, -3.0, 3.0, 3.0), rel=REL, abs=ABS)


def test_the_courtyard_box_holds_the_drawn_outline():
    root = sexpr.loads(_BOARD)
    fp = next(f for f in sexpr.find_all(root, "footprint")
              if placement_board._footprint_ref(f) == "A1")
    part = placement_board._read_part(fp, {}, {})
    assert part.courtyard_local == pytest.approx((-3.0, -3.0, 3.0, 3.0), rel=REL, abs=ABS)
    x0, y0, x1, y1 = part.courtyard_local
    tol = placement_board.ARC_BULGE_MIN_MM
    for piece in part.courtyard_pieces_local:
        bx0, by0, bx1, by1 = placement_board._bbox(piece)
        assert x0 - tol <= bx0 and by1 <= y1 + tol and y0 - tol <= by0 and bx1 <= x1 + tol


def test_a_polygon_without_arcs_is_unchanged():
    node = sexpr.loads('(fp_poly (pts (xy 0 -3) (xy 0 0) (xy 3 0)) (layer "F.CrtYd"))')
    assert placement_board._graphic_points(node) == [(0.0, -3.0), (0.0, 0.0), (3.0, 0.0)]


def test_the_outline_polygon_is_still_the_xy_corners():
    """``_read_outline`` passes a lone ``gr_poly``'s points on as the board's
    outline polygon: the arc's extra points go to the box, not into that polygon."""
    root = sexpr.loads(f'(kicad_pcb (gr_poly {_POLY} (layer "Edge.Cuts")))')
    rect, poly = placement_board._read_outline(root)
    assert rect == pytest.approx((-3.0, -3.0, 3.0, 3.0), rel=REL, abs=ABS)
    assert poly == [(0.0, -3.0), (0.0, 0.0), (3.0, 0.0)]


def test_an_overlap_against_the_arc_edge_is_reported(tmp_path):
    """Main returned [] here: B1 and B2 failed the box prefilter."""
    pcb = tmp_path / "poly_arc.kicad_pcb"
    pcb.write_text(_BOARD)
    ours = check_placement(pcb, run_drc=False)["courtyard_overlaps"]
    assert sorted(r["refs"] for r in ours) == _WANT
    assert all(r["method"] == "polygon" for r in ours)


@needs_kicad
def test_check_placement_agrees_with_kicad_drc_on_that_board(tmp_path):
    pcb = tmp_path / "poly_arc.kicad_pcb"
    pcb.write_text(_BOARD)
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), str(pcb)], capture_output=True, text=True, timeout=300,
                   check=False, stdin=subprocess.DEVNULL)
    violations = json.loads(rep.read_text())["violations"]
    assert "malformed_courtyard" not in {v["type"] for v in violations}
    kicad = sorted(sorted(it["description"].split()[-1] for it in v["items"])
                   for v in violations if v["type"] == "courtyards_overlap")
    assert kicad == _WANT, kicad
    ours = check_placement(pcb, run_drc=False)["courtyard_overlaps"]
    assert sorted(r["refs"] for r in ours) == kicad
