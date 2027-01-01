"""#162 — what a part takes of each side of a board, how a saved board is read, and the small
parts lined up at the end."""

from __future__ import annotations

import json
import math
import random
import re
import shutil
import subprocess
from itertools import pairwise

import numpy as np
import pytest
from silkrein.core import sexpr
from silkrein.core.copper_raster import bezier_points
from silkrein.fab.authoring.panelize import read_source_board
from silkrein.layout.authoring.pcb.board_shape import curve_points
from silkrein.layout.authoring.pcb.feature_outline import features_on_board
from silkrein.layout.authoring.pcb.floorplan import Brief, problem_from_board, solve
from silkrein.layout.authoring.pcb.floorplan.cost import State
from silkrein.layout.authoring.pcb.floorplan.edges import BENT, BENT_MM, Edge, _between
from silkrein.layout.authoring.pcb.floorplan.problem import Pad, Part, Problem
from silkrein.layout.authoring.pcb.floorplan.shapes import area, blocks, cover
from silkrein.layout.authoring.pcb.floorplan.solve import STARTS, Annealer
from silkrein.layout.authoring.pcb.floorplan.tidy import line_up
from silkrein.layout.authoring.pcb.placement_board import read_placed_board


def inside(p, rects):
    return any(r[0] <= p[0] <= r[2] and r[1] <= p[1] <= r[3] for r in rects)


def ring(r, n=32):
    return [(r * math.cos(k * math.tau / n), r * math.sin(k * math.tau / n)) for k in range(n)]


def test_a_round_courtyard_is_covered_and_its_corners_are_free():
    rects = cover([ring(5)])
    points = ring(4.999)
    middles = [
        ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        for a, b in zip(points, points[1:] + points[:1], strict=True)
    ]
    assert all(inside(p, rects) for p in points + middles)
    assert not inside((4.6, 4.6), rects) and not inside((-4.6, 4.6), rects)
    assert sum(map(area, rects)) < 0.92 * 100


def test_the_cut_corners_of_a_qfp_are_free():
    cross = [[(-5, -3), (5, -3), (5, 3), (-5, 3)], [(-3, -5), (3, -5), (3, 5), (-3, 5)]]
    rects = cover(cross)
    assert sum(map(area, rects)) == pytest.approx(100 - 4 * 4)
    assert not inside((4, 4), rects) and inside((4.9, 2.9), rects) and inside((2.9, -4.9), rects)


def test_a_rectangle_stays_one():
    assert cover([[(0, 0), (4, 0), (4, 2), (0, 2)]]) == [(0, 0, 4, 2)]


def test_the_two_rows_of_a_module_are_two_blocks():
    pins = [(x, y * 2.54, x + 1.7, y * 2.54 + 1.7) for x in (0, 15.24) for y in range(8)]
    assert blocks(pins) == [(0, 0, 1.7, 7 * 2.54 + 1.7), (15.24, 0, 16.94, 7 * 2.54 + 1.7)]


def small(ref, at, nets=("A", "B"), side="F", rot=0.0):
    pads = [
        Pad(str(k + 1), n, x, 0, 0.8, 0.9, False)
        for k, (n, x) in enumerate(zip(nets, (-0.8, 0.8), strict=True))
    ]
    return Part(ref, "R_0603", pads, (-1.5, -0.75, 1.5, 0.75), at, rot, side)


def module(at=(20, 15)):
    pads = [
        Pad(str(n + 1), "", -7.62 if n < 8 else 7.62, (n % 8) * 2.54 - 8.89, 1.7, 1.7, True)
        for n in range(16)
    ]
    return Part("U1", "DIP-16_W15.24mm", pads, (-9, -10.2, 9, 10.2), at, 0.0)


def problem(*parts, size=(40, 30), **more):
    w, h = size
    return Problem(
        list(parts), [(0, 0), (w, 0), (w, h), (0, h)], [], [], frozenset({"GND"}), 2, **more
    )


@pytest.mark.parametrize(
    ("side", "at", "clash"),
    [
        ("F", (20, 15), True),  # under the body, on its own side
        ("B", (20, 15), False),  # behind the body, between the rows
        ("B", (12.4, 15), True),  # behind a row of pins
        ("B", (32, 15), False),
    ],
)
def test_behind_a_module_only_its_pins_are_in_the_way(side, at, clash):
    s = State(problem(module(), small("C1", at, side=side)), Brief())
    assert bool(s.overlaps()) == clash


def test_two_round_parts_stand_closer_than_their_boxes_let_them():
    def can(ref, at):
        pads = [Pad("1", "A", -1, 0, 1, 1, True), Pad("2", "B", 1, 0, 1, 1, True)]
        return Part(ref, "CP_Radial", pads, (-5, -5, 5, 5), at, 0.0, solids=cover([ring(5)]))

    near, nearer = (8.6, 8.6), (6.5, 6.5)  # boxes need 10 one way or the other
    assert not State(
        problem(can("C1", (10, 10)), can("C2", (10 + near[0], 10 + near[1]))), Brief()
    ).overlaps()
    assert State(
        problem(can("C1", (10, 10)), can("C2", (10 + nearer[0], 10 + nearer[1]))), Brief()
    ).overlaps()


