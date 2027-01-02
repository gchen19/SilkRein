"""#915 — a PWR_FLAG stands on its own piece of its net, and shares another mark's anchor only
when the net has no room."""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import replace

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, sheet_text
from silkrein.schematic.authoring.rule_layout import flags as rule_flags
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.sch.bbox_touch import overlap_area
from silkrein.schematic.authoring.sch.label_geometry import bboxes_for_power_symbol_rotations
from silkrein.schematic.authoring.sch_gd import serialize_emit
from silkrein.schematic.authoring.sch_gd.flag_own_place import (
    REACH_MM,
    callout_boxes,
    place_flag,
    place_named_flag,
    ridden_glyph,
    shares_a_label,
)
from silkrein.schematic.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from silkrein.schematic.authoring.sch_gd.serialize import serialize
from silkrein.schematic.authoring.sch_gd.ship_guard import shipped_diag_lex
from silkrein.schematic.authoring.sch_gd.verification import golden

A = (100.33, 100.33)
FLAG = "power:PWR_FLAG"
SYMBOL = re.compile(r'\(lib_id "(power:[^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) \d+\)')
WIRE = re.compile(r"\(wire\s+\(pts\s+\(xy ([-\d.]+) ([-\d.]+)\) \(xy ([-\d.]+) ([-\d.]+)\)")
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
    kw.setdefault("drawn", [])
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
    at, _rot, stub = place_named_flag(ps, A, 0, {}, None, geometry, points=[], moved=[], drawn=[])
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


def _box(x0, y0, x1, y1):
    return (A[0] + x0, A[1] + y0, A[0] + x1, A[1] + y1)


#: Texts that leave the +5V flag at ``A`` one place, 5.08 mm to the right, and the +3V3 flag
#: 2.54 mm right of and 5.08 mm above ``A`` one place in reach: 5.08 mm down, on that wire.
_WALLS = [
    _box(-9, -1, -1.5, 1), _box(-1, 1.5, 1, 9), _box(3.95, -1.2, 4.9, -0.3),
    _box(-9, -9, 1.2, -4.3), _box(4, -9, 14, -4.3), _box(1.3, -2.3, 2.3, -1.3),
]


def _two_nets():
    second, spare = (A[0] + 2.54, A[1] - 5.08), (A[0] + 2.54, A[1] - 30.48)
    symbols = [PowerSym(at=at, net=net, sym_at=at, outward=(0.0, -1.0))
               for net, at in (("+5V", A), ("+3V3", second), ("+3V3", spare))]
    return _geometry(symbols=symbols), second, spare


def test_the_stub_of_one_flag_is_an_obstacle_for_the_next():
    """The second flag's cheapest stub ends on the wire just drawn for the first."""
    geometry, second, spare = _two_nets()
    first, ps, _ = geometry.power_symbols
    kw = {"moved": [], "drawn": [], "fields": lambda: _WALLS}
    wire = [A, (A[0] + 5.08, A[1])]
    assert place_flag(first, "power:+5V", A, 0, {}, None, geometry, **kw)[2] == wire
    assert [(w.a, w.b, w.net) for w in kw["drawn"]] == [(*wire, "+5V")]

    onto = (second[0], round(second[1] + 5.08, 4))
    blind = place_flag(ps, "power:+3V3", second, 0, {}, None, geometry,
                       **{**kw, "moved": list(kw["moved"]), "drawn": []})
    assert blind[2] == [second, onto], "the place this test is about is no longer the cheapest"
    at, _rot, stub = place_flag(ps, "power:+3V3", second, 0, {}, None, geometry, **kw)
    assert 0 < _apart(at, spare) <= REACH_MM
    assert not _touch(stub, wire)
    assert [w.net for w in kw["drawn"]] == ["+5V", "+3V3"]


def test_the_stub_of_a_named_flag_is_an_obstacle_too():
    geometry = _two_nets()[0]
    first = replace(geometry.power_symbols[0], lib=FLAG)
    named = replace(geometry, power_symbols=[first, *geometry.power_symbols[1:]],
                    labels=[LabelGlyph(at=A, net="+5V")])
    kw = {"points": [], "moved": [], "drawn": []}
    _at, _rot, stub = place_named_flag(first, A, 0, {}, None, named, **kw)
    assert [[w.a, w.b] for w in kw["drawn"]] == [stub]


