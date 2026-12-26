"""SR-2585 — export_pin_map: the MCU pin table from KiCad's netlist, and the
Zephyr DTS / pinctrl skeleton for nRF and STM32.

The acceptance, as the issue words it:

* one nRF and one STM32 fixture: the exported pin map matches the netlist pin
  for pin;
* unconnected and power pins are listed as such, not dropped;
* a part that is not recognisably an MCU is refused by name.

The two fixtures under ``tests/datasets/pin_map_2585`` are stock KiCad symbols
(``MCU_Nordic:nRF52832-QFxx``, ``MCU_ST_STM32F1:STM32F103C8Tx``) emitted by
``build_project`` from the ``.spec.json`` beside them; the ``.kicad_sch`` is
committed because a build is ~100 s and every test here needs one. The
``slow`` test at the bottom rebuilds from the spec and asserts the same table,
so the committed sheet cannot drift from what the builder emits unnoticed.
A third, real board — ``solar_charger`` (STM32L451, hierarchical, 115 parts) —
is read from a temp COPY.

"Matches the netlist" is checked against an INDEPENDENT read of the same
kicad-cli export (``schematic.describe_project``), not against the module's
own parser.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import zephyr as Z

DATA = Path(__file__).parent / "datasets" / "pin_map_2585"
REPO = Path(__file__).resolve().parents[2]
NRF = DATA / "nrf52832_uart_i2c.kicad_sch"
STM = DATA / "stm32f103_usart_i2c.kicad_sch"

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


@pytest.fixture(autouse=True)
def _no_ambient_zephyr(monkeypatch):
    """SR-2597 reads ``$ZEPHYR_BASE`` when set; a dev box must not change this."""
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _netlist_truth(sch: Path, ref: str) -> dict[str, tuple[str, frozenset]]:
    """``{pin: (net, peers)}`` for ``ref`` from an independent parse of the
    kicad-cli netlist."""
    from kicad_mcp.schematic import describe_project
    out = {}
    for net in describe_project(sch)["nets"]:
        for node in net["nodes"]:
            if node["ref"] == ref:
                out[node["pin"]] = (net["name"], frozenset(
                    f"{n['ref']}.{n['pin']}" for n in net["nodes"] if n["ref"] != ref))
    return out


def _assert_pin_for_pin(sch: Path, ref: str, expect_pins: int) -> dict:
    res = PM.export_pin_map(sch, ref=ref)
    (mcu,) = res["mcus"]
    truth = _netlist_truth(sch, ref)
    rows = {r["pin"]: r for r in mcu["pins"]}
    assert len(mcu["pins"]) == len(rows) == expect_pins      # no pin twice, none dropped
    assert set(rows) == set(truth)                           # the same pins
    for pin, (net, peers) in truth.items():
        assert rows[pin]["net"] == net, pin
        assert frozenset(rows[pin]["peers"]) == peers, pin
    return mcu


def _comp(value, lib="Device", part=None):
    return {"value": value, "lib": lib, "part": part or value,
            "description": "", "keywords": ""}


def _netlist(mcu_part, mcu_lib, pins, nets, extra=None):
    """A hand-written netlist in :func:`parse_netlist_xml`'s shape. ``pins`` is
    ``[(num, name, type)]`` for U1; ``nets`` is ``{name: ["U1.3", "R1.1"]}``."""
    comps = {"U1": _comp(mcu_part, mcu_lib)}
    libparts = {(mcu_lib, mcu_part): [
        {"num": n, "name": name, "type": t} for n, name, t in pins]}
    for ref, (value, lib, part, ppins) in (extra or {}).items():
        comps[ref] = _comp(value, lib, part)
        libparts[(lib, part)] = [{"num": n, "name": name, "type": t}
                                 for n, name, t in ppins]
    out = {}
    for name, nodes in nets.items():
        out[name] = [{"ref": n.split(".")[0], "pin": n.split(".")[1],
                      "pinfunction": "", "pintype": "bidirectional"} for n in nodes]
    return {"components": comps, "libparts": libparts, "nets": out}


_BRIDGE = ("CP2102N", "Interface_USB", "CP2102N",
           [("20", "RXD", "input"), ("21", "TXD", "output")])
_HEADER = ("Conn_01x04", "Connector_Generic", "Conn_01x04",
           [(str(i), f"Pin_{i}", "passive") for i in range(1, 5)])


def _skeleton(netlist, ref="U1"):
    pm = PM.build_pin_map(netlist, ref=ref)
    return Z.zephyr_skeleton(pm["mcus"][0], pm, board="brd")


# --------------------------------------------------------------------------
# acceptance 1 — pin for pin against the netlist
# --------------------------------------------------------------------------

@needs_cli
def test_nrf_pin_map_matches_the_netlist_pin_for_pin():
    mcu = _assert_pin_for_pin(NRF, "U1", 49)
    assert mcu["family"] == "nrf" and "nRF52832" in mcu["recognised_by"]
    by_name = {r["name"]: r for r in mcu["pins"]}
    assert by_name["P0.06"]["net"].endswith("UART0_TX")
    assert by_name["P0.06"]["peers"] == ["U2.20"]
    assert by_name["P0.27"]["net"].endswith("I2C0_SCL")


@needs_cli
def test_stm32_pin_map_matches_the_netlist_pin_for_pin():
    mcu = _assert_pin_for_pin(STM, "U1", 48)
    assert mcu["family"] == "stm32"
    by_name = {r["name"]: r for r in mcu["pins"]}
    assert by_name["PA9"]["net"].endswith("USART1_TX")
    assert by_name["PA9"]["peers"] == ["U2.20"]
    assert by_name["NRST"]["roles"] == ["reset"]             # the SR-385 vocabulary
    assert by_name["PA9"]["roles"] == []                     # ... which is silent on a GPIO


@needs_cli
def test_solar_charger_stm32_matches_the_netlist_pin_for_pin(tmp_path):
    """The real board: hierarchical sheets, 115 parts, the MCU on a sub-sheet."""
    proj = tmp_path / "solar_charger"
    shutil.copytree(REPO / "solar_charger", proj,
                    ignore=shutil.ignore_patterns("*.zip", "Gerber*", "*.pdf",
                                                  "Components", "*.kicad_pcb"))
    mcu = _assert_pin_for_pin(proj / "solar_charger.kicad_pro", "U1", 48)
    assert mcu["value"] == "STM32L451CET6TR" and mcu["family"] == "stm32"
    # with no ref, the one MCU of the board is found and nothing else is
    res = PM.export_pin_map(proj)
    assert [m["ref"] for m in res["mcus"]] == ["U1"]
    summary = mcu["summary"]
    assert summary["pins"] == 48 and summary["status:no_connect"] == 4
    assert summary["kind:power"] == 9


# --------------------------------------------------------------------------
# acceptance 2 — unconnected and power pins are listed as such
# --------------------------------------------------------------------------

@needs_cli
def test_unconnected_and_power_pins_are_listed_not_dropped():
    (mcu,) = PM.export_pin_map(NRF, ref="U1")["mcus"]
    rows = {r["pin"]: r for r in mcu["pins"]}
    # supplies, by electrical type
    for pin in ("13", "36", "48"):
        assert rows[pin]["name"] == "VDD" and rows[pin]["kind"] == "power"
        assert rows[pin]["status"] == "connected" and rows[pin]["net"].endswith("+3V3")
    for pin in ("31", "45", "49"):
        assert rows[pin]["name"] == "VSS" and rows[pin]["kind"] == "power"
    # decoupling-only pins are drawn `passive`; the SR-385 role makes them supply
    assert rows["1"]["name"] == "DEC1" and rows["1"]["kind"] == "power"
    assert rows["1"]["roles"] == ["int_reg"]
    # a GPIO nothing is wired to is still a row
    idle = rows["9"]
    assert idle["name"] == "P0.07" and idle["kind"] == "signal"
    assert idle["status"] in ("unconnected", "no_connect") and idle["peers"] == []
    # the package's own NC pin
    assert rows["44"]["name"] == "NC" and rows["44"]["kind"] == "no_connect"
    left_open = [r for r in mcu["pins"] if r["status"] in ("unconnected", "no_connect")]
    assert len(left_open) >= 30
    assert mcu["summary"]["pins"] == 49
    assert sum(v for k, v in mcu["summary"].items() if k.startswith("status:")) == 49
    assert sum(v for k, v in mcu["summary"].items() if k.startswith("kind:")) == 49


def test_status_vocabulary_on_a_hand_written_netlist():
    pins = [("1", "VDD", "power_in"), ("2", "VSS", "power_in"), ("3", "VSS", "passive"),
            ("4", "PA0", "bidirectional"), ("5", "PA1", "bidirectional"),
            ("6", "PA2", "bidirectional"), ("7", "PA3", "bidirectional"),
            ("8", "NC", "no_connect"), ("9", "VCAP1", "passive")]
    nl = _netlist("STM32F030F4Px", "MCU_ST_STM32F0", pins, {
        "+3V3": ["U1.1", "C1.1"], "GND": ["U1.2", "U1.3", "C1.2"],
        "LED": ["U1.4", "R1.1"], "SPARE": ["U1.5"],
        "unconnected-(U1-PA2-Pad6)": ["U1.6"],
        "unconnected-(U1-NC-Pad8)": ["U1.8"]})
    nl["nets"]["unconnected-(U1-PA2-Pad6)"][0]["pintype"] = "bidirectional+no_connect"
    rows = {r["pin"]: r for r in PM.build_pin_map(nl, ref="U1")["mcus"][0]["pins"]}
    assert [rows[p]["kind"] for p in "123456789"] == [
        "power", "power", "power", "signal", "signal", "signal", "signal",
        "no_connect", "power"]
    assert rows["3"]["type"] == "passive"          # stacked VSS: power by its name twin
    assert rows["4"]["status"] == "connected" and rows["4"]["peers"] == ["R1.1"]
    assert rows["2"]["peers"] == ["C1.2"]          # the part's own pins are not its peers
    assert rows["5"]["status"] == "labelled_only" and rows["5"]["net"] == "SPARE"
    assert rows["6"]["status"] == "no_connect"     # NC flag on the sheet
    assert rows["7"]["status"] == "unconnected" and rows["7"]["net"] is None
    assert rows["8"]["status"] == "unconnected"    # NC pin, no flag


# --------------------------------------------------------------------------
# acceptance 3 — a part that is not recognisably an MCU is refused by name
# --------------------------------------------------------------------------

@needs_cli
def test_a_non_mcu_part_is_refused_by_name():
    with pytest.raises(PM.PinMapError) as e:
        PM.export_pin_map(STM, ref="U2")
    msg = str(e.value)
    assert "U2 (CP2102N)" in msg and "not recognisably an MCU" in msg
    assert "Interface_USB:CP2102N-Axx-xQFN24" in msg
    with pytest.raises(PM.PinMapError, match="'U99' is not a part"):
        PM.export_pin_map(STM, ref="U99")


def test_a_sheet_with_no_mcu_is_refused_naming_what_was_examined():
    nl = _netlist("LM358", "Amplifier_Operational", [
        (str(i), n, "passive") for i, n in enumerate(
            ["OUT", "IN-", "IN+", "V-", "IN+", "IN-", "OUT", "V+"], 1)],
        {"A": ["U1.1", "R1.1"]})
    with pytest.raises(PM.PinMapError) as e:
        PM.build_pin_map(nl)
    assert "no part of this schematic is recognisably an MCU" in str(e.value)
    assert "U1 (LM358)" in str(e.value)


@pytest.mark.parametrize("value, lib, part, family", [
    ("nRF52840", "MCU_Nordic", "nRF52840", "nrf"),
    ("nRF5340-QKAA", "MCU_Nordic", "nRF5340-QKxx", "nrf"),
    ("STM32L451CET6TR", "MCU_ST_STM32L4", "STM32L451CETx", "stm32"),
    ("STM32G0B1", "custom", "U", "stm32"),            # by VALUE on a custom symbol
    ("RP2040", "MCU_RaspberryPi", "RP2040", "rp2"),
    ("ATmega328P-A", "MCU_Microchip_ATmega", "ATmega328P-A", "avr"),
    ("ESP32-WROOM-32E", "RF_Module", "ESP32-WROOM-32E", "esp32"),
    ("R7FA2E1", "MCU_Renesas", "R7FA2E1", "other"),   # by its MCU_ library only
])
def test_classify_mcu_names_its_evidence(value, lib, part, family):
    verdict = PM.classify_mcu(_comp(value, lib, part), [])
    assert verdict and verdict["family"] == family and verdict["recognised_by"]


@pytest.mark.parametrize("value, lib, part", [
    ("CP2102N", "Interface_USB", "CP2102N-Axx-xQFN24"),
    ("LM358", "Amplifier_Operational", "LM358"),
    ("Conn_01x10", "Connector_Generic", "Conn_01x10"),
    ("STM32_SWD", "Connector", "Conn_ARM_SWD"),       # a header named after one
    ("TPS3839", "Power_Supervisor", "TPS3839"),
])
def test_classify_mcu_refuses_non_mcus(value, lib, part):
    comp = _comp(value, lib, part)
    comp["description"] = "MCU reset supervisor / microcontroller companion"
    comp["keywords"] = "MCU"                          # free text is NOT evidence
    assert PM.classify_mcu(comp, [{"num": "1", "name": "PA0", "type": "passive"}]) is None


def test_a_module_with_nordic_gpio_names_is_an_nrf_by_its_pins():
    pins = [{"num": str(i), "name": f"P0.{i:02d}", "type": "bidirectional"}
            for i in range(8)]
    verdict = PM.classify_mcu(_comp("MDBT42Q", "RF_Module", "MDBT42Q-512K"), pins)
    assert verdict["family"] == "nrf" and "8 pins" in verdict["recognised_by"]
    assert PM.classify_mcu(_comp("MDBT42Q", "RF_Module", "MDBT42Q-512K"), pins[:7]) is None


# --------------------------------------------------------------------------
# csv / json / files
# --------------------------------------------------------------------------

@needs_cli
def test_csv_carries_the_same_rows_as_json(tmp_path):
    js = PM.export_pin_map(STM, format="json", out_dir=tmp_path)
    cs = PM.export_pin_map(STM, format="csv", out_dir=tmp_path)
    rows = list(csv.DictReader(io.StringIO(cs["csv"])))
    assert cs["rows"] == len(rows) == 48 and cs["columns"] == list(PM.CSV_COLUMNS)
    (mcu,) = js["mcus"]
    for got, want in zip(rows, mcu["pins"], strict=True):
        assert got["ref"] == "U1"
        assert (got["pin"], got["name"], got["type"], got["kind"], got["status"]) == (
            want["pin"], want["name"], want["type"], want["kind"], want["status"])
        assert got["net"] == (want["net"] or "")
        assert got["peers"].split() == want["peers"]
        assert got["roles"].split() == want["roles"]
    written = {Path(p).name for p in js["written"] + cs["written"]}
    assert written == {"stm32f103_usart_i2c.pin_map.json",
                       "stm32f103_usart_i2c.pin_map.csv"}
    on_disk = json.loads((tmp_path / "stm32f103_usart_i2c.pin_map.json").read_text())
    assert on_disk["mcus"] == js["mcus"]
    assert (tmp_path / "stm32f103_usart_i2c.pin_map.csv").read_text() == cs["csv"]
    # the peers' pin NAMES ride along: "U2.20" alone does not say RXD
    assert js["parts"]["U2"]["pins"]["20"] == "RXD"
    assert js["parts"]["U2"]["lib_id"] == "Interface_USB:CP2102N-Axx-xQFN24"


def test_an_unknown_format_or_path_is_refused(tmp_path):
    with pytest.raises(PM.PinMapError, match="format must be one of"):
        PM.export_pin_map(STM, format="dts")
    with pytest.raises(PM.PinMapError, match=r"expected a \.kicad_pro"):
        PM.export_pin_map(tmp_path / "x.kicad_pcb")
    with pytest.raises(FileNotFoundError):
        PM.export_pin_map(tmp_path / "missing.kicad_sch")


# --------------------------------------------------------------------------
# zephyr — the two fixtures
# --------------------------------------------------------------------------

@needs_cli
def test_nrf_zephyr_skeleton_derives_only_what_the_schematic_says(tmp_path):
    res = PM.export_pin_map(NRF, format="zephyr", out_dir=tmp_path)
    (sk,) = res["mcus"]
    dts = sk["dts"]
    # SR-2597: a board directory, the NRF_PSEL groups in <board>-pinctrl.dtsi
    assert sk["family"] == "nrf"
    assert sk["file"] == "boards/nrf52832_uart_i2c/nrf52832_uart_i2c.dts"
    assert Path(res["written"][0]).read_text() == dts
    pinctrl = sk["files"]["boards/nrf52832_uart_i2c/nrf52832_uart_i2c-pinctrl.dtsi"]
    assert '#include "nrf52832_uart_i2c-pinctrl.dtsi"' in dts
    # UART0: instance from the net name, direction from the bridge's pin names
    assert "uart0_default: uart0_default {" in pinctrl
    assert "<NRF_PSEL(UART_TX, 0, 6)>" in pinctrl and "<NRF_PSEL(UART_RX, 0, 8)>" in pinctrl
    assert "&uart0 {\n\tpinctrl-0 = <&uart0_default>;" in dts
    # I2C0
    assert "<NRF_PSEL(TWIM_SCL, 0, 27)>" in pinctrl
    assert "<NRF_PSEL(TWIM_SDA, 0, 26)>" in pinctrl
    got = {(d["peripheral"], d["signal"], d["name"]) for d in sk["derived"]}
    assert got == {("uart0", "tx", "P0.06"), ("uart0", "rx", "P0.08"),
                   ("i2c0", "scl", "P0.27"), ("i2c0", "sda", "P0.26")}
    tx = next(d for d in sk["derived"] if d["signal"] == "tx")
    assert "U2.20 is named RXD" in tx["basis"]
    # the UART that ends on a header: direction NOT readable — and since
    # SR-2597 the stronger reason wins: an nRF52832 has no UART1 at all
    todo = {t["name"]: t for t in sk["todo"]}
    assert "NRF52832 has no UART1" in todo["P0.14"]["reason"]
    assert todo["P0.14"]["gpio"] == "<&gpio0 14 FLAGS>"
    assert "NRF_PSEL(UART_TX, 0, 14)" not in dts + pinctrl and "uart1" not in dts + pinctrl
    # every connected GPIO is either derived or a TODO; nothing is both
    assert not {d["name"] for d in sk["derived"]} & set(todo)
    # the pin table in the file lists every pin, supplies and idle ones included
    table = dts[dts.index("Pin table"):]
    assert len([ln for ln in table.splitlines() if ln.startswith(" *   ")]) == 49 + 1
    assert " VDD " in table and " power " in table and "unconnected-(" in table
    assert dts.count("/*") == dts.count("*/")


@needs_cli
def test_stm32_zephyr_skeleton_spells_nodes_only_when_the_net_name_does():
    (sk,) = PM.export_pin_map(STM, format="zephyr")["mcus"]
    dts = sk["dts"]
    assert "&usart1 {\n\tpinctrl-0 = <&usart1_tx_pa9 &usart1_rx_pa10>;" in dts
    assert "&i2c1 {\n\tpinctrl-0 = <&i2c1_scl_pb6 &i2c1_sda_pb7>;" in dts
    assert 'pinctrl-names = "default";' in dts and "&pinctrl {" not in dts
    todo = {t["name"]: t for t in sk["todo"]}
    # SR-2597: "UART2" on an STM32 was a TODO naming USART2 and UART2; the
    # symbol's alternates list only USART2_TX on PA2, so it is read
    assert "&usart2 {\n\tpinctrl-0 = <&usart2_tx_pa2>;" in dts and "&uart2" not in dts
    # SR-2597: hal_stm32 has no spi1_sck_pa5 on an F1 (the node carries the
    # role), so SR-2585's line is now a TODO naming both
    assert "&spi1" not in dts and "spi1_sck_master_pa5" in todo["PA5"]["reason"]
    assert todo["PA5"]["gpio"] == "<&gpioa 5 FLAGS>"
    # #710: the LED on PC13 has a resistor and a rail, so it is written as one
    assert "PC13" not in todo
    (led,) = [g for g in sk["gpio"] if g["name"] == "PC13"]
    assert led["use"].startswith("led ") and led["gpio"].startswith("<&gpioc 13 GPIO_ACTIVE_")
    assert "not checked" in dts and "-pinctrl.dtsi" in dts


# solar_charger's skeleton — all TODO under SR-2585, three derived lines since
# SR-2597 — is asserted in tests/test_zephyr_skeleton_2597.py.


# --------------------------------------------------------------------------
# zephyr — the rules, on hand-written netlists
# --------------------------------------------------------------------------

@pytest.mark.parametrize("net, want", [
    ("USART1_TX", ("uart", "USART", 1, "tx")),
    ("/sheet/UART0_RXD", ("uart", "UART", 0, "rx")),
    ("MCU_LPUART_RX", ("uart", "LPUART", None, "rx")),
    ("I2C1_SDA", ("i2c", "I2C", 1, "sda")),
    ("BQ25622_I2C_SCL", ("i2c", "I2C", None, "scl")),
    ("SENSOR_SDA", ("i2c", "I2C", None, "sda")),
    ("SPI2_MOSI", ("spi", "SPI", 2, "mosi")),
    ("DISPLAY_SPI_CLK", ("spi", "SPI", None, "sck")),
    ("MISO", ("spi", "SPI", None, "miso")),
])
def test_net_signal_reads_what_the_name_spells(net, want):
    got = Z.net_signal(net)
    assert (got["kind"], got["word"], got["instance"], got["signal"]) == want


@pytest.mark.parametrize("net", [
    "LED1", "GPS_TX", "TX", "SCK", "BQ25622_INT", "Net-(U1-PA9)",
    "unconnected-(U1-PA9-Pad30)", "", None, "/sheet/BOOT0",
])
def test_net_signal_is_silent_when_the_name_names_no_peripheral(net):
    assert Z.net_signal(net) is None


def test_net_signal_explains_a_peripheral_it_cannot_finish():
    assert "cs-gpios" in Z.net_signal("DISPLAY_SPI_CS")["why"]
    assert Z.net_signal("DISPLAY_SPI_DATA")["signal"] is None
    assert "more than one peripheral" in Z.net_signal("UART1_SPI1_TX")["why"]


def test_gpio_of():
    assert Z.gpio_of("nrf", "P0.06") == ("0", 6)
    assert Z.gpio_of("nrf", "NFC1/P0.09") == ("0", 9)
    assert Z.gpio_of("nrf", "P0.21/~{RESET}") == ("0", 21)
    assert Z.gpio_of("nrf", "TWI/P1.02") == ("1", 2)
    assert Z.gpio_of("nrf", "SWDIO") is None and Z.gpio_of("nrf", "DEC1") is None
    assert Z.gpio_of("stm32", "PA9") == ("a", 9)
    assert Z.gpio_of("stm32", "PC14-OSC32_IN") == ("c", 14)
    assert Z.gpio_of("stm32", "PH3") == ("h", 3)
    assert Z.gpio_of("stm32", "NRST") is None and Z.gpio_of("stm32", "VDD") is None


_STM_PINS = [("30", "PA9", "bidirectional"), ("31", "PA10", "bidirectional"),
             ("12", "PA2", "bidirectional"), ("13", "PA3", "bidirectional")]
_NRF_PINS = [(str(i), f"P0.{i:02d}", "bidirectional") for i in range(10)]


def test_uart_direction_needs_the_far_end_and_the_net_name_to_agree():
    # named from the MCU's side: TX ends on the bridge's RXD
    sk = _skeleton(_netlist("STM32F103C8Tx", "MCU_ST_STM32F1", _STM_PINS, {
        "USART1_TX": ["U1.30", "U2.20"], "USART1_RX": ["U1.31", "U2.21"],
    }, extra={"U2": _BRIDGE}))
    assert "pinctrl-0 = <&usart1_tx_pa9 &usart1_rx_pa10>;" in sk["dts"]
    # named from the BRIDGE's side, and no pin table to settle it: a TODO each
    sk = _skeleton(_netlist("STM32F103C8Tx", "MCU_ST_STM32F1", _STM_PINS, {
        "USART1_TX": ["U1.31", "U2.21"], "USART1_RX": ["U1.30", "U2.20"],
    }, extra={"U2": _BRIDGE}))
    assert sk["derived"] == [] and "&usart1" not in sk["dts"]
    by_name = {t["name"]: t["reason"] for t in sk["todo"]}
    assert "the net name says TX and the far end says RX (U2.21 is named TXD)" in by_name["PA10"]


def test_uart_with_no_named_far_end_is_a_todo_never_a_guess():
    nl = _netlist("STM32F103C8Tx", "MCU_ST_STM32F1", _STM_PINS, {
        "USART1_TX": ["U1.30", "J1.1"], "USART1_RX": ["U1.31", "J1.2"],
    }, extra={"J1": _HEADER})
    sk = _skeleton(nl)
    assert sk["derived"] == [] and "&usart1" not in sk["dts"]
    assert all("UART direction unknown" in t["reason"] for t in sk["todo"])
    assert len(sk["todo"]) == 2


def test_a_missing_instance_is_a_todo_on_both_families():
    stm = _netlist("STM32F103C8Tx", "MCU_ST_STM32F1", _STM_PINS,
                   {"I2C_SDA": ["U1.30", "R1.1"]})
    sk = _skeleton(stm)
    assert sk["derived"] == [] and "does not number the instance" in sk["todo"][0]["reason"]
    assert "SR-2586" not in sk["todo"][0]["reason"]
    nrf = _netlist("nRF52832-QFxx", "MCU_Nordic", _NRF_PINS,
                   {"SDA": ["U1.6", "R1.1"]})
    sk = _skeleton(nrf)
    assert sk["derived"] == [] and "&pinctrl" not in sk["dts"]
    # the part that IS known is handed over, for when the instance is chosen
    assert "NRF_PSEL(TWIM_SDA, 0, 6)" in sk["todo"][0]["reason"]


def test_two_pins_claiming_one_signal_are_both_todo():
    nl = _netlist("STM32F103C8Tx", "MCU_ST_STM32F1", _STM_PINS, {
        "I2C1_SDA": ["U1.30", "R1.1"], "/b/I2C1_SDA": ["U1.31", "R2.1"]})
    sk = _skeleton(nl)
    assert sk["derived"] == [] and "&i2c1" not in sk["dts"]
    assert all("claimed by 2 pins" in t["reason"] for t in sk["todo"])


def test_nrf_bus_shared_with_another_mcu_does_not_pick_controller_or_target():
    nl = _netlist("nRF52832-QFxx", "MCU_Nordic", _NRF_PINS, {
        "SPI1_MOSI": ["U1.3", "U5.1"], "SPI1_SCK": ["U1.4", "U6.1"],
    }, extra={"U5": ("STM32F030F4Px", "MCU_ST_STM32F0", "STM32F030F4Px",
                     [("1", "PA7", "bidirectional")]),
              "U6": ("W25Q32", "Memory_Flash", "W25Q32", [("1", "CLK", "input")])})
    sk = _skeleton(nl)
    assert [(d["signal"], d["dts"]) for d in sk["derived"]] == [
        ("sck", "NRF_PSEL(SPIM_SCK, 0, 4)")]
    (t,) = sk["todo"]
    assert "shared with another MCU (U5)" in t["reason"] and "SPIM/SPIS" in t["reason"]


def test_comment_text_cannot_close_the_comment():
    nl = _netlist("STM32F103C8Tx", "MCU_ST_STM32F1", _STM_PINS,
                  {"A*/B": ["U1.30", "R1.1"]})
    dts = _skeleton(nl)["dts"]
    assert "A*/B" not in dts and "A* /B" in dts
    assert dts.count("/*") == dts.count("*/")


def test_zephyr_refuses_other_families_by_name(monkeypatch, tmp_path):
    nl = _netlist("RP2350A", "MCU_RaspberryPi", [("2", "GPIO0", "bidirectional")],
                  {"LED": ["U1.2", "R1.1"]})
    sch = tmp_path / "pico.kicad_sch"
    sch.write_text("(kicad_sch)")
    monkeypatch.setattr(PM, "load_netlist", lambda _sch, cli=None: nl)
    with pytest.raises(PM.PinMapError) as e:
        PM.export_pin_map(sch, format="zephyr")
    assert "U1 (RP2350A, family rp2)" in str(e.value)
    assert "Nordic nRF, STM32, RP2040, ESP32, ESP32-S3 and ESP32-C3" in str(e.value)
    js = PM.export_pin_map(sch, format="json")          # the table is still there
    assert js["mcus"][0]["family"] == "rp2" and len(js["mcus"][0]["pins"]) == 1
    with pytest.raises(ValueError, match="family 'rp2'"):
        pm = PM.build_pin_map(nl)
        Z.zephyr_skeleton(pm["mcus"][0], pm, board="pico")


# --------------------------------------------------------------------------
# the MCP seam
# --------------------------------------------------------------------------

def test_the_tool_is_registered_grouped_and_documented():
    from kicad_mcp import server
    (tool,) = [t for t in server.mcp._tool_manager.list_tools()
               if t.name == "export_pin_map"]
    props = tool.parameters["properties"]
    assert set(props) == {"project_path", "format", "ref", "out_dir", "pin_data",
                          "zephyr_base", "placeholders"}
    assert props["format"].get("default") == "json"
    assert tool.parameters["required"] == ["project_path"]
    assert len(tool.description) <= 2000            # the client cuts at 2048 (SR-2196)
    for word in ("json", "csv", "zephyr", "REFUSED by name", "TODO", "peers",
                 "labelled_only", "kicad-cli", "check_pinmux", "zephyr_base"):
        assert word in tool.description, word
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "export_pin_map" in {t for g in groups.values() for t in g["tools"]}
    assert server.export_pin_map.__module__ == "silkrein.server.tools.firmware"


@needs_cli
def test_the_registered_tool_returns_the_table_and_refuses_as_an_input_error():
    from kicad_mcp import server
    call = server.mcp._tool_manager.call_tool
    res = asyncio.run(call("export_pin_map", {"project_path": str(NRF)}))
    assert res["ok"] is True and res["format"] == "json"
    assert res["mcus"] == PM.export_pin_map(NRF)["mcus"]
    z = asyncio.run(call("export_pin_map",
                         {"project_path": str(STM), "format": "zephyr", "ref": "U1"}))
    assert "usart1_tx_pa9" in z["mcus"][0]["dts"]
    bad = asyncio.run(call("export_pin_map", {"project_path": str(STM), "ref": "U2"}))
    assert bad["ok"] is False and bad["error_type"] == "input"
    assert "U2 (CP2102N) is not recognisably an MCU" in bad["reason"]


# --------------------------------------------------------------------------
# the committed sheets are what build_project emits (slow: ~100 s a build)
# --------------------------------------------------------------------------

@needs_cli
@pytest.mark.slow
@pytest.mark.parametrize("name", ["nrf52832_uart_i2c", "stm32f103_usart_i2c"])
def test_a_fresh_build_project_gives_the_committed_pin_map(name, tmp_path):
    from kicad_mcp.authoring.project_builder import build_project
    spec = json.loads((DATA / f"{name}.spec.json").read_text())
    # #877: the committed sheets were drawn by the search engine; a small sheet now goes to
    # the rule layout by default (#771), whose net names are its own (#788).
    res = build_project(spec, tmp_path, project_name=name, sheet_layout="search")
    assert res["ok"], res
    assert res["netlist_partition"]["ok"] and not res["netlist_partition"]["unverified_pins"]
    fresh = PM.export_pin_map(tmp_path / f"{name}.kicad_pro")
    committed = PM.export_pin_map(DATA / f"{name}.kicad_sch")
    assert fresh["mcus"] == committed["mcus"]
    # ... and the table agrees with the SPEC the sheet was built from
    (mcu,) = fresh["mcus"]
    rows = {r["pin"]: r for r in mcu["pins"]}
    for net in spec["nets"]:
        mine = [pin for ref, pin in net["nodes"] if ref == "U1"]
        others = sorted(f"{ref}.{pin}" for ref, pin in net["nodes"] if ref != "U1")
        for pin in mine:
            assert sorted(rows[pin]["peers"]) == others, (net["name"], pin)
