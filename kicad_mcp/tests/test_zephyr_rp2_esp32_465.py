"""#465 — the Zephyr board skeleton for RP2040, ESP32, ESP32-S3 and ESP32-C3.

What each group of tests is for:

* **the macro names exist** — every pinctrl macro the writer can spell is
  compared, pin by pin and in both directions, with a committed compact list
  of Zephyr's own headers (``datasets/zephyr_pinctrl_465/macros.json``, which
  names the source commit);
* **a pin is derived only when it is settled** — and then ``check_pinmux`` says
  ``ok`` about the same pin and the same function;
* **what is not covered is refused** with what is missing;
* **every line that is written** — ``test_zephyr_flat_content_465.py``;
* **the output compiles** — opt-in, against a real Zephyr checkout: the C
  preprocessor and ``dtc`` on every board, then ``west build`` with the I2C,
  SPI, ADC, PWM and CAN drivers on.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.core.kicad_install import fixed_stock_symbol_roots
from silkrein.firmware.firmware import esp32_matrix as EM
from silkrein.firmware.firmware import zephyr_flat as ZF
from silkrein.firmware.firmware.pin_groups import group_pins
from silkrein.firmware.firmware.pinmux import check_mcu
from silkrein.firmware.firmware.rp2040_functions import rp2040_entries
from silkrein.firmware.firmware.zephyr_flash import boot_flash

from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import zephyr as Z
from kicad_mcp.firmware import zephyr_vendor as ZV

from ._flat_boards_465 import BOARDS, esp32, esp32c3, esp32s3, io, netlist, part, rp2040

DATA = json.loads((Path(__file__).parent / "datasets" / "zephyr_pinctrl_465" / "macros.json")
                  .read_text(encoding="utf-8"))
CHIPS = DATA["chips"]
ESP = sorted(EM.CHIPS)
DAQ = (Path(__file__).parents[2] / "experiments" / "authoring_ab_1792" / "runs_r3" / "daq_node"
       / "A" / "daq_node.kicad_sch")


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)


def _pins(text: str) -> set[int]:
    out: set[int] = set()
    for run in text.split(","):
        a, _, b = run.partition("-")
        out |= set(range(int(a), int(b or a) + 1))
    return out


def _header(chip: str) -> set[tuple[str, int]]:
    return {(s, g) for s, spans in CHIPS[chip]["macros"].items() for g in _pins(spans)}


def _skeleton(nl: dict, tree=None, placeholders: bool = False) -> tuple[dict, dict]:
    pm = PM.build_pin_map(nl)
    mcu = next(m for m in pm["mcus"] if m["ref"] == "U1")
    sk = Z.zephyr_skeleton(mcu, pm, board="brd", tree=tree, placeholders=placeholders)
    return sk, check_mcu(mcu, pm, ZF.table_for(mcu))


def _swap(nl: dict, pin: str, net: str) -> dict:
    """The netlist with ``U1.pin`` moved to ``net``."""
    for members in nl["nets"].values():
        members[:] = [m for m in members if (m["ref"], m["pin"]) != ("U1", pin)]
    nl["nets"].setdefault(net, []).append(
        {"ref": "U1", "pin": pin, "pinfunction": "", "pintype": "bidirectional"})
    return nl


def _code(dts: str) -> str:
    return re.sub(r"/\*.*?\*/", "", dts, flags=re.DOTALL)


def _words(dts: str) -> str:
    """The text with comment wrapping undone."""
    return " ".join(re.sub(r"\n\s*\* ", " ", dts).split())


def _todo(sk: dict, name: str) -> str:
    (row,) = [t for t in sk["todo"] if t["name"] == name]
    return row["reason"]


# --------------------------------------------------------------------------
# the macros exist in Zephyr's headers
# --------------------------------------------------------------------------

def test_the_macro_list_names_its_source():
    assert re.fullmatch(r"[0-9a-f]{40}", DATA["source"]["commit"])
    assert DATA["source"]["licence"] == "Apache-2.0"
    assert set(CHIPS) == {"rp2040", *EM.CHIPS}


@pytest.mark.parametrize("chip", ESP)
def test_every_esp32_macro_is_in_the_header_and_none_is_missing(chip):
    """Both directions, so neither a pin nor a unit is invented or forgotten.
    The only macros left out are on flash pads, and the chip selects (a GPIO
    in Zephyr)."""
    c = EM.CHIPS[chip]
    spelled = set()
    for g in range(64):
        for fn in EM.pin_functions(c, g):
            if fn.startswith("ADC") or fn.endswith("_CS"):
                continue
            name = ZF.macro("esp32", fn, g)
            spelled.add((name.removesuffix(f"_GPIO{g}"), g))
    header = {(s, g) for s, g in _header(chip) if g not in c.flash and not s.endswith("CSEL")}
    assert spelled == header
    assert len(spelled) > 300


def test_every_rp2040_macro_is_in_the_header_with_the_table_s_function_select():
    """The header packs ``pin << 5 | function select``; the selects are the
    F1-F4 columns the built-in table was transcribed from."""
    spelled = {}
    for g, entry in enumerate(rp2040_entries()):
        for fn in entry["functions"]:
            if re.match(r"UART|I2C|SPI\d_(RX|TX|SCK)|PWM|ADC", fn):
                spelled[(ZF.macro("rp2", fn, g).removesuffix(f"_P{g}"), g)] = fn
    header = {(s, g) for s, g in _header("rp2040") if not s.endswith("CSN")}
    assert set(spelled) == header
    select = {"SPI": 1, "UART": 2, "I2C": 3, "PWM": 4, "ADC": 0xF}
    for (signal, _g), fn in spelled.items():
        kind = next(k for k in select if fn.startswith(k))
        assert CHIPS["rp2040"]["funcsel"][signal] == select[kind], signal


@pytest.mark.parametrize("chip", ESP)
def test_esp32_units_have_a_node_in_the_soc_dtsi(chip):
    c, labels = EM.CHIPS[chip], set(CHIPS[chip]["labels"])
    want = {f"uart{n}" for n in range(c.uarts)} | {f"i2c{n}" for n in range(c.i2cs)}
    want |= {f"spi{n}" for n in c.spis} | {"twai", "ledc0", "adc0", "sram1", "flash0"}
    assert want <= labels
    # and no unit is left out: the header's UART / I2C / SPI labels are these
    assert {x for x in labels if re.match(r"(uart|i2c|spi)\d", x)} == {
        x for x in want if re.match(r"(uart|i2c|spi)\d", x)}


# --------------------------------------------------------------------------
# pin names and chips
# --------------------------------------------------------------------------

@pytest.mark.parametrize(("chip", "name", "gpio"), [
    ("esp32", "IO4", 4), ("esp32", "SENSOR_VP", 36), ("esp32", "MTDI", 12),
    ("esp32", "TXD0/IO1", 1), ("esp32", "U0RXD/IO3", 3), ("esp32", "SHD/SD2", 9),
    ("esp32", "GPIO24", None), ("esp32", "EN", None), ("esp32", "XTAL_P_NC", None),
    ("esp32s3", "USB_D-", 19), ("esp32s3", "GPIO20/USB_D+", 20), ("esp32s3", "TXD0", 43),
    ("esp32s3", "SPICLK_P", 47), ("esp32s3", "MTCK/IO39", 39), ("esp32s3", "GPIO22", None),
    ("esp32c3", "MTDI", 5), ("esp32c3", "IO21/TXD", 21), ("esp32c3", "SPIQ", 17),
    ("esp32c3", "XTAL_N", None)])
def test_pad_names_are_the_chip_s_own(chip, name, gpio):
    """``MTDI`` is GPIO12, 41 or 5 depending on the chip."""
    assert EM.gpio_number(EM.CHIPS[chip], name) == gpio


@pytest.mark.parametrize(("value", "lib_id", "chip", "name"), [
    ("ESP32-WROOM-32E-N4", "RF_Module:ESP32-WROOM-32E", "esp32", "ESP32"),
    ("ESP32-D0WD-V3", "MCU_Espressif:ESP32", "esp32", "ESP32"),
    ("ESP32-U4WDH", "x:y", "esp32", "ESP32"),
    ("ESP32-S3FH4R2", "MCU_Espressif:ESP32-S3", "esp32s3", "ESP32-S3"),
    ("MCU", "RF_Module:ESP32-C3-WROOM-02", "esp32c3", "ESP32-C3"),
    ("ESP32-C61", "x:y", None, "ESP32-C61"),
    ("ESP32-C3", "RF_Module:ESP32-S3-WROOM-1", None, "ESP32-C3 / ESP32-S3")])
def test_the_chip_is_read_from_the_part_and_a_disagreement_is_not_settled(
        value, lib_id, chip, name):
    got, said = EM.chip_of({"value": value, "lib_id": lib_id})
    assert (got.name if got else None, said) == (chip, name)


# --------------------------------------------------------------------------
# what is derived
# --------------------------------------------------------------------------

_DERIVED = {
    # the modem's RXD is on MODEM_UART_RX, so the MCU transmits on it
    "rp2040": {"GPIO0": "UART0_TX_P0", "GPIO1": "UART0_RX_P1", "GPIO4": "I2C0_SDA_P4",
               "GPIO5": "I2C0_SCL_P5", "GPIO16": "SPI0_RX_P16", "GPIO18": "SPI0_SCK_P18",
               "GPIO19": "SPI0_TX_P19", "GPIO25": "PWM_4B_P25", "GPIO26/ADC0": "ADC_CH0_P26"},
    "esp32": {"SENSOR_VP": "&adc0 channel@0", "IO34": "UART1_RX_GPIO34",
              "IO32": "UART1_TX_GPIO32", "IO21": "I2C0_SDA_GPIO21", "IO22": "I2C0_SCL_GPIO22",
              "IO18": "SPIM3_SCLK_GPIO18", "IO19": "SPIM3_MISO_GPIO19",
              "IO23": "SPIM3_MOSI_GPIO23", "IO4": "TWAI_TX_GPIO4", "IO16": "TWAI_RX_GPIO16",
              "IO14": "LEDC_CH3_GPIO14"},
    "esp32s3": {"TXD0": "UART0_TX_GPIO43", "RXD0": "UART0_RX_GPIO44", "IO38": "I2C1_SDA_GPIO38",
                "IO39": "I2C1_SCL_GPIO39", "IO12": "SPIM2_SCLK_GPIO12",
                "IO11": "SPIM2_MOSI_GPIO11", "IO13": "SPIM2_MISO_GPIO13",
                "IO4": "&adc0 channel@3", "IO5": "TWAI_TX_GPIO5", "IO6": "TWAI_RX_GPIO6"},
    # one I2C and one SPI on this chip, so a net without a number settles both
    "esp32c3": {"TXD0/IO21": "UART0_TX_GPIO21", "RXD0/IO20": "UART0_RX_GPIO20",
                "IO4": "I2C0_SDA_GPIO4", "IO5": "I2C0_SCL_GPIO5", "IO6": "SPIM2_SCLK_GPIO6",
                "IO7": "SPIM2_MOSI_GPIO7", "IO2": "SPIM2_MISO_GPIO2", "IO0": "&adc0 channel@0",
                "IO3": "TWAI_TX_GPIO3", "IO8": "TWAI_RX_GPIO8"},
}


@pytest.mark.parametrize("which", sorted(BOARDS))
def test_derived_pins_and_check_pinmux_agree(which):
    sk, check = _skeleton(BOARDS[which]())
    assert {d["name"]: d["dts"] for d in sk["derived"]} == _DERIVED[which]
    rows = {r["pin"]: r for r in check["pins"]}
    for d in sk["derived"]:
        assert rows[d["pin"]]["status"] == "ok", rows[d["pin"]]
        assert d["function"] in (rows[d["pin"]].get("resolved"),
                                 *(rows[d["pin"]].get("candidates") or ()))
        assert d["net"] in d["basis"]
    # nothing is lost: every connected GPIO is one or the other
    connected = {r["pin"] for r in check["pins"]}
    assert connected == {x["pin"] for x in (*sk["derived"], *sk["todo"])}


def test_an_esp32_pin_that_only_reads_cannot_transmit():
    nl = esp32()
    # trade the two UART pins: IO34 has no output driver
    _swap(_swap(nl, "6", "UART1_TX"), "8", "UART1_RX")
    sk, check = _skeleton(nl)
    assert "violation" in _todo(sk, "IO34") and "UART1_TX" in _todo(sk, "IO34")
    assert {d["name"] for d in sk["derived"]} >= {"IO32"}      # receiving is fine there
    (bad,) = check["violations"]
    assert (bad["name"], bad["kind"]) == ("IO34", "function_unavailable")


@pytest.mark.parametrize(("board", "pin", "net", "says"), [
    (esp32, "30", "UART3_RTS", "violation"),                  # units 0-2
    (esp32c3, "18", "I2C1_SDA", "violation"),                 # one I2C
    (esp32s3, "31", "SPI4_MOSI", "violation"),                # SPI2 and SPI3
    (esp32, "33", "SENSOR_SDA", "I2C0 / I2C1 is firmware's choice"),
    (esp32, "24", "LED_PWM", "any of the 16 LEDC channels"),
    (esp32c3, "13", "LED_PWM", "any of the 6 LEDC channels")])
def test_a_unit_the_chip_lacks_or_the_net_leaves_open_is_a_todo(board, pin, net, says):
    sk, _ = _skeleton(_swap(board(), pin, net))
    (row,) = [t for t in sk["todo"] if t["pin"] == pin]
    assert says in row["reason"]
    assert not [d for d in sk["derived"] if d["pin"] == pin]


@pytest.mark.parametrize("name", ["SCK/CLK", "SDO/SD0", "SWP/SD3"])
def test_a_flash_pin_is_never_given_a_function(name):
    nl = netlist([part("U1", "ESP32-WROOM-32", "RF_Module", {
        "20": io(name, "I2C0_SDA"), "33": io("IO21", "LED")}),
        part("U3", "SHT31", "Sensor", {"1": ("SDA", "bidirectional", "I2C0_SDA")})])
    sk, check = _skeleton(nl)
    assert sk["derived"] == [] and "SPI flash" in _todo(sk, name)
    assert [a["kind"] for a in check["advisories"]] == ["flash_pin"]


def test_strapping_usb_and_memory_pins_are_named_and_still_usable():
    sk, check = _skeleton(esp32s3())
    kinds = {(a["name"], a["kind"]) for a in check["advisories"]}
    assert kinds == {("IO45", "strapping_pin"), ("IO35", "memory_pin")}   # USB_DM is USB
    assert "GPIO45 is sampled at reset: flash voltage" in _words(sk["dts"])
    _, check = _skeleton(_swap(esp32s3(), "13", "LED2"))
    assert ("USB_D-", "usb_pin") in {(a["name"], a["kind"]) for a in check["advisories"]}
    sk, check = _skeleton(esp32c3())
    # GPIO2 and GPIO8 are strapping pins and are written all the same
    assert {a["name"] for a in check["advisories"]} == {"IO2", "IO8"}
    assert {"IO2", "IO8"} <= {d["name"] for d in sk["derived"]}


@pytest.mark.parametrize("board", [rp2040, esp32], ids=["rp2040", "esp32"])
def test_an_spi_bus_with_another_mcu_on_it_does_not_pick_the_controller(board):
    nl = board()
    clock = next(n for n in nl["nets"] if n.endswith("SPI_SCK") or n == "SPI3_SCK")
    nl["components"]["U7"] = {"value": "STM32F030F4Px", "lib": "MCU_ST_STM32F0",
                              "part": "STM32F030F4Px", "description": "", "keywords": ""}
    nl["libparts"][("MCU_ST_STM32F0", "STM32F030F4Px")] = [
        {"num": "1", "name": "PA5", "type": "bidirectional"}]
    nl["nets"][clock].append({"ref": "U7", "pin": "1", "pinfunction": "",
                              "pintype": "bidirectional"})
    sk, _ = _skeleton(nl)
    (row,) = [t for t in sk["todo"] if t["net"] == clock]
    assert "shared with another MCU (U7)" in row["reason"]


def test_pin_data_that_contradicts_the_chip_is_not_written(tmp_path):
    """A caller's table is read first, and still held to the chip's limits."""
    from silkrein.parts.firmware.pin_functions import load_table_json
    f = tmp_path / "wrong.json"
    f.write_text(json.dumps({"format": "kicad_mcp.pin_functions/1", "part": "ESP32", "pins": [
        {"number": "6", "name": "IO34", "functions": ["UART1_TX"]}]}))
    nl = _swap(esp32(), "6", "UART1_TX")
    pm = PM.build_pin_map(nl)
    sk = Z.zephyr_skeleton(pm["mcus"][0], pm, board="brd", table=load_table_json(f))
    assert "cannot carry" in _todo(sk, "IO34")


def test_the_header_and_the_overlay_read_the_same_pins():
    pm = PM.build_pin_map(esp32())
    (mcu,) = pm["mcus"]
    g = group_pins(mcu, pm, EM.builtin_table(mcu), None)
    where = {r["name"]: (key, r["gpio"]["number"]) for key, rows in g["groups"].items()
             for r in rows if r["gpio"]}
    assert where["SENSOR_VP"] == ("adc0", 36)              # a pad name, not a number
    assert where["IO32"] == ("uart1", 32) and where["IO21"] == ("i2c0", 21)
    assert "how" not in g["groups"] and {r["how"] for r in g["groups"]["i2c0"]} == {"derived"}


# --------------------------------------------------------------------------
# what is refused
# --------------------------------------------------------------------------

@pytest.mark.parametrize(("value", "lib", "missing"), [
    ("RP2350A", "MCU_RaspberryPi", "F0-F11"), ("RP2350B", "MCU_RaspberryPi", "Hazard3"),
    ("ESP32-C6-MINI-1", "RF_Module", "pin limits of ESP32-C6"),
    ("ESP32-S2", "MCU_Espressif", "pin limits of ESP32-S2"),
    ("ESP8266EX", "MCU_Espressif", "Zephyr has none")])
def test_a_part_that_is_not_covered_is_refused_with_what_is_missing(
        value, lib, missing, monkeypatch, tmp_path):
    nl = netlist([part("U1", value, lib, {"5": io("GPIO4", "I2C0_SDA")}),
                  part("U3", "SHT31", "Sensor", {"1": ("SDA", "bidirectional", "I2C0_SDA")})])
    sch = tmp_path / "x.kicad_sch"
    sch.write_text("(kicad_sch)")
    monkeypatch.setattr(PM, "load_netlist", lambda _sch, cli=None: nl)
    with pytest.raises(PM.PinMapError) as e:
        PM.export_pin_map(sch, format="zephyr")
    assert "U1: missing" in str(e.value) and missing in str(e.value)
    assert "RP2040, ESP32, ESP32-S3 and ESP32-C3" in str(e.value)
    # the plain header still works, and does not claim a derived pin
    res = PM.export_pin_map(sch, format="c_header")
    assert {d["how"] for d in res["mcus"][0]["defines"]} == {"named"}


# --------------------------------------------------------------------------
# with a Zephyr tree
# --------------------------------------------------------------------------

def _mini_tree(tmp_path: Path) -> Path:
    """A Zephyr-shaped directory holding the committed facts and nothing else:
    header names, dtsi labels, SoC symbols."""
    z = tmp_path / "zephyr"
    for chip, c in CHIPS.items():
        hdr = z / c.get("also", c["header"])
        hdr.parent.mkdir(parents=True, exist_ok=True)
        sep = "_P" if chip == "rp2040" else "_GPIO"
        hdr.write_text("".join(f"#define {s}{sep}{g} 0\n" for s, g in sorted(_header(chip))))
        if "also" in c:
            (z / c["header"]).write_text(f'#include "{hdr.name}"\n')
        dtsi = z / c["dtsi"]
        dtsi.parent.mkdir(parents=True, exist_ok=True)
        dtsi.write_text("/ {\n" + "".join(
            f'\t{lb}: {lb} {{\n\t\tstatus = "disabled";\n\t}};\n' for lb in c["labels"]) + "};\n")
        if dtsi.name.endswith("_common.dtsi"):
            (dtsi.parent / f"{chip}.dtsi").write_text(f'#include "{dtsi.name}"\n')
    for vendor, names in (("raspberrypi", ["rp2040"]), ("espressif", ESP)):
        soc = z / "soc" / vendor
        soc.mkdir(parents=True)
        (soc / "Kconfig.soc").write_text("".join(
            f"config SOC_{n.upper()}\n\tbool\n\n" for n in names))
        (soc / "soc.yml").write_text("socs:\n" + "".join(f"  - name: {n}\n" for n in names))
    (z / "dts" / "bindings").mkdir(parents=True)
    return z


@pytest.mark.parametrize("which", sorted(BOARDS))
def test_names_are_checked_with_a_tree_and_marked_without(which, tmp_path):
    sk, _ = _skeleton(BOARDS[which]())
    assert not any(d["node_checked"] for d in sk["derived"])
    assert not any(v["checked"] for v in sk["soc"].values())
    assert "NOT checked against that header" in sk["files"]["boards/brd/brd-pinctrl.dtsi"]
    with_tree, _ = _skeleton(BOARDS[which](), tree=ZV.find_tree(_mini_tree(tmp_path)))
    assert all(d["node_checked"] for d in with_tree["derived"])
    assert all(v["checked"] and v["value"] for v in with_tree["soc"].values())
    assert [d["dts"] for d in with_tree["derived"]] == [d["dts"] for d in sk["derived"]]


def test_a_macro_or_node_this_zephyr_lacks_becomes_a_todo(tmp_path):
    z = _mini_tree(tmp_path)
    hdr = z / CHIPS["esp32"]["header"]
    hdr.write_text(hdr.read_text().replace("#define UART1_TX_GPIO32 0\n", ""))
    dtsi = z / CHIPS["esp32"]["dtsi"]
    dtsi.write_text(dtsi.read_text().replace("\ttwai: twai {", "\tcan9: can9 {"))
    sk, _ = _skeleton(esp32(), tree=ZV.find_tree(z))
    assert "does not define UART1_TX_GPIO32" in _todo(sk, "IO32")
    assert "no node labelled twai" in _todo(sk, "IO4")
    code = "".join(_code(t) for k, t in sk["files"].items() if k.endswith((".dts", ".dtsi")))
    assert "&twai" not in code and "TX_GPIO32" not in code and "RX_GPIO34" in code


# --------------------------------------------------------------------------
# the files
# --------------------------------------------------------------------------

_FILES = {
    "rp2040": ({"brd.dts", "brd_defconfig"}, "brd", ["select SOC_RP2040"]),
    "esp32": ({"brd_procpu.dts", "brd_procpu_defconfig"}, "brd/esp32/procpu",
              ["select SOC_ESP32\n", "select SOC_ESP32_PROCPU if BOARD_BRD_ESP32_PROCPU"]),
    "esp32s3": ({"brd_procpu.dts", "brd_procpu_defconfig"}, "brd/esp32s3/procpu",
                ["select SOC_ESP32S3\n", "select SOC_ESP32S3_PROCPU if BOARD_BRD_ESP32S3_PROCPU"]),
    "esp32c3": ({"brd.dts", "brd_defconfig"}, "brd", ["select SOC_ESP32C3"]),
}


@pytest.mark.parametrize("which", sorted(BOARDS))
def test_the_board_directory(which, tmp_path):
    own, target, selects = _FILES[which]
    sk, _ = _skeleton(BOARDS[which](), tree=ZV.find_tree(_mini_tree(tmp_path)))
    names = {k.removeprefix("boards/brd/") for k in sk["files"]}
    assert names == own | {"brd-pinctrl.dtsi", "Kconfig", "Kconfig.brd", "board.yml"} | (
        {"Kconfig.defconfig"} if which == "rp2040" else set())
    assert sk["build_target"] == target and sk["file"] == f"boards/brd/{min(own)}"
    kconfig = sk["files"]["boards/brd/Kconfig.brd"]
    assert all(s in kconfig for s in selects)
    assert f"- name: {which}\n" in sk["files"]["boards/brd/board.yml"]
    for text in (v for k, v in sk["files"].items() if k.endswith((".dts", ".dtsi"))):
        code = _code(text)
        assert "/*" not in code and code.count("{") == code.count("}")
    # every &<periph>_default the .dts uses is a node of the pinctrl file
    used = set(re.findall(r"&(\w+_default)", sk["dts"]))
    assert used == set(re.findall(r"^\t(\w+_default):", sk["files"][
        "boards/brd/brd-pinctrl.dtsi"], re.MULTILINE)) and used


def test_pad_settings():
    text = _skeleton(esp32())[0]["files"]["boards/brd/brd-pinctrl.dtsi"]
    after = {m: text.split(m)[1].split("};")[0] for m in (
        "UART1_RX_GPIO34", "UART1_TX_GPIO32", "I2C0_SDA_GPIO21")}
    assert "bias" not in after["UART1_RX_GPIO34"]             # input-only: no pull resistor
    assert "output-high" in after["UART1_TX_GPIO32"]
    assert "drive-open-drain;" in after["I2C0_SDA_GPIO21"]
    s3 = _skeleton(esp32s3())[0]["files"]["boards/brd/brd-pinctrl.dtsi"]
    assert "bias-pull-up" in s3.split("UART0_RX_GPIO44")[1].split("};")[0]
    rp = _skeleton(rp2040())[0]["files"]["boards/brd/brd-pinctrl.dtsi"]
    assert "input-enable" in rp.split("UART0_RX_P1")[1].split("};")[0]
    assert "input-enable" not in rp.split("ADC_CH0_P26")[1].split("};")[0]


def test_only_the_original_esp32_names_its_i2c_lines_as_gpios():
    """Its driver stops the build without them, the S3's and C3's with them."""
    dts = _skeleton(esp32())[0]["dts"]
    assert "sda-gpios = <&gpio0 21 GPIO_OPEN_DRAIN>;" in dts
    assert "scl-gpios = <&gpio0 22 GPIO_OPEN_DRAIN>;" in dts
    for other in (esp32s3, esp32c3, rp2040):
        assert "sda-gpios" not in _skeleton(other())[0]["dts"]
    half = _skeleton(_swap(esp32(), "36", "NC1"))[0]["dts"]
    assert "the other of sda-gpios / scl-gpios" in _words(half)


# --------------------------------------------------------------------------
# the boot flash
# --------------------------------------------------------------------------

@pytest.mark.parametrize(("flash", "mbyte", "boot"), [
    ("W25Q16JVSS", 2, "W25Q080"), ("W25Q80DV", 1, "W25Q080"), ("AT25SF081B", 1, "W25Q080"),
    ("W25Q128JVS", 16, "W25Q080"),
    ("AT25SF128A", 16, "AT25SF128A"), ("IS25LP080D", 1, "IS25LP080"),
    ("GD25Q64C", 8, "GENERIC_03H"), ("W25Q256JV", None, "W25Q080"),
    ("FLASH", None, "GENERIC_03H"), (None, None, "GENERIC_03H")])
def test_rp2040_flash_size_and_boot_code_come_from_the_flash_part(flash, mbyte, boot):
    sk, _ = _skeleton(rp2040(flash))
    assert sk["boot_flash"]["mbyte"] == mbyte
    assert f"select RP2_FLASH_{boot}\n" in sk["files"]["boards/brd/Kconfig"]
    conf = sk["files"]["boards/brd/brd_defconfig"]
    if mbyte is None:
        assert "REQUIRED, not set: &flash0" in _words(sk["dts"])
        assert "zephyr,code-partition" not in _code(sk["dts"])
        assert "\nCONFIG_USE_DT_CODE_PARTITION=y" not in conf
    else:
        assert f"reg = <0x10000000 DT_SIZE_M({mbyte})>;" in sk["dts"]
        assert "\nCONFIG_USE_DT_CODE_PARTITION=y" in conf


@pytest.mark.parametrize(("board", "value", "mbyte", "include"), [
    (esp32, "ESP32-WROOM-32E-N8", 8, "partitions_0x1000_default_8M"),
    (esp32, "ESP32-PICO-D4", 4, "partitions_0x1000_default_4M"),
    (esp32, "ESP32-WROOM-32E", None, None),
    (esp32s3, "ESP32-S3-WROOM-1-N16R8", 16, "partitions_0x0_default_16M"),
    (esp32s3, "ESP32-S3FN8", 8, "partitions_0x0_default_8M"),
    (esp32c3, "ESP32-C3FH4", 4, "partitions_0x0_default_4M"),
    (esp32c3, "ESP32-C3-MINI-1-H4", 4, "partitions_0x0_default_4M")])
def test_esp32_flash_size_comes_from_the_part_number(board, value, mbyte, include):
    sk, _ = _skeleton(board(value))
    assert sk["boot_flash"]["mbyte"] == mbyte
    if include is None:
        assert "#include <espressif/partitions" not in _code(sk["dts"])
        assert "does not state it" in _words(sk["dts"])
    else:
        assert f"#include <espressif/{include}.dtsi>" in sk["dts"]


def test_an_external_flash_sizes_a_bare_chip():
    pm = PM.build_pin_map(netlist([
        part("U1", "ESP32-S3", "MCU_Espressif", {"33": io("SPICLK", "F_CLK"),
                                                 "32": io("SPICS0", "F_CS")}),
        part("U2", "W25Q128JVS", "Memory_Flash", {"6": ("CLK", "input", "F_CLK"),
                                                  "1": ("~{CS}", "input", "F_CS")})]))
    got = boot_flash(pm["mcus"][0], pm["parts"])
    assert got["mbyte"] == 16 and "U2 (W25Q128JVS" in got["basis"]


def test_placeholders_stand_in_for_what_no_schematic_says(tmp_path):
    tree = ZV.find_tree(_mini_tree(tmp_path))
    for tree_or_none, want in ((tree, 2), (None, None)):      # needs a workspace, as for STM32
        sk, _ = _skeleton(rp2040(None), tree=tree_or_none, placeholders=True)
        assert sk["boot_flash"]["mbyte"] == want
    sk, _ = _skeleton(rp2040(None), tree=tree, placeholders=True)
    assert "TODO placeholder: 2 MB is a stand-in" in _words(sk["dts"])
    (row,) = [n for n in sk["required"]["nodes"] if n["node"] == "&flash0"]
    assert row["placeholder"]["reg"]["value"] == "DT_SIZE_M(2)"
    (row,) = [n for n in _skeleton(rp2040(None), tree=tree)[0]["required"]["nodes"]
              if n["node"] == "&flash0"]
    assert row["todo"] == ["reg"]


@pytest.mark.parametrize(("value", "says"), [
    ("12MHz", "is the 12 MHz the SoC"), ("16MHz", "TODO: Y1 is 16MHz"),
    ("ABM8", "is not read from its value")])
def test_the_rp2040_crystal_is_held_against_the_soc_dtsi(value, says):
    assert says in _words(_skeleton(rp2040(crystal=value))[0]["dts"])


# --------------------------------------------------------------------------
# real KiCad files
# --------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_a_real_rp2040_schematic_through_the_registered_tool(tmp_path):
    from kicad_mcp import server
    sch = tmp_path / DAQ.name
    sch.write_text(DAQ.read_text(encoding="utf-8"), encoding="utf-8")
    res = asyncio.run(server.mcp._tool_manager.call_tool("export_pin_map", {
        "project_path": str(sch), "format": "zephyr", "out_dir": str(tmp_path / "out")}))
    assert res["ok"] is True, res
    (sk,) = res["mcus"]
    assert {d["name"]: d["dts"] for d in sk["derived"]} == {
        "GPIO4": "I2C0_SDA_P4", "GPIO5": "I2C0_SCL_P5"}
    assert "&i2c0 {" in (tmp_path / "out" / sk["file"]).read_text(encoding="utf-8")


#: Pins of the stock symbols that are no GPIO of the chip. ``RX`` / ``TX``: the
#: ESP32-C3-DevKitM-1 board's own names, which say a role and no pad.
_NOT_GPIO = re.compile(r"EN|CHIP_EN|CHIP_PU|RUN|RST|TESTEN|LNA_IN|XIN|XOUT|XTAL_[NP](_NC)?|"
                       r"CAP\d_NC|VREG_V(IN|OUT)|NC|GND|\d?V?\w*VDD\w*|3V3|5V|SWCLK|SWDIO|USB_D[MP]|QSPI_S(D\d|CLK)|"
                       r"~\{QSPI_SS\}|RX|TX")


@pytest.mark.parametrize("lib", ["MCU_Espressif", "RF_Module", "MCU_RaspberryPi"])
def test_every_pad_name_of_the_stock_symbols_is_read(lib):
    path = next((r / f"{lib}.kicad_sym" for r in fixed_stock_symbol_roots()
                 if (r / f"{lib}.kicad_sym").is_file()), None)
    if path is None:
        pytest.skip(f"KiCad's {lib}.kicad_sym is not installed here")
    seen = 0
    for block in re.split(r'\n\t\(symbol "', path.read_text(encoding="utf-8"))[1:]:
        name = block.split('"')[0]
        mcu = {"ref": "U1", "value": name, "lib_id": f"{lib}:{name}",
               "family": "rp2" if lib.endswith("Pi") else "esp32"}
        if not re.match(r"ESP32|RP2040", name) or ZF.refusal(mcu):
            continue
        pins = re.findall(r'\(pin \w+ \w+.*?\(name "([^"]*)"', block, re.DOTALL)
        got = [ZF.gpio_number(mcu, p) for p in pins]
        lost = [p for p, g in zip(pins, got, strict=True)
                if g is None and not _NOT_GPIO.fullmatch(p)]
        assert lost == [], name
        numbers = [g for g in got if g is not None]
        assert len(numbers) == len(set(numbers)), name      # no pad read as another's
        assert not pins or len(numbers) >= 13, name          # pins == []: "extends" another
        seen += bool(pins)
    assert seen >= 1


# --------------------------------------------------------------------------
# opt-in: a real Zephyr checkout
# --------------------------------------------------------------------------

_REAL = os.environ.get("KICAD_MCP_ZEPHYR_BASE")
_WEST = shutil.which("west") or (str(Path(_REAL).parent / ".venv/bin/west") if _REAL else None)


def _write(root: Path, sk: dict) -> None:
    for rel, text in sk["files"].items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


@pytest.mark.skipif(not _REAL or not shutil.which("dtc") or not shutil.which("gcc"),
                    reason="set KICAD_MCP_ZEPHYR_BASE to a Zephyr checkout (needs dtc, gcc)")
@pytest.mark.parametrize("which", sorted(BOARDS))
def test_generated_dts_compiles_against_a_real_zephyr(which, tmp_path):
    """Zephyr's own preprocessor step, then dtc: every include, macro and
    label resolves in the real headers and SoC files."""
    sk, _ = _skeleton(BOARDS[which](), tree=ZV.find_tree(_REAL))
    assert all(d["node_checked"] for d in sk["derived"]) and len(sk["derived"]) == len(
        _DERIVED[which])
    _write(tmp_path, sk)
    base, pre = Path(_REAL), tmp_path / "pre.dts"
    dirs = [base / "include", *(base / "dts" / d for d in (
        "", "arm", "xtensa", "riscv", "common", "vendor")), tmp_path / sk["dir"]]
    subprocess.run(["gcc", "-E", "-x", "assembler-with-cpp", "-nostdinc", "-undef",
                    "-D__DTS__", "-P", *[f"-I{d}" for d in dirs],
                    str(tmp_path / sk["file"]), "-o", str(pre)],
                   check=True, stdin=subprocess.DEVNULL)
    done = subprocess.run(["dtc", "-I", "dts", "-O", "dts", str(pre)], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "ERROR" not in done.stderr
    # a macro that did not exist would be left in the text and fail dtc; what
    # did resolve is a number for every muxed pin
    muxed = [d for d in sk["derived"] if not d["dts"].startswith("&")]
    cells = [c for prop in re.findall(r"pinmux = ([^;]*);", done.stdout)
             for c in re.findall(r"0x[0-9a-f]+", prop)]
    assert len(cells) == len(muxed)


@pytest.mark.skipif(not _REAL or not _WEST or not Path(_WEST).is_file(),
                    reason="set KICAD_MCP_ZEPHYR_BASE to a Zephyr workspace with west and an SDK")
@pytest.mark.parametrize("which", sorted(BOARDS))
def test_placeholder_skeleton_builds_with_its_drivers(which, tmp_path):
    sk, _ = _skeleton(BOARDS[which](), tree=ZV.find_tree(_REAL), placeholders=True)
    assert sk["required"]["todo"] == 0, sk["required"]
    _write(tmp_path / "root", sk)
    kinds = {d.get("kind") for d in sk["derived"]} - {None}
    drivers = ["I2C", "SPI", *sorted(k.upper() for k in kinds)]
    done = subprocess.run(
        [_WEST, "build", "-p", "always", "-b", sk["build_target"], "-d", str(tmp_path / "build"),
         str(Path(_REAL) / "samples/hello_world"), "--", f"-DBOARD_ROOT={tmp_path / 'root'}",
         *[f"-DCONFIG_{d}=y" for d in drivers]],
        cwd=_REAL, env={**os.environ, "ZEPHYR_BASE": _REAL}, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, check=False, timeout=900)
    assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
    assert (tmp_path / "build/zephyr/zephyr.elf").is_file()
    config = (tmp_path / "build/zephyr/.config").read_text(encoding="utf-8")
    # the I2C driver's divider has to be in the clock's own MHz (its default is 32)
    assert ("\nCONFIG_I2C_DW_CLOCK_SPEED=125\n" in config) == (which == "rp2040")
