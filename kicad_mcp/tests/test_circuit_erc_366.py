"""#366: an ERC error that lies in the circuit does not cost the rule-drawn sheet; one that lies
in the drawing does."""
from __future__ import annotations

from dataclasses import replace

import pytest
from silkrein.authoring.authoring import build_project, rule_sheet_stage
from silkrein.authoring.authoring.circuit_erc import SpecPins, circuit_errors
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, emission, sheet_text
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests.test_rule_layout_symbols_366 import _erc, _own, _part, _spec

needs_kicad = pytest.mark.skipif(not KICAD_CLI or "Device:R" not in stock_index(),
                                 reason="KiCad is not installed")
OUT, IN, FLAG = ("Symbol U1 Pin 1 [A, Output, Line]", "Symbol U2 Pin 2 [Input, Line]",
                 "Symbol #PWR_f1 Pin 1 [Power output, Line]")
OUT2 = "Symbol U2 Pin 1 [Q, B, Output, Inverted]"
PINS = SpecPins({("U1", "1"): "X", ("U2", "1"): "X", ("U2", "2"): "Y", ("U1", "3"): "X"},
                {("U1", "1"): "output", ("U2", "1"): "output", ("U2", "2"): "input",
                 ("U1", "3"): "output"},
                {("U1", "1"): ("U1", 0, 0), ("U2", "1"): ("U2", 0, 0), ("U2", "2"): ("U2", 0, 5),
                 ("U1", "3"): ("U1", 0, 0)}, {}, {})
PINS = replace(PINS, drawn=PINS.types)                              # drawn as the spec has them


def _row(kind, *items):
    return {"type": kind, "items": [{"description": i} for i in items]}


def test_what_the_circuit_itself_has_is_named_pin_by_pin():
    assert circuit_errors([_row("pin_to_pin", OUT, OUT2), _row("pin_not_driven", IN)], PINS) == [
        "U1 pin 1 (output) and U2 pin 1 (output) are both on 'X'",
        "nothing drives U2 pin 2 (input) on 'Y'"]


@pytest.mark.parametrize("row", [
    _row("pin_to_pin", OUT, FLAG),                                       # our own flag
    _row("pin_to_pin", OUT, OUT.replace("U1", "U9")),                    # no part of the spec
    _row("pin_to_pin", OUT, OUT2.replace("Pin 1", "Pin 2")),             # another net and type
    _row("pin_to_pin", OUT.replace("Output", "Power output"), OUT2),     # a type we gave it
    _row("pin_to_pin", OUT, OUT.replace("Pin 1", "Pin 3")),              # one pin, pulled apart
    _row("power_pin_not_driven", FLAG), _row("pin_not_connected", OUT),
    _row("bus_to_net_conflict", "Horizontal Wire, length 5 mm")])
def test_what_the_drawing_does_is_not_excused(row):
    assert circuit_errors([row], PINS) == []


@pytest.mark.parametrize(("others", "own"), [
    (["output"], True), (["output", "power_out"], False), (["passive"], False), ([], False),
    (["tri_state"], True), (["open_collector"], True), (["open_emitter"], True)])
def test_a_supply_pin_is_the_circuits_matter_only_where_an_output_feeds_it(others, own):
    """Where nothing makes the supply it is our PWR_FLAG that is missing."""
    pads = {("U1", str(i)): kind for i, kind in enumerate(["power_in", *others], 1)}
    pins = SpecPins(dict.fromkeys(pads, "VCC"), pads, {at: at for at in pads}, pads,
                    {"#PWR_p0": "VCC"})
    row = _row("power_pin_not_driven", "Symbol U1 Pin 1 [VCC, Power input, Line]")
    assert circuit_errors([row], pins) == (
        ["the net 'VCC' has no power output for U1 pin 1 (power input); U1 pin 2 is an output"]
        if own else [])
    # KiCad names one reader of the net, and that may be the symbol we put on it
    ours = _row("power_pin_not_driven", "Symbol #PWR_p0 Pin 1 [Power input, Line]")
    assert circuit_errors([ours], pins) == (
        ["the net 'VCC' has no power output for its supply symbol; U1 pin 2 is an output"]
        if own else [])
    flag = _row("power_pin_not_driven", "Symbol #PWR_f0 Pin 1 [Power output, Line]")
    assert circuit_errors([flag], pins) == []
    boxed = replace(pins, drawn={**pads, ("U1", "1"): "unspecified"})   # a type of our own on it
    assert circuit_errors([row, ours], boxed) == []
    alone = replace(pins, types=(only := {**pads, ("U1", "1"): "passive"}), drawn=only)
    assert circuit_errors([ours], alone) == []      # our symbol is the only supply input there


