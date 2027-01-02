"""#868 — exchanged bus lines, an LED with no or a wrong resistor, and a diode that conducts the
wrong way are findings, on a schematic and on a spec; the same circuit wired well stays clean.

First hand-written netlists (no KiCad), then the review's two circuits with one planted fault
each, as a ``.kicad_sch`` with real and with neutral net names, and as a spec.
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from functools import lru_cache
from pathlib import Path

import pytest
from silkrein.analysis.analysis import (
    NetGraph,
    annotate,
    check_bus_lines,
    check_part_wiring,
)
from silkrein.analysis.analysis.i2c_pullups import _series_nets
from silkrein.authoring.authoring.spec_check import check_spec
from silkrein.authoring.authoring.wiring_checks import part_wiring
from silkrein.core.schematic import describe_project
from silkrein.server import verify_summary as vs
from silkrein.server.command import verdict

from tests._stock_extraction import STOCK_SYMBOLS as STOCK
from tests.test_verify_bring_up_402 import _described

REPO = Path(__file__).resolve().parents[2]
REVIEW = REPO / "experiments/adversarial_review_2026-12-25/schematic"
needs_kicad = pytest.mark.skipif(
    shutil.which("kicad-cli") is None or not (STOCK / "Device.kicad_sym").is_file(),
    reason="needs kicad-cli and the stock symbol files")

PARTS = {
    "U1": ("STM32F030F4P6", "MCU_ST_STM32F0:STM32F030F4Px"), "U2": ("24LC256", "Memory_EEPROM:X"),
    "U3": ("BME280", "Sensor:BME280"), "U4": ("CH340C", "Interface_USB:CH340C"),
    "U5": ("24LC256", "Memory_EEPROM:X"), "U6": ("ESP32-C6", "RF_Module:ESP32-C6-WROOM-1"),
    "U7": ("SN65HVD230", "Interface_CAN_LIN:SN65HVD230"),
    "U8": ("MCP2515", "Interface_CAN_LIN:X"), "U9": ("TLC59116", "Driver_LED:TLC59116"),
    "J1": ("USB", "Connector:USB_B"), "J2": ("HDR", "Connector_Generic:Conn_01x04"),
    "R1": ("330", "Device:R"), "R2": ("4.7k", "Device:R"), "R3": ("4.7k", "Device:R"),
    "R4": ("120", "Device:R"), "R5": ("27", "Device:R"), "R6": ("27", "Device:R"),
    "RN1": ("330", "Device:R_Pack02"), "D1": ("RED", "Device:LED"), "D2": ("LED", "Device:LED"),
    "D3": ("1N4148", "Device:D"), "D4": ("SMAJ12A", "Device:D_TVS"),
    "Q1": ("2N7002", "Transistor_FET:2N7002"), "Q2": ("MMBT3904", "Transistor_BJT:MMBT3904"),
    "K1": ("G5V-1", "Relay:G5V-1"), "K2": ("RELAY_COIL", "Device:L"), "M1": ("FAN", "Motor:Fan"),
    "L1": ("2.2uH", "Device:L"), "TP1": ("TP", "Connector:TestPoint"),
}
SUPPLY = {"+3V3": ["U1.16 VDD power_in", "U3.8 VDD power_in"],
          "GND": ["U1.15 VSS power_in", "U3.1 GND power_in"]}


def _graph(nets: dict[str, list[str]], **values: str) -> NetGraph:
    joined = {n: [*SUPPLY.get(n, ()), *nets.get(n, ())] for n in {**SUPPLY, **nets}}
    used = {row.split(".")[0] for rows in joined.values() for row in rows}
    parts = {r: (values.get(r, PARTS[r][0]), PARTS[r][1]) for r in sorted(used)}
    g = NetGraph.from_describe(_described(parts, joined))
    annotate(g)
    return g


# --- bus lines ----------------------------------------------------------------------

I2C = {"A": ["U2.5 SDA bidirectional", "U5.5 SDA bidirectional"],
       "B": ["U2.6 SCL input", "U5.6 SCL input"]}
USB = {"A": ["J1.3 D+ bidirectional", "U4.5 UD+ bidirectional"],
       "B": ["J1.2 D- bidirectional", "U4.6 UD- bidirectional"]}
CAN = {"A": ["U7.7 CANH bidirectional", "U8.7 CANH bidirectional", "R4.1 ~ passive"],
       "B": ["U7.6 CANL bidirectional", "U8.6 CANL bidirectional", "R4.2 ~ passive"]}
UART = {"A": ["U4.2 TXD output", "U6.24 RXD0 bidirectional"],
        "B": ["U4.3 RXD input", "U6.25 TXD0 bidirectional"]}


def _exchanged(nets: dict[str, list[str]], ref: str) -> dict[str, list[str]]:
    """``nets`` with the pins of ``ref`` on each other's line."""
    mine = {n: [r for r in rows if r.startswith(f"{ref}.")] for n, rows in nets.items()}
    return {n: [r for r in rows if r not in mine[n]] + mine["B" if n == "A" else "A"]
            for n, rows in nets.items()}


@pytest.mark.parametrize(("nets", "ref", "kind"), [
    (I2C, "U5", "i2c_lines_exchanged"), (USB, "U4", "usb_lines_exchanged"),
    (CAN, "U8", "can_lines_exchanged"), (UART, "U4", "uart_tx_on_tx")])
def test_two_pins_that_name_different_lines_are_a_finding(nets, ref, kind):
    assert check_bus_lines(_graph(nets))["violations"] == []
    assert check_bus_lines(_graph(nets))["compared"] >= 4
    (found,) = check_bus_lines(_graph(_exchanged(nets, ref)))["violations"]
    assert found["kind"] == kind and ref in found["refs"] and found["severity"] == "error"


def test_the_nets_own_names_accuse_nobody():
    """Both EEPROMs agree; the net names are the ones that are crossed."""
    rep = check_bus_lines(_graph({"I2C_SCL": I2C["A"], "I2C_SDA": I2C["B"]}))
    assert rep["violations"] == [] and rep["not_assessed"] == []


def test_the_odd_part_of_three_is_named():
    nets = {"A": [*I2C["A"], "U3.3 SDA bidirectional"], "B": [*I2C["B"], "U3.4 SCL input"]}
    (found,) = check_bus_lines(_graph(_exchanged(nets, "U3")))["violations"]
    assert "exchanged at U3" in found["reason"]


#: what ST's table says of the two pins of an STM32F030F4
F030 = {("U1", "17"): ["I2C1_SCL", "USART1_TX"], ("U1", "18"): ["I2C1_SDA", "USART1_RX"]}
SENSOR = {"A": ["U1.18 PA10 bidirectional", "U3.3 SDI bidirectional", "R2.1 ~ passive"],
          "B": ["U1.17 PA9 bidirectional", "U3.4 SCK input", "R3.1 ~ passive"],
          "+3V3": ["R2.2 ~ passive", "R3.2 ~ passive"]}


