"""#908 — rules of KiCad's that the placement repair did not hold a part to, each on a board that
is clean at the start: the stroke of a filled drawing, a rule area the part only stands near,
a courtyard on the other side, a large module that is no frame, the solder mask. ``legal`` is
asked just inside and just outside of the limit, and KiCad's DRC is asked the same."""
from __future__ import annotations

import json
import shutil
import subprocess

import numpy as np
import pytest
from silkrein.layout.authoring.pcb import quench_board as qb
from silkrein.layout.authoring.pcb import quench_clearance as qc
from silkrein.layout.authoring.pcb import quench_legality as ql
from silkrein.layout.authoring.pcb import quench_moves as qm

from tests._quench_boards import board as _board
from tests._quench_boards import part as _part

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
graded = pytest.mark.parametrize("graded", [False, pytest.param(True, marks=needs_kicad)],
                                 ids=["legal", "kicad"])
RULE = 0.15


def _project(pcb, clearance=RULE):
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {
            "min_clearance": 0.0, "min_hole_clearance": 0.1, "min_hole_to_hole": 0.1,
            "min_copper_edge_clearance": 0.1}, "rule_severities": {
                "pth_inside_courtyard": "error"}}},
        "net_settings": {"classes": [{"name": "Default", "clearance": clearance,
                                      "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3}]},
        "meta": {"version": 1}}))
    return pcb


KINDS = {"clearance", "shorting_items", "hole_clearance", "courtyards_overlap",
         "copper_edge_clearance", "items_not_allowed", "solder_mask_bridge",
         "pth_inside_courtyard"}


def _errors(pcb) -> list[str]:
    out = pcb.with_suffix(".drc.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "-o",
                    str(out), str(pcb)], check=True, capture_output=True)
    return sorted(v["type"] for v in json.loads(out.read_text())["violations"]
                  if v["type"] in KINDS)


def _ok(pcb, ref, pose, graded) -> bool:
    """May ``ref`` go to ``pose``: what ``legal`` says, or what KiCad finds on that board."""
    if graded:
        moved = pcb.with_name("moved.kicad_pcb")
        shutil.copy(pcb.with_suffix(".kicad_pro"), moved.with_suffix(".kicad_pro"))
        moved.write_text(qb.write_poses(pcb.read_text(), {ref: pose}))
        return not _errors(moved)
    board = qb.read_repair_board(pcb)
    x, y, rot = pose
    return bool(ql.Legality(board, board.poses).legal(ref, [x], [y], rot)[0])


def _search(pcb, cap=6.0, movable=("R1",)):
    got = qm.quench(qb.read_repair_board(pcb), movable=movable, failed_nets=["A"], cap_mm=cap)
    pcb.write_text(qb.write_poses(pcb.read_text(), got.poses))
    return got.poses


# --- a filled drawing with a stroke -----------------------------------------------------------

def _drawing(shape, stroke):
    what = {"poly": "gr_poly (pts (xy 14 4) (xy 16 4) (xy 16 16) (xy 14 16))",
            "rect": "gr_rect (start 14 4) (end 16 16)"}[shape]
    # a pad of the drawing's net lies in it, for KiCad to know the net by
    return (f'\t({what} (stroke (width {stroke}) (type solid)) (fill yes) (layer "F.Cu")'
            ' (net "Z"))\n') + _part("TP1", 15, 10, ("Z",), pads=[(0, 0)], body=(0.4, 0.4))


@graded
@pytest.mark.parametrize("shape", ["poly", "rect"])
@pytest.mark.parametrize("stroke", [0.2, 0.5, 1.0])
def test_the_stroke_of_a_filled_drawing_is_copper(tmp_path, shape, stroke, graded):
    """No rule of the board asks more than the clearance that holds here."""
    pcb = _project(_board(tmp_path, _part("R1", 5, 10, ("X", "A")), extra=_drawing(shape, stroke),
                          size=(30, 20)))
    edge = 14 - stroke / 2 - 1.1 - RULE
    assert _ok(pcb, "R1", (edge - 0.002, 10, 0), graded)
    assert not _ok(pcb, "R1", (edge + 0.01, 10, 0), graded)
    assert not _ok(pcb, "R1", (edge + 0.14, 10, 0), graded)


@needs_kicad
def test_a_search_beside_a_stroked_drawing_leaves_the_board_clean(tmp_path):
    for n in range(8):
        pull = "".join(_part(f"U{i}", 22, y, ("A",), pads=[(0, 0)]) for i, y in enumerate((4, 16)))
        pcb = _project(_board(tmp_path, _part("R1", 8.5 + 0.05 * n, 10, ("X", "A")), pull,
                              extra=_drawing("poly", 0.5), size=(30, 20)))
        assert not _errors(pcb)
        assert _search(pcb, cap=5.0) and not _errors(pcb), n


