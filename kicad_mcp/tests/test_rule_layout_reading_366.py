"""#366: what the rule layout draws for a part whose symbol does not fit it, and what it admits.

A box keeps the pin names and the electrical types of the symbol it stands for, a transistor is
drawn as one when anything says which one it is, and a sheet that shows one as a box says so.
"""
from __future__ import annotations

import functools
import re
import subprocess

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.part_identity import identify_parts
from silkrein.schematic.authoring.rule_layout import draw, sheet_text
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.reading import Reading

from tests._circuits_366 import circuit, written

pytestmark = pytest.mark.skipif("Device:R" not in stock_index(),
                                reason="KiCad's symbol libraries are not installed")
SOT = "Package_TO_SOT_SMD:SOT-23-5"


@functools.cache
def _drawn(name: str):
    result = draw(circuit(name))
    assert result.drawing is not None, result.report.declined
    return result.drawing, result.report


def _missed(report) -> set[str]:
    return {r.id for r in report.missed}


# --- transistors ---------------------------------------------------------------

@pytest.mark.parametrize(("name", "symbols"), [
    ("si2302_strip", {"Q1": "Q_NMOS"}),               # N-MOSFET, by its purpose
    ("pfet_named", {"Q1": "Q_PMOS", "Q2": "Q_NMOS"}),
])
def test_a_transistor_on_a_header_symbol_is_drawn_as_one(name, symbols):
    d, report = _drawn(name)
    assert _missed(report) == set()
    for ref, symbol in symbols.items():
        assert symbol in d.parts[ref].symbol, d.parts[ref].symbol


def test_a_transistor_nobody_can_name_is_a_box_and_the_sheet_says_so():
    d, report = _drawn("si2302_bare")
    assert "O13" in _missed(report)
    assert next(q for q in d.pins("Q1") if q.net == "GATE").out == (-1, 0)


def test_pins_named_by_letters_take_the_library_symbol_with_the_same_letters():
    spec = circuit("si2302_strip")
    spec["parts"][0].pop("purpose")
    spec["parts"][0]["value"] = "NMOS"
    letters = {"1": "G", "2": "S", "3": "D"}
    for net in spec["nets"]:
        net["nodes"] = [[r, letters[p] if r == "Q1" else p] for r, p in net["nodes"]]
    result = draw(spec)
    assert result.drawing.parts["Q1"].symbol == "Device:Q_NMOS"
    assert _missed(result.report) == set()


def test_an_amplifier_the_library_does_not_know_is_a_triangle_when_its_pins_are_named():
    d, report = _drawn("opamp_unknown_named")
    assert d.parts["U1"].symbol.startswith("Amplifier_Operational:")
    assert {q.num: q.net for q in d.pins("U1")} == {
        "1": "VO", "2": "GND", "3": "SIG", "4": "FB", "5": "+5V"}
    assert "O13" not in _missed(report)


# --- boxes ----------------------------------------------------------------------

def test_a_symbol_that_ties_two_pads_is_used_only_when_the_spec_ties_them_too():
    """KiCad's DRV8837 stands ground and the exposed pad on one point. A spec that names that
    symbol itself ties them: the board has the pad it leaves out on ground (#693)."""
    spec = circuit("motor_driver_with_pad")
    assert draw(spec).drawing.parts["U1"].symbol == "Driver_Motor:DRV8837"
    for net in spec["nets"]:
        net["nodes"] = [q for q in net["nodes"] if q != ["U1", "9"]]
    (swap,) = draw(spec).report.substitutions
    assert (swap.ref, swap.how) == ("U1", "box")
    assert "joins the pads 4 and 9" in swap.why
    next(p for p in spec["parts"] if p["ref"] == "U1")["symbol"] = "Driver_Motor:DRV8837"
    drawing = draw(spec).drawing
    assert drawing.parts["U1"].symbol == "Driver_Motor:DRV8837"
    assert {q.net for q in drawing.pins("U1") if q.num in "49"} == {"GND"}


PINS = "\n".join(
    f"""(pin {kind} line (at {x} {y} {turn}) (length 2.54)
  (name "{name}" (effects (font (size 1.27 1.27))))
  (number "{num}" (effects (font (size 1.27 1.27)))))"""
    for num, name, kind, x, y, turn in (
        (1, "VDD", "power_in", 10.16, 5.08, 180), (2, "RXD", "input", -10.16, 5.08, 0),
        (3, "TXD", "output", -10.16, 0, 0), (4, "BOOTN", "input", -10.16, -5.08, 0),
        (5, "VSS", "power_in", 10.16, -5.08, 180)))
