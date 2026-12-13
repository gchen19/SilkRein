"""SR-2586 — check_pinmux: every MCU net's required function against what its
pin can carry, with the source of the pin-function table named per MCU.

The acceptance, as the issue and the owner's decision word it:

* a deliberately wrong assignment (a UART net on an STM32 pin without that
  function) is reported by ref, pin and net;
* the correct fixture is clean;
* two nets claiming the same peripheral signal are flagged;
* an MCU with no data source is reported as unchecked by name, not passing;
* where the required function cannot be determined the pin is
  ``undetermined``, never passing;
* the result says which source each MCU's table came from.

The STM32 table in most tests is the REAL one: the ``(alternate …)`` lists of
the stock ``MCU_ST_STM32F1:STM32F103C8Tx`` symbol embedded in SR-2585's
committed fixture. No vendor data set is committed for this issue; the two
vendor-file loaders are exercised on a few lines written here in each
format, and were checked by hand against the real ST / Zephyr files (the PR
records the numbers).
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.firmware import pin_functions as PF
from kicad_mcp.firmware import pin_map as PM
from kicad_mcp.firmware import pinmux as MUX


@pytest.fixture(autouse=True)
def _no_implicit_api_spend(monkeypatch):
    """SR-2668: the datasheet pass is ON by default, so a test that passed
    ``datasheets=`` without a stub extractor would build a live client from
    the environment. With no key there it fails instead of spending."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)


DATA = Path(__file__).parent / "datasets" / "pin_map_2585"
REPO = Path(__file__).resolve().parents[2]
NRF = DATA / "nrf52832_uart_i2c.kicad_sch"
STM = DATA / "stm32f103_usart_i2c.kicad_sch"

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_BRIDGE = ("CP2102N", "Interface_USB", "CP2102N",
           [("20", "RXD", "input"), ("21", "TXD", "output")])
_HEADER = ("Conn_01x04", "Connector_Generic", "Conn_01x04",
           [(str(i), f"Pin_{i}", "passive") for i in range(1, 5)])


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _comp(value, lib, part):
    return {"value": value, "lib": lib, "part": part, "description": "", "keywords": ""}


def _netlist(mcu_part, mcu_lib, pins, nets, extra=None, value=None):
    """A hand-written netlist in ``parse_netlist_xml``'s shape. ``pins`` is
    ``[(num, name, type)]`` for U1; ``nets`` is ``{name: ["U1.3", "R1.1"]}``."""
    comps = {"U1": _comp(value or mcu_part, mcu_lib, mcu_part)}
    libparts = {(mcu_lib, mcu_part): [
        {"num": n, "name": name, "type": t} for n, name, t in pins]}
    for ref, (val, lib, part, ppins) in (extra or {}).items():
        comps[ref] = _comp(val, lib, part)
        libparts[(lib, part)] = [{"num": n, "name": name, "type": t}
                                 for n, name, t in ppins]
    out = {name: [{"ref": n.split(".")[0], "pin": n.split(".")[1],
                   "pinfunction": "", "pintype": "bidirectional"} for n in nodes]
           for name, nodes in nets.items()}
    return {"components": comps, "libparts": libparts, "nets": out}


@pytest.fixture(scope="module")
def f103():
    """ST's STM32F103C8Tx table, read off the symbol in the committed sheet."""
    table = PF.symbol_alternates_table(STM, "U1")
    assert table is not None
    return table


def _f103_check(f103, nets, extra=None):
    """Wire the real F103 pinout by PAD NAME (``{"USART1_TX": ["PA9", "U2.20"]}``)
    and check it against the real table."""
    num = {e["name"]: e["number"] for e in f103.entries}
    pins = [(e["number"], e["name"],
             "power_in" if e["name"].startswith(("VDD", "VSS", "VBAT")) else "bidirectional")
            for e in f103.entries]
    wired = {net: [f"U1.{num[n]}" if n in num else n for n in nodes]
             for net, nodes in nets.items()}
    nl = _netlist("STM32F103C8Tx", "MCU_ST_STM32F1", pins, wired,
                  extra=extra or {"U2": _BRIDGE, "U3": _BRIDGE, "J1": _HEADER})
    pm = PM.build_pin_map(nl, ref="U1")
    res = MUX.check_mcu(pm["mcus"][0], pm, f103)
    return res, {r["name"]: r for r in res["pins"]}


_NRF_PINS = [("2", "P0.00/XL1", "bidirectional"), ("3", "P0.01/XL2", "bidirectional"),
             ("4", "P0.02/AIN0", "bidirectional"), ("5", "P0.03/AIN1", "bidirectional"),
             ("8", "P0.06", "bidirectional"), ("9", "P0.07", "bidirectional"),
             ("10", "P0.08", "bidirectional"), ("11", "NFC1/P0.09", "bidirectional"),
             ("14", "P0.11", "bidirectional"), ("15", "P0.12", "bidirectional"),
             ("24", "P0.21/~{RESET}", "bidirectional"), ("27", "P0.22", "bidirectional"),
             ("38", "P0.26", "bidirectional"), ("39", "P0.27", "bidirectional"),
             ("13", "VDD", "power_in"), ("45", "VSS", "power_in")]


def _nrf_check(nets, part="nRF52832-QFxx", value="nRF52832-QFAA", extra=None):
    num = {}
    for n, name, _ in _NRF_PINS:
        num[name.replace("~{", "").replace("}", "")] = n
        for key in PF.pad_keys(name):
            num[key] = n
    wired = {net: [f"U1.{num[n]}" if n in num else n for n in nodes]
             for net, nodes in nets.items()}
    nl = _netlist(part, "MCU_Nordic", _NRF_PINS, wired, value=value,
                  extra=extra or {"U2": _BRIDGE, "J1": _HEADER})
    pm = PM.build_pin_map(nl, ref="U1")
    mcu = pm["mcus"][0]
    res = MUX.check_mcu(mcu, pm, PF.nordic_table(mcu))
    return res, {r["name"]: r for r in res["pins"]}


