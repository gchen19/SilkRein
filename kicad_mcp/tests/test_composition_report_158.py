"""Issue #158 — the eyeball lens priced overlaps only: a sheet with detached
decouplers and pull-ups and a value text 10 mm from its part scored (0, 0, 0, 0).

``composition_report`` counts composition shapes, REPORT-ONLY; the five of #158 are
here, the two bus kinds in ``test_bus_ink_report_73.py``, the label over a supply name in
``test_label_over_supply_name_1165.py``. Each
detector gets a tiny hand-made sheet that trips it and one that does not; the
last block pins the contract that matters most — nothing here is a scorer
kind, and the report's ``lex`` / ``summary`` / ``violations`` are the same with
and without the block.

The sheets are written out as real ``.kicad_sch`` text with five small symbols
(``T:R``, ``T:C``, ``T:IC``, ``T:REG``, ``T:J``) and two power symbols, so the
parser, the wire connectivity and the pin electrical types are all exercised.
World pin positions for a symbol at ``(x, y)``, rotation 0:

* ``T:R`` / ``T:C`` — pin 1 ``(x, y-3.81)``, pin 2 ``(x, y+3.81)``; body 2 x 5 mm
* ``T:IC`` — 1 VDD ``(x, y-7.62)``, 2 GND ``(x, y+7.62)``, 3 SDA ``(x+7.62, y-2.54)``,
  4 SCL ``(x+7.62, y+2.54)``; body 10 x 10 mm
* ``T:REG`` — 1 VIN ``(x-7.62, y)`` power_in, 2 GND ``(x, y+5.08)``, 3 VOUT
  ``(x+7.62, y)`` power_out
* ``T:J`` — 1 ``(x-3.81, y-1.27)``, 2 ``(x-3.81, y+1.27)``
"""
from __future__ import annotations

import itertools

import pytest
from silkrein.schematic import schematic_inspect as SI
from silkrein.schematic.authoring.sch import composition_report as CR
from silkrein.schematic.authoring.sch import composition_sheet as CS
from silkrein.schematic.authoring.sch.boundary_score import ViolationKind

_FONT = "(effects (font (size 1.27 1.27)))"


def _pin(etype, num, name, x, y, rot, length=1.27):
    return (f'(pin {etype} line (at {x} {y} {rot}) (length {length}) '
            f'(name "{name}" {_FONT}) (number "{num}" {_FONT}))')


def _lib(name, half_w, half_h, pins, power=False):
    short = name.split(":")[1]
    head = "(power global) " if power else ""
    return (f'(symbol "{name}" {head}(pin_names (offset 0) (hide yes)) '
            f'(property "Reference" "X" (at 0 0 0) {_FONT}) '
            f'(property "Value" "X" (at 0 0 0) {_FONT}) '
            f'(symbol "{short}_0_1" (rectangle (start {-half_w} {-half_h}) '
            f'(end {half_w} {half_h}) (stroke (width 0.254) (type default)) '
            f'(fill (type none)))) '
            f'(symbol "{short}_1_1" {" ".join(pins)}))')


_TWO = [_pin("passive", "1", "~", 0, 3.81, 270), _pin("passive", "2", "~", 0, -3.81, 90)]
LIBS = [
    _lib("T:R", 1.016, 2.54, _TWO),
    _lib("T:C", 1.016, 2.54, _TWO),
    _lib("T:IC", 5.08, 5.08, [
        _pin("power_in", "1", "VDD", 0, 7.62, 270, 2.54),
        _pin("power_in", "2", "GND", 0, -7.62, 90, 2.54),
        _pin("bidirectional", "3", "SDA", 7.62, 2.54, 180, 2.54),
        _pin("input", "4", "SCL", 7.62, -2.54, 180, 2.54)]),
    _lib("T:REG", 5.08, 2.54, [
        _pin("power_in", "1", "VIN", -7.62, 0, 0, 2.54),
        _pin("power_in", "2", "GND", 0, -5.08, 90, 2.54),
        _pin("power_out", "3", "VOUT", 7.62, 0, 180, 2.54)]),
    _lib("T:J", 1.27, 2.54, [
        _pin("passive", "1", "~", -3.81, 1.27, 0, 2.54),
        _pin("passive", "2", "~", -3.81, -1.27, 0, 2.54)]),
    _lib("power:+3V3", 0.6, 0.6, [_pin("power_in", "1", "~", 0, 0, 90, 0)], power=True),
    _lib("power:GND", 0.6, 0.6, [_pin("power_in", "1", "~", 0, 0, 270, 0)], power=True),
]


