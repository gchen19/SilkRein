"""#1159: the power map named a load connector as the source of a supply that comes in over a diode
or a fuse, and the fuse as the source of the input."""
from __future__ import annotations

import re

import pytest
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.block_sheets import Circuit
from silkrein.schematic.authoring.block_sheets.supply_notes import power_map

from tests._circuits_366 import written

_DIODE = "Device:D_Schottky | Diode_SMD:D_SOD-123"
_FUSE = "Device:Fuse | Fuse:Fuse_1206_3216Metric"
_LDO = """
U1 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5
C1 | 1uF
C2 | 1uF
"""


@pytest.fixture(scope="module", autouse=True)
def _needs_the_libraries():
    if "Regulator_Linear:AP2112K-3.3" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _map(parts, nets):
    """``{supply: (its source as the map has it, how deep it is set in)}``."""
    spec = written(re.sub(r"\n+", "\n", parts), nets)
    lines = power_map(Circuit(spec), {p["ref"]: "main" for p in spec["parts"]})[1:]
    out = {}
    for line in lines:
        name, _, who = line.strip().removesuffix(": main").partition(" from ")
        out[name] = who, (len(line) - len(line.lstrip())) // 3
    return out


def _supply(series, vbus="VBUS", v5="+5V", more="", load=" J3.1"):
    """J1 -> ``series`` -> +5V with a regulator, and a load J3 on it."""
    return _map(f"J1 | 5 V input | x2\nJ3 | Load | x3\n{series[0]}{_LDO}{more}", f"""
{vbus}: J1.1 {series[1]}
{v5}: {series[2]} U1.1 U1.3 C1.1{load}
+3V3: U1.5 C2.1 J3.2
GND: J1.2 U1.2 C1.2 C2.2 J3.3
""")


D2 = (f"D2 | B5819W | {_DIODE}", "D2.2", "D2.1")
F1 = (f"F1 | 500mA | {_FUSE}", "F1.1", "F1.2")


def test_a_supply_behind_a_diode_comes_from_the_diode():
    assert _supply(D2) == {"VBUS": ("J1", 0), "+5V": ("D2", 1), "+3V3": ("U1", 2)}


def test_a_fuse_between_two_connectors_does_not_say_which_is_the_input():
    """The same circuit with the names the other way round is a 5 V input and a fused output."""
    assert _supply(F1) == {"VBUS": ("", 0), "+5V": ("", 0), "+3V3": ("U1", 1)}


def test_a_name_says_which_side_of_a_fuse_is_the_input():
    """The second circuit of the finding: 12 V plug, polyfuse, regulator, fan plug."""
    assert _supply(F1, vbus="VIN_12V", v5="+12V") == {
        "VIN_12V": ("J1", 0), "+12V": ("F1", 1), "+3V3": ("U1", 2)}
    got = _map(f"J1 | in | x2\nJ3 | port | x2\n{F1[0]}{_LDO}", """
+5V: J1.1 U1.1 U1.3 C1.1 F1.1
+5V_OUT: F1.2 J3.1
+3V3: U1.5 C2.1
GND: J1.2 J3.2 U1.2 C1.2 C2.2
""")
    assert got == {"+5V": ("J1", 0), "+5V_OUT": ("F1", 1), "+3V3": ("U1", 1)}


def test_a_fuse_behind_the_only_connector_feeds_the_supply():
    assert _supply(F1, load="") == {"VBUS": ("J1", 0), "+5V": ("F1", 1), "+3V3": ("U1", 2)}


@pytest.mark.parametrize("series", [D2, F1], ids=["diode", "fuse"])
def test_an_input_that_nobody_named_is_an_input_all_the_same(series):
    got = _supply(series, vbus="Net-(J1-Pin_1)")
    assert got["+5V"][0] == ("D2" if series is D2 else "") and got["+3V3"][0] == "U1"


