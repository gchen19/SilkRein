"""#366: what an engineer would not sign on a rule-drawn sheet.

Each circuit here was once drawn with the fault the test looks for. The checks measure the
drawing, not the search: which side a part stands on, what a wire joins, what a note says.
"""
from __future__ import annotations

import copy
import functools
import itertools
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.part_identity import identify_parts
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import pieces
from silkrein.schematic.authoring.rule_layout.notes import wire_leads_to, wire_shows

from tests._circuits_366 import circuit, nobody_named

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")


@functools.cache
def _sheet(name: str):
    """The drawing of a circuit with the centre of every part and what each pin is wired to."""
    result = draw(circuit(name))
    d = result.drawing
    assert d is not None, result.report.declined
    at = {}
    for ref in d.parts:
        x0, y0, x1, y1 = d.body(ref)
        at[ref] = ((x0 + x1) / 2, (y0 + y1) / 2)
    wire, _find, _names = pieces(d)
    pins = {(r, q.num): q for r in d.parts for q in d.pins(r)}
    rules = {r.id: r for r in result.report.rules}
    return SimpleNamespace(d=d, at=at, wire=wire, pins=pins, rules=rules,
                           notes=[t for t, _p in d.notes], report=result.report)


def _x(sheet, *refs):
    return [sheet.at[r][0] for r in refs]


# --- O4: whose capacitor it is ----------------------------------------------------

@pytest.mark.parametrize(("name", "served"), [
    ("can_sensor_node", {"C3": ("U1", "4"), "C4": ("U2", "8")}),
    ("usb_5v_ldo_mcu", {"C3": ("U2", "8")}),
    ("lcd_bus", {"C1": ("U1", "1"), "C2": ("DS1", "2")}),
    ("ch340_usb_uart", {"C2": ("U1", "16")}),              # not the ESD array on the same rail
])
def test_a_bypass_capacitor_stands_at_the_chip_it_serves(name, served):
    s = _sheet(name)
    for cap, chip in served.items():
        assert s.wire[cap, "1"] == s.wire[chip]
        a, b = s.at[cap], s.pins[chip].at
        assert abs(a[0] - b[0]) < 15, f"{cap} is far from {chip[0]}"
        assert abs(a[1] - b[1]) < 25, f"{cap} is far from {chip[0]}"
    assert s.rules["O4"].met is not False


def _bypass_rule(cap, spec, more=()):
    """O4 on the USB sheet, with the wire of ``cap`` to its rail taken off when one is named, and
    the wires ``more`` added."""
    from silkrein.schematic.authoring.rule_layout.model import Model
    from silkrein.schematic.authoring.rule_layout.reading import Reading
    from silkrein.schematic.authoring.rule_layout.rules import check_rules
    s = _sheet("usb_5v_ldo_mcu")
    d = copy.copy(s.d)
    own = cap and s.pins[cap, "1"].at
    d.wires = [w for w in s.d.wires if not (w[0] == "+3V3" and own in w[1:])]
    d.wires += more
    d.notes = []
    return next(r for r in check_rules(d, Model(spec, Reading(spec))) if r.id == "O4")


def test_a_wire_to_the_regulator_alone_shows_no_bypass():
    """The regulator that makes a rail is not what its small capacitor is there for: C2 is wired to
    U1, which makes +3V3, and U2 hangs on that rail too. The spec does not say whose it is, so the
    rule is neither met nor missed."""
    s = _sheet("usb_5v_ldo_mcu")
    assert s.wire["C2", "1"] == s.wire["U1", "5"] != s.wire["U2", "8"]
    rule = _bypass_rule(None, circuit("usb_5v_ldo_mcu"))
    assert (rule.met, rule.findings, rule.undecided) == (None, (), ("C2 on +3V3",))
    assert "O4" not in {r.id for r in s.report.missed}


def test_a_wire_shows_the_chip_that_the_spec_names_only_when_it_leads_there():
    """C2 is wired to the regulator U1, far from the chip U2 or not joined to it."""
    spec = copy.deepcopy(circuit("usb_5v_ldo_mcu"))
    cap = next(p for p in spec["parts"] if p["ref"] == "C2")
    cap["decouples"] = "U1"
    assert _bypass_rule(None, spec).met
    cap["decouples"] = "U2"
    assert _bypass_rule(None, spec).findings == ("nothing shows which pin C2 serves",)
    s = _sheet("usb_5v_ldo_mcu")
    pin, near = s.pins["C2", "1"], s.pins["U1", "5"].at
    d = copy.copy(s.d)
    on = [("+3V3", near, s.pins["U2", "8"].at)]
    assert not _bypass_rule(None, spec, on).met           # joined, but behind the regulator
    d.wires = [*d.wires, *on]
    assert wire_leads_to(d, pin, "U1") and not wire_leads_to(d, pin, "U2")


