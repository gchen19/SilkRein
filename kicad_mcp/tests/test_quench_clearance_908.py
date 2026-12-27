"""#908 — what a moved part must keep off, beyond the rules of ``test_quench_moves_908``:
a bad start that may not become two bad pads, the holes of other parts and vias, footprints
without a reference of their own, copper that is an arc or a drawing. And boards whose text
KiCad did not lay out."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess

import numpy as np
import pytest
from silkrein.core import sexpr
from silkrein.layout.authoring.pcb import quench_board as qb
from silkrein.layout.authoring.pcb import quench_legality as ql
from silkrein.layout.authoring.pcb import quench_moves as qm
from silkrein.layout.authoring.pcb import route_feedback_quench as q

from tests._quench_boards import THT
from tests._quench_boards import board as _board
from tests._quench_boards import part as _part

RULES = {"min_clearance": 0.15, "min_hole_clearance": 0.4, "min_hole_to_hole": 0.5,
         "min_copper_edge_clearance": 0.3}


def _project(pcb, **rules):
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "board": {"design_settings": {"rules": {**RULES, **rules}}},
        "net_settings": {"classes": [{"name": "Default", "clearance": 0.15, "track_width": 0.2,
                                      "via_diameter": 0.45, "via_drill": 0.3}]},
        "meta": {"version": 1}}))
    return pcb


def _read(tmp_path, *parts, rules=None, **kw):
    pcb = _board(tmp_path, *parts, **kw)
    if rules is not None:
        _project(pcb, **rules)
    return qb.read_repair_board(pcb)


def _legal(board, ref, x, y, rot=0.0):
    return bool(ql.Legality(board, board.poses).legal(ref, [x], [y], rot)[0])


def _fp(ref, x, y, inner, side="F"):
    """A footprint with ``inner`` and a courtyard too small to be what holds a part off."""
    if ".CrtYd" not in inner:
        inner += (f'\n\t\t(fp_rect (start -0.1 -0.1) (end 0.1 0.1) (stroke (width 0.05)'
                  f' (type solid)) (fill none) (layer "{side}.CrtYd"))')
    name = f'\t\t(property "Reference" "{ref}" (at 0 -1) (layer "{side}.SilkS"))\n' \
        if ref is not None else ""
    return (f'\t(footprint "lib:X"\n\t\t(layer "{side}.Cu")\n\t\t(at {x} {y})\n{name}'
            f"\t\t{inner}\n\t)\n")


def _pad(kind, net="", size=1.0, drill="", layers=THT, at="0 0"):
    hole = f" (drill {drill})" if drill else ""
    named = f' (net "{net}")' if net else ""
    return (f'(pad "1" {kind} (at {at}) (size {size} {size}){hole} (layers {layers}){named})')


# --- 1: a violation at the start ------------------------------------------------

def test_a_part_on_one_foreign_pad_may_not_be_laid_across_two(tmp_path):
    # no courtyard in the way: R1 sits 0.5 mm deep on U1's pad B and reaches no other
    chip = _part("U1", 10, 10, ("A", "B"), body=(0.1, 0.1))
    bad = _part("R1", 11.7, 10, ("C", "D"), body=(0.1, 0.1), name="lib:C")
    board = _read(tmp_path, chip, bad)
    legality = ql.Legality(board, board.poses)
    assert legality._start_shortfall("R1", "U1") == pytest.approx(0.5 + 0.2)
    # both of its pads on both of U1's, each only 0.25 mm deep: less in the deepest pair,
    # but two shorts in the place of one
    assert not _legal(board, "R1", 10.35, 10)
    # as it is, less deep, and clear
    assert _legal(board, "R1", 11.7, 10) and _legal(board, "R1", 11.9, 10)
    assert _legal(board, "R1", 13, 10) and not _legal(board, "R1", 11.6, 10)


def test_the_sum_of_what_is_missing_may_not_rise_either(tmp_path):
    # two pads 0.05 mm too close each; one of them further off does not pay for the other
    chip = _part("U1", 10, 10, ("A", "B"), body=(0.1, 0.1))
    board = _read(tmp_path, chip, _part("R1", 10, 10.75, ("C", "D"), body=(0.1, 0.1)))
    assert ql.Legality(board, board.poses)._start_shortfall("R1", "U1") == pytest.approx(0.1)
    assert _legal(board, "R1", 10, 10.75) and _legal(board, "R1", 10, 10.77)
    assert not _legal(board, "R1", 10, 10.72)


def test_a_pad_may_not_leave_one_overlap_for_a_new_one(tmp_path):
    # R1.1 on U1.1; turned round, R1.2 would lie there no deeper
    chip = _part("U1", 10, 10, ("A", "B"), body=(0.1, 0.1))
    board = _read(tmp_path, chip, _part("R1", 9.2, 10.8, ("C", "D"), body=(0.1, 0.1), rot=90))
    at = {p.num: p.at for p in board.placed.parts["R1"].pads}
    assert min(math.dist(a, (9.2, 10.0)) for a in at.values()) == pytest.approx(0.0, abs=1e-6)
    assert _legal(board, "R1", 9.2, 10.8, 90) and not _legal(board, "R1", 9.2, 10.8, 270)


def test_only_the_near_pads_of_a_part_with_a_far_hole_are_asked(tmp_path):
    # J1 has a drilled pad 8 mm away from where R1 comes near its other two
    row = (_pad("smd rect", "A", 0.6, layers='"F.Cu"') + _pad("smd rect", "B", 0.6,
           layers='"F.Cu"', at="0.8 0") + _pad("thru_hole circle", "G", 1.6, "0.8", at="8 0"))
    chip, near = _fp("J1", 6, 10, row), _part("R1", 6, 10.75, ("C", "D"), body=(0.1, 0.1))
    board = _read(tmp_path, chip, near)
    assert _legal(board, "R1", 6, 10.75) and _legal(board, "R1", 6, 10.77)
    assert not _legal(board, "R1", 6, 10.72)
    assert _legal(_read(tmp_path, near.replace("R1", "U1"), chip.replace("J1", "R1")),
                  "R1", 6, 9.9)


def test_a_track_under_one_pad_may_not_come_under_two(tmp_path):
    track = ('\t(segment (start 3 5) (end 17 5) (width 0.2) (layer "F.Cu") (net "Z")'
             ' (uuid "s1"))\n')
    # upright: the lower pad covers the track; flat, 0.35 mm beside it, both reach it
    board = _read(tmp_path, _part("R1", 10, 5.8, ("A", "B"), rot=90), extra=track)
    assert _legal(board, "R1", 10, 5.9, 90)
    assert not _legal(board, "R1", 10, 5.35, 0)


def _shorts(board) -> dict:
    """How many pads of each two parts lie on each other's nets."""
    pads, out = board.placed.pads, {}
    for i, a in enumerate(pads):
        for b in pads[i + 1:]:
            if a.ref != b.ref and a.net != b.net and a.shares_layer(b) and a.gap_to(b) < -1e-6:
                out[a.ref, b.ref] = out.get((a.ref, b.ref), 0) + 1
    return out