class Sch:
    """A tiny sheet, one call per drawn item."""

    def __init__(self):
        self.items: list[str] = []
        self._n = itertools.count(1)

    def _uuid(self) -> str:
        return f"00000000-0000-4000-8000-{next(self._n):012d}"

    def part(self, lib, ref, x, y, *, value="v", rot=0, ref_at=None, value_at=None):
        rx, ry = ref_at or (x + 4.0, y - 1.27)
        vx, vy = value_at or (x + 4.0, y + 1.27)
        self.items.append(
            f'(symbol (lib_id "{lib}") (at {x} {y} {rot}) (unit 1) (uuid "{self._uuid()}") '
            f'(property "Reference" "{ref}" (at {rx} {ry} 0) '
            f'(effects (font (size 1.27 1.27)) (justify left))) '
            f'(property "Value" "{value}" (at {vx} {vy} 0) '
            f'(effects (font (size 1.27 1.27)) (justify left))))')
        return self

    def power(self, name, x, y):
        self.items.append(
            f'(symbol (lib_id "power:{name}") (at {x} {y} 0) (unit 1) '
            f'(uuid "{self._uuid()}") '
            f'(property "Reference" "#PWR{next(self._n)}" (at {x} {y} 0) '
            f'(effects (font (size 1.27 1.27)) (hide yes))) '
            f'(property "Value" "{name}" (at {x} {y - 2.0} 0) {_FONT}))')
        return self

    def wire(self, *pts):
        for a, b in itertools.pairwise(pts):
            self.items.append(
                f'(wire (pts (xy {a[0]} {a[1]}) (xy {b[0]} {b[1]})) '
                f'(stroke (width 0) (type default)) (uuid "{self._uuid()}"))')
        return self

    def junction(self, x, y):
        self.items.append(f'(junction (at {x} {y}) (diameter 0) (uuid "{self._uuid()}"))')
        return self

    def label(self, name, x, y):
        self.items.append(f'(label "{name}" (at {x} {y} 0) '
                          f'(effects (font (size 1.27 1.27)) (justify left bottom)) '
                          f'(uuid "{self._uuid()}"))')
        return self

    def text(self) -> str:
        return ('(kicad_sch (version 20250114) (generator "test") '
                f'(uuid "{self._uuid()}") (paper "A4") '
                f'(lib_symbols {" ".join(LIBS)}) {" ".join(self.items)})')

    def write(self, tmp_path, name="s.kicad_sch"):
        p = tmp_path / name
        p.write_text(self.text())
        return p

    def report(self, tmp_path, spec=None) -> dict:
        return CR.composition_report(self.write(tmp_path), spec)


def _only(rep: dict, kind: str) -> list[dict]:
    return [f for f in rep["findings"] if f["kind"] == kind]


# ---------------------------------------------------------------- the model

def test_symbol_pins_land_where_the_docstring_says(tmp_path):
    s = Sch().part("T:IC", "U1", 100, 100).part("T:R", "R1", 150, 100)
    sheet = CS.build_sheet(CS.load_tree(s.write(tmp_path)))
    xy = {p.name: tuple(round(v, 2) for v in p.xy)
          for part in sheet.parts.values() for p in part.pins}
    assert xy == {"U1.1": (100, 92.38), "U1.2": (100, 107.62), "U1.3": (107.62, 97.46),
                  "U1.4": (107.62, 102.54), "R1.1": (150, 96.19), "R1.2": (150, 103.81)}
    assert {p.name: p.etype for p in sheet.parts["U1"].pins}["U1.1"] == "power_in"


