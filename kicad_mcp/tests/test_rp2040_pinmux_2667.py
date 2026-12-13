"""SR-2667 — check_pinmux on RP2040: its own function names, and a built-in
function-select table so the part is no longer ``unchecked``.

The oracle for the table is the vendor's machine-readable one: the
``IO_BANK0_GPIOn_CTRL_FUNCSEL_VALUE_*`` lines of the pico-sdk's generated
``io_bank0.h`` (BSD-3-Clause), committed with their notice under
``tests/datasets/rp2040_funcsel_2667/``.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import pinmux as MUX
from kicad_mcp.firmware.rp2040_functions import RP2040_GPIO_PIN, builtin_table, rp2040_table


@pytest.fixture(autouse=True)
def _no_implicit_api_spend(monkeypatch):
    """SR-2668: the datasheet pass is ON by default, so a test that passed
    ``datasheets=`` without a stub extractor would build a live client from
    the environment. With no key there it fails instead of spending."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)


HERE = Path(__file__).parent
FUNCSEL = HERE / "datasets" / "rp2040_funcsel_2667" / "io_bank0_funcsel.h"
BENCH = HERE / "datasets" / "pin_function_bench_2617" / "recorded" / "RP2040.json"
DAQ = (HERE.parents[1] / "experiments" / "authoring_ab_1792" / "runs_r3" / "daq_node"
       / "A" / "daq_node.kicad_sch")

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

# pico-sdk register names -> the datasheet's (= the built-in table's) names
_SDK = ((r"SPI(\d)_SS_N", r"SPI\1_CSn"), (r"SPI(\d)_SCLK", r"SPI\1_SCK"),
        (r"PWM_([AB])_(\d)", r"PWM\2_\1"), (r"(SIO|PIO[01])_\d+", r"\1"),
        (r"CLOCKS_(GPIN|GPOUT)_(\d)", r"CLOCK_\1\2"),
        (r"USB_MUXING_OVERCURR_DETECT", "USB_OVCUR_DET"),
        (r"USB_MUXING_VBUS_DETECT", "USB_VBUS_DET"),
        (r"USB_MUXING_VBUS_EN", "USB_VBUS_EN"))


def _sdk_rows() -> dict[int, dict[int, str]]:
    rows: dict[int, dict[int, str]] = {}
    for m in re.finditer(r"IO_BANK0_GPIO(\d+)_CTRL_FUNCSEL_VALUE_(\w+) _u\(0x([0-9a-f]+)\)",
                         FUNCSEL.read_text()):
        rows.setdefault(int(m[1]), {})[int(m[3], 16)] = m[2]
    return rows


def test_the_built_in_table_is_the_vendors_function_select_table():
    """F1-F9 of every GPIO, as the pico-sdk header spells them; F0 (JTAG) and
    F8's USB external-PHY muxing are the two the datasheet table leaves out."""
    rows = _sdk_rows()
    assert sorted(rows) == list(range(30))
    table = {e["name"]: e for e in rp2040_table().entries}
    assert len(table) == 30
    for g, sel in rows.items():
        want = []
        for f in range(1, 10):
            name = sel.get(f)
            if name is None or name.startswith(("USB_MUXING_EXTPHY", "USB_MUXING_DIGITAL")):
                continue
            for rx, rep in _SDK:
                name = re.sub(rf"^{rx}$", rep, name)
            want.append(name)
        if g >= 26:
            want.append(f"ADC{g - 26}")
        assert table[f"GPIO{g}"]["functions"] == want, g
        assert table[f"GPIO{g}"]["number"] == RP2040_GPIO_PIN[g]
    # the QFN-56 pin numbers are the ones the datasheet extraction read (§1.4.3)
    rec = json.loads(BENCH.read_text())["extraction"]["pins"]
    assert {p["name"]: p["number"] for p in rec if p["name"].startswith("GPIO")} == \
        {f"GPIO{g}": n for g, n in RP2040_GPIO_PIN.items()}


