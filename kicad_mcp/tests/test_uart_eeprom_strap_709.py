"""#709 — export_pin_map writes no fact the design does not decide: a UART's
direction, an EEPROM's address and driver model, a strap's level.

Hand-built netlists; no kicad-cli. Every overlay emitted here is compiled
with ``dtc`` where it is installed. Nothing here ran on hardware.
"""
from __future__ import annotations

import re
import shutil

import pytest
from silkrein.firmware.firmware import pin_map_dts
from silkrein.firmware.firmware import pinmux as MUX
from silkrein.firmware.firmware.i2c_eeprom import eeprom_entry
from silkrein.firmware.firmware.i2c_known import i2c_address, power_nets
from silkrein.firmware.firmware.pin_groups import group_pins
from silkrein.firmware.firmware.rp2040_functions import builtin_table
from silkrein.firmware.firmware.uart_direction import is_connector
from silkrein.parts.firmware import pin_functions as PF

from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import zephyr as Z

from ._flat_boards_465 import esp32, io, netlist, part, rp2040

HAVE_DTC = shutil.which("dtc") is not None


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)


# --------------------------------------------------------------------------
# UART direction
# --------------------------------------------------------------------------

def _nrf(net: str, *far) -> dict:
    return netlist([part("U1", "nRF52832-QFAA", "MCU_Nordic", {
        "8": io("P0.06", net), "10": io("P0.08")}), *far])


def _skeleton(nl: dict, table: bool) -> tuple[dict, dict]:
    pm = PM.build_pin_map(nl, ref="U1")
    (mcu,) = pm["mcus"]
    t = PF.nordic_table(mcu) if table else None
    return Z.zephyr_skeleton(mcu, pm, "brd", table=t), pm


def _far(ref: str, lib: str, name: str, net: str = "UART0_TX") -> tuple:
    return part(ref, "X", lib, {"1": (name, "passive", net)})


@pytest.mark.parametrize("table", [False, True], ids=["no_table", "nordic_table"])
@pytest.mark.parametrize("far", [
    _far("J1", "Connector_Generic", "TX"), _far("J1", "Connector_Generic", "RX"),
    _far("TP3", "Connector", "TX"), _far("K7", "Connector", "TXD"),
    _far("U2", "Interface_USB", "TXD"),
], ids=["header_tx", "header_rx", "test_point", "by_library", "device_disagrees"])
def test_an_undecided_uart_is_a_todo_naming_both_readings(far, table):
    sk, _ = _skeleton(_nrf("UART0_TX", far), table)
    assert sk["derived"] == []
    (todo,) = sk["todo"]
    assert "UART direction unknown" in todo["reason"]
    assert "NRF_PSEL(UART_TX, 0, 6) if" in todo["reason"]
    assert "NRF_PSEL(UART_RX, 0, 6) if" in todo["reason"]
    # and no line of real devicetree carries either
    code = re.sub(r"/\*.*?\*/", "", "".join(sk["files"].values()), flags=re.DOTALL)
    assert "NRF_PSEL" not in code


@pytest.mark.parametrize(("net", "pin", "signal"), [
    ("UART0_TX", "RXD", "tx"), ("UART0_RX", "TXD", "rx"),
    ("UART0_RTS", "CTS", "rts")])
def test_a_device_that_agrees_with_the_net_name_is_derived(net, pin, signal):
    sk, _ = _skeleton(_nrf(net, _far("U2", "Interface_USB", pin, net)), True)
    (d,) = sk["derived"]
    assert (d["signal"], d["dts"]) == (signal, f"NRF_PSEL(UART_{signal.upper()}, 0, 6)")


def test_a_header_beside_the_device_does_not_veto_it():
    sk, _ = _skeleton(_nrf("UART0_TX", _far("U2", "Interface_USB", "RXD"),
                           _far("J1", "Connector_Generic", "TX")), True)
    assert [d["signal"] for d in sk["derived"]] == ["tx"]


def _stm(net: str, functions: list[str], *far) -> tuple[dict, dict, PF.PinFunctionTable]:
    pm = PM.build_pin_map(netlist([
        part("U1", "STM32L451CEUx", "MCU_ST_STM32L4", {"42": io("PB6", net)}), *far]))
    table = PF.PinFunctionTable("symbol_alternates", "test", "test", [
        {"number": "42", "name": "PB6", "functions": functions}])
    return pm["mcus"][0], pm, table


