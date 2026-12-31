"""#366: a chip whose supply pins the spec leaves open is told in one plain sentence, and the
error that KiCad has for it is the circuit's own."""
from __future__ import annotations

import pytest
from silkrein.authoring.authoring import build_project
from silkrein.authoring.authoring.circuit_erc import circuit_errors, spec_pins, supply_symbols
from silkrein.authoring.authoring.open_supplies import _sentence, open_supplies
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import sheet_text
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests._circuits_366 import written
from tests.test_rule_layout_symbols_366 import _own, _part, _spec

pytestmark = pytest.mark.skipif(not KICAD_CLI or "74xx:74HC14" not in stock_index(),
                                reason="KiCad is not installed")
_SOIC = "Package_SO:SOIC-{}_P1.27mm"
_GATE = f"U1 | 74HC14 | 74xx:74HC14 | {_SOIC.format('14_3.9x8.7mm')}\nR1 | 10k\nJ1 | IO | x3"
_IO = "IN: J1.1 U1.1 R1.1\nOUT: U1.2 J1.2\nGND: J1.3 R1.2"
_NO_SUPPLY = "U1 has no supply: the spec wires neither pin 14 (VCC) nor pin 7 (GND)"
_SENSOR = f"U1 | LM75B | Sensor_Temperature:LM75B | {_SOIC.format('8_3.9x4.9mm')}\nJ1 | IO | x4"
_BUS = "SDA: U1.1 J1.1\nSCL: U1.2 J1.2"


def _drawing(spec) -> Drawing:
    """The sheet before a part is placed."""
    reading = Reading(spec)
    return Drawing(reading.spec, kinds=reading.kinds)


def _told(spec) -> dict[str, str]:
    cat = SymbolCatalog(preloaded=spec.get("_lib_symbols") or {})
    return open_supplies(parse_spec(spec, strict=False), cat, _drawing(spec))


def _built(spec, out):
    """With the refusal of an open supply pin off (#854)."""
    return build_project(spec, out, project_name="p", build_budget_seconds=60,
                         strict_supply_pins=False)


def test_a_package_without_a_supply_has_one_plain_warning(tmp_path):
    r = _built(written(_GATE, _IO), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]["reason"]
    assert r["schematic_erc"]["errors_by_type"] == {"missing_power_pin": 1}     # it stays told
    assert [w for w in r["warnings"] if "supply" in w] == [_NO_SUPPLY]
    assert not any("input power pins" in w for w in r["warnings"])


def test_a_chip_of_one_unit_without_a_supply_is_told_though_kicad_is_silent(tmp_path):
    r = _built(written(_SENSOR, _BUS + "\nGND: J1.4 J1.3"), tmp_path)
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]["reason"]
    assert r["schematic_erc"]["errors_by_type"] == {}
    assert "U1 has no supply: the spec wires neither pin 8 (+Vs) nor pin 4 (GND)" in r["warnings"]


@pytest.mark.parametrize("nets", [
    _BUS + "\n+3V3: U1.8 J1.3\nGND: U1.4 J1.4",
    _BUS + "\n+3V3: U1.8 J1.3"])            # one of the two is there: KiCad's cross says the rest
def test_a_chip_that_has_a_supply_is_not_told(nets):
    assert _told(written(_SENSOR, nets)) == {}


def test_a_wired_supply_unit_is_not_told():
    assert _told(written(_GATE, _IO + " U1.7\nVCC: U1.14")) == {}


@pytest.mark.parametrize("hidden", [True, False])
def test_a_hidden_supply_pin_is_not_open(hidden):
    """KiCad joins it to the net of its name."""
    pins = [("1", "VCC", "power_in", 0, -10.16, 90), ("2", "GND", "power_in", 0, 10.16, 270),
            ("3", "A", "input", -10.16, 0, 0)]
    block = _own("CHIP", pins)
    if hidden:
        block = block.replace("(pin power_in line", "(pin power_in line hide")
    spec = _spec([_part("U1", "my:CHIP"),
                  _part("J1", "Connector_Generic:Conn_01x02", "", "PinHeader_1x02")],
                 {"my:CHIP": block}, A="U1.3 J1.1", B="J1.2")
    assert _told(spec) == ({} if hidden else {
        "U1": "U1 has no supply: the spec wires neither pin 1 (VCC) nor pin 2 (GND)"})


def test_only_a_part_with_a_left_out_supply_excuses_kicads_error():
    spec = written(_GATE, _IO)
    d = _drawing(spec)
    pins = spec_pins(parse_spec(spec, strict=False), spec, d, supply_symbols(sheet_text(d)))

    def row(ref):
        return {"type": "missing_power_pin", "severity": "error",
                "items": [{"description": f"Symbol {ref} [74HC14]"}]}

    assert circuit_errors([row("U1"), row("U2"), {"type": "missing_power_pin", "items": []}],
                          pins) == [_NO_SUPPLY]


def test_like_pins_are_named_once_and_a_long_list_is_cut():
    assert _sentence("U1", {"4": "GND", "2": "VDD", "3": "VDD"}, False) == (
        "U1 has no supply: the spec wires neither pins 2, 3 (VDD) nor pin 4 (GND)")
    assert _sentence("U1", {str(i): f"V{i}" for i in range(6)}, True) == (
        "U1 has open supplies: the spec wires none of pin 0 (V0), pin 1 (V1), pin 2 (V2), "
        "pin 3 (V3) and 2 more")