@pytest.mark.parametrize(("others", "own"), [
    ({("U1", "8"): (0, 0)}, True),       # both pads on one point: nothing to draw
    ({("U1", "8"): (0, 5)}, False),      # apart: the wire between them is missing
    ({("U1", "8"): (0, 0), ("R1", "1"): (9, 0)}, False), ({}, False)])
def test_stacked_pads_wired_to_nothing_else_are_open_on_every_sheet(others, own):
    """#1006: two ground pads that share a point, on a net of their own."""
    places = {("U1", "3"): (0, 0), **others}
    types = dict.fromkeys(places, "power_in")
    pins = SpecPins(dict.fromkeys(places, "Net-(U1-GND-Pad3)"), types,
                    {at: (at[0], *xy) for at, xy in places.items()}, types, {})
    said = circuit_errors(
        [_row("pin_not_connected", "Symbol U1 Pin 3 [GND, Power input, Line]")], pins)
    assert said == (["U1 pin 3 (power input) is wired to nothing but the pads on its own point"]
                    if own else [])


def _two_outputs(kind="output"):
    pins = [(n, s, k, *at) for n, s, k, *at in (
        ("1", "GND", "power_in", 10.16, 2.54, 180), ("2", "IN", "passive", -10.16, 0, 0),
        ("3", "VDD", "power_in", -10.16, 2.54, 0), ("4", "OUT", kind, 10.16, 0, 180))]
    return _spec([_part("U1", "my:CHIP"), _part("U2", "my:CHIP"),
                  _part("J1", "Connector_Generic:Conn_01x04", "", "PinHeader_1x04")],
                 {"my:CHIP": _own("CHIP", pins)}, VCC="U1.3 U2.3 J1.1", GND="U1.1 U2.1 J1.2",
                 BOTH="U1.4 U2.4 J1.3", IN="U1.2 U2.2 J1.4")


def _built(spec, out):
    r = build_project(spec, out, project_name="p", strict_footprints=False,
                      build_budget_seconds=60)
    return r["sheet_layout"]["drawn_by"], r


@needs_kicad
def test_two_outputs_on_one_net_ship_with_the_error_in_the_result(tmp_path):
    drawn_by, r = _built(_two_outputs(), tmp_path)
    assert drawn_by == "rule"
    assert r["schematic_erc"]["errors_by_type"] == {"pin_to_pin": 1}
    assert any("U1 pin 4 (output) and U2 pin 4 (output) are both on 'BOTH'" in w
               for w in r["warnings"])


@needs_kicad
def test_an_error_of_the_drawing_still_costs_the_sheet(tmp_path, monkeypatch):
    monkeypatch.setattr(emission, "flag_spot", lambda *_a: None)
    monkeypatch.setattr(emission, "_flag_bank", lambda *_a: [])         # no flag at all
    drawn_by, r = _built(_two_outputs(), tmp_path)
    assert drawn_by == "search"
    assert "ERC has errors" in r["sheet_layout"]["reason"]


@needs_kicad
def test_a_flag_under_the_sheet_reaches_a_net_that_shows_no_name(tmp_path, monkeypatch):
    spec = _two_outputs("passive")
    d = draw(spec).drawing
    d.powers = [g for g in d.powers if g[0] != "VCC"]
    d.labels = [g for g in d.labels if g[0] != "VCC"]
    assert any(n == "VCC" for n, *_ in d.wires)
    monkeypatch.setattr(emission, "flag_spot", lambda *_a: None)
    assert _erc(tmp_path, sheet_text(d)) == []


def _boxed_driver(kind: str) -> dict:
    """U2 is a chip on a header strip: the sheet draws it as a box, with the types the spec
    declares, where the strip has passive pins. Its pin 3 is the only driver of net X."""
    chip = [(n, s, k, *at) for n, s, k, *at in (
        ("1", "GND", "power_in", -10.16, 2.54, 0), ("2", "SDA", "input", -10.16, 0, 0),
        ("3", "VDD", "power_in", 10.16, 2.54, 180), ("4", "OUT", "output", 10.16, 0, 180))]
    strip = {**_part("U2", "Connector_Generic:Conn_01x04", "XYZ9"), "pins": {
        "1": {"name": "VDD", "type": "power_in"}, "2": {"name": "VSS", "type": "power_in"},
        "3": {"name": "DOUT", "type": kind}, "4": {"name": "DIN", "type": "input"}}}
    return _spec([_part("U1", "my:CHIP"), strip], {"my:CHIP": _own("CHIP", chip)},
                 VCC="U1.3 U2.1", GND="U1.1 U2.2", X="U1.2 U2.3", Q="U1.4 U2.4")


