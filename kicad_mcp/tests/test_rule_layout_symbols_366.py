"""#366: the symbols the rule layout keeps, where it hangs no PWR_FLAG, and rails that stay joined.

A spec read from a KiCad sheet carries a copy of every symbol. A copy of KiCad's own is no
project symbol, and a box is only for a chip nobody can name or a symbol nobody can read.
"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest
from silkrein.core.authoring.netlist_partition import check_netlist_partition
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.part_identity import identify_parts
from silkrein.schematic.authoring.rule_layout import draw, emission, sheet_text, undriven_nets
from silkrein.schematic.authoring.rule_layout import rails as rail_module
from silkrein.schematic.authoring.rule_layout.box import BoxPlan
from silkrein.schematic.authoring.rule_layout.box_need import stock_copy
from silkrein.schematic.authoring.rule_layout.builder import Builder
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.counts import metrics
from silkrein.schematic.authoring.rule_layout.grid import drawn_width
from silkrein.schematic.authoring.rule_layout.loops import drop_idle, idle_nets
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.notes import _bypass
from silkrein.schematic.authoring.rule_layout.paint import draw_bank, tidy
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing
from silkrein.schematic.authoring.rule_layout.split_nets import HALF, halves
from silkrein.schematic.authoring.rule_layout.stacked import hide_repeated
from silkrein.schematic.authoring.rule_layout.unnamed import footprint_pads
from silkrein.schematic.authoring.sch_gd.verification.netlist import KICAD_CLI

from tests._circuits_366 import nobody_named

pytestmark = pytest.mark.skipif("Amplifier_Operational:TLV2371DBV" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
needs_cli = pytest.mark.skipif(not KICAD_CLI, reason="kicad-cli is not installed")
SCORE = Path(__file__).resolve().parents[2] / "experiments" / "open_schematics_366" / "score.py"


def _block(lib: str) -> str:
    cat = SymbolCatalog()
    cat.ensure(lib)
    return cat.block(lib)


def _part(ref, symbol, value="", footprint=""):
    return {"ref": ref, "value": value or symbol.partition(":")[2], "symbol": symbol,
            "footprint": footprint}


def _spec(parts, own=None, **nets):
    """A spec that carries its symbols, as one read from a sheet does; ``own`` are the project's."""
    libs = {p["symbol"]: _block(p["symbol"]) for p in parts if p["symbol"] not in (own or {})}
    return {"parts": parts, "_lib_symbols": {**libs, **(own or {})},
            "nets": [{"name": n, "nodes": [q.split(".") for q in ends.split()]}
                     for n, ends in nets.items()]}


def _boxes(spec) -> dict[str, str]:
    return {s.ref: s.why for s in Reading(spec).substitutions if s.how == "box"}


def _own(name: str, pins, size=1.27, half=7.62) -> str:
    """A square project symbol; ``pins`` are ``(number, name, type, x, y, angle)``."""
    font = f"(effects (font (size {size} {size})))"
    drawn = "\n".join(f'(pin {kind} line (at {x} {y} {turn}) (length 2.54) (name "{said}" {font}) '
                      f'(number "{num}" {font}))' for num, said, kind, x, y, turn in pins)
    return (f'(symbol "my:{name}" (pin_names (offset 1.016)) (exclude_from_sim no) (in_bom yes) '
            f'(on_board yes)\n(property "Reference" "U" (at 0 10 0) {font})\n'
            f'(property "Value" "{name}" (at 0 9 0) {font})\n(symbol "{name}_0_1" '
            f"(rectangle (start -{half} {half}) (end {half} -{half}) (stroke (width 0.254) "
            f'(type default)) (fill (type background))))\n(symbol "{name}_1_1" {drawn}))')


# --- symbols that stay ----------------------------------------------------------

def test_a_carried_copy_of_kicads_own_symbol_is_never_a_box():
    spec = _spec([_part("U1", "Amplifier_Operational:TLV2371DBV"),
                  _part("M1", "Motor:Stepper_Motor_unipolar_5pin"),
                  _part("U2", "Regulator_Linear:L7805"), _part("J1", "Connector_Generic:Conn_01x08",
                                                              "", "PinHeader_1x08")],
                 VIN="U2.1 J1.1", GND="U2.2 J1.2 U1.2", VCC="U2.3 U1.5 M1.3", OUT="U1.1 U1.4 M1.1",
                 IN="U1.3 J1.3", A="M1.2 J1.4", B="M1.4 J1.5", C="M1.5 J1.6")
    assert _boxes(spec) == {}


def test_a_copy_is_known_by_its_pins_not_by_its_name_alone():
    index, lib = stock_index(), "Regulator_Linear:L7805"
    block = _block(lib)
    assert stock_copy(lib, block, index)
    assert stock_copy("mine:L7805", block.replace(lib, "mine:L7805"), index)
    assert not stock_copy("mine:Other", block, index)
    turned = re.sub(r'\(number "([13])"', lambda m: f'(number "{4 - int(m[1])}"', block)
    assert turned != block
    assert not stock_copy(lib, turned, index, "linear_regulator")


_SIDES = (("1", "GND", "power_in", 10.16, 2.54, 180), ("2", "SDA", "bidirectional", -10.16, 0, 0),
          ("3", "VDD", "power_in", -10.16, 2.54, 0), ("4", "INT", "output", 10.16, 0, 180))


def _sensor(pins, ground="", **more):
    return _spec([_part("U1", "my:CHIP"), _part("J1", "Connector_Generic:Conn_01x04", "",
                                               "PinHeader_1x04")],
                 {"my:CHIP": _own("CHIP", pins, **more)},
                 VCC="U1.3 J1.1", GND=f"U1.1 J1.2 {ground}", SDA="U1.2 J1.3", INT="U1.4 J1.4")


def _fed_from_the_right():
    """The pins of ``_SIDES`` with the two sides exchanged."""
    return [(n, name, kind, -x, y, 180 - turn) for n, name, kind, x, y, turn in _SIDES]


def test_a_plain_rectangle_whose_pins_stand_against_the_flow_is_sorted_by_function():
    assert _boxes(_sensor(_SIDES)) == {}
    spec = _sensor(_fed_from_the_right())
    assert _boxes(spec) == {"U1": "its pins stand against the flow"}
    outline = "(rectangle (start -7.62 7.62) (end 7.62 -7.62) "
    lines = "".join(f"(polyline (pts (xy {a}) (xy {b})) (stroke (width 0) (type default)))"
                    for a, b in (("-7.62 7.62", "7.62 7.62"), ("7.62 7.62", "7.62 -7.62"),
                                 ("7.62 -7.62", "-7.62 -7.62"), ("-7.62 -7.62", "-7.62 7.62")))
    block = spec["_lib_symbols"]["my:CHIP"]
    assert outline in block
    whole = re.search(r"\(rectangle .*?\(fill \(type \w+\)\)\)", block)[0]
    spec["_lib_symbols"]["my:CHIP"] = block.replace(whole, lines)       # as other tools write it
    assert _boxes(spec) == {"U1": "its pins stand against the flow"}


