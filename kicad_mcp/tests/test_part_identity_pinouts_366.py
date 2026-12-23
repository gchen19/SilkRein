"""#366: a library symbol is believed only when nothing the spec says speaks against its pins.

Each case is a part whose symbol would draw a circuit the board does not have, or a part the
rules used to accuse without reason.
"""
from __future__ import annotations

import pytest

from silkrein.parts.authoring.stock_symbols import (
    _filter_allows,
    stock_index,
    variant_volts,
)
from silkrein.schematic.authoring.part_identity import identify_parts
from silkrein.schematic.authoring.part_identity.kinds import is_strip, strip_pads, symbol_kind

needs_stock = pytest.mark.skipif("Device:R" not in stock_index(),
                                 reason="KiCad's symbol libraries are not installed")

SOT23, SOT223, SO8 = "SOT-23", "SOT-223", "SOIC-8"
CP = "CP_Radial_D8.0mm_P5.00mm"
HEADER = "Connector:Conn_01x03_Pin"


def _strip(n: int) -> str:
    return f"Connector_Generic:Conn_01x{n:02d}"


def _found(ref: str, symbol: str, value: str, footprint: str, pads, **more):
    """``(the part, its one violation or None)`` for a part alone on its nets."""
    if isinstance(pads, str):
        pads = {str(i): net for i, net in enumerate(pads.split(), 1) if net != "-"}
    nets: dict[str, list] = {}
    for pad, net in pads.items():
        nets.setdefault(net, []).append([ref, pad])
    found = identify_parts({
        "parts": [{"ref": ref, "symbol": symbol, "value": value, "footprint": footprint, **more}],
        "nets": [{"name": name, "nodes": nodes} for name, nodes in nets.items()]})
    assert len(found.violations) <= 1
    return found.parts[ref], (found.violations or (None,))[0]


@needs_stock
@pytest.mark.parametrize(("part", "more", "says"), [
    # the author names the pins: declared, or written in the purpose
    (("Q1", _strip(3), "2N7002", SOT23, "LOAD CTRL GND"),
     {"pins": {"1": "D", "2": "G", "3": "S"}}, "the spec says pad 1 is D"),
    (("Q1", _strip(3), "2N7002", SOT23, "LOAD CTRL GND"),
     {"purpose": "Pin 1=D, 2=G, 3=S"}, "the spec says pad 1 is D"),
    # a net is named after another terminal
    (("Q1", _strip(3), "2N7002", SOT23, "LOAD GATE SENSE"), {}, "pad 2 is S and the net is 'GATE'"),
    (("Q1", _strip(3), "MMBT3904", SOT23, "LOAD BASE X"), {}, "pad 2 is E and the net is 'BASE'"),
    (("U1", _strip(3), "AMS1117-3.3", SOT223, "GND VIN VOUT"), {}, "pad 2 is VO"),
    (("U1", _strip(3), "TL431DBZ", SOT23, "FB VOUT GND"), {}, "pad 1 is K and the net is 'FB'"),
    (("U1", _strip(5), "LMV321", "SOT-23-5", "IN+ GND OUT IN- +5V"), {}, "the net is 'IN-'"),
    # the voltages cannot be made
    (("U1", _strip(3), "AMS1117-3.3", SOT223, "GND +5V +3V3"), {}, "make 5 V from 3.3 V"),
    (("U1", _strip(3), "L7805", "TO-220-3_Vertical", "+5V GND +12V"), {}, "make 12 V from 5 V"),
    (("U1", _strip(3), "AMS1117", SOT223, "GND +3V3 +5V"), {}, "is ADJ and is on ground"),
    (("D1", _strip(4), "MB6S", "TO-269AA", "AC1 AC2 GND VBUS"), {}, "its + end would be on 'GND'"),
])
def test_a_library_pinout_the_spec_contradicts_is_not_offered(part, more, says):
    known, hit = _found(*part, **more)
    assert not known.stock.agrees and says in known.stock.why
    assert hit.replacement is None and hit.rejected == known.stock.lib_id
    assert says in hit.message and "Do not swap it in" in hit.message
    # and the names drawn are the author's, not the library's
    if more:
        assert [p.name for p in known.pins.values()] == ["D", "G", "S"]