def _fake_project(monkeypatch, tmp_path, netlist):
    """A project whose netlist is ``netlist`` and whose sheet embeds nothing —
    the shape of a generated or hand-drawn MCU symbol."""
    sch = tmp_path / "brd.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (lib_symbols))\n')
    monkeypatch.setattr(MUX, "load_netlist", lambda _sch, cli=None: netlist)
    return sch


_RP2040 = [("2", "GPIO0", "bidirectional"), ("3", "GPIO1", "bidirectional"),
           ("4", "GPIO2", "bidirectional"), ("5", "GPIO3", "bidirectional"),
           ("6", "GPIO4", "bidirectional"), ("7", "GPIO5", "bidirectional"),
           ("1", "IOVDD", "power_in"), ("57", "GND", "power_in")]
_RP2040_TABLE = {
    "format": PF.TABLE_FORMAT, "part": "RP2040", "origin": "hand-written for a test",
    "pins": [
        {"number": "2", "name": "GPIO0", "functions": ["SPI0_RX", "UART0_TX", "I2C0_SDA"]},
        {"number": "3", "name": "GPIO1", "functions": ["SPI0_CSN", "UART0_RX", "I2C0_SCL"]},
        {"number": "4", "name": "GPIO2", "functions": ["SPI0_SCK", "UART0_CTS", "I2C1_SDA"]},
        {"number": "5", "name": "GPIO3", "functions": ["SPI0_TX", "UART0_RTS", "I2C1_SCL"]},
        {"number": "6", "name": "GPIO4", "functions": ["SPI0_RX", "UART1_TX", "I2C0_SDA"]},
        {"number": "7", "name": "GPIO5", "functions": ["SPI0_CSN", "UART1_RX", "I2C0_SCL"]},
    ]}


def _rp2040_netlist(part="RP2040"):
    """``part="RP2350A"`` is the same wiring on a part with no built-in
    table (SR-2667 built RP2040's in), for the tests of the other sources."""
    return _netlist(part, "MCU_RaspberryPi", _RP2040, {
        "UART0_TX": ["U1.2", "U2.20"],        # GPIO0 has UART0_TX
        "UART1_TX": ["U1.3", "U3.20"],        # GPIO1 has UART0_RX only: wrong
        "LED": ["U1.4", "J1.1"]},
        extra={"U2": _BRIDGE, "U3": _BRIDGE, "J1": _HEADER})


# --------------------------------------------------------------------------
# acceptance — the correct fixture is clean, and says where its table is from
# --------------------------------------------------------------------------

@needs_cli
def test_the_correct_stm32_fixture_is_clean_and_names_its_source():
    res = MUX.check_pinmux(STM)
    assert res["ok"] is True and res["verdict"] == "clean"
    assert res["violations"] == [] and res["unchecked"] == []
    (mcu,) = res["mcus"]
    src = mcu["data_source"]
    assert src["kind"] == "kicad_symbol_alternates" and src["origin"] == "vendor-derived"
    assert "MCU_ST_STM32F1:STM32F103C8Tx" in src["detail"] and "ST's pin data" in src["detail"]
    assert src["functions"] == 119 and src["pins"] == 48
    rows = {r["name"]: r for r in mcu["pins"]}
    # every net that names a peripheral is resolved to the function the pin has
    assert {n: rows[n].get("resolved") for n in ("PA9", "PA10", "PA2", "PA5", "PB6", "PB7")} == {
        "PA9": "USART1_TX", "PA10": "USART1_RX", "PA2": "USART2_TX",
        "PA5": "SPI1_SCK", "PB6": "I2C1_SCL", "PB7": "I2C1_SDA"}
    assert all(rows[n]["status"] == "ok" for n in ("PA9", "PA10", "PA2", "PA5", "PB6", "PB7"))
    # the net says "UART2"; the table settles it as USART2 (SR-2585 left it a TODO)
    assert rows["PA2"]["net"].endswith("UART2_TX")
    # a net that names no peripheral is not a pass, it is not_named
    assert rows["PC13"]["status"] == "not_named" and "required" not in rows["PC13"]
    assert mcu["summary"] == {"checked_pins": 7, "ok": 6, "not_named": 1}
    # idle and supply pins are counted, not silently absent
    assert mcu["skipped"]["power"] == 9 and mcu["skipped"]["unconnected"] == 32


# --------------------------------------------------------------------------
# acceptance — a wrong assignment is reported by ref, pin and net
# --------------------------------------------------------------------------

@needs_cli
def test_a_uart_net_on_a_pin_without_that_function_is_reported_end_to_end(tmp_path):
    """The committed sheet with ONE net renamed: PA5's ``SPI1_SCK`` becomes
    ``USART3_TX``. PA5 carries no USART on an F103 in either direction."""
    text = STM.read_text()
    assert text.count('label "SPI1_SCK"') == 2          # the global + the local label
    sch = tmp_path / STM.name
    sch.write_text(text.replace('label "SPI1_SCK"', 'label "USART3_TX"'))
    res = MUX.check_pinmux(sch)
    assert res["verdict"] == "violations" and res["summary"]["violations"] == 1
    (v,) = res["violations"]
    assert (v["ref"], v["pin"], v["name"]) == ("U1", "15", "PA5")
    assert v["net"].endswith("USART3_TX")
    assert v["kind"] == "function_unavailable" and v["status"] == "violation"
    assert "USART3_TX" in v["detail"] and "SPI1_SCK" in v["available"]
    # nothing else on the board moved
    assert res["mcus"][0]["summary"] == {"checked_pins": 7, "ok": 5, "not_named": 1,
                                         "violation": 1}


