"""#366 — which unnamed nets are rails, what they are called, and which one is the ground.

* an input is no supply, whatever sign its name carries, and a pin that measures a rail feeds none;
* between two supplies the common net is the ground, and the negative one never is;
* a pin's voltage is no fact about the net it sits on.
"""
from __future__ import annotations

import json

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.rail_names import is_supply_name
from silkrein.schematic.authoring.rule_layout.reading import Reading

from tests._circuits_366 import written


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Regulator_Linear:MCP1700x-330xxTT" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _uses(spec) -> dict[str, tuple[str, str]]:
    """``{unnamed net: (class, name on the sheet)}``, but for the signals."""
    read = Reading(spec)
    name = {n["name"]: read.renamed.get(n["name"], n["name"]) for n in spec["nets"]}
    return {n: (c, name[n]) for n in name if (c := read.classes.get(name[n])) in ("G", "P")}


def _drawn(spec):
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()
    return result.drawing


# --- an input is no supply ----------------------------------------------------

ADC = written("""
U1 | ADS1110 | Analog_ADC:ADS1110 | Package_TO_SOT_SMD:SOT-23-6
R1 | 10k
R2 | 10k
C1 | 100nF
C2 | 10nF
J1 | BRIDGE | x2
J2 | I2C | x4
""", """
+5V: J2.2 U1.5 C1.1
GND: J2.1 U1.2 C1.2
Net-(J1-Pin_1): J1.1 R1.1
Net-(J1-Pin_2): J1.2 R2.1
Net-(U1-VIN+): U1.1 R1.2 C2.1
Net-(U1-VIN-): U1.6 R2.2 C2.2
SCL: J2.3 U1.3
SDA: J2.4 U1.4
""")
TIMER = written("""
U1 | CD4047 | 4xxx:4047 | Package_SO:SOIC-14_3.9x8.7mm_P1.27mm
R2 | 10k
J1 | POWER | x3
""", """
+5V: J1.1 U1.14 U1.4 U1.5 U1.6
GND: J1.2 U1.7 U1.9 U1.12 R2.2
Net-(U1-+TRIGGER): U1.8 J1.3 R2.1
""")
MONITOR = written("""
U1 | INA226 | Sensor_Energy:INA226 | Package_SO:VSSOP-10_3x3mm_P0.5mm
R1 | 0.1
C1 | 100nF
J1 | SUPPLY | x2
J2 | LOAD | x2
J3 | I2C | x4
""", """
Net-(J1-Pin_1): J1.1 R1.1 U1.10
Net-(J2-Pin_1): J2.1 R1.2 U1.9 U1.8
GND: J1.2 J2.2 C1.2 U1.7 U1.1 U1.2 J3.1
+3V3: J3.2 U1.6 C1.1
SCL: J3.3 U1.5
SDA: J3.4 U1.4
""")
SHUNT = written("""
U1 | AD8210 | Amplifier_Current:AD8210 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
R1 | 0.01
R2 | 10
R3 | 10
C1 | 100nF
C2 | 10nF
J1 | SUPPLY | x2
J2 | LOAD | x2
J3 | OUT | x3
""", """
+12V: J1.1 R1.1 R2.1
LOAD: J2.1 R1.2 R3.1
Net-(U1-+IN): U1.8 R2.2 C2.1
Net-(U1--IN): U1.1 R3.2 C2.2
GND: J1.2 J2.2 C1.2 U1.2 U1.3 J3.3
+5V: J3.1 U1.6 U1.7 C1.1
OUT: U1.5 J3.2
""")


@pytest.mark.parametrize("spec", [ADC, TIMER, MONITOR, SHUNT],
                         ids=["VIN-", "+TRIGGER", "Vbus", "+IN"])
def test_an_input_is_no_rail(spec):
    assert _uses(spec) == {}


def test_a_current_monitor_with_filtered_inputs_is_drawn():
    d = _drawn(SHUNT)
    assert {n for n, *_ in d.powers} == {"GND", "+5V", "+12V"}


# --- the ground of a split supply ---------------------------------------------

SPLIT = """
U1 | TL081 | Amplifier_Operational:TL081 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
R1 | 10k
R2 | 10k
R3 | 10k
C1 | 100nF
C2 | 100nF
J2 | IO | x3
"""
SIGNALS = """
Net-(U1-+): U1.3 R3.1 J2.1
Net-(U1--): U1.2 R1.2 R2.1
Net-(J2-Pin_2): U1.6 R2.2 J2.2"""
CONNECTOR = written(SPLIT + "J1 | POWER | x3", SIGNALS + """
Net-(J1-Pin_1): J1.1 U1.7 C1.1
COM: J1.2 C1.2 C2.1 R1.1 R3.2 J2.3
Net-(J1-Pin_3): J1.3 U1.4 C2.2
""")
BATTERIES = written(SPLIT + "BT1 | 9V | Device:Battery\nBT2 | 9V | Device:Battery", SIGNALS + """
Net-(BT1-+): BT1.1 U1.7 C1.1
Net-(BT1--): BT1.2 BT2.1 C1.2 C2.1 R1.1 R3.2 J2.3
Net-(BT2--): BT2.2 U1.4 C2.2
""")