def test_a_dotless_t_is_two_wire_components_and_a_junction_is_one(tmp_path):
    """kicad-cli 10.0.0: a wire ending on another wire's interior does not fuse
    without a junction item. The detectors' "joined by wire" follows that."""
    def comps(junction: bool):
        s = (Sch().part("T:R", "R1", 100, 100).part("T:R", "R2", 120, 100)
             .part("T:R", "R3", 110, 120)
             .wire((100, 103.81), (120, 103.81))           # R1.2 — R2.2
             .wire((110, 116.19), (110, 103.81)))          # R3.1 up to its middle
        if junction:
            s.junction(110, 103.81)
        sheet = CS.build_sheet(CS.load_tree(s.write(tmp_path)))
        return sheet.pin("R1.2").comp, sheet.pin("R2.2").comp, sheet.pin("R3.1").comp
    a, b, c = comps(False)
    assert a == b != c
    a, b, c = comps(True)
    assert a == b == c


def test_a_wire_joins_a_pin_whose_height_is_not_exact_in_binary(tmp_path):
    """126.365 + 3.81 is 130.17499999999998 and the wire ends at 130.175. Rounded to two places
    those are two heights, and the wire missed the pin (#366)."""
    s = (Sch().part("T:R", "R1", 100, 126.365).part("T:R", "R2", 120, 126.365)
         .wire((100, 130.175), (120, 130.175)).wire((100, 122.555), (120, 122.555)))
    sheet = CS.build_sheet(CS.load_tree(s.write(tmp_path)))
    assert sheet.pin("R1.2").comp == sheet.pin("R2.2").comp
    assert sheet.pin("R1.1").comp == sheet.pin("R2.1").comp
    assert sheet.pin("R1.1").comp != sheet.pin("R1.2").comp


def test_nets_are_wire_components_merged_by_name(tmp_path):
    s = (Sch().part("T:R", "R1", 100, 100).part("T:R", "R2", 140, 100)
         .label("N1", 100, 103.81).label("N1", 140, 103.81)
         .power("+3V3", 100, 96.19).power("GND", 140, 96.19))
    sheet = CS.build_sheet(CS.load_tree(s.write(tmp_path)))
    r1, r2 = sheet.pin("R1.2"), sheet.pin("R2.2")
    assert r1.comp != r2.comp and r1.net == r2.net
    assert sheet.nets[r1.net].label_names == {"N1"} and not sheet.nets[r1.net].is_rail
    assert sheet.nets[sheet.pin("R1.1").net].is_rail
    assert sheet.nets[sheet.pin("R2.1").net].is_ground


# ------------------------------------------------- 1. caption_far_from_part

def test_value_text_beside_another_part_is_counted(tmp_path):
    """The sensor sheet's C5: its "100nF" drawn away from C5, against U3."""
    s = (Sch().part("T:R", "R1", 100, 100, value="4k7", value_at=(118.0, 100.0))
         .part("T:R", "R2", 116, 100))
    hits = _only(s.report(tmp_path), "caption_far_from_part")
    assert len(hits) == 1
    h = hits[0]
    assert h["refs"] == ["R1"] and h["field"] == "value" and h["text"] == "4k7"
    assert h["foreign"] == "R2" and h["foreign_kind"] == "body"
    assert h["own_gap_mm"] - h["foreign_gap_mm"] >= CR.CAPTION_NEARER_MARGIN_MM
    assert 117 < h["location"][0] < 123 and 98 < h["location"][1] < 101


def test_captions_beside_their_own_part_are_not(tmp_path):
    s = Sch().part("T:R", "R1", 100, 100).part("T:R", "R2", 116, 100)
    rep = s.report(tmp_path)
    assert rep["counts"]["caption_far_from_part"] == 0
    assert rep["examined"]["caption_far_from_part"] == 4


def test_a_caption_nearer_a_neighbour_by_less_than_the_margin_is_a_tie(tmp_path):
    """R1 body right edge 101.016, R2 body left edge 108.984. A caption band
    starting ~4.4 mm right of R1 is ~0.6 mm nearer R2 than R1: under the
    1.27 mm margin, so not counted; the same caption on a wider gap is."""
    def count(value_x):
        s = (Sch().part("T:R", "R1", 100, 100, value="1", value_at=(value_x, 100.0))
             .part("T:R", "R2", 110, 100, ref_at=(114, 90), value_at=(114, 110)))
        hits = _only(s.report(tmp_path), "caption_far_from_part")
        return len(hits), (hits[0]["own_gap_mm"] - hits[0]["foreign_gap_mm"] if hits else None)
    sheet = CS.build_sheet(CS.load_tree(
        Sch().part("T:R", "R1", 100, 100, value="1", value_at=(105.0, 100.0))
        .part("T:R", "R2", 110, 100, ref_at=(114, 90), value_at=(114, 110)).write(tmp_path)))
    cap = next(c for c in sheet.parts["R1"].captions if c.uuid.endswith("/value"))
    box = CS.band(cap)
    own = CS.gap(box, sheet.parts["R1"].bbox)
    foreign = CS.gap(box, sheet.parts["R2"].bbox)
    assert 0 < own - foreign < CR.CAPTION_NEARER_MARGIN_MM, (own, foreign)
    assert count(105.0) == (0, None)
    n, margin = count(106.5)
    assert n == 1 and margin >= CR.CAPTION_NEARER_MARGIN_MM