def test_a_free_place_is_found_between_the_pins_of_the_other_side():
    s = State(problem(module(), small("C1", (12.4, 15), side="B")), Brief())
    assert any(math.dist(p[:2], (20, 15)) < 5 for p in s.gaps(1, count=400))


def block(ref, w, h, at):
    pads = [Pad(str(k), f"{ref}{k}", x, 0, 0.5, 0.5, False) for k, x in enumerate((-1, 0, 1), 1)]
    return Part(ref, "X", pads, (-w / 2, -h / 2, w / 2, h / 2), at, 0.0)


def crowded(*parts):
    p = Problem(list(parts), [(0, 0), (30, 0), (30, 10), (0, 10)], [], [])
    return Annealer(p, Brief(), edge_parts="none")


def test_a_big_part_gets_its_room_and_the_small_ones_make_way():
    run = crowded(
        block("U1", 16, 9, (8.5, 5)), block("U2", 12, 9, (8.5, 5)), block("R1", 1, 1, (24, 5))
    )
    assert run._make_room(0)
    assert run._legal()
    assert run.s.at[0].tolist() == [8.5, 5]


def test_a_part_as_big_gives_way_when_it_took_the_only_room():
    run = crowded(block("U1", 16, 9, (15, 5)), block("U2", 12, 9, (15, 5)))
    assert run._make_room(0)
    assert run._legal()


def test_the_search_begins_afresh_and_keeps_the_best(monkeypatch):
    starts, real = [], Annealer.run

    def run(self, moves, *, warm=False):
        starts.append(self.rng.random())
        real(self, moves, warm=warm)

    monkeypatch.setattr(Annealer, "run", run)
    walls = [block("U1", 16, 9, (15, 5)), block("U2", 15, 9, (14, 5))]
    tight = Problem(walls, [(0, 0), (31.2, 0), (31.2, 10), (0, 10)], [], [])
    assert not solve(tight, moves=50, edge_parts="none").legal
    assert len(set(starts)) == STARTS
    starts.clear()
    easy = problem(small("R1", (20, 15)), small("R2", (5, 5)), small("R3", (30, 25)))
    each = [solve(easy, moves=50, variant=1000 * n, starts=1).cost for n in range(STARTS)]
    assert len(starts) == STARTS
    assert solve(easy, moves=50).cost == min(each)


def test_what_cannot_fit_is_left_as_it_was():
    run = crowded(block("U1", 16, 9, (15, 5)), block("U2", 15, 9, (14, 5)))
    before = run.s.poses()
    assert not run._make_room(0)
    assert run.s.poses() == before


def test_a_part_that_gets_room_stays_in_its_region():
    parts = [
        block("U1", 8.3, 6.0, (18.3, 5)),
        block("U2", 8.5, 7.6, (20.2, 5)),
        block("U3", 6.3, 7.3, (20.4, 5)),
        block("U4", 4.9, 6.9, (26.9, 5)),
    ]
    p = Problem(parts, [(0, 0), (30, 0), (30, 10), (0, 10)], [], [])
    asked = Brief.from_dict({"regions": [{"refs": ["U4"], "rect_mm": [23.9, 0, 30, 10]}]})
    run = Annealer(p, asked, edge_parts="none")
    assert run.s.broken_rules()[0]["met"]
    run._make_room(0)
    assert run.s.broken_rules()[0]["met"]


def test_deep_in_an_area_a_module_keeps_clear_costs_more_than_outside():
    u1 = block("U1", 18, 21, (60, 50))
    u1.bars = (-23, -25.6, 23, -6)
    p = Problem([u1, small("R1", (30, 80))], [(0, 0), (100, 0), (100, 100), (0, 100)], [], [])
    s = State(p, Brief())
    delta, _ = s.try_move({1: (38.5, 25.5, 0.0)})
    assert s.overlaps()
    assert delta > 0


def test_a_cut_corner_beside_a_keepout_of_the_brief_is_met():
    can = Part(
        "C1", "CP", [Pad("1", "A", 0, 0, 1, 1, False)], (-5, -5, 5, 5), (20, 15), 0.0,
        solids=cover([ring(5)]),
    )  # fmt: skip
    s = State(problem(can), Brief.from_dict({"keepouts": [{"rect_mm": [24.3, 19.3, 30, 25]}]}))
    assert not s.off_board()
    assert s.keepout_rows()[0]["met"]


# ── reading a saved board ─────────────────────────────────────────────────


def footprint(ref, at, body, layer="F.Cu"):
    if layer == "B.Cu":  # written as for the front
        body = body.replace('"F.', '"@.').replace('"B.', '"F.').replace('"@.', '"B.')
    return (
        f'(footprint "x:{ref}" (layer "{layer}") (at {at[0]} {at[1]}) '
        f'(property "Reference" "{ref}" (at 0 0) (layer "F.SilkS")) {body})'
    )


def pad(num, x, net, layers='"F.Cu" "F.Mask"', kind="smd", drill=""):
    return (
        f'(pad "{num}" {kind} rect (at {x} 0) (size 1 1) {drill} (layers {layers})'
        f' (net {net[0]} "{net[1]}"))'
    )


