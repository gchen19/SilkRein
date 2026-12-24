"""#633: the board placer keeps parts off mounting holes and inside a polygon.

Both were ignored: a part landed on a 3.2 mm hole, 8 of 12 landed in the notch
of an L-shaped board, and each placement scored as perfect. Where a part lies
is measured here on sample points of its envelope, not by the code under test.
"""
from __future__ import annotations

import math
import warnings
from pathlib import Path

import pytest
from silkrein.core.authoring.board_spec_model import MountingHole
from silkrein.core.constraints import Constraint, Constraints
from silkrein.layout.authoring.pcb import footprint_geom as geom
from silkrein.layout.authoring.pcb.board_placer import place_board
from silkrein.layout.authoring.pcb.board_score import score_board
from silkrein.layout.authoring.pcb.board_walls import hole_outline, off_board
from silkrein.layout.authoring.pcb.keepout_field import KeepoutField, depth_in
from silkrein.layout.authoring.pcb.placer_keepouts import (
    keepout_field,
    placed_intrusions,
    placement_keepout_verdict,
    resolve_intrusions,
    unresolved_warning,
)

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec

L_BOARD = [[0, 0], [24, 0], [24, 20], [12, 20], [12, 10], [0, 10]]
OUTLINES = {
    "L": L_BOARD,
    "L-reversed": L_BOARD[::-1],
    "L-other-corner": [[12, 0], [24, 0], [24, 20], [0, 20], [0, 10], [12, 10]],
    "U": [[0, 0], [30, 0], [30, 20], [20, 20], [20, 8], [10, 8], [10, 20], [0, 20]],
    "chamfered": [[4, 0], [26, 0], [26, 20], [0, 20], [0, 4]],
    "circle": [[15 + 15 * math.cos(math.tau * i / 48), 15 + 15 * math.sin(math.tau * i / 48)]
               for i in range(48)],
}


def _spec(n: int, board: dict | None, **parts) -> dict:
    """``n`` loose 0805 resistors on two nets; ``parts`` overrides by ref."""
    refs = [f"R{i}" for i in range(1, n + 1)]
    return {"parts": [{"ref": r, "value": "10k", "symbol": "Device:R",
                       "footprint": "Resistor_SMD:R_0805_2012Metric", **parts.get(r, {})}
                      for r in refs],
            "nets": [{"name": "A", "nodes": [[r, "1"] for r in refs]},
                     {"name": "B", "nodes": [[r, "2"] for r in refs]}] if refs else [],
            **({"board": board} if board else {})}


def _place(spec, **kw):
    circuit = parse_spec(spec)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        placed = place_board(circuit, **kw)
    return circuit, placed, _boxes(circuit, placed)


def _boxes(circuit, placed) -> dict:
    return {p.ref: geom.courtyard_rect_world(
        p, at=placed.positions[p.ref], rot_deg=placed.rotations.get(p.ref, 0.0))
        for p in circuit.parts}


def _assert_apart(boxes: dict) -> None:
    refs = sorted(boxes)
    assert [(a, b) for i, a in enumerate(refs) for b in refs[i + 1:]
            if min(boxes[a][2], boxes[b][2]) - max(boxes[a][0], boxes[b][0]) > 1e-6
            and min(boxes[a][3], boxes[b][3]) - max(boxes[a][1], boxes[b][1]) > 1e-6] == []


def _inside(x: float, y: float, poly) -> bool:
    """Even-odd rule."""
    odd = False
    for (ax, ay), (bx, by) in zip(poly, [*poly[1:], poly[0]], strict=True):
        if (ay > y) != (by > y) and x < ax + (bx - ax) * (y - ay) / (by - ay):
            odd = not odd
    return odd


def _samples(rect, step: float = 0.1):
    """Points of ``rect``, its border drawn in by a hair."""
    x0, y0, x1, y1 = rect[0] + 1e-6, rect[1] + 1e-6, rect[2] - 1e-6, rect[3] - 1e-6
    nx, ny = math.ceil((x1 - x0) / step), math.ceil((y1 - y0) / step)
    return [(x0 + (x1 - x0) * i / nx, y0 + (y1 - y0) * j / ny)
            for i in range(nx + 1) for j in range(ny + 1)]


def _area(poly) -> float:
    return abs(sum(ax * by - bx * ay for (ax, ay), (bx, by)
                   in zip(poly, [*poly[1:], poly[0]], strict=True))) / 2.0


def _gap(rect, at) -> float:
    return math.hypot(max(rect[0] - at[0], 0.0, at[0] - rect[2]),
                      max(rect[1] - at[1], 0.0, at[1] - rect[3]))