def test_a_power_glyph_counts_unless_it_is_on_the_parts_own_pin(tmp_path):
    """C4 on the sensor sheet: its value sits by the +3V3 glyph on C4's own pin
    — that glyph is part of C4's drawing. A glyph on another part's pin is not."""
    own = (Sch().part("T:C", "C1", 100, 100, value="1u", value_at=(101.5, 93.0))
           .power("+3V3", 100, 96.19))
    assert own.report(tmp_path)["counts"]["caption_far_from_part"] == 0
    foreign = (Sch().part("T:C", "C1", 100, 100, value="1u", value_at=(121.5, 93.0))
               .part("T:R", "R9", 120, 100, ref_at=(130, 110), value_at=(130, 113))
               .power("+3V3", 120, 96.19))
    hits = _only(foreign.report(tmp_path), "caption_far_from_part")
    assert [(h["refs"], h["foreign_kind"], h["foreign"]) for h in hits] == [
        (["C1"], "power glyph", "+3V3")]


# ---------------------------------------------------- 2. decoupler_detached

def _decoupler_sheet(cx, cy, *, wired=False):
    """U1 at (100, 100): VDD pin at (100, 92.38). C1 at (cx, cy), each on its
    own +3V3 / GND glyphs unless ``wired`` (then C1.1 is wired to U1.1)."""
    s = (Sch().part("T:IC", "U1", 100, 100, ref_at=(110, 110), value_at=(110, 113))
         .part("T:C", "C1", cx, cy, ref_at=(cx + 3, cy), value_at=(cx + 3, cy + 2))
         .power("GND", 100, 107.62).power("GND", cx, cy + 3.81))
    if wired:
        s.wire((cx, cy - 3.81), (cx, 80.0), (100, 80.0), (100, 92.38)).power("+3V3", 100, 80.0)
    else:
        s.power("+3V3", 100, 92.38).power("+3V3", cx, cy - 3.81)
    return s


SPEC = {"parts": [{"ref": "U1", "role": "mcu"},
                  {"ref": "C1", "role": "decoupling", "decouples": "U1.1"}]}


def test_decoupler_on_its_own_glyphs_far_from_its_pin_is_counted(tmp_path):
    rep = _decoupler_sheet(140, 70).report(tmp_path, SPEC)
    hits = _only(rep, "decoupler_detached")
    assert len(hits) == 1 and rep["decoupler_source"] == "spec"
    h = hits[0]
    assert h["refs"] == ["C1", "U1.1"] and h["source"] == "spec" and h["net"] == "+3V3"
    assert h["location"] == [140, 66.19] and h["target_location"] == [100, 92.38]
    assert h["distance_mm"] == pytest.approx(47.81, abs=0.01)
    assert rep["examined"]["decoupler_detached"] == 1


def test_decoupler_is_inferred_without_a_spec_and_says_so(tmp_path):
    rep = _decoupler_sheet(140, 70).report(tmp_path)
    hits = _only(rep, "decoupler_detached")
    assert rep["decoupler_source"] == "inferred"
    assert [(h["refs"], h["source"]) for h in hits] == [(["C1", "U1.1"], "inferred")]
    # a spec that declares no decoupler for a part on this sheet is inferred too
    other = {"parts": [{"ref": "C9", "decouples": "U7.1"}]}
    assert _decoupler_sheet(140, 70).report(tmp_path, other)["decoupler_source"] == "inferred"


def test_a_wired_decoupler_is_never_counted_however_far(tmp_path):
    rep = _decoupler_sheet(140, 70, wired=True).report(tmp_path, SPEC)
    assert rep["counts"]["decoupler_detached"] == 0
    assert rep["examined"]["decoupler_detached"] == 1