def test_a_long_wire_shows_no_more_than_the_note_beside_it():
    """The note then names the rail alone, and the rule is left open for the same capacitor."""
    s = _sheet("usb_5v_ldo_mcu")
    pin = s.pins["C3", "1"]
    assert wire_shows(s.d, pin, {"U2"}) and not wire_shows(s.d, pin, {"U1"})
    d = copy.copy(s.d)
    chip = s.pins["U2", "8"].at
    own = [w for w in d.wires if w[0] == "+3V3"]
    x, y = pin.at
    d.wires = [w for w in d.wires if w not in own]
    d.wire("+3V3", pin.at, (x, y - 127), (chip[0], y - 127), chip)
    assert not wire_shows(d, pin, {"U2"})                  # joined, and out of sight


def test_a_capacitor_of_a_named_chip_that_nothing_shows_is_a_miss():
    spec = circuit("usb_5v_ldo_mcu")
    assert _bypass_rule("C3", spec).undecided == ("C2, C3 on +3V3",)
    next(p for p in spec["parts"] if p["ref"] == "C3")["decouples"] = "U2.8"
    rule = _bypass_rule("C3", spec)
    assert (rule.met, rule.findings) == (False, ("nothing shows which pin C3 serves",))
    assert rule.undecided == ("C2 on +3V3",)


@pytest.mark.parametrize("name", ["ldo_strip_sot223", "ldo_strip_by_purpose"])
def test_the_output_capacitor_stands_behind_its_regulator(name):
    s = _sheet(name)
    j1, u1, c2, u2 = _x(s, "J1", "U1", "C2", "U2")
    assert j1 < u1 < c2 < u2
    assert not any("C2" in t for t in s.notes)


# --- O3: the feedback of an amplifier ---------------------------------------------

@pytest.mark.parametrize("name", ["opamp_noninv_filter", "opamp_inverting_vref", "tia"])
def test_nothing_crosses_the_feedback(name):
    assert _sheet(name).rules["O3"].met


# --- supplies come in on the left and leave on the right ---------------------------

@pytest.mark.parametrize(("name", "left", "right"), [
    ("buck_lm2596", "J1", "J2"),                            # behind the coil
    ("boost_tps61040", "J1", "J2"),                         # behind the diode
    ("highside_pfet_npn", "J1", "J2"),                      # through the transistor
    ("reverse_protected_7805", "J1", "J2"),                 # through a fuse and a diode
    ("buck_strip", "J1", "J2"),
])
def test_supply_connectors_stand_at_their_edge(name, left, right):
    s = _sheet(name)
    order = sorted(s.at, key=lambda r: s.at[r][0])
    assert (order[0], order[-1]) == (left, right)
    assert s.rules["O14"].met


def test_a_supply_connector_in_the_middle_breaks_the_rule():
    result = draw(circuit("buck_lm2596"))
    d = result.drawing
    pins = {q.num: q.at for q in d.pins("J2")}
    d.wires[:] = [w for w in d.wires if pins["1"] not in w[1:]]
    x, y = next(q.at for q in d.pins("C2") if q.net == "+5V")
    left = (x - 25.4, y - 50.8)
    d.wire("+5V", (x, y), (x, left[1]))
    d.wire("+5V", (x, left[1]), left)
    here = d.parts["J2"].at_mm
    move = (left[0] - pins["1"][0], left[1] - pins["1"][1])
    d.place("J2", (here[0] + move[0], here[1] + move[1]), d.parts["J2"].rotation_deg,
            d.parts["J2"].mirror)
    rule = next(r for r in result.check(d).rules if r.id == "O14")
    assert any("J2 does not stand right of" in f for f in rule.findings)


@pytest.mark.parametrize("name", ["buck_strip", "buck_strip_named", "buck_lm2596"])
def test_the_catch_diode_stands_between_the_switch_and_the_coil(name):
    s = _sheet(name)
    chip, diode, coil = _x(s, "U1", "D1", "L1")
    assert chip < diode < coil
    ends = [q.at for (r, _n), q in s.pins.items() if r == "L1"]
    assert ends[0][1] == ends[1][1], "the coil lies in the line of the output"


# --- O7: names at the pins, and buses ----------------------------------------------

def test_the_lines_from_a_controller_to_a_latch_have_their_names_at_the_pins():
    s = _sheet("mcu_latch_bus")
    assert s.rules["O7"].met
    assert not s.d.buses
    said = [n for n, *_ in s.d.labels]
    for i in range(8):
        assert said.count(f"AD{i}") == 2
    pins = identify_parts(circuit("mcu_latch_bus")).parts["U1"].pins
    assert len({pins[str(n)].role for n in range(2, 10)}) == 1   # AD0 is no address strap here


