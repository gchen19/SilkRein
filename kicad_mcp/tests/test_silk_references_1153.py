"""#1153 — ``board.silk_references``: every reference is printed where it can be read, or named."""

from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring import project_builder_stages as stages
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.authoring.authoring.project_builder_recipes import _RecipePlan
from silkrein.core.authoring.board_spec_model import BoardSpec
from silkrein.core.authoring.board_spec_parse import parse_board_spec
from silkrein.layout.authoring.pcb import board_emit, silk_refs
from silkrein.layout.authoring.pcb.silk_board import _beyond, _line_to_box
from silkrein.layout.authoring.pcb.silk_refs import arrange_references, text_box
from silkrein.layout.authoring.pcb_writer import build_pcb

CLI = shutil.which("kicad-cli") or "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
needs_cli = pytest.mark.skipif(shutil.which(CLI) is None, reason="needs kicad-cli")


def part(
    ref,
    x,
    y,
    *,
    body=(1.6, 0.8),
    text=(0, -1.4),
    rot=0,
    angle=None,
    side="F",
    pads=None,
    extra="",
    size=1.0,
):
    """A two-pad part with a body on Fab and its reference on the silkscreen."""
    w, h = body
    pads = pads if pads is not None else [(-w / 2, 0), (w / 2, 0)]
    lines = "".join(
        f'(pad "{i}" smd rect (at {px} {py} {rot}) (size 0.8 0.9) '
        f'(layers "{side}.Cu" "{side}.Mask"))\n'
        for i, (px, py) in enumerate(pads, 1)
    )
    return f'''(footprint "t:{ref}" (layer "{side}.Cu") (at {x} {y} {rot})
      (property "Reference" "{ref}" (at {text[0]} {text[1]} {rot if angle is None else angle})
        (layer "{side}.SilkS") (effects (font (size {size} {size}) (thickness 0.15))))
      (property "Value" "v" (at 0 1.4 0)
        (layer "{side}.Fab") (effects (font (size 1 1) (thickness 0.15))))
      (fp_rect (start {-w / 2} {-h / 2}) (end {w / 2} {h / 2})
        (stroke (width 0.1) (type solid)) (layer "{side}.Fab"))
      {lines}{extra})
'''


def board(*parts, size=(40, 30), edge=None, extra=""):
    edge = edge or (
        f"(gr_rect (start 0 0) (end {size[0]} {size[1]}) (stroke (width 0.05) (type solid)) "
        '(fill no) (layer "Edge.Cuts"))'
    )
    return (
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")\n'
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (5 "F.SilkS" user) (7 "B.SilkS" user) '
        '(1 "F.Mask" user) (3 "B.Mask" user) (25 "Edge.Cuts" user) '
        '(35 "F.Fab" user) (33 "B.Fab" user))\n'
        '(net 0 "")\n' + "".join(parts) + edge + extra + ")\n"
    )


def placed(text):
    """``{ref: (box, body, side)}`` of what is printed, read back from the file."""
    return {
        p.ref: (text_box(p.ref, p.text, p.angle, p.size), p.body.box, p.side)
        for p in silk_refs._read(text).parts
        if p.text
    }


def clear(a, b, gap=0.0):
    return silk_refs._apart(a, b) > gap


def rows(path):
    out = path.with_suffix(".json")
    subprocess.run(
        [CLI, "pcb", "drc", "--format", "json", "--severity-all", "-o", str(out), str(path)],
        check=True,
        capture_output=True,
    )
    found = json.loads(out.read_text())["violations"]
    return [
        (v["type"], [i["description"] for i in v["items"]])
        for v in found
        if v["type"].startswith("silk") and any("Reference" in i["description"] for i in v["items"])
    ]


def test_a_reference_that_reads_well_stays_where_it_is():
    text = board(part("R1", 10, 10), part("R2", 20, 10))
    new, report = arrange_references(text)
    assert new == text
    assert report == {
        "mode": "arrange",
        "references": 2,
        "moved": [],
        "smaller": [],
        "left_off": [],
        "not_on_fab": [],
    }