def yard(half, layer="F.CrtYd"):
    w, h = half
    return (
        f'(fp_rect (start -{w} -{h}) (end {w} {h}) (layer "{layer}")'
        " (stroke (width 0.05) (type solid)))"
    )


def saved(tmp_path, *items):
    path = tmp_path / "b.kicad_pcb"
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (layers (0 "F.Cu" signal) (2 "B.Cu" signal))'
        ' (net 0 "") (net 1 "A") (net 2 "B")'
        ' (gr_rect (start 0 0) (end 40 30) (layer "Edge.Cuts") (stroke (width 0.05) (type solid)))'
        + "".join(items)
        + ")"
    )
    return problem_from_board(str(path))


A, B = (1, "A"), (2, "B")


def test_a_pad_beyond_the_courtyard_counts(tmp_path):
    body = pad(1, -3, A) + pad(2, 0, B) + yard((1, 1))
    part = saved(tmp_path, footprint("U1", (20, 15), body)).by_ref["U1"]
    assert part.box[0] == pytest.approx(-3.65) and part.box[2] == pytest.approx(1)


def test_a_courtyard_that_is_a_stroke_is_none(tmp_path):
    body = pad(1, -8, A) + pad(2, 8, B) + yard((2, 0))
    part = saved(tmp_path, footprint("U1", (20, 15), body)).by_ref["U1"]
    assert part.solids == [pytest.approx((-8.75, -0.75, 8.75, 0.75))]


def test_a_back_courtyard_of_a_front_part_is_in_the_way_of_the_back(tmp_path):
    body = pad(1, -1, A) + pad(2, 1, B) + yard((2, 1)) + yard((6, 4), "B.CrtYd")
    p = saved(
        tmp_path,
        footprint("AE1", (20, 15), body),
        footprint("C1", (24, 15), pad(1, -1, A) + pad(2, 1, B) + yard((2, 1)), "B.Cu"),
    )
    assert State(p, Brief()).overlaps()


def test_two_parts_of_one_name_are_two_and_stay(tmp_path):
    body = pad(1, -1, A) + pad(2, 1, B) + yard((2, 1))
    p = saved(tmp_path, *(footprint("REF**", (x, 15), body) for x in (10, 30)))
    assert sorted(q.at for q in p.parts) == [(10, 15), (30, 15)] and p.stuck == {
        q.ref for q in p.parts
    }
    got = solve(p, moves=200)
    assert sorted(got.positions.values()) == [(10, 15), (30, 15)]


def test_what_is_drawn_on_margin_is_an_edge(tmp_path):
    line = '(gr_circle (center 20 15) (end 23 15) (layer "Margin") (stroke (width 0) (type solid)))'
    body = pad(1, -1, A) + pad(2, 1, B) + yard((2, 1))
    on, off = (saved(tmp_path, footprint("C1", at, body), line) for at in ((23, 15), (30, 15)))
    assert State(on, Brief()).off_board() == ["C1"] and not State(off, Brief()).off_board()


def test_an_edge_that_closes_no_outline_is_still_an_edge(tmp_path):
    slot = (
        '(gr_line (start 20 5) (end 20 25) (layer "Edge.Cuts") (stroke (width 0.1) (type solid)))'
    )
    for x, off in ((20.5, True), (26, False)):
        p = saved(tmp_path, footprint("C1", (x, 15), CAP), slot)
        assert bool(State(p, Brief()).off_board()) == off, x


def test_a_keepout_of_the_back_leaves_the_front_alone(tmp_path):
    zone = (
        '(zone (net 0) (net_name "") (layer "B.Cu") (hatch edge 0.5) (keepout (tracks allowed)'
        " (vias allowed) (pads allowed) (copperpour allowed) (footprints not_allowed))"
        " (polygon (pts (xy 10 10) (xy 30 10) (xy 30 20) (xy 10 20))))"
    )
    body = pad(1, -1, A) + pad(2, 1, B) + yard((2, 1))
    p = saved(
        tmp_path, footprint("C1", (20, 15), body), footprint("C2", (20, 15), body, "B.Cu"), zone
    )
    assert State(p, Brief()).off_board() == ["C2"]


ZONE = (
    '(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (hatch edge 0.5) (keepout (tracks allowed)'
    " (vias allowed) (pads allowed) (copperpour allowed) (footprints not_allowed))"
    " (polygon (pts (xy {0} {1}) (xy {2} {1}) (xy {2} {3}) (xy {0} {3}))))"
)
CAP = pad(1, -1, A) + pad(2, 1, B) + yard((2, 1))


def test_an_area_a_part_keeps_clear_is_clear_on_both_sides(tmp_path):
    module = footprint("U1", (20, 15), CAP + ZONE.format(15, 5, 25, 12))
    for layer in ("F.Cu", "B.Cu"):
        p = saved(tmp_path, module, footprint("C1", (20, 8), CAP, layer))
        assert State(p, Brief()).overlaps(), layer