def test_an_unwired_decoupler_within_reach_is_not_counted(tmp_path):
    """C1.1 at (110, 88.19): 10.8 mm from U1.1, inside the 12.7 mm reach. One
    grid step further out, at 13.3 mm, it is counted."""
    near = _only(_decoupler_sheet(110, 92).report(tmp_path, SPEC), "decoupler_detached")
    assert near == []
    far = _only(_decoupler_sheet(112.54, 92).report(tmp_path, SPEC), "decoupler_detached")
    assert len(far) == 1 and far[0]["distance_mm"] > CR.DECOUPLER_REACH_MM


# ------------------------------------------------------- 3. pullup_detached

def _pullup_sheet(*, wired: bool):
    """U1.3 (SDA) at (107.62, 97.46). R1 at (130, 90): pin 1 on +3V3, pin 2 at
    (130, 93.81) either labelled SDA or wired to U1.3."""
    s = (Sch().part("T:IC", "U1", 100, 100, ref_at=(90, 110), value_at=(90, 113))
         .part("T:R", "R1", 130, 90).power("+3V3", 130, 86.19))
    if wired:
        s.wire((130, 93.81), (130, 97.46), (107.62, 97.46))
        s.label("SDA", 120, 97.46)
    else:
        s.label("SDA", 130, 93.81).label("SDA", 107.62, 97.46)
    return s


def test_pullup_joined_to_its_signal_by_label_only_is_counted(tmp_path):
    rep = _pullup_sheet(wired=False).report(tmp_path)
    hits = _only(rep, "pullup_detached")
    assert len(hits) == 1
    h = hits[0]
    assert h["refs"] == ["R1", "U1.3"] and h["net"] == "SDA"
    assert h["rail"] == "+3V3" and h["pull"] == "up"
    assert h["location"] == [130, 93.81]
    assert h["nearest_pin_mm"] == pytest.approx(22.68, abs=0.01)


def test_pullup_wired_to_its_signal_is_not(tmp_path):
    rep = _pullup_sheet(wired=True).report(tmp_path)
    assert rep["counts"]["pullup_detached"] == 0
    assert rep["examined"]["pullup_detached"] == 1


def test_a_series_resistor_between_two_signals_is_not_a_pull(tmp_path):
    s = (Sch().part("T:IC", "U1", 100, 100, ref_at=(90, 110), value_at=(90, 113))
         .part("T:R", "R1", 130, 90)
         .label("TX", 130, 86.19).label("SDA", 130, 93.81).label("SDA", 107.62, 97.46))
    rep = s.report(tmp_path)
    assert rep["counts"]["pullup_detached"] == 0 and rep["examined"]["pullup_detached"] == 0


# --------------------------------------------------------- 4. flow_reversed

def _power_sheet(jx, jy, *, ref="J1", rot=0):
    """A regulator at (100, 100) fed by a connector at (jx, jy) over a VIN label."""
    s = (Sch().part("T:REG", "U1", 100, 100, rot=rot, ref_at=(96, 92), value_at=(100, 92))
         .part("T:J", ref, jx, jy, ref_at=(jx + 3, jy), value_at=(jx + 3, jy + 2))
         .power("GND", jx - 3.81, jy + 1.27).label("VIN", jx - 3.81, jy - 1.27))
    vin = (92.38, 100) if rot == 0 else (107.62, 100)
    return s.label("VIN", *vin)


def test_a_power_connector_below_its_regulator_is_counted(tmp_path):
    hits = _only(_power_sheet(100, 140).report(tmp_path), "flow_reversed")
    assert [(h["how"], h["refs"], h["net"]) for h in hits] == [("below", ["J1", "U1"], "VIN")]
    assert hits[0]["dy_mm"] == 40 and hits[0]["location"] == [100, 140]


def test_a_power_connector_right_of_its_regulator_is_counted(tmp_path):
    hits = _only(_power_sheet(150, 100).report(tmp_path), "flow_reversed")
    assert [(h["how"], h["refs"]) for h in hits] == [("right_of", ["J1", "U1"])]