def test_direction_is_read_from_the_far_end_before_judging(f103):
    """PA10 is USART1_RX. A net called USART1_TX into a bridge's RXD makes
    this end the transmitter, so PA10 is wrong; the same pin into TXD is
    right, whatever the net is called."""
    res, rows = _f103_check(f103, {"USART1_TX": ["PA10", "U2.20"]})
    (v,) = res["violations"]
    assert (v["ref"], v["pin"], v["name"], v["net"]) == ("U1", "31", "PA10", "USART1_TX")
    assert v["required"] == "USART1_TX" and v["available"] == ["USART1_RX"]
    assert "U2.20 is named RXD" in v["basis"]
    res, rows = _f103_check(f103, {"USART1_TX": ["PA10", "U2.21"]})   # far end TXD
    assert res["violations"] == []
    assert rows["PA10"]["status"] == "ok" and rows["PA10"]["resolved"] == "USART1_RX"


def test_a_function_the_mcu_spells_literally_is_checked(f103):
    _, rows = _f103_check(f103, {"MOTOR_TIM1_CH2": ["PA9", "J1.1"],
                                   "FAN_TIM1_CH2": ["PA10", "J1.2"]})
    assert rows["PA9"]["status"] == "ok" and rows["PA9"]["resolved"] == "TIM1_CH2"
    assert rows["PA10"]["status"] == "violation"
    assert rows["PA10"]["required"] == "TIM1_CH2" and "TIM1_CH3" in rows["PA10"]["available"]


# --------------------------------------------------------------------------
# acceptance — two nets claiming one peripheral signal
# --------------------------------------------------------------------------

def test_two_nets_claiming_one_peripheral_signal_are_both_flagged(f103):
    """USART1_TX exists on PA9 and (remapped) on PB6 — each is fine alone."""
    res, rows = _f103_check(f103, {"USART1_TX": ["PA9", "U2.20"],
                                   "DBG_USART1_TX": ["PB6", "U3.20"]})
    assert len(res["violations"]) == 2
    for name, other, other_net in (("PA9", "PB6", "DBG_USART1_TX"),
                                   ("PB6", "PA9", "USART1_TX")):
        v = rows[name]
        assert v["status"] == "violation" and v["kind"] == "signal_conflict"
        assert v["required"] == "USART1_TX"
        assert [c["name"] for c in v["conflicts_with"]] == [other]
        assert v["conflicts_with"][0]["net"] == other_net
        assert f"net {other_net}" in v["detail"] and "claimed by 2 pins" in v["detail"]
    alone, rows = _f103_check(f103, {"DBG_USART1_TX": ["PB6", "U3.20"]})
    assert alone["violations"] == [] and rows["PB6"]["resolved"] == "USART1_TX"


def test_an_unnumbered_bus_must_land_on_one_instance(f103):
    """SCL on an I2C1 pin and SDA on an I2C2 pin: each pin has "an I2C", the
    bus has none."""
    res, rows = _f103_check(f103, {"SENSOR_I2C_SCL": ["PB6", "J1.1"],
                                   "SENSOR_I2C_SDA": ["PB11", "J1.2"]})
    assert {v["kind"] for v in res["violations"]} == {"bus_split"}
    assert {v["name"] for v in res["violations"]} == {"PB6", "PB11"}
    assert "I2C1_SCL" in rows["PB6"]["detail"] and "I2C2_SDA" in rows["PB6"]["detail"]
    res, rows = _f103_check(f103, {"SENSOR_I2C_SCL": ["PB6", "J1.1"],
                                   "SENSOR_I2C_SDA": ["PB7", "J1.2"]})
    assert res["violations"] == []
    assert (rows["PB6"]["resolved"], rows["PB7"]["resolved"]) == ("I2C1_SCL", "I2C1_SDA")
    assert "instance read from the pin's only matching function" in rows["PB6"]["basis"]


# --------------------------------------------------------------------------
# acceptance — undetermined is never a pass
# --------------------------------------------------------------------------

def test_an_undeterminable_requirement_is_undetermined_not_ok(f103):
    res, rows = _f103_check(f103, {
        "MCU_UART_TX": ["PA10", "J1.1"],       # whose TX? a header pin does not say
        "DISPLAY_SPI_DATA": ["PA7", "J1.2"],   # SPI, but DATA is not MOSI or MISO
        "I2C1_SPI1_MUX": ["PB5", "J1.3"],      # two peripherals in one name
        "DISPLAY_SPI_CS": ["PA4", "J1.4"]})    # a chip select is a GPIO
    assert res["violations"] == []
    assert res["summary"] == {"checked_pins": 4, "undetermined": 3, "ok": 1}
    tx = rows["PA10"]
    assert tx["status"] == "undetermined" and tx["candidates"] == ["USART1_RX"]
    # the facts a reader needs to settle it are in the row
    assert tx["as_named_from_the_mcu"] == "unavailable"
    assert "NOT UART_TX" in tx["reason"] and "not whose" in tx["reason"]
    assert rows["PA7"]["status"] == "undetermined" and "'DATA'" in rows["PA7"]["reason"]
    assert rows["PB5"]["status"] == "undetermined"
    assert "more than one peripheral" in rows["PB5"]["reason"]
    assert rows["PA4"]["status"] == "ok" and rows["PA4"]["required"] == "GPIO"
    assert {u["name"] for u in res["undetermined"]} == {"PA7", "PA10", "PB5"}
    assert all(u["ref"] == "U1" for u in res["undetermined"])


def test_a_uart_on_a_pin_with_no_uart_is_wrong_whichever_end_is_named(f103):
    res, _ = _f103_check(f103, {"MCU_UART_TX": ["PA5", "J1.1"]})
    (v,) = res["violations"]
    assert v["name"] == "PA5" and v["kind"] == "function_unavailable"
    assert "UART_RX or UART_TX" in v["detail"]