@pytest.mark.parametrize(("net", "label", "functions", "resolved"), [
    ("MCU_UART_TX", "RXD", ["USART1_TX", "I2C1_SCL"], "USART1_TX"),
    ("MCU_UART_RX", "TX", ["USART1_RX"], "USART1_RX")])
def test_a_header_label_counts_when_net_name_and_pin_agree(net, label, functions, resolved):
    mcu, pm, table = _stm(net, functions, _far("J1", "Connector_Generic", label, net))
    check = MUX.check_mcu(mcu, pm, table)
    (row,) = check["pins"]
    assert (row["status"], row["resolved"]) == ("ok", resolved)
    assert "connector label (J1.1 is named" in row["basis"] and check["warnings"] == []
    sk = Z.zephyr_skeleton(mcu, pm, "brd", table=table)
    assert [d["function"] for d in sk["derived"]] == [resolved] and sk["warnings"] == []


@pytest.mark.parametrize(("label", "functions", "says"), [
    ("TX", ["USART1_TX"], "makes this end RX"),                    # the label disagrees
    ("RXD", ["USART1_RX"], "the pin can only be USART1_RX"),       # the pin disagrees
    ("RXD", ["USART1_TX", "UART4_RX"], "the pin can carry either"),
    ("RXD", ["I2C1_SCL"], "the pin can carry neither"),
])
def test_a_header_label_that_not_all_agree_with_is_warned_about(label, functions, says):
    mcu, pm, table = _stm("MCU_UART_TX", functions,
                          _far("J1", "Connector_Generic", label, "MCU_UART_TX"))
    check = MUX.check_mcu(mcu, pm, table)
    assert check["pins"][0]["status"] != "ok"
    (warning,) = check["warnings"]
    assert warning.startswith("U1 pin 42 PB6, net MCU_UART_TX") and says in warning
    sk = Z.zephyr_skeleton(mcu, pm, "brd", table=table)
    assert sk["derived"] == [] and sk["warnings"] == [warning]
    assert group_pins(mcu, pm, table, None)["warnings"] == [warning]
    assert PM._warned([sk]) == {"warnings": [warning]} and PM._warned([{}]) == {}


@pytest.mark.parametrize("table", [False, True], ids=["no_table", "nordic_table"])
def test_an_nrf_header_label_is_always_warned_about(table):
    sk, _ = _skeleton(_nrf("UART0_TX", _far("J1", "Connector_Generic", "RXD")), table)
    assert sk["derived"] == []
    (warning,) = sk["warnings"]
    assert "the pin can carry either" in warning


def test_an_unlabelled_header_pin_is_a_todo_without_a_warning():
    sk, _ = _skeleton(_nrf("UART0_TX", _far("J1", "Connector_Generic", "Pin_1")), True)
    assert sk["derived"] == [] and len(sk["todo"]) == 1 and sk["warnings"] == []


def test_a_header_on_the_net_does_not_hide_the_device_past_a_resistor():
    sk, _ = _skeleton(_nrf("UART0_TX", _far("J1", "Connector_Generic", "TX"),
                           part("R1", "22", "Device", {"1": ("", "passive", "UART0_TX"),
                                                       "2": ("", "passive", "far")}),
                           _far("U2", "Interface_USB", "RXD", "far")), True)
    assert [d["signal"] for d in sk["derived"]] == ["tx"] and sk["warnings"] == []


@pytest.mark.parametrize("lib", ["Connector_Generic", "MyParts"])
def test_a_connector_past_a_series_resistor_is_still_a_connector(lib):
    nl = _nrf("UART0_TX", part("R1", "22", "Device", {
        "1": ("", "passive", "UART0_TX"), "2": ("", "passive", "far")}),
        _far("J1" if lib == "MyParts" else "K7", lib, "RX", "far"))
    sk, pm = _skeleton(nl, False)
    assert sk["derived"] == [] and "a connector or test point" in sk["todo"][0]["reason"]
    assert ("connectors" in pm["series"]["R1"])