def test_a_search_never_leaves_more_shorts_than_it_found(tmp_path):
    found = 0
    for n in range(6, 14):                            # 8 and 12 gained a short before
        rng = np.random.default_rng(n)
        row = [(0.8 * i - 2.0, 0.0) for i in range(6)]
        parts = [_part("U1", 10, 10, [f"N{i}" for i in range(6)], pads=row, body=(0.1, 0.1))]
        for i in range(4):
            x, y = rng.uniform((8, 9), (12, 11)).round(2)
            parts.append(_part(f"R{i}", x, y, (f"N{i % 6}", f"M{i % 3}"), body=(0.1, 0.1),
                               rot=float(rng.integers(0, 4) * 90)))
        pcb = _board(tmp_path, *parts)
        board = qb.read_repair_board(pcb)
        got = qm.quench(board, movable=["R0", "R1", "R2", "R3"], failed_nets=["N1"], cap_mm=2.0)
        assert got.moves
        pcb.write_text(qb.write_poses(pcb.read_text(), got.poses))
        before, after = _shorts(board), _shorts(qb.read_repair_board(pcb))
        assert all(k <= before.get(pair, 0) for pair, k in after.items()), n
        found += len(before)
    assert found > 20


# --- 2: holes -------------------------------------------------------------------

HOLE = _pad("np_thru_hole circle", size=3, drill="3")


def test_the_hole_rules_are_the_projects_own_and_kicads_defaults_without_one(tmp_path):
    parts = (_part("R1", 4, 4, ("A", "B"), body=(0.1, 0.1)), _fp("H1", 12, 10, HOLE))
    asks = {0.25: _read(tmp_path, *parts), 0.6: _read(
        tmp_path, *parts, rules={"min_hole_clearance": 0.6})}
    for need, board in asks.items():
        edge = 12 - 1.5 - 0.8 - 0.3                       # R1's right pad touches the hole
        assert _legal(board, "R1", edge - need - 0.01, 10)
        assert not _legal(board, "R1", edge - need + 0.05, 10), need