def test_every_serial_function_of_the_table_is_read():
    """All 90: 30 UART, 30 I2C, 30 SPI (8 RX, 8 CSn, 7 SCK, 7 TX)."""
    read = [p for e in rp2040_table().entries for f in e["functions"]
            for p in MUX._parse_function(f)]
    assert len(read) == 90
    by = {}
    for p in read:
        by[(p["kind"], p["signal"])] = by.get((p["kind"], p["signal"]), 0) + 1
    assert by == {("uart", "tx"): 8, ("uart", "rx"): 8, ("uart", "cts"): 7,
                  ("uart", "rts"): 7, ("i2c", "sda"): 15, ("i2c", "scl"): 15,
                  ("spi", "sck"): 7, ("spi", "miso"): 8, ("spi", "mosi"): 7,
                  ("spi", "cs"): 8}
    (rx,) = MUX._parse_function("SPI0_RX")
    assert (rx["signal"], rx["controller_mode"]) == ("miso", "RX")
    assert MUX._parse_function("SPI1 TX")[0]["signal"] == "mosi"      # the datasheet's space
    assert MUX._parse_function("PWM3_A") == [] and MUX._parse_function("PIO0") == []


def test_a_net_called_spi_tx_is_not_translated_to_mosi():
    """The RX = MISO reading is for a TABLE's names. A net called SPI0_TX is
    read only as the RP2040's own function name, spelled token for token —
    never as MOSI, since whose TX it is is not in the name."""
    vocab = rp2040_table().vocabulary()
    req = MUX.required_function({"net": "SPI0_TX", "peers": []}, {}, vocab)
    assert req["type"] == "literal" and req["names"] == ["SPI0_TX"]
    # with no RP2040 table behind it, the same net is not readable at all
    assert MUX.required_function({"net": "SPI0_TX", "peers": []}, {}, [])["type"] \
        == "undetermined"
    _, rows = _check({"SPI0_TX": 3, "SPI1_TX": 8})
    assert rows["SPI0_TX"]["status"] == "ok"
    assert (rows["SPI1_TX"]["status"], rows["SPI1_TX"]["pin"]) == ("violation", "11")

# --------------------------------------------------------------------------
# a fixture: the stock MCU_RaspberryPi:RP2040 pinout (KiCad 10), by hand
# --------------------------------------------------------------------------

_GPIO_NAME = {g: f"GPIO{g}" if g < 26 else f"GPIO{g}/ADC{g - 26}" for g in range(30)}
_PINS = ([{"num": RP2040_GPIO_PIN[g], "name": _GPIO_NAME[g], "type": "bidirectional"}
          for g in range(30)]
         + [{"num": n, "name": nm, "type": t} for n, nm, t in (
             ("1", "IOVDD", "power_in"), ("19", "TESTEN", "input"), ("20", "XIN", "input"),
             ("21", "XOUT", "output"), ("24", "SWCLK", "input"),
             ("25", "SWDIO", "bidirectional"), ("26", "RUN", "input"),
             ("46", "USB_DM", "bidirectional"), ("47", "USB_DP", "bidirectional"),
             ("51", "QSPI_SD3", "bidirectional"), ("56", "~{QSPI_SS}", "output"),
             ("57", "GND", "power_in"))])
_FLASH = [{"num": str(i), "name": n, "type": "passive"}
          for i, n in enumerate(("CS", "DO", "WP", "GND", "DI", "CLK", "HOLD", "VCC"), 1)]


def _check(nets: dict[str, int | str], value="RP2040"):
    """``nets`` maps a net name to a GPIO number (or a pin number string);
    every net also lands on one pin of an SPI flash, so it has a peer."""
    def node(ref, pin):
        return {"ref": ref, "pin": pin, "pinfunction": "", "pintype": "bidirectional"}
    comp = lambda v, lib, p: {"value": v, "lib": lib, "part": p,  # noqa: E731
                              "description": "", "keywords": ""}
    nl = {"components": {"U1": comp(value, "MCU_RaspberryPi", value),
                         "U2": comp("W25Q16", "Memory_Flash", "W25Q16JVxxIM")},
          "libparts": {("MCU_RaspberryPi", value): _PINS,
                       ("Memory_Flash", "W25Q16JVxxIM"): _FLASH},
          "nets": {net: [node("U1", RP2040_GPIO_PIN[g] if isinstance(g, int) else g),
                         node("U2", str(i % 8 + 1))]
                   for i, (net, g) in enumerate(nets.items())}}
    pm = PM.build_pin_map(nl, ref="U1")
    mcu = pm["mcus"][0]
    table = builtin_table(mcu)
    assert table is not None
    res = MUX.check_mcu(mcu, pm, table)
    return res, {r["net"]: r for r in res["pins"]}


