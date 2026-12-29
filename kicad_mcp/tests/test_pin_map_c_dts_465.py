"""#465 — export_pin_map's ``c_header`` and ``linux_dts`` formats, the
RP2040 / ESP32 Zephyr refusal, and the solar_charger derived count.

Two kinds of fixture:

* a hand-built netlist (``_board``: an RP2040 with an I2C bus carrying a
  BME280, an SHT31 and a connector, an SPI flash, a LED line, an auto-named
  net and an open pin) — runs everywhere, no kicad-cli;
* the committed SR-2585 fixtures (nRF52832, STM32F103) and a copy of
  ``solar_charger`` — need kicad-cli.

The third-party checks (a C compiler, ``dtc``) are run by the tool itself
and reported in its result. These tests assert the report is honest either
way: ``ran`` is True exactly when the checker is on PATH, and then it passed.
Where the checker is absent the test still runs and the result says
``ran: false`` — there is no skip to hide behind (#330).
"""
from __future__ import annotations

import copy
import re
import shutil
from pathlib import Path

import pytest
from silkrein.firmware.firmware import pin_map_c, pin_map_dts
from silkrein.firmware.firmware.i2c_known import i2c_address
from silkrein.firmware.firmware.pin_groups import gpio_coords, group_pins
from silkrein.firmware.firmware.rp2040_functions import builtin_table

from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import zephyr as Z

DATA = Path(__file__).parent / "datasets" / "pin_map_2585"
REPO = Path(__file__).resolve().parents[2]
NRF = DATA / "nrf52832_uart_i2c.kicad_sch"
STM = DATA / "stm32f103_usart_i2c.kicad_sch"
HAVE_CC = any(shutil.which(c) for c in ("cc", "gcc", "clang"))
HAVE_DTC = shutil.which("dtc") is not None

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)


# --------------------------------------------------------------------------
# the hand-built board
# --------------------------------------------------------------------------

def _part(ref, value, lib, pins, nets):
    return ref, {"value": value, "lib": lib, "part": value, "description": "",
                 "keywords": ""}, [{"num": n, "name": name, "type": t}
                                   for n, name, t in pins], nets