def test_a_reference_on_a_neighbours_pad_goes_to_its_own_part():
    text = board(part("R1", 10, 10), part("R2", 10, 11.4))  # R2 is printed on R1
    new, report = arrange_references(text)
    assert report["moved"] and not report["left_off"]
    got = placed(new)
    assert clear(got["R1"][0], got["R2"][0])
    for ref, other in (("R1", "R2"), ("R2", "R1")):
        box = got[ref][0]
        assert clear(box, got["R1"][1]) and clear(box, got["R2"][1])
        assert silk_refs._apart(box, got[ref][1]) < silk_refs._apart(box, got[other][1])


def test_no_part_moves_and_nothing_else_in_the_file_changes():
    text = board(part("R1", 10, 10, rot=90), part("R2", 11.4, 10, rot=90))
    new, _ = arrange_references(text)
    assert new != text
    bare = re.compile(r'\(property "Reference" ("[^"]*") \(at [^()]*\)')
    assert bare.sub(r"\1", new) == bare.sub(r"\1", text)


def test_one_that_fits_nowhere_is_left_off_and_named():
    ring = [
        part(f"U{i}", 20 + dx, 15 + dy, body=(4, 4), pads=[(0, 0)])
        for i, (dx, dy) in enumerate(
            (
                (-4.2, 0),
                (4.2, 0),
                (0, -4.2),
                (0, 4.2),
                (-4.2, -4.2),
                (4.2, 4.2),
                (4.2, -4.2),
                (-4.2, 4.2),
            ),
            2,
        )
    ]
    text = board(part("U1", 20, 15, body=(4, 4), pads=[(0, 0)]), *ring)
    new, report = arrange_references(text)
    assert "U1" in report["left_off"]
    assert "U1" not in placed(new)
    assert '"Reference" "U1"' in new  # hidden, not deleted


def test_a_reference_is_not_put_nearer_to_another_part_of_its_kind():
    """A close row: whatever is printed, the middle of the word is nearest to its own part."""
    text = board(
        *(
            part(f"R{i}", 10 + 1.3 * i, 10, body=(0.6, 1.2), pads=[(0, -0.5), (0, 0.5)])
            for i in range(1, 9)
        )
    )
    new, report = arrange_references(text)
    got = placed(new)
    assert len(got) + len(report["left_off"]) == 8 and got
    for ref, (box, body, _) in got.items():
        middle = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2) * 2
        assert all(
            silk_refs._apart(middle, body) < silk_refs._apart(middle, b)
            for r, (_, b, _) in got.items()
            if r != ref
        )


def test_a_part_with_much_room_leaves_the_only_place_to_its_neighbour():
    a, b = (0.0, 0.0, 1.0, 1.0), (5.0, 0.0, 6.0, 1.0)
    got = silk_refs._give_out(
        {0: [(0.0, a, (0.5, 0.5), 0.0), (1.0, b, (5.5, 0.5), 0.0)], 1: [(0.0, a, (0.5, 0.5), 0.0)]},
        0.1,
    )
    assert got[1][1] == a and got[0][1] == b


@pytest.mark.parametrize("rot", [0, 90, 180, 270, 45])
@pytest.mark.parametrize("side", ["F", "B"])
def test_a_place_is_the_same_on_the_board_however_the_part_is_turned(rot, side):
    text = board(part("R1", 10, 10, rot=rot, side=side), part("R2", 10, 11.2, rot=rot, side=side))
    new, report = arrange_references(text)
    got = placed(new)
    assert report["moved"] and set(got) == {"R1", "R2"}
    for ref, (box, _, s) in got.items():
        assert s == side
        assert all(p.body.off(box) > 0 for p in silk_refs._read(new).parts), ref