# --- the geometry -------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(OUTLINES))
def test_off_board_is_the_box_less_the_polygon(name):
    poly, pieces = OUTLINES[name], off_board(OUTLINES[name])
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    rect = (min(xs), min(ys), max(xs), max(ys))
    for x, y in _samples(rect, 0.37):                  # each point is in the board or in
        hits = sum(_inside(x, y, p) for p in pieces)      # exactly one piece
        assert hits == (0 if _inside(x, y, poly) else 1), (x, y)
    assert sum(_area(p) for p in pieces) == pytest.approx(
        (rect[2] - rect[0]) * (rect[3] - rect[1]) - _area(poly), abs=1e-6)


def test_a_notch_is_one_piece_and_a_plain_rectangle_is_none():
    assert off_board(L_BOARD) == [[(0, 10), (12, 10), (12, 20), (0, 20)]]
    assert off_board([[0, 0], [10, 0], [10, 5], [0, 5]]) == []
    # a size box larger than the polygon: the rest of the box is not board either
    assert sum(_area(p) for p in off_board(
        [[0, 0], [10, 0], [10, 5], [0, 5]], (0, 0, 12, 8))) == pytest.approx(46.0)


def test_a_hole_is_its_drill_or_its_plated_pad():
    npth = MountingHole((5.0, 5.0), 3.2, pad_diameter_mm=6.0)          # not plated: no pad
    plated = MountingHole((5.0, 5.0), 3.2, plated=True, pad_diameter_mm=6.0)
    for hole, r in ((npth, 1.6 - 1e-6), (plated, 3.0 - 1e-6)):
        got = hole_outline(hole)
        assert all(_inside(5 + r * math.cos(a / 50), 5 + r * math.sin(a / 50), got)
                   for a in range(315))
        assert _area(got) < 1.03 * math.pi * r * r


# --- the placer ---------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(OUTLINES))
@pytest.mark.parametrize("refine", [False, True])
def test_every_loose_part_lands_inside_the_polygon(name, refine):
    _, placed, boxes = _place(_spec(12, {"outline_polygon": OUTLINES[name]}), refine=refine)
    assert [r for r, b in boxes.items()
            if not all(_inside(x, y, OUTLINES[name]) for x, y in _samples(b))] == []
    _assert_apart(boxes)
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)


@pytest.mark.parametrize("holes", [[(6, 3)], [(4, 4), (26, 4), (4, 20), (26, 20)],
                                   [(8, 10), (14, 10)]])
@pytest.mark.parametrize("fitted", [False, True])
def test_no_loose_part_lands_on_a_mounting_hole(holes, fitted):
    board = {"mounting_holes": [{"at_mm": list(h), "diameter_mm": 3.2} for h in holes]}
    if not fitted:
        board["size_mm"] = [30, 24]
    _, placed, boxes = _place(_spec(20, board))
    assert [(r, h) for r, b in boxes.items() for h in holes
            if _gap(b, h) < 1.6 - 1e-6] == []
    _assert_apart(boxes)
    assert placed.score.lex_tuple()[:3] == (0, 0, 0)


def test_a_part_on_the_back_is_kept_off_too():
    board = {"size_mm": [24, 20], "mounting_holes": [{"at_mm": [6, 3], "diameter_mm": 3.2}]}
    _, _, boxes = _place(_spec(12, board, **{f"R{i}": {"layer": "B.Cu"} for i in range(1, 13)}))
    assert min(_gap(b, (6, 3)) for b in boxes.values()) >= 1.6 - 1e-6


def test_a_board_with_neither_places_as_before():
    """No obstacle, no field: the stages that read it are skipped. A polygon that
    fills its box, and a hole away from every part, change no coordinate."""
    plain = parse_spec(_spec(12, {"size_mm": [24, 20]}))
    assert keepout_field(plain.parts, plain.board) is None
    want = place_board(plain).positions
    for board in ({"outline_polygon": [[0, 0], [24, 0], [24, 20], [0, 20]]},
                  {"size_mm": [24, 20],
                   "mounting_holes": [{"at_mm": [20, 10], "diameter_mm": 3.2}]}):
        assert _place(_spec(12, board))[1].positions == want


# --- what cannot be cleared is said -------------------------------------------

def _field_score(spec, positions):
    c = parse_spec(spec)
    return c, score_board(c.parts, positions, {}, (0.0, 0.0, 24.0, 20.0),
                          keepouts=KeepoutField(c.parts, c.board))


