"""SR-3346 — one three-point arc construction, and what a start == end arc is.

Seven readers carried their own copy of the circumcentre construction. All of
them read an arc whose start equals its end as a straight run or a point; pcbnew
draws the whole circle on the diameter start–mid (and eeschema a dot at the start).

Three kinds of test:

* the degenerate arc, per reader — each of these fails on main;
* KiCad as the oracle for the board contexts (plot, DRC), where kicad-cli is
  installed;
* ordinary arcs — each reader against a verbatim copy of the code it had before,
  on a sweep of non-degenerate arcs.
"""
from __future__ import annotations

import json
import math
import random
import re
import shutil
import subprocess

import pytest
from silkroute.core import sexpr
from silkroute.core.analysis import mask_openings
from silkroute.core.arc_geometry import arc_circle, is_whole_turn
from silkroute.core.copper_raster import arc_points
from silkroute.fab import fab_drawings
from silkroute.layout.authoring.pcb import board_craft_copper, courtyard_outline, placement_board
from silkroute.layout.authoring.pcb.placement_check import check_placement
from silkroute.parts.footprints import silk_geometry
from silkroute.route.autorouter import engines
from silkroute.schematic.authoring.sch import body_ink

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

# The issue's arc: start == end, mid across the circle. Centre (110, 110), r = 3.
S, M, E = (113.0, 110.0), (107.0, 110.0), (113.0, 110.0)
C, R = (110.0, 110.0), 3.0
REL = 1e-12


def _radii(pts, c=C):
    return [math.hypot(x - c[0], y - c[1]) for x, y in pts]