# --- rule areas -------------------------------------------------------------------------------

def _area(points, layers='"F.Cu"', **bars):
    flags = " ".join(f"({k} {'not_allowed' if bars.get(k) else 'allowed'})"
                     for k in ("tracks", "vias", "pads", "copperpour", "footprints"))
    return (f'\t(zone (net 0) (net_name "") (layers {layers}) (hatch edge 0.5)'
            f' (connect_pads (clearance 0)) (min_thickness 0.25) (keepout {flags})'
            ' (fill (thermal_gap 0.5) (thermal_bridge_width 0.5)) (polygon (pts '
            + " ".join(f"(xy {x} {y})" for x, y in points) + ")))\n")


BOX = [(12, 5), (17, 5), (17, 15), (12, 15)]
ELL = [(10, 4), (18, 4), (18, 16), (16, 16), (16, 6), (10, 6)]


@graded
def test_a_courtyard_over_an_area_for_pads_does_not_free_the_pads(tmp_path, graded):
    # R1's courtyard reaches 0.1 mm into the area, its pads end 1 um before the edge
    pcb = _project(_board(tmp_path, _part("R1", 10.899, 10, ("X", "A")),
                          extra=_area(BOX, pads=True), size=(30, 20)))
    assert _ok(pcb, "R1", (10.899, 10, 0), graded)
    assert not _ok(pcb, "R1", (10.91, 10, 0), graded)
    assert not _ok(pcb, "R1", (14.5, 10, 0), graded)
    assert _ok(pcb, "R1", (18.2, 10, 0), graded)


@graded
@pytest.mark.parametrize("bars", ["pads", "footprints"])
def test_the_free_corner_of_a_bent_area_is_free_and_the_rest_is_not(tmp_path, bars, graded):
    pcb = _project(_board(tmp_path, _part("R1", 12, 11, ("X", "A")),
                          extra=_area(ELL, **{bars: True}), size=(30, 20)))
    room = 1.2 if bars == "footprints" else 1.1
    assert _ok(pcb, "R1", (16 - room - 0.001, 11, 0), graded)
    assert not _ok(pcb, "R1", (16 - room + 0.02, 11, 0), graded)
    assert not _ok(pcb, "R1", (17, 11, 90), graded)


@graded
def test_an_area_on_both_sides_holds_the_courtyards_of_both(tmp_path, graded):
    """R1 is on the front and draws the larger courtyard on the back."""
    wide = _part("R1", 5, 10, ("X", "A"), body=(1.2, 0.5), extra=(
        '\t\t(fp_rect (start -3 -1) (end 3 1) (stroke (width 0.05) (type solid)) (fill none)'
        ' (layer "B.CrtYd"))\n'))
    for layers, reach in (('"F.Cu" "B.Cu"', 3.0), ('"F.Cu"', 1.2)):
        pcb = _project(_board(tmp_path, wide, extra=_area(BOX, layers, footprints=True),
                              size=(30, 20)))
        assert _ok(pcb, "R1", (12 - reach - 0.001, 10, 0), graded)
        assert not _ok(pcb, "R1", (12 - reach + 0.02, 10, 0), graded)
    # an area on the back alone does not hold a part of the front
    pcb = _project(_board(tmp_path, wide, extra=_area(BOX, '"B.Cu"', footprints=True),
                          size=(30, 20)))
    assert _ok(pcb, "R1", (14, 10, 0), graded)


def test_only_what_lies_in_an_area_at_the_start_is_not_held_by_it(tmp_path):
    # pad 2 is in the area and pad 1 is not: a move may leave it so, but not put pad 1 in too
    pcb = _project(_board(tmp_path, _part("R1", 11.5, 10, ("X", "A")),
                          extra=_area(BOX, pads=True, footprints=True), size=(30, 20)))
    assert _ok(pcb, "R1", (11.4, 10, 0), False) and _ok(pcb, "R1", (12.4, 10, 0), False)
    assert not _ok(pcb, "R1", (12.6, 10, 0), False) and not _ok(pcb, "R1", (11.5, 10, 180), False)
    assert _ok(pcb, "R1", (9, 10, 180), False)


@needs_kicad
@pytest.mark.parametrize(("points", "x", "bars"), [
    (BOX, 10.9, {"pads": True}), (ELL, 12, {"pads": True, "footprints": True})])
