"""SR-2597 — the Zephyr board skeleton, completed from the pin's function table.

What the issue and its brief ask for, as tests:

* ``solar_charger`` (temp COPY): the derived count rises from 0, every derived
  line is one of the STM32L451 symbol's own ``(alternate …)`` entries, the
  basis says "symbol alternate", and the LPUART pair (crossed until SR-2618
  fixed it) is a TODO without a mismatch: its far end is an unnamed header;
* two matching alternates stay a TODO that names both; one is derived;
* a symbol with no alternates behaves as SR-2585 did;
* a UART's far end is read through ONE series resistor / ferrite bead, and
  through nothing else;
* the skeleton and ``check_pinmux`` agree: a derived pin is ``ok`` there;
* node names, include paths and SoC symbols are READ from a Zephyr tree when
  one is given (here a miniature tree built in ``tmp_path`` with the real
  spellings), and marked unchecked / TODO when not;
* the F103 and nRF52832 fixtures keep or improve their output.

No test here asserts an absolute ERC count, and none needs a Zephyr install:
``test_generated_dts_compiles_against_a_real_zephyr`` runs only when
``KICAD_MCP_ZEPHYR_BASE`` points at a workspace.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.firmware import pin_functions as PF
from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import pinmux as MX
from kicad_mcp.firmware import series_walk as SW
from kicad_mcp.firmware import zephyr as Z
from kicad_mcp.firmware import zephyr_board as ZB
from kicad_mcp.firmware import zephyr_vendor as ZV

DATA = Path(__file__).parent / "datasets" / "pin_map_2585"
REPO = Path(__file__).resolve().parents[2]
NRF = DATA / "nrf52832_uart_i2c.kicad_sch"
STM = DATA / "stm32f103_usart_i2c.kicad_sch"

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    """A dev box with ``$ZEPHYR_BASE`` set must not change what is asserted."""
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)
    monkeypatch.delenv("ZEPHYR_MODULES", raising=False)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _comp(value, lib, part):
    return {"value": value, "lib": lib, "part": part, "description": "", "keywords": ""}


_R = ("22", "Device", "R", [("1", "", "passive"), ("2", "", "passive")])
_FB = ("600R", "Device", "FerriteBead", [("1", "", "passive"), ("2", "", "passive")])
_C = ("100n", "Device", "C", [("1", "", "passive"), ("2", "", "passive")])
_BRIDGE = ("CP2102N", "Interface_USB", "CP2102N",
           [("20", "RXD", "input"), ("21", "TXD", "output")])
_HEADER = ("Conn_01x04", "Connector_Generic", "Conn_01x04",
           [(str(i), f"Pin_{i}", "passive") for i in range(1, 5)])

# pads of an STM32L451 LQFP48, with the serial functions ST lists on them
_L451 = {"30": ("PA9", ["I2C1_SCL", "USART1_TX", "TIM1_CH2"]),
         "31": ("PA10", ["I2C1_SDA", "USART1_RX", "TIM1_CH3"]),
         "21": ("PB10", ["LPUART1_RX", "USART3_TX", "I2C2_SCL", "SPI2_SCK"]),
         "22": ("PB11", ["LPUART1_TX", "USART3_RX", "I2C2_SDA"]),
         "42": ("PB6", ["I2C1_SCL", "USART1_TX"]),
         "43": ("PB7", ["I2C1_SDA", "USART1_RX", "UART4_CTS"]),
         "26": ("PB13", ["SPI2_SCK", "I2C2_SCL", "LPUART1_CTS"]),
         "25": ("PB12", ["SPI2_NSS"]),
         "28": ("PB15", ["SPI2_MOSI"])}


def _netlist(nets, extra=None, part="STM32L451CETx", lib="MCU_ST_STM32L4",
             value="STM32L451CET6", pins=None):
    """A hand-written netlist in ``parse_netlist_xml``'s shape; ``nets`` is
    ``{name: ["U1.30", "R1.1"]}``. Parts that share a symbol get their own
    libpart key so each keeps its own pin list."""
    pins = pins or [(n, name, "bidirectional") for n, (name, _f) in _L451.items()]
    comps = {"U1": _comp(value, lib, part)}
    libparts = {(lib, part): [{"num": n, "name": nm, "type": t} for n, nm, t in pins]}
    for ref, (v, plib, ppart, ppins) in (extra or {}).items():
        comps[ref] = _comp(v, plib, ppart)
        libparts[(plib, ppart)] = [{"num": n, "name": nm, "type": t} for n, nm, t in ppins]
    out = {name: [{"ref": n.split(".")[0], "pin": n.split(".")[1],
                   "pinfunction": "", "pintype": "bidirectional"} for n in nodes]
           for name, nodes in nets.items()}
    return {"components": comps, "libparts": libparts, "nets": out}


def _table(functions=None, kind="kicad_symbol_alternates"):
    functions = functions or {n: f for n, (_name, f) in _L451.items()}
    names = {n: name for n, (name, _f) in _L451.items()}
    return PF.PinFunctionTable(
        kind=kind, origin="test", detail="hand-written for the test",
        entries=[{"number": n, "name": names[n], "functions": list(f)}
                 for n, f in functions.items()], by_number=True)


def _skeleton(netlist, table=None, tree=None, board="brd"):
    pm = PM.build_pin_map(netlist, ref="U1")
    sk = Z.zephyr_skeleton(pm["mcus"][0], pm, board=board, table=table, tree=tree)
    check = MX.check_mcu(pm["mcus"][0], pm, table) if table is not None else None
    return sk, check


def _by_name(rows):
    return {r["name"]: r for r in rows}


def _mini_zephyr(root: Path) -> Path:
    """A miniature west workspace holding exactly the files the vendor reader
    opens, with the spellings a real Zephyr 4.4 / hal_stm32 has."""
    z = root / "zephyr"
    for rel, text in {
        "VERSION": "VERSION_MAJOR = 4\nVERSION_MINOR = 4\nPATCHLEVEL = 0\nEXTRAVERSION =\n",
        "dts/arm/st/l4/stm32l451Xe.dtsi": "/* l451 512K */\n",
        "dts/arm/st/f1/stm32f103X8.dtsi": "/* f103 64K */\n",
        "dts/arm/nordic/nrf52832_qfaa.dtsi": "/* nrf52832 qfaa */\n",
        "soc/st/stm32/stm32l4x/Kconfig.soc":
            "config SOC_STM32L451XX\n\tbool\n\nconfig SOC_STM32L452XX\n\tbool\n",
        "soc/st/stm32/stm32f1x/Kconfig.soc":
            "config SOC_STM32F103X8\n\tbool\n\nconfig SOC_STM32F103XB\n\tbool\n",
        "soc/st/stm32/soc.yml":
            "family:\n- name: stm32\n  series:\n  - name: stm32l4x\n    socs:\n"
            "    - name: stm32l451xx\n  - name: stm32f1x\n    socs:\n"
            "    - name: stm32f103xb\n    - name: stm32f103xe\n",
        "soc/nordic/nrf52/Kconfig.soc": "config SOC_NRF52832_QFAA\n\tbool\n",
        "soc/nordic/soc.yml": "family:\n- name: nordic_nrf\n  socs:\n  - name: nrf52832\n",
    }.items():
        (z / rel).parent.mkdir(parents=True, exist_ok=True)
        (z / rel).write_text(text)

    def nodes(*names):
        return "&pinctrl {\n" + "".join(
            f"\t/omit-if-no-ref/ {n}: {n} {{\n\t\tpinmux = <0>;\n\t}};\n" for n in names
        ) + "};\n"

    hal = root / "modules" / "hal" / "stm32" / "dts" / "st"
    for rel, text in {
        "l4/stm32l451cetx-pinctrl.dtsi": nodes(
            "analog_pa9", "i2c1_scl_pa9", "i2c1_sda_pa10", "usart1_tx_pa9",
            "usart1_rx_pa10", "spi2_sck_pb13", "lpuart1_rx_pb10", "lpuart1_tx_pb11",
            "usart1_tx_pb6", "usart1_rx_pb7"),
        "l4/stm32l451c(c-e)ux-pinctrl.dtsi": nodes("i2c1_scl_pa9"),
        "f1/stm32f103c(8-b)tx-pinctrl.dtsi": nodes(
            "usart1_tx_pa9", "usart1_rx_pa10", "usart2_tx_pa2", "i2c1_scl_pb6",
            "i2c1_sda_pb7", "i2c1_scl_remap1_pb8", "spi1_sck_master_pa5",
            "spi1_sck_slave_pa5"),
        "f1/stm32f103c(4-6)tx-pinctrl.dtsi": nodes("usart1_tx_pa9"),
    }.items():
        (hal / rel).parent.mkdir(parents=True, exist_ok=True)
        (hal / rel).write_text(text)
    return z


@pytest.fixture
def solar(tmp_path):
    proj = tmp_path / "solar_charger"
    shutil.copytree(REPO / "solar_charger", proj,
                    ignore=shutil.ignore_patterns("*.zip", "Gerber*", "*.pdf",
                                                  "Components", "*.kicad_pcb"))
    return proj


# --------------------------------------------------------------------------
# acceptance — solar_charger
# --------------------------------------------------------------------------

@needs_cli
def test_solar_charger_derives_i2c1_and_spi2_from_the_symbol_alternates(solar, tmp_path):
    out = tmp_path / "out"
    res = PM.export_pin_map(solar, format="zephyr", out_dir=out)
    (sk,) = res["mcus"]
    got = {(d["name"], d["net"], d["function"], d["dts"]) for d in sk["derived"]}
    assert got == {
        ("PA9", "BQ25622_I2C_SCL", "I2C1_SCL", "&i2c1_scl_pa9"),
        ("PA10", "BQ25622_I2C_SDA", "I2C1_SDA", "&i2c1_sda_pa10"),
        ("PB13", "DISPLAY_SPI_CLK", "SPI2_SCK", "&spi2_sck_pb13")}
    # ... each one an entry of the STM32L451 symbol's own list for THAT pin,
    # read independently of the skeleton
    (slot,) = PF.symbol_alternates(solar / "solar_charger.kicad_sch", ref="U1").values()
    alternates = {p["number"]: p["functions"] for p in slot["pins"]}
    for d in sk["derived"]:
        assert d["function"] in alternates[d["pin"]], d
        assert "symbol alternate" in d["basis"] and d["source"] == "kicad_symbol_alternates"
        # the instance is READ: the pin lists exactly one function of that
        # peripheral kind and signal
        same = [f for f in alternates[d["pin"]]
                if (s := Z.net_signal(f)) and s["signal"] == d["signal"]
                and s["kind"] == Z.net_signal(d["function"])["kind"]]
        assert same == [d["function"]], (d["name"], same)
    dts = sk["dts"]
    assert "&i2c1 {\n\tpinctrl-0 = <&i2c1_scl_pa9 &i2c1_sda_pa10>;" in dts
    assert "&spi2 {\n\tpinctrl-0 = <&spi2_sck_pb13>;" in dts
    assert dts.count('status = "okay";') == 2
    assert "U3 (BQ25622RYKR)" in dts                    # who is on the I2C nets
    # the bus's other pins are TODOs INSIDE the node, not guesses
    spi = dts[dts.index("&spi2 {"):dts.index("&i2c1 {")]
    assert "TODO: cs-gpios = <&gpiob 12 FLAGS>;" in spi and "DISPLAY_SPI_DATA" in spi
    assert "spi2_mosi" not in dts

    todo = _by_name(sk["todo"])
    # #710: 7 plain lines have their active level read off the sheet; were TODOs
    assert (len(sk["derived"]), len(sk["gpio"]), len(sk["todo"])) == (3, 7, 24)
    # SR-2618 (fixed): MCU_LPUART_TX used to sit on PB10 (LPUART1_RX). Each pad
    # now carries its net's function, so the reason states no mismatch; it is
    # still a TODO because the far end (J8, past a 22R) names nothing.
    for pad, net, can in (("PB10", "MCU_LPUART_RX", "LPUART1_RX"),
                          ("PB11", "MCU_LPUART_TX", "LPUART1_TX")):
        assert pad not in {d["name"] for d in sk["derived"]}
        assert todo[pad]["net"].endswith("/" + net)
        assert todo[pad]["candidates"] == [can]
        assert f"The pin can be {can};" in todo[pad]["reason"]
        assert "NOT" not in todo[pad]["reason"]
    assert "lpuart1" not in dts and "&usart1" not in dts
    # the series resistor WAS walked: it ends on a header pin that names nothing
    assert "past R34 (22) the net reaches J8.5 (Pin_5)" in todo["PB6"]["reason"]
    assert todo["PB6"]["candidates"] == ["USART1_TX"]
    assert "'DATA' is not a signal" in todo["PB15"]["reason"]
    assert "cs-gpios" in todo["PB12"]["reason"]

    # the file set is a board directory; out_dir is a BOARD_ROOT
    names = {Path(w).relative_to(out).as_posix() for w in res["written"]}
    assert names == {f"boards/solar_charger/{n}" for n in (
        "solar_charger.dts", "solar_charger_defconfig", "board.yml",
        "Kconfig.solar_charger")} == set(sk["files"])
    assert (out / sk["file"]).read_text() == dts
    assert "config BOARD_SOLAR_CHARGER" in sk["files"]["boards/solar_charger/Kconfig.solar_charger"]
    assert "CONFIG_GPIO=y" in sk["files"]["boards/solar_charger/solar_charger_defconfig"]
    # no workspace given: what cannot be spelled by rule is a TODO, and says so
    assert res["zephyr_tree"] is None and not any(d["node_checked"] for d in sk["derived"])
    assert "#include <st/l4/stm32l451Xe.dtsi>" in dts and "not checked" in dts
    assert sk["soc"]["pinctrl_dtsi"]["value"] is None
    assert "SOC_STM32L451XE or SOC_STM32L451XX" in sk["soc"]["kconfig_soc"]["todo"]
    # the oscillator pins are a fact of the sheet, handed to whoever picks the clock
    assert "PH0 (RCC_OSC_IN)  no_connect" in dts
    assert dts.count("/*") == dts.count("*/")


@needs_cli
@pytest.mark.parametrize("which", ["solar", "stm", "nrf"])
def test_a_derived_pin_is_ok_in_check_pinmux(which, solar):
    project = {"solar": solar, "stm": STM, "nrf": NRF}[which]
    (sk,) = PM.export_pin_map(project, format="zephyr")["mcus"]
    (mcu,) = MX.check_pinmux(project)["mcus"]
    rows = {r["pin"]: r for r in mcu["pins"]}
    assert sk["derived"], which
    assert sk["pinmux"] == mcu["summary"]
    for d in sk["derived"]:
        assert rows[d["pin"]]["status"] == "ok", d
        if sk["family"] == "stm32":
            assert d["function"] in rows[d["pin"]]["resolved"].split("/")
    # and nothing check_pinmux rejects or cannot decide is written as devicetree
    bad = {r["pin"] for r in mcu["pins"] if r["status"] in ("violation", "undetermined")}
    assert not bad & {d["pin"] for d in sk["derived"]}
    assert bad <= {t["pin"] for t in sk["todo"]}


@needs_cli
def test_the_f103_and_nrf_fixtures_keep_or_improve():
    (stm,) = PM.export_pin_map(STM, format="zephyr")["mcus"]
    got = {(d["name"], d["dts"]) for d in stm["derived"]}
    # SR-2585 had the first four and a `usart2 or uart2` TODO; the alternates settle it
    assert got == {("PA9", "&usart1_tx_pa9"), ("PA10", "&usart1_rx_pa10"),
                   ("PB6", "&i2c1_scl_pb6"), ("PB7", "&i2c1_sda_pb7"),
                   ("PA2", "&usart2_tx_pa2")}
    # ... and SR-2585's `&spi1_sck_pa5` is gone: hal_stm32 has no such node on F1
    spi = _by_name(stm["todo"])["PA5"]["reason"]
    assert "spi1_sck_master_pa5 or spi1_sck_slave_pa5" in spi
    assert "spi1_sck_pa5" not in stm["dts"].replace("spi1_sck_master_pa5", "")
    (nrf,) = PM.export_pin_map(NRF, format="zephyr")["mcus"]
    assert {(d["peripheral"], d["signal"], d["name"]) for d in nrf["derived"]} == {
        ("uart0", "tx", "P0.06"), ("uart0", "rx", "P0.08"),
        ("i2c0", "scl", "P0.27"), ("i2c0", "sda", "P0.26")}
    assert nrf["soc"]["soc_dtsi"]["value"] == "nordic/nrf52832_qfaa.dtsi"
    assert "select SOC_NRF52832_QFAA" in nrf["files"][
        "boards/nrf52832_uart_i2c/Kconfig.nrf52832_uart_i2c"]
    assert "CONFIG_SERIAL=y" in nrf["files"][
        "boards/nrf52832_uart_i2c/nrf52832_uart_i2c_defconfig"]


# --------------------------------------------------------------------------
# the rule: one candidate is derived, two are a TODO naming both
# --------------------------------------------------------------------------

def test_one_matching_function_is_derived_with_its_evidence():
    nl = _netlist({"CHG_I2C_SCL": ["U1.30", "U3.1"], "CHG_I2C_SDA": ["U1.31", "U3.2"]})
    sk, check = _skeleton(nl, _table())
    assert [(d["peripheral"], d["signal"], d["dts"]) for d in sk["derived"]] == [
        ("i2c1", "scl", "&i2c1_scl_pa9"), ("i2c1", "sda", "&i2c1_sda_pa10")]
    assert all("symbol alternate I2C1_" in d["basis"] for d in sk["derived"])
    assert check["summary"]["ok"] == 2
    assert sk["pin_functions"]["kind"] == "kicad_symbol_alternates"


def test_two_matching_functions_are_a_todo_that_names_both():
    functions = {n: f for n, (_name, f) in _L451.items()}
    functions["30"] = ["I2C1_SCL", "I2C3_SCL"]
    nl = _netlist({"CHG_I2C_SCL": ["U1.30", "U3.1"]})
    sk, check = _skeleton(nl, _table(functions))
    assert sk["derived"] == [] and "&i2c" not in sk["dts"]
    (t,) = sk["todo"]
    assert "I2C1_SCL, I2C3_SCL" in t["reason"] and t["candidates"] == ["I2C1_SCL", "I2C3_SCL"]
    assert "I2C1_SCL, I2C3_SCL" in sk["dts"]            # on the page, not only in the row
    assert check["pins"][0]["status"] == "ok" and "resolved" not in check["pins"][0]


def test_a_bus_partner_with_one_instance_decides_the_other():
    functions = {n: f for n, (_name, f) in _L451.items()}
    functions["30"] = ["I2C1_SCL", "I2C3_SCL"]          # PA9: two candidates
    nl = _netlist({"CHG_I2C_SCL": ["U1.30", "U3.1"], "CHG_I2C_SDA": ["U1.31", "U3.2"]})
    sk, _ = _skeleton(nl, _table(functions))
    assert [d["dts"] for d in sk["derived"]] == ["&i2c1_scl_pa9", "&i2c1_sda_pa10"]
    assert "only one the whole bus shares" in sk["derived"][0]["basis"]


def test_a_function_the_pin_lacks_is_a_todo_quoting_check_pinmux():
    nl = _netlist({"USART1_TX": ["U1.26", "U2.20"]}, extra={"U2": _BRIDGE})   # PB13
    sk, check = _skeleton(nl, _table())
    assert sk["derived"] == [] and "&usart1" not in sk["dts"]
    assert check["pins"][0]["status"] == "violation"
    assert "check_pinmux violation (function_unavailable)" in sk["todo"][0]["reason"]


def test_a_timer_function_that_is_not_a_channel_is_reported_not_written():
    # SR-2639 writes TIMn_CHm as PWM (tests/test_zephyr_periph_2639.py); an
    # external trigger input is still only reported
    functions = {n: f for n, (_name, f) in _L451.items()}
    functions["30"] = ["I2C1_SCL", "USART1_TX", "TIM1_ETR"]
    nl = _netlist({"TIM1_ETR": ["U1.30", "Q1.1"]})
    sk, _ = _skeleton(nl, _table(functions))
    assert sk["derived"] == []
    assert "the pin carries TIM1_ETR, which is not a PWM output" in sk["todo"][0]["reason"]


def test_a_symbol_with_no_alternates_behaves_as_2585_did(monkeypatch, tmp_path):
    nl = _netlist({"CHG_I2C_SCL": ["U1.30", "U3.1"], "I2C1_SDA": ["U1.31", "U3.2"]})
    sch = tmp_path / "custom.kicad_sch"
    sch.write_text("(kicad_sch)")                       # no lib_symbols, no alternates
    monkeypatch.setattr(PM, "load_netlist", lambda _sch, cli=None: nl)
    (sk,) = PM.export_pin_map(sch, format="zephyr")["mcus"]
    assert sk["pin_functions"] is None and sk["pinmux"] is None
    assert "carries no (alternate …) function list" in sk["pin_functions_missing"]
    # the numbered net is derived from its name alone, exactly as before
    assert [(d["name"], d["dts"], d["basis"]) for d in sk["derived"]] == [
        ("PA10", "&i2c1_sda_pa10", "net name 'I2C1_SDA'")]
    reason = _by_name(sk["todo"])["PA9"]["reason"]
    assert "does not number the instance" in reason and "pin_data" in reason
    assert "the net name only: this symbol lists no alternate" in sk["dts"]


def test_pin_data_supplies_the_table_and_a_stray_or_refused_file_is_an_error(
        monkeypatch, tmp_path):
    nl = _netlist({"CHG_I2C_SCL": ["U1.30", "U3.1"]})
    sch = tmp_path / "custom.kicad_sch"
    sch.write_text("(kicad_sch)")
    monkeypatch.setattr(PM, "load_netlist", lambda _sch, cli=None: nl)
    table = tmp_path / "l451.json"
    table.write_text(PF.table_json(_table(kind="pin_function_table")))
    (sk,) = PM.export_pin_map(sch, format="zephyr", pin_data={"U1": table})["mcus"]
    assert [d["dts"] for d in sk["derived"]] == ["&i2c1_scl_pa9"]
    assert "pin-function table I2C1_SCL on PA9" in sk["derived"][0]["basis"]
    with pytest.raises(PM.PinMapError, match="pin_data names U9"):
        PM.export_pin_map(sch, format="zephyr", pin_data={"U9": table})
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    with pytest.raises(PM.PinMapError, match="U1: pin_data file refused"):
        PM.export_pin_map(sch, format="zephyr", pin_data={"U1": bad})


# --------------------------------------------------------------------------
# a UART's far end, through one series part
# --------------------------------------------------------------------------

def _uart_through(part, ref):
    return _netlist({
        "MCU_UART_TX": ["U1.42", f"{ref}.1"],               # PB6
        f"Net-({ref}-Pad2)": [f"{ref}.2", "U2.20"],          # ... bridge RXD
        "MCU_UART_RX": ["U1.43", "U2.21"],                   # PB7 <- bridge TXD, direct
    }, extra={ref: part, "U2": _BRIDGE})


@pytest.mark.parametrize("part, ref, word", [(_R, "R34", "resistor"),
                                             (_FB, "FB1", "ferrite")])
def test_uart_direction_is_read_through_one_series_part(part, ref, word):
    nl = _uart_through(part, ref)
    pm = PM.build_pin_map(nl, ref="U1")
    hop = pm["series"][ref]["through"]["1"]
    assert pm["series"][ref]["kind"] == word
    assert hop == {"other": "2", "net": f"Net-({ref}-Pad2)",
                   "pins": [{"pin": "U2.20", "name": "RXD"}]}
    sk, check = _skeleton(nl, _table())
    assert [d["dts"] for d in sk["derived"]] == ["&usart1_tx_pb6", "&usart1_rx_pb7"]
    tx = sk["derived"][0]
    assert f"U2.20 is named RXD, through {word} {ref} ({part[0]})" in tx["basis"]
    # check_pinmux reads the same far end: the two tools share the reader
    assert [r["status"] for r in check["pins"]] == ["ok", "ok"]
    assert check["pins"][0]["resolved"] == "USART1_TX"


def test_the_walk_stops_at_a_capacitor_and_at_a_second_hop():
    cap = _uart_through(_C, "C7")
    sk, _ = _skeleton(cap, _table())
    assert "PB6" not in {d["name"] for d in sk["derived"]}
    assert PM.build_pin_map(cap, ref="U1")["series"] == {}
    two = _netlist({
        "MCU_UART_TX": ["U1.42", "R1.1"], "mid": ["R1.2", "R2.1"],
        "far": ["R2.2", "U2.20"]}, extra={"R1": _R, "R2": _R, "U2": _BRIDGE})
    sk, check = _skeleton(two, _table())
    assert sk["derived"] == [] and check["pins"][0]["status"] == "undetermined"
    reason = sk["todo"][0]["reason"]
    assert "past R1 (22) the net reaches R2.1 (unnamed)" in reason
    assert reason == check["pins"][0]["reason"]


def test_a_pin_on_the_net_itself_outranks_the_walk():
    # the net reaches a TXD directly AND, past a resistor, an RXD: the direct
    # pin is the evidence, as it was before SR-2597
    nl = _netlist({"DBG_UART_RX": ["U1.43", "U2.21", "R1.1"],
                   "x": ["R1.2", "U4.20"]},
                  extra={"R1": _R, "U2": _BRIDGE,
                         "U4": ("FT230", "Interface_USB", "FT230",
                                [("20", "RXD", "input")])})
    sk, _ = _skeleton(nl, _table())
    (d,) = sk["derived"]
    assert d["dts"] == "&usart1_rx_pb7" and "through" not in d["basis"]


def test_a_named_far_end_makes_the_swapped_lpuart_a_violation_not_a_derivation():
    """SR-2618's pair, with the header replaced by a named bridge: the far end
    says the MCU transmits on PB10, and PB10 is LPUART1_RX."""
    nl = _netlist({
        "MCU_LPUART_TX": ["U1.21", "R36.1"], "j7": ["R36.2", "U2.20"],
        "MCU_LPUART_RX": ["U1.22", "R37.1"], "j8": ["R37.2", "U2.21"]},
        extra={"R36": _R, "R37": ("22", "Device", "R_Small", _R[3]), "U2": _BRIDGE})
    sk, check = _skeleton(nl, _table())
    assert sk["derived"] == [] and "&lpuart1" not in sk["dts"]
    assert {r["status"] for r in check["pins"]} == {"violation"}
    reason = _by_name(sk["todo"])["PB10"]["reason"]
    assert "pin cannot carry LPUART_TX" in reason and "LPUART1_RX" in reason


def test_a_named_far_end_derives_the_fixed_lpuart_pair():
    """SR-2618's pair as the board now has it (TX on PB11, RX on PB10), with the
    header replaced by a named bridge: both pins are derived as LPUART1 and
    ``check_pinmux`` calls them ``ok``."""
    nl = _netlist({
        "MCU_LPUART_TX": ["U1.22", "R36.1"], "j7": ["R36.2", "U2.20"],
        "MCU_LPUART_RX": ["U1.21", "R37.1"], "j8": ["R37.2", "U2.21"]},
        extra={"R36": _R, "R37": ("22", "Device", "R_Small", _R[3]), "U2": _BRIDGE})
    sk, check = _skeleton(nl, _table())
    assert {(d["name"], d["function"]) for d in sk["derived"]} == {
        ("PB11", "LPUART1_TX"), ("PB10", "LPUART1_RX")}
    assert {r["status"] for r in check["pins"]} == {"ok"}
    assert "&lpuart1" in sk["dts"]


def test_series_kind_takes_resistors_and_ferrites_only():
    two = [{"num": "1"}, {"num": "2"}]
    assert SW.series_kind("R12", {"part": "R_Small"}, two) == "resistor"
    assert SW.series_kind("FB3", {"part": "L"}, two) == "ferrite"
    assert SW.series_kind("L2", {"part": "FerriteBead_Small"}, two) == "ferrite"
    for ref, part in (("C1", "C"), ("D1", "D"), ("L1", "L"), ("RN1", "R_Pack04"),
                      ("J1", "Conn_01x02"), ("Q1", "Q_NMOS")):
        assert SW.series_kind(ref, {"part": part}, two) is None, ref
    assert SW.series_kind("R1", {"part": "R_Potentiometer"},
                          [{"num": "1"}, {"num": "2"}, {"num": "3"}]) is None


# --------------------------------------------------------------------------
# the vendor's spellings: read from a Zephyr tree, or marked as not read
# --------------------------------------------------------------------------

def test_stm32_names_are_read_from_the_zephyr_tree(tmp_path):
    tree = ZV.find_tree(_mini_zephyr(tmp_path))
    nl = _netlist({"CHG_I2C_SCL": ["U1.30", "U3.1"], "CHG_I2C_SDA": ["U1.31", "U3.2"],
                   "DISP_SPI_CLK": ["U1.26", "J6.1"]}, value="STM32L451CET6TR")
    sk, _ = _skeleton(nl, _table(), tree=tree, board="plank")
    soc = sk["soc"]
    assert soc["soc_dtsi"]["value"] == "st/l4/stm32l451Xe.dtsi" and soc["soc_dtsi"]["checked"]
    # the package's own file, not the UFQFPN one beside it
    assert soc["pinctrl_dtsi"]["value"] == "st/l4/stm32l451cetx-pinctrl.dtsi"
    assert soc["kconfig_soc"]["value"] == "SOC_STM32L451XX"      # not ...XE
    assert soc["soc_name"]["value"] == "stm32l451xx"
    assert all(d["node_checked"] for d in sk["derived"])
    assert "node i2c1_scl_pa9 in <st/l4/stm32l451cetx-pinctrl.dtsi>" in \
        sk["derived"][0]["node_basis"]
    dts = sk["dts"]
    assert ("/dts-v1/;\n#include <st/l4/stm32l451Xe.dtsi>\n"
            "#include <st/l4/stm32l451cetx-pinctrl.dtsi>\n") in dts
    assert "not checked" not in dts and "Zephyr 4.4.0 at" in dts
    assert "select SOC_STM32L451XX\n" in sk["files"]["boards/plank/Kconfig.plank"]
    assert "    - name: stm32l451xx\n" in sk["files"]["boards/plank/board.yml"]
    assert sk["zephyr_tree"]["version"] == "4.4.0"
    assert sk["zephyr_tree"]["hal_stm32"].endswith("modules/hal/stm32")


def test_a_node_the_pinctrl_file_lacks_is_a_todo(tmp_path):
    tree = ZV.find_tree(_mini_zephyr(tmp_path))
    nl = _netlist({"X_I2C_SCL": ["U1.21", "U3.1"]})          # PB10: I2C2_SCL
    sk, check = _skeleton(nl, _table(), tree=tree)
    assert check["pins"][0]["resolved"] == "I2C2_SCL"        # the pin can
    assert sk["derived"] == []                               # the file has no node
    assert ("<st/l4/stm32l451cetx-pinctrl.dtsi> has no node for I2C2_SCL on PB10"
            in sk["todo"][0]["reason"])


_F103_PINS = [("30", "PA9", "bidirectional"), ("15", "PA5", "bidirectional"),
              ("45", "PB8", "bidirectional")]


def _f103(nets):
    return _netlist(nets, part="STM32F103C8Tx", lib="MCU_ST_STM32F1",
                    value="STM32F103C8T6", pins=_F103_PINS, extra={"U2": _BRIDGE})


def test_f1_remap_and_spi_role_come_from_the_file_never_from_the_rule(tmp_path):
    tree = ZV.find_tree(_mini_zephyr(tmp_path))
    nl = _f103({"USART1_TX": ["U1.30", "U2.20"], "SPI1_SCK": ["U1.15", "J1.1"],
                "I2C1_SCL": ["U1.45", "R1.1"]})
    sk, _ = _skeleton(nl, tree=tree)
    # the grouped file name is found from the C8 part number
    assert sk["soc"]["pinctrl_dtsi"]["value"] == "st/f1/stm32f103c(8-b)tx-pinctrl.dtsi"
    assert sk["soc"]["kconfig_soc"]["value"] == "SOC_STM32F103X8"
    # soc.yml has no x8 entry: a TODO that lists what it does have
    assert sk["soc"]["soc_name"]["value"] is None
    assert "it lists stm32f103xb, stm32f103xe" in sk["soc"]["soc_name"]["todo"]
    assert "# TODO: socs:" in sk["files"]["boards/brd/board.yml"]
    got = {d["name"]: d["dts"] for d in sk["derived"]}
    assert got == {"PA9": "&usart1_tx_pa9", "PB8": "&i2c1_scl_remap1_pb8"}
    reason = _by_name(sk["todo"])["PA5"]["reason"]
    assert "has 2 nodes for SPI1_SCK on PA5: spi1_sck_master_pa5, spi1_sck_slave_pa5" in reason

    bare, _ = _skeleton(nl)                                   # the same, no tree
    got = {d["name"]: (d["dts"], d["node_checked"]) for d in bare["derived"]}
    assert got == {"PA9": ("&usart1_tx_pa9", False), "PB8": ("&i2c1_scl_pb8", False)}
    assert "a remapped pad's node carries _remapN" in bare["derived"][0]["node_basis"]
    assert "NOTE: the pinctrl node names below are spelled by" in bare["dts"]
    assert "spi1_sck_master_pa5 or spi1_sck_slave_pa5" in _by_name(bare["todo"])["PA5"]["reason"]
    assert "(8-b)" in bare["soc"]["pinctrl_dtsi"]["todo"]      # why it is looked up
    assert "#include <st/f1/stm32f103X8.dtsi>" in bare["dts"]
    assert "-pinctrl.dtsi>" not in bare["dts"].split("/ {")[0].replace(
        "<st/f1/…-pinctrl.dtsi>", "")


def test_nrf_soc_lines_follow_nordics_rule_and_an_open_variant_is_a_todo(tmp_path):
    tree = ZV.find_tree(_mini_zephyr(tmp_path))
    full = {"ref": "U1", "value": "nRF52832-QFAA", "lib_id": "MCU_Nordic:nRF52832-QFxx"}
    facts = ZV.nrf_facts(full, tree)
    assert [facts[k]["value"] for k in ("soc_dtsi", "kconfig_soc", "soc_name")] == [
        "nordic/nrf52832_qfaa.dtsi", "SOC_NRF52832_QFAA", "nrf52832"]
    assert all(facts[k]["checked"] for k in ("soc_dtsi", "kconfig_soc", "soc_name"))
    assert not ZV.nrf_facts(full, None)["soc_dtsi"]["checked"]
    other = ZV.nrf_facts({**full, "value": "nRF52832-QFAB"}, tree)   # not in the tree
    assert other["soc_dtsi"]["value"] is None and "does not exist" in other["soc_dtsi"]["todo"]
    open_ = ZV.nrf_facts({"ref": "U1", "value": "nRF52832-QFxx",
                          "lib_id": "MCU_Nordic:nRF52832-QFxx"}, tree)
    assert open_["soc_dtsi"]["value"] is None and "variant" in open_["soc_dtsi"]["todo"]
    module = ZV.nrf_facts({"ref": "U1", "value": "MDBT42Q", "lib_id": "RF_Module:MDBT42Q"}, None)
    assert module["kconfig_soc"]["value"] is None


def test_find_tree_refuses_a_named_path_that_is_not_zephyr_and_ignores_a_stale_env(
        tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="is not a Zephyr checkout"):
        ZV.find_tree(tmp_path)
    monkeypatch.setenv("ZEPHYR_BASE", str(tmp_path / "gone"))
    assert ZV.find_tree() is None
    z = _mini_zephyr(tmp_path)
    monkeypatch.setenv("ZEPHYR_BASE", str(z))
    assert ZV.find_tree().origin == "$ZEPHYR_BASE"
    shutil.rmtree(tmp_path / "modules")                       # zephyr without hal_stm32
    tree = ZV.find_tree(z)
    assert tree.hal_stm32 is None
    facts = ZV.stm32_facts({"ref": "U1", "value": "STM32L451CET6",
                            "lib_id": "MCU_ST_STM32L4:STM32L451CETx"}, tree)
    assert facts["nodes"] is None and "no hal_stm32 beside" in facts["pinctrl_dtsi"]["basis"]


def test_stm32_part_and_board_name():
    part = ZV.stm32_part({"value": "STM32L451CET6TR", "lib_id": "MCU_ST_STM32L4:STM32L451CETx"})
    assert (part["line"], part["series"], part["flash"], part["package"]) == (
        "STM32L451", "l4", "E", "T")
    assert ZV.stm32_part({"value": "MCU", "lib_id": "x:STM32WB55CGUx"})["series"] == "wb"
    assert ZV.stm32_part({"value": "STM32G0B1CBTx", "lib_id": ""})["line"] == "STM32G0B1"
    assert ZV.stm32_part({"value": "ATmega328", "lib_id": "x:y"}) is None
    assert ZB.board_name("Solar-Charger v2") == "solar_charger_v2"
    assert ZB.board_name("solar_charger", "U1") == "solar_charger_u1"
    assert ZB.board_name("2nd") == "board_2nd" and ZB.board_name("---") == "board"


def test_two_zephyr_mcus_get_a_board_each(monkeypatch, tmp_path):
    nl = _netlist({"I2C1_SCL": ["U1.30", "U7.5"]})
    nl["components"]["U7"] = _comp("nRF52832-QFAA", "MCU_Nordic", "nRF52832-QFxx")
    nl["libparts"][("MCU_Nordic", "nRF52832-QFxx")] = [
        {"num": "5", "name": "P0.05", "type": "bidirectional"}]
    sch = tmp_path / "duo.kicad_sch"
    sch.write_text("(kicad_sch)")
    monkeypatch.setattr(PM, "load_netlist", lambda _sch, cli=None: nl)
    res = PM.export_pin_map(sch, format="zephyr", out_dir=tmp_path / "o")
    assert [m["board"] for m in res["mcus"]] == ["duo_u1", "duo_u7"]
    assert (tmp_path / "o/boards/duo_u7/duo_u7-pinctrl.dtsi").is_file()
    assert (tmp_path / "o/boards/duo_u1/Kconfig.duo_u1").is_file()


# --------------------------------------------------------------------------
# the MCP seam
# --------------------------------------------------------------------------

@needs_cli
def test_the_registered_tool_writes_a_board_root_and_reads_the_tree(tmp_path):
    from kicad_mcp import server
    call = server.mcp._tool_manager.call_tool
    z = _mini_zephyr(tmp_path / "ws")
    out = tmp_path / "out"
    res = asyncio.run(call("export_pin_map", {
        "project_path": str(STM), "format": "zephyr", "out_dir": str(out),
        "zephyr_base": str(z)}))
    assert res["ok"] is True and res["zephyr_tree"]["zephyr_base"] == str(z)
    (sk,) = res["mcus"]
    assert sk["soc"]["pinctrl_dtsi"]["value"] == "st/f1/stm32f103c(8-b)tx-pinctrl.dtsi"
    assert all(d["node_checked"] for d in sk["derived"]) and len(sk["derived"]) == 5
    board = out / "boards" / "stm32f103_usart_i2c"
    assert sorted(p.name for p in board.iterdir()) == [
        "Kconfig.stm32f103_usart_i2c", "board.yml", "stm32f103_usart_i2c.dts",
        "stm32f103_usart_i2c_defconfig"]
    assert "#include <st/f1/stm32f103c(8-b)tx-pinctrl.dtsi>" in (
        board / "stm32f103_usart_i2c.dts").read_text()
    bad = asyncio.run(call("export_pin_map", {
        "project_path": str(STM), "format": "zephyr", "zephyr_base": str(tmp_path)}))
    assert bad["ok"] is False and bad["error_type"] == "input"
    assert "is not a Zephyr checkout" in bad["reason"]
    js = asyncio.run(call("export_pin_map", {"project_path": str(STM)}))
    assert js["ok"] is True and "series" in js


# --------------------------------------------------------------------------
# opt-in: compile against a real Zephyr workspace
# --------------------------------------------------------------------------

_REAL = os.environ.get("KICAD_MCP_ZEPHYR_BASE")


@needs_cli
@pytest.mark.skipif(not _REAL or not shutil.which("dtc") or not shutil.which("gcc"),
                    reason="set KICAD_MCP_ZEPHYR_BASE to a Zephyr checkout (needs dtc, gcc)")
@pytest.mark.parametrize("which", ["solar", "stm", "nrf"])
def test_generated_dts_compiles_against_a_real_zephyr(which, solar, tmp_path):
    """Preprocess the board DTS the way Zephyr does and compile it with dtc:
    every include resolves and every ``&label`` — SoC peripheral and pinctrl
    node — exists. (edtlib's binding check is beyond this: it stops at the
    TODOs the skeleton names — clocks, baud rate.)"""
    project = {"solar": solar, "stm": STM, "nrf": NRF}[which]
    out = tmp_path / "out"
    res = PM.export_pin_map(project, format="zephyr", zephyr_base=_REAL, out_dir=out)
    (sk,) = res["mcus"]
    assert all(d["node_checked"] for d in sk["derived"])
    assert sk["soc"]["soc_dtsi"]["checked"] and sk["soc"]["soc_dtsi"]["value"]
    base = Path(_REAL)
    includes = [base / "include", base / "dts", base / "dts/arm", base / "dts/common",
                base / "dts/vendor", out / sk["dir"]]
    if res["zephyr_tree"]["hal_stm32"]:
        includes.append(Path(res["zephyr_tree"]["hal_stm32"]) / "dts")
    pre = tmp_path / "pre.dts"
    subprocess.run(["gcc", "-E", "-x", "assembler-with-cpp", "-nostdinc", "-undef",
                    "-D__DTS__", "-P", *[f"-I{i}" for i in includes],
                    str(out / sk["file"]), "-o", str(pre)], check=True)
    done = subprocess.run(["dtc", "-I", "dts", "-O", "dtb", "-o", str(tmp_path / "o.dtb"),
                           str(pre)], capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    assert "ERROR" not in done.stderr


def test_f1_soc_name_is_read_from_the_kconfig_default_that_names_the_symbol(tmp_path):
    """SR-2702 — soc.yml has no stm32f103x8; Kconfig.soc's ``default
    "stm32f103xb" if SOC_STM32F103XB || SOC_STM32F103X8`` is how Zephyr builds
    an F103C8, so board.yml takes that name instead of a TODO."""
    z = _mini_zephyr(tmp_path)
    k = z / "soc/st/stm32/stm32f1x/Kconfig.soc"
    k.write_text(k.read_text() + '\nconfig SOC\n\tdefault "stm32f103xb" if SOC_STM32F103XB'
                 ' || SOC_STM32F103X8\n\tdefault "stm32f103xe" if SOC_STM32F103XE\n')
    sk, _ = _skeleton(_f103({"USART1_TX": ["U1.30", "U2.20"]}), tree=ZV.find_tree(z))
    soc = sk["soc"]["soc_name"]
    assert (soc["value"], soc["checked"], soc["todo"]) == ("stm32f103xb", True, None)
    assert "SOC_STM32F103X8" in soc["basis"]
    board_yml = sk["files"]["boards/brd/board.yml"]
    assert "- name: stm32f103xb" in board_yml
    assert "TODO: socs" not in board_yml
    # a default naming a SoC soc.yml does not list is not trusted
    k.write_text(k.read_text().replace('"stm32f103xb" if', '"stm32f103zz" if'))
    sk, _ = _skeleton(_f103({"USART1_TX": ["U1.30", "U2.20"]}), tree=ZV.find_tree(z))
    assert sk["soc"]["soc_name"]["value"] is None