def test_the_two_sides_do_not_see_each_other():
    text = board(part("R1", 10, 10), part("R2", 10, 10, side="B"))
    assert arrange_references(text)[0] == text


def test_a_hole_is_in_the_way_on_both_sides():
    pin = '(pad "9" thru_hole circle (at 0 -1.4) (size 1.6 1.6) (drill 1) (layers "*.Cu" "*.Mask"))'
    text = board(part("R1", 10, 10), part("J1", 10, 10, side="B", text=(0, 5), extra=pin))
    assert "R1" in arrange_references(text)[1]["moved"]


def test_text_stays_on_a_board_that_is_no_rectangle():
    """An L: the box of the outline has a corner where there is no board."""
    pts = [(0, 0), (40, 0), (40, 10), (12, 10), (12, 30), (0, 30)]
    edge = "".join(
        f"(gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (stroke (width 0.05) (type solid)) "
        f'(layer "Edge.Cuts"))'
        for a, b in zip(pts, [*pts[1:], pts[0]], strict=True)
    )
    text = board(part("R1", 9.5, 20, text=(4, 0)), part("R2", 30, 8.8, text=(0, 3)), edge=edge)
    new, report = arrange_references(text)
    assert sorted(report["moved"]) == ["R1", "R2"]
    got = placed(new)
    assert got["R1"][0][2] < 12 - 0.29 and got["R2"][0][3] < 10 - 0.29


def test_a_cutout_and_a_round_board_are_edges_too():
    edge = (
        "(gr_circle (center 10 10) (end 20 10) "
        '(stroke (width 0.05) (type solid)) (fill no) (layer "Edge.Cuts"))'
        "(gr_circle (center 10 8) (end 11 8) "
        '(stroke (width 0.05) (type solid)) (fill no) (layer "Edge.Cuts"))'
    )
    new, report = arrange_references(
        board(part("R1", 10, 10.4, text=(0, -2.4)), part("R2", 17.8, 10, text=(1.5, 0)), edge=edge)
    )
    assert sorted(report["moved"]) == ["R1", "R2"]
    for box, _, _ in placed(new).values():
        for x in (box[0], box[2]):
            for y in (box[1], box[3]):
                assert ((x - 10) ** 2 + (y - 10) ** 2) ** 0.5 < 9.71
        assert silk_refs._apart(box, (10, 8, 10, 8)) > 1.29


def test_a_pin_label_is_in_the_way_whichever_way_it_is_justified():
    label = (
        '(gr_text "SUPPLY" (at 7 8.6 0) (layer "F.SilkS") '
        "(effects (font (size 1 1) (thickness 0.15)) "
        "(justify left)))"
    )
    text = board(part("R1", 10, 10), extra=label)
    assert arrange_references(text)[1]["moved"] == ["R1"]
    assert arrange_references(text.replace("(justify left)", "(justify right)"))[1]["moved"] == []


def test_the_shapes_of_a_custom_pad_count():
    tab = (
        '(pad "9" smd custom (at 0 0) (size 0.5 0.5) (layers "F.Cu" "F.Mask") '
        "(options (clearance outline) (anchor rect)) "
        "(primitives (gr_poly (pts (xy -1 -2) (xy 1 -2) (xy 1 0) (xy -1 0)) (width 0) (fill yes))))"
    )
    assert arrange_references(board(part("R1", 10, 10, extra=tab)))[1]["moved"] == ["R1"]


FILL = "(stroke (width 0) (type solid)) (fill yes)"


@pytest.mark.parametrize(
    "drawing",
    [
        f'(gr_rect (start 5 2) (end 15 18) {FILL} (layer "F.SilkS"))',
        f'(gr_rect (start 7 6) (end 13 8.8) {FILL} (layer "F.Mask"))',
        f'(gr_curve (pts (xy 6 8.6) (xy 8 8.6) (xy 12 8.6) (xy 14 8.6)) {FILL} (layer "F.SilkS"))',
        '(gr_text_box "NOTE" (start 6 6) (end 14 9) (layer "F.SilkS") (effects (font (size 1 1))))',
    ],
    ids=["filled", "mask", "curve", "text box"],
)
def test_whatever_is_drawn_there_is_in_the_way(drawing):
    _, report = arrange_references(board(part("R1", 10, 10), extra=drawing))
    assert "R1" in report["moved"] + report["left_off"]


