"""#505 — a package pin bonded to two GPIO pads (STM32G030F6Px pin 16,
``PA9/PA11``).

KiCad's ST-derived symbol qualifies each function on such a pin with its
pad: ``I2C1_SCL (PA9)``, ``I2C2_SCL (PA11)``. Before #505 the reader saw
``PA11`` as the signal token, so check_pinmux called the I2C pins
undetermined ("its vocabulary differs") and the pin map wrote the FIRST pad
of the name — ``#define U1_I2C2_SCL_PIN 9`` — while gcc and dtc both passed.

Two kinds of fixture:

* a hand-built netlist and a pin-function table transcribed from the stock
  symbol's ``(alternate …)`` lists — runs everywhere;
* ``datasets/pin_map_505/`` — the sheet ``build_project`` emits from the
  ``.spec.json`` beside it, read through kicad-cli like a user's project.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from silkroute.firmware.firmware import pin_map_c, pin_map_dts, shared_pads
from silkroute.firmware.firmware.pin_groups import group_pins
from silkroute.firmware.firmware.pinmux import check_mcu
from silkroute.parts.firmware.pin_functions import PinFunctionTable

from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware.pinmux import check_pinmux

DATA = Path(__file__).parent / "datasets" / "pin_map_505"
SHEET = DATA / "stm32g030f6_i2c2_shared_pads.kicad_sch"

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)


# The serial alternates of MCU_ST_STM32G0:STM32G030F6Px (KiCad 10 library),
# pins this file uses, transcribed as the symbol spells them.
_ALTERNATES = {
    "9": ("PA2", ["SPI1_MOSI", "USART2_TX"]),
    "10": ("PA3", ["SPI2_MISO", "USART2_RX"]),
    "12": ("PA5", ["SPI1_SCK"]),
    "16": ("PA9/PA11", ["I2C1_SCL (PA9)", "I2C2_SCL (PA11)", "SPI1_MISO (PA11)",
                        "SPI2_MISO (PA9)", "TIM1_CH2 (PA9)", "USART1_CTS (PA11)",
                        "USART1_TX (PA9)"]),
    "17": ("PA10/PA12", ["I2C1_SDA (PA10)", "I2C2_SDA (PA12)", "SPI1_MOSI (PA12)",
                         "SPI2_MOSI (PA10)", "USART1_RX (PA10)"]),
    "19": ("PA14/PA15", ["SPI1_NSS (PA15)", "USART2_RX (PA15)", "USART2_TX (PA14)"]),
    "20": ("PB3/PB4/PB5/PB6", ["I2C1_SCL (PB6)", "SPI1_SCK (PB3)",
                               "USART1_TX (PB6)"]),
}


def _table() -> PinFunctionTable:
    return PinFunctionTable(
        kind="kicad_symbol_alternates", origin="vendor-derived", detail="test",
        entries=[{"number": n, "name": name, "functions": list(fns)}
                 for n, (name, fns) in _ALTERNATES.items()],
        part="MCU_ST_STM32G0:STM32G030F6Px", by_number=True)


def _netlist(nets: dict[str, str]) -> dict:
    """``nets``: U1 pin number → net name; every net also reaches J1."""
    pins = [{"num": n, "name": name, "type": "bidirectional"}
            for n, (name, _) in _ALTERNATES.items()]
    pins += [{"num": "4", "name": "VDD", "type": "power_in"},
             {"num": "5", "name": "VSS", "type": "power_in"}]
    comps = {"U1": {"value": "STM32G030F6P6", "lib": "MCU_ST_STM32G0",
                    "part": "STM32G030F6Px", "description": "", "keywords": ""},
             "J1": {"value": "Conn_01x08", "lib": "Connector_Generic",
                    "part": "Conn_01x08", "description": "", "keywords": ""}}
    net_nodes: dict[str, list] = {"+3V3": [{"ref": "U1", "pin": "4", "pintype": "power_in"}],
                                  "GND": [{"ref": "U1", "pin": "5", "pintype": "power_in"}]}
    for i, (num, net) in enumerate(nets.items(), start=1):
        net_nodes[net] = [{"ref": "U1", "pin": num, "pintype": "bidirectional"},
                          {"ref": "J1", "pin": str(i), "pintype": "passive"}]
    jpins = [{"num": str(i), "name": f"Pin_{i}", "type": "passive"}
             for i in range(1, 9)]
    return {"components": comps,
            "libparts": {("MCU_ST_STM32G0", "STM32G030F6Px"): pins,
                         ("Connector_Generic", "Conn_01x08"): jpins},
            "nets": net_nodes}


def _header(nets: dict[str, str], table=None) -> tuple[str, dict]:
    pm = PM.build_pin_map(_netlist(nets))
    (mcu,) = pm["mcus"]
    g = group_pins(mcu, pm, table, None)
    g.update(ref="U1", value=mcu["value"], family="stm32", lib_id=mcu["lib_id"])
    text, _ = pin_map_c.c_header("g030", [g])
    return text, g


# --------------------------------------------------------------------------
# reading a pad-qualified function name
# --------------------------------------------------------------------------

@pytest.mark.parametrize(("fn", "expect"), [
    ("I2C2_SCL (PA11)", ("I2C2_SCL", "PA11")),
    ("TIM1_CH2(PA9)", ("TIM1_CH2", "PA9")),
    ("USART2_TX", ("USART2_TX", None)),
    ("I2S2_CK/SPI2_SCK", ("I2S2_CK/SPI2_SCK", None)),
])
def test_split_reads_the_pad_qualifier(fn, expect):
    assert shared_pads.split(fn) == expect


def test_pads_lists_every_pad_of_a_shared_pin_in_name_order():
    assert shared_pads.pads("stm32", "PA9/PA11") == ["PA9", "PA11"]
    assert shared_pads.pads("stm32", "PB3/PB4/PB5/PB6") == ["PB3", "PB4", "PB5", "PB6"]
    assert shared_pads.pads("stm32", "PC14-OSC32_IN") == ["PC14"]


def test_coords_never_falls_back_to_the_first_pad():
    assert shared_pads.coords("stm32", "PA9/PA11", "I2C2_SCL (PA11)") == ("PA11", None)
    assert shared_pads.coords("stm32", "PA9/PA11", "I2C1_SCL (PA9)") == ("PA9", None)
    for fn in (None, "I2C2_SCL", "USART2_TX (PB6)"):
        pad, why = shared_pads.coords("stm32", "PA9/PA11", fn)
        assert pad is None
        assert "PA9 or PA11" in why
    assert shared_pads.coords("stm32", "PA2") == ("PA2", None)


# --------------------------------------------------------------------------
# check_pinmux on the hand-built table
# --------------------------------------------------------------------------

def _rows(nets: dict[str, str]) -> dict[str, dict]:
    pm = PM.build_pin_map(_netlist(nets))
    return {r["pin"]: r for r in check_mcu(pm["mcus"][0], pm, _table())["pins"]}


def test_check_pinmux_decides_i2c2_on_the_shared_pins():
    rows = _rows({"16": "I2C2_SCL", "17": "I2C2_SDA"})
    assert rows["16"]["status"] == "ok"
    assert rows["16"]["resolved"] == "I2C2_SCL (PA11)"
    assert rows["17"]["resolved"] == "I2C2_SDA (PA12)"
    assert "PA11" in rows["16"]["note"] and "not PA9" in rows["16"]["note"]


def test_check_pinmux_flags_an_instance_the_shared_pin_lacks():
    rows = _rows({"16": "I2C3_SCL"})
    assert rows["16"]["status"] == "violation"
    assert rows["16"]["kind"] == "function_unavailable"


def test_one_signal_on_two_shared_pads_is_a_conflict():
    """``I2C1_SCL (PA9)`` and ``I2C1_SCL (PB6)`` are one signal."""
    rows = _rows({"16": "I2C1_SCL", "20": "I2C1_SCL_B"})
    assert rows["16"]["status"] == rows["20"]["status"] == "violation"
    assert rows["16"]["kind"] == "signal_conflict"


# --------------------------------------------------------------------------
# the header: the derived pad, or no port/pin at all
# --------------------------------------------------------------------------

def test_header_writes_pa11_for_i2c2_scl_on_pin_16():
    text, _ = _header({"16": "I2C2_SCL", "17": "I2C2_SDA"}, _table())
    assert "#define U1_I2C2_SCL_PIN        11" in text
    assert "#define U1_I2C2_SDA_PIN        12" in text
    assert "_PIN        9\n" not in text and "_PIN        10\n" not in text


def test_header_writes_no_port_pin_when_the_pad_is_not_derived():
    """No instance in the net name: I2C1 (PA9/PA10) and I2C2 (PA11/PA12) both
    fit, so no pad is derived; an LED on PA14/PA15 names no function at all;
    and without a table nothing is derived on a shared pin."""
    nets = {"16": "SENS_I2C_SCL", "17": "SENS_I2C_SDA", "19": "LED1", "9": "LED2"}
    for table in (_table(), None):
        text, g = _header(nets, table)
        for leaf, pads in (("SENS_I2C_SCL", "PA9 or PA11"),
                           ("SENS_I2C_SDA", "PA10 or PA12"), ("LED1", "PA14 or PA15")):
            assert f"U1_{leaf}_PIN " not in text, (table, leaf)
            assert f"U1_{leaf}_PORT " not in text, (table, leaf)
            assert f"U1_{leaf}_PKG_PIN " in text
            block = text[text.index(f"/* {leaf}:"):text.index(f"U1_{leaf}_PKG_PIN")]
            assert pads in block and "TODO" in block, block
        assert re.search(r"#define U1_LED2_PIN +2\n", text)    # a one-pad pin: unchanged
        rows = {r["leaf"]: r for rs in g["groups"].values() for r in rs}
        assert rows["SENS_I2C_SCL"]["gpio"] is None


def test_linux_dts_puts_the_line_name_on_the_derived_pad_only():
    pm = PM.build_pin_map(_netlist({"16": "I2C2_SCL", "17": "I2C2_SDA", "19": "LED1"}))
    netlist = _netlist({"16": "I2C2_SCL", "17": "I2C2_SDA", "19": "LED1"})
    (mcu,) = pm["mcus"]
    g = group_pins(mcu, pm, _table(), None)
    g.update(ref="U1", value=mcu["value"], family="stm32", lib_id=mcu["lib_id"])
    _, report = pin_map_dts.linux_dts("g030", g, netlist, {"U1"})
    (bank,) = report["gpio_banks"]
    assert bank["lines"] == {11: "I2C2_SCL", 12: "I2C2_SDA"}   # LED1: pad not derived


def test_compile_checks_say_they_prove_syntax_only():
    res = pin_map_c.compile_check("#define X 1\n")
    if res["ran"]:
        assert res["proves"].startswith("syntax only")
    dres = pin_map_dts.dtc_check("/dts-v1/;\n/ { };\n")
    if dres["ran"]:
        assert dres["proves"].startswith("syntax only")


# --------------------------------------------------------------------------
# the emitted sheet, through kicad-cli
# --------------------------------------------------------------------------

@needs_cli
def test_fixture_check_pinmux_decides_the_i2c_pins():
    res = check_pinmux(SHEET)
    rows = {r["pin"]: r for r in res["mcus"][0]["pins"]}
    assert res["mcus"][0]["data_source"]["kind"] == "kicad_symbol_alternates"
    assert rows["16"]["status"] == "ok" and rows["16"]["resolved"] == "I2C2_SCL (PA11)"
    assert rows["17"]["status"] == "ok" and rows["17"]["resolved"] == "I2C2_SDA (PA12)"
    assert not any("vocabulary differs" in str(r.get("reason")) for r in rows.values())


@needs_cli
def test_fixture_pin_map_names_pa11_in_every_format():
    hdr = PM.export_pin_map(SHEET, format="c_header")
    assert "#define U1_I2C2_SCL_PIN        11" in hdr["header"]
    assert "#define U1_I2C2_SDA_PIN        12" in hdr["header"]
    if hdr["compile_check"]["ran"]:
        assert hdr["compile_check"]["ok"]
        assert hdr["compile_check"]["proves"].startswith("syntax only")
    dts = PM.export_pin_map(SHEET, format="linux_dts")["mcus"][0]
    assert dts["gpio_banks"][0]["lines"][11] == "I2C2_SCL"
    assert 9 not in dts["gpio_banks"][0]["lines"]
    z = PM.export_pin_map(SHEET, format="zephyr")["mcus"][0]
    assert "pinctrl-0 = <&i2c2_scl_pa11 &i2c2_sda_pa12>;" in z["dts"]
    assert "<&gpioa 9 FLAGS>" not in z["dts"]


def test_zephyr_skeleton_without_a_table_writes_no_pad_for_a_shared_pin():
    from silkroute.firmware.firmware.zephyr import zephyr_skeleton
    pm = PM.build_pin_map(_netlist({"16": "I2C2_SCL", "17": "I2C2_SDA", "9": "LED2"}))
    sk = zephyr_skeleton(pm["mcus"][0], pm, board="g030")
    assert "<&gpioa 9 FLAGS>" not in sk["dts"] and "<&gpioa 10 FLAGS>" not in sk["dts"]
    assert "i2c2_scl_pa9" not in sk["dts"]
    assert "<&gpioa 2 FLAGS>" in sk["dts"]                  # LED2 on PA2: unchanged
    todo = {t["pin"]: t for t in sk["todo"]}
    assert "PA9 or PA11" in todo["16"]["reason"]