@needs_stock
@pytest.mark.parametrize(("symbol", "value", "footprint", "nets", "right"), [
    ("Transistor_FET:Q_NMOS_GDS", "2N7002", SOT23, "CTRL GND LOAD", "Transistor_FET:2N7002"),
    ("Transistor_BJT:Q_NPN_BEC", "2N7002", SOT23, "CTRL GND LOAD", "Transistor_FET:2N7002"),
    ("Transistor_FET:Q_NMOS_GSD", "TL431DBZ", SOT23, "K REF GND", "Reference_Voltage:TL431DBZ"),
    ("Timer:NE555D", "AMS1117-3.3", SOT223, "GND +3V3 +5V", "Regulator_Linear:AMS1117-3.3"),
    ("Regulator_Linear:AMS1117", "AMS1117-3.3", SOT223, "GND +3V3 +5V",
     "Regulator_Linear:AMS1117-3.3"),
    ("Regulator_Linear:AMS1117-5.0", "AMS1117-3.3", SOT223, "GND +3V3 +5V",
     "Regulator_Linear:AMS1117-3.3"),
    ("Regulator_Switching:LM2596S-5", "LM2596S-ADJ", "TO-263-5_TabPin3", "VIN SW GND FB GND",
     "Regulator_Switching:LM2596S-ADJ"),
    ("Diode:BAT54A", "BAT54C", SOT23, "+5V VBUS VOUT", "Diode:BAT54C"),
])
def test_a_named_symbol_with_another_parts_pins_is_reported(symbol, value, footprint, nets, right):
    ref = {"T": "Q1", "D": "D1"}.get(symbol[0], "U1")
    ref = "U1" if value.startswith("AMS") else ref
    _part, hit = _found(ref, symbol, value, footprint, nets)
    assert hit.rule == "parts.symbol_wrong_pins" and hit.replacement == right
    assert _found(ref, right, value, footprint, nets)[1] is None


@needs_stock
@pytest.mark.parametrize(("ref", "symbol", "value", "footprint", "nets"), [
    ("U1", "Amplifier_Operational:LM358", "LM393", SO8, "O A B GND C D E +5V"),
    ("D1", "Device:LED", "1N4148", "D_DO-35_SOD27_P7.62mm_Horizontal", "A B"),
])
def test_a_named_symbol_of_another_kind_is_reported(ref, symbol, value, footprint, nets):
    assert _found(ref, symbol, value, footprint, nets)[1].rule == "parts.symbol_wrong_kind"


@needs_stock
def test_a_named_symbol_is_checked_against_the_nets_too():
    _part, hit = _found("U1", "Regulator_Linear:AMS1117-3.3", "AMS1117-3.3", SOT223,
                        "GND VIN VOUT")
    assert hit.rule == "parts.symbol_wrong_pins" and hit.replacement is None


@needs_stock
def test_the_advice_claims_only_what_was_checked():
    fits = _found("U1", _strip(3), "AMS1117-3.3", SOT223, "GND +3V3 +5V")[1].message
    assert "its pin numbers agree with the nets" in fits
    mute = _found("U1", _strip(3), "TL431DBZ", SOT23, "A B C")[1].message
    assert "nothing in the spec contradicts its pin numbers" in mute and "agree" not in mute


@pytest.mark.parametrize("symbol", [
    HEADER, "Connector:Conn_01x03_Socket", "Connector:Conn_01x03_Male",
    "Connector:Screw_Terminal_01x03", "Connector_Generic:Conn_01x03"])
def test_every_header_symbol_is_a_strip_and_proves_no_kind(symbol):
    assert is_strip(symbol) and strip_pads(symbol) == ["1", "2", "3"]
    assert symbol_kind(symbol) is None
    part, hit = _found("Q1", symbol, "XYZ", SOT23, "A B GND")
    assert part.kind == "transistor" and hit.rule == "parts.chip_as_connector"
    for ref, footprint in (("J1", "PinHeader_1x3"), ("U1", "PinHeader_1x03_P2.54mm_Vertical")):
        part, hit = _found(ref, symbol, "IO", footprint, "A B GND")
        assert part.kind == "connector" and hit is None