def test_a_search_beside_an_area_leaves_the_board_clean(tmp_path, points, x, bars):
    pull = "".join(_part(f"U{i}", *at, ("A",), pads=[(0, 0)])
                   for i, at in enumerate(((15, 2), (15, 18), (22, 11))))
    pcb = _project(_board(tmp_path, _part("R1", x, 11, ("X", "A")), pull,
                          extra=_area(points, **bars), size=(30, 20)))
    assert not _errors(pcb)
    _search(pcb)
    assert not _errors(pcb)


# --- courtyards on both sides -----------------------------------------------------------------

def _both(ref, x, y, nets, body, **kw):
    w, h = body
    back = (f'\t\t(fp_rect (start {-w} {-h}) (end {w} {h}) (stroke (width 0.05) (type solid))'
            ' (fill none) (layer "B.CrtYd"))\n')
    return _part(ref, x, y, nets, body=body, extra=back, **kw)


@graded
def test_a_courtyard_on_both_sides_is_in_the_way_on_both(tmp_path, graded):
    pcb = _project(_board(
        tmp_path, _both("J1", 15, 10, ("A", "G"), (4, 3)), _part("U1", 15, 3, ("A", "G")),
        _part("R1", 5, 10, ("X", "A"), side="B"), size=(30, 20)))
    assert _ok(pcb, "R1", (9.8, 10, 0), graded) and _ok(pcb, "R1", (15, 3, 0), graded)
    assert not _ok(pcb, "R1", (9.9, 10, 0), graded) and not _ok(pcb, "R1", (15, 10, 0), graded)
    # and J1 does not come over R1 either, which stays where it was
    assert _ok(pcb, "J1", (10.2, 10, 0), graded) and not _ok(pcb, "J1", (10.1, 10, 0), graded)


@graded
def test_each_side_has_the_courtyard_drawn_on_it(tmp_path, graded):
    # large on the front, small on the back
    back = _both("J1", 15, 10, ("A", "G"), (4, 3)).replace(
        '(start -4 -3) (end 4 3) (stroke (width 0.05) (type solid)) (fill none) (layer "B.CrtYd")',
        '(start -1 -1) (end 1 1) (stroke (width 0.05) (type solid)) (fill none) (layer "B.CrtYd")')
    pcb = _project(_board(tmp_path, back, _part("R1", 5, 10, ("X", "A"), side="B"),
                          _part("R2", 5, 15, ("X", "A")), size=(30, 20)))
    assert _ok(pcb, "R1", (12.7, 10, 0), graded) and not _ok(pcb, "R1", (12.9, 10, 0), graded)
    assert _ok(pcb, "R2", (9.7, 10, 0), graded) and not _ok(pcb, "R2", (9.9, 10, 0), graded)


def test_a_pin_outside_a_round_courtyard_stays_out_of_the_others(tmp_path):
    # J1's pin is in the box round its courtyard and not in the courtyard, a disc
    pin = ('\t\t(pad "9" thru_hole circle (at 1.6 1.6) (size 0.4 0.4) (drill 0.2)'
           ' (layers "*.Cu"))\n')
    disc = _part("J1", 5, 10, ("A",), pads=[(0, 0)], extra=pin).replace(
        "fp_rect (start -1.2 -0.6) (end 1.2 0.6)", "fp_circle (center 0 0) (end 2 0)")
    pcb = _project(_board(tmp_path, disc, _part("R1", 15, 15, ("X", "A"), body=(2, 2)),
                          size=(30, 20)))
    # 1.9 mm between their boxes' corners is enough for the courtyards, but the pin is in R1's
    assert _ok(pcb, "J1", (11, 11, 0), False)
    assert not _ok(pcb, "J1", (11.5, 11.5, 0), False)


@needs_kicad
def test_a_search_under_a_two_sided_connector_leaves_the_board_clean(tmp_path):
    pcb = _project(_board(
        tmp_path, _both("J1", 15, 10, ("A", "G"), (4, 3)), _part("U1", 15, 16, ("A", "Y")),
        _part("R1", 8.5, 10, ("X", "A"), side="B"), size=(30, 20)))
    assert not _errors(pcb) and _search(pcb) and not _errors(pcb)


# --- a large module ---------------------------------------------------------------------------

def _module(body=(9, 8)):
    return _part("M1", 14, 10, ("G", "A"), body=body, pads=[(-8, 7), (8, 7)])


