"""SR-3355 — the placement reader bounds an arc by the arc, not its three points.

``placement_board._graphic_points`` returned an ``fp_arc`` / ``gr_arc`` as its
start, end and mid. An arc that passes an axis extreme of its circle between
them bulges past all three, so the courtyard box (and the Edge.Cuts box) was too
small, and ``placement_check._courtyard_overlaps`` — which drops a pair on its
boxes before testing the drawn outline — never looked at a part inside the bulge.

Acceptance, fixed before measuring: on a board with a part inside a courtyard
arc's bulge, ``check_placement`` lists the pair, and it lists the same pairs as
``kicad-cli pcb drc`` on that board — including a control part outside the disc
that neither may report.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess

import pytest
from silkroute.core.arc_geometry import arc_circle
from silkroute.fab import fab_drawings
from silkroute.layout.authoring.pcb import placement_board
from silkroute.layout.authoring.pcb.placement_check import check_placement

from kicad_mcp import sexpr

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

REL = 1e-12
# cos(pi/2) is 6e-17, not 0: a coordinate that should be exactly 0 needs an
# absolute bound. 1e-12 relative to the 3 mm radius.
ABS = 3e-12
H = 3.0 * math.sqrt(0.5)                       # 2.1213203435596424

# The issue's courtyard: three quarters of a 3 mm disc centred on the footprint
# origin, closed by two radii. Its three points reach x = -2.12 and y = +2.12;
# the arc reaches -3 and +3.
_CRTYD = """
  (fp_arc (start 3 0) (mid -2.12132 2.12132) (end 0 -3) (stroke (width 0.05) (type default))
   (layer "F.CrtYd"))
  (fp_line (start 0 -3) (end 0 0) (stroke (width 0.05) (type default)) (layer "F.CrtYd"))
  (fp_line (start 0 0) (end 3 0) (stroke (width 0.05) (type default)) (layer "F.CrtYd"))"""


def _small(ref: str, x: float, y: float) -> str:
    return f"""
 (footprint "t:B" (layer "F.Cu") (at {x} {y})
  (property "Reference" "{ref}" (at 0 4) (layer "F.Fab")
   (effects (font (size 1 1) (thickness 0.15))))
  (fp_rect (start -0.1 -0.1) (end 0.1 0.1) (stroke (width 0.05) (type default)) (fill no)
   (layer "F.CrtYd"))
  (pad "1" smd rect (at 0 0) (size 0.1 0.1) (layers "F.Cu" "F.Mask") (net 2 "B"))
 )"""


# B1 is 2.6 mm left of A1's centre: inside the disc, outside the three points' box.
# B2 is 2.6 mm below it: the same, on the other axis the arc passes.
# B3 is 3.3 mm left: outside the disc — the control.
# B4 is in the missing quarter (x > 0, y < 0), 1.2 mm clear of both radii: inside
# the three points' box and the circle's, outside the drawn outline.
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
   (effects (font (size 1 1) (thickness 0.15)))){_CRTYD}
  (pad "1" smd rect (at -1 1) (size 0.5 0.5) (layers "F.Cu" "F.Mask") (net 1 "A"))
 ){_SMALL_PARTS}
)
"""
_WANT = [["A1", "B1"], ["A1", "B2"]]


def _arc_node(text: str, tag: str = "fp_arc", layer: str = "F.CrtYd"):
    return sexpr.loads(f'({tag} {text} (stroke (width 0.05) (type default)) (layer "{layer}"))')


def _three(s, m, e) -> str:
    return f"(start {s[0]!r} {s[1]!r}) (mid {m[0]!r} {m[1]!r}) (end {e[0]!r} {e[1]!r})"


# --- the bound ---------------------------------------------------------------

