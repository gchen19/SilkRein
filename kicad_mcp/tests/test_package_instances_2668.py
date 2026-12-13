"""SR-2668 — an extracted pin table loses the functions of peripheral instances
the package does not have.

The SR-2617 bench's only false "can carry" pairs (6 of 40 serial pairs on
STM32L412 WLCSP36) were USART3 / I2C2 / SPI2: printed in the die-level AF
table, absent on the 36-ball package. These tests replay the SAME recorded
live extractions (no API call) through the drop and score them against ST's
open pin data, then drive it through ``datasheet_table`` and the registered
``check_pinmux`` tool.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from kicad_mcp.extraction import pin_function_extractor as X
from kicad_mcp.extraction.package_instances import drop_absent_instances, instance_of
from kicad_mcp.extraction.pin_function_bench import score_extraction
from kicad_mcp.firmware import pin_functions as PF
from kicad_mcp.firmware import pinmux as MUX


@pytest.fixture(autouse=True)
def _no_implicit_api_spend(monkeypatch):
    """SR-2668: the datasheet pass is ON by default, so a test that passed
    ``datasheets=`` without a stub extractor would build a live client from
    the environment. With no key there it fails instead of spending."""
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)


DATA = Path(__file__).parent / "datasets" / "pin_function_bench_2617"
REC = DATA / "recorded"
XMLS = {"F407": "STM32F407V(E-G)Tx.xml", "L431": "STM32L431C(B-C)Tx.xml",
        "L412": "STM32L412T8Yx.xml"}


def _pins(name: str) -> list[dict]:
    return json.loads((REC / f"{name}.json").read_text(encoding="utf-8"))["extraction"]["pins"]


# --------------------------------------------------------------------------
# the recorded bench, replayed through the drop
# --------------------------------------------------------------------------

# (serial tp, fp, fn), (all tp, fp, fn) after the drop, and what was dropped.
# Before (SR-2617's EXPECTED): F407 (58,0,0)/(352,4,21); L431 (56,0,0)/(246,4,0);
# L412 (34,6,0)/(161,9,0).
# Serial TPs 64/63/37 since SR-2667 also reads ST's SPIn_NSS as `cs` (was 58/56/34).
AFTER = {
    "F407": ((64, 0, 0), (352, 4, 21), {}),
    "L431": ((63, 0, 0), (246, 2, 0), {"SDMMC1": 2}),
    "L412": ((37, 0, 0), (161, 0, 0), {"I2C2": 1, "SPI2": 1, "USART3": 5}),
}


@pytest.mark.parametrize("name", sorted(AFTER))
def test_the_recorded_extraction_after_the_drop(name):
    kept, dropped = drop_absent_instances(_pins(name))
    s = score_extraction(kept, DATA / XMLS[name])
    (stp, sfp, sfn), (atp, afp, afn), want = AFTER[name]
    ser, al = s["serial"], s["all"]
    assert (ser["true_pos"], ser["false_pos"], ser["false_neg"]) == (stp, sfp, sfn)
    assert (al["true_pos"], al["false_pos"], al["false_neg"]) == (atp, afp, afn)
    assert {d["instance"]: len(d["functions"]) for d in dropped} == want
    # nothing the package HAS was dropped: recall is untouched
    assert ser["recall"] == 1.0
    assert al["error_counts"]["instance_not_in_package"] == 0
    for d in dropped:
        assert d["evidence"] == "completeness" and d["reason"]


def test_every_l412_drop_is_an_instance_st_says_the_package_lacks():
    """The drop is judged against the oracle's own ``<IP>`` list, not against
    the scorer: each dropped instance is absent from it, each kept one present."""
    from kicad_mcp.extraction.pin_function_bench import _ip_instances
    ips = _ip_instances(DATA / XMLS["L412"])
    kept, dropped = drop_absent_instances(_pins("L412"))
    assert {d["instance"] for d in dropped} == {"I2C2", "SPI2", "USART3"}
    assert not {d["instance"] for d in dropped} & ips
    kept_serial = {instance_of(f)[1] for e in kept for f in e["functions"]
                   if instance_of(f) and instance_of(f)[0] in ("USART", "LPUART", "I2C", "SPI")}
    assert kept_serial == {"USART1", "USART2", "LPUART1", "I2C1", "I2C3", "SPI1"}
    assert kept_serial <= ips


def test_rp2040_spi_rx_tx_spelling_is_a_complete_spi():
    """RP2040 prints MISO/MOSI as SPIn RX/TX: SPI0/SPI1 must not look incomplete."""
    _, dropped = drop_absent_instances(_pins("RP2040"))
    assert dropped == []


# --------------------------------------------------------------------------
# the rule itself
# --------------------------------------------------------------------------

_TINY = [{"number": "1", "name": "PA0", "functions": ["USART1_TX", "I2C2_SCL"]},
         {"number": "2", "name": "PA1", "functions": ["USART1_RX", "I2C1_SCL"]},
         {"number": "3", "name": "PA2", "functions": ["I2C1_SDA", "SDMMC1_D4 / TIM2_CH1"]}]


def test_completeness_alone_drops_the_half_bonded_instance():
    kept, dropped = drop_absent_instances(_TINY)
    assert [d["instance"] for d in dropped] == ["I2C2", "SDMMC1"]
    assert kept[0]["functions"] == ["USART1_TX"]
    assert kept[2]["functions"] == ["I2C1_SDA", "TIM2_CH1"]     # a/b cell keeps b
    assert dropped[0]["functions"] == ["PA0:I2C2_SCL"]
    assert "only SCL of I2C2" in dropped[0]["reason"]
    assert _TINY[0]["functions"] == ["USART1_TX", "I2C2_SCL"]   # input not mutated


def test_a_feature_count_confirms_vetoes_or_zeroes():
    # count met by the complete instance: dropped, both kinds of evidence named
    _, d = drop_absent_instances(_TINY, {"I2C": 1})
    assert d[0]["instance"] == "I2C2" and d[0]["evidence"] == "completeness+feature_count"
    # the table says 2 I2Cs: I2C2 may be usable half-bonded — kept
    kept, d = drop_absent_instances(_TINY, {"I 2C": 2})
    assert "I2C2_SCL" in kept[0]["functions"] and [x["instance"] for x in d] == ["SDMMC1"]
    # a count of 0 drops even an instance with no completeness rule
    kept, d = drop_absent_instances(_TINY, {"TIM": 0})
    assert "TIM2" in [x["instance"] for x in d] and kept[2]["functions"] == ["I2C1_SDA"]
    assert next(x for x in d if x["instance"] == "TIM2")["evidence"] == "feature_count"


def test_kinds_without_a_rule_are_never_dropped_on_completeness():
    rows = [{"number": "1", "name": "PA0", "functions": ["TIM5_CH1", "ADC1_IN5"]}]
    assert drop_absent_instances(rows) == (rows, [])


# --------------------------------------------------------------------------
# the product path: datasheet_table, the cache, and check_pinmux
# --------------------------------------------------------------------------

def _l412_extractor(*_a, **_k):
    rec = json.loads((REC / "L412.json").read_text(encoding="utf-8"))["extraction"]
    return {"ok": True, "model": "recorded", "sliced_pages": [1],
            "extraction": X.PinFunctionExtraction(**rec)}


def test_datasheet_table_drops_and_records_it_in_the_cache(tmp_path):
    table, err = X.datasheet_table(tmp_path / "l412.pdf", part="STM32L412T8",
                                   cache_dir=tmp_path, extractor=_l412_extractor)
    assert err is None and table.confirmed is False
    assert "I2C2_SCL" not in table.functions("", "PB10")
    assert {"TIM2_CH3", "LPUART1_RX"} <= set(table.functions("", "PB10"))
    assert [d["instance"] for d in table.dropped_instances] == ["I2C2", "SPI2", "USART3"]
    assert any("dropped USART3" in n and "[instance drop]" in n for n in table.notes)
    assert table.describe()["dropped_instances"] == table.dropped_instances
    cached = tmp_path / "l412.pin_functions.json"
    data = json.loads(cached.read_text())
    assert [d["instance"] for d in data["dropped_instances"]] == ["I2C2", "SPI2", "USART3"]
    again = PF.load_table_json(cached)
    assert again.dropped_instances == table.dropped_instances
    # re-reading the filtered cache drops nothing more
    t2, _ = X.datasheet_table(tmp_path / "l412.pdf", cache_dir=tmp_path,
                              extractor=lambda *a, **k: pytest.fail("model called"))
    assert t2.entries == table.entries and t2.dropped_instances == table.dropped_instances


def test_a_pre_2668_cache_is_filtered_on_read_and_a_reviewed_one_is_not(tmp_path):
    rec = json.loads((REC / "L412.json").read_text(encoding="utf-8"))["extraction"]
    cached = tmp_path / "l412.pin_functions.json"
    raw = {"format": PF.TABLE_FORMAT, "kind": "datasheet_extraction",
           "origin": "datasheet extraction (LLM)", "part": rec["part_number"],
           "reviewed": False, "pins": rec["pins"]}
    cached.write_text(json.dumps(raw))
    t, _ = X.datasheet_table(tmp_path / "l412.pdf", cache_dir=tmp_path,
                             extractor=lambda *a, **k: pytest.fail("model called"))
    assert "I2C2_SCL" not in t.functions("", "PB10") and t.dropped_instances
    cached.write_text(json.dumps({**raw, "reviewed": True}))
    t, _ = X.datasheet_table(tmp_path / "l412.pdf", cache_dir=tmp_path,
                             extractor=lambda *a, **k: pytest.fail("model called"))
    assert "I2C2_SCL" in t.functions("", "PB10") and t.dropped_instances == []


def _l412_netlist(nets: dict[str, str]) -> dict:
    xml = PF.load_stm32_open_pin_data(DATA / XMLS["L412"])
    num = {e["name"].split()[0].split("-")[0]: e["number"] for e in xml.entries}
    pins = [{"num": e["number"], "name": e["name"],
             "type": "power_in" if e["name"].startswith(("VDD", "VSS")) else "bidirectional"}
            for e in xml.entries]
    comp = lambda v, lib, p: {"value": v, "lib": lib, "part": p,  # noqa: E731
                              "description": "", "keywords": ""}
    return {"components": {"U1": comp("STM32L412T8Y6", "MCU_Custom", "STM32L412T8Yx"),
                           "J1": comp("Conn", "Connector_Generic", "Conn_01x04")},
            "libparts": {("MCU_Custom", "STM32L412T8Yx"): pins,
                         ("Connector_Generic", "Conn_01x04"): [
                             {"num": str(i), "name": f"Pin_{i}", "type": "passive"}
                             for i in range(1, 5)]},
            "nets": {net: [{"ref": "U1", "pin": num[pad], "pinfunction": "",
                            "pintype": "bidirectional"},
                           {"ref": "J1", "pin": str(i + 1), "pinfunction": "",
                            "pintype": "passive"}]
                     for i, (net, pad) in enumerate(nets.items())}}


def test_the_registered_tool_reports_the_absent_instance_as_a_violation(monkeypatch, tmp_path):
    """Through the MCP seam: an STM32L412 WLCSP36 whose I2C2_SCL net sits on
    PB10. Before SR-2668 the unreviewed extraction said PB10 CAN carry it
    (demoted to undetermined); now the drop leaves PB10 without I2C2, so it
    is the violation ST's own file reports — and the drop is in the result."""
    from kicad_mcp import server
    sch = tmp_path / "brd.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (lib_symbols))\n')
    monkeypatch.setattr(MUX, "load_netlist", lambda _s, cli=None: _l412_netlist(
        {"I2C2_SCL": "PB10", "USART1_TX": "PA9"}))
    pdf = tmp_path / "l412.pdf"
    pdf.write_bytes(b"%PDF-1.4 stand-in")
    cache = tmp_path / "cache"
    cache.mkdir()
    rec = json.loads((REC / "L412.json").read_text(encoding="utf-8"))["extraction"]
    (cache / "l412.pin_functions.json").write_text(json.dumps({
        "format": PF.TABLE_FORMAT, "kind": "datasheet_extraction",
        "origin": "datasheet extraction (LLM)", "part": rec["part_number"],
        "reviewed": False, "pins": rec["pins"]}))
    res = asyncio.run(server.mcp._tool_manager.call_tool("check_pinmux", {
        "project_path": str(sch), "datasheets": {"U1": str(pdf)},
        "cache_dir": str(cache), "allow_datasheet_extraction": True}))
    (mcu,) = res["mcus"]
    rows = {r["net"]: r for r in mcu["pins"]}
    assert rows["I2C2_SCL"]["status"] == "violation"
    assert [v["net"] for v in res["violations"]] == ["I2C2_SCL"]
    assert rows["USART1_TX"]["status"] == "undetermined"        # still unreviewed
    src = mcu["data_source"]
    assert [d["instance"] for d in src["dropped_instances"]] == ["I2C2", "SPI2", "USART3"]


