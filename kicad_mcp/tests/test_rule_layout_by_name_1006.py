"""#1006 — the owner's second look at 13 sheets of 16 to 33 parts (2026-12-29): connectors in one
area and never wired to each other, buttons together, an optocoupler driven by name, the output of
a ladder by name, a long chain in rows, and what the spec says about a circuit on the sheet."""
from __future__ import annotations

import functools
import itertools
import re
from dataclasses import replace

import pytest
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.authoring.authoring.sheet_layout import spec_reason
from silkrein.core.authoring.pcb.spec_model import Annotation
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.part_identity.kinds import footprint_kind, reference_kind
from silkrein.schematic.authoring.rule_layout import digital, draw, folds, layout
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck, pieces
from silkrein.schematic.authoring.rule_layout.document import Document, remarks
from silkrein.schematic.authoring.rule_layout.folds import _starts
from silkrein.schematic.authoring.rule_layout.legend import signals
from silkrein.schematic.authoring.rule_layout.notes import notes
from silkrein.schematic.authoring.rule_layout.rails import rails
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.sch import rule_bridge
from silkrein.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet
from silkrein.schematic.authoring.sch_gd.unplaced_notes import (
    _box,
    _hits,
    in_lines,
    off_page,
    places,
)

from tests._circuits_366 import written
from tests.test_authoring_hierarchical import TWO_STAGE_DIVIDER
from tests.test_rule_layout_motifs_1006 import _ladder, _leds

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

_SO20 = "Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm"


def _board():
    """A controller with three connectors that all carry the supply, three buttons and an
    optocoupler; every connector signal ends far from the pin it belongs to."""
    pins = (2, 3, 6, 7, 8, 9, 11, 12, 13)
    signals_ = "\n".join(f"S{k}: U1.{pin} J{k // 3 + 1}.{3 - k % 3}" for k, pin in enumerate(pins))
    buttons = "\n".join(f"KEY{k}: U1.{14 + k} SW{k}.1" for k in (1, 2, 3))
    return written(
        f"U1 | ATtiny2313A-S | MCU_Microchip_ATtiny:ATtiny2313A-S | {_SO20}\n"
        "J1 | A | x5\nJ2 | B | x5\nJ3 | C | x5\n"
        "SW1 | UP | Switch:SW_Push\nSW2 | OK | Switch:SW_Push\nSW3 | DOWN | Switch:SW_Push\n"
        "U2 | PC817 | Isolator:PC817\nR1 | 330\nJ4 | LOAD | x2",
        "+5V: U1.20 J1.4 J2.4 J3.4\n"
        "GND: U1.10 J1.5 J2.5 J3.5 SW1.2 SW2.2 SW3.2 U2.2\n"
        f"{signals_}\n{buttons}\nFIRE: U1.18 R1.1\nLED: R1.2 U2.1\nOUT: U2.4 J4.1\nRET: U2.3 J4.2")


@functools.cache
def _drawn(what, *args):
    got = draw(what(*args), max_parts=None)
    assert got.drawing is not None, got.report.declined
    assert not netcheck(got.drawing)
    return got


def _across(d, ref):
    x0, _y0, x1, _y1 = d.body(ref)
    return x0, x1