def test_axis_extremes_are_the_circle_points_the_arc_passes():
    arc = arc_circle((3.0, 0.0), (-H, H), (0.0, -3.0))          # +x → +y → -x → -y
    got = arc.axis_extremes()
    assert len(got) == 4
    for (x, y), (wx, wy) in zip(got, [(3, 0), (0, 3), (-3, 0), (0, -3)], strict=True):
        assert x == pytest.approx(wx, rel=REL, abs=ABS) and y == pytest.approx(wy, rel=REL, abs=ABS)
    # the other way round the same circle: the quarter from +x to -y passes neither
    # +y nor -x
    short = arc_circle((3.0, 0.0), (H, -H), (0.0, -3.0)).axis_extremes()
    assert len(short) == 2
    assert all(math.hypot(x, y) == pytest.approx(3.0, rel=REL) and (x > 2.9 or y < -2.9)
               for x, y in short)


def test_a_three_quarter_arc_is_bounded_by_its_bulge():
    """On main the box was (-2.1213…, -3, 3, 2.1213…): the three points."""
    box = placement_board._bbox(placement_board._graphic_points(
        _arc_node(f"(start 3 0) (mid {-H!r} {H!r}) (end 0 -3)")))
    assert box == pytest.approx((-3.0, -3.0, 3.0, 3.0), rel=REL, abs=ABS)


@pytest.mark.parametrize("arc,box", [
    # a cap: chord at y = 1, apex at y = 3 is the mid point itself — nothing to add
    ("(start -2.8284271247461903 1) (mid 0 3) (end 2.8284271247461903 1)",
     (-2.8284271247461903, 1.0, 2.8284271247461903, 3.0)),
    # more than half a turn with the mid on an extreme: the two side extremes are new
    (_three((-H, -H), (0, 3), (H, -H)),
     (-3.0, -H, 3.0, 3.0)),
    # off-centre, clockwise in file order
    ("(start 10 23) (mid 13 20) (end 7 20)", (7.0, 17.0, 13.0, 23.0)),
])
def test_the_box_is_the_arcs_box(arc, box):
    got = placement_board._bbox(placement_board._graphic_points(_arc_node(arc)))
    assert got == pytest.approx(box, rel=REL, abs=ABS)


def test_the_box_holds_the_arc_and_touches_it():
    """Against the arc itself, not a second formula: every point of a fine fan
    is inside the box, and each side of the box is reached."""
    exact = 0
    for k in range(1, 48):
        a0, sweep = 0.37 * k, (-1) ** k * (0.13 * k)
        pt = lambda a: (5.0 + 2.5 * math.cos(a), -4.0 + 2.5 * math.sin(a))   # noqa: E731
        s, m, e = pt(a0), pt(a0 + sweep / 2), pt(a0 + sweep)
        node = _arc_node(_three(s, m, e))
        x0, y0, x1, y1 = placement_board._bbox(placement_board._graphic_points(node))
        fan = [pt(a0 + sweep * i / 20000) for i in range(20001)]
        xs, ys = [p[0] for p in fan], [p[1] for p in fan]
        tol = placement_board.ARC_BULGE_MIN_MM       # an extreme nearer than this is left out
        assert x0 <= min(xs) + tol and max(xs) - tol <= x1, k
        assert y0 <= min(ys) + tol and max(ys) - tol <= y1, k
        exact += (x0 <= min(xs) + 1e-12 and max(xs) - 1e-12 <= x1
                  and y0 <= min(ys) + 1e-12 and max(ys) - 1e-12 <= y1)
        assert (min(xs) - x0, x1 - max(xs), min(ys) - y0, y1 - max(ys)) == pytest.approx(
            (0, 0, 0, 0), abs=tol), k
    assert exact >= 40                # the rest pass an extreme by less than the floor


def test_a_rounded_corner_keeps_exactly_the_points_in_the_file():
    """A quarter arc ends ON two axis extremes. Its mid point is written rounded,
    and the circle through it puts those extremes a fraction of a nanometre
    outside the end points (0.45 nm on this corner, from
    experiments/authoring_ab_1792/runs/rp2040_min). That is not a bulge: the
    box of a rounded rectangle is the numbers in the file, bit for bit."""
    node = _arc_node("(start 100 101.5) (mid 100.439 100.439) (end 101.5 100)",
                     tag="gr_arc", layer="Edge.Cuts")
    arc = arc_circle((100.0, 101.5), (100.439, 100.439), (101.5, 100.0))
    off = [100.0 - min(x for x, _ in arc.axis_extremes()),
           100.0 - min(y for _, y in arc.axis_extremes())]
    assert all(1e-8 < d < placement_board.ARC_BULGE_MIN_MM / 100 for d in off), off
    assert placement_board._graphic_points(node) == [
        (100.0, 101.5), (101.5, 100.0), (100.439, 100.439)]