def test_a_supply_that_a_regulator_makes_feeds_the_fused_connector():
    """Few parts are on the output of the regulator, and more behind the fuse."""
    got = _map(f"J1 | in | x2\nJ3 | port | x2\n{F1[0]}{_LDO}C3 | 1uF\nC4 | 1uF", """
+5V: J1.1 U1.1 U1.3 C1.1
+3V3: U1.5 F1.1
+3V3_B: F1.2 J3.1 C2.1 C3.1 C4.1
GND: J1.2 J3.2 U1.2 C1.2 C2.2 C3.2 C4.2
""")
    assert got == {"+5V": ("J1", 0), "+3V3": ("U1", 1), "+3V3_B": ("F1", 2)}


def test_two_diodes_are_both_named():
    got = _map(f"J1 | USB | x2\nJ2 | plug | x2\nJ3 | Load | x2\nD1 | B5819W | {_DIODE}\n{D2[0]}"
               + _LDO, """
VBUS: J1.1 D1.2
+9V: J2.1 D2.2
+5V: D1.1 D2.1 U1.1 U1.3 C1.1 J3.1
+3V3: U1.5 C2.1
GND: J1.2 J2.2 J3.2 U1.2 C1.2 C2.2
""")
    assert got["+5V"][0] == "D1, D2" and got["VBUS"][0] == "J1" and got["+9V"][0] == "J2"


def test_the_diode_of_a_boost_converter_gives_its_output():
    got = _map(f"""
U2 | TPS61040DBV | Regulator_Switching:TPS61040DBV | Package_TO_SOT_SMD:SOT-23-5
L1 | 10uH | Device:L | Inductor_SMD:L_1210_3225Metric
D3 | MBR0540 | {_DIODE}
C1 | 4.7uF
C2 | 1uF
R1 | 2.2M
R2 | 180k
J1 | VBAT | x2
J3 | 15V | x2
""", """
VBAT: J1.1 U2.5 U2.4 L1.1 C1.1
GND: J1.2 J3.2 U2.2 C1.2 C2.2 R2.2
SW: L1.2 U2.1 D3.2
+15V: D3.1 C2.1 R1.1 J3.1
FB: U2.3 R1.2 R2.1
""")
    # the coil is at the input here, so it does not make that supply
    assert got == {"VBAT": ("J1", 0), "+15V": ("U2 and D3", 1)}


def test_a_diode_that_leads_back_to_the_supply_does_not_feed_it():
    """One protects the regulator when its input falls first, one carries the current of a coil."""
    got = _map(f"""J1 | in | x2\nJ2 | control | x2
D4 | 1N4148 | {_DIODE}\nD5 | 1N4148 | {_DIODE}
L1 | valve | Device:L | Inductor_SMD:L_1210_3225Metric
Q1 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23{_LDO}""", """
+5V: J1.1 U1.1 U1.3 C1.1 D4.1 D5.1 L1.1
+3V3: U1.5 C2.1 D4.2
COIL: L1.2 D5.2 Q1.3
ON: Q1.1 J2.1
GND: J1.2 J2.2 U1.2 C1.2 C2.2 Q1.2
""")
    assert {n: who for n, (who, _deep) in got.items()} == {"+5V": "J1", "+3V3": "U1"}


def test_a_connector_beside_other_diodes_is_still_the_source():
    """A clamp from a signal, a TVS to ground and a diode that takes from the supply."""
    got = _map(f"""J1 | in | x2\nJ2 | sense | x2\nR1 | 10k\nC3 | 1uF
D4 | BAT54 | {_DIODE}\nD5 | B5819W | {_DIODE}
D6 | SMAJ5.0A | Device:D_Zener | Diode_SMD:D_SMA{_LDO}""", """
+5V: J1.1 U1.1 U1.3 C1.1 D4.1 D5.2 D6.1
+3V3: U1.5 C2.1 R1.1
SENSE: J2.1 D4.2 R1.2
+5V_AUX: D5.1 C3.1
GND: J1.2 J2.2 U1.2 C1.2 C2.2 C3.2 D6.2
""")
    assert got["+5V"][0] == "J1" and got["+3V3"][0] == "U1" and got["+5V_AUX"][0] == "D5"