def _sensor_crossed() -> dict[str, list[str]]:
    return {**_exchanged({k: SENSOR[k] for k in "AB"}, "U3"), "+3V3": SENSOR["+3V3"]}


def test_both_lines_on_mcu_pins_that_can_only_be_the_other_one_are_a_finding():
    assert check_bus_lines(_graph(SENSOR), F030)["violations"] == []
    (found,) = check_bus_lines(_graph(_sensor_crossed()), F030)["violations"]
    assert (found["basis"], found["severity"]) == ("pin_functions", "warning")
    assert "PA9" in found["reason"] and "SDA and SCL are exchanged" in found["reason"]


def test_an_mcu_nobody_has_a_table_of_is_not_assessed_until_the_net_is_named():
    rep = check_bus_lines(_graph(_sensor_crossed()))
    assert rep["violations"] == [] and {r["ref"] for r in rep["not_assessed"]} == {"U3"}
    crossed = _sensor_crossed()
    named = {"I2C1_SDA": crossed["A"], "I2C1_SCL": crossed["B"], "+3V3": crossed["+3V3"]}
    says = check_bus_lines(_graph(named))
    assert says["violations"] == [] and {r["reason"].split("the net's ")[1] for r in says[
        "not_assessed"]} == {f"name says {line}: check it against the other end"
                             for line in ("SDA", "SCL")}
    good = {"I2C1_SDA": SENSOR["A"], "I2C1_SCL": SENSOR["B"], "+3V3": SENSOR["+3V3"]}
    assert check_bus_lines(_graph(good))["not_assessed"] == []


def test_an_spi_sensor_is_no_i2c_part():
    """SDI and SCK with no pull-up are SPI: the MCU's pins say nothing about I2C there."""
    crossed = {k: [r for r in rows if not r.startswith("R")]
               for k, rows in _sensor_crossed().items()}
    assert check_bus_lines(_graph(crossed), F030)["bus_pins"] == 0


@pytest.mark.parametrize(("txd", "other"), [
    ("U4.2 TXD output", "U1.8 PA2 bidirectional"),          # no table: could be either
    ("U4.2 TXD bidirectional", "U6.25 TXD0 bidirectional"),  # only one line of the two is joined
])
def test_tx_on_a_pin_that_may_be_an_input_is_not_assessed(txd, other):
    rep = check_bus_lines(_graph({"A": [txd, other], "B": ["U4.3 RXD input"],
                                  "C": ["U6.24 RXD0 bidirectional", "U1.7 PA1 bidirectional"]}))
    assert rep["violations"] == [] and rep["not_assessed"][0]["bus"] == "uart"


def test_the_txd_of_a_transceiver_is_an_input():
    rep = check_bus_lines(_graph({"A": ["U7.1 TXD input", "U6.25 TXD0 bidirectional"],
                                  "B": ["U7.4 RXD output", "U6.24 RXD0 bidirectional"]}))
    assert rep["violations"] == rep["not_assessed"] == [] and rep["compared"] == 4


#: a transceiver's far side, and the net names of its logic side
SIDES = {"can": ["CANH bidirectional", "CANL bidirectional"], "lin": ["LIN bidirectional"],
         "rs485": ["A bidirectional", "B bidirectional", "DE input"],
         "irda": ["IRED_CATHODE passive"]}


def _transceiver(side: str, *, rx: str, tx: str, crossed: bool = False,
                 types: tuple[str, str] = ("output", "input")) -> dict[str, list[str]]:
    """U7's ``RXD`` on ``rx`` with PA11 of U1 and its ``TXD`` on ``tx`` with PA12."""
    rxd, txd = f"U7.4 RXD {types[0]}", f"U7.1 TXD {types[1]}"
    return {rx: ["U1.21 PA11 bidirectional", txd if crossed else rxd],
            tx: ["U1.22 PA12 bidirectional", rxd if crossed else txd],
            **{f"S{k}": [f"U7.{k + 10} {pin}"] for k, pin in enumerate(SIDES[side])}}


@pytest.mark.parametrize("types", [("output", "input"), ("bidirectional", "bidirectional")])
@pytest.mark.parametrize(("side", "rx", "tx"), [
    ("can", "CAN_RX", "CAN_TX"), ("can", "CANRXD", "CANTXD"), ("lin", "LIN_RX", "LIN_TX"),
    ("rs485", "RS485_RXD", "RS485_TXD"), ("irda", "IR_RX", "IR_TX")])
def test_the_net_settles_the_rxd_of_a_transceiver(side, rx, tx, types):
    """Nobody has a table of the MCU; the part is not crossed, so the net says RX as its pin."""
    assert check_bus_lines(_graph(_transceiver(side, rx=rx, tx=tx, types=types)))[
        "not_assessed"] == []
    (row,) = check_bus_lines(_graph(_transceiver(side, rx=rx, tx=tx, types=types, crossed=True))
                             )["not_assessed"]
    assert row["name"] == "RXD" and "the net's name says TX" in row["reason"]
    (row,) = check_bus_lines(_graph(_transceiver(side, rx="N1", tx="N2", types=types))
                             )["not_assessed"]
    assert (row["name"], row["net"]) == ("RXD", "N1")


def test_a_can_transceiver_asks_for_the_mcus_can_functions():
    """Neutral net names. PA11 has a UART's TX too, and is still the RX of the CAN controller."""
    can = {("U1", "21"): ["CAN_RX", "USART1_TX"], ("U1", "22"): ["FDCAN1_TX", "USART1_RX"]}
    good = check_bus_lines(_graph(_transceiver("can", rx="N1", tx="N2")), can)
    assert good["not_assessed"] == good["violations"] == [] and good["compared"] == 2
    (row,) = check_bus_lines(_graph(_transceiver("can", rx="N1", tx="N2", crossed=True)), can)[
        "not_assessed"]
    assert "(PA12) can carry CAN's TX and not its RX" in row["reason"]


def test_a_termination_does_not_join_the_two_lines():
    g = _graph(CAN)
    assert _series_nets(g, "A") == ["A", "B"]               # what a plain walk makes of it
    assert check_bus_lines(g)["not_assessed"] == []


def test_a_series_resistor_carries_the_line_on():
    nets = {"A": [USB["A"][0], "R5.1 ~ passive"], "B": [USB["B"][0], "R6.1 ~ passive"],
            "C": ["R5.2 ~ passive", USB["B"][1]], "D": ["R6.2 ~ passive", USB["A"][1]]}
    (found,) = check_bus_lines(_graph(nets))["violations"]
    assert found["nets"] == ["A", "B", "C", "D"]