def test_the_score_counts_a_part_on_a_hole_and_one_past_the_polygon():
    at = {"R1": (6.0, 3.0)}
    _, on_hole = _field_score(_spec(1, {"size_mm": [24, 20], "mounting_holes": [
        {"at_mm": [6, 3], "diameter_mm": 3.2}]}), at)
    assert on_hole.lex_tuple() == (0, 1, 0, 0)
    assert "R1 on mounting hole MH1" in on_hole.footprints_in_keepout[0].detail
    _, in_notch = _field_score(_spec(1, {"outline_polygon": L_BOARD}), {"R1": (6.0, 15.0)})
    assert in_notch.lex_tuple() == (0, 0, 1, 0)
    assert in_notch.off_board_parts[0].refs == ["R1"]


def test_a_part_off_the_box_is_listed_once():
    _, s = _field_score(_spec(1, {"outline_polygon": L_BOARD}), {"R1": (0.0, 15.0)})
    assert [v.refs for v in s.off_board_parts] == [["R1"]]


def test_a_pinned_part_is_not_moved_and_the_warning_names_the_hole():
    c = parse_spec(_spec(1, {"size_mm": [24, 20], "mounting_holes": [
        {"at_mm": [6, 3], "diameter_mm": 3.2, "ref": "H7"}]}))
    pos = {"R1": (6.0, 3.0)}
    done = resolve_intrusions(KeepoutField(c.parts, c.board), {"R1": c.parts[0]}, pos, {},
                              pinned=frozenset({"R1"}), step=0.5)
    assert pos == {"R1": (6.0, 3.0)} and done["moved"] == {}
    note = unresolved_warning(done["unresolved"])
    assert "R1 on mounting hole H7" in note and "items_not_allowed" not in note


def test_the_guard_leaves_the_edge_room_when_there_is_some():
    c = parse_spec(_spec(1, {"size_mm": [24, 20], "mounting_holes": [
        {"at_mm": [12, 10], "diameter_mm": 3.2}]}))
    field, pos = KeepoutField(c.parts, c.board), {"R1": (12.0, 10.0)}
    resolve_intrusions(field, {"R1": c.parts[0]}, pos, {}, pinned=frozenset(), step=0.1,
                       outline=(0, 0, 24, 20), roomy=field.with_margin(0.5))
    rect = geom.courtyard_rect_world(c.parts[0], at=pos["R1"], rot_deg=0.0)
    assert depth_in(rect, field.with_margin(0.49).fixed[0]) == 0.0
    assert _gap(rect, (12, 10)) < 1.6 + 0.8


# --- through the emitter ------------------------------------------------------

def _build(spec, tmp_path, **kw):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_pcb(spec, tmp_path / "b.kicad_pcb", **kw)


def test_the_built_board_is_legal_and_a_hole_does_not_stop_the_page_centring(tmp_path):
    board = {"mounting_holes": [{"at_mm": [6, 3], "diameter_mm": 3.2}]}
    res = _build(_spec(12, board), tmp_path)
    assert res["placement"]["legal"] is True
    box = res["outline_bbox_mm"]
    assert (box["min_x"] + box["max_x"]) / 2 == pytest.approx(148.5, abs=2.0)      # A4
    assert (box["min_y"] + box["max_y"]) / 2 == pytest.approx(105.0, abs=2.0)


def test_a_locked_part_on_a_hole_makes_the_build_not_legal(tmp_path):
    board = {"size_mm": [24, 20], "mounting_holes": [{"at_mm": [6, 3], "diameter_mm": 3.2}]}
    res = _build(_spec(4, board, R1={"pcb_at_mm": [6.0, 3.0]}), tmp_path)
    (row,) = res["placement"]["footprints_in_keepout"]
    assert (row["ref"], row["keepout"], row["kind"]) == ("R1", "MH1", "mounting_hole")
    assert res["placement"]["legal"] is False
    assert any("mounting hole" in w and "R1" in w for w in res["warnings"])


def test_a_locked_part_past_the_polygon_is_the_outline_checks_finding(tmp_path):
    res = _build(_spec(4, {"outline_polygon": L_BOARD}, R1={"pcb_at_mm": [6.0, 15.0]}),
                 tmp_path)
    assert res["placement"]["legal"] is False
    assert res["placement"]["locked_off_board"]["pads_off_board"] == 1
    assert "footprints_in_keepout" not in res["placement"]           # said once


# --- what the first version got wrong ------------------------------------------

def _board(n, board, connectors=0):
    """``n`` 0805s, a SOIC-8 and ``connectors`` 1x04 headers with that role."""
    spec = _spec(n, board)
    spec["parts"].append({"ref": "U1", "value": "IC", "symbol": "Connector_Generic:Conn_01x08",
                          "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"})
    spec["parts"] += [
        {"ref": f"J{i}", "value": "H", "symbol": "Connector_Generic:Conn_01x04",
         "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
         "role": "connector"} for i in range(1, connectors + 1)]
    return spec