def test_a_line_left_off_the_bus_breaks_the_rule():
    lines = [f"AD{i}" for i in range(8)]
    result = draw(nobody_named(circuit("mcu_latch_bus"), lines, "J7", "J8", "J9"))
    assert next(r for r in result.report.rules if r.id == "O7").met
    d = result.drawing
    (line, *_ends) = next(w for w in d.wires if w[0] in d.buses[0][0])
    ends = {p for n, *way in d.wires for p in way if n == line}
    d.bus_entries = [e for e in d.bus_entries if e[0] not in ends]
    rule = next(r for r in result.check(result.drawing).rules if r.id == "O7")
    assert not rule.met


# --- repeated blocks ----------------------------------------------------------------

@pytest.mark.parametrize(("name", "groups"), [
    ("rgb_led_fets", [("Q1", "R1", "D1", "R4"), ("Q2", "R2", "D2", "R5"),
                      ("Q3", "R3", "D3", "R6")]),
    ("level_shift_bss138", [("Q1", "R1", "R2"), ("Q2", "R3", "R4")]),
])
def test_repeated_channels_look_the_same(name, groups):
    s = _sheet(name)
    shapes = []
    for hub, *rest in groups:
        x, y = s.at[hub]
        shapes.append([(round(s.at[r][0] - x), round(s.at[r][1] - y)) for r in rest])
    for a, b in itertools.pairwise(shapes):
        assert all(abs(p[0] - q[0]) <= 3 and abs(p[1] - q[1]) <= 8
                   for p, q in zip(a, b, strict=True)), shapes
    xs = {round(s.at[g[0]][0]) for g in groups}
    assert len(xs) == 1, "over each other"


def test_a_bridge_of_transistors_is_left_to_the_other_engine():
    result = draw(circuit("hbridge_discrete"))
    assert result.drawing is None
    assert "Q1 over Q3" in result.report.declined


# --- O12: tags ----------------------------------------------------------------------

@pytest.mark.parametrize(("name", "net"), [
    ("ne555_blinker", "OUT"), ("eeprom_mcu_strips", "RST"), ("usb_5v_ldo_mcu", "RST"),
    ("lcd_bus", "NRST"), ("lcd_bus", "BL_A"),
])
def test_a_net_that_ends_here_has_no_tag(name, net):
    """Its author's name may stand on its wire; that joins nothing and is no tag."""
    s = _sheet(name)
    assert net not in {n for n, *_ in s.d.labels} - s.d.named
    assert all(n != net or any(k == net and a[1] == at[1] == b[1] and
                               min(a[0], b[0]) <= at[0] <= max(a[0], b[0]) for k, a, b in s.d.wires)
               for n, at, *_ in s.d.labels), "the name is on the wire"
    assert net not in {n for n, *_ in s.d.powers}, "a lamp behind a resistor is no supply"
    assert s.rules["O12"].met


def test_a_loose_tag_breaks_the_rule():
    result = draw(circuit("ne555_blinker"))
    d = result.drawing
    at = next(q.at for r in d.parts for q in d.pins(r) if q.net == "OUT")
    d.label("OUT", at, "right")
    rule = next(r for r in result.check(d).rules if r.id == "O12")
    assert rule.findings == ("OUT ends on this sheet and carries a tag",)


def test_a_one_letter_pin_name_does_not_name_the_net():
    s = _sheet("can_transceiver")
    assert "CAN_RX" in {n for n, *_ in s.d.labels}         # the pin is called R


# --- a part that is neither a chip nor a branch --------------------------------------

@pytest.mark.parametrize("symbol", ["Connector_Generic:Conn_01x03", "Diode:BAT54C"])
def test_a_diode_pair_that_makes_a_supply_is_drawn(symbol):
    """The capacitor of the supply once went to a pin on the bottom of the pair, and was lost."""
    spec = circuit("bat54c_or")
    spec["parts"][0]["symbol"] = symbol
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert result.drawing.parts["D1"].symbol == "Diode:BAT54C"
    assert "C1" in result.drawing.parts


def test_the_name_of_a_net_is_inside_the_outline_of_its_block():
    folder = Path(__file__).parent / "datasets" / "hand_authored_references" / "mosfet_gate_drive"
    d = draw(json.loads((folder / "spec.json").read_text())).drawing
    x0, y0, x1, y1 = dict(d.regions)["MCU"]
    a0, b0, a1, b1 = d.label_box(*next(q for q in d.labels if q[0] == "SENSE"))
    assert x0 < a0 < a1 < x1
    assert y0 < b0 < b1 < y1