def _board() -> dict:
    """A netlist dict in :func:`pin_map.parse_netlist_xml`'s shape."""
    parts = [
        _part("U1", "RP2040", "MCU_RaspberryPi", [
            ("6", "GPIO4", "bidirectional"), ("7", "GPIO5", "bidirectional"),
            ("8", "GPIO6", "bidirectional"), ("27", "GPIO16", "bidirectional"),
            ("28", "GPIO17", "bidirectional"), ("29", "GPIO18", "bidirectional"),
            ("30", "GPIO19", "bidirectional"), ("37", "GPIO25", "bidirectional"),
            ("4", "GPIO2", "bidirectional"), ("5", "GPIO3", "bidirectional"),
            ("1", "IOVDD", "power_in"), ("57", "GND", "power_in")],
              {"6": "SENSOR_I2C_SDA", "7": "SENSOR_I2C_SCL", "8": "SHT_ADDR",
               "27": "FLASH_SPI_MISO", "28": "FLASH_SPI_CS", "29": "FLASH_SPI_SCK",
               "30": "FLASH_SPI_MOSI", "37": "/io/LED_STATUS", "4": "Net-(U1-GPIO2)",
               "5": "unconnected-(U1-GPIO3-Pad5)", "1": "+3V3", "57": "GND"}),
        _part("U2", "BME280", "Sensor", [
            ("1", "GND", "power_in"), ("2", "CSB", "input"), ("3", "SDI", "bidirectional"),
            ("4", "SCK", "input"), ("5", "SDO", "bidirectional"), ("8", "VDD", "power_in")],
              {"1": "GND", "2": "+3V3", "3": "SENSOR_I2C_SDA", "4": "SENSOR_I2C_SCL",
               "5": "GND", "8": "+3V3"}),
        _part("U3", "SHT31-DIS", "Sensor", [
            ("1", "SDA", "bidirectional"), ("2", "ADDR", "input"),
            ("4", "SCL", "input"), ("5", "VDD", "power_in"), ("8", "VSS", "power_in")],
              {"1": "SENSOR_I2C_SDA", "2": "SHT_ADDR", "4": "SENSOR_I2C_SCL",
               "5": "+3V3", "8": "GND"}),
        _part("J1", "Conn_01x04", "Connector", [
            ("1", "Pin_1", "passive"), ("2", "Pin_2", "passive"),
            ("3", "Pin_3", "passive"), ("4", "Pin_4", "passive")],
              {"1": "+3V3", "2": "GND", "3": "SENSOR_I2C_SDA", "4": "SENSOR_I2C_SCL"}),
        _part("R1", "4k7", "Device", [("1", "", "passive"), ("2", "", "passive")],
              {"1": "+3V3", "2": "SENSOR_I2C_SDA"}),
        _part("R2", "4k7", "Device", [("1", "", "passive"), ("2", "", "passive")],
              {"1": "+3V3", "2": "SENSOR_I2C_SCL"}),
        _part("U4", "W25Q16JV", "Memory_Flash", [
            ("1", "~{CS}", "input"), ("2", "DO", "output"), ("5", "DI", "input"),
            ("6", "CLK", "input"), ("4", "GND", "power_in"), ("8", "VCC", "power_in")],
              {"1": "FLASH_SPI_CS", "2": "FLASH_SPI_MISO", "5": "FLASH_SPI_MOSI",
               "6": "FLASH_SPI_SCK", "4": "GND", "8": "+3V3"}),
        _part("D1", "LED", "Device", [("1", "K", "passive"), ("2", "A", "passive")],
              {"1": "GND", "2": "/io/LED_STATUS"}),
    ]
    comps, libparts, nets = {}, {}, {}
    for ref, comp, pins, pin_nets in parts:
        comps[ref] = comp
        libparts[(comp["lib"], comp["part"])] = pins
        types = {p["num"]: p["type"] for p in pins}
        for num, net in pin_nets.items():
            nets.setdefault(net, []).append(
                {"ref": ref, "pin": num, "pinfunction": "", "pintype": types[num]})
    return {"components": comps, "libparts": libparts, "nets": nets}


def _groups(netlist):
    pm = PM.build_pin_map(netlist)
    (mcu,) = pm["mcus"]
    g = group_pins(mcu, pm, builtin_table(mcu), None)
    g.update(ref=mcu["ref"], value=mcu["value"], family=mcu["family"],
             lib_id=mcu["lib_id"])
    return pm, g


def _assert_check(check: dict, present: bool) -> None:
    assert check["ran"] is present, check
    if present:
        assert check["ok"], check
    else:
        assert check["reason"]


# --------------------------------------------------------------------------
# pin coordinates
# --------------------------------------------------------------------------

@pytest.mark.parametrize(("family", "name", "port", "pin", "number"), [
    ("stm32", "PA9", "A", 9, None),
    ("stm32", "PB12/SPI2_NSS", "B", 12, None),
    ("nrf", "P1.04", "1", 4, 36),
    ("rp2", "GPIO25", None, 25, 25),
    ("esp32", "IO21", None, 21, 21),
    ("avr", "PB5", "B", 5, None),
    ("sam", "PA09", "A", 9, None),
    ("msp430", "P1.0", "1", 0, None),
    ("pic", "RA4", "A", 4, None),
    ("rp2", "GPIO5", None, 5, 5),
    ("rp2", "GPIO26/ADC0", None, 26, 26),
    ("rp2", "GPIO26_ADC0", None, 26, 26),
    ("rp2", "GPIO29_ADC3", None, 29, 29),
    ("other", "GPIO28_ADC2", None, 28, 28),      # MCU_Module:RaspberryPi_Pico
    ("pic", "RA0", "A", 0, None),
    ("pic", "RB10/PGED2", "B", 10, None),
    ("pic", "RB15", "B", 15, None),
])
def test_gpio_coords_reads_each_family_spelling(family, name, port, pin, number):
    g = gpio_coords(family, name)
    assert (g["port"], g["pin"], g["number"]) == (port, pin, number)


