"""#915 — a PWR_FLAG stands on its own piece of its net, and shares another mark's anchor only
when the net has no room."""
from __future__ import annotations

import json
import re
from dataclasses import replace

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, sheet_text
from silkrein.schematic.authoring.rule_layout import flags as rule_flags
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.sch.bbox_touch import overlap_area
from silkrein.schematic.authoring.sch.label_geometry import bboxes_for_power_symbol_rotations
from silkrein.schematic.authoring.sch_gd.flag_own_place import (
    REACH_MM,
    callout_boxes,
    place_flag,
    place_named_flag,
    ridden_glyph,
    shares_a_label,
)
from silkrein.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from silkrein.schematic.authoring.sch_gd.ship_guard import shipped_diag_lex
from silkrein.schematic.authoring.sch_gd.verification import golden

A = (100.33, 100.33)
FLAG = "power:PWR_FLAG"
SYMBOL = re.compile(r'\(lib_id "(power:[^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) \d+\)')
LABEL = re.compile(r'\((?:global_|hierarchical_)?label "[^"]+"(?:\s*\(shape \w+\))?\s*'
                   r"\(at ([-\d.]+) ([-\d.]+)")


def _geometry(wires=(), symbols=(), labels=()):
    return Geometry(wires=list(wires), power_symbols=list(symbols), labels=list(labels))


def _apart(p, q):
    return abs(p[0] - q[0]) + abs(p[1] - q[1])


def _rail(at=A):
    return PowerSym(at=at, net="+3V3", sym_at=at, outward=(0.0, -1.0))


def _place(ps, geometry, **kw):
    kw.setdefault("moved", [])
    return place_flag(ps, "power:+3V3", A, 0, {}, None, geometry, **kw)


def _shared(text):
    """The flags of a sheet that sit on the anchor of another symbol or of a label."""
    symbols = [(lib, (float(x), float(y))) for lib, x, y in SYMBOL.findall(text)]
    marks = [at for lib, at in symbols if lib != FLAG]
    marks += [(float(x), float(y)) for x, y in LABEL.findall(text)]
    return [at for lib, at in symbols if lib == FLAG and any(_apart(at, m) < 0.01 for m in marks)]


# --- the search engine -----------------------------------------------------------
def test_a_flag_with_room_leaves_the_anchor_of_its_glyph():
    ps, moved = _rail(), []
    at, _rot, stub = _place(ps, _geometry(symbols=[ps]), moved=moved)
    assert stub == [A, at]
    assert 0 < _apart(at, A) <= REACH_MM
    assert len(moved) == 1


def test_a_wire_end_of_the_net_needs_no_new_wire():
    ps, end = _rail(), (A[0] + 5.08, A[1])
    beside = WireSeg(a=(A[0] - 1.27, A[1] - 5.08), b=(A[0] - 1.27, A[1] + 5.08), net="SIG")
    geometry = _geometry([WireSeg(a=A, b=end, net="+3V3"), beside], [ps])
    assert _place(ps, geometry, points=[A, end]) == (end, 0, [])


def test_a_flag_does_not_walk_out_of_reach():
    ps, end = _rail(), (A[0] + REACH_MM + 1.27, A[1])
    geometry = _geometry([WireSeg(a=A, b=end, net="+3V3")], [ps])
    at, _rot, _stub = _place(ps, geometry, points=[A, end])
    assert at != end
    assert _apart(at, A) <= REACH_MM


def test_a_net_with_no_room_keeps_the_shared_anchor():
    """A field text covers all that is in reach."""
    ps = _rail()
    wall = [(A[0] - 20, A[1] - 20, A[0] + 20, A[1] + 20)]
    at, _rot, stub = _place(ps, _geometry(symbols=[ps]), fields=lambda: wall)
    assert (at, stub) == (A, [])


def test_with_no_room_at_its_own_glyph_the_flag_stands_beside_another():
    ps, far = _rail(), (180.34, 100.33)
    wall = [(A[0] - 20, A[1] - 20, A[0] + 20, A[1] + 20)]
    at, _rot, _stub = _place(ps, _geometry(symbols=[ps, _rail(far)]), fields=lambda: wall)
    assert 0 < _apart(at, far) <= REACH_MM


def test_a_flag_does_not_touch_a_wire_of_another_net():
    """max38641: a diamond whose corner met the switch node's wire read as joined to it."""
    ps, end = _rail(), (A[0] + 5.08, A[1])
    wires = [WireSeg(a=A, b=end, net="+3V3")]
    at, rot, _stub = _place(ps, _geometry(wires, [ps]), points=[A, end])
    assert (at, rot) == (end, 0)
    corner = bboxes_for_power_symbol_rotations("+3V3", end, lib_id=FLAG)[0][2]
    beside = WireSeg(a=(corner, A[1] - 5.08), b=(corner, A[1] - 1.27), net="SW")
    assert _place(ps, _geometry([*wires, beside], [ps]), points=[A, end])[:2] != (end, 0)