def test_a_back_side_pad_keeps_off_an_unplated_hole(tmp_path):
    board = _read(tmp_path, _part("R1", 4, 4, ("A", "B"), side="B"), _fp("H1", 12, 10, HOLE),
                  rules={"min_hole_clearance": 0.25})
    assert not _legal(board, "R1", 12 + 1.5 + 0.17 + 1.1, 10)
    assert _legal(board, "R1", 12 + 1.5 + 0.26 + 1.1, 10)


def _cell_cases():
    """``(name, the fixed thing at the origin, the moving part's pad, its x)``: the pads of
    0.8 mm, holes of 0.8 mm; the distances lie between the copper and the hole rules."""
    smd = '"F.Cu" "F.Mask"'
    via = '\t(via (at {x} {y}) (size 0.9) (drill 0.8) (layers "F.Cu" "B.Cu") (net "%s"))\n'
    seg = '\t(segment (start {x} {t}) (end {x} {b}) (width 0.2) (layer "F.Cu") (net "%s"))\n'
    gr = ('\t(gr_rect (start {l} {t}) (end {x} {b}) (stroke (width 0) (type solid)) (fill yes)'
          ' (layer "F.Cu") (net "%s"))\n')

    def tht(net):
        return _pad("thru_hole circle", net, 0.9, "0.8")
    npth = _pad("np_thru_hole circle", "", 0.8, "0.8")
    slot = _pad("thru_hole oval", "Z", 2.2, "oval 0.8 2.0").replace("size 2.2", "size 0.9")
    land = _pad("smd rect", "A", 0.8, layers=smd)
    plated, bare = tht("A"), npth
    for net in ("A", "Z"):
        # copper of R at 0.3 mm from the hole's edge (rule 0.4), 0.25 from the ring (0.15)
        yield f"land beside a plated hole {net}", tht(net), land, 0.4 + 0.3 + 0.4
        yield f"land beside a via {net}", via % net, land, 0.4 + 0.3 + 0.4
        yield f"plated hole beside a track {net}", seg % net, plated, 0.1 + 0.3 + 0.4
        yield f"unplated hole beside a track {net}", seg % net, bare, 0.1 + 0.3 + 0.4
        yield f"plated hole beside a drawing {net}", gr % net, plated, 0.3 + 0.4
        # holes 0.45 mm apart (rule 0.5), the copper and the hole rule kept
        yield f"plated hole beside a plated hole {net}", tht(net), plated, 0.8 + 0.45
        yield f"plated hole beside a via {net}", via % net, plated, 0.8 + 0.45
    yield "land beside an unplated hole", npth, land, 0.4 + 0.3 + 0.4
    yield "plated hole beside an unplated hole", npth, plated, 0.8 + 0.45
    yield "plated hole beside a slot", slot, plated, 0.8 + 0.45
    yield "land well off a slot's narrow side", slot, land, 0.4 + 0.41 + 0.4
    yield "land too near a slot's narrow side", slot, land, 0.4 + 0.3 + 0.4


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_the_hole_rules_agree_with_kicads_drc(tmp_path):
    """One case per cell of one board, the moving part parked in clean space: what
    ``legal`` says of the pose is what KiCad's DRC says of the board after the move."""
    fixed, moving, to, names = "", "", {}, {}
    for i, (name, thing, pad, x) in enumerate(_cell_cases()):
        cx, cy = 6 + 12 * (i % 5), 6 + 8 * (i // 5)
        ref, names[f"R{i}"] = f"R{i}", name
        fixed += thing.format(x=cx, y=cy, l=cx - 1, t=cy - 1.5, b=cy + 1.5) \
            if thing.startswith("\t(") else _fp(f"F{i}", cx, cy, thing)
        moving += _fp(ref, cx + 6, cy, pad)
        to[ref] = (cx + x, float(cy), 0.0)
    pcb = _project(_board(tmp_path, fixed, moving, size=(66, 50)), min_hole_to_hole=0.5)
    board = qb.read_repair_board(pcb)
    said = {ref: _legal(board, ref, *pose[:2]) for ref, pose in to.items()}
    pcb.write_text(qb.write_poses(pcb.read_text(), to))
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all", "-o",
                    str(out), str(pcb)], check=True, capture_output=True)
    rows = [" ".join(i["description"] for i in v["items"])
            for v in json.loads(out.read_text())["violations"]
            if v["type"] in ("clearance", "hole_clearance", "hole_to_hole", "shorting_items")]
    found = {ref for row in rows for ref in re.findall(r"of (R\d+)", row)}
    assert rows and len(to) == 19
    assert {names[r]: said[r] for r in to} == {names[r]: r not in found for r in to}


