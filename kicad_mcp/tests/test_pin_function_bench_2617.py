"""SR-2617 — the datasheet pin-function pass, benched against ST's own pin data.

The live bench (``scripts/bench_pin_functions_2617.py``) ran the real
extraction on three STM32 datasheets and recorded the parsed output under
``tests/datasets/pin_function_bench_2617/recorded/``. These tests replay those
recordings against the committed ``STM32_open_pin_data`` XMLs — no API call —
so the numbers the gating decision rests on are re-derived in CI, and a change
to the scorer or the loaders that moves them fails here.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.extraction import pin_function_extractor as X
from kicad_mcp.extraction.pin_function_bench import canonical, score_extraction, serial_keys
from kicad_mcp.firmware import pin_functions as PF

DATA = Path(__file__).parent / "datasets" / "pin_function_bench_2617"
REC = DATA / "recorded"
XMLS = {"F407": "STM32F407V(E-G)Tx.xml", "L431": "STM32L431C(B-C)Tx.xml",
        "L412": "STM32L412T8Yx.xml"}


def _rec(name: str) -> dict:
    return json.loads((REC / f"{name}.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------
# the live path: streamed, because the SDK refuses it otherwise
# --------------------------------------------------------------------------

def test_a_real_sdk_client_is_not_refused_before_the_request(tmp_path, monkeypatch):
    """With max_tokens=32000 the anthropic SDK raises 'Streaming is required'
    on a non-streaming call before sending anything: every live run of this
    pass failed in 0 s while the stubbed tests passed. The pass must stream."""
    anthropic = pytest.importorskip("anthropic")
    monkeypatch.setattr(X, "find_pin_function_pages", lambda _p: [0])
    monkeypatch.setattr("kicad_mcp.extraction.pdf_slicer.slice_to_pages",
                        lambda _p, _pg: b"%PDF")
    pdf = tmp_path / "ds.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    client = anthropic.Anthropic(api_key="sk-test", base_url="http://127.0.0.1:9",
                                 max_retries=0)
    res = X.extract_pin_functions(pdf, client=client)
    assert res["ok"] is False
    assert "Streaming is required" not in res["error"]
    assert "Connection" in res["error"] or "connect" in res["error"].lower()


def test_a_streaming_client_is_streamed(tmp_path, monkeypatch):
    pytest.importorskip("anthropic")
    seen = {}

    class _Final:
        usage, stop_reason = type("U", (), {"input_tokens": 1, "output_tokens": 2})(), "end_turn"
        parsed_output = X.PinFunctionExtraction(part_number="X", pins=[
            X.PinFunctions(number="1", name="PA0", functions=["USART2_CTS"])])

    class _Stream:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return _Final()

    class _Messages:
        def stream(self, **kw):
            seen.update(kw)
            return _Stream()

        def parse(self, **kw):           # pragma: no cover - must not be used
            pytest.fail("non-streaming path used")

    client = type("C", (), {"messages": _Messages()})()
    monkeypatch.setattr(X, "find_pin_function_pages", lambda _p: [0])
    monkeypatch.setattr("kicad_mcp.extraction.pdf_slicer.slice_to_pages",
                        lambda _p, _pg: b"%PDF")
    pdf = tmp_path / "ds.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    res = X.extract_pin_functions(pdf, client=client, max_tokens=5)
    assert res["ok"] and res["extraction"].pins[0].functions == ["USART2_CTS"]
    assert seen["max_tokens"] == 5
    schema = seen["output_config"]["format"]["schema"]
    assert set(schema["properties"]) == set(X.PinFunctionExtraction.model_fields)


# --------------------------------------------------------------------------
# the oracle: the committed XMLs ARE KiCad's symbol alternates
# --------------------------------------------------------------------------

def test_the_scorer_canonicalises_spelling_not_meaning():
    assert canonical("ADC123_IN10") == {"ADC1_IN10", "ADC2_IN10", "ADC3_IN10"}
    assert canonical("SYS_JTMS-SWDIO") == {"JTMS", "SWDIO"} == canonical("JTMS/SWDIO")
    assert canonical("USART2_RTS_DE") == {"USART2_RTS", "USART2_DE"}
    assert canonical("TIM2_CH1_ETR") == {"TIM2_CH1", "TIM2_ETR"}
    assert canonical("ETH_MII_RX_D0") == {"ETH_RXD0"} and canonical("EVENTOUT") == set()
    assert canonical("OTG_FS_DM") == canonical("USB_OTG_FS_DM")
    assert canonical("SPI1_SCK / I2S1_CK") == {"SPI1_SCK", "I2S1_CK"}
    assert serial_keys("USART1_TX") == {"USART1_TX"}
    assert serial_keys("LPUART1_RX") == {"LPUART1_RX"}
    assert serial_keys("TIM2_CH1") == set()


@pytest.mark.parametrize("name", sorted(XMLS))
def test_the_xml_scores_itself_perfectly(name):
    t = PF.load_stm32_open_pin_data(DATA / XMLS[name])
    s = score_extraction(t, DATA / XMLS[name])
    for vocab in ("serial", "all"):
        assert s[vocab]["precision"] == 1.0 and s[vocab]["recall"] == 1.0
    assert s["pins"]["coverage"] == 1.0 and s["pins"]["wrong_number"] == []


def test_the_scorer_names_each_error_kind():
    xml = DATA / XMLS["L431"]
    t = PF.load_stm32_open_pin_data(xml)
    entries = [dict(e, functions=list(e["functions"])) for e in t.entries]
    by = {e["name"]: e for e in entries}
    by["PA9"]["functions"].remove("USART1_TX")                 # missed
    by["PA10"]["functions"].append("USART1_TX")                # wrong pin
    by["PA2"]["functions"] += ["UART7_TX", "TIM2_CH9"]         # no UART7; no CH9
    by["PA3"]["number"] = "99"                                 # wrong number
    entries = [e for e in entries if e["name"] != "PB6"]       # pin missing
    entries.append({"number": "200", "name": "PG9", "functions": ["USART6_RX"]})
    s = score_extraction(entries, xml)["serial"]["errors"]
    assert "PA9:USART1_TX" in s["missed_function"]
    assert any(x.startswith("PA10:USART1_TX") for x in s["wrong_pin"])
    assert s["instance_not_in_package"] == ["PA2:UART7_TX"] and s["invented"] == []
    assert score_extraction(entries, xml)["all"]["errors"]["invented"] == ["PA2:TIM2_CH9"]
    assert "PG9:USART6_RX" in s["pad_not_in_package"]
    assert any(x.startswith("PB6:") for x in s["pin_missing"])
    assert score_extraction(entries, xml)["pins"]["wrong_number"] == [
        "PA3: extracted '99', XML '13'"]


# --------------------------------------------------------------------------
# the recorded live runs, replayed: the numbers the gate rests on
# --------------------------------------------------------------------------

# (serial tp, fp, fn), its fp kinds, (all tp, fp, fn) — from the live run of
# 2026-11-11 (claude-opus-4-8, $1.93 for the three). A scorer or loader
# change that moves one of these has to say why here.
# SR-2667: serial tp +6 / +7 / +3 — ``SPIn_NSS`` is now read as SPI chip select
# (signal ``cs``) on both sides, with no new false positive.
EXPECTED = {
    "F407": ((64, 0, 0), {}, (352, 4, 21)),
    "L431": ((63, 0, 0), {}, (246, 4, 0)),
    "L412": ((37, 6, 0), {"instance_not_in_package": 6}, (161, 9, 0)),
}


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_the_recorded_extraction_scores_what_the_bench_reported(name):
    rec = _rec(name)
    assert rec["format"] == "kicad_mcp.pin_function_bench_2617/1"
    assert set(rec) >= {"model", "sliced_pages", "usage", "usd", "extraction"}
    s = score_extraction(rec["extraction"]["pins"], DATA / XMLS[name])
    (stp, sfp, sfn), kinds, (atp, afp, afn) = EXPECTED[name]
    ser = s["serial"]
    assert (ser["true_pos"], ser["false_pos"], ser["false_neg"]) == (stp, sfp, sfn)
    assert {k: v for k, v in ser["error_counts"].items() if v} == kinds
    al = s["all"]
    assert (al["true_pos"], al["false_pos"], al["false_neg"]) == (atp, afp, afn)
    # every GPIO pad found, every pin number (WLCSP ball names too) right
    assert s["pins"]["coverage"] == 1.0
    assert s["pins"]["wrong_number"] == [] and s["pins"]["pads_not_in_package"] == []


def test_the_bench_stayed_inside_its_budget():
    ledger = json.loads((REC / "ledger.json").read_text(encoding="utf-8"))
    assert ledger["total_usd"] <= ledger["cap_usd"] <= 5.0
    assert all(c["ok"] for c in ledger["calls"])


def test_the_recordings_carry_no_secret_or_response_id():
    for f in REC.glob("*.json"):
        text = f.read_text(encoding="utf-8")
        assert "sk-ant" not in text and "msg_" not in text and "req_" not in text, f.name


# --------------------------------------------------------------------------
# what the numbers decide: off by default, and never "ok" unreviewed
# --------------------------------------------------------------------------

def _l412_check(table, nets):
    """The real STM32L412T8Yx (WLCSP36) pinout, wired by pad name, checked
    against ``table``."""
    from kicad_mcp.firmware import pin_map as PM
    from kicad_mcp.firmware import pinmux as MUX
    xml = PF.load_stm32_open_pin_data(DATA / XMLS["L412"])
    num = {e["name"].split()[0].split("-")[0]: e["number"] for e in xml.entries}
    pins = [{"num": e["number"], "name": e["name"],
             "type": "power_in" if e["name"].startswith(("VDD", "VSS")) else "bidirectional"}
            for e in xml.entries]
    comp = lambda v, lib, p: {"value": v, "lib": lib, "part": p,  # noqa: E731
                              "description": "", "keywords": ""}
    nl = {"components": {"U1": comp("STM32L412T8Y6", "MCU_ST_STM32L4", "STM32L412T8Yx"),
                         "J1": comp("Conn", "Connector_Generic", "Conn_01x04")},
          "libparts": {("MCU_ST_STM32L4", "STM32L412T8Yx"): pins,
                       ("Connector_Generic", "Conn_01x04"): [
                           {"num": str(i), "name": f"Pin_{i}", "type": "passive"}
                           for i in range(1, 5)]},
          "nets": {net: [{"ref": "U1", "pin": num[pad], "pinfunction": "",
                          "pintype": "bidirectional"},
                         {"ref": "J1", "pin": str(i + 1), "pinfunction": "",
                          "pintype": "passive"}]
                   for i, (net, pad) in enumerate(nets.items())}}
    pm = PM.build_pin_map(nl, ref="U1")
    res = MUX.check_mcu(pm["mcus"][0], pm, table)
    return res, {r["net"]: r for r in res["pins"]}


def test_an_unreviewed_extraction_cannot_pass_the_pin_its_package_lacks(tmp_path):
    """I2C2_SCL on PB10 of a WLCSP36 STM32L412: the die's AF table lists it,
    the package has no I2C2. ST's file says violation; the recorded LLM
    extraction says the pin can carry it — so its 'ok' must not stand."""
    nets = {"I2C2_SCL": "PB10", "I2C1_SCL": "PA0"}
    _, vendor = _l412_check(PF.load_stm32_open_pin_data(DATA / XMLS["L412"]), nets)
    assert vendor["I2C2_SCL"]["status"] == "violation"

    rec = _rec("L412")["extraction"]
    path = tmp_path / "l412.pin_functions.json"
    path.write_text(json.dumps({
        "format": PF.TABLE_FORMAT, "kind": "datasheet_extraction",
        "origin": "datasheet extraction (LLM)", "part": rec["part_number"],
        "reviewed": False, "pins": rec["pins"]}), encoding="utf-8")
    table = PF.load_table_json(path)
    assert table.confirmed is False and table.describe()["confirmed"] is False
    res, rows = _l412_check(table, nets)
    assert rows["I2C2_SCL"]["status"] == "undetermined"
    assert rows["I2C2_SCL"]["kind"] == "unconfirmed" and "I2C2_SCL" in rows["I2C2_SCL"]["reason"]
    # recall was 1.0: a 'cannot carry' from the extraction is still a violation
    assert rows["I2C1_SCL"]["status"] == "violation"
    assert res["summary"].get("ok", 0) == 0

    # a person read the JSON and signed it off: now it is trusted as written
    # (and here, wrongly) — which is why "reviewed" is the person's call
    data = json.loads(path.read_text())
    data["reviewed"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    _, rows = _l412_check(PF.load_table_json(path), nets)
    assert rows["I2C2_SCL"]["status"] == "ok"


def test_the_extractor_writes_its_table_unreviewed(tmp_path):
    rec = _rec("L431")["extraction"]
    ex = X.PinFunctionExtraction(**rec)
    table, err = X.datasheet_table(
        tmp_path / "ds.pdf", part="STM32L431CC", cache_dir=tmp_path,
        extractor=lambda *_a, **_k: {"ok": True, "model": "m", "sliced_pages": [1],
                                     "extraction": ex})
    assert err is None and table.confirmed is False
    cached = json.loads((tmp_path / "ds.pin_functions.json").read_text())
    assert cached["reviewed"] is False
    assert PF.load_table_json(tmp_path / "ds.pin_functions.json").confirmed is False


def test_check_pinmux_reads_the_datasheet_rts_de_spelling():
    """ST datasheets print ``USART2_RTS_DE``; ST's tool, ``USART2_RTS`` +
    ``USART2_DE``. check_pinmux must read either as RTS."""
    from kicad_mcp.firmware.pinmux import _parse_function
    assert [p["signal"] for p in _parse_function("USART2_RTS_DE")] == ["rts"]
    assert [p["signal"] for p in _parse_function("LPUART1_RTS_DE")] == ["rts"]


def test_the_rp2040_eyeball_run_matches_its_function_select_table():
    """The non-ST part (SR-2617 item 4). RP2040's GPIO function-select table
    (datasheet §2.19.2) is periodic, so its UART/I2C/SPI columns are a
    formula; the recorded extraction (pages given by hand — the finder chose
    two pages, neither the table) matches it on all 30 GPIOs, 90 pairs, up to
    the case of ``CSn``. Since SR-2667 check_pinmux reads all 90: RP2040 spells
    MISO/MOSI as SPIn RX/TX (controller mode) and chip select as CSn."""
    rec = _rec("RP2040")
    got = {p["name"]: {f.upper() for f in p["functions"]}
           for p in rec["extraction"]["pins"] if p["name"].startswith("GPIO")}
    assert len(got) == 30
    readable = 0
    for g in range(30):
        want = {f"SPI{(g // 8) % 2}_{('RX', 'CSN', 'SCK', 'TX')[g % 4]}",
                f"UART{((g // 4 + 1) // 2) % 2}_{('TX', 'RX', 'CTS', 'RTS')[g % 4]}",
                f"I2C{(g // 2) % 2}_{('SDA', 'SCL')[g % 2]}"}
        have = {f for f in got[f"GPIO{g}"] if f.startswith(("SPI", "UART", "I2C"))}
        assert have == want, g
        readable += sum(1 for f in want if serial_keys(f))
    assert readable == 90
    assert serial_keys("SPI0_RX") == {"SPI0_MISO"} and serial_keys("SPI1_TX") == {"SPI1_MOSI"}
    assert serial_keys("SPI0_CSn") == {"SPI0_CS"} == serial_keys("SPI0_NSS")


def test_the_rp2040_extraction_scores_against_the_built_in_table():
    """SR-2667: the built-in table is the oracle for the recorded RP2040 run.
    Serial: all 90 pairs, nothing invented or missed; the same over every
    function the table lists (PWM, SIO, PIO, clocks, USB, ADC)."""
    from kicad_mcp.firmware.rp2040_functions import rp2040_table
    s = score_extraction(_rec("RP2040")["extraction"]["pins"], rp2040_table())
    ser = s["serial"]
    assert (ser["true_pos"], ser["false_pos"], ser["false_neg"]) == (90, 0, 0)
    assert s["all"]["false_pos"] == 0 and s["all"]["false_neg"] == 0
    assert s["pins"]["coverage"] == 1.0 and s["pins"]["wrong_number"] == []
    assert s["xml"] == "builtin_rp2040_function_select"