def _turns_covered(pts, c=C) -> set[int]:
    """Which 30-degree sectors round ``c`` the points fall in."""
    return {int(math.degrees(math.atan2(y - c[1], x - c[0])) % 360 // 30) for x, y in pts}


# --- the shared construction ------------------------------------------------

def test_start_equal_to_end_is_the_whole_circle_on_the_diameter():
    arc = arc_circle(S, M, E)
    assert arc.cx == pytest.approx(C[0], rel=REL) and arc.cy == pytest.approx(C[1], rel=REL)
    assert arc.r == pytest.approx(R, rel=REL)
    assert arc.whole and arc.sweep == pytest.approx(2 * math.pi, rel=REL)
    assert arc.length == pytest.approx(2 * math.pi * R, rel=REL)
    assert arc.fan(4)[0] == pytest.approx(S, rel=REL)
    assert arc.fan(4)[2] == pytest.approx(M, rel=REL)
    assert all(arc.covers_angle(k * math.pi / 2) for k in range(4))


def test_three_equal_points_and_a_straight_run_have_no_circle():
    assert arc_circle(S, S, S) is None
    assert arc_circle((0, 0), (1, 1), (2, 2)) is None
    assert is_whole_turn(S, E) and not is_whole_turn(S, M)


def test_an_ordinary_arc_keeps_its_direction_and_sweep():
    up = arc_circle((-1, 0), (0, 1), (1, 0))        # through +y: clockwise in a y-up frame
    down = arc_circle((-1, 0), (0, -1), (1, 0))
    assert up.sweep == pytest.approx(-math.pi, rel=REL)
    assert down.sweep == pytest.approx(math.pi, rel=REL)
    assert not up.whole
    assert up.covers_angle(math.pi / 2) and not up.covers_angle(-math.pi / 2)
    assert down.covers_angle(-math.pi / 2) and not down.covers_angle(math.pi / 2)


# --- the degenerate arc, reader by reader -----------------------------------

def test_mask_opening_arc_is_a_ring_not_a_slot():
    """On main the three points came back as they were: a 6 mm slot along the
    diameter, so the centre of the circle read as open and its top as covered."""
    pts = mask_openings._arc_points(S, M, E)
    assert _radii(pts) == pytest.approx([R] * len(pts), rel=REL)
    assert _turns_covered(pts) == set(range(12))
    node = sexpr.loads('(gr_arc (start 113 110) (mid 107 110) (end 113 110) '
                       '(stroke (width 0.2) (type default)) (layer "F.Mask"))')
    opening = mask_openings._graphic(node, "arc", 0.0, lambda p: p)
    assert opening.contains(110.0, 113.0) and opening.contains(110.0, 107.0)
    assert not opening.contains(110.0, 110.0)
    # 2-degree chords: the polyline's own extremes sit within r (1 - cos 1 deg) of the circle's
    assert opening.bbox == pytest.approx((106.9, 106.9, 113.1, 113.1), abs=1e-3)


def test_mask_opening_of_a_whole_turn_arc_track(tmp_path):
    board = ('(kicad_pcb (version 20241229) (generator "pcbnew")\n'
             ' (layers (0 "F.Cu" signal) (1 "F.Mask" user))\n'
             ' (setup (pad_to_mask_clearance 0))\n (net 0 "")\n'
             ' (arc (start 113 110) (mid 107 110) (end 113 110) (width 0.3) '
             '(layers "F.Cu" "F.Mask") (solder_mask_margin 0.1) (net 0))\n)\n')
    front = mask_openings.read_mask_openings(sexpr.loads(board)).near(
        "F.Mask", (100.0, 100.0, 120.0, 120.0))
    assert [o.source for o in front] == ["track"]
    assert front[0].contains(110.0, 113.0) and not front[0].contains(110.0, 110.0)


def test_courtyard_arc_closes_into_the_disc():
    """On main the arc was the two-point path [start, end], which ``_chain``
    drops as a zero-length segment: the footprint had no drawn courtyard."""
    node = sexpr.loads('(fp_arc (start 3 0) (mid -3 0) (end 3 0) '
                       '(stroke (width 0.05) (type default)) (layer "F.CrtYd"))')
    loops = courtyard_outline.courtyard_loops([node])
    assert loops is not None and len(loops) == 1
    assert _radii(loops[0], (0.0, 0.0)) == pytest.approx([3.0] * len(loops[0]), rel=REL)
    n = courtyard_outline._CIRCLE_SEGS
    assert len(loops[0]) == n
    area = abs(courtyard_outline._area2(loops[0])) / 2.0
    assert area == pytest.approx(0.5 * n * 9.0 * math.sin(2 * math.pi / n), rel=1e-9)
    pieces = courtyard_outline.courtyard_pieces([node])
    assert len(pieces) == 1                      # a convex polygon stays one piece


def test_a_courtyard_dot_is_still_nothing():
    node = sexpr.loads('(fp_arc (start 3 0) (mid 3 0) (end 3 0) '
                       '(stroke (width 0.05) (type default)) (layer "F.CrtYd"))')
    assert courtyard_outline.courtyard_loops([node]) is None


def test_a_polygon_with_a_whole_turn_arc_carries_the_circle():
    node = sexpr.loads('(fp_poly (pts (arc (start 3 0) (mid -3 0) (end 3 0))) '
                       '(stroke (width 0.05) (type default)) (fill no) (layer "F.CrtYd"))')
    loops = courtyard_outline.courtyard_loops([node])
    assert loops is not None and len(loops[0]) == courtyard_outline._CIRCLE_SEGS


def test_the_placement_reader_bounds_the_arc_as_its_circle():
    """The courtyard / Edge.Cuts box is built from each graphic's defining points.
    Three points on a diameter span a line, so the box had no height and the
    courtyard prefilter never reached the outline test."""
    node = sexpr.loads('(fp_arc (start 3 0) (mid -3 0) (end 3 0) '
                       '(stroke (width 0.05) (type default)) (layer "F.CrtYd"))')
    assert placement_board._bbox(placement_board._graphic_points(node)) == pytest.approx(
        (-3.0, -3.0, 3.0, 3.0), rel=REL)
    # an ordinary arc is still its three points (start, end, mid), as before
    node = sexpr.loads('(fp_arc (start 3 0) (mid 0 3) (end -3 0) '
                       '(stroke (width 0.05) (type default)) (layer "F.CrtYd"))')
    assert placement_board._graphic_points(node) == [(3.0, 0.0), (-3.0, 0.0), (0.0, 3.0)]


def test_silk_arc_is_the_whole_ring():
    pts = silk_geometry.arc_polyline(S, M, E)
    assert _radii(pts) == pytest.approx([R] * len(pts), rel=REL)
    assert _turns_covered(pts) == set(range(12))
    assert len(pts) == 181                       # 2-degree chords, both ends


def test_schematic_arc_is_a_dot_at_its_start():
    """eeschema inks only the start point. On main the arc was the two chords
    start-mid-start, so text over the middle of the diameter read as on ink."""
    assert body_ink._arc_points((3.0, 0.0), (-3.0, 0.0), (3.0, 0.0)) == [(3.0, 0.0), (3.0, 0.0)]
    shape = (("arc", (3.0, 0.0), (-3.0, 0.0), (3.0, 0.0)),)
    assert body_ink.rect_touches_ink((2.9, -0.1, 3.1, 0.1), shape)
    assert not body_ink.rect_touches_ink((-0.5, -0.1, 0.5, 0.1), shape)      # mid-diameter
    assert not body_ink.rect_touches_ink((-0.5, 2.9, 0.5, 3.1), shape)       # top of "circle"


def test_fab_drawing_box_of_a_whole_turn_arc_is_the_circles_box():
    pts = fab_drawings._arc_box(S, M, E)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx((107, 107, 113, 113), rel=REL)
    # KiCad's own Diode_THT:Diode_Bridge_Round_D9.0mm draws its F.Fab body this way
    pts = fab_drawings._arc_box((-2.0, 2.5), (7.0, 2.5), (-2.0, 2.5))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx((-2, -2, 7, 7), rel=REL)


def test_arc_track_length_of_a_whole_turn_is_the_circumference():
    """KiCad's DRC names this track 'length 18.8496 mm'. Main: 0 and 12."""
    want = 2 * math.pi * R
    assert board_craft_copper._arc_length(S, M, E) == pytest.approx(want, rel=REL)
    assert engines._arc_length(*S, *M, *E) == pytest.approx(want, rel=REL)


def test_copper_arc_points_is_unchanged_by_the_move():
    """SR-3345's behaviour, now served by ``arc_circle``."""
    pts = arc_points(S, M, E, 0.001)
    assert _radii(pts) == pytest.approx([R] * len(pts), rel=REL)
    assert _turns_covered(pts) == set(range(12))
    assert arc_points(S, S, S, 0.001) == [S, S]
    assert arc_points((0, 0), (1, 1), (2, 2), 0.001) == [(0, 0), (2, 2)]


# --- KiCad is the oracle ----------------------------------------------------

_BOARD = """(kicad_pcb (version 20241229) (generator "pcbnew") (generator_version "9.0")
 (general (thickness 1.6))
 (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) (1 "F.Mask" user)
  (3 "B.Mask" user) (25 "Edge.Cuts" user) (31 "F.CrtYd" user) (35 "F.Fab" user))
 (setup (pad_to_mask_clearance 0))
 (net 0 "")
 (net 1 "A")
 (net 2 "B")
 (gr_rect (start 90 90) (end 150 130) (stroke (width 0.1) (type default)) (fill no)
  (layer "Edge.Cuts"))
 (gr_arc (start 113 110) (mid 107 110) (end 113 110) (stroke (width 0.2) (type default))
  (layer "F.Mask"))
 (gr_arc (start 133 110) (mid 127 110) (end 133 110) (stroke (width 0.2) (type default))
  (layer "F.SilkS"))
 (arc (start 113 120) (mid 107 120) (end 113 120) (width 0.3) (layers "F.Cu" "F.Mask")
  (solder_mask_margin 0.1) (net 0))
 (footprint "t:A" (layer "F.Cu") (at 100 100)
  (property "Reference" "A1" (at 0 -4) (layer "F.Fab")
   (effects (font (size 1 1) (thickness 0.15))))
  (fp_arc (start 3 0) (mid -3 0) (end 3 0) (stroke (width 0.05) (type default))
   (layer "F.CrtYd"))
  (fp_arc (start 3 0) (mid -3 0) (end 3 0) (stroke (width 0.12) (type default))
   (layer "F.SilkS"))
  (pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu" "F.Mask") (net 1 "A"))
 )
 (footprint "t:B" (layer "F.Cu") (at 100 102)
  (property "Reference" "B1" (at 0 4) (layer "F.Fab")
   (effects (font (size 1 1) (thickness 0.15))))
  (fp_rect (start -0.5 -0.5) (end 0.5 0.5) (stroke (width 0.05) (type default)) (fill no)
   (layer "F.CrtYd"))
  (pad "1" smd rect (at 0 0) (size 0.4 0.4) (layers "F.Cu" "F.Mask") (net 2 "B"))
 )
)
"""


def _cli(*args) -> None:
    subprocess.run(["kicad-cli", *map(str, args)], capture_output=True, text=True, timeout=300,
                   check=True, stdin=subprocess.DEVNULL)


def _svg_circles(tmp_path, pcb, layer) -> list[tuple[float, float, float]]:
    """``(cx, cy, r)`` of every circle KiCad plots on ``layer``, relative to the
    first one's centre so the page origin drops out."""
    out = tmp_path / f"{layer}.svg"
    _cli("pcb", "export", "svg", "--layers", layer, "--exclude-drawing-sheet",
         "--page-size-mode", "2", "-o", out, pcb)
    return [tuple(float(v) for v in m.groups()) for m in re.finditer(
        r'<circle cx="([\d.]+)" cy="([\d.]+)" r="([\d.]+)"', out.read_text())]


def test_our_courtyard_overlap_on_the_oracle_board(tmp_path):
    """B1 sits inside A1's disc, 1.5 mm clear of the diameter: an overlap only if
    the arc is the circle. Main reported none (A1 fell back to no outline)."""
    pcb = tmp_path / "arc.kicad_pcb"
    pcb.write_text(_BOARD)
    ours = check_placement(pcb, run_drc=False)["courtyard_overlaps"]
    assert [r["refs"] for r in ours] == [["A1", "B1"]]
    assert all(r.get("method") != "bbox" for r in ours)


@needs_kicad
def test_kicad_treats_the_courtyard_arc_as_a_disc_and_the_track_as_a_turn(tmp_path):
    pcb = tmp_path / "arc.kicad_pcb"
    pcb.write_text(_BOARD)
    rep = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(rep), str(pcb)], capture_output=True, text=True, timeout=300,
                   check=False, stdin=subprocess.DEVNULL)
    violations = json.loads(rep.read_text())["violations"]
    kinds = {v["type"] for v in violations}
    assert "courtyards_overlap" in kinds and "malformed_courtyard" not in kinds
    lengths = [float(m.group(1)) for v in violations for it in v["items"]
               for m in [re.search(r"Track \(arc\).*length ([\d.]+) mm", it["description"])] if m]
    assert lengths, "KiCad no longer names the arc track's length in its DRC report"
    assert lengths[0] == pytest.approx(board_craft_copper._arc_length(
        (113, 120), (107, 120), (113, 120)), abs=1e-4)


