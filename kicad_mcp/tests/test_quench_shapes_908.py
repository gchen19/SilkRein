"""#908 — the placement repair measures pads by their real shape. A board that is clean at the
start is never offered a pose with a new short, clearance or courtyard error: the corner of a
round or slanted pad's box is no copper, so it neither blocks nor excuses anything. KiCad's
DRC is the judge wherever it is installed."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess

import numpy as np
import pytest
from silkrein.layout.authoring.pcb import pad_pieces
from silkrein.layout.authoring.pcb import quench_board as qb
from silkrein.layout.authoring.pcb import quench_legality as ql
from silkrein.layout.authoring.pcb import quench_moves as qm

from tests._quench_boards import board as _board
from tests._quench_boards import part as _part

RULE = 0.15
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _project(pcb, clearance=RULE, floor=0.1, **classes):
    """``classes``: a net and the clearance of its own class."""
    rows = [{"name": n, "clearance": c, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3}
            for n, c in {"Default": clearance, **classes}.items()]
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {
            "min_clearance": floor, "min_hole_clearance": 0.1, "min_hole_to_hole": 0.1,
            "min_copper_edge_clearance": 0.3}}},
        "net_settings": {"classes": rows, "netclass_patterns": [
            {"netclass": n, "pattern": n} for n in classes]}, "meta": {"version": 1}}))
    return pcb


def _errors(pcb) -> list[tuple[str, str]]:
    """``(kind, what it is about)`` of every DRC error on copper or a courtyard."""
    out = pcb.with_suffix(".drc.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "-o",
                    str(out), str(pcb)], check=True, capture_output=True)
    kinds = ("clearance", "shorting_items", "hole_clearance", "hole_to_hole",
             "courtyards_overlap", "copper_edge_clearance")
    return [(v["type"], " ".join(i["description"] for i in v["items"]))
            for v in json.loads(out.read_text())["violations"] if v["type"] in kinds]


def _legal(board, ref, x, y, rot=0.0):
    return bool(ql.Legality(board, board.poses).legal(ref, [x], [y], rot)[0])


def _fp(ref, x, y, inner, rot=0.0, yard="(start -0.05 -0.05) (end 0.05 0.05)"):
    return (f'\t(footprint "lib:{ref}"\n\t\t(layer "F.Cu")\n\t\t(at {x:.4f} {y:.4f} {rot:g})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1 {rot:g}) (layer "F.SilkS"))\n'
            f'\t\t(fp_rect {yard} (stroke (width 0.05) (type solid)) (fill none)'
            f' (layer "F.CrtYd"))\n\t\t{inner}\n\t)\n')


def _pad(shape, net, w=0.8, h=0.8, angle=0.0, more="", at="0 0"):
    return (f'(pad "1" smd {shape} (at {at} {angle:g}) (size {w} {h}) (layers "F.Cu") {more}'
            f' (net "{net}"))')


def _track(net, a, b, bow=0.0, uuid="t"):
    """A track with a pad of its net at both ends: KiCad gives a track without one the net
    of whatever pad it touches, and then finds no short."""
    ends = " ".join(f"({k} {p[0]:.4f} {p[1]:.4f})" for k, p in (("start", a), ("end", b)))
    tag = "segment"
    if bow:
        dx, dy = b[0] - a[0], b[1] - a[1]
        mid = ((a[0] + b[0]) / 2 - dy * bow, (a[1] + b[1]) / 2 + dx * bow)
        tag, ends = "arc", ends.replace(" (end", f" (mid {mid[0]:.4f} {mid[1]:.4f}) (end")
    pads = "".join(_fp(f"{net}{i}", *p, _pad("circle", net, 0.4, 0.4))
                   for i, p in enumerate((a, b)))
    return f'\t({tag} {ends} (width 0.2) (layer "F.Cu") (net "{net}") (uuid "{uuid}"))\n{pads}'


# --- the distance itself --------------------------------------------------------------

def test_many_distances_at_once_are_those_of_one_pair_at_a_time():
    """:func:`pad_pieces.pieces_gap` works out one pair in another way."""
    from silkrein.layout.authoring.pcb.quench_shapes import Outlines, gaps
    rng = np.random.default_rng(3)

    def thing():
        out = []
        for _ in range(int(rng.integers(1, 4))):
            pts = rng.uniform(-1, 1, (int(rng.integers(1, 9)), 2)).round(int(rng.integers(0, 3)))
            out.append((pad_pieces._hull([tuple(map(float, p)) for p in pts]),
                        float(rng.choice([0.0, 0.2]))))
        return out
    mine, theirs = [thing() for _ in range(80)], [thing() for _ in range(80)]
    a, b, pair = Outlines(mine), Outlines(theirs), np.arange(80)
    which = np.sort(rng.integers(0, 80, 800))
    apart = rng.uniform(-3, 3, (800, 2)).round(1)
    got = gaps(a, a.corners, b, b.corners, (pair, pair), which, apart)
    want = [pad_pieces.pieces_gap(
        pad_pieces._make([([(x + dx, y + dy) for x, y in p], r) for p, r in mine[n]]),
        pad_pieces._make(theirs[n])) for n, (dx, dy) in zip(which, apart, strict=True)]
    assert (got < 0).any() and (got > 0).any()
    np.testing.assert_allclose(got, want, atol=1e-9)


COMB = ('(options (clearance outline) (anchor circle)) (primitives (gr_poly (pts (xy -0.7 -0.6)'
        ' (xy 0.7 -0.6) (xy 0.7 -0.3) (xy -0.2 -0.3) (xy -0.2 0.3) (xy 0.6 0.3) (xy 0.6 0.6)'
        ' (xy -0.7 0.6)) (width 0) (fill yes)) (gr_arc (start 0.6 0.6) (mid 0.9 0) (end 0.7 -0.6)'
        ' (width 0.15)))')
CUT = "(roundrect_rratio 0.2) (chamfer_ratio 0.35) (chamfer top_left bottom_right)"
PADS = [("circle", 1.1, 1.1, ""), ("oval", 1.6, 0.7, ""), ("rect", 1.2, 0.6, ""),
        ("roundrect", 1.2, 0.8, "(roundrect_rratio 0.25)"), ("roundrect", 1.2, 0.8, CUT),
        ("trapezoid", 1.0, 0.8, "(rect_delta 0.3 0)"), ("custom", 0.4, 0.4, COMB),
        ("rect", 0.9, 0.5, "(drill (offset 0.3 0.1))")]


@needs_kicad
@pytest.mark.parametrize("step", [0.004, -0.014], ids=["just legal", "just not"])
def test_the_distance_at_which_a_pose_becomes_legal_is_kicads(tmp_path, step):
    """Each shape of pad comes nearer to a slanted track, an arc, a via and a slanted pad, from a
    side that changes from case to case, until ``legal`` says no. A little further off KiCad's
    DRC says nothing, a little nearer it finds each one. The curves are taken 0.01 mm wide."""
    fixed, moving, cells = "", "", []
    for i, (shape, w, h, more) in enumerate(PADS * 4):
        cx, cy, kind = 6 + 12 * (i % 8), 6 + 12 * (i // 8), i // len(PADS)
        turn, angle = (0.0, 30.0, 45.0, 90.0, 117.0)[i % 5], math.radians(20 + 83 * i)
        out = (math.cos(angle), math.sin(angle))
        side = (-out[1], out[0])
        if kind < 2:                                 # it passes the cell's middle, square to `out`
            ends = [(cx + s * 3 * side[0], cy + s * 3 * side[1]) for s in (-1, 1)]
            fixed += _track(f"Z{i}", *ends, bow=0.15 * kind, uuid=f"t{i}")
        elif kind == 2:
            fixed += (f'\t(via (at {cx} {cy}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu")'
                      f' (net "Z{i}"))\n') + _fp(f"Z{i}", cx, cy, _pad("circle", f"Z{i}", 0.4, 0.4))
        else:
            fixed += _fp(f"Z{i}", cx, cy, _pad("roundrect", f"Z{i}", 1.0, 0.5, 40.0,
                                               "(roundrect_rratio 0.5)"), rot=40.0)
        away = -1 if kind == 1 else 1                # off the outer side of the arc
        start = [c + away * 4.5 * o for c, o in zip((cx, cy), out, strict=True)]
        moving += _fp(f"R{i}", *start, _pad(shape, f"N{i}", w, h, turn + 15 * (i % 3), more), turn)
        cells.append((f"R{i}", (cx, cy), out, away, turn))
    pcb = _project(_board(tmp_path, fixed, moving, size=(100, 52)))
    board = qb.read_repair_board(pcb)
    assert not _errors(pcb)
    legality, to = ql.Legality(board, board.poses), {}
    for ref, mid, out, away, turn in cells:
        far = np.arange(0.0, 4.5, 0.001)
        xs, ys = (m + away * far * o for m, o in zip(mid, out, strict=True))
        ok = legality.legal(ref, xs, ys, turn)
        first = far[np.nonzero(~ok)[0].max() + 1]
        assert 0.3 < first < 3.0, ref
        to[ref] = (*(m + away * (first + step) * o for m, o in zip(mid, out, strict=True)), turn)
    pcb.write_text(qb.write_poses(pcb.read_text(), to))
    found = {r for _kind, items in _errors(pcb) for r in re.findall(r"of (R\d+)", items)}
    assert found == (set() if step > 0 else set(to)), sorted(set(to) - found)


def test_a_pad_with_another_shape_on_the_back_is_both(tmp_path):
    stack = ('(pad "1" thru_hole circle (at 0 0) (size 1 1) (drill 0.5) (layers "*.Cu") (net "A")'
             ' (padstack (mode front_inner_back) (layer "Inner" (shape circle) (size 1 1))'
             ' (layer "B.Cu" (shape rect) (size 1 1) (offset 1.5 0))))')
    board = qb.read_repair_board(_project(_board(
        tmp_path, _fp("J1", 5, 10, stack), _part("U1", 10, 10, ("B",), pads=[(0, 0)],
                                                 body=(0.1, 0.1)))))
    # the back's pad reaches 2.0 mm to the right of J1, the front's 0.5 mm
    assert _legal(board, "J1", 10 - 0.3 - 2.0 - RULE - 0.01, 10)
    assert not _legal(board, "J1", 10 - 0.3 - 2.0 - RULE + 0.05, 10)


# --- a clean start stays clean -----------------------------------------------------------

def _slant(gap, c=8.0, reach=3.0):
    """A 45 degree track that a line square to it from ``(c, c)`` meets after ``gap`` mm."""
    n = (gap + 0.1) / math.sqrt(2)
    return _track("Z", (c + n - reach, c + n + reach), (c + n + reach, c + n - reach)), c + n


def test_a_slanted_part_beside_a_slanted_track_may_not_be_laid_on_it(tmp_path):
    track, on = _slant(0.3 + 0.17)                          # R1's pads reach 0.3 mm that way
    board = qb.read_repair_board(_project(_board(
        tmp_path, _part("R1", 8, 8, ("A", "B"), rot=45, body=(0.1, 0.1)), track)))
    assert _legal(board, "R1", 8, 8, 45) and _legal(board, "R1", 7, 7, 45)
    assert not _legal(board, "R1", on, on, 45) and not _legal(board, "R1", 8.05, 8.05, 45)


def test_a_round_pad_beside_a_slanted_track_may_not_be_laid_on_it(tmp_path):
    track, on = _slant(0.85 + 0.17)
    board = qb.read_repair_board(_project(_board(
        tmp_path, _fp("TP1", 8, 8, _pad("circle", "A", 1.7, 1.7)), track)))
    assert _legal(board, "TP1", 8, 8) and _legal(board, "TP1", 8.01, 8.0)
    assert not _legal(board, "TP1", on, on) and not _legal(board, "TP1", 8.2, 8.2)


def test_two_round_pads_corner_to_corner_do_not_touch_yet(tmp_path):
    # their boxes overlap by 0.05 mm, their copper is 0.34 mm apart
    board = qb.read_repair_board(_project(_board(
        tmp_path, _fp("TP1", 8, 8, _pad("circle", "A", 1.0, 1.0)),
        _fp("TP2", 8.95, 8.95, _pad("circle", "B", 1.0, 1.0)))))
    assert _legal(board, "TP1", 8, 8) and not _legal(board, "TP1", 8.0, 8.9)


def test_an_overlap_may_get_less_but_no_deeper(tmp_path):
    # TP1 already lies on the edge of the track, and so in its short
    track, on = _slant(0.85 - 0.1)
    board = qb.read_repair_board(_project(_board(
        tmp_path, _fp("TP1", 8, 8, _pad("circle", "A", 1.7, 1.7)), track)))
    assert _legal(board, "TP1", 8, 8) and _legal(board, "TP1", 7.95, 7.95)
    assert not _legal(board, "TP1", 8.05, 8.05) and not _legal(board, "TP1", on, on)


def test_a_pad_goes_no_deeper_into_a_drawing(tmp_path):
    area = ('\t(gr_poly (pts (xy 10 4) (xy 18 4) (xy 18 16) (xy 10 16)) (stroke (width 0)'
            ' (type solid)) (fill yes) (layer "F.Cu") (net "Z"))\n')
    board = qb.read_repair_board(_project(_board(
        tmp_path, _fp("TP1", 10.5, 10, _pad("circle", "A", 1.0, 1.0)), extra=area)))
    assert _legal(board, "TP1", 10.5, 10) and _legal(board, "TP1", 10.4, 10)
    assert not _legal(board, "TP1", 11, 10) and not _legal(board, "TP1", 14, 10)


def test_a_text_on_copper_excuses_nothing(tmp_path):
    # the text's box, a guess on the safe side, reaches TP1; whether its letters do is not known
    text = ('\t(gr_text "CU" (at 10 10) (layer "F.Cu") (effects (font (size 2 2)'
            ' (thickness 0.3))))\n')
    board = qb.read_repair_board(_project(_board(
        tmp_path, _fp("TP1", 12.4, 10, _pad("circle", "A", 0.6, 0.6)), extra=text)))
    assert _legal(board, "TP1", 14, 10) and not _legal(board, "TP1", 12.4, 10)


def test_slanted_courtyards_are_the_drawn_ones(tmp_path):
    # beside each other along their long sides, 0.1 mm apart; their boxes overlap by far
    side = 1.3 / math.sqrt(2)
    board = qb.read_repair_board(_project(_board(
        tmp_path, _part("R1", 8, 8, ("A", "B"), rot=45),
        _part("R2", 8 + side, 8 + side, ("A", "B"), rot=45))))
    assert _legal(board, "R1", 8, 8, 45) and _legal(board, "R1", 8.05, 8.05, 45)
    assert not _legal(board, "R1", 8.1, 8.1, 45) and not _legal(board, "R1", 8.6, 8.6, 45)


def test_a_drilled_pad_outside_its_own_courtyard_stays_out_of_the_others(tmp_path):
    pin = _pad("circle", "A", 1, 1).replace("smd", "thru_hole").replace(
        '(layers "F.Cu")', '(drill 0.5) (layers "*.Cu")')
    board = qb.read_repair_board(_project(_board(
        tmp_path, _fp("J1", 5, 10, pin),
        _fp("U1", 12, 10, _pad("rect", "A", 0.5, 0.5, at="1 0"), yard="(start -2 -2) (end 2 2)"))))
    assert _legal(board, "J1", 9.4, 10) and not _legal(board, "J1", 9.6, 10)
    assert _legal(board, "U1", 7.6, 10) and not _legal(board, "U1", 7.4, 10)


def test_a_part_between_the_pins_on_the_other_side_may_move_there_but_not_under_a_pin(tmp_path):
    # J1's pins are at (9.29, 10.71) and (10.71, 9.29); C1 is in their box and near neither
    pin = "".join(f'(pad "{i}" thru_hole circle (at {x} 0) (size 0.8 0.8) (drill 0.5)'
                  f' (layers "*.Cu") (net "A"))' for i, x in enumerate((-1, 1)))
    cap = _fp("C1", 10.7, 10.7, '(pad "1" smd rect (at 0 0) (size 0.2 0.2) (layers "B.Cu")'
                               ' (net "A"))', yard="(start -0.2 -0.2) (end 0.2 0.2)")
    cap = cap.replace("F.CrtYd", "B.CrtYd").replace('(layer "F.Cu")', '(layer "B.Cu")')
    board = qb.read_repair_board(_project(_board(tmp_path, _fp("J1", 10, 10, pin, 45), cap)))
    assert board.placed.parts["C1"].side == "B"
    assert _legal(board, "C1", 10.7, 10.7) and _legal(board, "C1", 9.3, 9.3)
    assert not _legal(board, "C1", 10.7, 9.3) and not _legal(board, "C1", 9.0, 10.8)
    assert _legal(board, "C1", 10.0, 10.0) and _legal(board, "J1", 10.05, 10.0, 45)


def test_a_slanted_part_near_the_edge_is_not_too_near_already(tmp_path):
    corners = [(0, 0), (16, 0), (20, 4), (20, 20), (0, 20)]
    edge = "".join(f"\t(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.05)"
                   f' (type solid)) (layer "Edge.Cuts"))\n'
                   for a, b in zip(corners, corners[1:] + corners[:1], strict=True))
    # along the cut corner and well off it; the box of its slanted pads is 0.25 mm too near

    def at(off):
        return 18 - off / math.sqrt(2), 2 + off / math.sqrt(2)
    pcb = _board(tmp_path, _part("R1", *at(1.45), ("A", "B"), rot=315, body=(0.1, 0.1)))
    pcb.write_text(re.sub(r"\t\(gr_rect .*\n", edge, pcb.read_text(), count=1))
    board = qb.read_repair_board(_project(pcb))
    assert len(board.placed.outline_polygon) == 5
    # level, the corner of a pad reaches 0.99 mm towards the edge: 0.36 mm are left, or 0.21
    assert _legal(board, "R1", *at(1.35), 0) and not _legal(board, "R1", *at(1.2), 0)


def _slanted_case(seed):
    """A slanted part with a slanted foreign track beside it, and two pads that pull at it."""
    rng = np.random.default_rng(seed)
    c, s = rng.uniform(9, 13, 2).round(2), int(rng.choice([1, -1]))
    n = rng.uniform(0.56, 0.75) * rng.choice([1, -1]) / math.sqrt(2)
    mid, reach = (c[0] + n, c[1] + s * n), rng.uniform(2, 4)
    ends = [(mid[0] - k * reach, mid[1] + k * s * reach) for k in (1, -1)]
    shape = _pad(("rect", "circle", "oval", "roundrect")[seed % 4], "%s", 0.6, 0.6,
                 45.0 if s > 0 else 135.0, "(roundrect_rratio 0.2)" if seed % 4 == 3 else "")
    pads = "\n".join((shape % net).replace("(at 0 0", f"(at {x} 0").replace('"1"', f'"{i}"', 1)
                     for i, (x, net) in enumerate(((-0.8, "A"), (0.8, "B"))))
    pull = "".join(_fp(f"U{net}", *rng.uniform(3, 19, 2), _pad("rect", net, 0.6, 0.6))
                   for net in "AB")
    return _fp("R1", *c, pads, 45.0 if s > 0 else 135.0) + _track(
        "Z", *ends, bow=0.05 * (seed % 3 == 2)) + pull


@needs_kicad
def test_a_search_on_a_clean_board_leaves_it_clean(tmp_path):
    clean = 0
    for seed in range(24):
        pcb = _project(_board(tmp_path, _slanted_case(seed), size=(22, 22)))
        board = qb.read_repair_board(pcb)
        got = qm.quench(board, movable=["R1"], failed_nets=["A"], cap_mm=1.0)
        if not got.poses or _errors(pcb):
            continue
        clean += 1
        pcb.write_text(qb.write_poses(pcb.read_text(), got.poses))
        assert not _errors(pcb), (seed, got.poses)
    assert clean >= 12


# --- a clearance of the pad's own ------------------------------------------------------------

#: ``(R1's pad, R1's footprint, U1's pad, the board's minimum) -> what KiCad asks``; the
#: class of R1's net has 0.2 mm and of U1's 0.3 mm.
OWN = {(None, None, None, 0.1): 0.3, (0.5, None, None, 0.1): 0.5, (None, None, 0.5, 0.1): 0.5,
       (None, 0.5, None, 0.1): 0.5, (0.15, None, None, 0.1): 0.15, (0.15, 0.5, None, 0.1): 0.15,
       (0.5, 0.15, None, 0.1): 0.5, (0.15, None, 0.4, 0.1): 0.4, (0.15, None, None, 0.25): 0.25,
       (0.05, None, None, 0.1): 0.1, (0, None, None, 0.1): 0.3, (0, 0.5, None, 0.1): 0.3}


def _own_case(tmp_path, key, x=5.0):
    pad, footprint, other, floor = key

    def own(v):
        return "" if v is None else f"(clearance {v})"
    parts = (_fp("R1", x, 10, own(footprint) + _pad("rect", "A", 1, 1, more=own(pad))),
             _fp("U1", 10, 10, _pad("rect", "B", 1, 1, more=own(other))))
    return _project(_board(tmp_path, *parts), clearance=0.2, floor=floor, B=0.3)


@pytest.mark.parametrize("key", OWN)
def test_a_clearance_of_the_pads_own_goes_before_the_classes(tmp_path, key):
    board = qb.read_repair_board(_own_case(tmp_path, key))
    assert _legal(board, "R1", 9 - OWN[key] - 0.001, 10)
    assert not _legal(board, "R1", 9 - OWN[key] + 0.01, 10)


@needs_kicad
def test_that_is_what_kicads_drc_asks(tmp_path):
    for key, need in OWN.items():
        assert not _errors(_own_case(tmp_path, key, 9 - need - 0.001)), key
        assert _errors(_own_case(tmp_path, key, 9 - need + 0.01)), key


def test_a_pads_own_clearance_holds_against_tracks_and_from_unplated_holes(tmp_path):
    track = ('\t(segment (start 10 5) (end 10 15) (width 0.2) (layer "F.Cu") (net "Z")'
             ' (uuid "s"))\n')
    parts = (_fp("R1", 5, 10, _pad("circle", "A", 1, 1, more="(clearance 0.6)")),
             _fp("R2", 5, 14, _pad("circle", "A", 1, 1)),
             _fp("H1", 15, 10, '(pad "" np_thru_hole circle (at 0 0) (size 1 1) (drill 1)'
                               ' (layers "*.Cu") (clearance 0.8))'))
    board = qb.read_repair_board(_project(_board(tmp_path, *parts, extra=track)))
    assert _legal(board, "R1", 9.9 - 0.5 - 0.61, 10) and not _legal(board, "R1", 9.9 - 1.05, 10)
    assert _legal(board, "R2", 9.9 - 0.5 - 0.16, 10)
    assert _legal(board, "R2", 15, 11.81) and not _legal(board, "R2", 15, 11.7)


def _slot_case(tmp_path, net, drill, x):
    hole = _fp("H1", 10, 10, f'(pad "" {net[0]} oval (at 0 0) (size 2 1) (drill oval {drill})'
                             f' (layers "*.Cu") {net[1]})')
    return _project(_board(tmp_path, _fp("R1", x, 10, _pad("rect", "A", 1, 1)), hole))


@pytest.mark.parametrize("graded", [False, pytest.param(True, marks=needs_kicad)])
def test_copper_keeps_the_board_edges_distance_from_a_milled_slot(tmp_path, graded):
    """An unplated slot is an edge to KiCad (0.3 mm here) and a plated one is not (0.15 mm)."""
    for net, drill, need in ((("np_thru_hole", ""), "2 1", 0.3),
                             (("thru_hole", '(net "B")'), "1.6 0.6", RULE)):
        for off, ok in ((0.01, True), (-0.01, False)):
            x = 9 - 0.5 - need - off
            pcb = _slot_case(tmp_path, net, drill, x if graded else 5)
            got = not _errors(pcb) if graded else _legal(qb.read_repair_board(pcb), "R1", x, 10)
            assert got is ok, (net, off)
