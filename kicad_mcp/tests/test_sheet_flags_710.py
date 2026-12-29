"""#710 — flags, LEDs, keys and bus devices read off the sheet, one derivation for
the Zephyr skeleton and the Linux overlay.

Hand-built netlists, so no kicad-cli except for ``solar_charger``. Every overlay
is compiled with ``dtc`` where it is installed. The Zephyr .dts is compiled with
``dtc`` too, with a stub in place of the SoC's files: that checks the syntax and
the references, not Zephyr's bindings. Nothing here ran on hardware.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.firmware.firmware import pin_map as PM
from silkrein.firmware.firmware import pin_map_dts
from silkrein.firmware.firmware import sheet_facts as SF
from silkrein.firmware.firmware.bus_devices import i2c_devices
from silkrein.firmware.firmware.pin_groups import group_pins
from silkrein.firmware.firmware.zephyr import zephyr_skeleton
from silkrein.firmware.firmware.zephyr_dts_read import read_tree
from silkrein.firmware.firmware.zephyr_flat import table_for
from silkrein.parts.firmware import pin_functions as PF

from ._flat_boards_465 import io, netlist, part

REPO = Path(__file__).resolve().parents[2]
needs_dtc = pytest.mark.skipif(shutil.which("dtc") is None, reason="needs dtc")
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)


def _two(ref: str, value: str, a: str | None, b: str | None, names=("", ""), lib="Device"):
    return part(ref, value, lib, {"1": (names[0], "passive", a), "2": (names[1], "passive", b)})


def _r(ref: str, a: str, b: str, value: str = "10k"):
    return _two(ref, value, a, b)


RAILS = part("U9", "AMS1117-3.3", "Regulator_Linear", {
    "1": ("GND", "power_in", "GND"), "2": ("VO", "power_out", "+3V3")})


def _line(net: str, *parts) -> dict:
    nl = netlist([part("U1", "STM32F103C8Tx", "MCU_ST", {"1": io("PA0", net)}), RAILS, *parts])
    return SF.gpio_line(SF.Sheet(nl), "U1", net)


# --------------------------------------------------------------------------
# active level
# --------------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "FAULT_N", "fault_n", "IMU_INT#", "~{RESET}", "RESETn", "SENSOR_CSn", "nRESET", "IMU_nRST",
    "NRST", "LCD_NCS", "RSTN", "NSS"])
def test_a_marked_name_is_active_low(name):
    assert SF.low_mark(name)


@pytest.mark.parametrize("name", [
    "INT", "LED_EN", "CHG_EN", "BUTTON", "Button", "main_en", "CAN", "nRF_RST", "RST_nRF",
    "MAIN", "OPEN", "N", "~{Q}", "", "EN", "DISPLAY_CS"])
def test_an_unmarked_name_says_nothing(name):
    assert SF.low_mark(name) is None


def test_a_differential_leg_is_not_a_mark():
    assert SF.low_mark("USB_D_N", {"USB_D_P"}) is None and SF.low_mark("TXn", {"TXP"}) is None
    line = _line("CLK_N", part("U1x", "X", "x", {"1": io("Z", "CLK_P")}))
    assert line["level"] is None


def test_the_level_names_the_net_and_the_pin_it_was_read_from():
    dev = part("U2", "TPS25810", "Power", {"1": ("FAULT_N", "open_collector", "USB_FAULT_N")})
    line = _line("USB_FAULT_N", dev, _r("R1", "USB_FAULT_N", "+3V3"))
    assert SF.settled(line) and line["level"] == "low" and line["bias"] == "pull-up"
    said = " ".join(line["evidence"])
    assert "net name USB_FAULT_N ends in _N" in said and "U2.1 is named FAULT_N" in said
    assert "R1 (10k) to +3V3" in said


def test_a_device_pin_is_read_through_one_series_resistor():
    line = _line("CARD", _r("R1", "CARD", "far", "22"),
                 part("U2", "X", "x", {"1": ("~{IRQ}", "output", "far")}))
    assert line["level"] == "low" and "(through R1)" in line["evidence"][0]


@pytest.mark.parametrize(("net", "pin"), [("SENSOR", "INT"), ("SENSOR_EN", "EN"),
                                          ("CLOCK", "~{INT}/SQW")])
def test_a_line_nothing_marks_is_a_todo_naming_both_levels(net, pin):
    line = _line(net, part("U2", "X", "x", {"1": (pin, "input", net)}))
    assert line["level"] is None and not SF.settled(line)
    assert "GPIO_ACTIVE_LOW or GPIO_ACTIVE_HIGH" in line["todo"][0]


def test_a_mark_against_a_plain_enable_pin_is_a_todo_naming_both():
    line = _line("BUCK_EN_N", part("U2", "X", "x", {"1": ("EN", "input", "BUCK_EN_N")}))
    assert line["level"] is None
    assert "net name BUCK_EN_N ends in _N" in line["todo"][0] and "U2.1 is named EN" in \
        line["todo"][0]


def test_a_connector_label_alone_does_not_decide_the_level():
    far = part("J1", "Conn", "Connector_Generic", {"1": ("~{RESET}", "passive", "LCD_RESET")})
    line = _line("LCD_RESET", far)
    assert line["level"] is None and "J1.1 is named ~{RESET}" in line["todo"][0]
    far = part("J1", "Conn", "Connector_Generic", {"1": ("Pin_1", "passive", "LCD_RST_N")})
    assert _line("LCD_RST_N", far)["level"] == "low"


# --------------------------------------------------------------------------
# bias
# --------------------------------------------------------------------------

def test_bias_needs_a_rail_with_a_power_pin():
    line = _line("INT_N", _r("R1", "INT_N", "VDD_EN"))
    assert line["bias"] is None and "R1 goes to VDD_EN" in " ".join(line["todo"])
    assert _line("INT_N", _r("R1", "INT_N", "GND"))["bias"] == "pull-down"
    assert _line("INT_N", _r("R1", "INT_N", "OTHER"))["bias"] is None


def test_a_divider_is_a_todo_and_an_unfitted_resistor_is_not_read():
    both = [_r("R1", "INT_N", "+3V3"), _r("R2", "INT_N", "GND")]
    line = _line("INT_N", *both)
    assert line["bias"] is None and "R1" in line["todo"][0] and "R2" in line["todo"][0]
    nl = netlist([part("U1", "STM32F103C8Tx", "MCU_ST", {"1": io("PA0", "INT_N")}), RAILS, *both])
    nl["components"]["R2"]["dnp"] = True
    assert SF.gpio_line(SF.Sheet(nl), "U1", "INT_N")["bias"] == "pull-up"


def test_an_open_collector_line_with_no_pull_resistor_is_a_todo():
    line = _line("PG_N", part("U2", "X", "x", {"1": ("PG_N", "open_collector", "PG_N")}))
    assert line["level"] == "low" and not SF.settled(line)
    assert "GPIO_PULL_UP" in line["todo"][0]


# --------------------------------------------------------------------------
# LEDs and switches
# --------------------------------------------------------------------------

def _led_parts(net: str, sink: bool, resistor_first: bool) -> list:
    rail, near = ("+3V3", "K") if sink else ("GND", "A")
    far = "A" if near == "K" else "K"
    if resistor_first:
        return [_r("R1", net, "mid", "470"), _two("D1", "LED", "mid", rail, (near, far))]
    return [_two("D1", "LED", net, "mid", (near, far)), _r("R1", "mid", rail, "470")]


@pytest.mark.parametrize("sink", [True, False])
@pytest.mark.parametrize("resistor_first", [True, False])
def test_an_led_and_its_resistor(sink, resistor_first):
    line = _line("STATUS", *_led_parts("STATUS", sink, resistor_first))
    assert SF.settled(line) and line["use"] == {"kind": "led", "ref": "D1"}
    assert line["level"] == ("low" if sink else "high") and "R1" in line["evidence"][0]


def test_an_led_that_settles_nothing():
    bare = _line("STATUS", _two("D1", "LED", "GND", "STATUS", ("K", "A")))
    assert "no series resistor" in " ".join(bare["todo"]) and not SF.settled(bare)
    against = _line("LED_N", *_led_parts("LED_N", False, True))
    assert against["level"] is None and "GPIO_ACTIVE_HIGH by another" in against["todo"][0]
    backwards = _line("STATUS", _r("R1", "STATUS", "m"), _two("D1", "LED", "+3V3", "m", ("K", "A")))
    assert not SF.settled(backwards) and "D1" in " ".join(backwards["todo"])
    two = _line("S", *_led_parts("S", True, True), _r("R2", "S", "n"),
                _two("D2", "LED", "GND", "n", ("K", "A")))
    assert not SF.settled(two) and "D1, D2" in " ".join(two["todo"])


def test_an_led_on_a_device_status_line_is_not_the_mcus():
    line = _line("CHG_PG", *_led_parts("CHG_PG", True, True),
                 part("U2", "X", "x", {"1": ("PG", "output", "CHG_PG")}))
    assert line["use"] is None and line["level"] is None


def _sw(ref: str, a: str, b: str):
    return _two(ref, "SW_Push", a, b, ("1", "2"), "Switch")


def test_a_switch_with_its_pull_resistor():
    line = _line("BTN", _sw("SW1", "BTN", "GND"), _r("R1", "BTN", "+3V3"),
                 _two("C1", "100n", "BTN", "GND"))
    assert SF.settled(line) and (line["level"], line["use"]["kind"]) == ("low", "key")
    line = _line("BTN", _sw("SW1", "BTN", "+3V3"), _r("R1", "BTN", "GND"))
    assert SF.settled(line) and line["level"] == "high"


def test_a_switch_without_the_right_pull_is_a_todo():
    floating = _line("BTN", _sw("SW1", "BTN", "GND"))
    assert not SF.settled(floating)
    assert "(GPIO_PULL_UP | GPIO_ACTIVE_LOW)" in floating["todo"][0]
    dead = _line("BTN", _sw("SW1", "BTN", "GND"), _r("R1", "BTN", "GND"))
    assert not SF.settled(dead) and "the level SW1 closes to" in dead["todo"][0]


# --------------------------------------------------------------------------
# both writers on one board, per family
# --------------------------------------------------------------------------

#: family -> (value, lib, pin names: sda, scl, sck, mosi, miso, cs, led, key, int, rst, plain)
CHIPS = {
    "rp2": ("RP2040", "MCU_RaspberryPi", ["GPIO4", "GPIO5", "GPIO18", "GPIO19", "GPIO16",
                                          "GPIO17", "GPIO25", "GPIO6", "GPIO7", "GPIO8", "GPIO9"]),
    "esp32": ("ESP32-C3-MINI-1-N4", "RF_Module", ["IO4", "IO5", "IO6", "IO7", "IO10", "IO3",
                                                  "IO0", "IO1", "IO20", "IO21", "IO2"]),
    "nrf": ("nRF52832-QFAA", "MCU_Nordic", ["P0.26", "P0.27", "P0.11", "P0.12", "P0.13", "P0.14",
                                            "P0.17", "P0.18", "P0.19", "P0.20", "P0.22"]),
    "stm32": ("STM32F401CCUx", "MCU_ST", ["PB7", "PB6", "PB13", "PB15", "PB14", "PB12",
                                          "PA0", "PA1", "PA2", "PA3", "PA4"]),
}
NETS = ["I2C0_SDA", "I2C0_SCL", "SPI1_SCK", "SPI1_MOSI", "SPI1_MISO", "SPI1_CS", "STATUS", "BTN",
        "IMU_INT_N", "IMU_RST_N", "FAN_N"]


def _board(family: str) -> dict:
    value, lib, names = CHIPS[family]
    nets = [n.replace("I2C0", "I2C1").replace("SPI1", "SPI2") if family == "stm32" else
            n.replace("SPI1", "SPI2" if family == "esp32" else "SPI0") if family != "nrf" else n
            for n in NETS]
    sda, scl, sck, mosi, miso, cs, *_ = nets
    return netlist([
        part("U1", value, lib, {str(i + 1): io(n, net)
                                for i, (n, net) in enumerate(zip(names, nets, strict=True))}),
        RAILS, *_led_parts("STATUS", True, True),
        _sw("SW1", "BTN", "GND"), _r("R2", "BTN", "+3V3"),
        _r("R3", "IMU_INT_N", "+3V3"),
        part("U2", "MPU-6050", "Sensor_Motion", {
            "24": io("SDA", sda), "23": ("SCL", "input", scl), "9": ("AD0", "input", "+3V3"),
            "12": ("INT", "output", "IMU_INT_N"), "13": ("RESET", "input", "IMU_RST_N"),
            "18": ("GND", "power_in", "GND")}),
        part("U3", "LM75", "Sensor_Temperature", {"1": io("SDA", sda), "2": ("SCL", "input", scl)}),
        part("J1", "Conn_01x02", "Connector_Generic", {
            "1": ("Pin_1", "passive", sda), "2": ("Pin_2", "passive", scl)}),
        part("U4", "W25Q16JV", "Memory_Flash", {
            "1": ("~{CS}", "input", cs), "2": ("DO", "output", miso),
            "5": ("DI", "input", mosi), "6": ("CLK", "input", sck)}),
        part("Q1", "FAN", "Transistor", {"1": ("G", "input", "FAN_N")})])


def _both(nl: dict) -> tuple[dict, str, dict]:
    pm = PM.build_pin_map(nl, ref="U1")
    (mcu,) = pm["mcus"]
    table = PF.nordic_table(mcu) if mcu["family"] == "nrf" else table_for(mcu)
    g = group_pins(mcu, pm, table, None)
    g.update(ref="U1", value=mcu["value"], family=mcu["family"], lib_id=mcu["lib_id"])
    text, rep = pin_map_dts.linux_dts("demo", g, nl, set(pm["mcu_refs"]))
    return zephyr_skeleton(mcu, pm, "brd", table=table), text, rep


def _bare(text: str) -> str:
    return re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)


def _zephyr_dtc(sk: dict, tmp_path: Path) -> subprocess.CompletedProcess:
    """The skeleton's own .dts and pinctrl through dtc: SoC includes dropped, their
    labels stubbed, macros a number."""
    files = {Path(k).name: v for k, v in sk["files"].items()}
    text = re.sub(r'#include "([^"]+)"', lambda m: files[m.group(1)], _bare(sk["dts"]))
    text = re.sub(r"^#include <.*$", "", _bare(text), flags=re.MULTILINE).replace("/dts-v1/;", "")
    flags = {"GPIO_ACTIVE_LOW": "1", "GPIO_ACTIVE_HIGH": "0"}
    text = re.sub(r"\b[A-Z][A-Z0-9_]{3,}\b(?:\([^)]*\))?",
                  lambda m: flags.get(m.group(0), "7"), text)
    mine = set(re.findall(r"^\s*(\w+):", text, re.MULTILINE))
    labels = sorted(set(re.findall(r"&(\w+)", text)) - mine)
    stub = "\n".join(
        f"\t{x}: {x} {{ " + ("gpio-controller; #gpio-cells = <2>; " if x.startswith("gpio") else "")
        + "};" for x in labels)
    src = tmp_path / "z.dts"
    src.write_text(f"/dts-v1/;\n/ {{\n{stub}\n}};\n{text}")
    return subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(tmp_path / "z.dtb"),
                           str(src)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          check=False)


@pytest.mark.parametrize("family", CHIPS)
def test_both_writers_say_the_same_about_every_device_and_line(family):
    sk, text, rep = _both(_board(family))
    dts, overlay = _bare(sk["dts"]), _bare(text)
    # the I2C devices: one at its strapped address, one unknown, one connector
    for out in (dts, overlay):
        assert re.search(r"mpu-6050@69 \{[^}]*reg = <0x69>;", out), out
        assert "lm75" not in out
    assert "TODO: no node for U3 (LM75)" in re.sub(r"\s*\n\s*\* ", " ", sk["dts"])
    # every plain line: the same level and settled-ness on both sides
    linux = {x["pin"]: x for x in rep["gpio_lines"]}
    zephyr = {g["pin"]: g for g in sk["gpio"] if not g["use"].startswith("chip select")}
    assert {p for p, x in linux.items() if x["settled"]} == set(zephyr)
    for pin, g in zephyr.items():
        assert g["flags"] == SF.FLAGS[linux[pin]["level"]]
        assert g["evidence"] == linux[pin]["evidence"] != []
    assert {g["net"] for g in zephyr.values()} == {"STATUS", "BTN", "IMU_INT_N", "IMU_RST_N",
                                                   "FAN_N"}
    # the flash's chip select is marked ~{CS}
    assert re.search(r"cs-gpios = <&gpio\w \d+ GPIO_ACTIVE_LOW>;", dts)
    assert re.search(r"cs-gpios = <&gpio\w \d+ 1>;", overlay)
    assert "usual level" not in next(ln for ln in text.splitlines() if "cs-gpios =" in ln)
    assert "w25q16jv@0 {" in dts and "w25q16jv@0 {" in overlay
    # the IMU's lines are named by its own pins; Zephyr leaves the property name open
    assert "reset-gpios = <" in overlay and "interrupts-extended = <" in overlay
    assert "reset-gpios" not in dts and "reset line, reset-gpios" in re.sub(
        r"\s*\n\s*\* ", " ", sk["dts"])
    for out in (dts, overlay):
        assert 'compatible = "gpio-leds";' in out and 'compatible = "gpio-keys";' in out
    assert "led0 = &led_d1;" in dts and "sw0 = &key_sw1;" in dts
    assert "fan-n-gpios = <" in dts


@needs_dtc
@pytest.mark.parametrize("family", CHIPS)
def test_both_outputs_compile(family, tmp_path):
    sk, text, _ = _both(_board(family))
    check = pin_map_dts.dtc_check(text)
    assert check["ok"] and check["stderr"] == "", check
    done = _zephyr_dtc(sk, tmp_path)
    assert done.returncode == 0, done.stderr


def test_the_reader_that_checks_bindings_sees_the_new_nodes():
    sk, _, _ = _both(_board("nrf"))
    files = {Path(k).name: v for k, v in sk["files"].items()}
    labels = read_tree("brd.dts", [], files)["labels"]
    assert labels["led_d1"].props["gpios"] and labels["i2c0"].children["mpu-6050@69"].props["reg"]
    assert labels["gpio0"].status == "okay"            # an nRF's ports start disabled


def test_two_parts_at_one_address_are_not_written():
    pins = {"1": io("SDA", "S"), "2": ("SCL", "input", "C")}
    nl = netlist([part("U1", "X", "MCU_X", {"1": io("PA0", "S"), "2": io("PA1", "C")}),
                  part("U2", "DS3231", "Timer", pins), part("U3", "MPU6050", "Sensor", {
                      **pins, "9": ("AD0", "input", "GND"), "8": ("GND", "power_in", "GND")})])
    got = i2c_devices(SF.Sheet(nl), "U1", [{"net": "S", "signal": "sda"},
                                           {"net": "C", "signal": "scl"}], [], {"U1"})
    assert [d["node"] for d in got] == [None, None]
    assert "U2 and U3 both answer at 0x68" in got[0]["why"]


def test_one_open_chip_select_leaves_cs_gpios_a_todo():
    nl = _board("rp2")
    nl["libparts"][("MCU_RaspberryPi", "RP2040")].append(
        {"num": "40", "name": "GPIO21", "type": "bidirectional"})
    nl["nets"]["SPI0_SSEL"] = [
        {"ref": "U1", "pin": "40", "pinfunction": "", "pintype": "bidirectional"},
        {"ref": "J1", "pin": "1", "pinfunction": "", "pintype": "passive"}]
    sk, text, _ = _both(nl)
    # the index of a chip select is its place in the list: all of them or none
    assert "cs-gpios" not in _bare(sk["dts"]) and "w25q16jv@" not in _bare(sk["dts"])
    assert sk["dts"].count("TODO: cs-gpios = <&gpio0") == 2
    assert {t["name"] for t in sk["todo"]} == {"GPIO17", "GPIO21"}
    assert "cs-gpios = <&gpio0 17 1>, <&gpio0 21 1>;" in text and "usual level" in text


# --------------------------------------------------------------------------
# solar_charger
# --------------------------------------------------------------------------

@needs_cli
def test_solar_charger_before_and_after(tmp_path):
    """3 derived / 31 TODO before; 10 of the 34 pins are now read off the sheet."""
    proj = tmp_path / "solar_charger"
    shutil.copytree(REPO / "solar_charger", proj, ignore=shutil.ignore_patterns(
        "*.zip", "Gerber*", "*.pdf", "Components", "*.kicad_pcb"))
    (sk,) = PM.export_pin_map(proj / "solar_charger.kicad_pro", format="zephyr")["mcus"]
    assert {g["name"]: g["use"] for g in sk["gpio"]} == {
        "PB2": "led D7", "PC13": "key SW2", "PA2": "GPIO line", "PA6": "GPIO line",
        "PA11": "GPIO line", "PA12": "GPIO line", "PA15": "GPIO line"}
    assert {g["flags"] for g in sk["gpio"]} == {"GPIO_ACTIVE_LOW"}
    assert all(g["evidence"] for g in sk["gpio"])
    assert "bq25622rykr@6b {\n\t\treg = <0x6b>;" in sk["dts"]
    # the charger's pins are drawn unmarked, so their level is still open
    todo = {t["name"]: t for t in sk["todo"]}
    assert todo["PA3"]["line"]["bias"] == "pull-up" and todo["PA3"]["line"]["level"] is None
    if shutil.which("dtc"):
        done = _zephyr_dtc(sk, tmp_path)
        assert done.returncode == 0, done.stderr
