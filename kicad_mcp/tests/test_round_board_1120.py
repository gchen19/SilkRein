"""#1120 — a board drawn as one circle is round, and a part KiCad's library brought is held
against the outline itself, not only its box."""

from __future__ import annotations

import math

import pytest
from silkrein.layout.authoring.pcb.floorplan import Brief, problem_from_board
from silkrein.layout.authoring.pcb.floorplan.cost import State
from silkrein.layout.authoring.pcb.placement_board import read_placed_board
from silkrein.layout.authoring.pcb.placement_check import check_placement

MIDDLE, R = (20.0, 15.0), 15.0


def drawn(tag, body):
    return f'({tag} {body} (stroke (width 0.05) (type solid)) (layer "Edge.Cuts"))'


def poly(*points):
    return drawn("gr_poly", f"(pts {' '.join(f'(xy {x} {y})' for x, y in points)})")


CIRCLE = drawn("gr_circle", "(center 20 15) (end 35 15)")
ARCS = drawn("gr_arc", "(start 5 15) (mid 20 0) (end 35 15)") + drawn(
    "gr_arc", "(start 35 15) (mid 20 30) (end 5 15)"
)
ELL = poly((0, 0), (40, 0), (40, 15), (20, 15), (20, 30), (0, 30))
BOX = poly((0, 0), (40, 0), (40, 30), (0, 30))
RECT = drawn("gr_rect", "(start 0 0) (end 40 30)")


def pad(num, x, shape="rect", size="1 1"):
    return (
        f'(pad "{num}" smd {shape} (at {x} 0) (size {size}) (layers "F.Cu" "F.Mask")'
        f' (net {num} "N{num}"))'
    )


TWO = pad(1, -1) + pad(2, 1)


def yard(kind, body):
    return f'({kind} {body} (stroke (width 0.05) (type solid)) (fill no) (layer "F.CrtYd"))'


def board(tmp_path, edges, at, body=TWO):
    """``edges`` and one part that no catalog of ours knows."""
    path = tmp_path / "b.kicad_pcb"
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (layers (0 "F.Cu" signal) (2 "B.Cu" signal)'
        ' (25 "Edge.Cuts" user) (31 "F.CrtYd" user)) (net 0 "") (net 1 "N1") (net 2 "N2")'
        f'{edges} (footprint "x:C1" (layer "F.Cu") (at {at[0]} {at[1]})'
        f' (property "Reference" "C1" (at 0 0) (layer "F.SilkS")) {body}))'
    )
    (tmp_path / "b.kicad_pro").write_text("{}")
    return path


def arc(start, mid, end):
    a, m, e = (f"{x} {y}" for x, y in (start, mid, end))
    return f"(arc (start {a}) (mid {m}) (end {e}))"


#: one polygon with arcs for sides: all of it, and with the quarter at the top right left out
DISC = drawn(
    "gr_poly", f"(pts {arc((5, 15), (20, 0), (35, 15))} {arc((35, 15), (20, 30), (5, 15))})"
)
THREE_QUARTERS = drawn(
    "gr_poly", f"(pts {arc((35, 15), (9.3934, 25.6066), (20, 0))} (xy 20 0) (xy 20 15))"
)


def finding(path):
    got = check_placement(path, run_drc=False)
    rows = got["outside_outline"]
    assert got["errors"] == sum(r["finding"] != "courtyard_over_edge" for r in rows)
    return rows[0]["finding"] if rows else None


def test_one_circle_is_the_outline_two_arcs_are(tmp_path):
    one, two, disc = (read_placed_board(board(tmp_path, e, MIDDLE)) for e in (CIRCLE, ARCS, DISC))
    assert one.outline == pytest.approx(two.outline) == disc.outline and one.cutouts == []
    for got in (one, two, disc):
        assert len(got.outline_polygon) > 40
        off = [abs(math.dist(p, MIDDLE) - R) for p in got.outline_polygon]
        assert max(off) < 1e-6


