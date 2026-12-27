"""#908 — the move search of the placement repair loop: which moves it makes, which it
may not, and what it writes. Boards are written out by hand, so each rule has one board
where only that rule is in the way."""
from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from silkrein.core import sexpr
from silkrein.layout.authoring.pcb import quench_board as qb
from silkrein.layout.authoring.pcb import quench_legality as ql
from silkrein.layout.authoring.pcb import quench_moves as qm

from tests._quench_boards import THT
from tests._quench_boards import board as _board
from tests._quench_boards import pad as _pad
from tests._quench_boards import part as _part


def _read(tmp_path, *parts, **kw):
    return qb.read_repair_board(_board(tmp_path, *parts, **kw))


def _legal(board, ref, x, y, rot=0.0):
    return bool(ql.Legality(board, board.poses).legal(ref, [x], [y], rot)[0])


# --- the kernels ------------------------------------------------------------

def test_spanning_lines_is_the_shortest_tree():
    rng = np.random.default_rng(1)
    pts = rng.uniform(0, 10, (20, 5, 2))
    got = qm.spanning_lines(pts)
    edges = list(itertools.combinations(range(5), 2))
    for p, lines in zip(pts, got, strict=True):
        best = math.inf
        for tree in itertools.combinations(edges, 4):
            seen = {0}
            for _ in tree:
                seen |= {v for e in tree if seen & set(e) for v in e}
            if len(seen) == 5:
                best = min(best, sum(math.dist(p[a], p[b]) for a, b in tree))
        length = np.hypot(lines[:, 2] - lines[:, 0], lines[:, 3] - lines[:, 1]).sum()
        assert length == pytest.approx(best)


@pytest.mark.parametrize(("a", "b", "cross"), [
    ((0, 0, 2, 2), (0, 2, 2, 0), True),
    ((0, 0, 2, 2), (0, 2, 0.9, 1.1), False),          # stops short of it
    ((0, 0, 2, 2), (0, 2, 1, 1), False),              # only touches it
    ((0, 0, 2, 0), (0, 1, 2, 1), False),
])
def test_crossings(a, b, cross):
    assert bool(qm.crossings(np.array(a, float), np.array(b, float))) is cross
    assert bool(qm.crossings(np.array(b, float), np.array(a, float))) is cross


@pytest.mark.parametrize(("line", "gap"), [
    ((5, -5, 5, 5), 3.0),
    ((-5, 0, 5, 0), 0.0),                             # through it, both ends outside
    ((0, 0, 0.5, 0.5), 0.0),                          # wholly inside
    ((5, 5, 9, 9), 5.0),                              # past the corner
    ((-3, 4, 5, 4), 3.0),
    ((0, 4, 4, 0), math.sqrt(2)),                     # slanted past the corner
])
def test_box_line_distance(line, gap):
    got = ql.box_line_distance(np.array([[-2.0, -1.0, 2.0, 1.0]]) if gap != math.sqrt(2) else
                               np.array([[-1.0, -1.0, 1.0, 1.0]]), np.array([line], float))
    assert got[0, 0] == pytest.approx(gap)


def test_offsets_stay_inside_the_cap_and_hold_the_place_it_is_at():
    dx, dy = qm.offsets(1.0, 0.5)
    assert set(zip(dx, dy, strict=True)) == {
        (x, y) for x in (-1, -.5, 0, .5, 1) for y in (-1, -.5, 0, .5, 1) if math.hypot(x, y) <= 1}
    assert [len(d) for d in qm.offsets(0.0, 0.5)] == [1, 1]


def test_turns_are_the_quarter_turns_through_the_parts_own_angle():
    assert qm.turns(0.0) == [0.0, 90.0, 180.0, 270.0]
    assert sorted(qm.turns(300.0)) == [30.0, 120.0, 210.0, 300.0]


# --- the moves --------------------------------------------------------------

def test_a_nudge_stays_inside_the_cap_and_shortens_the_net(tmp_path):
    board = _read(tmp_path, _part("U1", 4, 10, ("A", "B")), _part("R1", 14, 10, ("A", "B")))
    got = qm.quench(board, movable=["R1"], failed_nets=["A"], cap_mm=3.0)
    x, y, _rot = got.poses["R1"]
    assert set(got.poses) == {"R1"} and x < 14
    assert math.dist((x, y), (14, 10)) <= 3.0 + 1e-9
    assert got.cost_after < got.cost_before and not got.cut_short


def test_a_quarter_turn_undoes_a_crossing_a_nudge_cannot(tmp_path):
    # the two nets cross because R1 sits the wrong way round
    board = _read(tmp_path, _part("U1", 10, 5, ("A", "B")), _part("R1", 10, 9, ("B", "A")))
    got = qm.quench(board, movable=["R1"], cap_mm=0.0)
    assert [m["kind"] for m in got.moves] == ["turn"]
    assert got.poses["R1"] == (10.0, 9.0, 180.0)