def test_a_curved_edge_and_a_rounded_corner_are_edges():
    line = "(stroke (width 0.05) (type solid))"
    curve = (
        f'(gr_curve (pts (xy 0 0) (xy 13 9) (xy 27 9) (xy 40 0)) {line} (layer "Edge.Cuts"))'
        f'(gr_line (start 40 0) (end 40 30) {line} (layer "Edge.Cuts"))'
        f'(gr_line (start 40 30) (end 0 30) {line} (layer "Edge.Cuts"))'
        f'(gr_line (start 0 30) (end 0 0) {line} (layer "Edge.Cuts"))'
    )
    assert arrange_references(board(part("R1", 20, 8), edge=curve))[1]["moved"] == ["R1"]
    corner = f'(gr_rect (start 0 0) (end 40 30) (radius 5) {line} (fill no) (layer "Edge.Cuts"))'
    assert arrange_references(board(part("R1", 2.5, 2.6), edge=corner))[1]["moved"] == ["R1"]


def test_an_outline_drawn_twice_is_one_outline():
    edge = (
        "(gr_rect (start 0 0) (end 40 30) (stroke (width 0.05) (type solid)) (fill no) "
        '(layer "Edge.Cuts"))'
    )
    assert arrange_references(board(part("R1", 10, 10), edge=edge * 2))[1]["left_off"] == []


def test_the_solder_mask_opening_and_the_flare_of_a_pad_count():
    fiducial = (
        '(pad "9" smd circle (at 0 -3.1) (size 1 1) (layers "F.Cu" "F.Mask") '
        "(solder_mask_margin 1))"
    )
    flared = (
        '(pad "9" smd trapezoid (at 0 -2.9) (size 2 2) (rect_delta 0 1.4) (layers "F.Cu" "F.Mask"))'
    )
    assert arrange_references(board(part("R1", 10, 10, extra=fiducial)))[1]["moved"] == ["R1"]
    aside = part("R1", 10, 10, extra=flared, text=(2.3, -2.2))
    assert arrange_references(board(aside))[1]["moved"] == ["R1"]


def test_a_reference_that_starts_at_its_anchor_is_read_and_written_by_its_middle():
    """The ESP32-WROOM and Pico footprints: their reference is left justified."""
    left = part("MOD1", 10, 10).replace(
        "(thickness 0.15))))", "(thickness 0.15)) (justify left)))", 1
    )
    beside = part("C1", 13, 8.6, text=(0, 4))
    assert arrange_references(board(left))[0] == board(left)
    new, report = arrange_references(board(left, beside))
    assert "MOD1" in report["moved"] and "justify" not in new
    back = part("MOD1", 10, 10, side="B").replace(
        "(thickness 0.15))))", "(thickness 0.15)) (justify left mirror)))", 1
    )
    new, _ = arrange_references(board(back, part("C1", 7, 8.6, side="B", text=(0, 4))))
    assert "(justify mirror)" in new and "left" not in new


@pytest.mark.parametrize("mode", ["arrange", "none"])
def test_a_text_that_reads_like_a_footprint_shifts_no_edit(mode):
    """KiCad's Reverb_BTDR-1V is described as "(footprint from http://..."."""
    first = part("U1", 30, 20, extra='(descr "Reverb (footprint from x)")')
    text = board(first, part("R1", 10, 10), part("R2", 10, 11.4), part("R3", 20, 25))
    new, report = arrange_references(text, mode)
    if mode == "none":
        assert not placed(new) and new.count("(hide yes)") == 4
    else:
        same = {r: box for r, (box, _, _) in placed(text).items()}
        assert {r for r, (box, _, _) in placed(new).items() if box != same[r]} == set(
            report["moved"]
        )


