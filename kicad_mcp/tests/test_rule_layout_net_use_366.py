"""#366 — what a net is for, on a sheet the rule layout draws.

* a ground or a supply is told by the pins on it where its name says nothing or says it wrongly,
  and no supply symbol shows a name that KiCad made up;
* a net that nobody named gets no name at an open end, and a bus of such nets a short name.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from silkrein.authoring.authoring import project_builder
from silkrein.core.cli import KiCadCli
from silkrein.layout.authoring.pcb.board_net_names import followed_names
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw, sheet_text
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck
from silkrein.schematic.authoring.rule_layout.flags import flag_spot, tag_spot
from silkrein.schematic.authoring.rule_layout.model import Model
from silkrein.schematic.authoring.rule_layout.reading import Reading
from silkrein.schematic.authoring.rule_layout.scene import Scene
from silkrein.schematic.authoring.rule_layout.sheet import Drawing

from tests._circuits_366 import written


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Regulator_Linear:MCP1700x-330xxTT" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _drawn(spec):
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()
    return result.drawing, result.report


def _erc(d, tmp_path: Path) -> list[str]:
    """The errors KiCad's rule check finds on the sheet."""
    sch, out = tmp_path / "s.kicad_sch", tmp_path / "erc.json"
    sch.write_text(sheet_text(d))
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "-o", str(out), str(sch)],
                   check=True, capture_output=True)
    return [v["type"] for s in json.loads(out.read_text())["sheets"] for v in s["violations"]
            if v["severity"] == "error"]


def _classes(d):
    return {n: ("ground" if d.is_ground(n) else "supply") for n, *_ in d.powers}


def _made_up(d) -> list[str]:
    """The names of KiCad's making that the sheet shows."""
    shown = [n for n, *_ in (*d.labels, *d.powers)]
    return [n for n in shown if n.startswith("Net-(")]


# --- ground and supply by the pins --------------------------------------------

UNNAMED = written("""
U1 | MCP1700T-3302E | Regulator_Linear:MCP1700x-330xxTT | Package_TO_SOT_SMD:SOT-23
U2 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
C1 | 1uF
C2 | 1uF
C3 | 100nF
J1 | IN | x2
J2 | SIGNAL | x2
""", """
Net-(J1-Pin_1): J1.1 U1.3 C1.1
Net-(C1-Pad2): J1.2 U1.1 C1.2 C2.2 C3.2 U2.2
Net-(U1-VO): U1.2 C2.1 C3.1 U2.5
Net-(J2-Pin_1): J2.1 U2.3
Net-(J2-Pin_2): J2.2 U2.1 U2.4
""")


def test_a_net_nobody_named_is_ground_when_ground_pins_are_on_it(tmp_path):
    d, report = _drawn(UNNAMED)
    assert report.renamed["Net-(C1-Pad2)"] == "GND"
    assert _classes(d)["GND"] == "ground"
    assert _made_up(d) == []
    for ref in ("C1", "C2"):  # upright, ground at the bottom
        live, ground = sorted(d.pins(ref), key=lambda q: q.at[1])
        assert ground.net == "GND"
        assert live.at[0] == ground.at[0]
    assert _erc(d, tmp_path) == []


def test_the_board_takes_the_names_the_sheet_gives_such_nets(tmp_path):
    r = project_builder.build_project(UNNAMED, tmp_path, project_name="p")
    block = r["sheet_layout"]
    assert block["drawn_by"] == "rule", block
    assert block["renamed_nets"]["Net-(C1-Pad2)"] == "GND"
    assert (r["netlist_partition"]["ok"], r["netlist_partition"]["names_checked"]) == (True, True)
    board = (tmp_path / "p.kicad_pcb").read_text()
    assert '"GND"' in board
    assert "Net-(C1-Pad2)" not in board
    # A reader with the spec alone finds them too: the build record tells it (#366).
    followed = {f["spec_net"]: f["board_net"]
                for f in r["netlist_partition"]["auto_names_followed"]}
    assert followed["Net-(C1-Pad2)"] == "GND"
    assert followed_names(UNNAMED, tmp_path / "p.kicad_pcb") == followed