def test_two_parts_of_one_footprint_change_places(tmp_path):
    parts = [_part("U1", 5, 5, ("A", "B")), _part("U2", 15, 5, ("C", "D")),
             _part("R1", 15, 8, ("A", "B")), _part("R2", 5, 8, ("C", "D"))]
    board = _read(tmp_path, *parts)
    got = qm.quench(board, movable=["R1", "R2"], cap_mm=10.0, weights=qm.Weights(step_mm=100.0))
    assert [m["kind"] for m in got.moves] == ["swap"]
    assert got.poses == {"R1": (5.0, 8.0, 0.0), "R2": (15.0, 8.0, 0.0)}
    # further apart than the swap cap, or of two footprints: they stay
    assert not qm.quench(board, movable=["R1", "R2"], cap_mm=10.0, swap_cap_mm=9.0,
                         weights=qm.Weights(step_mm=100.0)).moves
    parts[3] = _part("R2", 5, 8, ("C", "D"), name="lib:C")
    assert not qm.quench(_read(tmp_path, *parts), movable=["R1", "R2"], cap_mm=10.0,
                         weights=qm.Weights(step_mm=100.0)).moves


def test_a_failed_net_outweighs_the_others(tmp_path):
    # R1 hangs between two parts it cannot sit beside at once
    board = _read(tmp_path, _part("U1", 3, 10, ("A", "X")), _part("U2", 17, 10, ("B", "Y")),
                  _part("R1", 10, 10, ("A", "B")))
    calm = qm.Weights(halo=0.0, edge=0.0, min_gain_per_mm=0.0)
    left = qm.quench(board, movable=["R1"], failed_nets=["A"], cap_mm=3.0, weights=calm)
    right = qm.quench(board, movable=["R1"], failed_nets=["B"], cap_mm=3.0, weights=calm)
    assert left.poses["R1"][0] < 10 < right.poses["R1"][0]