def test_a_slanted_part_is_as_large_as_it_is():
    """The box round a long part at 45 degrees reaches far from it, to where another one is."""
    long = part("J1", 20, 15, body=(16, 2.5), rot=45, text=(0, -9.6), angle=0)
    new, _ = arrange_references(board(long, part("R1", 20, 6.36, text=(0, 2.5))))
    bodies = {p.ref: p.body for p in silk_refs._read(new).parts}
    got = placed(new)
    assert set(got) == {"J1", "R1"}
    for ref, (box, _, _) in got.items():
        assert bodies[ref].off(box) == min(b.off(box) for b in bodies.values())


def test_no_text_under_a_part_that_stands_on_the_same_point():
    big = part("U1", 20, 15, body=(14, 14), text=(0, -8))
    _, report = arrange_references(board(big, part("C1", 20, 15)))
    assert report["left_off"] == ["C1"]


def test_a_part_whose_reference_is_on_the_other_side_still_covers_its_own():
    big = part("U1", 20, 15, body=(14, 14), text=(0, -8)).replace("F.SilkS", "B.SilkS")
    _, report = arrange_references(board(big, part("R1", 20, 19)))
    assert report["left_off"] == ["R1"]


def test_a_label_with_no_part_is_in_the_way():
    bare = (
        '(footprint "t:rev" (layer "F.Cu") (at 10 8.45) (property "Reference" "REV1" (at 0 0 0) '
        '(layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15)))))'
    )
    assert arrange_references(board(part("R1", 10, 10), bare))[1]["moved"] == ["R1"]


@pytest.mark.parametrize("ref", ["jp1", "ЖШЩ1", "电阻1"])
def test_a_reference_in_other_letters_keeps_off_its_own_pad(ref):
    down = -1.23 if ref == "jp1" else 0
    aside = 0 if ref == "jp1" else 3.2
    text = board(part(ref, 10, 10, text=(aside, down)))
    assert arrange_references(text)[1]["moved"] == [ref]


def test_wide_and_knocked_out_text():
    wide = [
        part(f"LED1{i}", 10 + 6.2 * i, 10).replace("(size 1.0 1.0)", "(size 1 1.6)") for i in (0, 1)
    ]
    new, report = arrange_references(board(*wide))
    assert report["moved"] and not report["left_off"] and "(size 1 1.6)" in new
    text = board(part("R1", 10, 10)).replace('(layer "F.SilkS")', '(layer "F.SilkS" knockout)')
    assert '(layer "F.SilkS" knockout) (hide yes)' in arrange_references(text, "none")[0]


def test_one_that_no_layer_names_is_said_so():
    named = '(fp_text user "${REFERENCE}" (at 0 0 0) (layer "F.Fab") (effects (font (size 1 1))))'
    text = board(part("R1", 10, 10, extra=named), part("JP1", 20, 10))
    _, report = arrange_references(text, "none")
    assert report["left_off"] == ["R1", "JP1"] and report["not_on_fab"] == ["JP1"]
    said = silk_refs._warnings({**report, "mode": "arrange"})
    assert "but for JP1: named on no layer" in said[0]