def test_a_charger_port_with_both_lines_joined_is_no_exchange():
    rep = check_bus_lines(_graph({"A": [USB["A"][0], USB["B"][0], USB["A"][1]],
                                  "B": [USB["B"][1]]}))
    assert rep["violations"] == [] and "joined at J1" in rep["not_assessed"][0]["reason"]


# --- LEDs ---------------------------------------------------------------------------

LED, LED_K = "D1.2 A passive", "D1.1 K passive"
PA4 = "U1.10 PA4 bidirectional"
R_IN, R_OUT = "R1.1 ~ passive", "R1.2 ~ passive"
GOOD_LED = {"DRV": [PA4, R_IN], "A": [R_OUT, LED], "GND": [LED_K]}


def _led(nets: dict[str, list[str]], **values: str) -> dict:
    return check_part_wiring(_graph(nets, **values))


FET = ["Q1.1 G input", "Q1.2 S passive", "Q1.3 D passive"]


@pytest.mark.parametrize(("nets", "values", "kind"), [
    ({"A": [PA4, LED], "GND": [LED_K]}, {}, "led_no_resistor"),
    ({"+3V3": [LED], "K": [PA4, LED_K]}, {}, "led_no_resistor"),
    ({"+3V3": [LED], "GND": [LED_K]}, {}, "led_no_resistor"),
    ({"+3V3": [LED], "K": [LED_K, FET[2]], "GND": [FET[1]], "G": [FET[0]]}, {},
     "led_no_resistor"),
    (GOOD_LED, {"R1": "0R"}, "led_no_resistor"),
    (GOOD_LED, {"R1": "3.3"}, "led_current_high"),
    (GOOD_LED, {"R1": "330M"}, "led_current_low"),
    # no supply voltage known, and dark at any
    ({"DRV": ["U9.5 OUT0 open_collector", R_IN], "A": [R_OUT, LED_K], "+3V3": [LED]},
     {"R1": "330M"}, "led_current_low"),
])
def test_an_led_with_no_or_a_wrong_resistor_is_a_finding(nets, values, kind):
    (found,) = _led(nets, **values)["violations"]
    assert (found["kind"], found["ref"]) == (kind, "D1")


@pytest.mark.parametrize(("nets", "values"), [
    (GOOD_LED, {}),
    (GOOD_LED, {"R1": "R0402_330R_1%"}),
    # the resistor on the other leg
    ({"A": [PA4, LED], "K": [LED_K, R_IN], "GND": [R_OUT]}, {}),
    ({"+3V3": [LED], "K": [LED_K, R_IN], "D": [R_OUT, FET[2]], "GND": [FET[1]], "G": [FET[0]]},
     {}),
    # one element of a resistor pack
    ({"DRV": [PA4, "RN1.1 R1.1 passive"], "A": ["RN1.4 R1.2 passive", LED], "GND": [LED_K]}, {}),
])
def test_an_led_with_its_resistor_is_clean(nets, values):
    rep = _led(nets, **values)
    assert rep["violations"] == rep["not_assessed"] == [] and rep["leds"] == 1


@pytest.mark.parametrize(("nets", "values", "needs"), [
    # a constant-current driver, a connector and a bipolar transistor may set the current
    ({"+3V3": [LED], "K": [LED_K, "U9.5 OUT0 open_collector"]}, {}, "U9.5 (OUT0)"),
    ({"A": [LED, "J2.1 Pin_1 passive"], "GND": [LED_K]}, {}, "J2.1"),
    ({"+3V3": [LED], "K": [LED_K, "Q2.3 C passive"], "E": ["Q2.2 E passive"],
      "B": ["Q2.1 B input"]}, {}, "Q2.3"),
    (GOOD_LED, {"R1": "TBD"}, "cannot be read"),
    (GOOD_LED, {"R1": "10", "D1": "LED"}, "forward voltage"),
    ({"A": [PA4, LED], "GND": [LED_K]}, {"D1": "RED 5V"}, "inside the LED"),
    # a resistor, but a connector drives it: the board's own rails say nothing about J2
    ({"IN": ["J2.1 Pin_1 passive", R_IN], "A": [R_OUT, LED], "GND": [LED_K],
      "+3V3": ["U1.1 VDD power_in"]}, {"R1": "330"}, "voltage that drives it is not known"),
    # nothing on the resistor's far net at all
    ({"IN": [R_IN], "A": [R_OUT, LED], "GND": [LED_K]}, {"R1": "330"},
     "voltage that drives it is not known"),
])
def test_an_led_nobody_can_judge_is_said_and_not_accused(nets, values, needs):
    rep = _led(nets, **values)
    assert rep["violations"] == [] and needs in rep["not_assessed"][0]["reason"]


def _behind(series: tuple[str, str], *between: str) -> dict[str, list[str]]:
    """+3V3, then the two-pin part whose two pads are ``series``, D1 and R1 to ground."""
    return {"+3V3": [series[0]], "S": [series[1], *between, LED], "K": [LED_K, R_IN],
            "GND": [R_OUT]}


DIODE = ("D3.2 A passive", "D3.1 K passive")


@pytest.mark.parametrize(("nets", "values", "kinds"), [
    # (3.3 - 1.6 - 0.2) / 10k = 0.15 mA: dim, and not dark (#1065)
    (_behind(DIODE), {"D3": "BAT54", "R1": "10k"}, []),
    (_behind(DIODE), {"D3": "1N4148", "R1": "330"}, []),
    # wrong whatever the diode takes
    (_behind(DIODE), {"D3": "BAT54", "R1": "100k"}, ["led_current_low"]),
    (_behind(DIODE), {"D3": "1N4148", "R1": "3.3"}, []),        # 2.4 + 1.0 V: may be nothing
    ({**_behind(DIODE), "+5V": [DIODE[0]], "+3V3": []}, {"D3": "BAT54", "R1": "3.3"},
     ["led_current_high"]),
    # a second LED takes an LED's voltage: 3.3 V less twice 1.6 V
    (_behind(("D2.2 A passive", "D2.1 K passive")), {"D2": "RED", "R1": "10k"},
     ["led_current_low", "led_current_low"]),
])
def test_a_diode_in_series_takes_a_diodes_voltage_and_not_an_leds(nets, values, kinds):
    rep = _led(nets, **values)
    assert [v["kind"] for v in rep["violations"]] == kinds