@graded
def test_a_large_module_with_nothing_in_it_is_a_body(tmp_path, graded):
    """It covers 51 % of the board."""
    pcb = _project(_board(tmp_path, _module(), _part("R1", 25.5, 10, ("A", "X")), size=(28, 20)))
    assert _ok(pcb, "R1", (24.3, 10, 0), graded)
    assert not _ok(pcb, "R1", (24.1, 10, 0), graded) and not _ok(pcb, "R1", (17.5, 10, 0), graded)


def test_a_frame_is_one_only_to_the_parts_that_lie_in_it(tmp_path):
    board = qb.read_repair_board(_project(_board(
        tmp_path, _module(), _part("R1", 25.5, 10, ("A", "X")), _part("R2", 10, 10, ("A", "X")),
        size=(28, 20))))
    rules = ql.Legality(board, board.poses)
    assert rules.frames == {"M1"}
    assert rules.legal("R2", [14, 18, 26], [10, 5, 15], 0.0).all()          # about in it, and out
    assert not rules.legal("R1", [24.1, 17.5], [10, 10], 0.0).any()
    # nor may the frame itself be put over R1
    assert rules.legal("M1", [14, 13.9], [10, 10], 0.0).all()
    assert not rules.legal("M1", [16.0], [10], 0.0).any()


def test_a_frames_pins_stay_out_of_the_courtyards_in_it(tmp_path):
    pin = ('\t\t(pad "9" thru_hole circle (at 0 0) (size 0.6 0.6) (drill 0.3) (layers "*.Cu")'
           ' (net "A"))\n')
    frame = _part("M1", 14, 10, ("G", "A"), body=(9, 8), pads=[(-8, 7), (8, 7)], extra=pin)
    board = qb.read_repair_board(_project(_board(
        tmp_path, frame, _part("R2", 10, 10, ("A", "A"), body=(1.2, 1.0)), size=(28, 20))))
    rules = ql.Legality(board, board.poses)
    assert rules.legal("R2", [12.4], [10], 0.0)[0] and not rules.legal("R2", [14], [10.7], 0.0)[0]


# --- solder mask ------------------------------------------------------------------------------

def _masked(tmp_path, margin, web, *parts, extra="", clearance=RULE):
    pcb = _board(tmp_path, *parts, size=(30, 20), extra=(
        f"\t(setup (pad_to_mask_clearance {margin}) (solder_mask_min_width {web}))\n") + extra)
    text = pcb.read_text()
    pcb.write_text(text.replace('\t\t(25 "Edge.Cuts" user)',
                                '\t\t(1 "F.Mask" user)\n\t\t(3 "B.Mask" user)\n'
                                '\t\t(25 "Edge.Cuts" user)'))
    return _project(pcb, clearance)


#: ``(margin, web, R1's pads, U1's pad) -> how far apart KiCad wants them``, at a clearance of
#: 0.15 mm. "own": a margin of the pad's own; "bare": covered by the mask; "fp": the footprint's
MASK = {(0.1, 0.0, "", ""): 0.2, (0.1, 0.1, "", ""): 0.3, (0.05, 0.1, "", ""): 0.2,
        (0.05, 0.0, "", ""): 0.15, (0.0, 0.25, "", ""): 0.25, (0.1, 0.1, "", "bare"): 0.2,
        (0.1, 0.0, "own 0.3", ""): 0.4, (0.2, 0.0, "own 0", ""): 0.2, (0.2, 0.0, "fp 0", ""): 0.2,
        (0.2, 0.1, "own -0.05", ""): 0.25, (0.1, 0.1, "bare", "bare"): 0.15}


def _covered(text, how):
    kind, _, value = how.partition(" ")
    if kind == "bare":
        return text.replace('"F.Paste" "F.Mask"', "")
    if kind == "own":
        return text.replace(' (net "', f' (solder_mask_margin {value}) (net "')
    first = '\t\t(property "Ref'
    new = f"\t\t(solder_mask_margin {value})\n{first}"
    return text.replace(first, new) if kind == "fp" else text


@graded
@pytest.mark.parametrize("case", MASK, ids=str)
def test_two_openings_in_the_mask_keep_what_the_mask_needs(tmp_path, case, graded):
    margin, web, mine, theirs = case
    tiny = {"body": (0.3, 0.2)}
    pcb = _masked(tmp_path, margin, web, _covered(_part("R1", 5, 10, ("X", "A"), **tiny), mine),
                  _covered(_part("U1", 15, 10, ("B", "C"), **tiny), theirs))
    edge = 15 - 2 * 1.1 - MASK[case]
    assert _ok(pcb, "R1", (edge - 0.002, 10, 0), graded)
    assert not _ok(pcb, "R1", (edge + 0.01, 10, 0), graded)