def test_the_emitter_shows_each_flag_the_stubs_drawn_before_it(monkeypatch):
    """One list for the whole sheet, grown by every flag that brings a wire."""
    seen = []

    def spy(*args, drawn, **kw):
        before = len(drawn)
        got = place_flag(*args, drawn=drawn, **kw)
        seen.append((id(drawn), before, len(drawn), bool(got[2])))
        return got

    monkeypatch.setattr(serialize_emit, "place_flag", spy)
    combo = json.loads((golden.GOLDEN_DIR / "mosfet_gate_drive.combo.json").read_text())["combo"]
    golden.emit_fixed("mosfet_gate_drive", combo)
    runs = [r for r in seen if r[0] == seen[-1][0]]
    assert sum(r[3] for r in runs) >= 2, "the sheet no longer draws two stubs"
    assert [r[2] - r[1] for r in runs] == [int(r[3]) for r in runs]
    assert [r[1] for r in runs[1:]] == [r[2] for r in runs[:-1]]


#: Its record did not move with this change, and its project symbol is not here.
_NOT_RERECORDED = {"bq25622"}


def test_no_recorded_sheet_has_a_flag_on_another_mark():
    sheets = [p for p in golden.GOLDEN_DIR.glob("*.canon.sch")
              if p.name.split(".")[0] not in _NOT_RERECORDED]
    assert len(sheets) > 80
    assert {p.name: got for p in sheets if (got := _shared(p.read_text()))} == {}


def _touch(s, t):
    """Do two axis-aligned wires share a point?"""
    return all(max(min(s[0][i], s[1][i]), min(t[0][i], t[1][i])) - 0.01
               <= min(max(s[0][i], s[1][i]), max(t[0][i], t[1][i])) for i in (0, 1))


def _flag_wires_touched(text):
    """``(flag, wire, other wire)`` where the last wire before a flag meets a wire anywhere
    but at its far end. A wire of the net itself may join it there; no other wire may."""
    wires = [((float(a), float(b)), (float(c), float(d))) for a, b, c, d in WIRE.findall(text)]
    out = []
    for lib, x, y in SYMBOL.findall(text):
        at = (float(x), float(y))
        ends = [w for w in wires if min(_apart(at, w[0]), _apart(at, w[1])) < 0.01]
        if lib != FLAG or len(ends) != 1:
            continue                        # on a corner of its net: no wire of its own
        wire = ends[0]
        far = max(wire, key=lambda p: _apart(p, at))
        out += [(at, wire, other) for other in wires if other is not wire
                and _touch(wire, other) and not _touch((far, far), other)]
    return out


def test_no_recorded_sheet_has_a_flag_wire_on_another_wire():
    crossed = """(wire (pts (xy 0 0) (xy 5.08 0))) (wire (pts (xy 2.54 -5.08) (xy 2.54 0)))
        (symbol (lib_id "power:PWR_FLAG") (at 5.08 0 270))"""
    assert len(_flag_wires_touched(crossed)) == 1, "the scan sees a stub that ends on a wire"
    sheets = {p.name: p.read_text() for p in golden.GOLDEN_DIR.glob("*.canon.sch")}
    assert sum(FLAG in text and bool(WIRE.search(text)) for text in sheets.values()) > 60
    assert {n: got for n, text in sheets.items() if (got := _flag_wires_touched(text))} == {}


DOT = re.compile(r"\(junction\s+\(at ([-\d.]+) ([-\d.]+)\)")


def _dots(text):
    """``(joints of two or more wire ends and a supply symbol or flag that have no dot, dots
    drawn twice)`` of a sheet."""
    wires = {frozenset([(float(a), float(b)), (float(c), float(d))])
             for a, b, c, d in WIRE.findall(text)}        # a wire written twice is one wire
    ends = Counter(p for wire in wires for p in wire)
    marks = {(float(x), float(y)) for _lib, x, y in SYMBOL.findall(text)}
    dots = Counter((float(x), float(y)) for x, y in DOT.findall(text))
    return (sorted(p for p, n in ends.items() if n >= 2 and p in marks and p not in dots),
            sorted(p for p, n in dots.items() if n > 1))


def _idle_dots(text):
    """The dots of a sheet where fewer than three lines meet: a wire end is one, a wire that
    passes is two, and the supply symbols on the point are one."""
    wires = {frozenset([(float(a), float(b)), (float(c), float(d))])
             for a, b, c, d in WIRE.findall(text)}
    marks = {(float(x), float(y)) for _lib, x, y in SYMBOL.findall(text)}

    def lines(p):
        passing = (w for w in wires if p not in w and len(w) == 2)
        return (sum(p in w for w in wires) + (p in marks)
                + 2 * sum(serialize_emit._on_segment(p, *w, eps=1e-3) for w in passing))
    return sorted(p for x, y in DOT.findall(text) if lines(p := (float(x), float(y))) < 3)