def _corner_holes(w, h, inset):
    return {"size_mm": [w, h], "mounting_holes": [
        {"at_mm": [x, y], "diameter_mm": 3.2} for x in (inset, w - inset)
        for y in (inset, h - inset)]}


def test_a_connector_moves_along_its_edge_off_a_corner_hole():
    """The placer puts a connector on the edge itself, so it may move it."""
    board = _corner_holes(40, 32, 4)
    _c, placed, boxes = _place(_board(10, board, connectors=1))
    x0, y0, x1, y1 = boxes["J1"]
    for hole in board["mounting_holes"]:
        hx, hy = hole["at_mm"]
        assert math.hypot(max(x0 - hx, 0, hx - x1), max(y0 - hy, 0, hy - y1)) >= 1.6
    assert x0 < 1.0                                         # still at the left edge
    assert placed.score.lex_tuple() == (0, 0, 0, 0)


@pytest.mark.parametrize("flip", [False, True])
def test_connectors_leave_the_notch(flip):
    outline = [[0, 0], [40, 0], [40, 34], [18, 34], [18, 16], [0, 16]]
    if flip:
        outline = [[x, 34 - y] for x, y in outline]
    _c, placed, boxes = _place(_board(10, {"outline_polygon": outline}, connectors=2))
    assert placed.score.off_board_parts == []
    low, high = (18, 34) if flip else (0, 16)
    for ref in ("J1", "J2"):
        x0, y0, _x1, y1 = boxes[ref]
        assert x0 >= 18 or (y0 >= low and y1 <= high)


@pytest.mark.parametrize("size, notch", [(100, 70), (200, 150)])
def test_parts_get_out_of_a_notch_wider_than_the_near_search(size, notch):
    """The packer starts in the top left corner, which is not there."""
    outline = [[notch, 0], [size, 0], [size, size], [0, size], [0, notch], [notch, notch]]
    _c, placed, boxes = _place(_board(8, {"outline_polygon": outline}))
    assert all(x0 >= notch or y0 >= notch for x0, y0, _x1, _y1 in boxes.values())
    assert placed.score.lex_tuple() == (0, 0, 0, 0)


@pytest.mark.parametrize("size, inset, n", [(44, 5, 100), (36, 6, 70)])
def test_parts_pushed_off_a_hole_do_not_end_up_on_each_other(size, inset, n):
    """At 35 to 40 % full the legalizer ran out of sweeps with parts stacked."""
    _c, placed, _boxes = _place(_board(n, _corner_holes(size, size, inset)))
    assert placed.score.lex_tuple() == (0, 0, 0, 0)


def _box_gap(a, b):
    return math.hypot(max(a[0] - b[2], b[0] - a[2], 0), max(a[1] - b[3], b[1] - a[3], 0))


@pytest.mark.parametrize("w, h, inset, n", [(50, 40, 4, 2), (100, 80, 4, 4), (100, 80, 5, 5)])
def test_connectors_side_by_side_make_room_for_a_hole_together(w, h, inset, n):
    """One moved by itself had no way past its neighbour and went inboard."""
    board = _corner_holes(w, h, inset)
    _c, placed, boxes = _place(_board(10, board, connectors=n))
    for i in range(1, n + 1):
        x0, y0, x1, y1 = boxes[f"J{i}"]
        assert min(x0, y0, w - x1, h - y1) < 1.0             # on an edge
        for hole in board["mounting_holes"]:
            assert _box_gap((*hole["at_mm"], *hole["at_mm"]), boxes[f"J{i}"]) >= 1.6
    assert placed.score.lex_tuple() == (0, 0, 0, 0)


def test_a_connector_without_room_on_its_edge_is_named():
    board = _corner_holes(24, 24, 6)
    with pytest.warns(UserWarning, match=r"connector edge: no edge has room .* for J1"):
        place_board(parse_spec(_board(0, board, connectors=1)))


@pytest.mark.parametrize("n, board", [
    # a hole in the middle of the left edge leaves two runs, each too short
    (1, {"size_mm": [50, 24], "mounting_holes": [{"at_mm": [3, 12], "diameter_mm": 3.2}]}),
    # two of them between the holes of the left edge; there is room at the top
    (2, _corner_holes(60, 40, 5)),
])
def test_a_connector_without_room_on_its_edge_goes_to_another(n, board, recwarn):
    _c, placed, boxes = _place(_board(4, board, connectors=n))
    assert placed.score.lex_tuple() == (0, 0, 0, 0)
    w, h = board["size_mm"]
    for ref in (f"J{i}" for i in range(1, n + 1)):
        x0, y0, x1, y1 = boxes[ref]
        assert min(x0, y0, w - x1, h - y1) < 1.5
    assert not [x for x in recwarn if "connector edge" in str(x.message)]