def test_a_resistor_to_ground_is_no_source():
    got = _map("U1 | DRV8833PWP | Driver_Motor:DRV8833PWP | "
               "Package_SO:HTSSOP-16-1EP_4.4x5mm_P0.65mm_EP3.4x5mm\nJ1 | in | x2\nC1 | 10uF\n"
               "R31 | 0.2 | Device:R | Resistor_SMD:R_0805_2012Metric", """
VMOT: J1.1 U1.12 C1.1
VSENSE: U1.3 R31.1
GND: J1.2 U1.13 C1.2 R31.2
""")
    assert not any("R31" in who for who, _deep in got.values())


# --- #1252: a transistor or a switch between the input and the supply -------------------------

_FET = "Q1 | AO3401A | Transistor_FET:AO3401A | Package_TO_SOT_SMD:SOT-23\n"
_SWITCH = "SW1 | on | Switch:SW_SPST | Button_Switch_THT:SW_PUSH_6mm\n"
#: ``(part, its pad at the input, its pad at the load)``: the input is on the source of a load
#: switch, and on the drain of a transistor that guards against a reversed supply.
PASSES = {
    "load_switch": (_FET + "J4 | control | x2\nR1 | 100k\n", "Q1.2 R1.1", "Q1.3",
                    "GATE: Q1.1 R1.2 J4.1\n", "J4.2"),
    "reverse_polarity": (_FET + "R1 | 100k\n", "Q1.3", "Q1.2", "GATE: Q1.1 R1.1\n", "R1.2"),
    "switch": (_SWITCH, "SW1.1", "SW1.2", "", ""),
}


def _passed(which, vbus, v5="+5V", load="J3.1", source="J1.1", more=""):
    part, a, b, gate, gnd = PASSES[which]
    got = _map(f"J1 | 5 V input | x2\nJ3 | Load | x3\n{part}{_LDO}{more}", f"""
{vbus}: {source} {a}
{v5}: {b} U1.1 U1.3 C1.1 {load}
+3V3: U1.5 C2.1 J3.2
{gate}GND: J1.2 U1.2 C1.2 C2.2 J3.3 {gnd}
""")
    return {n: who for n, (who, _deep) in got.items()}, part.split()[0]


@pytest.mark.parametrize("which", PASSES)
def test_a_load_connector_is_no_source_behind_a_transistor_or_a_switch(which):
    """As at a fuse: the names say nothing, so neither connector is called the input."""
    assert _passed(which, "VBUS")[0] == {"VBUS": "", "+5V": "", "+3V3": "U1"}
    assert _passed(which, "Net-(J1-Pin_1)")[0]["+5V"] == ""


@pytest.mark.parametrize("which", PASSES)
def test_a_transistor_or_a_switch_is_the_source_where_the_circuit_says_so(which):
    got, ref = _passed(which, "VIN")
    assert got == {"VIN": "J1", "+5V": ref, "+3V3": "U1"}
    got, ref = _passed(which, "VBUS", load="")              # J1 is the only connector
    assert got == {"VBUS": "J1", "+5V": ref, "+3V3": "U1"}
    got, ref = _passed(which, "VBAT", source="BT1.1",
                       more="BT1 | LiPo | Device:Battery_Cell | Battery:BatteryHolder_Keystone_"
                            "1042_1x18650")
    assert got == {"VBAT": "", "+5V": ref, "+3V3": "U1"}


def test_a_fuse_in_front_of_the_transistor_changes_nothing():
    got = _map(f"J1 | 5 V input | x2\nJ3 | Load | x3\n{F1[0]}\n{_FET}R1 | 100k{_LDO}", """
VIN: J1.1 F1.1
FUSED: F1.2 Q1.3
+5V: Q1.2 U1.1 U1.3 C1.1 J3.1
+3V3: U1.5 C2.1 J3.2
GATE: Q1.1 R1.1
GND: J1.2 U1.2 C1.2 C2.2 J3.3 R1.2
""")
    assert got["VIN"][0] == "J1" and got["+5V"][0] == "Q1"