def test_each_of_two_parts_of_one_name_has_its_own_area(tmp_path):
    holes = [
        footprint("REF**", (x, y), ZONE.format(x - 2, y - 2, x + 2, y + 2))
        for x, y in ((4, 4), (36, 4), (4, 26), (36, 26))
    ]
    p = saved(tmp_path, *holes, footprint("C1", (20, 15), CAP))
    assert not State(p, Brief()).overlaps()
    assert [q.bars for q in p.parts if q.ref != "C1"] == [(-2, -2, 2, 2)] * 4


def test_copper_drawn_on_the_back_of_a_front_part_is_on_the_back(tmp_path):
    poly = '(fp_poly (pts (xy -8 3) (xy 8 3) (xy 8 9) (xy -8 9)) (layer "B.Cu") (fill yes))'
    for layer, clash in (("B.Cu", True), ("F.Cu", False)):
        p = saved(
            tmp_path,
            footprint("AE1", (20, 15), CAP + poly),
            footprint("C1", (20, 21), CAP, layer),
        )
        assert bool(State(p, Brief()).overlaps()) == clash, layer


def test_back_courtyards_of_two_front_parts_meet(tmp_path):
    body = CAP + yard((6, 4), "B.CrtYd")
    p = saved(tmp_path, footprint("U1", (14, 15), body), footprint("U2", (22, 15), body))
    assert State(p, Brief()).overlaps()


def test_a_lead_does_not_come_out_on_lettering(tmp_path):
    text = '(gr_text locked "HELLO" (at 20 15) (layer "B.Cu") (effects (font (size 2 2))))'
    through = pad(1, 0, A, '"*.Cu"', "thru_hole", "(drill 0.6)") + yard((1, 1))
    for x, off in ((20, True), (24, True), (30, False)):
        p = saved(tmp_path, footprint("U1", (x, 15), through), text)
        assert bool(State(p, Brief()).off_board()) == off, x


def test_copper_keeps_off_the_edge_whatever_the_courtyard(tmp_path):
    tight = pad(1, -1, A) + pad(2, 1, B) + yard((1.55, 0.55))  # 0.05 round the copper
    for y, off in ((0.6, True), (0.75, True), (1.25, False)):
        p = saved(tmp_path, footprint("C1", (20, y), tight))
        assert bool(State(p, Brief()).off_board()) == off, y


def four(ref, yard, at=(20, 15), half=1.3):
    """Four pads whose copper is ``2 * half`` square, the courtyard ``yard`` round it."""
    c = half - 0.3
    pads = [Pad(str(n), "", x, y, 0.6, 0.6, False) for n, (x, y) in enumerate(corners4(c))]
    r = half + yard
    return Part(ref, "J", pads, (-r, -r, r, r), at, 0.0)


def corners4(c):
    return ((-c, -c), (c, -c), (c, c), (-c, c))


def test_copper_is_measured_to_the_edge_itself():
    for clearance in (0.3, 0.4, 0.5, 1.0):
        s = State(problem(four("R1", 0.05), edge_clearance=clearance), Brief())
        for n in range(150, 260, 3):
            y = n / 100
            s.try_move({0: (20, y, 0.0)})
            copper = y - 1.3
            if copper < clearance - 0.001:
                assert s.off_board(), (clearance, y)
            if copper >= clearance + 0.13:  # the map of the courtyard is half a cell coarse
                assert not s.off_board(), (clearance, y)


ELL = [(0, 0), (40, 0), (40, 15), (20, 15), (20, 30), (0, 30)]
ROUND = [
    (20 + 15 * math.cos(n * math.pi / 32), 15 + 15 * math.sin(n * math.pi / 32)) for n in range(64)
]
SQUARE = [(0, 0), (40, 0), (40, 30), (0, 30)]


@pytest.mark.parametrize("outline", [SQUARE, ELL, ROUND])
@pytest.mark.parametrize("clearance", [0.3, 0.5, 1.0])
def test_a_part_with_a_tight_courtyard_goes_to_an_edge(outline, clearance):
    for yard in (0.0, 0.1, 0.25):
        p = Problem([four("J1", yard)], outline, [], [], edge_clearance=clearance)
        got = solve(p, {"edges": {"J1": "left"}}, moves=60)
        assert got.legal, (yard, got.report["off_board"], got.report["constraints"])


@pytest.mark.parametrize("slack", [0.0, 0.02, 0.1, 0.2])
def test_a_board_the_part_just_fits_is_not_refused(slack):
    side = 10 + 2 * 0.5 + slack
    outline = [(0, 0), (side, 0), (side, side), (0, side)]
    p = Problem([four("U1", 0.25, (side / 2, side / 2), half=5)], outline, [], [])
    assert solve(p, moves=200, edge_parts="none").legal


def bent(size=(40, 30), r=3.0, at=(0.0, 0.0)):
    """A board with round corners."""
    w, h = size
    out = []
    for k, (x, y) in enumerate(((w - r, h - r), (r, h - r), (r, r), (w - r, r))):
        turns = [(k + n / 8) * math.pi / 2 for n in range(9)]
        out += [(at[0] + x + r * math.cos(t), at[1] + y + r * math.sin(t)) for t in turns]
    return out