def test_a_vias_hole_follows_the_rule_a_build_writes_for_vias(tmp_path):
    via = '\t(via (at 12 10) (size 0.45) (drill 0.3) (layers "F.Cu" "B.Cu") (net "Z"))\n'
    pcb = _project(_board(tmp_path, _part("R1", 4, 4, ("A", "B")), extra=via))
    x = 12 - 0.15 - 0.3 - 1.1                              # 0.3 mm from the hole's edge
    assert not _legal(qb.read_repair_board(pcb), "R1", x, 10)
    pcb.with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "via_hole_clearance"\n\t(constraint hole_clearance (min 0.25mm))\n'
        "\t(condition \"A.Type == 'Via' && (B.Type != 'Pad' || B.Pad_Type == 'SMD')\"))\n")
    assert _legal(qb.read_repair_board(pcb), "R1", x, 10)


# --- 3: footprints without a reference of their own -------------------------------

@pytest.mark.parametrize("refs", [("H1", "H2"), ("REF**", "REF**"), ("", ""), (None, None)])
def test_every_mounting_hole_is_in_the_way_whatever_it_is_called(tmp_path, refs):
    drawn = ('(fp_circle (center 0 0) (end 2 0) (stroke (width 0.05) (type solid)) (fill none)'
             ' (layer "F.CrtYd"))\n\t\t' + HOLE)
    board = _read(tmp_path, _part("R1", 5, 5, ("A", "B")), _part("R2", 5, 16, ("A", "B")),
                  _fp(refs[0], 12, 5, drawn), _fp(refs[1], 12, 14, drawn))
    assert [_legal(board, "R1", 12, y) for y in (5, 14, 9.5)] == [False, False, True]
    assert len(board.placed.parts) == 4 and "" not in board.placed.parts
    # they are obstacles, and nothing sets out to move them
    fixed = {*board.pinned, *board.obstacles}
    assert len(fixed) == (0 if refs[0] == "H1" else 2)
    got = qm.quench(board, movable=list(board.placed.parts), cap_mm=3.0)
    assert not set(got.poses) & set(board.obstacles)
    assert not set(q._targets(board, {"A", "B"}, [])) & set(board.obstacles)


def test_a_courtyard_without_pads_is_in_the_way_too(tmp_path):
    drawn = ('(fp_rect (start -2 -2) (end 2 2) (stroke (width 0.05) (type solid)) (fill none)'
             ' (layer "F.CrtYd"))')
    board = _read(tmp_path, _part("R1", 5, 5, ("A", "B")), _fp("G", 12, 5, drawn),
                  _fp("G", 12, 14, drawn))
    assert not _legal(board, "R1", 12, 5) and not _legal(board, "R1", 12, 14)


# --- 4: copper that is not a straight track ----------------------------------------

def test_an_arc_track_is_followed_closely(tmp_path):
    # 90 degrees of radius 10 about (5, 5), drawn 0.2 mm wide
    mid = 5 + 10 * math.sqrt(0.5)
    arc = (f'\t(arc (start 5 15) (mid {mid:.6f} {mid:.6f}) (end 15 5) (width 0.2) (layer "F.Cu")'
           ' (net "Z"))\n')
    board = _read(tmp_path, _part("R1", 4, 4, ("A", "")), extra=arc, rules={})
    for deg in np.linspace(2, 88, 24):
        out = (math.cos(math.radians(deg)), math.sin(math.radians(deg)))
        spot = (5 + 10 * out[0], 5 + 10 * out[1])
        assert not _legal(board, "R1", spot[0] + 0.8, spot[1]), deg       # pad 1 on the arc
    lines = [t for t in board.tracks if t.net == "Z"]
    # the copper is covered, and by less than 0.01 mm too much
    for deg in np.linspace(0, 90, 181):
        for r in (9.9, 10.1):
            x, y = (5 + r * f(math.radians(deg)) for f in (math.cos, math.sin))
            gap = min(float(ql.box_line_distance(np.array([[x, y, x, y]]), np.array(
                [[*t.start, *t.end]]))[0, 0]) - t.half_width for t in lines)
            assert -0.01 < gap <= 1e-6, (deg, r)


POLY = "(pts (xy 10 8) (xy 16 8) (xy 16 14) (xy 10 14))"
PEN = "(stroke (width 0.1) (type solid))"