@needs_kicad
def test_an_error_that_our_box_makes_is_not_the_circuits(tmp_path):
    """The error names U1 pin 2 alone; what makes it is the type our box gives U2 pin 3."""
    drawn_by, r = _built(_boxed_driver("open_collector"), tmp_path)
    assert drawn_by == "search", r["warnings"]
    assert "ERC has errors" in r["sheet_layout"]["reason"]


@needs_kicad
def test_an_input_that_only_a_pin_of_no_type_drives_gets_a_source_symbol(tmp_path):
    """The box gives U2 pin 3 no type. Without the symbol KiCad calls U1 pin 2 undriven."""
    drawn_by, r = _built(_boxed_driver("unspecified"), tmp_path)
    assert drawn_by == "rule", r["sheet_layout"]["reason"]
    assert r["schematic_erc"]["errors_by_type"] == {}
    assert not any("lie in the circuit" in w for w in r["warnings"])


@needs_kicad
def test_two_gates_of_one_package_tied_together_are_the_circuits_matter(tmp_path):
    """Both outputs stand at the same place of their units."""
    spec = _spec([_part("U1", "Amplifier_Operational:LM358"),
                  _part("J1", "Connector_Generic:Conn_01x05", "", "PinHeader_1x05")],
                 VCC="U1.8 J1.1", GND="U1.4 J1.2", A="U1.3 J1.3", B="U1.5 J1.4",
                 OUT="U1.1 U1.2 U1.6 U1.7 J1.5")
    drawn_by, r = _built(spec, tmp_path)
    assert (drawn_by, r["schematic_erc"]["errors_by_type"]) == ("rule", {"pin_to_pin": 1}), (
        r["sheet_layout"]["reason"])
    assert any("unless a symbol gives a pin the wrong type" in w for w in r["warnings"])


@needs_kicad
def test_a_capacitor_that_touches_a_supply_pin_leaves_it_driven(tmp_path):
    """No wire and no name is on the net between the two."""
    pins = [("1", "GND", "power_in", 10.16, 2.54, 180), ("2", "V-", "power_in", 0, -10.16, 90)]
    spec = _spec([_part("U1", "my:PUMP"), _part("C1", "Device:C")], {"my:PUMP": _own("PUMP", pins)},
                 GND="U1.1 C1.2", **{"Net-(U1-V-)": "U1.2 C1.1"})
    d = Drawing(spec, kinds={"U1": "ic", "C1": "capacitor"})
    d.place("U1", (50.8, 50.8))
    d.place("C1", (50.8, 64.77))
    at = {(r, q.num): q.at for r in d.parts for q in d.pins(r)}
    assert at["U1", "2"] == at["C1", "1"]
    d.powers = [("GND", at["U1", "1"], 90), ("GND", at["C1", "2"], 0)]
    assert _erc(tmp_path, sheet_text(d)) == []


@needs_kicad
def test_an_output_strapped_to_ground_ships_and_the_ground_symbol_stays(tmp_path):
    """KiCad names our ground symbol. The sheet of the search engine has an error there too."""
    pins = [("1", "GND", "power_in", 10.16, 2.54, 180), ("2", "SDA", "bidirectional", -10.16, 0, 0),
            ("3", "VDD", "power_in", -10.16, 2.54, 0), ("4", "SDO", "output", 10.16, 0, 180)]
    spec = _spec([_part("U1", "my:CHIP"), _part("J1", "Connector_Generic:Conn_01x03", "",
                                               "PinHeader_1x03")], {"my:CHIP": _own("CHIP", pins)},
                 VCC="U1.3 J1.1", GND="U1.1 U1.4 J1.2", SDA="U1.2 J1.3")
    drawn_by, r = _built(spec, tmp_path)
    assert drawn_by == "rule", r["sheet_layout"]["reason"]
    assert any("'GND' has no power output" in w and "U1 pin 4 is an output" in w
               for w in r["warnings"])