@pytest.mark.parametrize(("family", "name"), [
    ("stm32", "NRST"), ("rp2", "RUN"), ("nrf", "DEC1"), ("esp32", "EN"),
    ("rp2", "ADC_VREF"), ("rp2", "GPIO26_1V8"), ("esp32", "GPIO26_ADC0"),
    ("pic", "RB155")])
def test_gpio_coords_is_none_for_a_pin_with_no_port(family, name):
    assert gpio_coords(family, name) is None


# --------------------------------------------------------------------------
# I2C addresses
# --------------------------------------------------------------------------

def test_i2c_address_fixed_strap_and_undecidable():
    pins = [{"num": "5", "name": "SDO"}]
    power = frozenset({"GND", "+3V3"})
    assert i2c_address("BME280", pins, {"5": "GND"}, power=power)["address"] == 0x76
    assert i2c_address("BME280", pins, {"5": "+3V3"}, power=power)["address"] == 0x77
    open_ = i2c_address("BME280", pins, {"5": "BME_SDO"}, power=power)
    assert open_["address"] is None and open_["candidates"] == [0x76, 0x77]
    assert i2c_address("BQ25622RYKR", [], {})["address"] == 0x6B
    tmp = [{"num": "4", "name": "ADD0"}]
    assert i2c_address("TMP102", tmp, {"4": "SCL_NET"}, sda="SDA_NET",
                       scl="SCL_NET")["address"] == 0x4B
    assert i2c_address("LM358", [], {}) is None          # not in the table


# --------------------------------------------------------------------------
# c_header on the hand-built board
# --------------------------------------------------------------------------

def test_c_header_groups_and_defines_every_named_pin():
    _, g = _groups(_board())
    text, (rep,) = pin_map_c.c_header("demo", [g])
    macros = dict(re.findall(r"^#define (\w+) +(.+)$", text, flags=re.MULTILINE))
    # one block per signal pin on a named net — 8 pins; flat numbering on RP2040
    named = {d["net"] for d in rep["defines"]}
    assert named == {"SENSOR_I2C_SDA", "SENSOR_I2C_SCL", "SHT_ADDR", "FLASH_SPI_MISO",
                     "FLASH_SPI_CS", "FLASH_SPI_SCK", "FLASH_SPI_MOSI", "/io/LED_STATUS"}
    assert macros["U1_SENSOR_I2C_SDA_PIN"] == "4"
    assert macros["U1_LED_STATUS_PIN"] == "25"
    assert macros["U1_LED_STATUS_PKG_PIN"] == "37"
    assert "U1_LED_STATUS_PORT" not in macros            # RP2040 has no ports
    # the I2C pins are settled by RP2040's built-in table, so they group as i2c0
    assert rep["groups"]["i2c0"] == 2
    assert {d["how"] for d in rep["defines"] if "I2C" in d["net"]} == {"derived"}
    assert "U1_SHT_ADDR_PIN" in macros and rep["groups"]["gpio"] >= 2
    # the auto-named and the open pin are listed, never defined
    assert [u["name"] for u in rep["unnamed"]] == ["GPIO2"]
    assert rep["unconnected"] == ["GPIO3"]
    assert not any("GPIO2" in m or "GPIO3" in m for m in macros)
    assert "PC13" not in text and "Net-(U1-GPIO2)" in text


def test_c_header_compiles_or_says_it_did_not():
    _, g = _groups(_board())
    text, _ = pin_map_c.c_header("demo", [g])
    check = pin_map_c.compile_check(text, "demo.pin_map.h")
    _assert_check(check, HAVE_CC)
    if HAVE_CC:
        assert check["macros"] == len(re.findall(r"^#define \w+ ", text, flags=re.MULTILINE))