@pytest.mark.parametrize("zener", ["BZX84C3V3", "Zener 3V3", "ZMM3V3", "PDZ3.3B", "P6KE6.8A"])
def test_a_zener_in_series_takes_a_voltage_nobody_reads(zener):
    """5 V, a 3.3 V Zener and a red LED leave nothing for 33 ohm, which a plain diode does not."""
    nets = {"+5V": [DIODE[1]], "S": [DIODE[0], LED], "K": [LED_K, R_IN], "GND": [R_OUT]}
    rep = _led(nets, D3=zener, R1="33")
    assert rep["violations"] == [] and "D3 in reverse" in rep["not_assessed"][0]["reason"]
    forward = {**nets, "+5V": [DIODE[0]], "S": [DIODE[1], LED]}
    (found,) = _led(forward, D3="BAT54", R1="33")["violations"]
    assert found["kind"] == "led_current_high"


#: 5 V and D1 with a diode ahead of it or behind it: ``series`` is its pads as the current goes
def _ahead(series: tuple[str, str]) -> dict[str, list[str]]:
    return {**_behind(series), "+5V": [series[0]], "+3V3": []}


def _after(series: tuple[str, str]) -> dict[str, list[str]]:
    return {"+5V": [R_IN], "S": [R_OUT, LED], "K": [LED_K, series[0]], "GND": [series[1]]}


@pytest.mark.parametrize("wired", [_ahead, _after])
@pytest.mark.parametrize("part", ["UDZS3.3B", "XYZ123", "1N4148"])
def test_a_diode_in_reverse_is_not_assessed_whatever_its_part_number(part, wired):
    """It conducts only by breaking down, at a voltage nobody reads (#1100)."""
    for ohms in ("33", "330"):          # too much, and enough, were it a plain diode
        rep = _led(wired(DIODE[::-1]), D3=part, R1=ohms)
        (row,) = rep["not_assessed"]
        assert rep["violations"] == [] and row["ref"] == "D1" and "D3 in reverse" in row["reason"]
    # too little whatever the diode takes: it only takes more off
    (found,) = _led(wired(DIODE[::-1]), D3=part, R1="330M")["violations"]
    assert found["kind"] == "led_current_low"


@pytest.mark.parametrize("wired", [_ahead, _after])
@pytest.mark.parametrize("part", ["UDZS3.3B", "XYZ123", "BZX84C3V3", "BAT54"])
def test_a_forward_diode_is_a_plain_diode_whatever_its_part_number(part, wired):
    assert _led(wired(DIODE), D3=part, R1="330")["not_assessed"] == []
    (found,) = _led(wired(DIODE), D3=part, R1="10")["violations"]
    assert found["kind"] == "led_current_high"


@pytest.mark.parametrize(("part", "pads", "high"), [
    # no A and K: the part number is all there is
    ("BZX84C3V3", ("D3.1 1 passive", "D3.2 2 passive"), False),
    ("1N4148", ("D3.1 1 passive", "D3.2 2 passive"), True),
    # it blocks both ways, so the pin names of a borrowed symbol say nothing
    ("SMBJ5.0CA", DIODE, False), ("SMBJ5.0CA", DIODE[::-1], False),
    ("SM6T6V8CA", DIODE, False),            # of no listed family
    ("SMAJ5.0CA_R1_00001", DIODE, False), ("SMBJ5.0CAHE3", DIODE, False),   # an ordering suffix
    ("SMAJ5.0A", DIODE, True),              # one-way, forward: a plain diode's drop
])
def test_a_diode_with_no_direction_is_known_by_its_part_number(part, pads, high):
    rep = _led(_ahead(pads), D3=part, R1="10")
    assert [v["kind"] for v in rep["violations"]] == ["led_current_high"] * high
    assert high or "forward voltage decides" in rep["not_assessed"][0]["reason"]


LED2 = ("D2.2 A passive", "D2.1 K passive")


def _split(first: tuple[str, str], last: tuple[str, str]) -> dict[str, list[str]]:
    """12 V, the part ``first``, R1, the part ``last``, ground: pads as the current goes."""
    return {"+12V": [first[0], "U1.1 VDDA power_in"], "S": [first[1], R_IN],
            "K": [R_OUT, last[0]], "GND": [last[1]]}


D2_AHEAD = _split(LED2[::-1], (LED, LED_K))
D2_AFTER = _split((LED, LED_K), LED2[::-1])
#: no part between the two LEDs: both anodes, or both cathodes, are alone on S
D2_TOUCHES = {"+12V": [LED2[1], "U1.1 VDDA power_in"], "S": [LED2[0], LED], "K": [LED_K, R_IN],
              "GND": [R_OUT]}


@pytest.mark.parametrize("nets", [D2_AHEAD, D2_AFTER, D2_TOUCHES])
def test_a_second_led_in_reverse_is_not_assessed_and_not_counted_as_forward(nets):
    """D2 blocks the loop, so D1 does not get the 720 mA a forward D2 would leave (#1113)."""
    for ohms in ("10", "10k"):
        rep = _led(nets, R1=ohms)
        assert rep["violations"] == []
        said = {row["ref"]: row["reason"] for row in rep["not_assessed"]}
        assert "D2 in reverse" in said["D1"] and "D1 in reverse" in said["D2"]
        # D2 is the one that is wired backwards, and is said to be so once
        found = part_wiring(_graph(nets, R1=ohms))["violations"]
        assert [(v["kind"], v["ref"]) for v in found if v["ref"] == "D1"] == []
        assert [v["kind"] for v in found] == ["led_reversed"] * (nets is not D2_TOUCHES)
    # the resistor alone keeps both dark, whatever D2 takes
    assert {v["kind"] for v in _led(nets, R1="330M")["violations"]} == {"led_current_low"}


def _no_resistor(first: tuple[str, str], last: tuple[str, str]) -> dict[str, list[str]]:
    """12 V, the part ``first``, the part ``last``, ground: pads as the current goes."""
    return {"+12V": [first[0], "U1.1 VDDA power_in"], "S": [first[1], last[0]], "GND": [last[1]]}


@pytest.mark.parametrize("nets", [_no_resistor(LED2[::-1], (LED, LED_K)),
                                  _no_resistor((LED, LED_K), LED2[::-1])])
def test_a_second_led_in_reverse_is_named_with_no_resistor_in_the_loop(nets):
    """The reason took D2 for forward and asked for a sum of forward voltages (#1126)."""
    rep = _led(nets)
    assert rep["violations"] == []
    said = {row["ref"]: row["reason"] for row in rep["not_assessed"]}
    assert "D2 in reverse" in said["D1"] and "D1 in reverse" in said["D2"]