@needs_kicad
def test_an_unnamed_ground_with_an_output_on_it_is_a_wire_and_its_error_is_told(tmp_path):
    """Nobody called the net a ground, and an output drives it: no symbol, no name of ours."""
    pins = [("1", "GND", "power_in", 10.16, 2.54, 180), ("2", "SDA", "bidirectional", -10.16, 0, 0),
            ("3", "VDD", "power_in", -10.16, 2.54, 0), ("4", "SDO", "output", 10.16, 0, 180)]
    net = "Net-(J1-Pin_2)"
    spec = _spec([_part("U1", "my:CHIP"), _part("U2", "my:CHIP"),
                  _part("J1", "Connector_Generic:Conn_01x03", "", "PinHeader_1x03")],
                 {"my:CHIP": _own("CHIP", pins)}, VCC="U1.3 U2.3 J1.1", SDA="U1.2 U2.2 J1.3",
                 X="U2.4", **{net: "U1.1 U2.1 U1.4 J1.2"})
    drawn_by, r = _built(spec, tmp_path)
    assert drawn_by == "rule", r["sheet_layout"]["reason"]
    said = [w for w in r["warnings"] if "no power output" in w]
    assert len(said) == 1 and repr(net) in said[0], r["warnings"]
    assert r["sheet_layout"]["renamed_nets"] == {}
    assert net not in {n for n, *_ in draw(spec).drawing.powers}


@needs_kicad
def test_a_second_ground_that_an_output_makes_is_a_wire_with_its_name(tmp_path):
    """An output gives AGND and no pin reads it as a supply. A ground symbol there would be the
    only thing that KiCad finds wrong with the sheet."""
    pins = [("1", "OUT", "output", 10.16, 0, 180), ("2", "COMMON", "power_in", 0, -10.16, 90),
            ("3", "IN", "power_in", -10.16, 0, 0)]
    spec = _spec([_part("U1", "my:SPLIT"), _part("C1", "Device:C"),
                  _part("J1", "Connector_Generic:Conn_01x03", "", "PinHeader_1x03")],
                 {"my:SPLIT": _own("SPLIT", pins)}, VCC="U1.3 J1.1 C1.1", GND="U1.2 J1.2 C1.2",
                 AGND="U1.1 J1.3")
    drawn_by, r = _built(spec, tmp_path)
    assert drawn_by == "rule", r["sheet_layout"]["reason"]
    assert r["schematic_erc"]["errors_by_type"] == {}
    assert not any("no power output" in w for w in r["warnings"])
    d = draw(spec).drawing
    assert {n for n, *_ in d.powers} == {"VCC", "GND"}
    assert "AGND" in {n for n, *_ in d.labels}


@needs_kicad
@pytest.mark.parametrize("net", ["GND", "AGND"])
def test_the_one_ground_is_a_wire_too_when_a_plain_output_makes_it(net, tmp_path):
    """No pin reads it as a supply. A ground symbol there would be the only thing that KiCad finds
    wrong, and the sheet of the search engine has that error as well."""
    pins = [("1", "OUT", "output", 10.16, 0, 180), ("2", "IN", "passive", -10.16, 0, 0)]
    spec = _spec([_part("U1", "my:DRIVER"), _part("R1", "Device:R"),
                  _part("J1", "Connector_Generic:Conn_01x02", "", "PinHeader_1x02")],
                 {"my:DRIVER": _own("DRIVER", pins)}, A="U1.2 J1.1", **{net: "U1.1 J1.2 R1.1"},
                 B="R1.2")
    d = draw(spec).drawing
    assert net not in {n for n, *_ in d.powers}
    assert net in {n for n, *_ in d.labels}
    drawn_by, r = _built(spec, tmp_path)
    assert drawn_by == "rule", r["sheet_layout"]["reason"]
    assert r["schematic_erc"]["errors_by_type"] == {}


@needs_kicad
def test_one_warning_names_all_capacitors_the_spec_says_nothing_about(tmp_path):
    parts = [_part("U1", "Regulator_Linear:L7805"), *(_part(r, "Sensor_Temperature:LM75B")
                                                     for r in ("U2", "U3")),
             *(_part(r, "Device:C", "100nF") for r in ("C1", "C2")),
             _part("J1", "Connector_Generic:Conn_01x04", "", "PinHeader_1x04")]
    nets = {"+12V": "U1.1 J1.1 C2.1", "+5V": "U1.3 U2.8 U3.8 C1.1", "SDA": "U2.1 U3.1 J1.3",
            "GND": "U1.2 U2.4 U3.4 C1.2 C2.2 J1.2", "SCL": "U2.2 U3.2 J1.4"}
    report = draw(_spec(parts, **nets)).report
    rule = next(q for q in report.rules if q.id == "O4")
    said = rule_sheet_stage._unsaid(replace(report, rules=(
        replace(rule, met=None, undecided=("C1, C4 on +5V", "C9 on +3V3")),)))
    (only,) = said
    assert only == ("the spec does not say which chip these capacitors serve: C1, C4 on +5V; "
                    'C9 on +3V3. Add "decouples" to each of them')
    assert rule_sheet_stage._unsaid(replace(report, rules=())) == []