def test_a_part_without_copper_has_none_too_near_a_curved_edge():
    logo = Part("LOGO1", "x", [], (-3, -2, 3, 2), (20, 15), 0.0)
    p = Problem([logo, small("R1", (8, 8))], bent(), [ring(1)], [])
    assert not State(p, Brief()).off_board()
    assert State(p, Brief()).gaps(0)
    assert solve(p, moves=100).legal


@pytest.mark.parametrize("corner", [100.0, 100.127, 101.854])
@pytest.mark.parametrize("edge", ["left", "right", "top", "bottom"])
@pytest.mark.parametrize("outline", [bent(), SQUARE])
def test_an_edge_that_is_on_no_grid_has_its_places(corner, edge, outline):
    outline = [(x + corner, y + corner) for x, y in outline]
    for yard in (0.0, 0.25):
        p = Problem([four("J1", yard, (corner + 20, corner + 15))], outline, [], [])
        got = Annealer(p, Brief(edges={"J1": edge}))
        for n in range(11):
            got.s.try_move(got._edge_pose(0, edge, n / 10))
            assert not got.s.off_board(), (yard, n)


def test_only_the_edges_near_the_copper_are_looked_at_and_the_answer_is_the_same():
    p = Problem([four("R1", 0.05)], ROUND, [ring(3)], [], edge_clearance=0.4)
    e, rng = Edge(p), random.Random(1)
    lows = [(rng.uniform(4, 36), rng.uniform(-1, 31)) for _ in range(500)]
    rects = np.array([(x, y, x + rng.uniform(0, 3), y + rng.uniform(0, 3)) for x, y in lows])
    all_of_it = np.maximum(0, e.need - _between(rects, e.rows)).max(1)
    assert e.lacks(rects) == pytest.approx(np.where(all_of_it < 5e-4, 0, all_of_it))


def test_what_the_edge_asks_for_a_keepout_does_not():
    keep = [[(20, 0), (40, 0), (40, 30), (20, 30)]]
    p = Problem([four("R1", 0.05, (20 - 1.35 - 0.02, 15))], SQUARE, [], keep)
    assert not State(p, Brief()).off_board()


def test_the_places_found_beside_an_edge_are_places():
    s = State(Problem([four("R1", 0.05)], ELL, [ring(2)], [], edge_clearance=0.4), Brief())
    found = s.gaps(0, 10**6, 0.25)
    assert len(found) > 1000
    for x, y, rot in found[::37]:
        s.try_move({0: (x, y, rot)})
        assert not s.off_board(), (x, y, rot)


def test_the_places_found_on_a_board_that_is_on_no_grid_are_places():
    ell = [(x + 100.127, y + 100.127) for x, y in ELL]
    s = State(Problem([four("R1", 0.25, half=2.0)], ell, [], []), Brief())
    found = s.gaps(0, 10**6)
    assert len(found) > 1000
    for x, y, rot in found:
        s.try_move({0: (x, y, rot)})
        assert not s.off_board(), (x, y, rot)


def test_a_start_that_breaks_a_rule_loses_to_one_that_does_not(monkeypatch):
    real, made = Annealer.rows, []

    def rows(self, hold=()):
        if self not in made:
            made.append(self)
        return [{**row, "met": self is not made[0]} for row in real(self, hold)]

    p = problem(small("R1", (20, 15)), small("R2", (22, 15), nets=("C", "D")))
    asked = {"apart": [{"a": "R1", "b": "R2", "min_mm": 5}]}
    monkeypatch.setattr(Annealer, "rows", rows)
    assert solve(p, asked, moves=50).legal and len(made) == STARTS
    monkeypatch.undo()


def test_a_rule_that_cannot_hold_is_reported():
    p = problem(small("R1", (20, 15)), small("R2", (22, 15), nets=("C", "D")))
    got = solve(p, {"apart": [{"a": "R1", "b": "R2", "min_mm": 60}]}, moves=50)
    assert not got.legal and not got.report["off_board"]


def test_a_hole_that_asks_for_room_gets_it(tmp_path):
    hole = (
        '(pad "" np_thru_hole circle (at 0 0) (size 3 3) (drill 3) (layers "*.Cu" "*.Mask")'
        " (clearance 1.6))"
    )
    for x, clash in ((25, True), (26, False)):  # copper 1.4 and 2.4 from the hole
        p = saved(tmp_path, footprint("H1", (20, 15), hole), footprint("C1", (x, 15), CAP))
        assert bool(State(p, Brief()).overlaps()) == clash, x
    # of the other parts, not of the edge: copper 0.6 mm from it is fine there
    p = saved(tmp_path, footprint("H1", (2.1, 15), hole), footprint("C1", (30, 15), CAP))
    assert not State(p, Brief()).off_board()
    # nor when there is lettering on the other side, which its lead has to keep off
    text = '(gr_text "HELLO" (at 20 15) (layer "B.Cu") (effects (font (size 2 2))))'
    for x, off in ((2.1, False), (20, True)):
        p = saved(tmp_path, footprint("H1", (x, 15), hole), footprint("C1", (30, 15), CAP), text)
        s = State(p, Brief())
        assert ("H1" in s.off_board()) == off, x
        assert any(math.dist(at[:2], (2.1, 15)) < 0.5 for at in s.gaps(s.index["H1"], 10**6))