def test_compile_check_reports_a_missing_compiler(monkeypatch):
    monkeypatch.setattr(pin_map_c.shutil, "which", lambda _name: None)
    check = pin_map_c.compile_check("#define X 1\n")
    assert check == {"ran": False, "reason": "no C compiler (cc, gcc, clang) on PATH"}


@pytest.mark.skipif(not HAVE_CC, reason="the broken-header case needs a compiler")
def test_compile_check_fails_a_broken_header():
    assert pin_map_c.compile_check("#define X (1\n")["ok"] is False


def test_c_identifiers_are_valid_and_two_pins_on_one_net_stay_distinct():
    assert pin_map_c.c_ident("+3V3 en") == "3V3_EN"
    nl = _board()
    nl["nets"]["SHT_ADDR"].append({"ref": "U1", "pin": "37", "pinfunction": "",
                                   "pintype": "bidirectional"})
    del nl["nets"]["/io/LED_STATUS"][0]
    _, g = _groups(nl)
    text, (rep,) = pin_map_c.c_header("2demo", [g])
    macros = [d["macro"] for d in rep["defines"] if d["net"] == "SHT_ADDR"]
    assert macros == ["U1_SHT_ADDR", "U1_SHT_ADDR_GPIO25"]
    assert "#ifndef PIN_MAP_2DEMO_PIN_MAP_H" in text      # guard cannot start with a digit


# --------------------------------------------------------------------------
# linux_dts on the hand-built board
# --------------------------------------------------------------------------

def test_linux_dts_buses_devices_and_guesses():
    nl = _board()
    pm, g = _groups(nl)
    text, rep = pin_map_dts.linux_dts("demo", g, nl, set(pm["mcu_refs"]))
    i2c = next(b for b in rep["buses"] if b["kind"] == "i2c")
    assert i2c["label"] == "i2c0"                       # RP2040 table: GPIO4/5 = I2C0
    # BME280 with SDO on GND -> 0x76, the address read off the strap's net
    (bme,) = i2c["devices"]
    assert (bme["ref"], bme["address"], bme["node"]) == ("U2", 0x76, "bme280@76")
    assert "SDO on GND" in bme["basis"]
    assert 'compatible = "bosch,bme280"; /* GUESSED' in text
    # SHT31 strap on a GPIO: no node, both candidates named; J1 is a connector
    why = {n["ref"]: n["why"] for n in i2c["not_written"]}
    assert "0x44, 0x45" in why["U3"] and why["J1"] == "connector"
    assert "sht31" not in text.split("/*")[0] and "@44" not in text
    # SPI: the chip select is a cs-gpios cell and the flash a child at reg 0
    spi = next(b for b in rep["buses"] if b["kind"] == "spi")
    assert "cs-gpios = <&gpio0 17 1>;" in text
    assert spi["devices"][0]["ref"] == "U4" and "w25q16jv@0 {" in text
    # every line that carries a guess says so, and each is listed
    for line in text.splitlines():
        if re.search(r"compatible|cs-gpios|spi-max-frequency|^&", line):
            assert "GUESSED" in line, line
    assert text.count("GUESSED:") == len(rep["guessed"])
    # gpio-line-names: one bank, 30 lines, the leaf names at their GPIO numbers
    (bank,) = rep["gpio_banks"]
    assert bank["label"] == "gpio0" and bank["lines"][25] == "LED_STATUS"
    names = re.search(r"gpio-line-names = (.*);", text).group(1).split(", ")
    assert len(names) == 30 and names[4] == '"SENSOR_I2C_SDA"' and names[2] == '""'


