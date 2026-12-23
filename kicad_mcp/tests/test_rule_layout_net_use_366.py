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
    d, _report = _drawn(REFERENCE)
    assert not d.is_ground("VSSA")
    assert "VSSA" not in {n for n, *_ in d.powers}
    assert _classes(d) == {"GND": "ground", "VCC": "supply"}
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
    ("RDY", None), ("NEG5V_DET", None), ("VIN-", None)])
def test_every_step_agrees_on_what_a_supply_is(net, turn):
    """The class in the model, the drawing, the reading and the symbols on the sheet once asked
    four questions: ``5V`` was laid out as a signal and got the arrow of a supply."""
    spec = _between(net)
    reading = Reading(spec)
    m = Model(reading.source, reading)
    d, _report = _drawn(spec)
    supply = turn is not None
    assert (m.c(net) == "P", m.is_supply(net), d.is_supply(net)) == (supply,) * 3
    assert {t for n, _at, t in d.powers if n == net} == ({turn} if supply else set())
    assert net not in {n for n, *_ in d.labels} or not supply
    assert (net in m.neg) == (turn == 180)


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


@pytest.mark.parametrize("net", ["3V3", "+3V3"])
@pytest.mark.parametrize(("kind", "supply"), [("output", False), ("power_out", True)])
def test_a_module_that_calls_its_supply_an_output_gets_no_supply_symbol(
        net, kind, supply, tmp_path):
    """The symbol needs a flag, and KiCad calls a flag on an output pin an error: the sheet would
    be thrown away. The net is a wire with its name."""
    spec = _dev_board(net, kind)
    reading = Reading(spec)
    m = Model(reading.source, reading)
    d, _report = _drawn(spec)
    assert m.strip == ["U1"]
    assert (m.c(net) == "P", m.is_supply(net)) == (supply, supply)
    assert (net in {n for n, *_ in d.powers}) == supply
    assert (net in {n for n, *_ in d.labels}) == (not supply)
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


def test_a_bus_of_nets_nobody_named_has_a_short_name(tmp_path):
    d, _report = _drawn(BUS)
    assert [d.bus_name(ms) for ms, *_ in d.buses] == ["{J1_Pin}"]
    assert set(d.bus_aliases()["J1_Pin"]) == {n["name"] for n in BUS["nets"]}
    assert _erc(d, tmp_path) == []


def test_two_buses_of_one_word_get_two_names():
    d = Drawing(BUS)
    names = [f"MEM_{w}" for w in ("CLK", "CS", "SDI", "SDO", "WP", "HOLD")]
    d.bus(names[:3], [(0, 0), (0, 10.16)])
    d.bus(names[3:], [(20.32, 0), (20.32, 10.16)])
    assert [d.bus_name(ms) for ms, *_ in d.buses] == ["{MEM}", "{MEM_2}"]
    d.bus(["CLK", "SDI", "WP"], [(40.64, 0), (40.64, 10.16)])  # nothing in common
    assert d.bus_name(["CLK", "SDI", "WP"]) == "{BUS}"