def test_the_common_net_of_two_supplies_is_the_ground():
    assert _uses(CONNECTOR) == {
        "Net-(J1-Pin_1)": ("P", "V+"), "COM": ("G", "COM"), "Net-(J1-Pin_3)": ("P", "V-")}
    assert _uses(BATTERIES) == {
        "Net-(BT1-+)": ("P", "V+"), "Net-(BT1--)": ("G", "GND"), "Net-(BT2--)": ("P", "V-")}


def test_no_wire_is_replaced_by_a_name_that_nobody_gave():
    d = _drawn(CONNECTOR)
    assert not [n for n, *_ in d.labels if n.startswith("Net-(")]
    assert d.is_ground("COM")
    assert not d.is_ground("V-")


def test_the_negative_pin_is_on_the_ground_of_a_single_supply():
    in_line = written("""
BT1 | 1.5V | Device:Battery_Cell
BT2 | 1.5V | Device:Battery_Cell
U1 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
R1 | 10k
R2 | 10k
C1 | 100nF
""", """
Net-(BT1-+): BT1.1 U1.5 C1.1 R1.1
Net-(BT1--): BT1.2 BT2.1
Net-(BT2--): BT2.2 U1.2 C1.2 R2.2
Net-(U1-+): U1.3 R1.2 R2.1
Net-(U1--): U1.4 U1.1
""")
    assert _uses(in_line)["Net-(BT2--)"] == ("G", "GND")
    # half the supply from a divider is a reference, though capacitors tie it to both ends
    halved = written(SPLIT + "R4 | 1M\nR5 | 1M\nJ1 | POWER | x2", """
Net-(J1-Pin_1): J1.1 U1.7 C1.1 R4.1
Net-(C1-Pad2): C1.2 C2.1 R4.2 R5.1 R3.2
Net-(J1-Pin_2): J1.2 U1.4 C2.2 R5.2 R1.1 J2.3""" + SIGNALS)
    assert _uses(halved)["Net-(J1-Pin_2)"] == ("G", "GND")
    assert "Net-(C1-Pad2)" not in _uses(halved)


def test_a_signal_on_the_supply_connector_is_no_common_net():
    parts = """
U1 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
R1 | 10k
C1 | 100nF
J1 | IN | x3
J2 | OUT | x2
"""
    through = written(parts, """
Net-(J1-Pin_1): J1.1 U1.5 C1.1
Net-(J1-Pin_2): J1.2 J2.1 R1.1 U1.3
Net-(J1-Pin_3): J1.3 U1.2 C1.2 R1.2
Net-(U1--): U1.4 U1.1 J2.2
""")
    assert _uses(through) == {
        "Net-(J1-Pin_1)": ("P", "V+"), "Net-(J1-Pin_3)": ("G", "GND")}
    returned = written(parts, """
Net-(J1-Pin_1): J1.1 U1.5
Net-(J1-Pin_2): J1.2 J2.2 R1.1
Net-(J1-Pin_3): J1.3 U1.2
Net-(U1-+): U1.3 R1.2
Net-(U1--): U1.4 U1.1 J2.1
""")
    assert _uses(returned) == {"Net-(J1-Pin_1)": ("P", "V+"), "Net-(J1-Pin_2)": ("G", "GND"),
                               "Net-(J1-Pin_3)": ("P", "V-")}


# --- regulators ---------------------------------------------------------------

ADJUSTABLE = written("""
U1 | LM317 | Regulator_Linear:LM317_TO-220 | Package_TO_SOT_THT:TO-220-3_Vertical
C1 | 10uF
C2 | 10uF
R1 | 240
R2 | 1k
J1 | IN | x2
J2 | OUT | x2
""", """
Net-(J1-Pin_1): J1.1 U1.3 C1.1
Net-(J1-Pin_2): J1.2 J2.2 C1.2 C2.2 R2.2
Net-(U1-ADJ): U1.1 R1.2 R2.1
Net-(J2-Pin_1): J2.1 U1.2 C2.1 R1.1
""")


def test_a_regulator_without_a_ground_pin_is_drawn_from_left_to_right():
    assert _uses(ADJUSTABLE) == {
        "Net-(J1-Pin_1)": ("P", "VIN"), "Net-(J1-Pin_2)": ("G", "GND"),
        "Net-(J2-Pin_1)": ("P", "VOUT")}
    d = _drawn(ADJUSTABLE)
    x = {r: d.pins(r)[0].at[0] for r in ("J1", "U1", "J2")}
    assert x["J1"] < x["U1"] < x["J2"]
    for ref in ("C1", "C2"):  # upright, the ground below
        live, ground = sorted(d.pins(ref), key=lambda q: q.at[1])
        assert (ground.net, live.at[0]) == ("GND", ground.at[0])