@needs_cli
def test_an_undetermined_pin_makes_the_verdict_incomplete(tmp_path):
    sch = tmp_path / STM.name
    sch.write_text(STM.read_text().replace('label "SPI1_SCK"', 'label "SPI1_DATA"'))
    res = MUX.check_pinmux(sch)
    assert res["verdict"] == "incomplete" and res["violations"] == []
    assert res["summary"]["undetermined"] == 1
    (u,) = res["mcus"][0]["undetermined"]
    assert (u["ref"], u["name"]) == ("U1", "PA5") and u["net"].endswith("SPI1_DATA")


# --------------------------------------------------------------------------
# acceptance — an MCU with no data source is unchecked by name
# --------------------------------------------------------------------------

def test_an_mcu_with_no_data_source_is_unchecked_by_name(monkeypatch, tmp_path):
    sch = _fake_project(monkeypatch, tmp_path, _rp2040_netlist("RP2350A"))
    res = MUX.check_pinmux(sch)
    assert res["mcus"] == [] and res["violations"] == []
    assert res["verdict"] == "incomplete"                 # NOT clean
    assert res["summary"]["mcus_unchecked"] == 1
    (u,) = res["unchecked"]
    assert (u["ref"], u["value"], u["family"], u["checked"]) == ("U1", "RP2350A", "rp2", False)
    assert "no (alternate …) function list" in u["reason"]
    assert "pin_data={'U1':" in u["reason"] and "datasheets={'U1':" in u["reason"]


def test_a_pin_function_table_the_caller_points_at_is_used_and_named(
        monkeypatch, tmp_path):
    sch = _fake_project(monkeypatch, tmp_path, _rp2040_netlist())
    table = tmp_path / "rp2040.pin_functions.json"
    table.write_text(json.dumps(_RP2040_TABLE))
    res = MUX.check_pinmux(sch, pin_data={"U1": str(table)})
    (mcu,) = res["mcus"]
    assert mcu["data_source"]["kind"] == "pin_function_table"
    assert mcu["data_source"]["origin"] == "hand-written for a test"
    assert mcu["data_source"]["file"] == str(table)
    rows = {r["name"]: r for r in mcu["pins"]}
    assert rows["GPIO0"]["status"] == "ok" and rows["GPIO0"]["resolved"] == "UART0_TX"
    (v,) = res["violations"]
    assert (v["ref"], v["pin"], v["name"], v["net"]) == ("U1", "3", "GPIO1", "UART1_TX")
    # the serial functions it does have (SR-2667: chip select is one of them)
    assert v["available"] == ["I2C0_SCL", "SPI0_CSN", "UART0_RX"]
    assert rows["GPIO2"]["status"] == "not_named"
    with pytest.raises(PM.PinMapError, match="pin_data names U9"):
        MUX.check_pinmux(sch, pin_data={"U9": str(table)})


def test_datasheet_extraction_is_the_fallback_and_is_cached(monkeypatch, tmp_path):
    from kicad_mcp.extraction import pin_function_extractor as X
    sch = _fake_project(monkeypatch, tmp_path, _rp2040_netlist("RP2350A"))
    pdf = tmp_path / "rp2040 datasheet.pdf"
    pdf.write_bytes(b"%PDF-1.4 stand-in")
    calls = []

    def fake(pdf_path, part_number_hint=None):
        calls.append((Path(pdf_path).name, part_number_hint))
        return {"ok": True, "model": "fake-model", "sliced_pages": [12, 13],
                "extraction": X.PinFunctionExtraction(
                    part_number="RP2040", package="QFN-56", overall_confidence="high",
                    pins=[X.PinFunctions(**p) for p in _RP2040_TABLE["pins"]])}

    cache = tmp_path / "cache"
    # SR-2668 (owner, 2026-11-15): ON by default; an explicit False turns it
    # off — the MCU is unchecked and the model is not called
    off = MUX.check_pinmux(sch, datasheets={"U1": str(pdf)}, cache_dir=cache,
                           extractor=fake, allow_datasheet_extraction=False)
    assert calls == [] and off["mcus"] == [] and off["verdict"] == "incomplete"
    assert "allow_datasheet_extraction=False" in off["unchecked"][0]["reason"]
    assert "warnings" not in off
    res = MUX.check_pinmux(sch, datasheets={"U1": str(pdf)}, cache_dir=cache,
                           extractor=fake)
    assert res["warnings"] and "DATASHEET EXTRACTION IN USE" in res["warnings"][0]
    assert calls == [("rp2040 datasheet.pdf", "RP2350A")]
    src = res["mcus"][0]["data_source"]
    assert src["kind"] == "datasheet_extraction"
    assert src["origin"] == "datasheet extraction (LLM)"
    assert "rp2040 datasheet.pdf" in src["detail"] and "fake-model" in src["detail"]
    assert "pages [12, 13]" in src["detail"]
    assert [v["name"] for v in res["violations"]] == ["GPIO1"]
    cached = cache / "rp2040_datasheet.pin_functions.json"
    assert json.loads(cached.read_text())["format"] == PF.TABLE_FORMAT
    # second run: the cached table, no model call, same provenance and verdict
    again = MUX.check_pinmux(sch, datasheets={"U1": str(pdf)}, cache_dir=cache,
                             extractor=fake, allow_datasheet_extraction=True)
    assert len(calls) == 1
    assert again["mcus"][0]["data_source"]["kind"] == "datasheet_extraction"
    assert again["violations"] == res["violations"]
    # a failed extraction is an unchecked MCU with the reason, not a pass
    bad = MUX.check_pinmux(sch, datasheets={"U1": str(pdf)},
                           extractor=lambda *_a, **_k: {"ok": False, "error": "no key"},
                           allow_datasheet_extraction=True)
    assert bad["mcus"] == [] and "datasheet extraction failed: no key" in \
        bad["unchecked"][0]["reason"]