def test_an_unlisted_nrf_keeps_both_readings_beside_the_instance_note():
    nl = _nrf("UART0_TX", _far("J1", "Connector_Generic", "TX"))
    nl["components"]["U1"]["value"] = "nRF52810-QFAA"
    nl["components"]["U1"]["part"] = "nRF52810-QFAA"
    nl["libparts"][("MCU_Nordic", "nRF52810-QFAA")] = nl["libparts"].pop(
        ("MCU_Nordic", "nRF52832-QFAA"))
    (todo,) = _skeleton(nl, True)[0]["todo"]
    assert "NRF_PSEL(UART_RX, 0, 6) if" in todo["reason"]
    assert "was not checked" in todo["reason"]


def test_check_pinmux_does_not_pass_a_name_the_far_end_contradicts():
    _, pm = _skeleton(_nrf("UART0_TX", _far("U2", "Interface_USB", "TXD")), True)
    (mcu,) = pm["mcus"]
    row = MUX.check_mcu(mcu, pm, PF.nordic_table(mcu))["pins"][0]
    assert row["status"] == "undetermined" and "resolved" not in row
    assert "UART0_TX or UART0_RX" in row["reason"]


def test_a_pin_that_can_carry_one_direction_settles_a_disagreement():
    """RP2040 GPIO0 is UART0 TX, never RX: with the modem's RXD on it the net
    name is the modem's. The same net on an ESP32 pin (any signal) is open."""
    pm = PM.build_pin_map(rp2040(), ref="U1")
    rows = {r["name"]: r for r in MUX.check_mcu(
        pm["mcus"][0], pm, builtin_table(pm["mcus"][0]))["pins"]}
    assert (rows["GPIO0"]["net"], rows["GPIO0"]["resolved"]) == ("MODEM_UART_RX", "UART0_TX")
    nl = esp32()
    nl["nets"]["UART1_RX"], nl["nets"]["UART1_TX"] = (
        nl["nets"].pop("UART1_TX"), nl["nets"].pop("UART1_RX"))
    pm = PM.build_pin_map(nl, ref="U1")
    sk = Z.zephyr_skeleton(pm["mcus"][0], pm, "brd")
    (reason,) = [t["reason"] for t in sk["todo"] if t["name"] == "IO32"]
    assert "UART1_RX" in reason and "UART1_TX" in reason


def test_is_connector():
    assert all(is_connector(r) for r in ("J1", "TP12", "CN3", "P2", "JP1"))
    assert is_connector("K1", "Connector:TestPoint") and is_connector("K1", "my:Conn_01x04")
    assert not any(is_connector(r, "Interface_USB:CP2102N") for r in ("U1", "PS1", "IC2"))


# --------------------------------------------------------------------------
# strap levels
# --------------------------------------------------------------------------

def test_a_strap_level_comes_only_from_a_net_with_a_power_pin():
    sdo = [{"num": "5", "name": "SDO"}]
    got = i2c_address("BME280", sdo, {"5": "VDD_EN"}, power=frozenset({"+3V3"}))
    assert got["address"] is None and got["candidates"] == [0x76, 0x77]
    assert "VDD_EN, named like a supply but with no power pin" in got["basis"]
    assert i2c_address("BME280", sdo, {"5": "GND_SENSE"})["address"] is None
    nl = {"nets": {"VDD_EN": [{"pintype": "bidirectional"}, {"pintype": "input"}],
                   "+3V3": [{"pintype": "passive"}, {"pintype": "power_in"}],
                   "VOUT": [{"pintype": "power_out+no_connect"}]}}
    assert power_nets(nl) == {"+3V3", "VOUT"}


# --------------------------------------------------------------------------
# EEPROMs
# --------------------------------------------------------------------------

_POWER = frozenset({"GND", "+3V3"})


def _rom(value: str, levels: str, prefix: str = "A") -> dict | None:
    pins = [{"num": str(i + 1), "name": f"{prefix}{i}"} for i in range(3)]
    nets = {str(i + 1): "+3V3" if c == "1" else "GND" for i, c in enumerate(levels)}
    return i2c_address(value, pins, nets, power=_POWER)