REFERENCE = written("""
U1 | ATmega328P-A | MCU_Microchip_ATmega:ATmega328P-A | Package_QFP:TQFP-32_7x7mm_P0.8mm
C1 | 100nF
C2 | 100nF
J1 | POWER | x2
J2 | IO | x2
""", """
VCC: J1.1 U1.4 U1.6 U1.18 C1.1
GND: J1.2 U1.3 U1.5 U1.21 C1.2 C2.2
VSSA: U1.20 C2.1
IO1: U1.1 J2.1
IO2: U1.2 J2.2
""")


def test_a_ground_name_on_a_reference_pin_is_no_ground():
    """Its name stands at a supply symbol, not as text on the wire (O18)."""
    d, _report = _drawn(REFERENCE)
    assert not d.is_ground("VSSA")
    assert _classes(d) == {"GND": "ground", "VCC": "supply", "VSSA": "supply"}
    assert "VSSA" not in {n for n, *_ in d.labels}
    live, ground = sorted(d.pins("C2"), key=lambda q: q.at[1])
    assert (live.net, ground.net) == ("VSSA", "GND")


def test_a_ground_name_on_a_ground_pin_is_believed():
    spec = json.loads(json.dumps(REFERENCE).replace('"VSSA"', '"AREF"'))
    spec["nets"][1]["name"] = "VSSA"
    d, report = _drawn(spec)
    assert _classes(d)["VSSA"] == "ground"
    assert report.renamed == {}


def test_a_supply_nobody_named_has_the_name_of_its_pin():
    spec = written("""
U1 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
C1 | 100nF
R1 | 10k
R2 | 10k
J1 | IO | x2
""", """
Net-(U1-V+): U1.5 C1.1 R1.1
GND: U1.2 C1.2 R2.2 J1.2
Net-(U1-+): U1.3 R1.2 R2.1
OUT: U1.1 U1.4 J1.1
""")
    d, report = _drawn(spec)
    assert report.renamed == {"Net-(U1-V+)": "V+"}
    assert _classes(d) == {"V+": "supply", "GND": "ground"}


# --- one answer ---------------------------------------------------------------

def _between(net):
    """A net between two headers and two parts, none of whose pins tells what it is."""
    return written("""
D1 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
R1 | 1k
R2 | 10k
J1 | IN | x2
J2 | OUT | x2
""", f"""
{net}: J1.1 J2.1 R1.1 R2.1
GND: J1.2 J2.2 D1.1 R2.2
LAMP: R1.2 D1.2
""")


@pytest.mark.parametrize(("net", "turn"), [
    ("+5V", 0), ("5V", 0), ("3V3", 0), ("-12V", 180), ("5V_NEG", 180), ("MINUS_5V", 180),
    ("+5V_USB", 0), ("VIN_12V", 0), ("RDY", None), ("NEG5V_DET", None), ("VIN-", None),
    ("BIAS", None), ("AREF", None), ("VCAP", None), ("LDOCAP", None), ("+IN", None),
    ("-IN", None), ("+TRIGGER", None), ("-FAULT", None), ("+3V3_PG", None), ("V+", None),
    ("V-", None)])
def test_a_name_that_says_it_all_is_read_alike_at_every_step(net, turn):
    """The class in the model, the drawing, the reading and the symbols on the sheet once asked
    four questions: ``5V`` was laid out as a signal and got the arrow of a supply. A net on
    supply pins only is still read by its name in the early steps and by its pins in the model."""
    spec = _between(net)
    reading = Reading(spec)
    m = Model(reading.source, reading)
    d, _report = _drawn(spec)
    supply = turn is not None
    assert (m.c(net) == "P", m.is_supply(net), d.is_supply(net)) == (supply,) * 3
    assert {t for n, _at, t in d.powers if n == net} == ({turn} if supply else set())
    assert net not in {n for n, *_ in d.labels} or not supply
    assert (net in m.neg) == (turn == 180)


def _is_above(d, high, low) -> bool:
    """Is every pin on the net ``high`` of a two-pin part over the one on ``low``?"""
    at = [{q.net: q.at[1] for q in d.pins(r)} for r in d.parts if len(d.pins(r)) == 2]
    both = [y for y in at if {high, low} <= y.keys()]
    return bool(both) and all(y[high] < y[low] for y in both)


def _only(d, *grounds):
    """These nets are the grounds of the sheet, every symbol at one of them included."""
    turned = {t for n, _at, t in d.powers if n in grounds}
    return {n for n, what in _classes(d).items() if what == "ground"} == set(grounds) \
        and turned <= {0, 90, 270}