@pytest.fixture(scope="module")
def named():
    """The board as it is drawn when its signals go by name from the start: here one crossing is
    enough for that."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(digital, "CROSSINGS", 0)
        patch.setattr(digital, "LONG", 0.0)
        got = draw(_board(), max_parts=None, max_evals=400)
    assert got.drawing is not None and not netcheck(got.drawing)
    assert got.report.joined_by_name
    return got.drawing


def test_connectors_stand_in_one_area_left_of_the_rest(named):
    right = max(_across(named, r)[1] for r in ("J1", "J2", "J3"))
    assert right < min(_across(named, r)[0] for r in ("U1", "SW1", "SW2", "SW3", "U2"))


def test_no_wire_joins_two_connectors_of_the_area(named):
    at, *_rest = pieces(named)
    for net in ("+5V", "GND"):
        mine = [at[r, q.num] for r in ("J1", "J2", "J3") for q in named.pins(r) if q.net == net]
        assert len(set(mine)) == 3, net


def test_buttons_stand_together(named):
    boxes = [named.body(r) for r in ("SW1", "SW2", "SW3")]
    area = min(b[0] for b in boxes), min(b[1] for b in boxes), \
        max(b[2] for b in boxes), max(b[3] for b in boxes)
    for ref in ("U1", "U2", "J1", "J2", "J3"):
        x0, y0, x1, y1 = named.body(ref)
        assert x1 < area[0] or x0 > area[2] or y1 < area[1] or y0 > area[3], ref


def test_the_ladder_stays_wired_and_only_its_connector_goes_by_name():
    d = _drawn(_ladder, 9).drawing
    out = next(q for q in d.pins("J1") if q.num == "10")
    at, *_rest = pieces(d)
    rest = {at[r, q.num] for r in d.parts if r != "J1" for q in d.pins(r) if q.net == out.net}
    assert len(rest) == 1 and at["J1", "10"] not in rest


def test_a_chain_too_wide_for_a_page_stands_in_rows_link_under_link(monkeypatch):
    monkeypatch.setattr(folds, "PAGE", "A4")
    d = draw(_leds(11), max_parts=None).drawing
    assert not netcheck(d)
    rows = {}
    for k in range(1, 12):
        x0, y0, _x1, _y1 = d.body(f"D{k}")
        rows.setdefault(round(y0, 1), []).append((x0, k))
    said = [[k for _x, k in sorted(r)] for _y, r in sorted(rows.items())]
    assert [k for r in said for k in r] == list(range(1, 12))
    assert len(said) > 1 and len({r[0][0] for r in map(sorted, rows.values())}) == 1
    assert max(map(len, said)) - min(map(len, said)) <= 1


@pytest.mark.parametrize(("count", "rows", "starts"),
                         [(9, 2, [0, 5]), (9, 1, [0]), (10, 3, [0, 4, 7]), (8, 2, [0, 4])])
def test_the_first_rows_of_a_chain_are_the_longer(count, rows, starts):
    assert _starts(count, rows) == starts


def test_a_chain_turns_at_a_net_also_when_it_gets_a_name():
    reading = Reading(_leds(4)).with_names({}, folds={"Net-(D2-DOUT)"})
    assert reading.with_names({"Net-(D2-DOUT)": "D2_DOUT"}).folds == {"D2_DOUT"}


def test_a_usb_socket_is_a_connector():
    assert footprint_kind("Type-C:HRO-TYPE-C-31-M-12") == "connector"
    assert reference_kind("USB1") == "connector"
    assert reference_kind("U1") == "ic"


# --- what the spec says about the circuit ------------------------------------------------------

def _noted(**more):
    spec = written("J1 | IN | x3\nR1 | 1k\nD1 | LED | Device:LED",
                   "FIRE: J1.1 R1.1\nLIT: R1.2 D1.2\nGND: J1.3 D1.1")
    net = next(n for n in spec["nets"] if n["name"] == "FIRE")
    net |= {"purpose": "High lights the lamp.", "show_purpose": True}
    return spec | more


def test_signals_with_a_purpose_to_show_are_listed_under_the_drawing():
    d = _drawn(_noted).drawing
    texts = dict(d.notes)
    assert "Signals" in texts and texts["FIRE"][1] == texts["High lights the lamp."][1]
    assert min(texts[t][1] for t in ("Signals", "FIRE")) > max(d.body(r)[3] for r in d.parts)
    assert not spec_reason(_noted())


def test_a_purpose_that_is_not_to_be_shown_stays_off_the_sheet():
    spec = _noted()
    for n in spec["nets"]:
        n.pop("show_purpose", None)
    assert signals(spec) == [] and draw(spec).drawing.notes == []


def test_a_net_without_a_name_is_listed_by_its_pin():
    assert signals({"nets": [{"name": "Net-(T1-BTN)", "purpose": "Up", "show_purpose": True}]}) \
        == [("T1 BTN", "Up")]


def test_a_remark_stands_at_its_parts_and_one_on_the_whole_circuit_under_them():
    spec = _noted(annotations=[{"text": "Lamp", "about": ["D1"]}, {"text": "A tester."}])
    d = draw(spec).drawing
    texts = dict(d.notes)
    x0, y0, x1, y1 = d.body("D1")
    assert max(x0 - texts["Lamp"][0], texts["Lamp"][0] - x1, 0) < 20
    assert max(y0 - texts["Lamp"][1], texts["Lamp"][1] - y1, 0) < 20
    assert texts["A tester."][1] > max(d.body(r)[3] for r in d.parts)


def _two_gates(**more):
    chip = "Amplifier_Operational:LM358 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
    return written(f"U1 | LM358 | {chip}\n"
                   "R1 | 10k\nR2 | 10k\nJ1 | IN | x2\nJ2 | OUT | x2",
                   "GND: J1.2 J2.2 R2.2\nIN: J1.1 U1.3\nFB: U1.6 R1.1 R2.1\n"
                   "OUT: U1.7 R1.2 J2.1\nMID: U1.1 U1.2 U1.5") | more


def test_remarks_stay_on_a_sheet_that_draws_a_package_gate_by_gate():
    """The spec that lists the gates as parts of their own had lost them."""
    notes_of = [{"text": "Dual", "about": ["U1"]}, {"text": "A tester."}]
    d = draw(_two_gates(annotations=notes_of)).drawing
    texts = dict(d.notes)
    assert {"U1A", "U1B"} <= d.parts.keys() and {"Dual", "A tester."} <= texts.keys()
    x, y = texts["Dual"]
    assert min(max(x0 - x, x - x1, y0 - y, y - y1)
               for x0, y0, x1, y1 in (d.body("U1A"), d.body("U1B"))) < 20


@pytest.mark.parametrize("look", [{"font_size_mm": 2.5}, {"rotation_deg": 90}])
def test_a_remark_with_a_size_or_a_turn_of_its_own_keeps_it(look):
    spec = _noted(annotations=[{"text": "Big", **look}])
    d, told = draw(spec).drawing, parse_spec(spec, strict=False).annotations
    text = "".join(remarks(d, Document("sheet", annotations=told), "A4"))
    size, turn = look.get("font_size_mm", 1.27), look.get("rotation_deg", 0)
    assert "Big" not in dict(d.notes)
    assert f"(size {size} {size})" in text and re.search(rf"\(at \S+ \S+ {turn}\)", text)


def test_a_remark_is_not_taken_for_the_note_that_its_part_has():
    """`C1: X7R only` was dropped without a word where the sheet said `C1: bypass` already."""
    spec = _noted()
    d = draw(spec).drawing
    d.notes.append(("D1: lamp", d.body("D1")[:2]))
    left = notes(d, spec, Reading(spec), [("D1: red only", ["D1"])])
    assert "D1: red only" in [*left, *dict(d.notes)]


def test_an_annotation_needs_a_text_and_no_place():
    spec = _noted(annotations=[{"text": "Lamp", "about": ["D1"]}])
    (note,) = parse_spec(spec, strict=False).annotations
    assert note.at_mm is None and note.about == ["D1"]
    with pytest.raises(ValueError, match="text"):
        parse_spec(_noted(annotations=[{"at_mm": [1, 2]}]), strict=False)
    with pytest.raises(ValueError, match="about"):
        parse_spec(_noted(annotations=[{"text": "x", "about": "D1"}]), strict=False)
    with pytest.raises(ValueError, match="R99"):  # not read as a remark on the whole circuit
        parse_spec(_noted(annotations=[{"text": "x", "about": ["D1", "R99"]}]), strict=False)


_BODIES = [("R1", (10, 10, 20, 15)), ("R2", (40, 30, 50, 35))]


_A4 = (297.0, 210.0)


def _where(notes, bodies=_BODIES, placed=None):
    at = places(notes, bodies, [b for _r, b in bodies], placed or {}, _A4)
    return [_box(n, at.get(i) or placed[i]) for i, n in enumerate(notes)]


def test_the_search_engine_puts_such_a_remark_under_its_parts():
    (at_r1,), (at_all,) = _where([Annotation("x", about=["R1"])]), _where([Annotation("x")])
    assert at_r1[:2] == pytest.approx((10, 17.54)) and at_all[:2] == pytest.approx((10, 37.54))
    (alone,) = _where([Annotation("x")], [])
    assert alone[:2] == pytest.approx((20, 20))


def test_remarks_without_a_place_do_not_stand_on_one_another():
    """Two on the whole circuit, or on one part, had the same place."""
    many = [Annotation(f"{k}\n" * 3 + "the last line", about=about, style=style)
            for k in range(3) for about in ([], ["R1"]) for style in ("note", "warning")]
    boxes = _where([*many, Annotation("Mine", at_mm=(12, 20))], placed={12: (12, 20)})
    boxes += [b for _r, b in _BODIES]
    assert not [1 for a, b in itertools.combinations(boxes, 2) if _hits(a, b)]


def test_framed_remarks_keep_off_the_drawing_and_the_notes():
    framed = [{"text": f"Mind {k}", "style": "warning", "about": about}
              for k, about in enumerate((["D1"], ["D1"], [], []))]
    spec = _noted(annotations=[*framed, {"text": "A tester."}])
    d = draw(spec).drawing
    told = parse_spec(spec, strict=False).annotations
    text = "".join(remarks(d, Document("sheet", annotations=told), "A4"))
    at = [(float(x), float(y))
          for x, y in re.findall(r'text_box "Mind.*?\(at (\S+) (\S+)', text, re.DOTALL)]
    boxes = [(x, y, x + 40, y + 5) for x, y in at]
    ink = [*map(d.body, d.parts), *(d.note_box(*n) for n in d.notes),
           *((*map(min, a, b), *map(max, a, b)) for _n, a, b in d.wires)]
    assert len(boxes) == 4 and not [1 for a, b in itertools.combinations(boxes, 2) if _hits(a, b)]
    assert not [1 for a in boxes for b in ink if _hits(a, b)]


def test_each_sheet_of_several_gets_the_notes_on_its_own_parts():
    """`about` is refused for a part that is not in the spec, and every page is parsed as one."""
    spec = _noted(annotations=[{"text": "One", "about": ["D1", "R1"]}, {"text": "Both"},
                               {"text": "Two", "about": ["R1"]}, {"text": "Here", "at_mm": [9, 9]}])
    at = {p["ref"]: "chip" if p["ref"] == "D1" else "rest" for p in spec["parts"]}
    pages = {s: parse_spec(_subset_spec_dict_for_sheet(spec, s, at), strict=False).annotations
             for s in ("chip", "rest")}
    first = at[spec["parts"][0]["ref"]]
    told = {s: [(a.text, a.about) for a in notes_] for s, notes_ in pages.items()}
    both = {s: [("Both", [])] if s == first else [] for s in pages}
    assert told == {"chip": [("One", ["D1"]), *both["chip"], ("Here", [])],
                    "rest": [("One", ["R1"]), *both["rest"], ("Two", ["R1"]), ("Here", [])]}


def test_a_design_of_two_sheets_builds_with_a_note_about_a_part(tmp_path):
    spec = {**TWO_STAGE_DIVIDER, "annotations": [{"text": "Divides", "about": ["R1"]}]}
    built = build_project(spec, tmp_path, project_name="two")
    sheets = {f.stem: f.read_text().count('"Divides"') for f in tmp_path.glob("*.kicad_sch")}
    assert built["ok"] and sheets == {"two": 0, "stage_a": 1, "stage_b": 0}


def test_a_note_on_the_whole_circuit_goes_to_the_first_page_of_the_sheets_block():
    at = {"R1": "stage_a", "R2": "stage_a", "R3": "stage_b", "C1": "stage_b"}
    spec = {**TWO_STAGE_DIVIDER, "annotations": [{"text": "All"}],
            "sheets": [{"name": "stage_b"}, {"name": "stage_a"}]}
    told = {s: len(_subset_spec_dict_for_sheet(spec, s, at)["annotations"])
            for s in ("stage_a", "stage_b")}
    assert told == {"stage_a": 0, "stage_b": 1}


def test_notes_stay_on_the_page_and_off_the_title_block():
    low = [("U1", (170, 120, 290, 165))]
    many = [in_lines(Annotation(f"{k} " + "word " * 60, about=["U1"]), _A4) for k in range(6)]
    many += [Annotation(f"Mind {k}", style="warning", about=["U1"]) for k in range(6)]
    boxes = _where(many, low)
    assert not [1 for a, b in itertools.combinations([*boxes, low[0][1]], 2) if _hits(a, b)]
    assert not [b for b in boxes if min(b) < 0 or b[2] > _A4[0] or b[3] > _A4[1]]
    assert not [b for b in boxes if _hits(b, (187, 170, *_A4))]
    long = Annotation("word " * 60)  # as it was: one line, its middle still on the page
    assert off_page(long, (250, 100), _A4) and not off_page(in_lines(long, _A4), (200, 100), _A4)


def test_a_long_note_beside_a_part_is_broken_into_lines():
    said = {"text": "The lamp " + "is red and " * 30, "about": ["D1"]}
    d = draw(_noted(annotations=[said])).drawing
    (note,) = [t for t, _at in d.notes if t.startswith("The lamp")]
    assert max(map(len, note.split("\n"))) <= 80


@pytest.mark.parametrize("text", ["3.3 V only", "(optional)", "- star ground", "\u00b5A range"])
def test_a_note_may_begin_with_anything_on_a_sheet_with_blocks(text):
    spec = _noted(annotations=[{"text": text, "about": ["R1", "J1"]}])
    for p in spec["parts"]:
        p["subsystem"] = "lamp" if p["ref"] == "D1" else "in"
    drawn = draw(spec)
    assert drawn.drawing, drawn.report.declined
    (box,) = [b for t, b in drawn.drawing.regions if t == "IN"]
    (at,) = [drawn.drawing.note_box(t, at) for t, at in drawn.drawing.notes
             if " ".join(t.split()) == text]
    assert box[0] <= at[0] and at[2] <= box[2] and box[1] <= at[1] and at[3] <= box[3]


def test_the_purpose_of_a_signal_is_found_by_the_name_the_sheet_gives_it(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(rule_bridge, "net_intent_properties",
                        lambda nets, _refs: seen.extend(n["name"] for n in nets) or {})
    drawn = draw(_noted())
    named = replace(drawn, report=replace(drawn.report, renamed={"FIRE": "J1_1"}))
    rule_bridge._written(named, _noted(), tmp_path / "s.kicad_sch", "u", "p", None)
    assert "J1_1" in seen and "FIRE" not in seen


def test_a_short_search_that_fails_costs_no_sheet(monkeypatch):
    def fail(*_a):
        raise ValueError("crooked")

    monkeypatch.setattr(layout, "at_once", fail)
    drawn = draw(_noted())
    assert drawn.drawing and drawn.report.retries == ("ValueError: crooked",)


def test_a_symbol_that_reaches_no_part_does_not_stop_the_rails():
    """Its group did not sort with the others, and the sheet was declined."""
    d = draw(_noted()).drawing
    d.powers.append(("GND", (0.0, 0.0), 0))
    rails(d, _noted())
    assert {n for n, _at, _rot in d.powers} == {"GND"} and not netcheck(d)


def test_a_wire_through_a_name_weighs_as_much_as_three_crossings(monkeypatch):
    drawn = _drawn(_leds, 3).drawing
    for kind, weight in (("crossing", 1), ("wire_on_name", 3)):
        faults = {kind: [("a", "b")], "counts": {kind: 1}}
        monkeypatch.setattr(layout, "metrics", lambda _d, faults=faults: faults)
        monkeypatch.setattr(layout, "check_rules", lambda *_a, **_k: ())
        assert layout.marks_down(drawn, None)[0] == weight