@needs_kicad
@pytest.mark.parametrize("layer,count", [("F.Mask", 1), ("F.SilkS", 2), ("F.CrtYd", 1)])
def test_kicad_plots_the_whole_circle_on_each_board_layer(tmp_path, layer, count):
    """The SVG plotter writes a start == end ``gr_arc`` / ``fp_arc`` as a
    ``<circle r="3">`` (the arc track comes out as a zero-length SVG arc: its
    Gerber is the full ``G75`` turn, which the DRC length above already pins)."""
    pcb = tmp_path / "arc.kicad_pcb"
    pcb.write_text(_BOARD)
    circles = _svg_circles(tmp_path, pcb, layer)
    assert len(circles) == count
    assert [c[2] for c in circles] == pytest.approx([3.0] * count, abs=1e-3)


@needs_kicad
def test_eeschema_inks_only_the_start_of_such_an_arc(tmp_path):
    """The schematic plotter writes the arc with identical end points: SVG, PS and
    PDF all render that as a dot (measured on the PDF for SR-3346), where pcbnew's
    plotter writes a circle. An ordinary arc beside it is the control."""
    sch = tmp_path / "s.kicad_sch"
    sch.write_text("""(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0")
 (uuid "11111111-1111-1111-1111-111111111111")
 (paper "A4")
 (lib_symbols
  (symbol "t:ARC" (exclude_from_sim no) (in_bom yes) (on_board yes)
   (property "Reference" "U" (at 0 10 0) (effects (font (size 1.27 1.27)) (hide yes)))
   (property "Value" "ARC" (at 0 -10 0) (effects (font (size 1.27 1.27)) (hide yes)))
   (symbol "ARC_0_1"
    (arc (start 3 0) (mid -3 0) (end 3 0) (stroke (width 0.254) (type default))
     (fill (type none)))
    (arc (start 20 0) (mid 17 3) (end 14 0) (stroke (width 0.254) (type default))
     (fill (type none)))
   )
  )
 )
 (symbol (lib_id "t:ARC") (at 100 100 0) (unit 1) (exclude_from_sim no) (in_bom yes)
  (on_board yes) (dnp no)
  (uuid "22222222-1111-1111-1111-111111111111")
  (property "Reference" "U1" (at 0 -10 0) (effects (font (size 1.27 1.27)) (hide yes)))
  (property "Value" "ARC" (at 0 10 0) (effects (font (size 1.27 1.27)) (hide yes)))
  (instances (project "s" (path "/11111111-1111-1111-1111-111111111111"
   (reference "U1") (unit 1))))
 )
 (sheet_instances (path "/" (page "1")))
)
""")
    out = tmp_path / "svg"
    _cli("sch", "export", "svg", "--exclude-drawing-sheet", "-o", out, sch)
    svg = next(out.glob("*.svg")).read_text()
    assert "<circle" not in svg and "<ellipse" not in svg
    arcs = re.findall(
        r'<path d="M([\d.]+) ([\d.]+) A([\d.]+) [\d.]+ [\d.]+ \d \d ([\d.]+) ([\d.]+)"', svg)
    ends = sorted(((float(a), float(b)), (float(d), float(e))) for a, b, _, d, e in arcs)
    assert ends == [((103.0, 100.0), (103.0, 100.0)), ((120.0, 100.0), (114.0, 100.0))]