OWN = """(symbol "my:CHIP" (pin_names (offset 1.016) (hide yes)) (exclude_from_sim no) (in_bom yes)
 (on_board yes)
 (property "Reference" "U" (at 0 10 0) (effects (font (size 1.27 1.27))))
 (property "Value" "CHIP" (at 0 8 0) (effects (font (size 1.27 1.27))))
 (symbol "CHIP_0_1" (rectangle (start -7.62 6.35) (end 7.62 -6.35)
  (stroke (width 0.254) (type default)) (fill (type background))))
 (symbol "CHIP_1_1" """ + PINS + "))"


def test_a_box_keeps_the_pin_types_so_erc_still_finds_two_outputs_on_one_net(tmp_path):
    chips = [{"ref": r, "value": "CHIP", "symbol": "my:CHIP", "footprint": SOT}
             for r in ("U1", "U2")]
    spec = {"_lib_symbols": {"my:CHIP": OWN}, "parts": chips, "nets": [
        {"name": "+3V3", "nodes": [["U1", "1"], ["U2", "1"]]},
        {"name": "GND", "nodes": [["U1", "5"], ["U2", "5"]]},
        {"name": "TXRX_A", "nodes": [["U1", "3"], ["U2", "3"]]},
        {"name": "TXRX_B", "nodes": [["U1", "2"], ["U2", "2"]]}]}
    result = draw(spec)
    assert {s.ref for s in result.report.substitutions if s.how == "box"} == {"U1", "U2"}
    sheet = tmp_path / "s.kicad_sch"
    sheet.write_text(sheet_text(result.drawing))
    out = tmp_path / "erc.rpt"
    subprocess.run(["kicad-cli", "sch", "erc", "-o", str(out), str(sheet)],
                   check=False, capture_output=True)
    assert re.search(r"pin_to_pin.*Output and Output", out.read_text())


# --- a net on a pad with nothing behind it ---------------------------------------

def _regulator(nets: str) -> list[str]:
    """What the rules say of an AP2112K with these nets on pads 1 to 5."""
    where: dict[str, list] = {}
    for pad, net in enumerate(nets.split(), 1):
        if net != "-":
            where.setdefault(net, []).append(["U1", str(pad)])
    found = identify_parts({
        "parts": [{"ref": "U1", "value": "AP2112K-3.3", "footprint": SOT,
                   "symbol": "Regulator_Linear:AP2112K-3.3"}],
        "nets": [{"name": n, "nodes": q} for n, q in where.items()]})
    return [v.message for v in found.violations]


def test_an_output_wired_to_the_pad_beside_it_is_named():
    (says,) = _regulator("+5V GND +5V +3V3 -")
    assert "pad 4 is not connected inside the part" in says and "'+3V3'" in says


@pytest.mark.parametrize("nets", ["+5V GND +5V GND +3V3", "+5V GND +5V - +3V3",
                                  "+5V GND +5V +5V +3V3", "+5V GND +5V SDA +3V3"])
def test_a_net_that_runs_over_an_open_pad_does_no_harm(nets):
    assert _regulator(nets) == []




# --- grounds -------------------------------------------------------------------

def _names_shown(d) -> set[str]:
    """The names of the supply and ground symbols a reader can see."""
    out = set()
    for block in sheet_text(d).split("\n\t(symbol\n")[1:]:
        value = re.search(r'\(property "Value" "([^"]+)".*?(?=\(property|\Z)', block, re.DOTALL)
        if '(property "Reference" "#PWR' in block and "hide" not in value[0]:
            out.add(value[1])
    return out


def test_two_grounds_show_their_names_and_a_single_one_does_not():
    """Two grounds with one symbol and no name read as one net: a short on paper."""
    assert {"DGND", "AGND"} <= _names_shown(_drawn("two_grounds")[0])
    assert "GND" not in _names_shown(_drawn("pfet_named")[0])


def test_a_switch_whose_pins_are_a_step_apart_is_no_part_in_a_line():
    """``SW_Push_45deg`` has its pins on two sides and on two rows; drawn as a part that lies in a
    wire it left one pin open (#719)."""
    def two(symbol):
        spec = written(f"SW1 | key | {symbol} | Button_Switch_SMD:SW_SPST_B3S-1000\nR1 | 1k\n"
                       "J1 | io | x3", "A: J1.1 R1.1\nB: R1.2 SW1.1\nGND: SW1.2 J1.2\nC: J1.3")
        reading = Reading(spec)
        return "SW1" in Model(reading.source, reading).two

    assert two("Switch:SW_Push")
    assert not two("Switch:SW_Push_45deg")