def test_a_transistor_that_switches_a_load_leaves_the_connector_the_source():
    """To ground, as a relay driver; and to an output that a name calls one."""
    got = _map(f"""J1 | in | x2\nJ2 | relay | x2\nJ3 | lamp | x2\nJ4 | control | x2\nR1 | 100k
Q2 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23\n{_FET}{_LDO}""", """
+5V: J1.1 U1.1 U1.3 C1.1 J2.1 Q1.2 R1.1
LAMP_OUT: Q1.3 J3.1
COIL: J2.2 Q2.3
+3V3: U1.5 C2.1
ON: Q2.1 J4.1
GATE: Q1.1 R1.2 J4.2
GND: J1.2 J3.2 U1.2 C1.2 C2.2 Q2.2
""")
    assert got["+5V"][0] == "J1, J2" and got["+3V3"][0] == "U1"


def test_a_transistor_around_a_regulator_does_not_feed_its_input():
    got = _map(f"J1 | in | x2\nJ4 | control | x2\n{_FET}{_LDO}", """
+5V: J1.1 U1.1 U1.3 C1.1 Q1.2
+3V3: U1.5 C2.1 Q1.3
GATE: Q1.1 J4.1
GND: J1.2 J4.2 U1.2 C1.2 C2.2
""")
    assert got == {"+5V": ("J1", 0), "+3V3": ("U1", 1)}


def test_a_supply_that_is_switched_off_names_the_switch_and_what_it_comes_out_of():
    got = _map(f"J1 | in | x2\nJ3 | Load | x2\n{_SWITCH}{_LDO}", """
+5V: J1.1 U1.1 U1.3 C1.1
+3V3: U1.5 C2.1 SW1.1
+3V3_SENS: SW1.2 J3.1
GND: J1.2 J3.2 U1.2 C1.2 C2.2
""")
    assert got == {"+5V": ("J1", 0), "+3V3": ("U1", 1), "+3V3_SENS": ("SW1", 2)}


def test_a_bead_behind_the_supply_and_a_second_input_leave_its_connector_the_source():
    """A bead alone is no switch, and ``VIN`` is an input though ``VCC`` has another one."""
    bead = "FB1 | 600R | Device:FerriteBead | Inductor_SMD:L_0603_1608Metric\n"
    got = _map(f"J1 | in | x2\nJ4 | control | x2\nC3 | 1uF\n{bead}{_LDO}"
               "Q2 | AO3401A | Transistor_FET:AO3401A | Package_TO_SOT_SMD:SOT-23\n"
               f"{_FET}", """
VIN: J1.1 Q1.3
VIN_AUX: J4.1 Q2.3
VCC: Q1.2 Q2.2 U1.1 U1.3 C1.1
+3V3: U1.5 C2.1 FB1.1
AVCC: FB1.2 C3.1
GATE: Q1.1 Q2.1 J4.2
GND: J1.2 U1.2 C1.2 C2.2 C3.2
""")
    assert got["VIN"][0] == "J1" and got["VCC"][0] == "Q1, Q2"
    assert got["+3V3"][0] == "U1" and got["AVCC"][0] == "FB1"
    got = _map(f"J3 | power | x2\nU2 | 24LC128 | Memory_EEPROM:24LC128 | "
               f"Package_SO:SOIC-8_3.9x4.9mm_P1.27mm\nC1 | 1uF\nC2 | 1uF\n{bead}", """
+3V3: J3.1 U2.8 C1.1 FB1.1
AVCC: FB1.2 C2.1
GND: J3.2 U2.4 C1.2 C2.2
""")
    assert got == {"+3V3": ("J3", 0), "AVCC": ("FB1", 1)}