@pytest.mark.parametrize("drawing", [
    f"(gr_poly {POLY} {PEN} (fill solid) (layer \"F.Cu\") (net \"Z\"))",
    f"(gr_rect (start 10 8) (end 16 14) {PEN} (fill yes) (layer \"F.Cu\") (net \"Z\"))",
    f"(gr_circle (center 13 11) (end 16 11) {PEN} (fill yes) (layer \"F.Cu\") (net \"Z\"))",
    '(gr_text "COPPER" (at 13 11) (layer "F.Cu") (effects (font (size 3 3) (thickness 0.4))))',
    f'(gr_text_box "x" (start 10 8) (end 16 14) {PEN} (layer "F.Cu"))'],
    ids=lambda d: d.split()[0][1:])
def test_a_drawing_on_a_copper_layer_is_in_the_way(tmp_path, drawing):
    part = _part("R1", 4, 4, ("A", "Z"), body=(0.1, 0.1))
    board = _read(tmp_path, part, extra=f"\t{drawing}\n", rules={})
    assert not _legal(board, "R1", 13, 11) and _legal(board, "R1", 5, 17)
    other = _read(tmp_path, part, extra=f"\t{drawing}\n".replace("F.Cu", "B.Cu"), rules={})
    assert _legal(other, "R1", 13, 11)


def test_a_drawing_on_a_net_is_no_obstacle_to_that_net(tmp_path):
    drawing = f'\t(gr_poly {POLY} {PEN} (fill solid) (layer "F.Cu") (net "Z"))\n'
    board = _read(tmp_path, _part("R1", 4, 4, ("Z", "Z")), extra=drawing, rules={})
    assert _legal(board, "R1", 13, 11)


@pytest.mark.parametrize("copper", [
    f'(fp_poly (pts (xy -3 -3) (xy 3 -3) (xy 3 3) (xy -3 3)) {PEN} (fill solid) (layer "F.Cu"))',
    '(fp_text user "ANT" (at 0 0) (layer "F.Cu") (effects (font (size 3 3) (thickness 0.4))))',
    ('(fp_curve (pts (xy -3 0) (xy -1 0) (xy 1 0) (xy 3 0)) (stroke (width 3) (type solid))'
     ' (layer "F.Cu"))')], ids=lambda d: d.split()[0][1:])
def test_a_footprint_that_draws_copper_stays_and_is_in_the_way(tmp_path, copper):
    pad = _pad("smd rect", "A", 0.6, layers='"F.Cu"', at="0 -4")
    # on the back of the board, so that its courtyard is not what holds R1 off
    board = _read(tmp_path, _part("R1", 4, 16, ("A", "B")),
                  _fp("E1", 13, 8, f"{pad}\n\t\t{copper}", side="B"), rules={})
    assert set(board.pinned) == {"E1"}
    assert not _legal(board, "R1", 13, 8) and _legal(board, "R1", 5, 8)
    hidden = copper.replace('(at 0 0)', '(at 0 0) (hide yes)')
    if hidden != copper:
        board = _read(tmp_path, _part("R1", 4, 16, ("A", "B")), _fp("E1", 13, 8, hidden))
        assert not board.pinned


# --- 5: a board KiCad did not lay out ------------------------------------------------

LAYOUTS = {"spaces": lambda s: s.replace("\t", "  "), "no indent": lambda s: s.replace("\t", ""),
           "one line": lambda s: s.replace("\n", " ").replace("\t", ""),
           "wide": lambda s: re.sub(r"\((\w+) ", r"( \1\n ", s)}


@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_board_is_read_and_written_whatever_its_indentation(tmp_path, layout):
    pcb = _board(tmp_path, _part("R1", 5, 5, ("A", "B"), rot=90), _part("U1", 12, 12, ("A", "C")))
    pose = {"R1": (6.5, 5.0, 180.0)}
    want = sexpr.loads(qb.write_poses(pcb.read_text(), pose))
    text = LAYOUTS[layout](pcb.read_text())
    pcb.write_text(text)
    assert q.footprint_poses(pcb) == {"R1": (5.0, 5.0, 90.0), "U1": (12.0, 12.0, 0.0)}
    assert q.lock_set(pcb, lock_min_pads=2, extra=None) == ["R1", "U1"]
    assert sexpr.loads(qb.write_poses(text, pose)) == want
    assert qb.write_poses(text, {}) == text


def test_brackets_and_footprints_in_a_string_are_text(tmp_path):
    note = '\t(gr_text "(footprint \\") (at 1 1" (at 3 3) (layer "F.SilkS"))\n'
    pcb = _board(tmp_path, _part("R1", 5, 5, ("A", "B")), extra=note)
    new = qb.write_poses(pcb.read_text(), {"R1": (6.0, 5.0, 0.0)})
    assert note in new
    pcb.write_text(new)
    assert q.footprint_poses(pcb) == {"R1": (6.0, 5.0, 0.0)}