def test_the_extractor_never_raises_and_refuses_an_empty_table(tmp_path):
    from kicad_mcp.extraction import pin_function_extractor as X
    assert X.extract_pin_functions(tmp_path / "nope.pdf") == {
        "ok": False, "error": f"PDF not found: {tmp_path / 'nope.pdf'}"}

    class _Usage:
        input_tokens, output_tokens = 10, 20

    class _Resp:
        usage, stop_reason = _Usage(), "end_turn"

        def __init__(self, parsed):
            self.parsed_output = parsed

    class _Client:
        def __init__(self, parsed):
            self.parsed, self.seen = parsed, None
            self.messages = self

        def parse(self, **kw):
            self.seen = kw
            return _Resp(self.parsed)

    monkey = pytest.MonkeyPatch()
    monkey.setattr(X, "find_pin_function_pages", lambda _p: [3, 4])
    monkey.setattr("kicad_mcp.extraction.pdf_slicer.slice_to_pages", lambda _p, _pg: b"%PDF")
    try:
        pdf = tmp_path / "ds.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        good = X.PinFunctionExtraction(part_number="X", pins=[
            X.PinFunctions(number="1", name="PA0", functions=["UART0_TX"])])
        client = _Client(good)
        res = X.extract_pin_functions(pdf, client=client, part_number_hint="X1")
        assert res["ok"] and res["extraction"] is good and res["sliced_pages"] == [4, 5]
        assert client.seen["output_format"] is X.PinFunctionExtraction
        assert "Part: X1" in client.seen["messages"][0]["content"][1]["text"]
        empty = X.PinFunctionExtraction(part_number="X", pins=[
            X.PinFunctions(number="1", name="PA0")])
        res = X.extract_pin_functions(pdf, client=_Client(empty))
        assert res["ok"] is False and "no function on any pin" in res["error"]
        res = X.extract_pin_functions(pdf, client=_Client(None))
        assert res["ok"] is False and "parsed_output is None" in res["error"]
    finally:
        monkey.undo()


def test_the_page_finder_reaches_the_alternate_function_tables():
    """On a real ST datasheet the pinout pass's pages stop at the package
    drawings; the pin-function pass must reach the AF tables behind them."""
    from pypdf import PdfReader

    from kicad_mcp.extraction import pin_function_extractor as X
    from kicad_mcp.extraction.page_finder import find_pinout_pages
    pdf = (Path(__file__).parent / "datasets" / "phase_10b" / "tier2_smt_jellybean"
           / "STM32F407VET6_LQFP100" / "datasheet.pdf")
    if not pdf.exists():
        pytest.skip("phase_10b datasheet corpus not present")
    reader = PdfReader(str(pdf))
    af = [i for i, p in enumerate(reader.pages)
          if "lternate function" in (t := p.extract_text() or "") and "AF7" in t]
    assert len(af) >= 5
    pages = X.find_pin_function_pages(pdf)
    assert set(af) <= set(pages) and len(pages) <= X.MAX_PAGES
    assert not set(af) <= set(find_pinout_pages(pdf) or [])     # why this finder exists


# --------------------------------------------------------------------------
# the vendor-file loaders (a few lines in each format, written here)
# --------------------------------------------------------------------------

_OPEN_PIN_DATA = """<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<Mcu Family="STM32F1" Line="STM32F103" Package="LQFP48" RefName="STM32F103C(8-B)Tx" xmlns="http://dummy.com">
    <Core>Arm Cortex-M3</Core>
    <IP InstanceName="USART1" Name="USART" Version="x"/>
    <Pin Name="VBAT" Position="1" Type="Power"/>
    <Pin Name="PC14-OSC32_IN" Position="3" Type="I/O">
        <Signal Name="RCC_OSC32_IN"/>
        <Signal IOModes="Input,Output,Analog,EVENTOUT,EXTI" Name="GPIO"/>
    </Pin>
    <Pin Name="PA5" Position="15" Type="I/O">
        <Signal Name="SPI1_SCK"/><Signal Name="ADC1_IN5"/>
    </Pin>
    <Pin Name="PA9" Position="30" Type="I/O">
        <Signal Name="TIM1_CH2"/>
        <Signal Name="USART1_TX"/>
        <Signal IOModes="Input,Output,Analog,EVENTOUT,EXTI" Name="GPIO"/>
    </Pin>
    <Pin Name="PA10" Position="31" Type="I/O"><Signal Name="USART1_RX"/></Pin>
    <Pin Name="PA13 (JTMS/SWDIO)" Position="34" Type="I/O"><Signal Name="SYS_JTMS-SWDIO"/></Pin>
</Mcu>
"""

_PINCTRL_DTSI = """/* SPDX-License-Identifier: Apache-2.0 */
#include <zephyr/dt-bindings/pinctrl/stm32f1-pinctrl.h>

&pinctrl {
	/omit-if-no-ref/ analog_pa5: analog_pa5 {
		pinmux = <STM32F1_PINMUX('A', 5, ANALOG, NO_REMAP)>;
	};
	/omit-if-no-ref/ adc1_in5_pa5: adc1_in5_pa5 {
		pinmux = <STM32F1_PINMUX('A', 5, ANALOG, NO_REMAP)>;
	};
	/omit-if-no-ref/ spi1_sck_master_pa5: spi1_sck_master_pa5 {
		pinmux = <STM32F1_PINMUX('A', 5, ALTERNATE, SPI1_REMAP0)>;
	};
	/omit-if-no-ref/ usart1_tx_pa9: usart1_tx_pa9 {
		pinmux = <STM32F1_PINMUX('A', 9, ALTERNATE, USART1_REMAP0)>;
	};
	/omit-if-no-ref/ usart1_tx_remap1_pb6: usart1_tx_remap1_pb6 {
		pinmux = <STM32F1_PINMUX('B', 6, ALTERNATE, USART1_REMAP1)>;
	};
	/omit-if-no-ref/ usart1_rx_pa10: usart1_rx_pa10 {
		pinmux = <STM32F1_PINMUX('A', 10, GPIO_IN, USART1_REMAP0)>;
	};
};
"""