def test_a_power_connector_left_of_or_above_its_regulator_is_not(tmp_path):
    for jx, jy in ((60, 100), (100, 60), (60, 120)):   # left, above, lower-left
        rep = _power_sheet(jx, jy).report(tmp_path)
        assert rep["counts"]["flow_reversed"] == 0, (jx, jy)
        assert rep["examined"]["flow_reversed"] == 2    # the regulator, the feed


def test_a_regulator_drawn_output_left_of_input_is_counted(tmp_path):
    hits = _only(_power_sheet(140, 60, rot=180).report(tmp_path), "flow_reversed")
    assert ("output_left_of_input", ["U1", "U1.3", "U1.1"]) in [
        (h["how"], h["refs"]) for h in hits]


def test_the_spec_role_names_the_connector_when_the_prefix_does_not(tmp_path):
    s = _power_sheet(100, 140, ref="K1")
    assert s.report(tmp_path)["counts"]["flow_reversed"] == 0
    spec = {"parts": [{"ref": "K1", "role": "connector"}, {"ref": "U1", "role": "power_mgmt"}]}
    assert s.report(tmp_path, spec)["counts"]["flow_reversed"] == 1


# ------------------------------------------------- 5. label_where_wire_fits

def _two_resistors(x2, y2):
    return (Sch().part("T:R", "R1", 100, 100, ref_at=(94, 99), value_at=(94, 101))
            .part("T:R", "R2", x2, y2, ref_at=(x2 + 3, y2 - 1), value_at=(x2 + 3, y2 + 1))
            .label("N1", 100, 103.81).label("N1", x2, y2 + 3.81))


def test_two_labelled_pins_with_a_free_straight_run_are_counted(tmp_path):
    rep = _two_resistors(120, 100).report(tmp_path)
    hits = _only(rep, "label_where_wire_fits")
    assert len(hits) == 1
    h = hits[0]
    assert h["net"] == "N1" and h["path"] == "straight" and h["length_mm"] == 20
    assert sorted(h["refs"]) == ["R1.2", "R2.2"] and h["location"] == [110, 103.81]


def test_a_body_in_the_way_means_no_wire_fits(tmp_path):
    s = _two_resistors(120, 100).part("T:R", "R3", 110, 103.81,
                                      ref_at=(110, 120), value_at=(110, 123))
    rep = s.report(tmp_path)
    assert rep["counts"]["label_where_wire_fits"] == 0
    assert rep["examined"]["label_where_wire_fits"] == 1


def test_a_one_bend_run_is_counted_and_named(tmp_path):
    hits = _only(_two_resistors(120, 110).report(tmp_path), "label_where_wire_fits")
    assert [(h["path"], h["length_mm"]) for h in hits] == [("one_bend", 30)]


def test_a_foreign_wire_across_the_run_blocks_it(tmp_path):
    s = (_two_resistors(120, 100).part("T:R", "R4", 110, 90,
                                       ref_at=(113, 80), value_at=(113, 83))
         .wire((110, 93.81), (110, 112)))
    assert s.report(tmp_path)["counts"]["label_where_wire_fits"] == 0


def test_a_wired_net_and_a_four_pin_net_are_not_examined(tmp_path):
    wired = (Sch().part("T:R", "R1", 100, 100).part("T:R", "R2", 120, 100)
             .wire((100, 103.81), (120, 103.81)).label("N1", 110, 103.81))
    assert wired.report(tmp_path)["examined"]["label_where_wire_fits"] == 0
    four = Sch()
    for i in range(4):
        four.part("T:R", f"R{i + 1}", 100 + 20 * i, 100).label("N1", 100 + 20 * i, 103.81)
    rep = four.report(tmp_path)
    assert rep["examined"]["label_where_wire_fits"] == 0
    assert rep["label_net_max_pins"] == 3


# ------------------------------------------------- report-only: the contract

def test_no_composition_kind_is_a_scorer_kind_or_in_a_gate_set():
    from silkrein.schematic.authoring.sch_gd.verification import legibility_floor
    kinds = set(CR.KINDS)
    assert len(kinds) == 8
    assert kinds.isdisjoint({k.value for k in ViolationKind})
    for name in ("LEGIBILITY_KINDS", "RESCUE_KINDS"):
        gate = getattr(legibility_floor, name, None)
        if gate is not None:
            assert kinds.isdisjoint({getattr(k, "value", k) for k in gate}), name