def test_the_floor_is_between_rounding_and_the_smallest_real_bulge():
    """The floor sits well clear of both sides: an arc 12 um proud of its three
    points (the least on KiCad 10's stock courtyards) is counted."""
    assert 21e-6 * 4 < placement_board.ARC_BULGE_MIN_MM <= 1e-3 / 10
    r, sag = 10.0, 0.012                       # runs 12 um past the +x extreme, then back
    a = math.acos(1 - sag / r)
    pt = lambda q: (r * math.cos(q), r * math.sin(q))            # noqa: E731
    s, m, e = pt(-a), pt(a / 2), pt(2 * a)     # mid off the extreme on purpose
    node = _arc_node(_three(s, m, e))
    box = placement_board._bbox(placement_board._graphic_points(node))
    assert box[2] == pytest.approx(r, rel=REL)
    assert box[2] - max(s[0], m[0], e[0]) > 0.002


def test_the_board_outline_box_grows_with_its_arc():
    """``outline_mm`` is the Edge.Cuts box: a D-shaped board is as wide as its bow."""
    root = sexpr.loads("""(kicad_pcb
      (gr_line (start 100 97) (end 100 103) (stroke (width 0.1) (type default)) (layer "Edge.Cuts"))
      (gr_arc (start 100 103) (mid 105.8 100) (end 100 97) (stroke (width 0.1) (type default))
       (layer "Edge.Cuts")))""")
    rect, _poly = placement_board._read_outline(root)
    arc = arc_circle((100.0, 103.0), (105.8, 100.0), (100.0, 97.0))
    assert arc.r > 3.0 and arc.cx > 100.0                 # more than half a turn
    assert rect == pytest.approx((100.0, arc.cy - arc.r, 105.8, arc.cy + arc.r), rel=REL)
    assert rect[3] - rect[1] > 6.0 + 0.1                  # main: 97 … 103


def test_the_fab_drawing_box_reads_the_same_extremes():
    """``fab_drawings._arc_box`` is the reader the issue points at; it now takes
    its extremes from the same method."""
    pts = fab_drawings._arc_box((3.0, 0.0), (-H, H), (0.0, -3.0))
    assert placement_board._bbox(pts) == pytest.approx((-3.0, -3.0, 3.0, 3.0), rel=REL, abs=ABS)
    assert pts[:3] == [(3.0, 0.0), (-H, H), (0.0, -3.0)] and len(pts) == 7


# --- the verdict, and KiCad as the oracle -----------------------------------

def test_an_overlap_inside_the_bulge_is_reported(tmp_path):
    """Main returned [] here: B1 and B2 failed the box prefilter."""
    pcb = tmp_path / "bulge.kicad_pcb"
    pcb.write_text(_BOARD)
    ours = check_placement(pcb, run_drc=False)["courtyard_overlaps"]
    assert sorted(r["refs"] for r in ours) == _WANT
    assert all(r["method"] == "polygon" for r in ours)


def _kicad_overlaps(tmp_path, pcb) -> list[list[str]]:
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), str(pcb)], capture_output=True, text=True, timeout=300,
                   check=False, stdin=subprocess.DEVNULL)
    violations = json.loads(rep.read_text())["violations"]
    assert "malformed_courtyard" not in {v["type"] for v in violations}
    return sorted(sorted(it["description"].split()[-1] for it in v["items"])
                  for v in violations if v["type"] == "courtyards_overlap")


@needs_kicad
def test_check_placement_agrees_with_kicad_drc_on_that_board(tmp_path):
    pcb = tmp_path / "bulge.kicad_pcb"
    pcb.write_text(_BOARD)
    kicad = _kicad_overlaps(tmp_path, pcb)
    assert kicad == _WANT, kicad
    ours = check_placement(pcb, run_drc=False)["courtyard_overlaps"]
    assert sorted(r["refs"] for r in ours) == kicad