def test_the_stm32_open_pin_data_loader(tmp_path):
    f = tmp_path / "STM32F103C(8-B)Tx.xml"
    f.write_text(_OPEN_PIN_DATA)
    t = PF.load_pin_data(f)
    assert t.kind == "stm32_open_pin_data" and t.origin == "vendor file"
    assert t.part == "STM32F103C(8-B)Tx" and "LQFP48" in t.detail
    assert t.functions("?", "PA9") == ["TIM1_CH2", "USART1_TX"]      # GPIO is not a function
    assert t.functions("?", "PC14") == ["RCC_OSC32_IN"]              # "PC14-OSC32_IN"
    assert t.functions("?", "PA13") == ["SYS_JTMS-SWDIO"]            # "PA13 (JTMS/SWDIO)"
    assert t.functions("?", "PB0") is None                           # not in the file
    assert t.functions("1", "VBAT") == []
    with pytest.raises(PF.PinFunctionError, match="not the <Mcu>"):
        bad = tmp_path / "x.xml"
        bad.write_text("<IP/>")
        PF.load_pin_data(bad)


def test_the_zephyr_pinctrl_loader(tmp_path):
    f = tmp_path / "stm32f103c(8-b)tx-pinctrl.dtsi"
    f.write_text(_PINCTRL_DTSI)
    t = PF.load_pin_data(f)
    assert t.kind == "zephyr_pinctrl_dtsi" and t.part == "stm32f103c(8-b)tx"
    assert t.functions("?", "PA9") == ["USART1_TX"]
    assert t.functions("?", "PB6") == ["USART1_TX"]            # the remap, de-suffixed
    assert t.functions("?", "PA5") == ["ADC1_IN5", "SPI1_SCK"]   # analog_pa5 left out; _master too
    assert t.functions("?", "PC13") is None
    with pytest.raises(PF.PinFunctionError, match="not a recognised pin-data file"):
        junk = tmp_path / "notes.txt"
        junk.write_text("hello")
        PF.load_pin_data(junk)
    with pytest.raises(PF.PinFunctionError, match="not found"):
        PF.load_pin_data(tmp_path / "absent.xml")


@needs_cli
def test_a_vendor_file_outranks_the_symbol_and_one_for_another_part_is_refused(tmp_path):
    xml = tmp_path / "f103.xml"
    xml.write_text(_OPEN_PIN_DATA)
    # six pads of 37: this cut-down file must not pass for the F103's table
    res = MUX.check_pinmux(STM, pin_data={"U1": str(xml)})
    assert res["mcus"] == [] and res["verdict"] == "incomplete"
    (u,) = res["unchecked"]
    assert u["ref"] == "U1" and "pin_data file refused" in u["reason"]
    assert "describes a different part" in u["reason"]
    # a complete table for another product line names every pad too — every
    # STM32 LQFP48 has a PA9 — so the PART the file names is what refuses it
    other = tmp_path / "STM32L451CETx.xml"
    other.write_text(_OPEN_PIN_DATA.replace("STM32F103C(8-B)Tx", "STM32L451C(C-E)Tx"))
    res = MUX.check_pinmux(STM, pin_data={"U1": str(other)})
    assert res["mcus"] == [] and "(STM32L451)" in res["unchecked"][0]["reason"]
    assert "U1 is STM32F103C8T6 (STM32F103)" in res["unchecked"][0]["reason"]
    rp = tmp_path / "rp2040.json"
    rp.write_text(json.dumps(_RP2040_TABLE))
    res = MUX.check_pinmux(STM, pin_data={"U1": str(rp)})
    assert "is for RP2040 (family rp2)" in res["unchecked"][0]["reason"]
    # the symbol's own table, round-tripped through the JSON format, IS the
    # part — and as a caller-named file it is the source that gets reported
    full = tmp_path / "f103.pin_functions.json"
    full.write_text(PF.table_json(PF.symbol_alternates_table(STM, "U1")))
    res = MUX.check_pinmux(STM, pin_data={"U1": str(full)})
    assert res["verdict"] == "clean"
    assert res["mcus"][0]["data_source"]["file"] == str(full)
    assert res["mcus"][0]["data_source"]["origin"] == "vendor-derived"


# --------------------------------------------------------------------------
# the symbol-alternates reader (shared with SR-2597)
# --------------------------------------------------------------------------

def test_symbol_alternates_reads_the_embedded_lists():
    alts = PF.symbol_alternates(STM)
    assert list(alts) == ["MCU_ST_STM32F1:STM32F103C8Tx"]       # only symbols that list any
    slot = alts["MCU_ST_STM32F1:STM32F103C8Tx"]
    assert slot["refs"] == ["U1"] and len(slot["pins"]) == 48
    by_num = {p["number"]: p for p in slot["pins"]}
    assert by_num["30"] == {"number": "30", "name": "PA9",
                            "functions": ["TIM1_CH2", "USART1_TX"]}
    assert by_num["24"]["functions"] == []                       # VDD: listed, no functions
    assert sum(len(p["functions"]) for p in slot["pins"]) == 119
    assert PF.symbol_alternates(STM, ref="U2") == {}             # the bridge lists none
    assert PF.symbol_alternates(NRF) == {}                       # nor does a Nordic symbol
    assert PF.symbol_alternates_table(NRF, "U1") is None