@pytest.mark.parametrize("more", [
    "(circle (center 0 0) (radius 2) (stroke (width 0) (type default)) (fill (type none)))",
    "(polyline (pts (xy -2 0) (xy 2 0)) (stroke (width 0) (type default)) (fill (type none)))"])
def test_a_symbol_that_draws_more_than_a_rectangle_keeps_its_pins(more):
    spec = _sensor(_fed_from_the_right())
    block = spec["_lib_symbols"]["my:CHIP"]
    spec["_lib_symbols"]["my:CHIP"] = block.replace("(rectangle ", more + " (rectangle ", 1)
    assert _boxes(spec) == {}


@pytest.mark.parametrize("more", [
    "", "(circle (center 0 0) (radius 2) (stroke (width 0) (type default)) (fill (type none)))"])
def test_package_order_on_a_plain_rectangle_is_no_miss(more):
    """A shunt reference with all of its pins on the sides, as a rectangle and as a picture."""
    pins = [("1", "K", "passive", -10.16, 2.54, 0), ("2", "REF", "input", -10.16, 0, 0),
            ("3", "A", "passive", 10.16, 2.54, 180)]
    body = _own("TL431", pins).replace("(rectangle ", more + " (rectangle ", 1)
    parts = [_part("U1", "my:TL431", "TL431", "Package_TO_SOT_SMD:SOT-23"),
             *(_part(r, "Device:R", "10k") for r in ("R1", "R2", "R3")),
             _part("J1", "Connector_Generic:Conn_01x03", "", "PinHeader_1x03")]
    report = draw(_spec(parts, {"my:TL431": body}, VCC="R1.1 J1.1", VREF="R1.2 U1.1 R2.1 J1.2",
                        FB="U1.2 R2.2 R3.1", GND="U1.3 R3.2 J1.3")).report
    assert not report.substitutions
    found = [f for m in report.missed if m.id == "O14" for f in m.findings if "U1" in f]
    assert bool(found) == bool(more)


def test_a_regulator_keeps_its_symbol_whichever_side_it_is_fed_from():
    pins = [("1", "GND", "power_in", 0, -10.16, 90), ("2", "VOUT", "power_out", -10.16, 0, 0),
            ("3", "VIN", "power_in", 10.16, 0, 180)]
    spec = _spec([_part("U1", "my:REG"), _part("J1", "Connector_Generic:Conn_01x03", "",
                                              "PinHeader_1x03")], {"my:REG": _own("REG", pins)},
                 GND="U1.1 J1.1", **{"+3V3": "U1.2 J1.2", "+5V": "U1.3 J1.3"})
    assert _boxes(spec) == {}


def _breakout(name, typed):
    """A chip whose pins all run to one header. The symbol has pins 1 to 4 on the left and 8 to 5
    on the right; ``name`` gives the name of a pin and ``typed`` its type."""
    places = [*((n, -10.16, 5.08 - 2.54 * i, 0) for i, n in enumerate("1234")),
              *((n, 10.16, 5.08 - 2.54 * i, 180) for i, n in enumerate("8765"))]
    pins = [(n, name(n), typed(n), *at) for n, *at in places]
    net = {n: f"N{9 - int(n)}" for n in "12345678"}              # the names run the other way
    spec = _spec([_part("U1", "my:CHIP"), _part("J1", "Connector_Generic:Conn_01x08", "",
                                               "PinHeader_1x08")],
                 {"my:CHIP": _own("CHIP", pins)}, **{net[n]: f"U1.{n} J1.{n}" for n in net})
    reading = Reading(spec)
    reading._box_for(Drawing(reading.spec, kinds=reading.kinds), "U1", "for this test")
    plan = Model(spec, reading).plan["U1"]
    return {side: [pad for pad, _net in row] for side, row in plan.side.items() if row}


def test_a_box_leaves_a_signal_nobody_knows_where_its_symbol_has_it():
    """Nothing says what the pins do: they keep their sides, and their order goes by the symbol and
    not by the names of the nets. A pin that is known still stands where its function wants it."""
    assert _breakout(lambda n: f"ZED{n}", lambda _n: "passive") == {
        "L": ["1", "2", "3", "4"], "R": ["8", "7", "6", "5"]}
    known = _breakout(lambda n: "OUT" if n == "2" else f"ZED{n}",
                      lambda n: "output" if n == "2" else "passive")
    assert known["L"] == ["1", "3", "4"]
    assert known["R"] == ["2", "8", "7", "6", "5"]