def test_the_scorer_and_the_selector_never_import_the_reporter():
    """The only product importer is ``schematic_inspect`` (the report surface);
    the one build-path caller of the eyeball report turns the block off."""
    import inspect

    from silkrein.authoring.authoring import authored_split_gate
    assert "composition=False" in inspect.getsource(authored_split_gate.label_collisions)
    from tests.util.product_tree import product_files

    files = product_files()
    # the sweep must be reading the moved tree, or it passes on nothing
    assert any(k.endswith("sch/composition_report.py") for k in files), len(files)
    users = []
    for p in files.values():
        if p.name in ("composition_report.py", "composition_sheet.py"):
            continue
        txt = p.read_text()
        if "composition_report" in txt or "composition_sheet" in txt:
            users.append(p.name)
    assert sorted(users) == ["schematic_inspect.py"], users


def test_the_block_rides_the_eyeball_report_and_moves_nothing(tmp_path):
    sch = _pullup_sheet(wired=False).write(tmp_path)
    eye = SI.score_schematic_report(str(sch), lens="eyeball")
    assert eye["ok"] and eye["composition"]["ok"] and eye["composition"]["report_only"]
    assert eye["composition"]["counts"]["pullup_detached"] == 1
    assert set(eye["composition"]["counts"]) == set(CR.KINDS)
    bare = SI.score_schematic_report(str(sch), lens="eyeball", composition=False)
    assert "composition" not in bare
    assert {k: v for k, v in eye.items() if k != "composition"} == bare
    # the production report is unchanged unless asked
    prod = SI.score_schematic_report(str(sch))
    assert "composition" not in prod
    asked = SI.score_schematic_report(str(sch), composition=True)
    assert asked["lex"] == prod["lex"] and asked["summary"] == prod["summary"]
    assert asked["composition"]["counts"] == eye["composition"]["counts"]


def test_diagnose_does_not_carry_the_block(tmp_path):
    """``corpus_render.diagnose`` is the floor's and the rescue ladder's lens."""
    from silkrein.schematic.authoring.sch_gd.verification import corpus_render
    sch = _pullup_sheet(wired=False).write(tmp_path)
    assert set(corpus_render.diagnose(sch, None)) == {"lex", "violations"}


def test_a_reporter_failure_is_reported_not_raised(tmp_path, monkeypatch):
    sch = _pullup_sheet(wired=False).write(tmp_path)

    def boom(*_a, **_k):
        raise RuntimeError("nope")
    monkeypatch.setattr(CR, "composition_report", boom)
    rep = SI.score_schematic_report(str(sch), lens="eyeball")
    assert rep["ok"] and rep["composition"] == {
        "ok": False, "report_only": True, "error": "RuntimeError: nope"}


def test_a_canonical_golden_with_uuid_placeholders_is_readable(tmp_path):
    txt = _pullup_sheet(wired=False).text()
    import re
    canon = tmp_path / "x.canon.sch"
    canon.write_text(re.sub(r'\(uuid "[^"]+"\)', '(uuid "<UUID>")', txt))
    rep = CR.composition_report(canon)
    assert rep["counts"]["pullup_detached"] == 1


# ------------------------------------------- the census names its populations

def _census_script():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "scripts" / "composition_census.py"
    spec = importlib.util.spec_from_file_location("_composition_census_158", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_census_counts_good_placement_as_generated_output():
    """Owner decision on #158: the ``good_placement.kicad_sch`` sheets are
    generated output; ``hand_wired`` is the only human reference. Every stock
    group is classified, and the table prints the classification."""
    cc = _census_script()
    groups = cc.stock_groups()
    assert set(groups) == set(cc.POPULATION)
    assert cc.POPULATION["good_placement"] == cc.GENERATED
    assert [g for g, p in cc.POPULATION.items() if p == cc.HUMAN] == ["hand_wired"]
    assert groups["good_placement"] and groups["hand_wired"]
    assert not set(groups["good_placement"]) & set(groups["hand_wired"])
    empty = dict.fromkeys(CR.KINDS, 0)
    res = {"good_placement": {"sheets": 0, "counts": empty, "examined": empty,
                              "sheets_hit": empty,
                              "population": cc.POPULATION["good_placement"]}}
    row = cc.table(res).splitlines()[2]
    assert row.startswith("| good_placement | generated output |"), row