def test_only_the_movable_parts_move_and_the_answer_is_always_the_same(tmp_path):
    parts = [_part(f"R{i}", 4 + 4 * (i % 4), 4 + 5 * (i // 4), (f"N{i % 3}", f"N{(i * 2) % 5}"))
             for i in range(8)]
    board = _read(tmp_path, *parts)
    runs = [qm.quench(board, movable=["R1", "R4", "R6"], failed_nets=["N1"], cap_mm=3.0)
            for _ in range(3)]
    assert runs[0].poses and set(runs[0].poses) <= {"R1", "R4", "R6"}
    assert runs[0].poses == runs[1].poses == runs[2].poses
    assert runs[0].moves == runs[1].moves == runs[2].moves


def test_the_clock_ends_a_search_and_says_so(tmp_path):
    board = _read(tmp_path, _part("U1", 4, 10, ("A", "B")), _part("R1", 14, 10, ("A", "B")))
    got = qm.quench(board, movable=["R1"], cap_mm=3.0, deadline=0.0)
    assert got.cut_short and not got.poses


def test_the_cost_of_a_move_is_the_change_of_the_whole_ratsnest(tmp_path):
    """The search prices only the nets of the part it moves; that must rank poses as the
    whole board's cost would."""
    parts = [_part(f"R{i}", 4 + 4 * (i % 4), 4 + 5 * (i // 4), (f"N{i % 3}", f"N{(i * 2) % 5}"))
             for i in range(8)]
    state = qm.QuenchState(_read(tmp_path, *parts), movable=["R2"], failed_nets=["N2"])
    here, there = (12.0, 4.0, 0.0), (10.5, 6.5, 90.0)

    def net(p):
        return float(state.net_cost({"R2": (np.array([p[0]]), np.array([p[1]]), p[2])}, 1)[0])
    change = net(there) - net(here)
    before = state.total()
    state.move({"R2": there})
    assert state.total() - before == pytest.approx(change)


# --- what is refused --------------------------------------------------------

def test_courtyards_may_touch_but_not_overlap(tmp_path):
    board = _read(tmp_path, _part("R1", 5, 5, ("A", "B")), _part("R2", 10, 5, ("C", "D")))
    half = board.placed.parts["R1"].courtyard_local[2]
    assert _legal(board, "R1", 10 - 2 * half, 5)
    assert not _legal(board, "R1", 10 - 2 * half + 0.05, 5)
    other = _read(tmp_path, _part("R1", 5, 5, ("A", "B")), _part("R2", 10, 5, ("C", "D"), side="B"))
    assert _legal(other, "R1", 10, 5)                 # the other side of the board


def test_a_part_that_starts_in_an_overlap_may_leave_it_step_by_step(tmp_path):
    board = _read(tmp_path, _part("R1", 5, 5, ("A", "B")), _part("R2", 7.2, 5, ("C", "D")),
                  _part("R3", 2.4, 5, ("C", "D")))
    assert _legal(board, "R1", 4.9, 5)                # still in R2, less deep
    assert not _legal(board, "R1", 5.1, 5)            # deeper in it
    assert not _legal(board, "R1", 4.5, 5)            # out of the one into the other
    assert _legal(board, "R1", 5, 8)


def test_drilled_pads_are_in_the_way_on_both_sides(tmp_path):
    header = (f'\t(footprint "lib:H"\n\t\t(layer "B.Cu")\n\t\t(at 10 5)\n'
              f'\t\t(property "Reference" "J1" (at 0 0) (layer "B.SilkS"))\n'
              f'{_pad(1, 0, 0, "C", layers=THT, drill=0.4)}\t)\n')
    board = _read(tmp_path, _part("R1", 5, 5, ("A", "B")), header)
    assert not _legal(board, "R1", 10, 5) and _legal(board, "R1", 10, 8)


def test_the_boards_edge_a_cutout_and_a_part_that_starts_outside(tmp_path):
    hole = ('\t(gr_rect (start 8 8) (end 12 12) (stroke (width 0.05) (type solid)) (fill none)'
            ' (layer "Edge.Cuts"))\n')
    board = _read(tmp_path, _part("R1", 5, 5, ("A", "B")), extra=hole)
    assert not _legal(board, "R1", 0.5, 5) and not _legal(board, "R1", 19.5, 5)
    assert not _legal(board, "R1", 10, 10) and not _legal(board, "R1", 10, 7.7)
    assert _legal(board, "R1", 10, 6.5)
    # one that starts off the board may come back towards it, and not go further out
    out = _read(tmp_path, _part("R1", 22, 5, ("A", "B")))
    assert _legal(out, "R1", 21, 5) and not _legal(out, "R1", 23, 5)


def test_a_courtyard_keeps_the_copper_to_edge_distance_unless_it_began_nearer(tmp_path):
    # room for the track that leaves the pad
    board = _read(tmp_path, _part("R1", 5, 5, ("A", "B")))
    edge, half = board.placed.edge_clearance_mm, board.placed.parts["R1"].courtyard_local[2]
    assert edge > 0
    assert _legal(board, "R1", half + edge, 5) and not _legal(board, "R1", half + edge - 0.1, 5)
    near = _read(tmp_path, _part("J1", half + edge - 0.1, 5, ("A", "B")))
    assert _legal(near, "J1", half + edge - 0.1, 9) and not _legal(near, "J1", half + 0.1, 5)


def _area(what, box=(8, 3, 12, 7)):
    x0, y0, x1, y1 = box
    rules = " ".join(f"({k} {'not_allowed' if k == what else 'allowed'})"
                     for k in ("tracks", "vias", "pads", "copperpour", "footprints"))
    return (f'\t(zone (net 0) (net_name "") (layer "F.Cu") (uuid "u1") (hatch edge 0.5)\n'
            f'\t\t(connect_pads (clearance 0)) (min_thickness 0.25)\n\t\t(keepout {rules})\n'
            f'\t\t(polygon (pts (xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1}))))\n')


@pytest.mark.parametrize(("what", "nets", "kept_out"), [
    ("footprints", ("A", "B"), True), ("pads", ("", ""), True), ("copperpour", ("A", "B"), False),
    ("tracks", ("A", "B"), True),                     # nothing could be joined to it there
    ("tracks", ("", ""), False)])
def test_a_rule_area_keeps_out_what_it_bars(tmp_path, what, nets, kept_out):
    other = _part("R2", 16, 16, ("A", "B"))
    board = _read(tmp_path, _part("R1", 4, 14, nets), other, extra=_area(what))
    assert _legal(board, "R1", 10, 5) is not kept_out
    # a part that starts inside is not held there
    inside = _read(tmp_path, _part("R1", 10, 5, nets), other, extra=_area(what))
    assert _legal(inside, "R1", 10, 4.5)


def test_pads_keep_off_another_nets_track_and_not_off_their_own(tmp_path):
    def track(net, layer="F.Cu"):
        return (f'\t(segment (start 3 5) (end 17 5) (width 0.2) (layer "{layer}") (net "{net}")'
                ' (uuid "s1"))\n')
    part = _part("R1", 5, 12, ("A", "A"))
    assert not _legal(_read(tmp_path, part, extra=track("Z")), "R1", 10, 5)
    assert not _legal(_read(tmp_path, part, extra=track("Z")), "R1", 10, 5.45)
    assert _legal(_read(tmp_path, part, extra=track("Z")), "R1", 10, 6)
    assert _legal(_read(tmp_path, part, extra=track("A")), "R1", 10, 5)
    assert _legal(_read(tmp_path, part, extra=track("Z", "B.Cu")), "R1", 10, 5)


def test_a_via_is_copper_on_every_layer(tmp_path):
    via = ('\t(via (at 10 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "Z")'
           ' (uuid "v1"))\n')
    board = _read(tmp_path, _part("R1", 5, 12, ("A", "B"), side="B"), extra=via)
    assert not _legal(board, "R1", 9.2, 5) and _legal(board, "R1", 9.2, 8)


def test_a_pad_pair_that_starts_too_close_may_not_get_closer(tmp_path):
    # pads that reach past their courtyards, so only the pad rule sees them
    a = _part("R1", 5.0, 5, ("A", "B"), body=(0.3, 0.3))
    b = _part("R2", 7.25, 5, ("C", "D"), body=(0.3, 0.3))
    board = _read(tmp_path, a, b)                     # 0.05 mm of air between the pads
    legality = ql.Legality(board, board.poses)
    assert legality._start_shortfall("R1", "R2") > 0
    assert _legal(board, "R1", 5.0, 5) and _legal(board, "R1", 4.5, 5)
    assert not _legal(board, "R1", 5.1, 5)


def test_a_part_as_big_as_the_board_is_a_frame_and_not_an_obstacle(tmp_path):
    frame = _part("M1", 10, 10, ("A", "B"), body=(9, 9), pads=[(-8.5, 8.5), (8.5, 8.5)])
    board = _read(tmp_path, frame, _part("R1", 5, 5, ("A", "B")))
    assert _legal(board, "R1", 10, 10)


# --- the file ---------------------------------------------------------------

def test_what_the_file_itself_pins(tmp_path):
    board = _read(
        tmp_path, _part("R1", 4, 4, ("A", "B"), extra="\t\t(locked yes)\n"),
        _part("R2", 9, 4, ("A", "B"), extra='\t\t(fp_line (start 0 0) (end 1 0) '
              '(stroke (width 0.05) (type solid)) (layer "Edge.Cuts"))\n'),
        _part("R3", 14, 4, ("A", "B"), extra=_area("tracks", (13, 3, 15, 5))),
        _part("R4", 4, 14, ("A", "B")), _part("R5", 9, 14, ("A", "B")),
        _part("R5", 14, 14, ("A", "B")))
    assert set(board.pinned) == {"R1", "R2", "R3", "R5"}


def test_a_turned_part_takes_its_pads_and_texts_with_it(tmp_path):
    pcb = _board(tmp_path, _part("R1", 5, 5, ("A", "B"), rot=90), _part("R2", 10, 10, ("A", "C")))
    text = pcb.read_text()
    new = qb.write_poses(text, {"R1": (6.5, 5.0, 180.0)})
    pcb.write_text(new)
    after = qb.read_repair_board(pcb)
    assert after.poses["R1"] == (6.5, 5.0, 180.0) and after.poses["R2"] == (10.0, 10.0, 0.0)
    fp = next(f for f in sexpr.find_all(sexpr.loads(new), "footprint")
              if "R1" in str(f))
    # a board file stores pad and text angles absolute: all of them follow the part
    for tag in ("pad", "property"):
        for node in sexpr.find_all(fp, tag):
            assert sexpr.first(node, "at")[3] == 180
    # pad 1 was above the part's centre at 90, and is to its right at 180
    assert [round(v, 3) for v in after.placed.parts["R1"].pads[0].at] == [7.3, 5.0]
    # the rest of the file is as it was, and an unmoved board byte for byte
    assert new.count("R2") == text.count("R2") and qb.write_poses(text, {}) == text
    back = qb.write_poses(new, {"R1": (5.0, 5.0, 90.0)})
    assert sexpr.loads(back) == sexpr.loads(text)
    with pytest.raises(KeyError):
        qb.write_poses(text, {"R9": (0.0, 0.0, 0.0)})


def test_a_turn_changes_the_propertys_own_angle_and_no_text(tmp_path):
    note = '\t\t(property "Note" "see (at 1 2) there"\n\t\t\t(at 0 1)\n\t\t\t(layer "F.Fab"))\n'
    name = '\t\t(fp_text user "(at 3 4 90)" (at 0 2 90) (layer "F.Fab"))\n'
    pcb = _board(tmp_path, _part("R1", 5, 5, ("A", "B"), extra=note + name))
    text = qb.write_poses(pcb.read_text(), {"R1": (5.0, 5.0, 90.0)})
    assert '"see (at 1 2) there"\n\t\t\t(at 0 1 90)' in text
    assert '"(at 3 4 90)" (at 0 2 180)' in text
    turned = sexpr.first(sexpr.loads(text), "footprint")
    assert [list(map(float, sexpr.first(p, "at")[1:])) for p in turned
            if isinstance(p, list) and sexpr.tag_of(p) == "pad"] == [[-0.8, 0, 90], [0.8, 0, 90]]
