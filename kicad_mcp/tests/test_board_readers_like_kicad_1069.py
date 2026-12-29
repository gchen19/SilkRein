"""#1069 — the shared board and project readers take what KiCad 10.0.9 takes.

Every expected value here was read off KiCad itself on the same made-up board: pcbnew for
the shapes, the layers and the ranges, kicad-cli's DRC for the rules.
"""
from __future__ import annotations

import json
import math
import random

import pytest
from silkrein.analysis.analysis import stencil
from silkrein.analysis.analysis.impedance import analyze_impedance
from silkrein.analysis.analysis.rf_rules import check_rf_structure_layout
from silkrein.core.analysis.pdn_graphics import joined_ring
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.layout.authoring.pcb.courtyard_outline import polygon_pieces
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.route.autorouter.derived_rules import derive
from silkrein.route.explain_errors import board_rules, classes_of
from silkrein.route.rule_view import rules_view

OUTER = [(0, 0), (20, 0), (20, 20), (0, 20)]
HOLE = [(5, 5), (15, 5), (15, 15), (5, 15)]


def _area(ring) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1]
                   for a, b in zip(ring, [*ring[1:], ring[0]], strict=True))) / 2


def _inside(ring, x, y) -> bool:
    hit = False
    for (ax, ay), (bx, by) in zip(ring, [*ring[1:], ring[0]], strict=True):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            hit = not hit
    return hit


def _polygon(ring) -> str:
    return "(polygon (pts " + " ".join(f"(xy {x} {y})" for x, y in ring) + "))"


def _zone(rings, *, net='(net 1) (net_name "GND")', layers='(layer "F.Cu")', extra="") -> str:
    return (f'(zone {net} {layers} (uuid "z") (hatch edge 0.5) {extra} (connect_pads '
            f'(clearance 0.2)) (min_thickness 0.2) {" ".join(map(_polygon, rings))})')


def _pads(own="", of_footprint="") -> str:
    pads = " ".join(f'(pad "{n}" smd rect (at {n} 0) (size 0.6 1) (layers "F.Cu" "F.Mask") '
                    f'{own} (net {n} "{net}") (uuid "p{n}"))' for n, net in ((1, "GND"), (2, "A")))
    return (f'(footprint "t:t" (layer "F.Cu") (uuid "f") (at 10 10) {of_footprint} '
            f'(property "Reference" "R1" (at 0 0) (layer "F.SilkS") (uuid "r")) {pads})')


KEEPOUT = ("(keepout (tracks not_allowed) (vias not_allowed) (pads not_allowed) "
           "(copperpour not_allowed) (footprints allowed))")


def _board(tmp_path, *items, pro=None, setup="(pad_to_mask_clearance 0)"):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")\n'
        '(layers (0 "F.Cu" signal) (4 "In1.Cu" signal) (6 "In2.Cu" signal) (2 "B.Cu" signal) '
        '(1 "F.Mask" user) (25 "Edge.Cuts" user))\n'
        f'(setup {setup}) (net 0 "") (net 1 "GND") (net 2 "A")\n' + "\n".join(items) + ")\n",
        encoding="utf-8")
    pcb.with_suffix(".kicad_pro").write_text(json.dumps(pro or {}), encoding="utf-8")
    return pcb


# -- 1: a further polygon is a hole -----------------------------------------------------

@pytest.mark.parametrize("hole", [HOLE, HOLE[::-1], HOLE[2:] + HOLE[:2]])
def test_a_second_polygon_is_a_hole(tmp_path, hole):
    """pcbnew: one outline, one hole, 300 of 400 mm² for the pour and for the rule area."""
    pcb = _board(tmp_path, _zone([OUTER, hole]), _zone([OUTER, hole], net="", extra=KEEPOUT),
                 _pads())
    parsed = _parse_pcb(pcb)
    (zone,), (area,) = parsed["zones"], parsed["keepouts"]
    (placed,) = read_placed_board(pcb).keepouts
    for ring in (zone.outline, area.outline, placed.outline):
        assert _area(ring) == pytest.approx(300)
        assert _inside(ring, 2, 10)
        assert _inside(ring, 17, 3)
        assert not _inside(ring, 10, 10)


def test_an_arc_of_a_hole_counts(tmp_path):
    disc = ("(polygon (pts (arc (start 5 10) (mid 10 5) (end 15 10)) "
            "(arc (start 15 10) (mid 10 15) (end 5 10))))")
    text = _zone([OUTER], net="", extra=KEEPOUT)[:-1] + disc + ")"
    pcb = _board(tmp_path, text, _pads())
    (placed,) = read_placed_board(pcb).keepouts
    (area,) = _parse_pcb(pcb)["keepouts"]
    assert placed.curved
    assert _area(placed.outline) == pytest.approx(400 - 25 * math.pi, abs=0.2)
    assert _area(area.outline) == pytest.approx(400 - 25 * math.pi, abs=0.5)


