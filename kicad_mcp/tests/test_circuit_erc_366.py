"""#366: an ERC error that lies in the circuit does not cost the rule-drawn sheet; one that lies
in the drawing does."""
from __future__ import annotations

import pytest
from silkrein.authoring.authoring import build_project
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
                 ("U1", "3"): ("U1", 0, 0)}, {})
PINS = SpecPins(PINS.nets, PINS.types, PINS.places, PINS.types)     # drawn as the spec has them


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
    (["output"], True), (["output", "power_out"], False), (["passive"], False), ([], False)])
def test_a_supply_pin_is_the_circuits_matter_only_where_an_output_feeds_it(others, own):
    """Where nothing makes the supply it is our PWR_FLAG that is missing."""
    pads = {("U1", str(i)): kind for i, kind in enumerate(["power_in", *others], 1)}
    pins = SpecPins(dict.fromkeys(pads, "VCC"), pads, {at: at for at in pads}, pads)
    row = _row("power_pin_not_driven", "Symbol U1 Pin 1 [VCC, Power input, Line]")
    assert circuit_errors([row], pins) == (
        ["the net 'VCC' has no power output for U1 pin 1 (power input); U1 pin 2 is an output"]
        if own else [])
    ours = _row("power_pin_not_driven", "Symbol #PWR_p0 Pin 1 [Power input, Line]")
    assert circuit_errors([ours], pins) == []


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
@pytest.mark.parametrize("kind", ["unspecified", "open_collector"])
def test_an_error_that_our_box_makes_is_not_the_circuits(kind, tmp_path):
    """The error names U1 pin 2 alone; what makes it is the type our box gives U2 pin 3."""
    drawn_by, r = _built(_boxed_driver(kind), tmp_path)
    assert drawn_by == "search", r["warnings"]
    assert "ERC has errors" in r["sheet_layout"]["reason"]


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