def test_a_correct_rp2040_assignment_is_clean():
    res, rows = _check({"SPI0_SCK": 18, "SPI0_MISO": 16, "SPI0_MOSI": 19, "SPI0_CS": 17,
                        "I2C1_SDA": 2, "I2C1_SCL": 3, "PWM3_A": 6, "VSENSE_ADC0": 26})
    assert res["data_source"]["kind"] == "builtin_rp2040_function_select"
    assert res["data_source"]["origin"] == "vendor-derived"
    assert res["violations"] == [] and res["undetermined"] == []
    assert rows["SPI0_MISO"]["resolved"] == "SPI0_RX"
    assert rows["SPI0_MOSI"]["resolved"] == "SPI0_TX"
    assert "SPI controller" in rows["SPI0_MISO"]["note"]
    assert "note" not in rows["SPI0_SCK"]                       # SCK needs no caveat
    assert rows["SPI0_CS"]["required"] == "GPIO"
    assert rows["PWM3_A"]["resolved"] == "PWM3_A"
    assert rows["VSENSE_ADC0"]["status"] == "ok"
    assert res["skipped"]["fixed_function"] == []               # no QSPI/SWD pin wired


def test_a_wrong_rp2040_assignment_is_reported_by_pin_and_net():
    res, rows = _check({"SPI0_MOSI": 16, "SPI1_SCK": 18, "UART0_TX": 4, "PWM3_A": 7,
                        "I2C0_SDA": 0})
    bad = {(v["pin"], v["name"], v["net"], v["kind"]) for v in res["violations"]}
    assert bad == {("27", "GPIO16", "SPI0_MOSI", "function_unavailable"),
                   ("29", "GPIO18", "SPI1_SCK", "function_unavailable"),
                   ("6", "GPIO4", "UART0_TX", "function_unavailable"),
                   ("9", "GPIO7", "PWM3_A", "function_unavailable")}
    mosi = rows["SPI0_MOSI"]
    assert "SPI0_RX" in mosi["available"] and "SPI0_MOSI" in mosi["detail"]
    # MOSI on an RX pin is wrong only with the RP2040 as controller: say so
    assert "as a peripheral RX is MOSI" in mosi["note"]
    assert rows["UART0_TX"]["available"] == ["I2C0_SDA", "SPI0_RX", "UART1_TX"]
    assert rows["I2C0_SDA"]["status"] == "ok"


def test_the_rp2350_has_no_built_in_table():
    pm = {"family": "rp2", "value": "RP2350A", "lib_id": "MCU_RaspberryPi:RP2350A"}
    assert builtin_table(pm) is None
    assert builtin_table({"family": "stm32", "value": "STM32F103", "lib_id": ""}) is None


# --------------------------------------------------------------------------
# end to end: a real RP2040 schematic (stock symbol, no alternates) through
# kicad-cli and the registered MCP tool
# --------------------------------------------------------------------------

@needs_cli
def test_a_real_rp2040_schematic_is_checked_not_unchecked(tmp_path):
    from kicad_mcp import server
    call = server.mcp._tool_manager.call_tool
    sch = tmp_path / DAQ.name
    sch.write_text(DAQ.read_text(encoding="utf-8"), encoding="utf-8")
    res = asyncio.run(call("check_pinmux", {"project_path": str(sch)}))
    assert res["ok"] is True and res["unchecked"] == [] and res["verdict"] == "clean"
    (mcu,) = res["mcus"]
    assert mcu["value"] == "RP2040"
    assert mcu["data_source"]["kind"] == "builtin_rp2040_function_select"
    rows = {r["name"]: r for r in mcu["pins"]}
    assert (rows["GPIO4"]["resolved"], rows["GPIO5"]["resolved"]) == ("I2C0_SDA", "I2C0_SCL")

    # the bus re-labelled as SPI: GPIO4 is SPI0 RX (MISO), GPIO5 is SPI0 CSn
    text = sch.read_text(encoding="utf-8")
    sch.write_text(text.replace('(label "SDA"', '(label "SPI0_MISO"')
                   .replace('(label "SCL"', '(label "SPI0_MOSI"'), encoding="utf-8")
    res = asyncio.run(call("check_pinmux", {"project_path": str(sch)}))
    assert res["verdict"] == "violations"
    assert [(v["ref"], v["pin"], v["name"], v["net"].rsplit("/", 1)[-1])
            for v in res["violations"]] == [("U1", "7", "GPIO5", "SPI0_MOSI")]
    rows = {r["name"]: r for r in res["mcus"][0]["pins"]}
    assert rows["GPIO4"]["status"] == "ok" and rows["GPIO4"]["resolved"] == "SPI0_RX"