# --- ordinary arcs: each reader against the code it had ----------------------
#
# The functions below are the bodies on main at 86e349137, verbatim but for their
# names. They are the reference for the sweep only.

def _old_mask(s, m, e):
    ax, ay, bx, by, cx, cy = *s, *m, *e
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [s, m, e]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    a0 = math.atan2(ay - uy, ax - ux)
    a1 = math.atan2(by - uy, bx - ux)
    a2 = math.atan2(cy - uy, cx - ux)
    two_pi = 2.0 * math.pi
    sweep = (a2 - a0) % two_pi
    if (a1 - a0) % two_pi > sweep:
        sweep -= two_pi
    n = max(8, int(abs(sweep) / math.radians(2.0)) + 1)
    return [(ux + r * math.cos(a0 + sweep * i / n), uy + r * math.sin(a0 + sweep * i / n))
            for i in range(n + 1)]


def _old_courtyard(a, m, b):
    ax, ay = a
    bx, by = b
    mx, my = m
    d = 2 * (ax * (my - by) + mx * (by - ay) + bx * (ay - my))
    if abs(d) < 1e-9:
        return [a, b]
    ux = ((ax * ax + ay * ay) * (my - by) + (mx * mx + my * my) * (by - ay)
          + (bx * bx + by * by) * (ay - my)) / d
    uy = ((ax * ax + ay * ay) * (bx - mx) + (mx * mx + my * my) * (ax - bx)
          + (bx * bx + by * by) * (mx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    t0, tm, t1 = (math.atan2(p[1] - uy, p[0] - ux) for p in (a, m, b))

    def ccw(s, e):
        return (e - s) % (2 * math.pi)
    span = ccw(t0, t1)
    if ccw(t0, tm) > span:
        span -= 2 * math.pi
    n = max(2, math.ceil(abs(math.degrees(span)) / 10.0))
    pts = [(ux + r * math.cos(t0 + span * i / n), uy + r * math.sin(t0 + span * i / n))
           for i in range(n + 1)]
    pts[0], pts[-1] = a, b
    return pts


def _old_silk(start, mid, end):
    a, b, c = start, mid, end
    d = 2 * (a[0] * (b[1] - c[1]) + b[0] * (c[1] - a[1]) + c[0] * (a[1] - b[1]))
    if abs(d) < 1e-12:
        return [start, mid, end]
    sa, sb, sc = (a[0] ** 2 + a[1] ** 2, b[0] ** 2 + b[1] ** 2, c[0] ** 2 + c[1] ** 2)
    cx = (sa * (b[1] - c[1]) + sb * (c[1] - a[1]) + sc * (a[1] - b[1])) / d
    cy = (sa * (c[0] - b[0]) + sb * (a[0] - c[0]) + sc * (b[0] - a[0])) / d
    r = math.hypot(start[0] - cx, start[1] - cy)
    a0, am, a1 = (math.atan2(p[1] - cy, p[0] - cx) for p in (start, mid, end))
    sweep = (a1 - a0) % (2 * math.pi)
    if (am - a0) % (2 * math.pi) > sweep:
        sweep -= 2 * math.pi
    n = max(2, math.ceil(abs(math.degrees(sweep)) / 2.0))
    return [(cx + r * math.cos(a0 + sweep * i / n),
             cy + r * math.sin(a0 + sweep * i / n)) for i in range(n + 1)]


def _old_body_ink(s, m, e):
    ax, ay = s
    bx, by = m
    cx, cy = e
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return [s, m, e]
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    rad = math.hypot(ax - ux, ay - uy)
    t_s = math.atan2(ay - uy, ax - ux)
    t_m = math.atan2(by - uy, bx - ux)
    t_e = math.atan2(cy - uy, cx - ux)
    sweep = (t_e - t_s) % (2 * math.pi)
    if (t_m - t_s) % (2 * math.pi) > sweep:
        sweep -= 2 * math.pi
    return [(ux + rad * math.cos(t_s + sweep * k / 8), uy + rad * math.sin(t_s + sweep * k / 8))
            for k in range(8 + 1)]


def _old_arc_box(s, m, e):
    (x1, y1), (x2, y2), (x3, y3) = s, m, e
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return [s, m, e]
    cx = ((x1**2 + y1**2) * (y2 - y3) + (x2**2 + y2**2) * (y3 - y1)
          + (x3**2 + y3**2) * (y1 - y2)) / d
    cy = ((x1**2 + y1**2) * (x3 - x2) + (x2**2 + y2**2) * (x1 - x3)
          + (x3**2 + y3**2) * (x2 - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)

    def ang(p):
        return math.atan2(p[1] - cy, p[0] - cx) % (2 * math.pi)

    a0, am, a1 = ang(s), ang(m), ang(e)
    ccw = (am - a0) % (2 * math.pi) < (a1 - a0) % (2 * math.pi)
    span = (a1 - a0) % (2 * math.pi) if ccw else (a0 - a1) % (2 * math.pi)
    pts = [s, m, e]
    for k in range(4):
        q = k * math.pi / 2
        off = (q - a0) % (2 * math.pi) if ccw else (a0 - q) % (2 * math.pi)
        if off <= span:
            pts.append((cx + r * math.cos(q), cy + r * math.sin(q)))
    return pts


def _old_craft_length(a, m, b):
    ax, ay = a
    bx, by = b
    mx, my = m
    d = 2.0 * (ax * (my - by) + mx * (by - ay) + bx * (ay - my))
    chord = math.hypot(bx - ax, by - ay)
    if abs(d) < 1e-12:
        return chord
    ux = ((ax * ax + ay * ay) * (my - by) + (mx * mx + my * my) * (by - ay)
          + (bx * bx + by * by) * (ay - my)) / d
    uy = ((ax * ax + ay * ay) * (bx - mx) + (mx * mx + my * my) * (ax - bx)
          + (bx * bx + by * by) * (mx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    half = math.asin(min(1.0, chord / (2.0 * r)))
    cross_m = (bx - ax) * (my - ay) - (by - ay) * (mx - ax)
    cross_c = (bx - ax) * (uy - ay) - (by - ay) * (ux - ax)
    theta = 2.0 * half if cross_m * cross_c <= 0 else 2.0 * math.pi - 2.0 * half
    return r * theta


def _old_engine_length(x1, y1, xm, ym, x2, y2):
    d = 2 * (x1 * (ym - y2) + xm * (y2 - y1) + x2 * (y1 - ym))
    if abs(d) < 1e-12:
        return math.hypot(xm - x1, ym - y1) + math.hypot(x2 - xm, y2 - ym)
    s1, sm, s2 = x1 * x1 + y1 * y1, xm * xm + ym * ym, x2 * x2 + y2 * y2
    cx = (s1 * (ym - y2) + sm * (y2 - y1) + s2 * (y1 - ym)) / d
    cy = (s1 * (x2 - xm) + sm * (x1 - x2) + s2 * (xm - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)
    a1, am, a2 = (math.atan2(y - cy, x - cx) for x, y in ((x1, y1), (xm, ym), (x2, y2)))
    sweep = (a2 - a1) % (2 * math.pi)
    if (am - a1) % (2 * math.pi) > sweep:
        sweep = 2 * math.pi - sweep
    return r * sweep


def _sweep_arcs() -> list[tuple]:
    """1,152 non-degenerate arcs on a grid, plus 400 seeded random ones.

    Grid: 4 centres x 4 radii (0.05 - 40 mm) x 12 start angles x 6 sweeps from 5 to
    355 degrees, counter-clockwise; the same arcs run the other way are added by
    swapping start and end. The random ones go either way, with the mid point
    anywhere from 20 % to 80 % along. Coordinates are rounded to KiCad's 1 nm, as
    a file would carry them."""
    def arc(cx, cy, r, a0, sw, f=0.5):
        return tuple((round(cx + r * math.cos(a0 + sw * t), 6),
                      round(cy + r * math.sin(a0 + sw * t), 6)) for t in (0.0, f, 1.0))
    arcs = [arc(cx, cy, r, math.radians(30.0 * k + 7.0), math.radians(deg))
            for cx, cy in ((0.0, 0.0), (110.0, 110.0), (-37.5, 12.25), (250.0, -180.0))
            for r in (0.05, 0.635, 3.0, 40.0)
            for k in range(12)
            for deg in (5.0, 45.0, 90.0, 179.0, 270.0, 355.0)]
    rng = random.Random(3346)
    for _ in range(400):
        sw = math.radians(rng.uniform(3.0, 357.0)) * rng.choice((-1, 1))
        arcs.append(arc(rng.uniform(-200, 200), rng.uniform(-200, 200), rng.uniform(0.05, 60.0),
                        rng.uniform(0, 2 * math.pi), sw, rng.uniform(0.2, 0.8)))
    return arcs + [(e, m, s) for s, m, e in arcs[:1152]]


ARCS = _sweep_arcs()
# Agreement bound for point lists, in mm. Every reader's coordinates here are under
# 320 mm, so 1e-9 mm is a relative 3e-12 or tighter; the lists are in fact equal bit
# for bit on this sweep, but for one silk arc that is 6.4e-13 mm off (the old silk
# code squared with ``**``).
POINT_TOL_MM = 1e-9


def _same_points(new, old):
    assert len(new) == len(old)
    for p, q in zip(new, old, strict=True):
        assert abs(p[0] - q[0]) <= POINT_TOL_MM and abs(p[1] - q[1]) <= POINT_TOL_MM


def test_the_sweep_is_what_it_says():
    assert len(ARCS) == 1152 + 400 + 1152
    assert not any(is_whole_turn(s, e) for s, _, e in ARCS)
    assert all(arc_circle(s, m, e) is not None for s, m, e in ARCS)
    signs = {arc_circle(s, m, e).sweep > 0 for s, m, e in ARCS}
    assert signs == {True, False}


@pytest.mark.parametrize("new,old", [
    (mask_openings._arc_points, _old_mask),
    (courtyard_outline._arc_points, _old_courtyard),
    (silk_geometry.arc_polyline, _old_silk),
    (body_ink._arc_points, _old_body_ink),
], ids=["mask_openings", "courtyard_outline", "silk_geometry", "body_ink"])
def test_ordinary_arcs_tessellate_as_before(new, old):
    for s, m, e in ARCS:
        _same_points(new(s, m, e), old(s, m, e))


def test_ordinary_arcs_reach_the_placement_reader_as_their_three_points():
    """Start, end and mid come through exactly as written. Since SR-3355 they are
    followed by each axis extreme of the circle that the arc passes outside those
    three (this test pinned the three alone, which under-bounds a bulging arc)."""
    grew = 0
    for s, m, e in ARCS:
        node = sexpr.loads(f"(gr_arc (start {s[0]!r} {s[1]!r}) (mid {m[0]!r} {m[1]!r}) "
                           f"(end {e[0]!r} {e[1]!r}))")
        got = placement_board._graphic_points(node)
        assert got[:3] == [s, e, m]
        x0, y0, x1, y1 = placement_board._bbox([s, e, m])
        extremes = arc_circle(s, m, e).axis_extremes()
        for p in got[3:]:
            assert p in extremes
            assert p[0] < x0 or p[0] > x1 or p[1] < y0 or p[1] > y1
        grew += len(got) > 3
    assert 0 < grew < len(ARCS)


def test_ordinary_arc_boxes_are_as_before():
    for s, m, e in ARCS:
        new, old = fab_drawings._arc_box(s, m, e), _old_arc_box(s, m, e)
        _same_points(new, old)


def test_ordinary_arc_lengths_are_as_before():
    """The engines reader already used radius x sweep and agrees to 1e-12. The
    craft reader used ``asin(chord / 2r)``, which is ill-conditioned as the arc
    nears a half turn (d asin / dx is unbounded at 1), so it is held to 1e-6
    against its own old output — and to 1e-12 against the engines reader's old
    output, which is the same quantity computed the well-conditioned way."""
    for s, m, e in ARCS:
        craft = board_craft_copper._arc_length(s, m, e)
        assert craft == pytest.approx(_old_craft_length(s, m, e), rel=1e-6)
        assert craft == pytest.approx(_old_engine_length(*s, *m, *e), rel=REL)
        assert engines._arc_length(*s, *m, *e) == pytest.approx(
            _old_engine_length(*s, *m, *e), rel=REL)


@pytest.mark.parametrize("new,old", [
    (mask_openings._arc_points, _old_mask),
    (courtyard_outline._arc_points, _old_courtyard),
    (silk_geometry.arc_polyline, _old_silk),
    (body_ink._arc_points, _old_body_ink),
    (fab_drawings._arc_box, _old_arc_box),
], ids=["mask_openings", "courtyard_outline", "silk_geometry", "body_ink", "fab_drawings"])
def test_a_straight_run_and_a_dot_are_as_before(new, old):
    line = ((0.0, 0.0), (1.0, 1.0), (2.0, 2.0))
    assert new(*line) == old(*line)
    if new is not body_ink._arc_points:          # eeschema's dot is [s, e], see above
        assert new(S, S, S) == old(S, S, S)
    assert board_craft_copper._arc_length(*line) == _old_craft_length(*line)
    assert engines._arc_length(0, 0, 1, 1, 2, 2) == _old_engine_length(0, 0, 1, 1, 2, 2)


def test_the_old_code_is_what_the_issue_says_it_was():
    """The before of the degenerate arc, so the table in the PR is a test."""
    assert _old_mask(S, M, E) == [S, M, E]                       # a slot along the diameter
    assert _old_courtyard(S, M, E) == [S, E]                     # a point
    assert _old_silk(S, M, E) == [S, M, E]
    assert _old_body_ink(S, M, E) == [S, M, E]
    assert _old_arc_box(S, M, E) == [S, M, E]                    # a box with no height
    assert _old_craft_length(S, M, E) == 0.0
    assert _old_engine_length(*S, *M, *E) == 12.0                # twice the diameter