@pytest.mark.parametrize(
    "bad",
    [
        '(gr_text "x" (at 1 2 unlocked) (layer "F.SilkS"))',
        '(gr_text "x" (at 1 2) (effects (font (size 1))) (layer "F.Cu"))',
        '(gr_text (layer "F.Cu"))',
        '(gr_line (start 1 1) (end 5 5) (width default) (layer "F.Cu"))',
    ],
)
def test_a_graphic_no_one_can_read_is_passed_over(tmp_path, bad):
    assert saved(tmp_path, footprint("C1", (20, 15), CAP), bad).parts


def test_a_courtyard_round_each_row_is_taken_as_drawn(tmp_path):
    def row(x):
        return f'(fp_rect (start {x - 1.1} -10) (end {x + 1.1} 10) (layer "F.CrtYd"))'

    socket = pad(1, -7.62, A) + pad(2, 7.62, B) + row(-7.62) + row(7.62)
    p = saved(tmp_path, footprint("U1", (20, 15), socket), footprint("C1", (20, 15), CAP))
    assert not State(p, Brief()).overlaps()


def test_lettering_in_copper_is_kept_clear(tmp_path):
    text = (
        '(gr_text "HELLO" (at 20 15) (layer "F.Cu") (effects (font (size 2 2) (thickness 0.3))))'
        '(gr_line (start 5 5) (end 5 25) (layer "F.Cu") (stroke (width 0.2) (type solid)))'
    )
    body = pad(1, -1, A) + pad(2, 1, B) + yard((2, 1))
    for at, layer, off in (
        ((16, 15), "F.Cu", True),
        ((5, 10), "F.Cu", True),
        ((16, 15), "B.Cu", False),
        ((20, 22), "F.Cu", False),
    ):
        p = saved(tmp_path, footprint("C1", at, body, layer), text)
        assert bool(State(p, Brief()).off_board()) == off, (at, layer)


# ── a Bezier on the edge (#1117) ──────────────────────────────────────────


def drawn(tag, body, layer="Edge.Cuts"):
    return f'({tag} {body} (stroke (width 0.05) (type solid)) (layer "{layer}"))'


def line(a, b):
    return drawn("gr_line", f"(start {a[0]} {a[1]}) (end {b[0]} {b[1]})")


def curve(*points, layer="Edge.Cuts"):
    return drawn("gr_curve", f"(pts {' '.join(f'(xy {x} {y})' for x, y in points)})", layer)


#: three straight sides, and what closes them on the right
THREE = line((40, 30), (0, 30)) + line((0, 30), (0, 0)) + line((0, 0), (40, 0))
#: its middle is at x = 28.75, its corners at x = 40
HOLLOW = ((40, 0), (25, 10), (25, 20), (40, 30))
BOX = drawn("gr_rect", "(start 0 0) (end 40 30)")
#: leaves x = 15 and is at x = 22.5 halfway down
BOW = ((15, 5), (25, 12), (25, 18), (15, 25))


def board_of(tmp_path, edges, *items):
    path = tmp_path / "curved.kicad_pcb"
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (layers (0 "F.Cu" signal) (2 "B.Cu" signal)'
        ' (25 "Edge.Cuts" user) (27 "Margin" user) (5 "F.SilkS" user) (1 "F.Mask" user)'
        ' (31 "F.CrtYd" user)) (net 0 "") (net 1 "A") (net 2 "B")' + edges + "".join(items) + ")"
    )
    rules = {"min_copper_edge_clearance": 0.5}
    path.with_suffix(".kicad_pro").write_text(
        json.dumps({"board": {"design_settings": {"rules": rules}}})
    )
    return path


@pytest.mark.parametrize(
    ("edges", "on", "off"),
    [
        (THREE + curve(*HOLLOW), (26.5, 15), (30, 15)),  # a side of the outline
        (THREE + curve(*HOLLOW), (32, 3), (35, 3)),
        (THREE + curve(*HOLLOW[::-1]), (26.5, 15), (27.5, 15)),
        (BOX + curve(*BOW), (26, 15), (22.5, 15)),  # a line that closes nothing
        (BOX + curve(*BOW, layer="Margin"), (26, 15), (22.5, 15)),
    ],
)
def test_a_part_beside_a_bezier_edge_is_off_the_board(tmp_path, edges, on, off):
    for at, bad in ((on, []), (off, ["C1"])):
        p = problem_from_board(str(board_of(tmp_path, edges, footprint("C1", at, CAP))))
        assert State(p, Brief()).off_board() == bad, at


def test_an_outline_with_a_bezier_side_is_an_outline(tmp_path):
    for side, area_mm2, x1 in (
        (HOLLOW, 1200 - 225, 40),
        ([(80 - x, y) for x, y in HOLLOW], 1200 + 225, 51.25),  # not the 55 of its points
    ):
        hole = curve((10, 10), (10, 16), (16, 16), (16, 10)) + line((16, 10), (10, 10))
        path = board_of(tmp_path, THREE + curve(*side) + hole, footprint("C1", (5, 5), CAP))
        board = read_placed_board(path)
        assert _area(board.outline_polygon) == pytest.approx(area_mm2, abs=0.2)
        assert board.outline == pytest.approx((0, 0, x1, 30), abs=0.01)
        assert [_area(c) for c in board.cutouts] == [pytest.approx(21.6, abs=0.05)]
        assert problem_from_board(board).lines == []