def test_no_recorded_sheet_has_a_dot_where_nothing_branches():
    bare = """(wire (pts (xy 0 0) (xy 5.08 0))) (junction (at 5.08 0))
        (symbol (lib_id "power:GND") (at 5.08 0 90))"""
    assert _idle_dots(bare) == [(5.08, 0.0)]
    assert _idle_dots(bare + "(wire (pts (xy 5.08 0) (xy 5.08 5.08)))") == []
    assert _idle_dots(bare + "(wire (pts (xy 5.08 -5.08) (xy 5.08 5.08)))") == []
    sheets = {p.name: p.read_text() for p in golden.GOLDEN_DIR.rglob("*.canon.sch")}
    assert {n: got for n, text in sheets.items() if (got := _idle_dots(text))} == {}


def test_no_recorded_sheet_joins_a_flag_without_a_dot():
    """#1239: the dot was left out where the wire of a flag starts at a supply symbol, and
    where a flag stands on a corner of its net."""
    corner = """(wire (pts (xy 0 0) (xy 5.08 0))) (wire (pts (xy 5.08 0) (xy 5.08 5.08)))
        (symbol (lib_id "power:PWR_FLAG") (at 5.08 0 90))"""
    dot = "(junction (at 5.08 0))"
    assert _dots(corner) == ([(5.08, 0.0)], [])
    assert _dots(corner + dot) == ([], [])
    assert _dots(corner + dot + dot) == ([], [(5.08, 0.0)])
    sheets = {p.name: p.read_text() for p in golden.GOLDEN_DIR.rglob("*.canon.sch")}
    assert sum(bool(DOT.search(text)) for text in sheets.values()) > 60
    assert {n: got for n, text in sheets.items() if (got := _dots(text)) != ([], [])} == {}


@pytest.mark.parametrize("at", [A, (A[0] + 5.08, A[1])], ids=["at the symbol", "on a corner"])
def test_a_flag_that_joins_two_wires_brings_one_dot(monkeypatch, at):
    """The two places of #1239, as the emitter writes them."""
    ps, end = _rail(), (A[0] + 5.08, A[1])
    up = (at[0], at[1] - 2.54)
    got = (up, 0, [at, up]) if at == A else (end, 0, [])
    monkeypatch.setattr(serialize_emit, "place_flag", lambda *a, **kw: got)
    wires = [WireSeg(a=A, b=end, net="+3V3"), WireSeg(a=end, b=(end[0], end[1] + 5.08), net="+3V3")]
    text = serialize(_geometry(wires, [ps]), {}, SymbolCatalog(), turn_stacked_flags=True)
    assert [(float(x), float(y)) for x, y in DOT.findall(text)] == [at]


@pytest.mark.parametrize("twice", [False, True], ids=["two wires", "the stub is the wire"])
def test_two_wires_at_a_supply_symbol_have_a_dot_without_a_flag_there(monkeypatch, twice):
    """#1239, on ``tps61088``: a routed wire and the symbol's own stub meet at the symbol.
    A stub that lies on the routed wire is that one wire, written once (#1231), and no joint."""
    end = (A[0] + 5.08, A[1])
    away = (A[0] + 50.8, A[1])
    monkeypatch.setattr(serialize_emit, "place_flag", lambda *a, **kw: (away, 0, []))
    ps = replace(_rail(), at=end, stub=[end, A])
    other = end if twice else (A[0], A[1] - 5.08)
    text = serialize(_geometry([WireSeg(a=A, b=other, net="+3V3")], [ps]), {}, SymbolCatalog(),
                     turn_stacked_flags=True)
    assert len(WIRE.findall(text)) == (1 if twice else 2)
    assert [(float(x), float(y)) for x, y in DOT.findall(text)] == ([] if twice else [A])


def test_a_planned_flag_wire_that_is_not_drawn_makes_no_joint():
    """Another sheet carries the net's flag: one wire ends at the symbol, and there is no dot."""
    pin, flag_at = (A[0] + 5.08, A[1]), (A[0], A[1] - 5.08)
    ps = replace(_rail(), at=pin, stub=[pin, A], flag_at=flag_at, flag_stub=[A, flag_at])
    for skip, wires, dots in (({"+3V3"}, 1, []), (set(), 2, [A])):
        text = serialize(_geometry([], [ps]), {}, SymbolCatalog(), turn_stacked_flags=True,
                         skip_pwr_flag_for=skip)
        assert len(WIRE.findall(text)) == wires
        assert [(float(x), float(y)) for x, y in DOT.findall(text)] == dots


@pytest.mark.parametrize("net,lib", [("CUSTOM_RAIL", FLAG), ("CUSTOM_RAIL", None)],
                         ids=["explicit_pwr_flag", "fallback_pwr_flag"])