@pytest.mark.parametrize("net", ["BIAS", "AREF", "VCAP"])
def test_the_node_that_biases_a_transistor_is_a_wire(net, tmp_path):
    """``BIAS`` is the name of a pin that wants a capacitor as well, and says nothing of a
    supply: the base of Q1 once hung on a supply symbol."""
    d, _report = _drawn(written("""
Q1 | MMBT3904 | Transistor_BJT:MMBT3904 | Package_TO_SOT_SMD:SOT-23
R1 | 100k
R2 | 22k
R3 | 4.7k
R4 | 1k
C1 | 1uF
C2 | 1uF
J1 | POWER | x2
J2 | AUDIO | x3
""", f"""
+9V: J1.1 R1.1 R3.1
GND: J1.2 R2.2 R4.2 J2.3
IN: J2.1 C1.1
{net}: C1.2 R1.2 R2.1 Q1.1
COLLECTOR: Q1.3 R3.2 C2.1
EMITTER: Q1.2 R4.1
OUT: C2.2 J2.2
"""))
    assert _classes(d) == {"+9V": "supply", "GND": "ground"}
    assert _erc(d, tmp_path) == []


ZERO = {
    "divider": ("""
R1 | 10k
R2 | 1k
C1 | 100nF
J1 | POWER | x2
J2 | OUT | x2
""", """
24V: J1.1 R1.1
{0}: J1.2 R2.2 C1.2 J2.2
OUT: R1.2 R2.1 C1.1 J2.1
""", "OUT"),
    "lamp": ("""
J1 | IN | x2
J2 | SW | x2
R1 | 1k
R2 | 10k
R3 | 100k
D1 | LED | Device:LED | LED_SMD:LED_0603_1608Metric
Q1 | MMBT3904 | Transistor_BJT:MMBT3904 | Package_TO_SOT_SMD:SOT-23
C1 | 10uF
""", """
12V: J1.1 R1.1 C1.1
{0}: J1.2 J2.2 Q1.2 R3.2 C1.2
LED_A: R1.2 D1.2
LED_K: D1.1 Q1.3
BASE: Q1.1 R2.2 R3.1
CTRL: J2.1 R2.1
""", "12V"),
    "amplifier": ("""
Q1 | BC547 | Transistor_BJT:BC547 | Package_TO_SOT_THT:TO-92_Inline
R1 | 100k
R2 | 22k
R3 | 4.7k
R4 | 1k
C1 | 1uF
C2 | 1uF
C3 | 10uF
J1 | POWER | x2
J2 | AUDIO | x3
""", """
9V: J1.1 R1.1 R3.1 C3.1
{0}: J1.2 R2.2 R4.2 C3.2 J2.3
IN: J2.1 C1.1
BASE: C1.2 R1.2 R2.1 Q1.2
COLLECTOR: Q1.1 R3.2 C2.1
EMITTER: Q1.3 R4.1
OUT: C2.2 J2.2
""", "9V"),
}


@pytest.mark.parametrize("name", ZERO)
@pytest.mark.parametrize("zero", ["0V", "0V0"])
def test_zero_volts_is_the_ground(name, zero, tmp_path):
    """No pin of these circuits says so. The sheet once stood on its head or was given up."""
    parts, nets, high = ZERO[name]
    d, _report = _drawn(written(parts, nets.format(zero)))
    assert _only(d, zero)
    assert _is_above(d, high, zero)
    assert _erc(d, tmp_path) == []


AMPLIFIER = """
U1 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
R1 | 10k
R2 | 10k
R3 | 10k
R4 | 10k
C1 | 100nF
C2 | 10pF
J1 | POWER | x2
J2 | SIGNAL | x4
"""


@pytest.mark.parametrize("nets", ["""
V+: J2.1 R1.1
V-: J2.2 R3.1
INP: R1.2 R2.1 U1.3 C2.1
INN: R3.2 R4.1 U1.4
""", """
INP: J2.1 R1.1
INN: J2.2 R3.1
V+: R1.2 R2.1 U1.3 C2.1
V-: R3.2 R4.1 U1.4
"""], ids=["inputs", "nodes"])
def test_the_two_inputs_of_an_amplifier_are_no_supplies(nets, tmp_path):
    """``V+`` is a supply only where a pin takes or gives one."""
    d, _report = _drawn(written(AMPLIFIER, nets.strip() + """
VCC: J1.1 U1.5 C1.1
GND: J1.2 U1.2 C1.2 R2.2 J2.3 C2.2
OUT: U1.1 R4.2 J2.4
"""))
    assert _classes(d) == {"VCC": "supply", "GND": "ground"}
    assert _erc(d, tmp_path) == []