def test_a_flag_stays_off_titles_and_notes():
    """diff_pair_mirror: the flag stood in the title strip of its group."""
    ps, end = _rail(), (A[0] + 5.08, A[1])
    geometry = _geometry([WireSeg(a=A, b=end, net="+3V3")], [ps])
    title = f'(text_box "driver" (at {A[0] - 9} {A[1] - 6}) (size 24 4))'
    note = f'(text "read me" (at {end[0]} {end[1] - 2} 0) (effects (font (size 1.27 1.27))))'
    for element in (title, note):
        assert _place(ps, geometry, points=[A, end])[:2] == (end, 0)
        boxes = callout_boxes([element])
        at, rot, _stub = _place(ps, geometry, points=[A, end], callouts=boxes)
        flag = bboxes_for_power_symbol_rotations("+3V3", at, lib_id=FLAG)[rot]
        assert overlap_area(flag, boxes[0]) == 0
        assert (at, rot) != (end, 0)


def test_a_turned_note_keeps_its_own_box():
    """A note turned a quarter turn runs along Y: its box is tall, not wide."""
    def box(turn):
        text = f'(text "read me first" (at 100 100 {turn}) (effects (font (size 1.27 1.27))))'
        x0, y0, x1, y1 = callout_boxes([text])[0]
        return x1 - x0, y1 - y0
    (w0, h0), (w90, h90) = box(0), box(90)
    assert w0 > h0 and h90 > w90
    assert (round(w90, 3), round(h90, 3)) == (round(h0, 3), round(w0, 3))


def test_the_guard_reads_no_worse_sheet_for_a_moved_flag():
    """The selector's last check reads the sheet as shipped, so a flag drawn onto something
    changes the pick, not just the flag."""
    for name in ("diff_pair_mirror", "max38641"):
        combo = json.loads((golden.GOLDEN_DIR / f"{name}.combo.json").read_text())["combo"]
        assert shipped_diag_lex(golden.load_spec(name), combo)[:2] == (0, 0), name


def test_a_flag_that_names_nothing_leaves_the_label():
    ps = PowerSym(at=A, net="VIN_LIN", sym_at=A, outward=(-1.0, 0.0), lib=FLAG)
    geometry = _geometry(symbols=[ps], labels=[LabelGlyph(at=A, net="VIN_LIN")])
    assert shares_a_label(ps, A, geometry)
    at, _rot, stub = place_named_flag(ps, A, 0, {}, None, geometry, points=[], moved=[])
    assert stub == [A, at]
    assert at != A


def test_a_flag_handed_to_another_glyph_counts_as_sharing_its_anchor():
    carrier = _rail((120.65, 100.33))
    ps = replace(_rail(), flag_at=carrier.sym_at, flag_stub=[carrier.sym_at])
    geometry = _geometry(symbols=[ps, carrier])
    got, alone = ridden_glyph(ps, geometry)
    assert got is carrier
    assert [q.flag_at for q in alone.power_symbols] == [None, None]
    assert ps.flag_at == carrier.sym_at, "the drawing itself is not touched"
    own = replace(_rail(), flag_at=(105.41, 100.33), flag_stub=[A, (105.41, 100.33)])
    assert ridden_glyph(own, _geometry(symbols=[own, carrier]))[0] is None


#: Recorded before this change and not re-recorded with it: their project symbols are not here.
_NOT_RERECORDED = {"bq25622", "ltm4644", "tps25810"}


def test_no_recorded_sheet_has_a_flag_on_another_mark():
    sheets = [p for p in golden.GOLDEN_DIR.glob("*.canon.sch")
              if p.name.split(".")[0] not in _NOT_RERECORDED]
    assert len(sheets) > 80
    assert {p.name: got for p in sheets if (got := _shared(p.read_text()))} == {}


# --- the rule layout --------------------------------------------------------------
@pytest.fixture(scope="module")
def _kicad():
    try:
        cli = KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Device:R" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")
    return cli


@pytest.mark.parametrize("name", ["vref_caps", "ne555_astable", "opamp_inverting"])
def test_the_rule_layout_gives_every_flag_its_own_place(name, _kicad, tmp_path):
    sheet = tmp_path / f"{name}.kicad_sch"
    sheet.write_text(sheet_text(draw(golden.load_spec(name)).drawing))
    text = sheet.read_text()
    assert FLAG in text
    assert _shared(text) == []
    found = [v["type"] for page in _kicad.erc(sheet).report["sheets"] for v in page["violations"]]
    assert not {"power_pin_not_driven", "pin_not_connected", "pin_to_pin"} & set(found), found


def test_a_rule_drawn_net_with_no_other_room_keeps_the_symbols_node(_kicad, monkeypatch):
    d = draw(golden.load_spec("vref_caps")).drawing
    nodes = {g[1] for g in d.powers if g[0] == "GND"}
    room = rule_flags._room
    p, q, _rot = rule_flags.flag_spot(d, "GND", Scene(d))
    assert q not in nodes
    monkeypatch.setattr(rule_flags, "_room", lambda *a: a[-1][1] in nodes and room(*a))
    p, q, _rot = rule_flags.flag_spot(d, "GND", Scene(d))
    assert p == q
    assert q in nodes