def test_an_unmoved_pwr_flag_on_a_corner_gets_a_dot(net, lib):
    """#1324 case 2: an explicit or fallback PWR_FLAG that stands on the corner of two wires
    and was not moved needs a junction dot."""
    import contextlib
    end_a, end_b = (A[0] - 5.08, A[1]), (A[0], A[1] + 5.08)
    ps = PowerSym(at=A, net=net, sym_at=A, outward=(0.0, -1.0), lib=lib)
    wires = [WireSeg(a=end_a, b=A, net=net), WireSeg(a=A, b=end_b, net=net)]
    ctx = (pytest.warns(UserWarning, match="no recognised rail glyph")
           if lib is None else contextlib.nullcontext())
    with ctx:
        text = serialize(_geometry(wires, [ps]), {}, SymbolCatalog(), turn_stacked_flags=True)
    assert FLAG in text
    assert [(float(x), float(y)) for x, y in DOT.findall(text)] == [A]


def test_a_supply_written_as_a_plain_label_on_a_corner_gets_no_dot():
    """#1324 case 3: a PowerSym with no rail symbol on an already-flagged net is written as a
    plain label, so two wires meeting there do not need a junction dot."""
    net = "CUSTOM_RAIL"
    end_a, end_b = (A[0] - 5.08, A[1]), (A[0], A[1] + 5.08)
    ps = PowerSym(at=A, net=net, sym_at=A, outward=(0.0, -1.0))
    wires = [WireSeg(a=end_a, b=A, net=net), WireSeg(a=A, b=end_b, net=net)]
    with pytest.warns(UserWarning, match="no recognised rail glyph"):
        text = serialize(_geometry(wires, [ps]), {}, SymbolCatalog(),
                         driven_power_nets={net}, turn_stacked_flags=True)
    assert FLAG not in text
    assert f'(label "{net}"' in text
    assert DOT.findall(text) == []


def test_a_flag_stub_at_a_supply_written_as_a_plain_label_gets_no_dot(monkeypatch):
    """#1324 case 3: _needs_junction must not count a label-only PowerSym as a symbol when a
    flag stub starts at its point with only one other wire."""
    net = "CUSTOM_RAIL"
    end_a, up = (A[0] - 5.08, A[1]), (A[0], A[1] - 2.54)
    lbl_ps = PowerSym(at=A, net=net, sym_at=A, outward=(0.0, -1.0))
    flag_ps = PowerSym(at=A, net=net, sym_at=A, outward=(0.0, -1.0), lib=FLAG)
    wires = [WireSeg(a=end_a, b=A, net=net)]
    monkeypatch.setattr(serialize_emit, "shares_a_label", lambda *a, **kw: True)
    monkeypatch.setattr(serialize_emit, "place_named_flag", lambda *a, **kw: (up, 0, [A, up]))
    with pytest.warns(UserWarning, match="no recognised rail glyph"):
        text = serialize(_geometry(wires, [flag_ps, lbl_ps]), {}, SymbolCatalog(),
                         turn_stacked_flags=True)
    assert DOT.findall(text) == []


@pytest.mark.parametrize("kind,want_dot", [
    ("two_wires_ending", True),
    ("one_wire_passing", True),
    ("one_wire_ending", False),
    ("no_stub_wire_passing", False),
])
def test_a_label_only_supply_keeps_dots_only_for_wire_joints(kind, want_dot):
    """#1324 case 3 review: a label-only PowerSym still draws its stub, so a real three-wire
    joint or T formed by that stub keeps its dot, while a bare label does not."""
    net = "CUSTOM_RAIL"
    pin = (A[0], A[1] - 5.08)
    stub = [] if kind == "no_stub_wire_passing" else [pin, A]
    if kind == "two_wires_ending":
        wires = [WireSeg(a=(A[0] - 5.08, A[1]), b=A, net=net),
                 WireSeg(a=A, b=(A[0], A[1] + 5.08), net=net)]
    elif kind == "one_wire_ending":
        wires = [WireSeg(a=(A[0] - 5.08, A[1]), b=A, net=net)]
    else:
        wires = [WireSeg(a=(A[0] - 5.08, A[1]), b=(A[0] + 5.08, A[1]), net=net)]
    ps = PowerSym(at=pin if stub else A, net=net, sym_at=A, stub=stub, outward=(0.0, -1.0))
    with pytest.warns(UserWarning, match="no recognised rail glyph"):
        text = serialize(_geometry(wires, [ps]), {}, SymbolCatalog(),
                         driven_power_nets={net}, turn_stacked_flags=True)
    assert FLAG not in text
    assert f'(label "{net}"' in text
    got = [(float(x), float(y)) for x, y in DOT.findall(text)]
    assert got == ([A] if want_dot else [])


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