@pytest.mark.parametrize("source", ["BT1 | 9V | Device:Battery", "chip"])
def test_v_plus_is_a_supply_where_a_battery_or_a_chip_says_so(source):
    parts, nets = "R1 | 10k\nR2 | 10k\nJ2 | OUT | x2\n", "MID: R1.2 R2.1 J2.1\n"
    if source == "chip":
        parts += "J1 | POWER | x2\n" + AMPLIFIER.splitlines()[1]
        nets += "V+: J1.1 U1.5 R1.1\nGND: J1.2 U1.2 R2.2 J2.2\nOUT: U1.1 U1.4\n"
        nets = nets.replace("J2.1", "U1.3 J2.1")
    else:
        parts += source
        nets += "V+: BT1.1 R1.1\nGND: BT1.2 R2.2 J2.2\n"
    d, _report = _drawn(written(parts, nets))
    assert _classes(d) == {"V+": "supply", "GND": "ground"}


def test_a_ground_pin_makes_a_ground_of_a_long_name(tmp_path):
    """The two sides of an isolator. Each ground once had the arrow of a supply, upwards."""
    host, field = "GND_HOST_SIDE_DIGITAL", "GND_FIELD_SIDE_ISOLATED"
    d, _report = _drawn(written("""
U1 | ADuM1201 | Isolator:ADuM1201AR | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
C1 | 100nF
C2 | 100nF
J1 | HOST | x4
J2 | FIELD | x4
""", f"""
3V3: J1.1 U1.1 C1.1
{host}: J1.2 U1.4 C1.2
5V: J2.1 U1.8 C2.1
{field}: J2.2 U1.5 C2.2
TXD: J1.3 U1.3
RXD: J1.4 U1.2
ISO_TXD: J2.3 U1.6
ISO_RXD: J2.4 U1.7
"""))
    assert _only(d, host, field)
    assert _is_above(d, "3V3", host)
    assert _is_above(d, "5V", field)
    assert _erc(d, tmp_path) == []


def test_a_ferrite_between_two_long_ground_names_lifts_neither():
    d, _report = _drawn(written("""
U1 | MCP1700T-3302E | Regulator_Linear:MCP1700x-330xxTT | Package_TO_SOT_SMD:SOT-23
U2 | MCP3201 | Analog_ADC:MCP3201 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
C1 | 1uF
C2 | 1uF
C3 | 100nF
FB1 | 600R | Device:FerriteBead | Inductor_SMD:L_0603_1608Metric
J1 | IN | x2
J2 | SPI | x4
""", """
VIN: J1.1 U1.3 C1.1
GND_POWER_INPUT: J1.2 U1.1 C1.2 C2.2 FB1.1
GND_ANALOG_FRONTEND: FB1.2 U2.4 C3.2 U2.3 J2.4
+3V3: U1.2 C2.1 U2.8 U2.1 C3.1
AIN: U2.2 J2.1
SCK: U2.7 J2.2
CS: U2.5 J2.3
"""))
    assert _only(d, "GND_POWER_INPUT", "GND_ANALOG_FRONTEND")


def test_a_ground_that_a_gpio_switches_is_a_wire():
    d, _report = _drawn(written("""
U1 | ATmega328P-A | MCU_Microchip_ATmega:ATmega328P-A | Package_QFP:TQFP-32_7x7mm_P0.8mm
U2 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
C1 | 100nF
J1 | POWER | x2
J2 | IO | x3
""", """
VCC: J1.1 U1.4 U1.6 U1.18 C1.1 U2.5
GND: J1.2 U1.3 U1.5 U1.21 C1.2 J2.3
SENSOR_GND: U1.1 U2.2
OUT: U2.1 U2.4 J2.1
IN: U2.3 J2.2
"""))
    assert _classes(d) == {"VCC": "supply", "GND": "ground"}