def test_a_crystal_or_an_oscillator_called_x_is_no_connector():
    part, hit = _found("X1", _strip(2), "16MHz", "Crystal_HC49-U_Vertical", "XI XO")
    assert part.kind == "crystal" and hit.replacement == "Device:Crystal"
    part, hit = _found("X1", _strip(4), "25MHz", "Oscillator_SMD_Abracon_ASE-4Pin_3.2x2.5mm",
                       "EN GND CLK +3V3")
    assert part.kind == "ic" and hit.rule == "parts.strip_without_pin_names"
    assert _found("X1", _strip(2), "PWR", "", "A B")[0].kind == "connector"


@needs_stock
def test_no_device_symbol_is_said_to_be_missing():
    """Every ``Device`` symbol, drawn as itself: the spec names one, so none is told to."""
    index = stock_index()
    names = [lib_id for lib_id in index if lib_id.startswith("Device:") and index.pads(lib_id)]
    assert len(names) > 300
    for lib_id in names:
        pads = {pad: f"N{pad}" for pad in index.pads(lib_id)}
        _part, hit = _found("U1", lib_id, "", "", pads)
        assert hit is None or "names no" not in hit.message, lib_id


@pytest.mark.parametrize(("symbol", "nets", "rule"), [
    ("Device:C", "GND -12V", "parts.unpolarised_symbol"),
    ("Device:C_Polarized", "GND -12V", None),
    ("Device:C_Polarized", "+5V GND", None),
    ("Device:C_Polarized", "-12V GND", "parts.symbol_wrong_polarity"),
    ("Device:C_Polarized", "GND +5V", "parts.symbol_wrong_polarity"),
    ("Device:C_Polarized", "A GND", None)])
def test_a_capacitor_on_a_negative_rail_has_its_plus_on_ground(symbol, nets, rule):
    _part, hit = _found("C1", symbol, "10uF", CP, nets)
    assert (hit and hit.rule) == rule
    if symbol == "Device:C":
        assert hit.replacement == "Device:C_Polarized"
        assert _found("C1", symbol, "10uF", CP, "-12V GND")[1].replacement is None


def test_two_rails_on_a_sensor_make_no_regulator():
    assert _found("U1", _strip(3), "HMC5883", "LCC-16", "+3V3 +1V8 GND")[0].kind == "ic"
    assert _found("U1", _strip(3), "HT7333", "SOT-89-3", "GND +5V +3V3")[0].kind \
        == "linear_regulator"


@pytest.mark.parametrize(("pattern", "package", "fits"), [
    ("SOT?23*", "SOT-23", True), ("SOT?23*", "SOT-223", False), ("SOT?23*", "SOT-323_SC-70", False),
    ("SOT*", "SOT-223", False), ("TO?220*", "TO-92", False), ("TO?220*", "TO-220-3_VERTICAL", True),
    ("SOIC*3.9X4.9MM*P1.27MM*", "SOIC-8", True), ("DIP*W7.62MM*", "SOIC-8", False),
    ("SOIC*3.9X4.9MM*P1.27MM*", "SOIC-8_3.9X4.9MM_P1.27MM", True)])
def test_a_footprint_filter_is_read_with_its_number(pattern, package, fits):
    assert _filter_allows(pattern, package) is fits


def test_the_voltage_a_symbol_name_states():
    said = {name: variant_volts(name) for name in (
        "R:AMS1117-3.3", "R:MCP1700x-330xxTT", "R:LM2596S-ADJ", "R:LM2596S-5", "R:AMS1117",
        "R:AMS1117-5.0", "R:MCP1700x-500xxTT")}
    assert list(said.values()) == ["3.3", "3.3", "ADJ", "5", None, "5", "5"]