@graded
def test_an_opening_keeps_off_a_foreign_track_and_not_off_its_own_net(tmp_path, graded):
    def track(net, x):
        return (f'\t(segment (start {x} 5) (end {x} 15) (width 0.2) (layer "F.Cu")'
                f' (net "{net}"))\n'
                + _part(f"TP{net}", x, 5, (net,), pads=[(0, 0)], body=(0.4, 0.4)))
    pcb = _masked(tmp_path, 0.25, 0.1, _part("R1", 5, 10, ("X", "A"), body=(0.3, 0.2)),
                  extra=track("Z", 15) + track("A", 20))
    edge = 15 - 0.1 - 1.1 - 0.25
    assert _ok(pcb, "R1", (edge - 0.002, 10, 0), graded)
    assert not _ok(pcb, "R1", (edge + 0.01, 10, 0), graded)
    assert _ok(pcb, "R1", (19, 10, 0), graded)


@graded
def test_a_drawing_counts_as_open_itself(tmp_path, graded):
    """KiCad adds the board's margin to a drawing and not to a track."""
    pcb = _masked(tmp_path, 0.1, 0.0, _part("R1", 5, 10, ("X", "A"), body=(0.3, 0.2)),
                  extra=_drawing("rect", 0.2))
    edge = 14 - 0.1 - 1.1 - 0.2
    assert _ok(pcb, "R1", (edge - 0.002, 10, 0), graded)
    assert not _ok(pcb, "R1", (edge + 0.01, 10, 0), graded)


def test_openings_on_two_sides_do_not_meet(tmp_path):
    pcb = _masked(tmp_path, 0.3, 0.1, _part("R1", 5, 10, ("X", "A")),
                  _part("U1", 15, 10, ("B", "C"), side="B"))
    assert _ok(pcb, "R1", (15, 10, 0), False)


@needs_kicad
def test_a_search_with_wide_mask_openings_leaves_the_board_clean(tmp_path):
    for n in range(8):
        tiny = {"body": (0.4, 0.25)}
        pcb = _masked(tmp_path, 0.1, 0.1, _part("R1", 8 + 0.03 * n, 10, ("X", "A"), **tiny),
                      _part("U1", 14, 10, ("B", "C"), **tiny),
                      _part("U2", 20, 10, ("A", "C"), **tiny))
        assert not _errors(pcb)
        assert _search(pcb, cap=8.0) and not _errors(pcb), n


# --- the edge ---------------------------------------------------------------------------------

@graded
def test_a_courtyard_over_the_edge_does_not_pay_for_a_pad_near_it(tmp_path, graded):
    # R1's courtyard hangs 0.5 mm over the edge at the start, its pads are 2.7 mm from it
    pcb = _project(_board(tmp_path, _part("R1", 10, 3, ("X", "A"), body=(0.9, 3.5))))
    assert _ok(pcb, "R1", (10, 3.2, 0), graded)
    # turned, the courtyard is on the board and a pad 0.05 mm from its edge
    assert not _ok(pcb, "R1", (10, 1.15, 90), graded)
    assert _ok(pcb, "R1", (10, 1.25, 90), graded)


# --- one kind for another, and one part for another -------------------------------------------

def test_less_of_one_rules_violations_does_not_pay_for_anothers():
    """Two pads against one part, by two rules: at the start pad 1 breaks the second."""
    def rules(first, second):
        return {"copper": qc._Kind(np.array([[[s] for s in first]]), np.ones((1, 2, 1)), 0.0),
                "mask": qc._Kind(np.array([[[s] for s in second]]), np.ones((1, 2, 1)), 0.0)}

    def fine(now) -> bool:
        one = np.zeros(1, int)
        return bool(qc._no_worse(now, one, lambda: rules([0, 0], [0.2, 0]), one, one)[0])
    assert fine(rules([0, 0], [0.2, 0])) and fine(rules([0, 0], [0, 0.1]))
    assert not fine(rules([0, 0.1], [0, 0])) and not fine(rules([0, 0], [0.2, 0.1]))


def test_parts_of_one_name_and_other_pads_do_not_change_places(tmp_path):
    pcb = _project(_board(
        tmp_path, _part("R1", 5, 10, ("A", "B")), _part("R2", 15, 10, ("C", "D")),
        _part("R3", 10, 5, ("E", "F"), pads=[(-0.8, 0.0), (0.8, 0.1)])))
    board = qb.read_repair_board(pcb)
    rules = ql.Legality(board, board.poses)
    assert rules.can_swap("R1", "R2") and not rules.can_swap("R1", "R3")