def test_a_diode_in_reverse_is_named_with_no_resistor_and_a_forward_led_is_not():
    (row,) = _led(_no_resistor(DIODE[::-1], (LED, LED_K)), D3="1N4148")["not_assessed"]
    assert row["ref"] == "D1" and "D3 in reverse" in row["reason"]
    rows = _led(_no_resistor(LED2, (LED, LED_K)))["not_assessed"]
    assert [r["ref"] for r in rows] == ["D1", "D2"]
    assert all("sum of the forward voltages" in r["reason"] for r in rows)


def test_a_second_led_in_reverse_does_not_take_a_forward_leds_voltage():
    """3.3 V less twice 1.6 V blamed the 10k; with D2 the right way round it still does."""
    nets = {**D2_AHEAD, "+3V3": [LED2[1]], "+12V": []}
    assert _led(nets, R1="10k")["violations"] == []


@pytest.mark.parametrize("pads", [LED2, ("D2.2 2 passive", "D2.1 1 passive"),
                                  ("D2.1 1 passive", "D2.2 2 passive")])
def test_a_second_led_that_is_forward_or_has_no_direction_is_two_leds(pads):
    rep = _led(_split(pads, (LED, LED_K)), R1="10")
    assert [(v["kind"], v["ref"]) for v in rep["violations"]] == [
        ("led_current_high", "D1"), ("led_current_high", "D2")]
    assert "720 to 880 mA" in rep["violations"][0]["reason"]


def test_two_leds_on_a_net_with_a_test_point_are_not_taken_for_back_to_back():
    """A test pad may feed the net, so the two LEDs on it are not known to be in series."""
    nets = {**D2_TOUCHES, "S": [*D2_TOUCHES["S"], "TP1.1 1 passive"]}
    for ohms in ("10", "20k"):
        rep = _led(nets, R1=ohms)
        assert rep["violations"] == []
        assert not any("in reverse" in row["reason"] for row in rep["not_assessed"])
        assert {row["ref"] for row in rep["not_assessed"]} == {"D1", "D2"}


def test_two_unnamed_leds_on_one_undriven_net_are_not_followed_through_each_other():
    nets = {"+12V": ["D2.1 1 passive", "U1.1 VDDA power_in"],
            "S": ["D2.2 2 passive", "D1.2 2 passive"], "K": ["D1.1 1 passive", R_IN],
            "GND": [R_OUT]}
    rep = _led(nets, R1="10")
    assert rep["violations"] == [] and len(rep["not_assessed"]) == 2


def test_an_led_with_no_pin_names_gives_its_loop_no_direction():
    nets = {"+5V": [DIODE[1]], "S": [DIODE[0], "D1.2 2 passive"], "K": ["D1.1 1 passive", R_IN],
            "GND": [R_OUT]}
    for part, kinds in (("BZX84C3V3", []), ("1N4148", ["led_current_high"])):
        assert [v["kind"] for v in _led(nets, D3=part, R1="10")["violations"]] == kinds


# --- diodes across a load -------------------------------------------------------------

COIL = {"+12V": ["K2.1 1 passive", "D3.1 K passive"],
        "DRV": ["K2.2 2 passive", "D3.2 A passive", FET[2]], "GND": [FET[1]], "G": [FET[0]]}
REVERSED = {**COIL, "+12V": ["K2.1 1 passive", "D3.2 A passive"],
            "DRV": ["K2.2 2 passive", "D3.1 K passive", FET[2]]}


def _renamed(nets: dict[str, list[str]], old: str, new: str) -> dict[str, list[str]]:
    return {new if n == old else n: rows for n, rows in nets.items()}


@pytest.mark.parametrize("supply", ["+12V", "N7"])
@pytest.mark.parametrize("load", ["K2", "K1", "M1"])
def test_a_reversed_flyback_diode_is_a_finding(load, supply):
    """``N7`` is no rail by its name: the transistor under the coil says which side is which."""
    def on(nets):
        return _renamed({n: [r.replace("K2.", f"{load}.") for r in rows]
                         for n, rows in nets.items()}, "+12V", supply)
    good = check_part_wiring(_graph(on(COIL)))
    assert good["violations"] == good["not_assessed"] == [] and good["load_diodes"] == 1
    (found,) = check_part_wiring(_graph(on(REVERSED)))["violations"]
    assert found["kind"] == "flyback_diode_reversed" and f"across {load}" in found["reason"]


@pytest.mark.parametrize("nets", [
    {n: [r.replace(" K ", " 1 ").replace(" A ", " 2 ") for r in rows]
     for n, rows in REVERSED.items()},                                     # no pin names
    _renamed({**REVERSED, "GND": [], "G": [], "DRV": REVERSED["DRV"][:2]}, "+12V", "X"),
])
def test_a_polarity_nobody_can_read_is_not_assessed(nets):
    rep = check_part_wiring(_graph(nets))
    assert rep["violations"] == [] and rep["load_diodes"] == 1
    assert rep["not_assessed"][0]["ref"] == "D3"


def test_a_diode_from_a_rail_to_ground_shorts_it():
    ok = {"+3V3": ["D3.1 K passive"], "GND": ["D3.2 A passive"]}
    assert check_part_wiring(_graph(ok))["violations"] == []
    (found,) = check_part_wiring(_graph(
        {"+3V3": ["D3.2 A passive"], "GND": ["D3.1 K passive"]}))["violations"]
    assert found["kind"] == "diode_shorts_rail"


@pytest.mark.parametrize("nets", [
    {"+3V3": ["D3.1 1 passive"], "GND": ["D3.2 2 passive"]},
    {"+3V3": ["D3.2 ~ passive"], "GND": ["D3.1 ~ passive"]},
])
def test_a_rail_to_ground_diode_without_pin_names_is_not_assessed(nets):
    """It may short the rail or clamp it: the docstring's promise (#1065)."""
    rep = check_part_wiring(_graph(nets))
    (row,) = rep["not_assessed"]
    assert rep["violations"] == [] and row["ref"] == "D3" and "+3V3" in row["reason"]
    assert rep["load_diodes"] == rep["checked"] == 1            # looked at, and not judged
    assert _bring_up(nets)["part_wiring"]["status"] == "partly_assessed"


def test_a_rail_to_ground_diode_counts_whichever_way_round_it_is():
    for anode, cathode in (("GND", "+3V3"), ("+3V3", "GND")):
        rep = check_part_wiring(_graph({anode: ["D3.2 A passive"], cathode: ["D3.1 K passive"]}))
        assert rep["load_diodes"] == 1 and rep["not_assessed"] == []


def test_an_unnamed_diode_that_is_not_from_rail_to_ground_is_left_alone():
    for nets in ({"+3V3": ["D3.1 1 passive"], "X": ["D3.2 2 passive"]},
                 {"VEE": ["D3.1 1 passive"], "GND": ["D3.2 2 passive"]}):
        rep = check_part_wiring(_graph(nets))
        assert rep["not_assessed"] == [] and rep["checked"] == 0