def _area(poly):
    turned = zip(poly, poly[1:] + poly[:1], strict=True)
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in turned)) / 2


def test_one_bezier_can_be_the_whole_outline_and_a_dot_is_no_edge(tmp_path):
    drop = curve((20, 30), (-20, -10), (60, -10), (20, 30))
    p = problem_from_board(str(board_of(tmp_path, drop, footprint("C1", (11, 27), CAP))))
    assert len(p.outline) > 20 and State(p, Brief()).off_board() == ["C1"]
    dot = curve(*[(40, 30)] * 4)
    path = board_of(tmp_path, THREE + curve(*HOLLOW) + dot, footprint("C1", (9, 9), CAP))
    board = read_placed_board(path)
    assert len(board.outline_polygon) > 20 and not board.cutouts


def test_the_panel_and_the_fiducial_check_read_the_bezier_too(tmp_path):
    hole = curve((10, 10), (10, 16), (16, 16), (16, 10)) + line((16, 10), (10, 10))
    mark = footprint("FID1", (32, 15), CAP).replace("x:FID1", "x:Fiducial_1mm")
    path = board_of(tmp_path, THREE + curve(*HOLLOW) + hole, mark)
    source = read_source_board(path)
    kept = [sexpr.tag_of(n) for n in source.items if sexpr.tag_of(n) != "footprint"]
    assert source.shaped_outline and sorted(kept) == ["gr_curve", "gr_line"]
    report = features_on_board(path)  # in the box of the outline, off the board
    assert report["checked"] and [r["ref"] for r in report["off_board"]] == ["FID1"]