def test_symbol_alternates_walks_the_hierarchy_of_solar_charger():
    """Read-only on the tracked project: the MCU is on a sub-sheet."""
    alts = PF.symbol_alternates(REPO / "solar_charger" / "solar_charger.kicad_sch")
    (name,) = alts
    assert name == "MCU_ST_STM32L4:STM32L451CETx"
    assert Path(alts[name]["file"]).name == "mcu_touch_display.kicad_sch"
    assert alts[name]["refs"] == ["U1"]
    assert sum(len(p["functions"]) for p in alts[name]["pins"]) == 272
    pa9 = next(p for p in alts[name]["pins"] if p["name"] == "PA9")
    assert {"I2C1_SCL", "USART1_TX"} <= set(pa9["functions"]) and len(pa9["functions"]) == 7


def test_pad_keys():
    assert PF.pad_keys("PC14-OSC32_IN (PC14)") == {"PC14"}
    assert PF.pad_keys("NFC1/P0.09") == {"P0.09"}
    assert PF.pad_keys("P0.21/~{RESET}") == {"P0.21"}
    assert PF.pad_keys("GPIO4") == {"GPIO4"}
    assert PF.pad_keys("NRST") == {"NRST"} and PF.pad_keys("") == frozenset()


# --------------------------------------------------------------------------
# Nordic: any pin, except ...
# --------------------------------------------------------------------------

@needs_cli
def test_the_nrf_fixture_is_checked_against_the_any_pin_model():
    res = MUX.check_pinmux(NRF)
    (mcu,) = res["mcus"]
    src = mcu["data_source"]
    assert src["kind"] == "nordic_any_pin_model" and src["origin"] == "vendor model"
    rows = {r["name"]: r for r in mcu["pins"]}
    for name in ("P0.06", "P0.08", "P0.26", "P0.27", "P0.11"):
        assert rows[name]["status"] == "ok" and "any GPIO" in rows[name]["basis"]
    assert rows["P0.11"].get("resolved") is None       # SENSOR_SDA: instance is firmware's
    # SR-2585's fixture wires a net called DBG_UART1_TX; an nRF52832 has one UART
    (v,) = res["violations"]
    assert (v["ref"], v["pin"], v["name"]) == ("U1", "17", "P0.14")
    assert v["net"].endswith("DBG_UART1_TX") and "NRF52832 has no UART1" in v["detail"]
    assert res["verdict"] == "violations"


def test_nrf_analog_inputs_are_the_exception_that_is_checked():
    res, rows = _nrf_check({"VBAT_AIN": ["P0.02", "J1.1"],        # an AIN pin
                            "NTC_AIN3": ["P0.03", "J1.2"],        # AIN1, not AIN3
                            "TEMP_AIN": ["P0.06", "J1.3"],        # no analog at all
                            "ADC_DRDY": ["P0.07", "J1.4"]})       # an external ADC's line?
    assert rows["P0.02/AIN0"]["status"] == "ok"
    assert rows["P0.02/AIN0"]["candidates"] == ["AIN0"]
    assert rows["P0.03/AIN1"]["status"] == "violation"
    assert rows["P0.03/AIN1"]["required"] == "AIN3"
    assert rows["P0.06"]["status"] == "violation"
    assert "no analog input" in rows["P0.06"]["detail"]
    assert rows["P0.07"]["status"] == "undetermined"
    assert "external ADC" in rows["P0.07"]["reason"]
    assert {v["name"] for v in res["violations"]} == {"P0.03/AIN1", "P0.06"}


def test_nrf_shared_ids_missing_instances_and_conflicts():
    # nRF52: SPI0 and TWI0 are one peripheral
    res, rows = _nrf_check({"I2C0_SDA": ["P0.11", "J1.1"], "I2C0_SCL": ["P0.12", "J1.2"],
                            "SPI0_SCK": ["P0.06", "J1.3"]})
    assert {v["kind"] for v in res["violations"]} == {"shared_instance"}
    assert {v["name"] for v in res["violations"]} == {"P0.11", "P0.12", "P0.06"}
    assert "I2C0 and SPI0 are one peripheral on NRF52832" in rows["P0.06"]["detail"]
    # SPI1 beside I2C0 is fine
    res, rows = _nrf_check({"I2C0_SDA": ["P0.11", "J1.1"], "SPI1_SCK": ["P0.06", "J1.3"]})
    assert res["violations"] == []
    # two nets both called UART0_TX, direction unknown at both: still one signal
    res, rows = _nrf_check({"UART0_TX": ["P0.06", "J1.1"], "DBG_UART0_TX": ["P0.07", "J1.2"]})
    assert {v["kind"] for v in res["violations"]} == {"signal_conflict"}
    assert "by net name" in rows["P0.06"]["detail"]
    # a part whose instance list is not carried: stated, not assumed
    res, rows = _nrf_check({"UART3_TX": ["P0.06", "U2.20"]}, part="nRF52810-QFxx",
                           value="nRF52810")
    assert rows["P0.06"]["status"] == "ok" and "was not checked" in rows["P0.06"]["note"]


def test_nrf_conditional_gpio_pins_are_advisories_not_violations():
    res, _ = _nrf_check({
        "LED_A": ["NFC1/P0.09", "J1.1"],            # NFC pin used as a GPIO
        "BTN": ["P0.00/XL1", "J1.2"],               # 32 kHz crystal pin, no crystal on it
        "LED_B": ["P0.21/RESET", "J1.3"],           # the pin-reset pin
        "SPI1_SCK": ["P0.22", "J1.4"],              # SPI on a near-radio pin
        "I2C0_SDA": ["P0.26", "U2.20"]})            # I2C there is what Nordic's DK does
    assert res["violations"] == []
    kinds = {a["name"]: a["kind"] for a in res["advisories"]}
    assert kinds == {"NFC1/P0.09": "nfc_pin_as_gpio", "P0.00/XL1": "lfxo_pin_as_gpio",
                     "P0.21/~{RESET}": "reset_pin_as_gpio", "P0.22": "low_frequency_pin"}
    assert all(a["ref"] == "U1" and a["net"] for a in res["advisories"])
    # a crystal on XL1 and a reset net on the reset pin are the intended use
    xtal = ("32.768kHz", "Device", "Crystal", [("1", "1", "passive"), ("2", "2", "passive")])
    res, _ = _nrf_check({"XL1": ["P0.00/XL1", "Y1.1"], "NRF_RESET": ["P0.21/RESET", "J1.1"]},
                        extra={"Y1": xtal, "J1": _HEADER})
    assert res["advisories"] == [] and res["violations"] == []