@needs_cli
@pytest.mark.parametrize("case", ["one", "two", "pins"])
def test_a_chip_whose_symbol_the_spec_leaves_out_is_drawn(case, tmp_path):
    """The symbol guessed for it has two pins, and the nets are on eight."""
    chip = {"value": "XYZ9", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"}
    if case == "pins":
        chip["pins"] = {"1": {"name": "VDD", "type": "power_in"}, "3": {"name": "OUT",
                                                                       "type": "output"}}
    head = _part("J1", "Connector_Generic:Conn_01x08", "", "PinHeader_1x08")
    ends = {f"N{i}": f"U1.{i} J1.{i}" for i in range(1, 9)}
    if case == "two":
        ends = {f"N{i}": f"U1.{i} {'U2' if i < 5 else 'J1'}.{i}" for i in range(1, 9)}
        ends |= {f"M{i}": f"U2.{i} J1.{i - 4}" for i in range(5, 9)}
    spec = _spec([head], **ends)
    spec["parts"] += [{"ref": r, **chip} for r in ("U1", "U2")[:2 if case == "two" else 1]]
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    text = sheet_text(result.drawing)
    sheet = tmp_path / "s.kicad_sch"
    sheet.write_text(text)
    assert check_netlist_partition(sheet, [(n["name"], [tuple(q) for q in n["nodes"]])
                                           for n in spec["nets"]])["ok"]


def _unnamed(ref, value="XYZ9", footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", wired=2):
    """The drawing of a part without a symbol, wired to a header."""
    spec = _spec([_part("J1", "Connector_Generic:Conn_01x08", "", "PinHeader_1x08")],
                 **{f"N{i}": f"{ref}.{i} J1.{i}" for i in range(1, wired + 1)})
    spec["parts"].append({"ref": ref, "value": value, "footprint": footprint})
    return draw(spec).drawing


@pytest.mark.parametrize(("ref", "footprint", "pads"), [
    ("U1", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", 2), ("U1", "SOIC-8", 8), ("U1", "", 2),
    ("SW1", "", 2), ("Q1", "", 2)])
def test_a_part_without_a_symbol_is_no_resistor_unless_something_says_so(ref, footprint, pads):
    d = _unnamed(ref, footprint=footprint)
    assert d.parts[ref].symbol.startswith("rule_layout:")
    assert len(d.pins(ref)) >= pads
    assert {q.num: q.net for q in d.pins(ref) if q.net} == {"1": "N1", "2": "N2"}


@pytest.mark.parametrize(("ref", "value", "symbol"), [
    ("R1", "10k", "Device:R"), ("C1", "100nF", "Device:C"), ("L1", "10uH", "Device:L"),
    ("D1", "1N4148", "Device:D"), ("LED1", "red", "Device:LED"),
    ("FB1", "600R", "Device:FerriteBead"), ("TVS1", "SMAJ5", "Device:D")])
def test_a_part_whose_reference_says_what_it_is_has_that_symbol(ref, value, symbol):
    assert _unnamed(ref, value, "").parts[ref].symbol == symbol


_HEADER = "Connector_PinHeader_2.54mm:PinHeader_{}_P2.54mm_Vertical"


@pytest.mark.parametrize(("ref", "value", "footprint", "wired", "symbol"), [
    ("J2", "", _HEADER.format("1x04"), 2, "Connector_Generic:Conn_01x04"),
    ("J2", "", _HEADER.format("1x04"), 4, "Connector_Generic:Conn_01x04"),
    ("J2", "", _HEADER.format("1x08"), 2, "Connector_Generic:Conn_01x08"),    # J1 carries it
    ("P2", "", "PinHeader_1x03", 2, "Connector_Generic:Conn_01x03"),
    ("CN2", "", "", 2, "Connector_Generic:Conn_01x02"),
    ("X2", "", _HEADER.format("1x02"), 2, "Connector_Generic:Conn_01x02"),
    ("X2", "conn", "", 2, "Connector_Generic:Conn_01x02"),
    ("X2", "8MHz", "", 2, "Device:Crystal"),
    ("TP2", "", "TestPoint:TestPoint_Pad_D1.0mm", 1, "Connector:TestPoint")])
def test_a_connector_or_test_point_without_a_symbol_is_drawn_as_one(ref, value, footprint, wired,
                                                                    symbol):
    d = _unnamed(ref, value, footprint, wired)
    assert d.parts[ref].symbol == symbol
    assert {q.num: q.net for q in d.pins(ref) if q.net} == {
        str(i): f"N{i}" for i in range(1, wired + 1)}


@pytest.mark.parametrize(("ref", "value", "footprint"), [
    ("J2", "", _HEADER.format("2x03")), ("J2", "", "Somewhere:Header_2x03"), ("X2", "foo", ""),
    ("J2", "", "Connector_JST:JST_PH_S4B-PH-SM4-TB_1x04-1MP_P2.00mm_Horizontal")])
def test_a_footprint_that_is_no_single_row_gets_no_header_symbol(ref, value, footprint):
    """Two rows, a mounting pad, or nothing that says connector: no symbol has just these pads."""
    assert _unnamed(ref, value, footprint).parts[ref].symbol.startswith("rule_layout:")


@needs_cli
@pytest.mark.parametrize(("ref", "value", "footprint", "symbol"), [
    ("J2", "", _HEADER.format("2x03"), None),
    ("J2", "", "Connector_JST:JST_PH_S4B-PH-SM4-TB_1x04-1MP_P2.00mm_Horizontal", None),
    ("H1", "", "MountingHole:MountingHole_3.2mm_M3_Pad", "Mechanical:MountingHole_Pad"),  # #1302
    ("D2", "BAT54", "Package_TO_SOT_SMD:SOT-23", None),
    ("D2", "RGB LED", "LED_SMD:LED_RGB_PLCC-6", None),
    ("D2", "MB6S", "Package_TO_SOT_SMD:TO-269AA", None),
    ("R2", "1m", "Package_TO_SOT_SMD:SOT-23", None),
    ("R2", "10k", "Resistor_SMD:R_0402_1005Metric", "Device:R"),
    ("D2", "1N4148", "Diode_SMD:D_SOD-123", "Device:D"),
    ("D2", "SMBJ5CA", "Diode_SMD:D_SMB", "Device:D_TVS"),
    ("D2", "SMBJ5.0A", "Diode_SMD:D_SMB", "Device:D"),
    ("D2", "ALPACA", "Diode_SMD:D_SMB", "Device:D")])
def test_the_symbol_of_an_unnamed_part_has_the_pads_of_its_footprint(ref, value, footprint, symbol,
                                                                     tmp_path):
    """Two pins say two pads: a part with others is a box that has them all, and no more."""
    wired = 1 if ref == "H1" else 2
    d = _unnamed(ref, value, footprint, wired)
    pads = footprint_pads(d.parts[ref])
    if pads is None:
        pytest.skip(f"{footprint} is not installed")
    assert {q.num for q in d.pins(ref)} == pads
    assert d.parts[ref].symbol == symbol or (not symbol
                                             and d.parts[ref].symbol.startswith("rule_layout:"))
    sheet = tmp_path / "s.kicad_sch"
    sheet.write_text(sheet_text(d))
    assert check_netlist_partition(sheet, [
        (f"N{i}", [(ref, str(i)), ("J1", str(i))]) for i in range(1, wired + 1)])["ok"]


@pytest.mark.parametrize(("ref", "footprint", "other"), [
    ("U1", "Package_BGA:BGA-9_1.6x1.6mm_Layout3x3_P0.5mm", "B2"), ("U1", "Somewhere:BGA-9", "B2"),
    ("J2", "Connector_USB:USB_C_Receptacle_GCT_USB4085", "A4")])
def test_the_box_of_an_unnamed_part_has_no_pad_of_the_guessed_symbol(ref, footprint, other):
    """The pads are called A1 and the like; the resistor that was guessed has the pins 1 and 2."""
    spec = _spec([_part("J1", "Connector_Generic:Conn_01x02", "", "PinHeader_1x02")],
                 P=f"{ref}.A1 J1.1", Q=f"{ref}.{other} J1.2")
    spec["parts"].append({"ref": ref, "value": "XYZ9", "footprint": footprint})
    d = draw(spec).drawing
    assert {q.num for q in d.pins(ref)} == (footprint_pads(d.parts[ref]) or {"A1", other})
    assert not {"1", "2"} & {q.num for q in d.pins(ref)}


def test_only_what_is_drawn_counts_for_reading_a_pin_name():
    """The bar over a name has no width, a small font has a small one, and two grounds on one
    point read as one. GND and VDD in KiCad's own letters just fit into the body."""
    barred = [(n, f"~{{{s}}}" if s != "VDD" else s, *rest) for n, s, *rest in _SIDES]
    assert _boxes(_sensor(barred, half=5.05)) == {}
    assert set(_boxes(_sensor(barred, half=4.95))) == {"U1"}
    twice = [*_SIDES, ("5", "GND", "power_in", 10.16, 2.54, 180)]
    assert _boxes(_sensor(twice, "U1.5")) == {}
    long = [(n, "LONG_NAME", *rest) for n, _s, *rest in _SIDES]
    assert _boxes(_sensor(long)) == {"U1": "its pin names cannot be read"}
    assert _boxes(_sensor(long, size=0.7)) == {}


def test_a_two_pin_part_called_u5_keeps_its_symbol():
    body = _own("Register", (("1", "1", "input", -10.16, 0, 0),
                             ("2", "2", "input", 10.16, 0, 180)))
    spec = _spec([_part("U5", "my:Register"), _part("D1", "Device:LED")], {"my:Register": body},
                 VCC="U5.2", LAMP="U5.1 D1.2", GND="D1.1")
    assert _boxes(spec) == {}


def test_a_header_symbol_read_from_a_sheet_stays_and_one_written_by_hand_does_not():
    spec = _spec([_part("SD_CARD1", "Connector_Generic:Conn_01x03", "XYZ", "Mine:Module"),
                  _part("R1", "Device:R"), _part("R2", "Device:R")],
                 A="SD_CARD1.1 R1.1", B="SD_CARD1.2 R1.2 R2.1", C="SD_CARD1.3 R2.2")
    assert _boxes(spec) == {}
    del spec["_lib_symbols"]
    assert set(_boxes(spec)) == {"SD_CARD1"}
    spec = _spec([_part("U7", "Connector_Generic:Conn_01x03", "XYZ", "Mine:Module"),
                  _part("R1", "Device:R"), _part("R2", "Device:R")],
                 A="U7.1 R1.1", B="U7.2 R1.2 R2.1", C="U7.3 R2.2")
    assert set(_boxes(spec)) == {"U7"}                   # a chip by its reference: rule O1


def _module(pitch, beside):
    """A module whose pins stand ``pitch`` apart and ``beside`` the grid."""
    pins = [(str(i + 1), f"IO{i + 1}", "bidirectional", -10.16 + beside, 5.08 - pitch * i + beside,
             0) for i in range(4)]
    return _spec([_part("U1", "my:MOD"), _part("J1", "Connector_Generic:Conn_01x04", "",
                                              "PinHeader_1x04")],
                 {"my:MOD": _own("MOD", pins)}, **{f"N{i}": f"U1.{i} J1.{i}" for i in range(1, 5)})


def test_a_symbol_drawn_beside_the_grid_is_wired_with_its_pins_on_the_grid():
    result = draw(_module(2.54, 0.635))
    d = result.drawing
    assert d.parts["U1"].symbol == "my:MOD"
    assert all(abs(v / 1.27 - round(v / 1.27)) < 1e-6 for q in d.pins("U1") for v in q.at)
    assert {n for n, *_ in d.wires} == {"N1", "N2", "N3", "N4"} and not result.report.joined_by_name
    beside = set()
    for step in range(6):                                # the same way from every grid line
        d.place("U1", (step * 1.27, 0))
        beside.add(round(d.parts["U1"].at_mm[0] - step * 1.27, 3))
        there = d.parts["U1"].at_mm
        d.place("U1", there)
        assert d.parts["U1"].at_mm == there
    assert len(beside) == 1


@pytest.mark.parametrize(("pads", "units"), [(("1", "22"), 2), (("1", "J3_12"), 6)])
def test_the_lead_of_a_box_holds_its_longest_pin_number(pads, units):
    pins, (x0, _y0, x1, _y1) = (plan := BoxPlan(
        "U1", "X", pads, [(pads[0], "A")], [(pads[1], "B")], [], [])).geometry()
    assert [abs(x) - edge for (_p, _n, (x, _y), _o), edge in zip(pins, (-x0, x1), strict=True)] \
        == [units] * 2
    assert plan.block("my:X").count(f"(length {round(units * 1.27, 2)})") == 2


def test_a_symbol_no_grid_holds_is_a_box():
    assert _boxes(_module(2.5, 0)) == {"U1": "its pins do not lie on one grid of 1.27 mm"}


def test_a_capacitor_between_two_supplies_is_joined_at_both_ends():
    spec = _spec([_part("C1", "Device:C", "100nF"), _part("U1", "Regulator_Linear:L7805"),
                  _part("J1", "Connector_Generic:Conn_01x03", "", "PinHeader_1x03")],
                 **{"+12V": "U1.1 C1.1 J1.1", "GND": "U1.2 J1.2", "+5V": "U1.3 C1.2 J1.3"})
    m = Model(spec, Reading(spec))
    m.bank = [("C1", "+12V", "+5V")]
    d = Drawing(spec, kinds=m.reading.kinds)
    draw_bank(d, m, Builder(m, set()), 24, 34)
    assert sorted(n for n, *_ in d.powers) == ["+12V", "+5V"]


def test_names_at_both_sides_of_a_chip_in_package_order():
    """Two address pins at one height, left and right: each keeps its own name."""
    left = [(str(i + 1), f"A{i}", "input", -10.16, 5.08 - 2.54 * i, 0) for i in range(4)]
    right = [(str(8 - i), f"A{7 - i}", "input", 10.16, 5.08 - 2.54 * i, 180) for i in range(4)]
    spec = _spec([_part("U1", "my:RAM"), _part("J1", "Connector_Generic:Conn_01x08", "",
                                              "PinHeader_1x08")],
                 {"my:RAM": _own("RAM", [*left, *right])},
                 **{f"A{i}": f"U1.{i + 1} J1.{i + 1}" for i in range(8)})
    result = draw(spec)
    assert not result.drawing.buses
    assert "O7" not in {r.id for r in result.report.missed}
    assert sorted(n for n, *_ in result.drawing.labels) == sorted([f"A{i}" for i in range(8)] * 2)


def _rail(cap, more=(), **nets):
    """A capacitor on the rail that U1 makes, or on VCC, with nothing drawn yet."""
    spec = _spec([_part("U1", "Regulator_Linear:L7805"),
                  _part("U2", "Amplifier_Operational:TLV2371DBV"),
                  _part("U3", "Amplifier_Operational:TLV2371DBV"), cap, *more], **nets)
    reading = Reading(spec)
    return Drawing(spec, kinds=reading.kinds), spec, reading


_FIVE = {"VIN": "U1.1", "GND": "U1.2 U2.2 U3.2 C1.2", "+5V": "U1.3 U2.5 U3.5 C1.1",
         "OUT": "U2.1 U2.4", "OUT2": "U3.1 U3.4", "IN": "U2.3 U3.3"}


@pytest.mark.parametrize(("value", "purpose", "nets", "says"), [
    ("100nF", "", _FIVE, "bypass, +5V"),                              # two chips: nobody knows
    ("22uF", "", _FIVE, "+5V, output of U1"),                         # not of a chip further on
    ("100nF", "Decoupling of U3", _FIVE, "bypass, U3 pin 5"),
    ("100nF", "", {**_FIVE, "+5V": "U1.3 U2.5 C1.1", "VCC": "U3.5"}, "bypass, +5V"),
    ("100nF", "", {**_FIVE, "+5V": "U1.3 U2.5", "VCC": "U3.5 C1.1"}, "bypass, U3 pin 5"),
])
def test_a_note_names_a_chip_only_where_that_is_known(value, purpose, nets, says):
    d, spec, reading = _rail({**_part("C1", "Device:C", value), "purpose": purpose}, **nets)
    assert dict(_bypass(d, spec, reading)) == {says: ["C1"]}


def test_a_capacitor_wired_near_another_chip_says_which_one_it_serves():
    d, spec, reading = _rail({**_part("C1", "Device:C", "100nF"), "purpose": "Decoupling of U2"},
                             **_FIVE)
    d.place("C1", (12.7, 3.81))
    d.place("U2", (76.2, 0))
    d.place("U3", (76.2, 50.8))
    out, cap = (next(q.at for q in d.pins(r) if q.num == n) for r, n in (("U1", "3"), ("C1", "1")))
    d.wire("+5V", out, (cap[0], out[1]), cap)
    assert dict(_bypass(d, spec, reading)) == {"bypass, U2 pin 5": ["C1"]}


@needs_cli
def test_a_capacitor_from_a_positive_to_a_negative_supply_is_joined_at_both_ends(tmp_path):
    spec = _spec([_part("U1", "Amplifier_Operational:TL072"), _part("C1", "Device:C", "100nF"),
                  _part("J1", "Connector_Generic:Conn_01x05", "", "PinHeader_1x05")],
                 **{"+12V": "U1.8 J1.1 C1.1", "-12V": "U1.4 J1.2 C1.2"}, GND="J1.3 U1.5",
                 IN="U1.3 J1.4", OUT="U1.1 U1.2 J1.5", O2="U1.6 U1.7")
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert _erc(tmp_path, sheet_text(result.drawing)) == []


def test_bank_columns_share_a_point_only_where_they_share_a_net():
    spec = _spec([_part(r, "Device:C") for r in ("C1", "C2", "C3")],
                 **{"+12V": "C1.1 C3.1", "+5V": "C1.2", "GND": "C2.1", "-12V": "C2.2 C3.2"})
    m = Model(spec, Reading(spec))
    m.bank = [("C1", "+12V", "+5V"), ("C2", "GND", "-12V"), ("C3", "+12V", "-12V")]
    m.neg = {"-12V"}
    d = Drawing(spec, kinds=m.reading.kinds)
    draw_bank(d, m, Builder(m, set()), 24, 34)
    assert not netcheck(d)


def test_a_supply_symbol_on_a_bus_is_a_fault():
    d = Drawing(_spec([_part("R1", "Device:R")], A="R1.1", B="R1.2"), kinds={"R1": "resistor"})
    d.powers = [("+5V", (50.8, 25.4), 0)]
    d.bus(["D0", "D1"], (50.8, 0), (50.8, 50.8))
    assert metrics(d)["counts"]["glyph_on_bus"] == 1
    d.powers = [("+5V", (63.5, 25.4), 0)]
    assert "glyph_on_bus" not in metrics(d)["counts"]


def test_the_next_group_keeps_clear_of_a_bus_that_runs_round_the_first():
    """The bus on the right of the header is outside the box of its group; a second circuit, that
    shares nothing with it, came to stand on it."""
    def ram(ref):
        return _part(ref, "my:RAM")
    pins = [(str(i + 1), f"A{i}", "input", 10.16, 8.89 - 2.54 * i, 180) for i in range(8)]
    spec = _spec([ram("U1"), ram("U2"), _part("D1", "Device:D"), _part("R1", "Device:R")],
                 {"my:RAM": _own("RAM", pins, half=7.62)},
                 **{f"A{i}": f"U1.{i + 1} U2.{i + 1}" for i in range(8)},
                 **{"+5V": "D1.2", "X": "D1.1 R1.1", "GND": "R1.2"})
    d = draw(nobody_named(spec, [f"A{i}" for i in range(8)], "J1", "J2", "J3")).drawing
    assert d.buses
    right = max(x for _ms, pts, *_ in d.buses for x, _y in pts)
    low = max(y for _ms, pts, *_ in d.buses for _x, y in pts)
    assert all(d.body(r)[0] > right or d.body(r)[1] > low for r in ("D1", "R1"))
    assert not metrics(d).get("glyph_on_bus")


# --- a ground that an amplifier makes ---------------------------------------------

def _half_supply(**change):
    """An LM358 that buffers half the supply into the ground ``GNDS``."""
    nets = {"VCC": "U1.8 R1.1 J1.1", "GND": "U1.4 R2.2 J1.2", "MID": "R1.2 R2.1 U1.3",
            "GNDS": "U1.1 U1.2 J1.3", **change}
    return _spec([_part("U1", "Amplifier_Operational:LM358", "LM358", "Package_DIP:DIP-8_W7.62mm"),
                  _part("R1", "Device:R", "10k"), _part("R2", "Device:R", "10k"),
                  _part("J1", "Connector_Generic:Conn_01x03", "", "PinHeader_1x03")], **nets)


def _wrong_pins(spec) -> list[str]:
    return [v.rule for v in identify_parts(spec).violations if v.refs == ("U1",)]


def test_a_virtual_ground_is_no_sign_of_wrong_pins():
    assert _wrong_pins(_half_supply()) == []


@pytest.mark.parametrize("change", [
    {"GNDS": "J1.3", "GND": "U1.4 R2.2 J1.2 U1.1 U1.2"},          # shorted to its own supply
    {"GNDS": "U1.1 J1.3", "X": "U1.2"},                          # nothing says it is a follower
    {"GNDS": "U1.1 U1.2 U1.3 J1.3", "MID": "R1.2 R2.1"},         # both inputs on it
    {"GNDS": "U1.1 U1.2 U1.4 J1.3", "GND": "R2.2 J1.2"},         # its lower supply on it
])
def test_an_output_on_a_ground_is_still_found(change):
    assert _wrong_pins(_half_supply(**change)) == ["parts.symbol_wrong_pins"]


def _erc(tmp_path, text) -> list[str]:
    sheet, out = tmp_path / "s.kicad_sch", tmp_path / "erc.json"
    sheet.write_text(text)
    subprocess.run([KICAD_CLI, "sch", "erc", "--format", "json", "--severity-error", "-o",
                    str(out), str(sheet)], check=False, capture_output=True)
    return [v["type"] for s in json.loads(out.read_text())["sheets"] for v in s["violations"]]


@needs_cli
def test_a_virtual_ground_has_no_flag_and_no_ground_symbol(tmp_path):
    d = draw(_half_supply()).drawing
    assert "GNDS" not in undriven_nets(d)
    assert "GNDS" not in {n for n, *_ in d.powers}
    assert "GNDS" in {n for n, *_ in d.labels}   # or the board would lose the name
    assert "GND" in {n for n, *_ in d.powers}
    assert _erc(tmp_path, sheet_text(d)) == []


@needs_cli
def test_no_flag_fights_an_output_that_feeds_a_supply_pin(tmp_path):
    """KiCad then says what is true of the circuit: its supply comes from a plain output."""
    pins = [(n, s, "output" if s == "VDD" else k, *at) for n, s, k, *at in _SIDES]
    spec = _spec([_part("U1", "my:CHIP"), _part("U2", "Sensor_Temperature:LM75B"),
                  _part("J1", "Connector_Generic:Conn_01x04", "", "PinHeader_1x04")],
                 {"my:CHIP": _own("CHIP", pins)}, VCC="U1.3 U2.8", GND="U1.1 U2.4 J1.2",
                 SDA="U1.2 U2.1 J1.3", INT="U1.4 J1.4")
    d = draw(spec).drawing
    assert undriven_nets(d) == ["GND"]
    assert "pin_to_pin" not in _erc(tmp_path, sheet_text(d))


@needs_cli
def test_an_output_strapped_to_the_board_ground_makes_no_virtual_ground(tmp_path):
    """Many project symbols type their ground pin passive, so no supply pin says what it is."""
    pins = [("1", "GND", "passive", -10.16, 2.54, 0), ("2", "SDA", "bidirectional", -10.16, 0, 0),
            ("3", "VDD", "power_in", 10.16, 2.54, 180), ("4", "SDO", "output", 10.16, 0, 180)]
    parts = [_part("U1", "my:CHIP"), _part("J1", "Connector_Generic:Conn_01x03", "",
                                          "PinHeader_1x03"),
             _part("C1", "Device:C"), _part("C2", "Device:C"), _part("R1", "Device:R")]
    spec = _spec(parts, {"my:CHIP": _own("CHIP", pins)}, VCC="U1.3 J1.1 C1.1 C2.1 R1.1",
                 GND="U1.1 U1.4 C1.2 C2.2 J1.2", SDA="U1.2 J1.3 R1.2")
    d = draw(spec).drawing
    assert "GND" in {n for n, *_ in d.powers}


@needs_cli
def test_a_hidden_supply_pin_does_not_join_the_net_of_its_name(tmp_path):
    """KiCad joins a hidden VDD pin to the net VDD, although the spec has it on +3V3."""
    body = _own("CHIP", _SIDES).replace('(name "VDD"', '(hide yes) (name "VDD"', 1)
    nets = {"GND": "U1.1 J1.2 C1.2", "SDA": "U1.2 J1.3", "INT": "U1.4 J1.4"}
    parts = [_part("U1", "my:CHIP"), _part("C1", "Device:C"),
             _part("J1", "Connector_Generic:Conn_01x05", "", "PinHeader_1x05")]
    spec = _spec(parts, {"my:CHIP": body}, **{"+3V3": "U1.3 J1.1 C1.1"}, VDD="J1.5", **nets)
    assert "hidden pin 3" in _boxes(spec)["U1"]
    sheet = tmp_path / "s.kicad_sch"
    sheet.write_text(sheet_text(draw(spec).drawing))
    said = check_netlist_partition(sheet, [(n["name"], [tuple(q) for q in n["nodes"]])
                                           for n in spec["nets"]])
    assert said["ok"]
    assert _boxes(_spec(parts, {"my:CHIP": body}, VDD="U1.3 J1.1 C1.1", **nets)) == {}


@needs_cli
@pytest.mark.parametrize(("pin", "libs"), [("VDD", ("A", "B")), ("VDD", ("A", "A")),
                                           ("GND", ("A", "B"))])
def test_two_hidden_supply_pins_of_one_name_do_not_join_their_nets(tmp_path, pin, libs):
    """No net is called like the pins, but KiCad joins the two pins all the same."""
    pins = [("1", "GND", "power_in", 0, 10.16, 270), ("2", "SDA", "input", -10.16, 0, 0),
            ("3", "VDD", "power_in", 0, -10.16, 90), ("4", "OUT", "output", 10.16, 0, 180)]
    own = {f"my:{k}": _own(k, pins).replace(f'(name "{pin}"', f'(hide yes) (name "{pin}"', 1)
           for k in libs}
    rails = ({"+3V3": "U1.3 J1.1", "+1V8": "U2.3 J1.4", "GND": "U1.1 U2.1 J1.2"} if pin == "VDD"
             else {"AGND": "U1.1 J1.1", "DGND": "U2.1 J1.4", "+5V": "U1.3 U2.3 J1.2"})
    parts = [_part("U1", f"my:{libs[0]}"), _part("U2", f"my:{libs[1]}"),
             _part("J1", "Connector_Generic:Conn_01x05", "", "PinHeader_1x05")]
    spec = _spec(parts, own, **rails, S="U1.4 U2.2", T="U1.2 J1.3", W="U2.4 J1.5")
    assert all("hidden pin" in _boxes(spec)[r] for r in ("U1", "U2"))
    sheet = tmp_path / "s.kicad_sch"
    sheet.write_text(sheet_text(draw(spec).drawing))
    assert check_netlist_partition(sheet, [(n["name"], [tuple(q) for q in n["nodes"]])
                                           for n in spec["nets"]])["ok"]


def test_of_pins_on_one_point_the_sheet_shows_one_number(tmp_path):
    twice = [*_SIDES, ("5", "GND", "power_in", 10.16, 2.54, 180)]
    block = _own("CHIP", twice)
    shown = hide_repeated(block)
    pins = {m[2]: m[1] for m in re.finditer(r'\(pin (.*?)\(number "(\w)"', shown)}
    assert "hide" not in pins["1"] and pins["1"].startswith("power_in")
    assert "(hide yes)" in pins["5"] and pins["5"].startswith("passive")   # joined by no name
    assert hide_repeated(shown) == shown
    assert hide_repeated(_own("CHIP", _SIDES)) == _own("CHIP", _SIDES)
    assert "(hide yes) (name" in sheet_text(draw(_sensor(twice, "U1.5")).drawing)


@needs_cli
def test_stacked_pins_that_a_sheet_left_open_have_one_cross(tmp_path):
    """KiCad gives the two pins a net of their own. A symbol or a flag on it is an error."""
    twice = [*_SIDES, ("5", "VDD", "power_in", -10.16, 2.54, 0)]
    spec = _sensor(twice)
    spec["nets"] = [n if n["name"] != "VCC" else {"name": "unconnected-(U1-VDD-Pad3)",
                                                  "nodes": [["U1", "3"], ["U1", "5"]]}
                    for n in spec["nets"]]
    before = json.dumps(spec)
    text = sheet_text(draw(spec).drawing)
    assert json.dumps(spec) == before
    assert "unconnected-" not in text
    assert text.count("(no_connect") == 2       # one for the stack, one for pin 1 of J1
    assert _erc(tmp_path, text) == []
    sheet = tmp_path / "s.kicad_sch"
    assert check_netlist_partition(sheet, [(n["name"], [tuple(q) for q in n["nodes"]])
                                           for n in spec["nets"]])["ok"]


@pytest.mark.parametrize(("net", "on", "parts"), [
    ("Net-(U1-THR)", "", 1),        # a timer: a wire round it says more than a made-up name
    ("Net-(U1-THR)", "J1.4", 2),    # a line that comes in at a connector and goes on
    ("TIMING", "", 2)])
def test_a_net_on_both_sides_of_a_chip_is_cut_in_two_where_a_name_says_something(net, on, parts):
    pins = [("1", "GND", "power_in", 0, 10.16, 270), ("2", "TR", "input", -10.16, 0, 0),
            ("3", "VCC", "power_in", 0, -10.16, 90), ("6", "THR", "input", 10.16, 0, 180)]
    kinds = {"U1": "ic", "J1": "connector", "R1": "resistor", "C1": "capacitor"}
    spec = _spec([_part("U1", "my:TIMER"), _part("R1", "Device:R"), _part("C1", "Device:C"),
                  _part("J1", "Connector_Generic:Conn_01x04", "", "PinHeader_1x04")],
                 {"my:TIMER": _own("TIMER", pins)}, VCC="U1.3 J1.1 R1.1", GND="U1.1 J1.2 C1.2",
                 **{net: f"U1.2 U1.6 R1.2 C1.1 {on}"})
    found = [n["name"] for n in halves(spec, (), kinds)["nets"] if n["name"].rstrip(HALF) == net]
    assert len(found) == parts


def test_a_header_that_is_a_row_of_pins_has_its_flags_beside_the_pin_numbers():
    """The symbol draws no body. The pins, which KiCad types as inputs, still have their place."""
    pins = [(str(i + 1), str(i + 1), "power_in", 0, -2.54 * i, 0) for i in range(6)]
    own = re.sub(r"\(rectangle .*?\(fill \(type \w+\)\)\)", "", _own("ROW", pins))
    assert "(rectangle" not in own
    spec = _spec([_part(r, "my:ROW", "", "PinHeader_1x06") for r in ("J1", "J2")], {"my:ROW": own},
                 **{f"Net-(J1-Pad{i})": f"J1.{i} J2.{7 - i}" for i in range(1, 7)})
    d = draw(spec).drawing
    numbers = [b for r in d.parts for b in d.number_boxes(r)]
    for r in d.parts:
        x0, y0, x1, y1 = d.body(r)
        assert all(y0 - 0.01 < q.at[1] < y1 + 0.01 and not x0 < q.at[0] < x1 for q in d.pins(r))
    _d, flags, _left = emission._hang_drivers(d, undriven_nets(d))
    assert len(flags) >= 5
    for _lib, _net, at, rot, _seed in flags:
        dx, dy = {0: (0, -1), 90: (-1, 0), 180: (0, 1), 270: (1, 0)}[rot]
        tip = (at[0] + 2 * dx, at[1] + 2 * dy)
        assert not any(b[0] < tip[0] < b[2] and b[1] < tip[1] < b[3] for b in numbers), (at, rot)


def test_the_names_of_a_symbol_without_a_body_stand_in_its_place():
    """No wire and no part may lie on them. A symbol that hides them has only its pins."""
    pins = [(str(i + 1), "S_CLOCK", "passive", 0, -2.54 * i, 0) for i in range(4)]
    own = re.sub(r"\(rectangle .*?\(fill \(type \w+\)\)\)", "", _own("ROW", pins))
    nets = {f"N{i}": f"J1.{i} J2.{i}" for i in range(1, 5)}
    hidden = own.replace("(offset 1.016)", "(offset 1.016) (hide yes)")
    for block, reach in ((own, drawn_width("S_CLOCK")), (hidden, 0)):
        d = Drawing(_spec([_part(r, "my:ROW", "", "PinHeader_1x04") for r in ("J1", "J2")],
                          {"my:ROW": block}, **nets))
        d.place("J1", (0, 0))
        x0, _y0, x1, _y1 = d.body("J1")
        assert x0 > 0                                    # the pins stay outside
        assert 2.54 + reach < x1 < 2.54 + reach + 2.54


def test_only_a_drawn_motor_is_known_without_its_pin_names():
    pins = [(str(i + 1), "~", "passive", *at) for i, (*_n, x, y, turn) in enumerate(_SIDES)
            for at in [(x, y, turn)]]
    body = _own("MotorBoard", pins).replace("(offset 1.016)", "(offset 1.016) (hide yes)")
    spec = _spec([_part("U1", "my:MotorBoard"), _part("J1", "Connector_Generic:Conn_01x04", "",
                                                     "PinHeader_1x04")],
                 {"my:MotorBoard": body}, A="U1.1 J1.1", B="U1.2 J1.2", C="U1.3 J1.3",
                 D="U1.4 J1.4")
    assert set(_boxes(spec)) == {"U1"}


# --- wires that lead nowhere -------------------------------------------------------

def _wired(*wires):
    d = Drawing(_spec([_part("R1", "Device:R"), _part("R2", "Device:R")], A="R1.1 R2.1",
                      B="R1.2 R2.2"), kinds=dict.fromkeys(("R1", "R2"), "resistor"))
    d.place("R1", (0, 0))
    d.place("R2", (25.4, 0))
    a, b = (next(q.at for q in d.pins(r) if q.num == "1") for r in ("R1", "R2"))
    d.wire("A", a, b)
    for w in wires:
        d.wire("A", *w)
    return d, (a, b)


def test_a_closed_loop_and_a_dead_end_are_found_and_taken_off():
    d, (a, _b) = _wired()
    straight = list(d.wires)
    assert idle_nets(d) == []
    y = a[1]
    for extra in ([(5.08, y), (5.08, y - 5.08), (10.16, y - 5.08), (10.16, y)],
                  [(5.08, y), (5.08, y - 5.08)], [(5.08, y - 2.54), (5.08, y), (10.16, y)]):
        d, _ends = _wired(extra)
        assert idle_nets(d) == ["A"]
        assert metrics(d)["counts"]["idle_wire"] == 1
        drop_idle(d)
        tidy(d)
        assert d.wires == straight
        assert not {"A"} & netcheck(d)
    d, _ends = _wired([(5.08, y), (5.08, y - 5.08), (12.7, y - 5.08)])
    d.label("A", (5.08, y - 5.08))
    assert idle_nets(d) == []                       # the wire runs on under its name


# --- rails ------------------------------------------------------------------------

def _two_glyphs(pose, lead):
    """The grounds of C1 and C2, each with its glyph. ``pose`` is the rotation of C1, and the
    height and rotation of C2; ``lead`` the way from the pin of C2 to its glyph."""
    turn, y, other = pose
    d = Drawing(_spec([_part(r, "Device:C") for r in ("C1", "C2")], GND="C1.2 C2.2", A="C1.1",
                      B="C2.1"), kinds=dict.fromkeys(("C1", "C2"), "capacitor"))
    d.place("C1", (0, 0), turn)
    d.place("C2", (12.7, y), other)
    first, at = (next(q.at for q in d.pins(r) if q.num == "2") for r in ("C1", "C2"))
    for dx, dy in lead:
        to = (at[0] + dx, at[1] + dy)
        d.wire("GND", at, to)
        at = to
    d.powers = [("GND", first, 0), ("GND", at, 0)]
    return d


@pytest.mark.parametrize("lead", [(), [(-2.54, 0)], [(0, 5.08)]])
@pytest.mark.parametrize("pose", [(0, 10.16, 90), (0, 10.16, 270), (90, -10.16, 270)])
def test_two_glyphs_become_one_and_no_pin_stays_open(pose, lead, monkeypatch):
    """In the last pose the glyph that goes is the upper one, and it stands on the pin itself."""
    if pose[2] == 90 and lead == [(-2.54, 0)]:
        pytest.skip("this lead would run through the capacitor")
    monkeypatch.setattr(rail_module, "_one_rail", lambda *_a: False)
    d = _two_glyphs(pose, lead)
    assert not netcheck(d)
    rail_module.rails(d, d.spec)
    assert len(d.powers) == 1
    assert not netcheck(d)


@pytest.mark.parametrize("named", [True, False])
def test_a_bar_is_not_given_up_for_a_rail_that_would_run_through_a_name(named):
    """Pins 1, 2 and 4 are on ground, and the name of pin 3 hangs past the bar from 2 to 4. A rail
    from pin 1 lies lower: it ends at the bar's symbol and does not run on through the name."""
    own = _own("U", [(str(k), k, "passive", x, -7.62, 90)
                     for k, x in enumerate((-5.08, 0, 2.54, 5.08), 1)], half=5.08)
    d = Drawing(_spec([_part("U1", "Own:U"), _part("C1", "Device:C")], {"Own:U": own},
                      GND="U1.1 U1.2 U1.4", SIGNAL="U1.3 C1.1"))
    d.place("U1", (0, 0))
    d.place("C1", (50.8, 0))
    d.text["U1"] = ((0, -12.7, "center"), (0, -10.16, "center"))
    one, two, three, four = (next(q.at for q in d.pins("U1") if q.num == str(k))
                             for k in (1, 2, 3, 4))
    bar, low = two[1] + 1.27, two[1] + 5.08
    d.wire("GND", two, (two[0], bar), (four[0], bar), four)
    d.powers = [("GND", one, 0), ("GND", (two[0], bar), 0)]
    if named:
        d.wire("SIGNAL", three, (three[0], bar + 1.27))
        d.label("SIGNAL", (three[0], bar + 1.27), "down")
    run = [(g[1][0], g, [g[1], (g[1][0], low)]) for g in d.powers]
    _own_of, find = rail_module._owners(d, {})
    feet = rail_module._straight_pins(d, Scene(d), "GND", low, run, find)
    assert [f[0] for f in feet] == ([one[0], two[0]] if named else [one[0], two[0], four[0]])


def test_a_symbol_and_a_named_wire_that_reach_no_part_are_left_out():
    d = _two_glyphs((0, 10.16, 90), ())
    wired = list(d.wires)
    d.powers.append(("GND", (50.8, 50.8), 0))
    d.wire("A", (50.8, 25.4), (63.5, 25.4))
    d.label("A", (50.8, 25.4))
    a = next(q.at for q in d.pins("C1") if q.num == "1")
    d.label("A", a)
    rail_module._drop_loose(d)
    assert (d.wires, d.labels, len(d.powers)) == (wired, [("A", a, "right")], 2)


# --- the score --------------------------------------------------------------------

@needs_cli
@pytest.mark.parametrize(("named", "by_name"), [(8, 8), (4, 0)])
def test_the_names_of_a_bundle_are_scored(tmp_path, named, by_name):
    """Eight of ten nets with names have them at their pins (#787), and nobody's names are on no
    bus of two connectors (2026-12-24)."""
    words = [f"D{i}" for i in range(named)]
    names = [*words, *(f"Net-(J1-Pin_{i})" for i in range(named + 1, 11))]
    ends = [{"name": n, "nodes": [["J1", str(i)], ["J2", str((i * 7) % 11 + 1)]]}
            for i, n in enumerate(names, 1)]
    parts = [{"ref": r, "value": r, "symbol": "Connector_Generic:Conn_01x11", "footprint": ""}
             for r in ("J1", "J2")]
    said = _scored(tmp_path, {"parts": parts, "nets": ends})
    assert (said["buses"], said["bus_names"], said["made_up_names"]) == (0, 0, 0)
    drawn = (tmp_path / "out" / "dev000" / "rule.kicad_sch").read_text()
    assert [drawn.count(f'(label "{w}"') for w in words] == [2 if by_name else 1] * named


@needs_cli
def test_a_made_up_name_on_the_sheet_is_scored(tmp_path):
    """The board looks a differential pair up by its names, so the sheet writes these two."""
    ends = [{"name": f"Net-(J1-D{s})", "nodes": [["J1", str(i)], ["J2", str(i)]]}
            for i, s in enumerate("+-", 1)]
    parts = [{"ref": r, "value": r, "symbol": "Connector_Generic:Conn_01x02", "footprint": ""}
             for r in ("J1", "J2")]
    assert _scored(tmp_path, {"parts": parts, "nets": ends})["made_up_names"] == 2


def _scored(tmp_path, spec):
    found = importlib.util.spec_from_file_location("score_366", SCORE)
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    folder = tmp_path / "dev000"
    folder.mkdir()
    (folder / "spec.json").write_text(json.dumps(spec))
    return module.score(tmp_path / "out", 120, folder)


@needs_cli
def test_the_scored_sheet_stands_on_its_page(tmp_path):
    """The pictures of the learning circuits were cut off: the score wrote the drawing where the
    layout had left it."""
    said = _scored(tmp_path, _half_supply())
    assert (said["result"], said["netlist_ok"], said["erc"], said["boxes"]) == (
        "drawn", True, {}, {})
    text = (tmp_path / "out" / "dev000" / "rule.kicad_sch").read_text()
    assert '(paper "A4")' in text
    at = [tuple(map(float, m)) for m in re.findall(
        r"\n\t\(symbol\n\t\t\(lib_id [^\n]*\n\t\t\(at ([\d.-]+) ([\d.-]+)", text)]
    assert len(at) > 4
    middle = (min(x for x, _ in at) + max(x for x, _ in at)) / 2
    assert abs(middle - 297 / 2) < 25