def test_one_polygon_reads_as_before():
    assert joined_ring([OUTER]) == OUTER
    assert joined_ring([OUTER, HOLE[:2]]) == OUTER                       # no hole at all
    assert joined_ring([OUTER, [(30, 0), (40, 0), (40, 9)]]) == OUTER    # lies outside


def _boxes(cells, rng):
    """One random four-sided hole in each cell of a 5 mm grid."""
    out = []
    for cx, cy in cells:
        x, y = cx * 5 + rng.uniform(.3, 1.5), cy * 5 + rng.uniform(.3, 1.5)
        w, h = rng.uniform(1, 3), rng.uniform(1, 3)
        ring = [(x, y), (x + w, y + rng.uniform(0, .3)), (x + w, y + h), (x, y + h)]
        k = rng.randrange(4)
        ring = ring[k:] + ring[:k]
        out.append(ring[::-1] if rng.random() < .5 else ring)
    return out


@pytest.mark.parametrize("level", [False, True])
@pytest.mark.parametrize("seed", range(12))
def test_many_holes_keep_area_inside_test_and_pieces(seed, level):
    """The ring answers as the shape does, and so do the convex pieces placement cuts it into.
    ``level`` puts the holes on one line, where a join meets the corners of other holes."""
    rng = random.Random(seed)
    if level:
        holes = [[(x, 5), (x + 2, 5), (x + 2, 8), (x, 8)] for x in (2, 6, 10, 15)]
    else:
        cells = rng.sample([(i, j) for i in range(4) for j in range(4)], rng.randint(1, 9))
        holes = _boxes(cells, rng)
    rng.shuffle(holes)
    ring = joined_ring([[(float(x), float(y)) for x, y in OUTER], *holes])
    copper = 400 - sum(map(_area, holes))
    assert _area(ring) == pytest.approx(copper)
    pieces = polygon_pieces(ring)
    assert sum(map(_area, pieces)) == pytest.approx(copper)
    for _ in range(300):
        x, y = rng.uniform(-1, 21), rng.uniform(-1, 21)
        want = _inside(OUTER, x, y) and not any(_inside(h, x, y) for h in holes)
        assert _inside(ring, x, y) == want
        assert any(_inside(p, x, y) for p in pieces) == want


TOUCHING = {
    "left side": [[(0, 5), (4, 5), (4, 9), (0, 9)]],
    "highest side": [[(5, 20), (10, 15), (10, 20)]],
    "lowest side": [[(5, 0), (10, 5), (10, 0)]],
    "a corner": [[(20, 20), (15, 18), (18, 15)]],
    "the first corner": [[(0, 0), (5, 2), (2, 5)]],
    "a hole, from above": [[(2, 5), (8, 5), (8, 9), (2, 9)], [(5, 5), (7, 2), (7, 5)]],
    "a hole, from below": [[(2, 5), (8, 5), (8, 9), (2, 9)], [(5, 9), (7, 12), (7, 9)]],
    "a corner of a hole": [[(2, 5), (8, 5), (8, 9), (2, 9)], [(8, 9), (12, 9), (12, 12)]],
    "the room left by two others": [[(5, 5), (10, 5), (5, 10)], [(10, 5), (10, 10), (5, 10)],
                                    [(10, 5), (14, 5), (14, 10), (10, 10)]],
    "corners on every side": [[(0, 10), (10, 0), (20, 10), (10, 20)]],
}


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("where", TOUCHING)
def test_a_hole_that_touches_the_outline_or_another_hole(where, turned):
    holes = [h[::-1] if turned else h for h in TOUCHING[where]]
    ring = joined_ring([OUTER, *holes])
    copper = 400 - sum(map(_area, holes))
    assert _area(ring) == pytest.approx(copper)
    pieces = polygon_pieces(ring)
    assert sum(map(_area, pieces)) == pytest.approx(copper)
    rng = random.Random(1)
    for _ in range(300):
        x, y = rng.uniform(0, 20), rng.uniform(0, 20)
        want = not any(_inside(h, x, y) for h in holes)
        assert _inside(ring, x, y) == want
        assert any(_inside(p, x, y) for p in pieces) == want


@pytest.mark.parametrize("beside", [
    [(20, 5), (25, 5), (25, 9), (20, 9)], [(5, 20), (10, 25), (10, 20)],
    [(20, 20), (25, 20), (25, 25)]])
def test_a_ring_that_only_touches_from_outside_cuts_nothing(beside):
    assert joined_ring([OUTER, beside]) == OUTER


