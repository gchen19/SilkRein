"""#366 — a part of a rule-drawn sheet that somebody moved by hand: where the wires go round it."""
from __future__ import annotations

import functools
import itertools

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, hold
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import on_segment
from silkrein.schematic.authoring.rule_layout.held import joined_to_a_bus
from silkrein.schematic.authoring.rule_layout.held_ways import shaft

from tests._circuits_366 import circuit, nobody_named, written
from tests.test_sheet_layout_366 import _build, _move

pytestmark = pytest.mark.skipif("74xx:74HC595" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")

HEADERS = written("""
U1 | ATtiny85 | MCU_Microchip_ATtiny:ATtiny85-20S | Package_SO:SOIC-8_5.3x5.3mm_P1.27mm
U2 | 24LC256 | Memory_EEPROM:24LC256 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
R1 | 4.7k
R2 | 4.7k
R3 | 10k
C1 | 100nF
C2 | 100nF
J1 | IN | x4
J2 | OUT | x4
""", """
3V3: J1.1 J2.1 U1.8 U2.8 C1.1 C2.1 R1.1 R2.1 R3.1
DGND: J1.2 J2.2 U1.4 U2.4 U2.1 U2.2 U2.3 U2.7 C1.2 C2.2
SDA: U1.5 U2.5 R1.2 J1.3 J2.3
SCL: U1.7 U2.6 R2.2 J1.4 J2.4
RESET: U1.1 R3.2
""")
_ROWS = "Connector_Generic:Conn_02x0{}_Odd_Even | Connector_PinHeader_2.54mm:PinHeader_2x0{}"
_LINES = [f"D{i}" for i in range(40)]
BUS_CHIP = nobody_named(written(f"""
J1 | J1 | {_ROWS.format(8, 8)}
J2 | J2 | x16
U1 | 74HC245 | 74xx:74HC245 | Package_SO:SOIC-20W_7.5x12.8mm_P1.27mm
R1 | 10k
""", """
GND: J1.16 J2.16 U1.10
VBAT: J1.15 J2.2 U1.20 R1.2
+1V8: J1.13 J2.6
D13: J1.1 J2.3 U1.1
D10: J1.2 J2.1 U1.19
D33: J1.3 J2.5 U1.2 R1.1
D12: J1.4 J2.4 U1.3
D0: J1.5 J2.8 U1.4
D35: J1.6 U1.5
D30: J1.7 J2.10 U1.6
D32: J1.9 J2.9 U1.7
D27: J1.10 J2.12 U1.8
D5: J1.11 J2.11 U1.9
D8: J1.12 J2.14 U1.18
D26: J1.14 U1.17
"""), _LINES, "J3")
BUS_HEADERS = nobody_named(written(f"""
J1 | J1 | x14
J2 | J2 | {_ROWS.format(7, 7)}
J3 | J3 | {_ROWS.format(7, 7)}
""", """
AGND: J1.7 J2.4 J3.2
+5V: J1.12 J2.2 J3.8
VIN: J1.14 J2.10
D0: J1.1 J2.3 J3.3
D1: J1.2 J2.1 J3.1
D2: J1.3 J2.6 J3.5
D3: J1.4 J3.4
D4: J1.5 J2.8 J3.7
D5: J1.6 J2.7
D6: J1.8 J2.11 J3.10
D7: J1.9 J2.9 J3.9
D8: J1.10 J2.13 J3.12
D9: J2.12 J3.11
D10: J1.13 J2.14 J3.13
"""), _LINES)
NAMED_HEADER = written("""
U1 | MCP3201 | Analog_ADC:MCP3201 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
J1 | J1 | x6
""", """
DGND: U1.4 U1.3 J1.1
VCC: U1.8 J1.2
XRAY: U1.7 J1.6
SIG_16: U1.5 J1.3
ZULU: U1.2 J1.4
SIG_52: U1.1 J1.5
""")
SPECS = {"named_header": NAMED_HEADER, "headers": HEADERS,
         "can_sensor_node": circuit("can_sensor_node"),
         "ch340_usb_uart": circuit("ch340_usb_uart")}


@functools.cache
def _drawn(name):
    return draw(SPECS[name], max_seconds=600).drawing


def _over_pins(d):
    """The wires that run over the line of a pin between its tip and its body."""
    lines = [(f"{q.ref}.{q.num}", shaft(d, q)) for r in d.parts for q in d.pins(r)]
    return sorted((n, pin) for n, a, b in d.wires for pin, points in lines
                  if any(on_segment(p, a, b) for p in points))


def _pins_meet(d, ref, dx, dy):
    """Would a pin of the part stand on one of another net there? No wire can help that."""
    there = {q.at: q.net for r in d.parts if r != ref for q in d.pins(r)}
    mine = {(round(q.at[0] + dx, 4), round(q.at[1] + dy, 4)): q.net for q in d.pins(ref)}
    return any(p in there and there[p] != n for p, n in mine.items())


def _moved(d, ref, dx, dy):
    p = d.parts[ref]
    at = p.at_mm[0] + dx, p.at_mm[1] + dy
    return hold(d, {ref: (at, p.rotation_deg, p.mirror)})


@pytest.mark.parametrize("name", SPECS)
def test_no_wire_runs_over_the_line_of_a_pin(name):
    """The build refuses such a sheet, and the user loses the drawing over a small move."""
    d = _drawn(name)
    assert not d.buses
    assert not _over_pins(d)
    seen = 0
    for ref in (r for r in d.parts if r[0] in "JU"):
        for dx, dy in itertools.product((-5.08, -1.27, 2.54), (-2.54, 1.27, 5.08)):
            if _pins_meet(d, ref, dx, dy):
                continue
            out = _moved(d, ref, dx, dy)
            assert not netcheck(out)
            if not metrics(out)["counts"].get("body_overlap"):
                assert not _over_pins(out), (ref, dx, dy)
                seen += 1
    assert seen > 5


def test_a_header_moved_a_little_leaves_the_sheet_with_the_rule_layout(tmp_path):
    assert _build(HEADERS, tmp_path)["sheet_layout"]["drawn_by"] == "rule"
    _move(tmp_path / "p.kicad_sch", "J2", 2.54, 2.54)
    r = _build(HEADERS, tmp_path, sheet_layout="rule")
    block = r["sheet_layout"]
    assert (block["drawn_by"], block["hand_placed"]) == ("rule", ["J2"]), block
    assert r["netlist_partition"]["ok"]
    assert r["schematic_erc"]["errors"] == 0


@pytest.mark.parametrize("spec", [BUS_CHIP, BUS_HEADERS], ids=["chip", "headers"])
def test_no_wire_ends_on_a_bus_after_a_move(spec):
    """KiCad joins a wire, a name or a symbol to the bus it ends on, and calls that an error. The
    way of the bus is sought when the wires to it have their places, and those keep off it."""
    d = draw(spec, max_seconds=600).drawing
    assert d.buses
    assert not joined_to_a_bus(d)
    for ref in (r for r in d.parts if r[0] in "JU"):
        for dx, dy in ((5.08, 2.54), (-7.62, 5.08), (12.7, 0), (-15.24, -10.16), (1.27, 1.27),
                       (0, 25.4), (-38.1, 0), (25.4, 0)):
            if not _pins_meet(d, ref, dx, dy):
                out = _moved(d, ref, dx, dy)
                assert not joined_to_a_bus(out), (ref, dx, dy)
                assert not netcheck(out)


def test_a_name_at_the_old_place_of_a_pin_goes():
    """The wire that led there is of no use when the net is wired without it."""
    d = _drawn("named_header")
    net = "ZULU"
    (at,) = [at for n, at, _s in d.labels if n == net]
    assert at in {q.at for q in d.pins("J1")}
    out = _moved(d, "J1", 0, -12.7)
    tips = {q.at for r in out.parts for q in out.pins(r) if q.net == net}
    wires = [(a, b) for n, a, b in out.wires if n == net]
    loose = [p for w in wires for p in w
             if sum(on_segment(p, *v) for v in wires) == 1 and p not in tips]
    assert not loose
    assert [n for n, *_ in out.labels].count(net) == 1       # and its name is on the sheet still