def test_linux_dts_compiles_or_says_it_did_not():
    nl = _board()
    pm, g = _groups(nl)
    text, _ = pin_map_dts.linux_dts("demo", g, nl, set(pm["mcu_refs"]))
    check = pin_map_dts.dtc_check(text)
    _assert_check(check, HAVE_DTC)
    if HAVE_DTC:
        assert check["stderr"] == "", check            # not even a warning


def test_dtc_check_reports_a_missing_dtc(monkeypatch):
    monkeypatch.setattr(pin_map_dts.shutil, "which", lambda _name: None)
    assert pin_map_dts.dtc_check("/dts-v1/;\n/ {};\n") == {
        "ran": False, "reason": "dtc (device-tree-compiler) not on PATH"}


@pytest.mark.skipif(not HAVE_DTC, reason="the broken-overlay case needs dtc")
def test_dtc_check_fails_a_broken_overlay():
    assert pin_map_dts.dtc_check("/dts-v1/;\n/plugin/;\n&x { a = <1>\n")["ok"] is False


# --------------------------------------------------------------------------
# Zephyr: a chip outside the covered ones is refused with what is missing
# --------------------------------------------------------------------------

@pytest.mark.parametrize(("family", "value"), [("rp2", "RP2350A"), ("esp32", "ESP32-C6")])
def test_zephyr_refusal_names_what_is_missing(family, value):
    pm = {"mcus": [{"ref": "U1", "value": value, "family": family, "pins": []}]}
    with pytest.raises(PM.PinMapError) as e:
        PM._zephyr(Path("demo.kicad_sch"), pm, {}, None)
    msg = str(e.value)
    assert f"U1 ({value}, family {family})" in msg and "U1: missing" in msg
    assert "c_header" in msg


# --------------------------------------------------------------------------
# the committed fixtures and solar_charger (kicad-cli)
# --------------------------------------------------------------------------

def _copy_solar(tmp_path) -> Path:
    proj = tmp_path / "solar_charger"
    shutil.copytree(REPO / "solar_charger", proj,
                    ignore=shutil.ignore_patterns("*.zip", "Gerber*", "*.pdf",
                                                  "Components", "*.kicad_pcb"))
    return proj / "solar_charger.kicad_pro"


@needs_cli
@pytest.mark.parametrize("sch", [NRF, STM], ids=["nrf52832", "stm32f103"])
def test_fixture_header_matches_the_pin_table(sch, tmp_path):
    res = PM.export_pin_map(sch, format="c_header", out_dir=tmp_path)
    _assert_check(res["compile_check"], HAVE_CC)
    assert res["written"] == [str(tmp_path / f"{sch.stem}.pin_map.h")]
    macros = dict(re.findall(r"^#define (\w+) +(.+)$", res["header"], flags=re.MULTILINE))
    (mcu,) = PM.export_pin_map(sch)["mcus"]
    for row in mcu["pins"]:
        g = Z.gpio_of(mcu["family"], row["name"])
        if (row["kind"] != "signal" or g is None or row["status"] != "connected"
                or row["net"].startswith(("Net-(", "unconnected-("))):
            continue
        name = "U1_" + pin_map_c.c_ident(row["net"].rsplit("/", 1)[-1])
        assert macros[f"{name}_PIN"] == str(g[1]), row
        assert macros[f"{name}_PKG_PIN"] == row["pin"], row


@needs_cli
@pytest.mark.parametrize("sch", [NRF, STM], ids=["nrf52832", "stm32f103"])
def test_fixture_overlay_compiles(sch, tmp_path):
    res = PM.export_pin_map(sch, format="linux_dts", out_dir=tmp_path)
    (mcu,) = res["mcus"]
    _assert_check(mcu["dtc_check"], HAVE_DTC)
    assert (tmp_path / f"{sch.stem}.pin_map.dtso").read_text() == mcu["dts"]
    labels = {b["label"] for b in mcu["buses"]}
    assert ("i2c0" if sch == NRF else "i2c1") in labels