def test_the_default_on_pass_never_builds_a_client_from_a_cached_table(monkeypatch, tmp_path):
    """ON by default (owner, 2026-11-15): ``datasheets=`` alone runs the pass.
    With a cached table it must not construct an API client at all, and an
    explicit False still turns it off."""
    anthropic = pytest.importorskip("anthropic")
    monkeypatch.setattr(anthropic, "Anthropic",
                        lambda *a, **k: pytest.fail("a live client was built"))
    sch = tmp_path / "brd.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (lib_symbols))\n')
    monkeypatch.setattr(MUX, "load_netlist", lambda _s, cli=None: _l412_netlist(
        {"I2C2_SCL": "PB10"}))
    pdf = tmp_path / "l412.pdf"
    pdf.write_bytes(b"%PDF-1.4 stand-in")
    rec = json.loads((REC / "L412.json").read_text(encoding="utf-8"))["extraction"]
    (tmp_path / "l412.pin_functions.json").write_text(json.dumps({
        "format": PF.TABLE_FORMAT, "kind": "datasheet_extraction",
        "origin": "datasheet extraction (LLM)", "part": rec["part_number"],
        "reviewed": False, "pins": rec["pins"]}))
    res = MUX.check_pinmux(sch, datasheets={"U1": str(pdf)}, cache_dir=tmp_path)
    assert res["mcus"] and "DATASHEET EXTRACTION IN USE" in res["warnings"][0]
    assert res["violations"][0]["net"] == "I2C2_SCL"
    off = MUX.check_pinmux(sch, datasheets={"U1": str(pdf)}, cache_dir=tmp_path,
                           allow_datasheet_extraction=False)
    assert off["mcus"] == [] and "allow_datasheet_extraction=False" in \
        off["unchecked"][0]["reason"]