@pytest.mark.parametrize("size", [0.2, 1, 5, 40])
def test_a_bezier_is_cut_finely_enough(size):
    corners = [(size * x, size * y) for x, y in ((0, 0), (0.1, 0.6), (0.9, 0.7), (1, 0))]
    run = curve_points(sexpr.loads(curve(*corners)))
    lines = np.array([(*a, *b) for a, b in pairwise(run)])
    t = np.linspace(0, 1, 5001)[:, None]
    p0, p1, p2, p3 = (np.array(c) for c in corners)
    at = (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t**2 * p2 + t**3 * p3
    off = _between(np.hstack([at, at]), lines)
    nearest = off.argmin(1)
    allowed = np.minimum(BENT * np.hypot(*(lines[:, 2:] - lines[:, :2]).T), BENT_MM)
    assert off.min(1).max() <= 0.005 + 1e-9
    assert (off.min(1) <= allowed[nearest] + 1e-9).all()


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_kicad_measures_the_same_distance_to_a_bezier(tmp_path):
    at, dense = {}, np.array(bezier_points(*HOLLOW, 1e-6))
    for n, y in enumerate(range(4, 28, 2)):  # pads along the curve, too near it and not in turn
        x = float(np.interp(y, dense[:, 1], dense[:, 0]))
        at[f"R{n}"] = (round(x - 0.5 - (0.45 if n % 2 else 1.2), 3), y)
    parts = [footprint(ref, xy, pad(1, 0, A)) for ref, xy in at.items()]
    path = board_of(tmp_path, THREE + curve(*HOLLOW), *parts)
    report = tmp_path / "drc.json"
    subprocess.run(
        ["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "-o", report, path],
        check=True,
        capture_output=True,
    )
    kicad = {}
    for v in json.loads(report.read_text())["violations"]:
        if v["type"] == "copper_edge_clearance":
            ref = next(
                m[1] for i in v["items"] if (m := re.search(r" of (R\d+)", i["description"]))
            )
            kicad[ref] = float(re.search(r"actual ([\d.]+) mm", v["description"])[1])
    edge = Edge(problem_from_board(str(path)))
    boxes = np.array([(x - 0.5, y - 0.5, x + 0.5, y + 0.5) for x, y in at.values()])
    ours = dict(zip(at, _between(boxes, edge.rows).min(1), strict=True))
    lacks = dict(zip(at, edge.lacks(boxes), strict=True))
    assert 6 <= len(kicad) < len(at)
    for ref, mm in kicad.items():
        assert ours[ref] == pytest.approx(mm, abs=0.0055) and lacks[ref] > 0, ref
    for ref in at.keys() - kicad.keys():
        assert ours[ref] >= 0.5 - 0.0055, ref


# ── in line ───────────────────────────────────────────────────────────────


def tidied(p, brief=None, free=None):
    s = State(p, Brief.from_dict(brief))
    n = line_up(s, set(range(s.n)) if free is None else free)
    return s, n


def test_two_resistors_a_little_out_of_line_are_lined_up():
    s, n = tidied(problem(small("R1", (20, 15)), small("R2", (20.3, 17))))
    assert n == 2 and s.at[0][0] == pytest.approx(s.at[1][0]) and not s.overlaps()


def test_a_held_part_is_lined_up_with_and_does_not_move():
    s, n = tidied(problem(small("R1", (20, 15)), small("R2", (20.3, 17))), free={1})
    assert n == 2 and s.at.tolist() == [[20, 15], [20, 17]]


def test_parts_of_the_two_sides_are_no_row():
    _s, n = tidied(problem(small("R1", (20, 15)), small("R2", (20.3, 17), side="B")))
    assert n == 0


def test_a_part_is_not_moved_into_another_to_be_in_line():
    # in line by y is on top of R1; in line by x is in the keepout
    p = problem(small("R1", (20, 15)), small("R2", (21, 16.6)))
    p.keepouts = [[(18.5, 16), (19.4, 16), (19.4, 20), (18.5, 20)]]
    before = State(p, Brief()).overlaps()
    s, n = tidied(p, free={1})
    assert not before
    assert n == 0
    assert not s.overlaps()
    assert "R2" not in s.off_board()


def test_a_limit_of_the_brief_is_not_given_up_for_a_line():
    p = problem(small("R1", (20, 15)), small("R2", (20.6, 17)))
    asked = {"regions": [{"refs": ["R2"], "rect_mm": [19.05, 16.2, 22.2, 17.8]}]}
    s, n = tidied(p, asked, free={1})
    assert n == 0 and s.at[1].tolist() == [20.6, 17] and s.broken_rules()[0]["met"]


def test_a_line_is_not_paid_for_by_mending_a_rule():
    parts = [small(f"R{k}", at) for k, at in enumerate([(10, 10), (13.5, 10.9), (10.8, 14.2)])]
    p = problem(*parts, small("R3", (12.2, 7.7)), size=(20, 20))
    s = State(p, Brief.from_dict({"near": [{"a": "R1", "b": "R0", "max_mm": 2.7}]}))
    assert not s.overlaps()
    line_up(s, {1})
    assert not s.overlaps()


def test_solve_lines_up_and_stays_legal():
    parts = [small(f"R{k}", (20, 15), nets=(f"N{k}", f"N{k + 1}")) for k in range(8)]
    got = solve(problem(*parts), moves=4000)
    assert got.legal and got.report["lined_up"] >= 4
    assert got.positions == solve(problem(*parts), moves=4000).positions


#: bulges from x = 15 to x = 26.25, over the hollow between its ends
BULGE = ((15, 5), (30, 12), (30, 18), (15, 25))
#: ends where it began, round about (20, 12)
LOOP = ((20, 24), (0, 0), (40, 0), (20, 24))


@pytest.mark.parametrize("fill", ["", "(fill no)", "(fill yes)"])
@pytest.mark.parametrize(
    ("points", "at", "layer", "off"),
    [
        (((20, 8), (20, 12), (20, 18), (20, 22)), (21, 15), "F.Cu", True),  # as a line is
        (BULGE, (26.25, 15), "F.Cu", True),
        (BULGE, (23, 9.5), "F.Cu", True),
        (BULGE, (29, 15), "F.Cu", False),  # beside it
        (BULGE, (26.25, 15), "B.Cu", False),  # on the other side
        (BULGE, (18, 15), "F.Cu", False),  # in the hollow, which KiCad never fills
        (LOOP, (20, 6), "F.Cu", True),
        (LOOP, (20, 12), "F.Cu", False),
    ],
)
def test_a_curve_in_copper_is_kept_clear(tmp_path, points, at, layer, off, fill):
    """Like a line of its width (#1121)."""
    art = curve(*points, layer="F.Cu")[:-1] + fill + ")"
    body = pad(1, -1, A) + pad(2, 1, B) + yard((2, 1))
    p = saved(tmp_path, footprint("C1", at, body, layer), art)
    assert bool(State(p, Brief()).off_board()) == off


@pytest.mark.parametrize(
    ("tag", "body", "on", "inside", "fills"),
    [
        ("gr_line", "(start 20 5) (end 20 25)", (21, 15), (25, 15), False),
        ("gr_arc", "(start 15 3) (mid 27 15) (end 15 27)", (27, 15), (20, 15), False),
        ("gr_rect", "(start 10 5) (end 30 25)", (30, 15), (20, 15), True),
        ("gr_circle", "(center 20 15) (end 30 15)", (30, 15), (20, 15), True),
        ("gr_poly", "(pts (xy 10 5) (xy 30 5) (xy 30 25) (xy 10 25))", (30, 15), (20, 15), True),
    ],
)
def test_only_what_kicad_fills_is_an_area_in_copper(tmp_path, tag, body, on, inside, fills):
    """Of a line and an arc it plots the stroke, whatever their fill says (#1143)."""
    part = pad(1, -1, A) + pad(2, 1, B) + yard((2, 1))
    for fill in ("", "(fill no)", "(fill yes)"):
        art = drawn(tag, body, "F.Cu")[:-1] + fill + ")"
        for at, off in ((on, True), (inside, fills and fill == "(fill yes)")):
            p = saved(tmp_path, footprint("C1", at, part), art)
            assert bool(State(p, Brief()).off_board()) == off, (at, fill)