@pytest.mark.parametrize(("value", "levels", "address", "model"), [
    # levels are A0 A1 A2. Microchip up to 16 Kbit: no strap is listened to
    ("24LC01B", "111", 0x50, "24c01"), ("24LC02B", "101", 0x50, "24c02"),
    ("24LC04B", "111", 0x50, "24c04"), ("24LC16B", "111", 0x50, "24c16"),
    ("24AA02E48", "111", 0x50, "24c02"), ("24AA025E48", "111", 0x57, "24c02"),
    ("24LC32A", "100", 0x51, "24c32"), ("24LC256-I/SN", "111", 0x57, "24c256"),
    ("24LC1025", "101", 0x51, "24c1025"), ("24LC1026", "111", 0x56, "24c1024"),
    # Atmel, ST, onsemi: the bits the density needs are not straps
    ("AT24C02C", "111", 0x57, "24c02"), ("AT24C04", "111", 0x56, "24c04"),
    ("CAT24C08", "111", 0x54, "24c08"), ("AT24C16", "111", 0x50, "24c16"),
    ("AT24C256C", "111", 0x57, "24c256"), ("AT24C512", "110", 0x53, "24c512"),
    ("AT24CM01", "111", 0x56, "24c1024"), ("M24M02", "111", 0x54, "24c2048"),
    ("CAT24M01", "010", 0x52, "24c1024"),
])
def test_eeprom_address_and_model_by_maker_and_density(value, levels, address, model):
    got = _rom(value, levels)
    assert (got["address"], got["compatible"]) == (address, f"atmel,{model}"), got


def test_st_names_its_strap_pins_e():
    assert _rom("M24C64-RMN6TP", "110", "E")["address"] == 0x53
    assert _rom("M24256-BW", "001", "E")["address"] == 0x54


@pytest.mark.parametrize(("value", "levels", "candidates"), [
    ("AT24C512", "001", [0x50, 0x54]),            # A2: later versions only
    ("24LC256-I/MS", "100", [0x50, 0x51]),        # A0: not in the MSOP
    ("24LC1025", "000", [0x50]),                  # A2 low: the part does not work
])
def test_eeprom_strap_the_part_number_does_not_settle(value, levels, candidates):
    got = _rom(value, levels)
    assert got["address"] is None and got["candidates"] == candidates


@pytest.mark.parametrize("text", [
    "24LC65", "24C02", "AT24CS02", "AT24MAC402", "24FC256", "M24LR64E", "X24LC02", "LM358"])
def test_a_number_that_does_not_decode_has_no_entry(text):
    assert eeprom_entry(text) is None


@pytest.mark.parametrize(("value", "strap", "node"), [
    ("24LC16B", "+3V3", "24lc16b@50"), ("24LC256", "+3V3", "24lc256@57"),
    ("M24C64", "GND", "m24c64@50"), ("24LC256", "VDD_EN", None),
    ("BME280", "VDD_EN", None), ("AT24CS02", "GND", None)])
def test_overlay_writes_a_node_only_where_the_address_is_decided(value, strap, node):
    names = {"BME280": ["SDO"], "M24C64": ["E0", "E1", "E2"]}.get(value, ["A0", "A1", "A2"])
    nl = netlist([
        part("U1", "RP2040", "MCU_RaspberryPi", {
            "6": io("GPIO4", "ROM_I2C_SDA"), "7": io("GPIO5", "ROM_I2C_SCL"),
            "8": io("GPIO6", "VDD_EN"), "1": ("IOVDD", "power_in", "+3V3"),
            "57": ("GND", "power_in", "GND")}),
        part("U2", value, "Memory_EEPROM", {
            **{str(i + 1): (n, "input", strap) for i, n in enumerate(names)},
            "15": io("SDA", "ROM_I2C_SDA"), "16": ("SCL", "input", "ROM_I2C_SCL"),
            "18": ("VCC", "power_in", "+3V3"), "14": ("GND", "power_in", "GND")})])
    pm = PM.build_pin_map(nl)
    (mcu,) = pm["mcus"]
    g = group_pins(mcu, pm, builtin_table(mcu), None)
    g.update(ref="U1", value="RP2040", family=mcu["family"], lib_id=mcu["lib_id"])
    text, rep = pin_map_dts.linux_dts("demo", g, nl, set(pm["mcu_refs"]))
    (bus,) = [b for b in rep["buses"] if b["kind"] == "i2c"]
    code = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    if node is None:
        assert bus["devices"] == [] and bus["not_written"][0]["ref"] == "U2"
        assert "reg =" not in code
    else:
        assert [d["node"] for d in bus["devices"]] == [node] and f"{node} {{" in code
        assert f"reg = <0x{node.split('@')[1]}>;" in code
    check = pin_map_dts.dtc_check(text)
    assert check["ran"] is HAVE_DTC
    if HAVE_DTC:
        assert check["ok"] and check["stderr"] == "", check