@pytest.mark.parametrize("n, outline", [
    (5, [[30 + 30 * math.cos(math.tau * i / 48), 30 + 30 * math.sin(math.tau * i / 48)]
         for i in range(48)]),
    (5, [[0, 0], [40, 0], [40, 20], [30, 20], [30, 40], [10, 40], [10, 20], [0, 20]]),
])
def test_connectors_stay_on_a_board_with_no_straight_room_for_them(n, outline):
    """They went into one column longer than the board, and off its end."""
    _c, placed, _boxes = _place(_board(6, {"outline_polygon": outline}, connectors=n))
    assert placed.score.off_board_parts == [] and placed.score.courtyard_overlaps == []


def test_connectors_packed_between_holes_stay_apart_on_the_grid():
    """Packed off the grid they touched, and the final snap laid one on the other."""
    spec = _board(4, _corner_holes(40, 40, 6), connectors=2)
    next(p for p in spec["parts"] if p["ref"] == "J2")["footprint"] = (
        "Connector_JST:JST_PH_S2B-PH-K_1x02_P2.00mm_Horizontal")
    for net in spec["nets"]:
        net["nodes"] = [x for x in net["nodes"] if x[0] != "J2" or x[1] in ("1", "2")]
    _c, placed, _boxes = _place(spec)
    assert placed.score.lex_tuple() == (0, 0, 0, 0)


def test_a_softly_anchored_part_is_not_pushed_off_the_board():
    """It has no keep-in box of its own; connectors moved out of the notch squeezed
    this one past the left edge."""
    outline = [[0, 0], [50, 0], [50, 20], [37.5, 20], [37.5, 40], [12.5, 40], [12.5, 20], [0, 20]]
    soft = Constraints(version=1, path=Path("."), fixed={
        "U1": Constraint(ref="U1", x_mm=4.7, y_mm=11.9, lock=False)})
    circuit = parse_spec(_board(10, {"outline_polygon": outline}, connectors=2))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        placed = place_board(circuit, constraints=soft)
    assert placed.score.off_board_parts == [] and placed.score.courtyard_overlaps == []
    assert placed.positions["U1"][0] > 3.0


def test_a_notch_does_not_part_a_decoupler_from_its_ic():
    outline = [[20, 0], [50, 0], [50, 40], [0, 40], [0, 16], [20, 16]]
    spec = _board(40, {"outline_polygon": outline})
    spec["parts"] += [{"ref": f"C{i}", "value": "100n", "symbol": "Device:C",
                       "footprint": "Capacitor_SMD:C_0603_1608Metric",
                       "decouples": "U1.8"} for i in (1, 2)]
    _c, placed, boxes = _place(spec)
    assert placed.score.lex_tuple() == (0, 0, 0, 0)
    assert max(_box_gap(boxes[c], boxes["U1"]) for c in ("C1", "C2")) < 5.0


@pytest.mark.parametrize("footprint, clear, on", [
    ("Capacitor_THT:CP_Radial_D18.0mm_P7.50mm", [10.3, 12.5], [12.0, 14.0]),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", [10.9, 16.3], [11.2, 17.6]),
])
def test_a_hole_in_the_empty_corner_of_a_courtyards_box_is_no_finding(footprint, clear, on):
    """KiCad compares the drawn courtyard, and reports nothing there."""
    for hole, rows in ((clear, 0), (on, 1)):
        circuit = parse_spec({"parts": [
            {"ref": "C1", "value": "x", "footprint": footprint, "pcb_at_mm": [14, 20],
             "symbol": "Connector_Generic:Conn_01x08"}], "nets": [],
            "board": {"size_mm": [40, 40],
                      "mounting_holes": [{"at_mm": hole, "diameter_mm": 2.2}]}}, strict=False)
        assert len(placed_intrusions(circuit)) == rows
        score = score_board(circuit.parts, {"C1": (14.0, 20.0)}, {}, (0, 0, 40, 40),
                            keepouts=keepout_field(circuit.parts, circuit.board))
        assert len(score.footprints_in_keepout) == rows
        report = {"legal": True}
        assert len(placement_keepout_verdict(report, circuit)) == rows
        assert report["legal"] is (rows == 0)