def test_a_two_way_clamp_and_a_converters_inductor_are_no_flyback_diode():
    rep = check_part_wiring(_graph({
        "+12V": ["K2.1 1 passive", "D4.1 A1 passive", "L1.1 1 passive", "D3.2 A passive"],
        "DRV": ["K2.2 2 passive", "D4.2 A2 passive"], "SW": ["L1.2 2 passive", "D3.1 K passive"]}))
    assert rep["violations"] == rep["not_assessed"] == [] and rep["checked"] == 0


# --- the LED current limits (#1286) ------------------------------------------------------

def _led_with(record: dict, *, r1: str = "150", **limits: float) -> dict:
    """GOOD_LED, 3.3 V through ``r1``, with ``record`` on the LED: 150 ohm gives 0.7 to 11 mA
    and 10 ohm 10 to 170 mA."""
    g = _graph({**GOOD_LED, "+3V3": ["U1.1 VDDA power_in"]}, R1=r1)
    g.components["D1"] = {**g.components["D1"], **record}
    return check_part_wiring(g, **limits)


def _kinds(rep: dict) -> list[str]:
    return [v["kind"] for v in rep["violations"]]


def test_the_led_current_limits_are_arguments():
    red = {"value": "RED"}              # 6 to 11.3 mA through 150 ohm
    assert _kinds(_led_with(red)) == [] and _led_with(red)["not_assessed"] == []
    low = _led_with(red, led_max_a=5e-3)
    assert _kinds(low) == ["led_current_high"] and "5 mA" in low["violations"][0]["reason"]
    assert _kinds(_led_with(red, led_min_a=12e-3)) == ["led_current_low"]
    assert _kinds(_led_with(red, r1="330M", led_min_a=1e-12)) == []


@pytest.mark.parametrize("limits", [{"led_min_a": 0.0}, {"led_max_a": 1e-5},
                                    {"led_max_a": float("nan")}])
def test_led_limits_that_cannot_be_meant_are_refused(limits):
    with pytest.raises(ValueError, match="LED current limits"):
        _led_with({}, **limits)


@pytest.mark.parametrize("record", [
    {"ratings": {"current_a": 5e-3}}, {"properties": {"Forward Current": "5mA"}},
    {"properties": {"If": "5 mA"}}, {"properties": {"Rated_Current": "0.005A"}},
    {"ratings": {"current_a": 5e-3}, "properties": {"If": "50mA"}}])
def test_a_rated_current_on_the_part_record_wins(record):
    """Over the default, and over an argument that is meant for every LED."""
    red = {"value": "RED", **record}
    for limits in ({}, {"led_max_a": 1.0}):
        (found,) = _led_with(red, **limits)["violations"]
        assert found["kind"] == "led_current_high" and "its rated 5 mA" in found["reason"]


def test_a_higher_rating_clears_and_a_power_led_is_held_to_its_own():
    red = {"value": "RED"}              # 90 to 170 mA through 10 ohm
    assert _kinds(_led_with(red, r1="10")) == ["led_current_high"]
    assert _kinds(_led_with({**red, "ratings": {"current_a": 0.35}}, r1="10")) == []
    power = {"value": "RED 1W"}
    assert _kinds(_led_with(power, r1="10")) == []
    assert _kinds(_led_with({**power, "ratings": {"current_a": 0.05}}, r1="10")) == [
        "led_current_high"]


@pytest.mark.parametrize("text", ["20", "20MA", "see datasheet"])
def test_a_rated_current_that_cannot_be_read_is_not_assessed(text):
    rep = _led_with({"value": "RED", "properties": {"Forward Current": text}})
    assert rep["violations"] == [] and "cannot be read" in rep["not_assessed"][0]["reason"]


@pytest.mark.parametrize("field", ["Peak Forward Current", "Reverse Current", "Value"])
def test_another_current_is_not_the_rated_one(field):
    rep = _led_with({"value": "RED", "properties": {field: "5mA"}})
    assert rep["violations"] == rep["not_assessed"] == []


# --- what verify and the command line make of it ----------------------------------------

def _bring_up(nets, **values) -> dict:
    joined = {n: [*SUPPLY.get(n, ()), *nets.get(n, ())] for n in {**SUPPLY, **nets}}
    used = {row.split(".")[0] for rows in joined.values() for row in rows}
    parts = {r: (values.get(r, PARTS[r][0]), PARTS[r][1]) for r in sorted(used)}
    return vs.bring_up(Path("b.kicad_sch"), lambda _p: _described(parts, joined))["checks"]


def test_verify_says_found_clean_open_and_nothing_to_look_at():
    crossed = _bring_up({**_exchanged(I2C, "U5"), **{k: GOOD_LED[k] for k in ("DRV", "GND")},
                         "LED": GOOD_LED["A"]})
    assert crossed["bus_lines"]["status"] == "findings"
    assert crossed["part_wiring"]["status"] == "no_findings"
    assert _bring_up(_sensor_crossed())["bus_lines"]["status"] == "partly_assessed"
    empty = _bring_up({})
    assert {empty[k]["status"] for k in ("bus_lines", "part_wiring")} == {"not_assessed"}


def test_a_check_with_nothing_before_it_is_no_clean_result():
    for rep in (check_bus_lines(_graph({})), check_part_wiring(_graph({}))):
        assert verdict.judge("enhanced_erc_report", {"block": rep})[2] == verdict.GAP
    assert verdict.judge("enhanced_erc_report", {
        "a": check_bus_lines(_graph(I2C)), "b": _led(GOOD_LED)})[2] == verdict.CLEAN


# --- the review's circuits ------------------------------------------------------------