@pytest.mark.parametrize("edges", [CIRCLE, ARCS, DISC])
@pytest.mark.parametrize(
    ("at", "says"),
    [
        (MIDDLE, None),
        ((8, 3), "pad_off_board"),
        ((9.5, 5), "pad_off_board"),
        ((10, 5), "pad_over_edge"),  # the left pad's middle is on the board, a corner is not
    ],
)
def test_a_part_in_the_empty_corner_of_a_round_board_is_off_it(tmp_path, edges, at, says):
    path = board(tmp_path, edges, at)
    assert finding(path) == says
    off = State(problem_from_board(str(path)), Brief()).off_board()
    assert off == ([] if says is None else ["C1"])


@pytest.mark.parametrize(
    ("at", "says"), [((10, 20), None), ((30, 25), "pad_off_board"), ((19.6, 25), "pad_off_board")]
)
def test_a_library_part_in_the_notch_of_a_board_is_off_it(tmp_path, at, says):
    assert finding(board(tmp_path, ELL, at)) == says


@pytest.mark.parametrize(
    ("at", "says"), [((9, 20), None), ((17, 26), None), ((26, 9), "pad_off_board")]
)
def test_the_arcs_of_a_polygon_are_its_sides(tmp_path, at, says):
    """Its corners alone are a triangle, with most of the board outside it."""
    path = board(tmp_path, THREE_QUARTERS, at)
    assert finding(path) == says
    assert finding(board(tmp_path, THREE_QUARTERS, at, pad(1, 0, "circle"))) == says


@pytest.mark.parametrize("edges", [RECT, BOX])
def test_a_rectangle_is_judged_as_before(tmp_path, edges):
    for x, says in (
        (20, None),
        (1.75, None),  # the box round its pads and 0.25 mm along the edge
        (1.6, "courtyard_over_edge"),
        (1.2, "pad_over_edge"),
        (0.6, "pad_off_board"),
    ):
        assert finding(board(tmp_path, edges, (x, 15))) == says, x


@pytest.mark.parametrize("pad_turn", [0, 45])
@pytest.mark.parametrize("turn", [0, 30, 45, 80])
def test_a_round_pad_is_held_as_the_disc_it_is(tmp_path, turn, pad_turn):
    """The box round it would be across the edge long before the pad is."""
    body = pad(1, 0, "circle", "6 6").replace("(at 0 0)", f"(at 0 0 {pad_turn})")
    body += yard("fp_circle", "(center 0 0) (end 3 0)")
    way = (math.cos(math.radians(turn)), math.sin(math.radians(turn)))
    for spare, says in (
        (0.4, None),
        (0.2, "courtyard_over_edge"),  # nearer than the 0.25 mm a courtyard keeps
        (-0.05, "pad_over_edge"),
        (-3.1, "pad_off_board"),
    ):
        out = R - 3 - spare
        at = (round(MIDDLE[0] + out * way[0], 4), round(MIDDLE[1] + out * way[1], 4))
        assert finding(board(tmp_path, CIRCLE, at, body)) == says, spare


@pytest.mark.parametrize("shape", ["rect", "roundrect", "oval"])
def test_a_turned_pad_is_held_as_it_lies(tmp_path, shape):
    """A 6 x 1 mm pad along the slanted side of a board, and turned towards it."""
    slant = poly((0, 0), (30, 0), (0, 30))
    body = pad(1, 0, shape, "6 1")
    for spare, turn, says in ((0.1, 45, None), (-0.1, 45, "pad_over_edge"), (0.1, -45, "over")):
        out = (0.5 + spare) / math.sqrt(2)
        at = (round(15 - out, 4), round(15 - out, 4))
        got = finding(board(tmp_path, slant, at, body.replace("(at 0 0)", f"(at 0 0 {turn})")))
        # with no courtyard drawn, the box round the pad is one, and that is over the edge
        want = {None: "courtyard_over_edge", "over": "pad_over_edge"}.get(says, says)
        assert got == want, (spare, turn)