def test_the_rails_of_a_negative_regulator_are_under_ground():
    spec = written("""
U1 | LM7905 | Regulator_Linear:LM7905_TO220 | Package_TO_SOT_THT:TO-220-3_Vertical
C1 | 100uF
C2 | 10uF
J1 | IN | x2
J2 | OUT | x2
""", """
GND: J1.1 J2.1 U1.1 C1.1 C2.1
Net-(J1-Pin_2): J1.2 U1.2 C1.2
Net-(J2-Pin_2): J2.2 U1.3 C2.2
""")
    assert {name for _c, name in _uses(spec).values()} == {"-VIN", "-VOUT"}


def test_the_switch_pin_of_a_converter_is_no_output():
    spec = written("""
U1 | LM2576 | Regulator_Switching:LM2576HVS-ADJ | Package_TO_SOT_SMD:TO-263-5_TabPin3
D1 | SS34 | Device:D_Schottky | Diode_SMD:D_SMA
L1 | 100uH | Device:L | Inductor_SMD:L_12x12mm_H8mm
C1 | 100uF
C2 | 1000uF
""", """
VIN: U1.1 C1.1
GND: U1.3 U1.5 C1.2 C2.2 D1.2
Net-(D1-K): U1.2 D1.1 L1.1
VOUT: L1.2 C2.1 U1.4
""")
    assert "Net-(D1-K)" not in _uses(spec)


# --- the voltage in a name ----------------------------------------------------

def _fed(cell: str, amplifier="U2.5 "):
    """A module with a ``+5V`` pin, and an amplifier, behind a switch at a battery."""
    return written(f"""
A1 | Arduino_Nano | MCU_Module:Arduino_Nano_v3.x | Module:Arduino_Nano
BT1 | {cell} | Device:Battery_Cell | Battery:BatteryHolder_Keystone_1042_1x18650
U2 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
C1 | 100nF
SW1 | ON | Switch:SW_SPST | Button_Switch_SMD:SW_SPST_B3U-1000P
""", f"""
Net-(BT1-+): BT1.1 SW1.1
Net-(A1-+5V): SW1.2 A1.27 {amplifier}C1.1
GND: BT1.2 A1.4 A1.29 U2.2 C1.2
Net-(A1-A0): A1.19 U2.1 U2.4
Net-(A1-D2): A1.5 U2.3
""")


@pytest.mark.parametrize(("cell", "name"), [("3.7V LiPo", "V+"), ("5V", "+5V")])
def test_a_voltage_is_believed_only_when_the_battery_agrees(cell, name):
    assert _uses(_fed(cell))["Net-(A1-+5V)"] == ("P", name)
    assert _uses(_fed(cell, amplifier=""))["Net-(A1-+5V)"] == ("P", name)


def test_the_common_name_beats_a_number():
    own = json.loads(json.dumps(_fed("3.7V LiPo", amplifier="")))
    own["parts"].append({"ref": "U3", "value": "ATmega328P-A",
                         "symbol": "MCU_Microchip_ATmega:ATmega328P-A",
                         "footprint": "Package_QFP:TQFP-32_7x7mm_P0.8mm"})
    own["nets"][1]["nodes"] += [["U3", "4"], ["U3", "6"], ["U3", "18"]]
    own["nets"][2]["nodes"] += [["U3", "3"], ["U3", "5"], ["U3", "21"]]
    assert _uses(own)["Net-(A1-+5V)"] == ("P", "VCC")


# --- room for a long ground name ----------------------------------------------

@pytest.mark.parametrize("ground", ["Net-(J1-Pin_2)", "PGND1"])
def test_a_bypass_capacitor_with_a_long_ground_name_stays_on_the_grid(ground):
    d = _drawn(written("""
U2 | ATtiny85 | MCU_Microchip_ATtiny:ATtiny85-20S | Package_SO:SOIC-8_5.3x5.3mm_P1.27mm
C2 | 100nF
J1 | PWR | x2
J2 | IO | x3
R1 | 10k
""", f"""
VCC: J1.1 U2.8 C2.1
{ground}: J1.2 U2.4 C2.2
GND: J2.3 R1.2
A: U2.5 J2.1 R1.1
B: U2.6 J2.2
"""))
    assert all(abs(v / 1.27 - round(v / 1.27)) < 1e-6 for q in d.pins("C2") for v in q.at)


# --- what a name alone says ---------------------------------------------------

@pytest.mark.parametrize(("net", "supply"), [
    ("+5V", True), ("3V3", True), ("+3V3_USB", True), ("VCC", True), ("VCC_5V", True),
    ("VIN", True), ("+VBAT", True), ("+BATT", True), ("-12V", True), ("5V_NEG", True),
    ("V+", True), ("+24", True),
    # the pins that want a capacitor are named so, and a node of the author's as well
    ("BIAS", False), ("AREF", False), ("VCAP", False), ("LDOCAP", False), ("DEC1", False),
    ("VRH", False), ("VRL", False),
    # a sign alone
    ("+IN", False), ("-IN", False), ("+TRIGGER", False), ("-FAULT", False), ("+OUT", False),
    # about a supply, and the ground
    ("+3V3_PG", False), ("12V_SENSE", False), ("VCC_EN", False), ("0V", False), ("0V0", False),
    ("GND", False), ("", False)])
def test_which_names_say_supply(net, supply):
    assert is_supply_name(net) is supply