def test_after_parts_have_moved_the_references_are_arranged_again(tmp_path):
    """The routing feedback moves parts of a board that is written already."""
    ring = [part(f"R{i}", 10 + 2.7 * (i % 3), 10 + 1.45 * (i // 3)) for i in range(9)]
    path, spec = tmp_path / "b.kicad_pcb", parse_board_spec({"silk_references": "arrange"})
    warnings: list[str] = ["something else"]
    text, result = silk_refs.references_for(spec, board(*ring), warnings)
    left = result["silk_references"]["left_off"]
    moved = set(result["silk_references"]["moved"])
    assert left and len(warnings) == 2
    for i, old in enumerate(silk_refs._read(text).parts):  # apart, so that all have room
        x, y = old.at[:2]
        text = text.replace(
            f"(at {x:g} {y:g} 0)", f"(at {6 + 9 * (i % 3)} {6 + 8 * (i // 3)} 0)", 1
        )
    path.write_text(text)
    result["warnings"] = warnings
    silk_refs.references_again(path, spec, result)
    assert result["silk_references"]["left_off"] == [] and result["warnings"] == ["something else"]
    assert moved and moved <= set(result["silk_references"]["moved"])
    assert len(placed(path.read_text())) == 9


@pytest.mark.parametrize("accepted", [True, False])
def test_the_build_arranges_again_when_the_routing_feedback_moved_parts(
    accepted, tmp_path, monkeypatch
):
    """And before the silk ladder, which judges the board that is shipped."""
    calls = []

    def feedback(*_, report, **__):
        report["route_feedback"] = {"accepted": accepted}

    monkeypatch.setattr(silk_refs, "references_again", lambda *a: calls.append(a))
    monkeypatch.setattr(stages, "_maybe_route_feedback", feedback)
    monkeypatch.setattr(stages, "_stamp_recipe_gate_escapes", lambda *a, **k: 0)
    monkeypatch.setattr(stages, "_maybe_silk_ladder", lambda *a, **k: calls.append("ladder"))
    path, result = tmp_path / "b.kicad_pcb", {}
    path.write_text(board(part("R1", 10, 10)))
    stages._stamp_recipes_reporting_skips(
        SimpleNamespace(
            route_feedback=None,
            place_board=True,
            via_in_pad_fanout=None,
            gate_escape=None,
            silk_ladder=True,
        ),
        SimpleNamespace(board="the board"),
        path,
        _RecipePlan(report={}),
        result,
    )
    assert calls == [*([(path, "the board", result)] if accepted else []), "ladder"]


@needs_cli
@pytest.mark.parametrize("quote", ['"', ""])
def test_a_reference_written_as_kicad_7_did_is_one(quote, tmp_path):
    new = part("R1", 10, 10)
    a = new.index('(property "Reference"')
    old = new[:a] + new[a:].replace(
        'property "Reference" "R1"', f"fp_text reference {quote}R1{quote}"
    )
    old = old.replace('(layer "F.SilkS")', f"(layer {quote}F.SilkS{quote})", 1)
    old = old.replace("(at 0 -1.4 0)", "(at 0 -1.4 unlocked)", 1)
    assert "unlocked" in old
    assert "fp_text reference" in old
    text = board(old, part("U1", 10, 8.6, text=(0, 4)))
    got, report = arrange_references(text)
    path = tmp_path / "b.kicad_pcb"
    path.write_text(got)
    assert "R1" in report["moved"] and rows(path) == []
    off, report = arrange_references(text, "none")
    assert sorted(report["left_off"]) == ["R1", "U1"] and off.count("(hide yes)") == 2
    assert not placed(off)


def test_text_is_made_smaller_only_for_want_of_a_place_and_not_under_the_fabs_minimum():
    wall = [
        part(f"U{i}", 20, y, body=(12, 4), pads=[(0, 0)], text=(8, 0))
        for i, y in ((1, 12.3), (2, 17.7))
    ]
    text = board(part("R1", 20, 15, body=(1.6, 0.4), text=(0, 0), pads=[(0, 0)]), *wall)
    big = arrange_references(text, min_height_mm=1.0)[1]
    small = arrange_references(text, min_height_mm=0.8)
    assert "R1" in big["left_off"]
    assert small[1]["smaller"] == ["R1"]
    assert "(size 0.8 0.8)" in small[0]


def test_text_under_the_fabs_minimum_is_made_as_high_as_it_asks():
    new, report = arrange_references(board(part("R1", 10, 10, size=0.6)))
    assert report["moved"] == ["R1"] and report["smaller"] == []
    assert "(size 1 1) (thickness 0.15)" in new.split('"Reference"')[1].split("property")[0]


def test_none_leaves_every_reference_off_and_keeps_the_rest():
    mark = '(fp_line (start -1 -1) (end 1 -1) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))'
    text = board(part("R1", 10, 10, extra=mark), part("R2", 20, 10))
    new, report = arrange_references(text, "none")
    assert report["left_off"] == ["R1", "R2"] and not placed(new)
    assert new.count("(hide yes)") == 2 and mark in new
    assert arrange_references(new, "none")[1]["references"] == 0


def _block(n):
    """``n`` by ``n`` parts with no room between them, all but the outer ones walled in."""
    return board(
        *(
            part(f"U{n * i + j}", 6 + 2.1 * i, 6 + 2.1 * j, body=(2, 2), pads=[(0, 0)], text=(0, 0))
            for i in range(n)
            for j in range(n)
        )
    )


def test_auto_prints_what_fits_unless_most_do_not():
    text = _block(3)
    _, arranged = arrange_references(text)
    new, report = arrange_references(text, "auto")
    assert 0 < len(arranged["left_off"]) < 5 and report["left_off"] == arranged["left_off"]
    assert report["fit"] == 9 - len(report["left_off"]) == len(placed(new))
    full = _block(8)
    assert placed(arrange_references(full)[0])
    new, report = arrange_references(full, "auto")
    assert not placed(new) and len(report["left_off"]) == 64 and 0 < report["fit"] < 32


def test_the_same_board_gives_the_same_file_and_a_second_pass_changes_nothing():
    text = board(*(part(f"C{i}", 10 + 1.9 * (i % 4), 10 + 1.5 * (i // 4)) for i in range(12)))
    once = arrange_references(text)
    assert once == arrange_references(text)
    assert arrange_references(once[0])[1]["moved"] == []


def test_a_mode_nobody_knows_is_refused():
    with pytest.raises(ValueError, match="library, arrange, auto, none"):
        parse_board_spec({"silk_references": "off"})
    with pytest.raises(ValueError, match="not one of"):
        arrange_references(board(), "off")
    assert parse_board_spec({}).silk_references == BoardSpec().silk_references == "auto"


def _spec(**board_keys):
    def two(ref, x, y):
        return {
            "ref": ref,
            "value": "10k",
            "footprint": "Resistor_SMD:R_0603_1608Metric",
            "symbol": "Device:R",
            "at_mm": [x, y],
        }

    return {
        "parts": [two("R1", 10, 10), two("R2", 10, 11.6), two("R3", 13.2, 10)],
        "nets": [
            {"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
            {"name": "C", "nodes": [["R3", "2"]]},
            {"name": "B", "nodes": [["R1", "2"], ["R2", "2"], ["R3", "1"]]},
        ],
        "board": {"size_mm": [30, 20], "fab_profile": "jlcpcb_2layer", **board_keys},
    }


def test_a_build_without_the_key_arranges_the_references(tmp_path):
    auto, library = {"silk_references": "auto"}, {"silk_references": "library"}
    files = {}
    for name, keys in {"none": {}, "auto": auto, "library": library}.items():
        path = tmp_path / name / "b.kicad_pcb"
        path.parent.mkdir()
        result = build_pcb(_spec(**keys), path, place_board=False)
        files[name] = path.read_bytes()
        assert ("silk_references" in result) is (name != "library")
    assert files["none"] == files["auto"] != files["library"]


def test_a_line_is_passed_over_only_where_it_is_far_enough():
    """The quick look at a line may not differ from the distance it saves working out."""
    rng, box, passed = random.Random(3), (0.0, 0.0, 3.0, 1.2), 0
    for _ in range(4000):
        a, b = ((rng.uniform(-4, 7), rng.uniform(-4, 5)) for _ in range(2))
        far = rng.choice([0.1, 0.3, 1.0])
        if _beyond(a, b, box, far):
            passed += 1
            assert _line_to_box(a, b, box) >= far - 1e-12
    assert passed > 500


def test_a_spec_with_no_board_block_has_the_same_default(tmp_path):
    """Review of #1208: it kept the library's places, and nothing said so."""
    spec = _spec()
    del spec["board"]
    said = build_pcb(spec, tmp_path / "a.kicad_pcb", place_board=False)["silk_references"]
    assert said["mode"] == "auto" and said["moved"]
    spec["board"] = {}
    empty = build_pcb(spec, tmp_path / "b.kicad_pcb", place_board=False)
    assert empty["silk_references"] == said


@needs_cli
def test_a_built_board_has_no_row_with_a_reference(tmp_path):
    """KiCad's own check, with the one for text on pads that a project switches off."""
    for mode, faults in (("library", True), ("arrange", False)):
        result = build_project(
            _spec(silk_references=mode),
            out_dir=str(tmp_path / mode),
            project_name="b",
            schematic=False,
            place_board=False,
        )
        pro = tmp_path / mode / "b.kicad_pro"
        settings = json.loads(pro.read_text())
        settings["board"]["design_settings"]["rule_severities"]["silk_over_copper"] = "warning"
        pro.write_text(json.dumps(settings))
        assert bool(rows(tmp_path / mode / "b.kicad_pcb")) is faults
        assert ("silk_references" in result) is not faults
    assert result["silk_references"]["left_off"] == []


@pytest.mark.parametrize("mode", ["library", "arrange", "none"])
def test_a_build_prints_a_reference_that_is_tiny_in_the_library(mode, tmp_path, monkeypatch):
    """Second review of #1202: the hold for the fab's stroke hides text under 0.6 mm, and ran
    before the references were arranged: such a part was on neither the board nor the report."""
    emit = board_emit._pcb_footprint_lines

    def tiny(*, lines, **kw):
        got = emit(lines=lines, **kw)
        for i, block in enumerate(lines):
            at = block.find('(property "Reference" "R1"')
            if at >= 0:
                small = re.sub(r"\(size [^()]*\)", "(size 0.5 0.5)", block[at:], count=1)
                lines[i] = block[:at] + small
        return got

    monkeypatch.setattr(board_emit, "_pcb_footprint_lines", tiny)
    out = tmp_path / "t.kicad_pcb"
    result = build_pcb(_spec(silk_references=mode), out, place_board=False)
    hidden = [w for w in result.get("warnings", ()) if "'R1' of R1" in w]
    if mode == "library":
        assert hidden
        return
    report = result["silk_references"]
    assert not hidden and report["references"] == 3
    assert report["left_off"] == ([] if mode == "arrange" else ["R1", "R2", "R3"])
    assert ("R1" in placed(out.read_text())) is (mode == "arrange")


def test_a_build_names_what_it_left_off(tmp_path):
    spec = _spec(silk_references="arrange")
    for i, (x, y) in enumerate(
        (
            (10, 8.6),
            (6.8, 10),
            (6.8, 11.6),
            (13.2, 11.6),
            (10, 13.2),
            (13.2, 8.6),
            (6.8, 8.6),
            (6.8, 13.2),
            (13.2, 13.2),
        ),
        4,
    ):
        spec["parts"].append({**spec["parts"][0], "ref": f"R{i}", "at_mm": [x, y]})
        spec["nets"].append({"name": f"N{i}", "nodes": [[f"R{i}", "1"]]})
    result = build_pcb(spec, tmp_path / "c.kicad_pcb", place_board=False)
    left = result["silk_references"]["left_off"]
    assert left
    said = [w for w in result["warnings"] if w.startswith("silkscreen: ")]
    assert len(said) == 1 and all(ref in said[0] for ref in left)