@lru_cache
def _review(name: str):
    spec = importlib.util.spec_from_file_location(f"_review_868_{name}", REVIEW / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _planted(name: str, *, neutral: bool = False) -> dict:
    circuit = _review("circuits").build(name)
    return _review("circuits").neutral(circuit) if neutral else circuit


#: fault -> (bring-up check, kind, rule of check_spec)
PLANTED = {
    "i2c_swapped_at_sensor": ("bus_lines", "i2c_lines_exchanged", "parts.bus_lines_exchanged"),
    "usb_dp_dm_swapped": ("bus_lines", "usb_lines_exchanged", "parts.bus_lines_exchanged"),
    "led_no_resistor": ("part_wiring", "led_no_resistor", "parts.led_current"),
    "led_resistor_10x_low": ("part_wiring", "led_current_high", "parts.led_current"),
    "led_resistor_typed_330M": ("part_wiring", "led_current_low", "parts.led_current"),
    "led_reversed": ("part_wiring", "led_reversed", "parts.polarity_suspect"),
    "flyback_diode_reversed": ("part_wiring", "flyback_diode_reversed", "parts.diode_reversed"),
    "electrolytic_reversed": ("part_wiring", "part_reversed", "parts.symbol_wrong_polarity"),
    "mosfet_ds_swapped": ("part_wiring", "transistor_pins_exchanged", "parts.symbol_wrong_pins"),
}


def _checks(circuit: dict, tmp_path: Path) -> dict:
    sch = _review("mk_sch").make(circuit, tmp_path, "p", symdir=str(STOCK))
    return vs.bring_up(sch, describe_project)["checks"]


@needs_kicad
@pytest.mark.parametrize("name", PLANTED)
def test_a_planted_fault_is_found_on_the_schematic(name, tmp_path):
    check, kind, _rule = PLANTED[name]
    checks = _checks(_planted(name), tmp_path)
    assert [w["kind"] for w in checks[check]["worst"]] == [kind]
    other = "part_wiring" if check == "bus_lines" else "bus_lines"
    assert "findings" not in checks[other] or checks[other]["findings"] == 0


@needs_kicad
@pytest.mark.parametrize("name", ["i2c_swapped_at_sensor", "usb_dp_dm_swapped"])
def test_exchanged_lines_are_found_when_no_net_has_a_name(name, tmp_path):
    got = _checks(_planted(name, neutral=True), tmp_path)["bus_lines"]
    assert [w["kind"] for w in got["worst"]] == [PLANTED[name][1]]


@needs_kicad
@pytest.mark.parametrize("neutral", [False, True])
def test_the_two_good_circuits_are_clean(neutral, tmp_path):
    """The node's UART is crossed, as it must be."""
    node = _checks(_planted("node", neutral=neutral), tmp_path / "node")
    assert node["bus_lines"]["status"] == "no_findings"
    assert node["bus_lines"]["compared"] == node["bus_lines"]["bus_pins"] == 10
    assert node["part_wiring"]["findings"] == 0
    supply = _checks(_planted("supply", neutral=neutral), tmp_path / "supply")
    assert supply["part_wiring"]["findings"] == 0 and supply["part_wiring"]["load_diodes"] == 1


@needs_kicad
@pytest.mark.parametrize("name", PLANTED)
def test_a_planted_fault_is_found_on_the_spec(name):
    def rules(circuit):
        got = check_spec(_review("circuits").as_spec(circuit), forecast=False)
        return {f["rule"] for f in got["findings"] if f["rule"].startswith("parts.")}
    base = "supply" if name in ("flyback_diode_reversed", "electrolytic_reversed",
                                "mosfet_ds_swapped") else "node"
    assert rules(_planted(name)) - rules(_planted(base)) == {PLANTED[name][2]}


@needs_kicad
def test_the_spec_check_counts_what_it_looked_at():
    wiring = check_spec(_review("circuits").as_spec(_planted("node")), forecast=False)["wiring"]
    assert wiring == {"leds": 1, "load_diodes": 0, "bus_pins": 10, "bus_pins_compared": 10,
                      "not_assessed": []}


# --- check_pinmux with no net name to read -----------------------------------------------

@needs_kicad
def test_a_pinmux_check_that_judged_no_pin_is_not_clean(tmp_path):
    from silkrein.firmware.firmware.pinmux import check_pinmux
    from silkrein.server import design_review_table as table
    from silkrein.server.review_entry import _pinmux

    def both(neutral):
        sch = _review("mk_sch").make(_planted("uart_swapped" if neutral else "node",
                                              neutral=neutral),
                                     tmp_path / str(neutral), "p", symdir=str(STOCK))
        return check_pinmux(sch), _pinmux(table.Review(sch=sch, pcb=None))
    got, row = both(neutral=True)
    assert got["verdict"] == row["status"] == "not_assessed"
    assert (got["summary"]["ok"], got["summary"]["not_named"]) == (0, 7)
    assert got["reason"].startswith("0 of 7 signal pins checked") and row["reason"] == got["reason"]
    assert verdict.judge("check_pinmux", got)[2] == verdict.GAP
    got, row = both(neutral=False)
    assert (got["verdict"], row["status"]) == ("clean", "pass")
    assert (row["pins_checked"], row["not_named"]) == (4, 3)


# --- check_pinmux and the far parts (#1315) -----------------------------------------------

NRF_UART = Path(__file__).parent / "datasets/pin_map_2585/nrf52832_uart_i2c.kicad_sch"


@needs_kicad
def test_pinmux_gives_the_verdict_of_the_bus_lines_too(tmp_path):
    """Every pin of the MCU can carry what its net asks for, and the sensor is crossed."""
    from silkrein.server.tools.analysis import enhanced_erc_report
    from silkrein.server.tools.firmware import check_pinmux

    sch = _review("mk_sch").make(_planted("i2c_swapped_at_sensor"), tmp_path, "p",
                                 symdir=str(STOCK))
    got = check_pinmux(str(sch), ref="U1")
    assert (got["verdict"], got["violations"]) == ("violations", [])
    (found,) = got["bus_lines"]["violations"]
    assert found["kind"] == "i2c_lines_exchanged"
    assert got["bus_lines"] == enhanced_erc_report(str(sch))["bus_lines"]
    _word, why, code = verdict.judge("check_pinmux", got)
    assert code == verdict.FINDINGS and "bus lines violations: 1" in why


def test_a_bus_line_nobody_settles_is_no_clean_pinmux(monkeypatch):
    """``clean`` becomes ``incomplete``; the other verdicts stay."""
    from silkrein.analysis import analysis
    from silkrein.server import mcp_app
    from silkrein.server.tools.firmware import _with_bus_lines

    monkeypatch.setattr(mcp_app, "describe_project", lambda _p: _described({}, {}))
    lines = {"violations": [], "not_assessed": [{"bus": "i2c"}]}
    monkeypatch.setattr(analysis, "check_bus_lines", lambda *_a: lines)

    def said(before):
        return _with_bus_lines({"source": "none.kicad_sch", "mcus": [],
                                "verdict": before})["verdict"]
    assert [said(v) for v in ("clean", "not_assessed", "violations")] == [
        "incomplete", "not_assessed", "violations"]
    lines["not_assessed"] = []
    assert said("clean") == "clean"


@needs_kicad
def test_a_uart_pin_that_pinmux_settled_is_not_asked_again():
    """A pin of an nRF says nothing by itself; its direction was read from the bridge's pin."""
    from silkrein.server.tools.analysis import enhanced_erc_report
    from silkrein.server.tools.firmware import check_pinmux

    (left,) = enhanced_erc_report(str(NRF_UART))["bus_lines"]["not_assessed"]
    assert (left["ref"], left["net"]) == ("U2", "UART0_RX")
    assert check_pinmux(str(NRF_UART))["bus_lines"]["not_assessed"] == []


F103 = ("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6", {"rx": "U1.32", "tx": "U1.33"})
ESP32 = ("RF_Module:ESP32-WROOM-32", "ESP32-WROOM-32", {"rx": "U1.26", "tx": "U1.29"})


def _can_pinmux(tmp_path, mcu, part: str, rxd: str, txd: str,
                names: tuple[str, str] = ("CAN_RX", "CAN_TX")) -> dict:
    """``check_pinmux`` of an MCU and a CAN transceiver with pads ``rxd`` / ``txd`` on its
    RX / TX line."""
    from silkrein.server.tools.firmware import check_pinmux
    symbol, value, pads = mcu
    sch = _review("mk_sch").make({
        "parts": [{"ref": "U1", "symbol": symbol, "value": value},
                  {"ref": "U2", "symbol": f"Interface_CAN_LIN:{part}", "value": part}],
        "nets": {names[0]: [pads["rx"], f"U2.{rxd}"], names[1]: [pads["tx"], f"U2.{txd}"],
                 "CANH": ["U2.7"], "CANL": ["U2.6"]}}, tmp_path, "p", symdir=str(STOCK))
    return check_pinmux(str(sch), allow_datasheet_extraction=False)


@needs_kicad
@pytest.mark.parametrize("part", ["MCP2551-I-SN", "TJA1051T"])
@pytest.mark.parametrize("mcu", [F103, ESP32], ids=["stm32f103", "esp32"])
def test_a_can_transceiver_wired_well_is_a_clean_pinmux(tmp_path, mcu, part):
    good = _can_pinmux(tmp_path / "good", mcu, part, "4", "1")
    assert (good["verdict"], good["bus_lines"]["not_assessed"]) == ("clean", [])
    assert verdict.judge("check_pinmux", good)[2] == verdict.CLEAN
    crossed = _can_pinmux(tmp_path / "crossed", mcu, part, "1", "4")
    (row,) = crossed["bus_lines"]["not_assessed"]
    assert crossed["verdict"] == "incomplete" and (row["ref"], row["name"]) == ("U2", "RXD")
    # the STM32 has one CAN function on the pin, the ESP32 any on each: there the net tells
    assert ("can carry CAN's TX" if mcu is F103 else "the net's name says TX") in row["reason"]


@needs_kicad
@pytest.mark.parametrize("pads", [{"rx": "U1.18", "tx": "U1.19"}, {"rx": "U1.31", "tx": "U1.30"}],
                         ids=["no_serial_pin", "usart_pin"])
def test_a_can_transceiver_on_a_pin_without_can_is_named_whatever_the_net_says(tmp_path, pads):
    """PB0 has neither CAN nor a UART, PA10 a UART alone; a net called RXD settles neither."""
    got = _can_pinmux(tmp_path, (*F103[:2], pads), "MCP2551-I-SN", "4", "1", ("RXD", "TXD"))
    (row,) = got["bus_lines"]["not_assessed"]
    assert row["ref"] == "U2" and "has no RX of CAN" in row["reason"]


@needs_kicad
def test_the_open_collector_rxd_of_a_lin_part_sends(tmp_path):
    """TJA1021: its RXD on the MCU's TX pin is named, and wired well it is not."""
    from silkrein.server.tools.analysis import enhanced_erc_report
    rows = {}
    for name, rxd, txd in (("good", "1", "4"), ("crossed", "4", "1")):
        sch = _review("mk_sch").make({
            "parts": [{"ref": "U1", "symbol": F103[0], "value": F103[1]},
                      {"ref": "U2", "symbol": "Interface_CAN_LIN:TJA1021xT", "value": "TJA1021"}],
            "nets": {"LIN_RX": ["U1.31", f"U2.{rxd}"], "LIN_TX": ["U1.30", f"U2.{txd}"],
                     "LINB": ["U2.6"]}}, tmp_path / name, "p", symdir=str(STOCK))
        rows[name] = enhanced_erc_report(str(sch))["bus_lines"]["not_assessed"]
    assert rows["good"] == []
    assert [(r["ref"], r["name"]) for r in rows["crossed"]] == [("U2", "RXD")]
    assert "can carry a UART's TX and not its RX" in rows["crossed"][0]["reason"]


@pytest.mark.parametrize(("pin", "settled"), [
    ({"required": "USART1_TX", "candidates": ["USART1_TX"]}, ["USART1_TX"]),
    ({"required": "CAN", "candidates": ["TWAI_RX"]}, ["TWAI_RX"]),
    ({"required": "CAN", "candidates": ["CAN1_RX", "CAN1_TX"]}, []),    # either way round
    ({"required": "CAN", "candidates": ["TWAI_TX"], "net": "CAN_RX"}, []),
    ({"required": "GPIO"}, []),
    ({"required": "CAN_RX", "status": "violation"}, []),
])
def test_what_pinmux_settled_of_a_pin(pin, settled):
    from silkrein.server.tools.firmware import _settled
    assert _settled({"status": "ok", "net": "CAN", **pin}) == settled


@needs_kicad
def test_a_rated_current_of_a_spec_part_is_held():
    """``ratings.current_a`` and the symbol field it would be drawn with (#1286)."""
    spec = _review("circuits").as_spec(_planted("node"))
    leds = [p for p in spec["parts"] if "LED" in str(p.get("symbol"))]
    assert leds
    for record in ({"ratings": {"current_a": 1e-4}}, {"properties": {"Forward Current": "0.1mA"}}):
        rated = {**spec, "parts": [{**p, **record} if p in leds else p for p in spec["parts"]]}
        said = [f["message"] for f in check_spec(rated, forecast=False)["findings"]
                if f["rule"] == "parts.led_current"]
        assert len(said) == len(leds) and "its rated 0.1 mA" in said[0]


def test_the_report_tool_passes_the_limits_on(monkeypatch):
    from silkrein.server.tools import analysis
    nets = {**GOOD_LED, "+3V3": ["U1.1 VDDA power_in"]}
    parts = {r: PARTS[r] for r in ("U1", "R1", "D1")}
    monkeypatch.setattr(analysis, "describe_project", lambda _p: _described(parts, nets))
    for limits, kinds in (({}, []), ({"led_max_ma": 0.1}, ["led_current_high"]),
                          ({"led_min_ma": 20.0}, ["led_current_low"])):
        got = analysis.enhanced_erc_report("b.kicad_sch", **limits)["part_wiring"]
        assert [v["kind"] for v in got["violations"]] == kinds