def _dev_board(net, kind):
    """A module that gives ``net`` on a pin of this type. One pin is off the grid, so it is drawn
    as a box."""
    spec = written("""
U1 | DEVBOARD | Test:MODULE
D1 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
R1 | 1k
R2 | 10k
J1 | OLED | x3
J2 | PROBE | x3
""", f"""
{net}: U1.1 J1.1 J2.1 R2.1
GND: U1.2 J1.2 J2.2 D1.1
OUT: U1.3 J1.3 R2.2
LAMP: U1.4 R1.2
LED: R1.1 D1.2
IN: U1.5 J2.3
""")
    pins = [(1, "3.3V", kind, -10.16, 2.54, 0), (2, "GND", "power_in", -10.16, 0, 0),
            (3, "D1", "bidirectional", -10.16, -2.54, 0),
            (4, "D2", "bidirectional", 10.16, 0, 180), (5, "D3", "bidirectional", 10.16, 3, 180)]
    drawn = "".join(f'(pin {t} line (at {x} {y} {a}) (length 2.54) (name "{n}") (number "{k}"))'
                    for k, n, t, x, y, a in pins)
    spec["_lib_symbols"] = {"Test:MODULE": (
        '(symbol "Test:MODULE" (symbol "MODULE_1_1" (rectangle (start -7.62 5.08) '
        f"(end 7.62 -5.08) (stroke (width 0)) (fill (type none))) {drawn}))")}
    return spec


@pytest.mark.parametrize("net", ["3V3", "+3V3", "Net-(J1-Pin_1)"])
@pytest.mark.parametrize(("kind", "supply"), [
    ("output", False), ("tri_state", False), ("open_collector", False), ("open_emitter", False),
    ("power_out", True)])
def test_a_module_that_calls_its_supply_an_output_gets_no_supply_symbol(
        net, kind, supply, tmp_path):
    """The symbol needs a flag, and KiCad calls a flag on an output pin an error: the sheet would
    be thrown away. The net is a wire with its name."""
    spec = _dev_board(net, kind)
    reading = Reading(spec)
    m = Model(reading.source, reading)
    d, report = _drawn(spec)
    assert m.strip == ["U1"]
    named, net = not net.startswith("Net-("), report.renamed.get(net, net)
    assert (m.c(net) == "P", m.is_supply(net)) == (supply, supply)
    assert (net in {n for n, *_ in d.powers}) == supply
    assert (net in {n for n, *_ in d.labels}) == (named and not supply)
    assert _erc(d, tmp_path) == []


@pytest.mark.parametrize("symbol", ["Reference_Voltage:LT1790-2.5", "Connector_Generic:Conn_01x06"])
def test_a_reference_that_nobody_named_feeds_a_wire(symbol, tmp_path):
    """KiCad's own symbol types ``Vout`` as an output, also where the spec has a header strip."""
    if symbol.startswith("Ref") and symbol not in stock_index():
        pytest.skip("this library has no such symbol")
    d, _report = _drawn(written(f"""
U1 | LT1790-2.5 | {symbol} | Package_TO_SOT_SMD:TSOT-23-6
U2 | MCP6001 | Amplifier_Operational:MCP6001-OT | Package_TO_SOT_SMD:SOT-23-5
C1 | 100nF
C2 | 1uF
R1 | 10k
R2 | 10k
J1 | POWER | x2
J2 | IO | x4
""", """
+5V: J1.1 U1.4 U2.5 C1.1
GND: J1.2 U1.1 U1.2 C1.2 C2.2 U2.2 J2.4 R2.2
Net-(U1-Vout): U1.6 C2.1 R1.1 J2.1
Net-(U2-+): R1.2 R2.1 U2.3
OUT: U2.1 U2.4 J2.2
"""))
    assert _classes(d) == {"+5V": "supply", "GND": "ground"}
    assert _erc(d, tmp_path) == []


def test_a_net_of_a_stated_class_is_not_asked_by_its_name_again():
    d, _report = _drawn(REFERENCE)
    reading = Reading(REFERENCE)
    m = Model(reading.source, reading)
    assert (m.c("VSSA"), m.is_supply("VSSA"), d.is_supply("VSSA")) == ("S", False, False)


# --- names --------------------------------------------------------------------

SWITCH = """
D1 | RED | Device:LED | LED_SMD:LED_0603_1608Metric
Q1 | NPN | Simulation_SPICE:NPN | Package_TO_SOT_SMD:SOT-23
Q2 | 2N7002 | Transistor_FET:2N7002 | Package_TO_SOT_SMD:SOT-23
R1 | 1k
R2 | 330
R3 | 10k
J1 | IN | x3
"""