def test_the_stencil_review_reads_the_same_pours(tmp_path):
    pcb = _board(tmp_path, _zone([OUTER, HOLE], layers='(layers "F&B.Cu")'))
    (zone,) = stencil._parse_board(pcb).zones
    assert set(zone.layers) == {"F.Cu", "B.Cu"}
    assert _area(zone.outline) == pytest.approx(300)


# -- 2: F&B.Cu, and pours on no net -------------------------------------------------------

def test_both_outer_layers_by_one_name(tmp_path):
    pcb = _board(tmp_path, _zone([OUTER], layers='(layers "F&B.Cu")'),
                 _zone([OUTER], layers='(layers "F&B.Cu")', net="", extra=KEEPOUT),
                 _zone([OUTER], layers='(layers "*.Cu")'),
                 _zone([OUTER], layers='(layers "F&B.Cu" "In1.Cu" "F.Mask")'))
    parsed = _parse_pcb(pcb)
    assert [set(z.layers) for z in parsed["zones"]] == [
        {"F.Cu", "B.Cu"}, {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"}, {"F.Cu", "In1.Cu", "B.Cu"}]
    assert set(parsed["keepouts"][0].layers) == {"F.Cu", "B.Cu"}


@pytest.mark.parametrize("net", ["", '(net 0) (net_name "")', '(net "")'])
def test_a_pour_on_no_net_is_copper(tmp_path, net):
    (zone,) = _parse_pcb(_board(tmp_path, _zone([OUTER], net=net)))["zones"]
    assert zone.net_id == 0


@pytest.mark.parametrize(("net", "held"), [
    ('(net 1) (net_name "GND")', True), ("", False), ('(net 0) (net_name "")', False)])
def test_a_pour_on_no_net_is_no_reference_plane(tmp_path, net, held):
    """It is copper, but no return current flows in it: a line over it has no plane, and
    its impedance figure is not a pass."""
    pcb = _board(tmp_path, _zone([OUTER], net=net, layers='(layer "In1.Cu")'),
                 '(segment (start 2 10) (end 18 10) (width 0.3) (layer "F.Cu") (net 2) (uuid "s"))')
    height = {"dielectric_height_mm": 0.2, "dielectric_eps_r": 4.5}
    (row,) = analyze_impedance(pcb, targets={"A": 53.0}, **height)["nets"]
    assert row["reference_coverage"] == (1.0 if held else 0.0)
    assert row["within_tolerance"] is (True if held else None)
    rule = "controlled_impedance_feed"
    rf = check_rf_structure_layout(pcb, f_max_hz=1e9, nets=["A"], targets={"A": 53.0},
                                   rules=(rule,), **height)
    (row,) = rf["rules"][rule]["nets"]
    assert row["status"] == ("pass" if held else "skipped")


# -- 3: nets listed in a class ------------------------------------------------------------

def _classes(version) -> dict:
    meta = {} if version is None else {"meta": {"version": version}}
    return {"net_settings": {
        **meta, "netclass_patterns": [{"netclass": "P", "pattern": "B"}],
        "classes": [{"name": "Default", "clearance": 0.2}, {"name": "P", "clearance": 0.3},
                    {"name": "HV", "clearance": 2.0, "nets": ["A", "X*"]}]}}


@pytest.mark.parametrize(("version", "read"),
                         [(0, True), (1, True), (2, True), (3, False), (4, False), (None, False)])
def test_nets_in_a_class_are_read_from_the_projects_kicad_reads_them_from(tmp_path, version, read):
    """DRC with version 2: "netclass 'HV' clearance 2.0000 mm"; with 3 or none, nothing."""
    pro = _classes(version)
    rules = board_rules(_board(tmp_path, pro=pro))
    assert ("HV" in classes_of("A", rules)) is read
    assert ("HV" in classes_of("X7", rules)) is read      # KiCad makes patterns of them
    assert "P" in classes_of("B", rules)
    assert "HV" not in classes_of("B", rules)
    listed = [p for p in rules_view(pro)["patterns"] if p["netclass"] == "HV"]
    assert [p["pattern"] for p in listed] == (["A", "X*"] if read else [])


# -- 4: is a copper polygon filled --------------------------------------------------------

def _graphics(tmp_path, shape, fill):
    body = {"poly": "(pts (xy 0 0) (xy 4 0) (xy 4 4) (xy 0 4))",
            "rect": "(start 0 0) (end 4 4)", "circle": "(center 2 2) (end 4 2)"}[shape]
    pcb = _board(tmp_path, f'(gr_{shape} {body} (stroke (width 0.2) (type solid)) {fill} '
                           '(layer "F.Cu") (uuid "g"))')
    return _parse_pcb(pcb)["graphic_polys"]


@pytest.mark.parametrize("shape", ["poly", "rect", "circle"])
@pytest.mark.parametrize(("fill", "full"), [
    ("(fill yes)", True), ("(fill solid)", True), ("(fill hatch)", True),
    ("(fill no)", False), ("(fill none)", False), ("(fill)", False), ("", None)])
def test_a_shape_that_is_not_filled_is_its_line(tmp_path, shape, fill, full):
    """pcbnew: 17.63 mm² for a full polygon, 3.19 mm² for one that is only its line. One
    with no ``fill`` is full if it is a polygon, and a line if it is a rectangle or circle."""
    found = _graphics(tmp_path, shape, fill)
    if full is None:
        full = shape == "poly"
    if full:
        assert len(found) == 1
        assert len(found[0].outline) >= 4
    else:
        assert len(found) >= 4
        assert {len(g.outline) for g in found} == {2}
        assert {g.width_mm for g in found} == {0.2}


# -- 5: a minimum outside the range KiCad accepts -----------------------------------------

@pytest.mark.parametrize(("name", "value", "taken"), [
    ("min_track_width", -1518, 0.2), ("min_track_width", 30, 0.2), ("min_track_width", 25, 25),
    ("min_track_width", 0, 0), ("min_track_width", 0.127, 0.127), ("min_track_width", "x", 0.2),
    ("min_clearance", -1, 0.0), ("min_connection", 101, 0.0),
    ("min_copper_edge_clearance", -0.02, 0.5), ("min_copper_edge_clearance", -0.01, -0.01),
    ("min_hole_clearance", -1, 0.25), ("min_hole_to_hole", 11, 0.25),
    ("min_through_hole_diameter", -1, 0.3), ("min_via_diameter", 26, 0.5),
    ("min_via_annular_width", -1, 0.5), ("min_via_annular_width", None, 0.1),
    ("min_microvia_diameter", 11, 0.2), ("min_microvia_drill", 11, 0.1),
    ("min_resolved_spokes", 100, 2), ("min_silk_clearance", -10, -10),
    ("min_silk_clearance", -11, 0.0), ("min_text_height", -1, 0.8),
    ("min_text_thickness", 26, 0.08), ("max_error", 0, 0.005), ("max_error", 2, 0.005),
    ("solder_mask_to_copper_clearance", -1, 0.0), ("min_groove_width", -1, 0.0)])
def test_a_minimum_outside_kicads_range_is_its_default(name, value, taken):
    pro = {"board": {"design_settings": {"rules": {name: value}}}}
    assert rules_view(pro)["rules"][name] == pytest.approx(taken)


def test_the_route_explanation_takes_the_same_minimum(tmp_path):
    """DRC with -1518: "board setup constraints min width 0.2000 mm"."""
    pro = {"board": {"design_settings": {"rules": {"min_track_width": -1518}}}}
    assert board_rules(_board(tmp_path, pro=pro))["min_track"] == pytest.approx(0.2)


# -- 6: a clearance below zero ------------------------------------------------------------

PRO = {"net_settings": {"meta": {"version": 4}, "classes": [{"name": "Default", "clearance": 0.2}]}}


@pytest.mark.parametrize(("own", "of_footprint", "staged"), [
    ("", "", 0), ("(clearance -0.000001)", "", 0), ("", "(clearance -0.000001)", 0),
    ("(clearance -0.05)", "", 0), ("(clearance 0)", "", 0),
    # a pad that says none does not fall back on its footprint
    ("(clearance -0.000001)", "(clearance 0.05)", 0), ("(clearance 0)", "(clearance 0.05)", 0),
    ("(clearance 0.05)", "", 2), ("", "(clearance 0.05)", 2)])
def test_a_clearance_below_zero_leaves_the_class_in_force(tmp_path, own, of_footprint, staged):
    """The mask opening asks for 0.06 mm and the class for 0.2: only a real override of less
    than 0.06 needs a rule on the staged board. Read as an override, -0.000001 got one, and
    the router was let within 0.06 mm of a pad that DRC may hold to 0.2."""
    pcb = _board(tmp_path, _pads(own, of_footprint), setup="(pad_to_mask_clearance 0.05)")
    _text, rules = derive(pcb.read_text(encoding="utf-8"), PRO)
    assert len(rules.pad_rules) == staged


def test_placement_reads_none_as_zero_not_below(tmp_path):
    pcb = _board(tmp_path, _pads("(clearance -0.000001)", "(clearance 0.05)"))
    assert [p.own_clearance_mm for p in read_placed_board(pcb).pads] == [0.0, 0.0]