# --------------------------------------------------------------------------
# the real board
# --------------------------------------------------------------------------

@needs_cli
def test_solar_charger_on_a_temp_copy(tmp_path):
    proj = tmp_path / "solar_charger"
    shutil.copytree(REPO / "solar_charger", proj,
                    ignore=shutil.ignore_patterns("*.zip", "Gerber*", "*.pdf",
                                                  "Components", "*.kicad_pcb"))
    res = MUX.check_pinmux(proj / "solar_charger.kicad_pro")
    (mcu,) = res["mcus"]
    assert mcu["ref"] == "U1" and mcu["value"] == "STM32L451CET6TR"
    src = mcu["data_source"]
    assert src["kind"] == "kicad_symbol_alternates" and src["functions"] == 272
    assert Path(src["file"]).name == "mcu_touch_display.kicad_sch"
    rows = {r["name"]: r for r in mcu["pins"]}
    # the instance SR-2585 could not name is read off the pin
    assert rows["PA9"]["net"] == "BQ25622_I2C_SCL" and rows["PA9"]["resolved"] == "I2C1_SCL"
    assert rows["PA10"]["resolved"] == "I2C1_SDA"
    assert rows["PB13"]["resolved"] == "SPI2_SCK"
    assert res["violations"] == [] and res["unchecked"] == []
    # UARTs end on series resistors, so whose TX is not readable: undetermined,
    # and the board is NOT reported clean
    assert res["verdict"] == "incomplete"
    und = {u["name"]: u for u in mcu["undetermined"]}
    assert set(und) == {"PB6", "PB7", "PB10", "PB11", "PB15"}
    assert und["PB6"]["candidates"] == ["USART1_TX"]
    assert und["PB6"]["as_named_from_the_mcu"] == "available"
    # SR-2618 (fixed): the LPUART pair was crossed at U1 — MCU_LPUART_TX sat on
    # PB10, which is LPUART1_RX only. Each pad now carries the function its
    # net names from the MCU's side; the far end is still an unnamed header
    # pin past a series resistor, so whose TX stays unread (undetermined).
    assert und["PB10"]["net"].endswith("/MCU_LPUART_RX")
    assert und["PB10"]["candidates"] == ["LPUART1_RX"]
    assert und["PB10"]["as_named_from_the_mcu"] == "available"
    assert und["PB11"]["net"].endswith("/MCU_LPUART_TX")
    assert und["PB11"]["candidates"] == ["LPUART1_TX"]
    assert und["PB11"]["as_named_from_the_mcu"] == "available"
    assert mcu["summary"] == {"checked_pins": 34, "not_named": 25, "undetermined": 5,
                              "ok": 4}
    assert mcu["skipped"]["fixed_function"] == ["7 NRST"]


# --------------------------------------------------------------------------
# the MCP seam
# --------------------------------------------------------------------------

def test_the_tool_is_registered_grouped_and_documented():
    from kicad_mcp import server
    (tool,) = [t for t in server.mcp._tool_manager.list_tools()
               if t.name == "check_pinmux"]
    props = tool.parameters["properties"]
    assert set(props) == {"project_path", "ref", "pin_data", "datasheets", "cache_dir",
                          "allow_datasheet_extraction"}
    assert tool.parameters["required"] == ["project_path"]
    assert len(tool.description) <= 2000            # the client cuts at 2048 (SR-2196)
    for word in ("data_source", "STM32_open_pin_data", "pinctrl.dtsi", "(alternate",
                 "vendor-derived", "Nordic", "datasheets", "unchecked", "undetermined",
                 "NOT a pass", "signal_conflict", "function_unavailable", "verdict"):
        assert word in tool.description, word
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    home = [name for name, g in groups.items() if "check_pinmux" in g["tools"]]
    assert home == [name for name, g in groups.items() if "export_pin_map" in g["tools"]]
    assert server.check_pinmux.__module__ == "silkroute.server.tools.firmware"


@needs_cli
def test_the_registered_tool_checks_and_refuses_as_an_input_error(tmp_path):
    from kicad_mcp import server
    call = server.mcp._tool_manager.call_tool
    res = asyncio.run(call("check_pinmux", {"project_path": str(STM)}))
    assert res["ok"] is True and res["verdict"] == "clean"
    assert res["mcus"] == MUX.check_pinmux(STM)["mcus"]
    sch = tmp_path / STM.name
    sch.write_text(STM.read_text().replace('label "SPI1_SCK"', 'label "USART3_TX"'))
    wrong = asyncio.run(call("check_pinmux", {"project_path": str(sch), "ref": "U1"}))
    assert wrong["verdict"] == "violations"
    assert [(v["ref"], v["name"]) for v in wrong["violations"]] == [("U1", "PA5")]
    bad = asyncio.run(call("check_pinmux", {"project_path": str(STM), "ref": "U2"}))
    assert bad["ok"] is False and bad["error_type"] == "input"
    assert "U2 (CP2102N) is not recognisably an MCU" in bad["reason"]
    stray = asyncio.run(call("check_pinmux", {"project_path": str(STM),
                                              "pin_data": {"U7": "/nowhere.xml"}}))
    assert stray["ok"] is False and "pin_data names U7" in stray["reason"]