@pytest.mark.parametrize("made_up", [True, False])
def test_a_transistor_has_no_open_drain_that_wants_a_name(made_up):
    """KiCad's own symbol types the collector as an open collector."""
    load, node = ("Net-(Q1-C)", "Net-(Q1-E)") if made_up else ("LOAD", "NODE")
    d, _report = _drawn(written(SWITCH, f"""
VCC: J1.1 R2.2 D1.2
GND: J1.2 Q2.2 R3.2
{load}: Q1.1 R2.1
{node}: Q1.3 D1.1 R3.1
DRIVE: J1.3 R1.1 Q2.1
Net-(Q1-B): R1.2 Q1.2 Q2.3
"""))
    assert load not in {n for n, *_ in d.labels}
    assert _made_up(d) == []


SHARED = written("""
U1 | 74HC595 | 74xx:74HC595 | Package_SO:SOIC-16_3.9x9.9mm_P1.27mm
U2 | 74HC595 | 74xx:74HC595 | Package_SO:SOIC-16_3.9x9.9mm_P1.27mm
C1 | 100nF
C2 | 100nF
J1 | POWER | x2
""", """
VCC: J1.1 U1.16 U2.16 C1.1 C2.1
GND: J1.2 U1.8 U2.8 C1.2 C2.2
Net-(U1-SRCLR): U1.10 U2.10
Net-(U1-SRCLK): U1.11 U2.11
Net-(U1-RCLK): U1.12 U2.12
Net-(U1-OE): U1.13 U2.13
""")


def test_inputs_nobody_drives_are_wired_without_a_name(tmp_path):
    d, report = _drawn(SHARED)
    assert set(_made_up(d)) <= set(report.joined_by_name)  # no room for the wire of one
    assert len(set(_made_up(d))) < 2
    assert _erc(d, tmp_path) == []


def test_a_source_symbol_fits_between_two_rows():
    """KiCad wants a driver on such a net, and between rows there is no room for a PWR_FLAG."""
    d = Drawing(written("J1 | A | x5\nJ2 | B | x5", "\n".join(
        f"N{k}: J1.{k} J2.{k}" for k in range(1, 6))))
    d.place("J1", (25.4, 25.4), 180)
    d.place("J2", (76.2, 25.4), 0)
    rows = [sorted((q for r in ("J1", "J2") for q in d.pins(r) if q.at[1] == y),
                   key=lambda q: q.at) for y in sorted({q.at[1] for q in d.pins("J1")})]
    for a, b in rows:
        d.wires.append((f"N{a.num}", a.at, b.at))
    a, b = rows[2]
    assert flag_spot(d, f"N{a.num}", Scene(d)) is None
    point, end, _turn = tag_spot(d, f"N{a.num}", Scene(d))
    assert a.at[0] < point[0] < b.at[0]
    assert (point[1], abs(end[1] - point[1])) == (a.at[1], pytest.approx(1.27))


BUS = written("J1 | LEFT | x10\nJ2 | RIGHT | x10", "\n".join(
    f"Net-(J1-Pin_{k}): J1.{k} J2.{k}" for k in range(1, 11)))


def test_nets_nobody_named_are_ten_wires_and_no_bus(tmp_path):
    """They were a bus with a short name of its own, until the owner said "probably separate wires"
    (2026-12-24)."""
    d, report = _drawn(BUS)
    assert not d.buses
    assert not d.labels
    assert not report.joined_by_name
    assert _erc(d, tmp_path) == []


def test_two_buses_of_one_word_get_two_names():
    d = Drawing(BUS)
    names = [f"MEM_{w}" for w in ("CLK", "CS", "SDI", "SDO", "WP", "HOLD")]
    d.bus(names[:3], [(0, 0), (0, 10.16)])
    d.bus(names[3:], [(20.32, 0), (20.32, 10.16)])
    assert [d.bus_name(ms) for ms, *_ in d.buses] == ["{MEM}", "{MEM_2}"]
    d.bus(["CLK", "SDI", "WP"], [(40.64, 0), (40.64, 10.16)])  # nothing in common
    assert d.bus_name(["CLK", "SDI", "WP"]) == "{BUS}"