@needs_cli
def test_solar_charger_header_and_overlay(tmp_path):
    pro = _copy_solar(tmp_path)
    hdr = PM.export_pin_map(pro, format="c_header")
    _assert_check(hdr["compile_check"], HAVE_CC)
    (rep,) = hdr["mcus"]
    # 34 GPIO pins: 32 on named nets get a define, PC13/PB2 sit on Net-(…)
    assert [u["name"] for u in rep["unnamed"]] == ["PC13", "PB2"]
    gpio_defines = [d for d in rep["defines"] if not d["name"].startswith("NRST")]
    assert len(gpio_defines) == 32
    # the three pins the Zephyr skeleton derives are the derived ones here
    assert sorted(d["name"] for d in rep["defines"] if d["how"] == "derived") == [
        "PA10", "PA9", "PB13"]
    # DISPLAY_SPI_CS / _DATA join spi2 by their net stem
    assert rep["groups"]["spi2"] == 3
    dts = PM.export_pin_map(pro, format="linux_dts")
    (mcu,) = dts["mcus"]
    _assert_check(mcu["dtc_check"], HAVE_DTC)
    i2c = next(b for b in mcu["buses"] if b["label"] == "i2c1")
    assert [(d["ref"], d["address"]) for d in i2c["devices"]] == [("U3", 0x6B)]
    assert {"ref": "J5", "why": "connector"} in i2c["not_written"]
    assert "cs-gpios = <&gpiob 12 1>;" in mcu["dts"]


@needs_cli
def test_solar_charger_derived_count_and_what_the_rest_need(tmp_path):
    """#465 acceptance 2: re-measure the 3-of-34 and say what the others need.

    Two schematic edits, made here on a copy of the netlist, move it to 8:
    naming the SPI data net ``…_MOSI`` (+1) and naming header J8's pins 5-8
    after the far end's direction (+4: both UARTs). The 26 left are not
    peripheral pins: 23 plain GPIO nets, 1 chip select (a GPIO in Zephyr,
    ``cs-gpios`` in the overlay) and 2 pins on auto-named nets.
    """
    from silkrein.firmware.firmware.pinmux import _source_for
    from silkrein.firmware.firmware.zephyr_derive import derive
    pro = _copy_solar(tmp_path)
    sch = pro.with_suffix(".kicad_sch")
    base = PM.load_netlist(sch)

    def count(nl):
        pm = PM.build_pin_map(nl, ref="U1")
        (mcu,) = pm["mcus"]
        table, _ = _source_for(mcu, sch, {}, {}, None, None)
        d = derive(mcu, pm, table, None)
        g = group_pins(mcu, pm, table, None)
        hows = {}
        for rows in g["groups"].values():
            for r in rows:
                if r["gpio"] is not None:
                    hows[r["how"]] = hows.get(r["how"], 0) + 1
        return len(d["derived"]), len(d["derived"]) + len(d["todo"]), hows, g

    derived, total, hows, g = count(base)
    assert (derived, total) == (3, 34)
    assert hows == {"derived": 3, "named": 6, "gpio": 23} and len(g["unnamed"]) == 2
    nl = copy.deepcopy(base)
    nl["nets"]["DISPLAY_SPI_MOSI"] = nl["nets"].pop("DISPLAY_SPI_DATA")
    assert count(nl)[:2] == (4, 34)
    j8 = nl["components"]["J8"]
    pins = copy.deepcopy(nl["libparts"][(j8["lib"], j8["part"])])
    for p in pins:
        p["name"] = {"5": "RXD", "6": "TXD", "7": "RXD", "8": "TXD"}.get(p["num"], p["name"])
    nl["libparts"][("t", "J8_named")] = pins
    j8["lib"], j8["part"] = "t", "J8_named"
    derived, total, hows, _ = count(nl)
    assert (derived, total) == (8, 34)
    assert hows == {"derived": 8, "named": 1, "gpio": 23}   # named: DISPLAY_SPI_CS
