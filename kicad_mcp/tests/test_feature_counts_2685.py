"""SR-2685 — the datasheet's device-feature COUNTS reach the SR-2668 instance drop.

The SR-2617 bench replays (no API call) are re-scored with each datasheet's
Table 2 counts, hand-transcribed in ``feature_counts_2685.json``; two
fully-bonded absent instances are then simulated on the same recordings —
the blind spot SR-2668 left — and the counts must catch them without ever
naming an instance the extraction did not print.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
from pathlib import Path

import pytest

from kicad_mcp.extraction import pin_function_extractor as X
from kicad_mcp.extraction.feature_counts import (
    check_counts,
    counts_from_rows,
    is_feature_count_page,
)
from kicad_mcp.extraction.package_instances import drop_absent_instances, instance_of
from kicad_mcp.extraction.pin_function_bench import score_extraction
from kicad_mcp.firmware import pin_functions as PF
from kicad_mcp.firmware import pinmux as MUX


@pytest.fixture(autouse=True)
def _no_implicit_api_spend(monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(var, raising=False)


HERE = Path(__file__).parent
DATA = HERE / "datasets" / "pin_function_bench_2617"
REC = DATA / "recorded"
XMLS = {"F407": "STM32F407V(E-G)Tx.xml", "L431": "STM32L431C(B-C)Tx.xml",
        "L412": "STM32L412T8Yx.xml"}
HAND = json.loads((DATA / "feature_counts_2685.json").read_text(encoding="utf-8"))["parts"]
PDFS = {"F407": HERE / "datasets/phase_10b/tier2_smt_jellybean/STM32F407VET6_LQFP100/datasheet.pdf",
        "L431": HERE.parent.parent / "solar_charger/Components/stm32l431cc.pdf",
        "L412": HERE / "datasets/phase_10b/tier3_bga/STM32L412_WLCSP36/datasheet.pdf"}


def _pins(name: str) -> list[dict]:
    return json.loads((REC / f"{name}.json").read_text(encoding="utf-8"))["extraction"]["pins"]


def _instances(entries) -> set[str]:
    return {h[1] for e in entries for f in e["functions"]
            for p in re.split(r"\s*/\s*", f) if (h := instance_of(p))}


def _named(findings, dropped) -> set[str]:
    out = {d["instance"] for d in dropped}
    for f in findings:
        out |= set(f["complete"]) | set(f["incomplete"])
    return out


def _with(entries, extra: dict[str, list[str]]) -> list[dict]:
    """The recording with functions added on pads it already has — a die-level
    AF table printing an instance the package does not have, fully bonded."""
    out = [dict(e, functions=list(e["functions"])) for e in entries]
    for e in out:
        e["functions"] += extra.get(e["name"], [])
    assert set(extra) <= {e["name"] for e in out}
    return out


# --------------------------------------------------------------------------
# the page finder
# --------------------------------------------------------------------------

# 1-indexed pages of each datasheet's Table 2 (the L412 / L431 caption runs
# over three pages, the last one only its "(continued)" footer row)
TABLE2 = {"F407": [15, 16], "L431": [13, 14, 15], "L412": [13, 14]}


@pytest.mark.parametrize("name", sorted(PDFS))
def test_the_page_finder_adds_the_feature_table_and_not_the_list_of_tables(name):
    from pypdf import PdfReader
    pdf = PDFS[name]
    if not pdf.exists():
        pytest.skip("datasheet corpus not present")
    reader = PdfReader(str(pdf))
    hits = [i + 1 for i, p in enumerate(reader.pages[:40])
            if is_feature_count_page(p.extract_text() or "")]
    assert hits == TABLE2[name]
    toc = [i + 1 for i, p in enumerate(reader.pages[:12])
           if re.search(r"peripheral\s+counts\s*(?:\.\s*){4,}", p.extract_text() or "")]
    if name == "F407":
        assert toc == [7]                     # the list-of-tables line exists, not taken
    pages = [p + 1 for p in X.find_pin_function_pages(pdf)]
    rec = json.loads((REC / f"{name}.json").read_text(encoding="utf-8"))
    # the pin pages the SR-2617 recordings were made from, plus Table 2
    # L412 page 72 (SR-2757): the finder reads letter-spaced AF cells joined, so
    # the ±2 widening reaches the memory map after Table 16 under every pypdf
    # version; the reasoning is at _EXPECTED_EXTRA in test_pin_function_pages_2666.
    extra = {"L412": {72}}.get(name, set())
    assert pages == sorted(set(rec["sliced_pages"]) | set(TABLE2[name]) | extra)
    assert len(pages) <= X.MAX_PAGES


def test_the_caption_test():
    assert is_feature_count_page(
        "Table 2. STM32L412xx family device features and peripheral counts\nSPI 2 1")
    assert not is_feature_count_page(
        "Table 2. STM32F405xx and STM32F407xx: features and peripheral counts. . . . . . 15")
    assert not is_feature_count_page(
        "Refer to Table 2: STM32F405xx and STM32F407xx: features\nand peripheral counts")


# --------------------------------------------------------------------------
# counts -> the drop, on the recorded bench
# --------------------------------------------------------------------------

# serial (tp, fp, fn), all (tp, fp, fn), {instance: evidence}, {kind: verdict}
BENCH = {
    "F407": ((64, 0, 0), (352, 4, 21), {},
             dict.fromkeys(("CAN", "I2C", "SDIO", "SPI", "UART", "USART"), "confirmed")),
    "L431": ((63, 0, 0), (246, 2, 0), {"SDMMC1": "feature_count"},
             {**dict.fromkeys(("CAN", "I2C", "LPUART", "SPI", "USART"), "confirmed"),
              "SDMMC": "zero"}),
    "L412": ((37, 0, 0), (161, 0, 0),
             dict.fromkeys(("I2C2", "SPI2", "USART3"), "completeness+feature_count"),
             dict.fromkeys(("I2C", "LPUART", "SPI", "USART"), "confirmed")),
}


@pytest.mark.parametrize("name", sorted(BENCH))
def test_the_recorded_bench_with_its_feature_counts(name):
    """Same precision / recall as SR-2668 alone (the bench has no fully-bonded
    absent instance); every count is confirmed and the evidence says so."""
    counts = HAND[name]["counts"]
    kept, dropped = drop_absent_instances(_pins(name), counts=counts)
    findings = check_counts(kept, counts)
    s = score_extraction(kept, DATA / XMLS[name])
    (stp, sfp, sfn), (atp, afp, afn), ev, verdicts = BENCH[name]
    assert (s["serial"]["true_pos"], s["serial"]["false_pos"], s["serial"]["false_neg"]) \
        == (stp, sfp, sfn)
    assert (s["all"]["true_pos"], s["all"]["false_pos"], s["all"]["false_neg"]) == (atp, afp, afn)
    assert {d["instance"]: d["evidence"] for d in dropped} == ev
    assert {f["kind"]: f["verdict"] for f in findings} == verdicts
    assert _named(findings, dropped) <= _instances(_pins(name))


def test_the_live_model_read_the_same_counts_as_the_hand_transcription():
    """SR-2685 live re-run (claude-opus-4-8, L412 $0.76 + L431 $0.57): the
    model's own Table 2 reading, through the product's filter, is the
    transcription — including L431 SDMMC "No" across a merged cell."""
    for name, part in HAND.items():
        if "live" not in part:
            continue
        counts, notes = counts_from_rows(part["live"]["peripheral_counts"])
        assert counts == part["counts"] and notes == []
        assert part["live"]["column"] == part["column"]
        assert set(TABLE2[name]) <= set(part["live"]["sliced_pages"])


def test_a_fully_bonded_absent_instance_is_zeroed_by_a_count_of_0():
    """L431 LQFP48 with SDMMC1's CK / CMD / D0 printed on three of its pads:
    SR-2668 keeps it (the set is complete); Table 2's SDMMC "No" drops it."""
    rows = _with(_pins("L431"), {"PB12": ["SDMMC1_CK"], "PB15": ["SDMMC1_CMD"],
                                 "PA8": ["SDMMC1_D0"]})
    xml = DATA / XMLS["L431"]
    kept, dropped = drop_absent_instances(rows)
    assert "SDMMC1" not in {d["instance"] for d in dropped}
    before = score_extraction(kept, xml)["all"]
    assert before["error_counts"]["instance_not_in_package"] == 5
    kept, dropped = drop_absent_instances(rows, counts=HAND["L431"]["counts"])
    (sd,) = [d for d in dropped if d["instance"] == "SDMMC1"]
    assert sd["evidence"] == "feature_count" and len(sd["functions"]) == 5
    after = score_extraction(kept, xml)["all"]
    assert after["error_counts"]["instance_not_in_package"] == 0
    assert (after["true_pos"], after["false_pos"]) == (246, 2) and after["recall"] == 1.0


def test_a_fully_bonded_absent_instance_beyond_the_count_is_flagged_never_named():
    """L412 WLCSP36 with I2C2_SDA printed on PB3: I2C2 is now complete, so
    SR-2668 keeps it — two false serial pairs. Table 2 says I2C 2 and THREE are
    complete: one is absent and the table names none, so the kind is
    ``ambiguous`` and nothing is dropped. No instance is picked."""
    rows = _with(_pins("L412"), {"PB3": ["I2C2_SDA"]})
    xml = DATA / XMLS["L412"]
    kept0, _ = drop_absent_instances(rows)
    s0 = score_extraction(kept0, xml)["serial"]
    assert (s0["true_pos"], s0["false_pos"]) == (37, 2)
    counts = HAND["L412"]["counts"]
    kept, dropped = drop_absent_instances(rows, counts=counts)
    findings = {f["kind"]: f for f in check_counts(kept, counts)}
    i2c = findings["I2C"]
    assert i2c["verdict"] == "ambiguous" and i2c["count"] == 2
    assert i2c["complete"] == ["I2C1", "I2C2", "I2C3"]
    assert "does not say which" in i2c["reason"]
    assert not any(d["kind"] == "I2C" for d in dropped)     # nothing guessed away
    s1 = score_extraction(kept, xml)["serial"]
    assert (s1["true_pos"], s1["false_pos"], s1["recall"]) == (37, 2, 1.0)


def test_no_count_ever_names_an_instance_the_extraction_did_not_print():
    """Random counts over every recording: each instance a drop or finding
    names was in the input, and a count above the extracted instances adds
    no name (``short``, listing only what is there)."""
    rng = random.Random(2685)
    kinds = ("USART", "UART", "LPUART", "I2C", "SPI", "CAN", "SDMMC", "SDIO")
    for name in ("F407", "L431", "L412", "RP2040"):
        rows = _pins(name)
        have = _instances(rows)
        for _ in range(40):
            counts = {k: rng.randint(0, 7) for k in rng.sample(kinds, 4)}
            kept, dropped = drop_absent_instances(rows, counts=counts)
            findings = check_counts(kept, counts)
            assert _named(findings, dropped) <= have
            assert _instances(kept) <= have
    (usart,) = check_counts(_pins("L412"), {"USART": 6})
    assert usart["verdict"] == "short" and usart["complete"] == ["USART1", "USART2"]
    assert usart["incomplete"] == ["USART3"]


def test_counts_from_rows_keeps_only_kinds_the_drop_can_reason_about():
    counts, notes = counts_from_rows([
        {"kind": "USART", "count": 2}, {"kind": "I 2C", "count": 2},
        {"kind": "TIM", "count": 0}, {"kind": "SPI", "count": -1},
        {"kind": "CAN", "count": 1}, {"kind": "CAN", "count": 2},
        X.PeripheralCount(kind="SDMMC", count=0)])
    assert counts == {"USART": 2, "I2C": 2, "SDMMC": 0}
    assert len(notes) == 3 and any("TIM" in n for n in notes) \
        and any("two different" in n for n in notes)


# --------------------------------------------------------------------------
# the product path: extraction -> datasheet_table -> cache -> check_pinmux
# --------------------------------------------------------------------------

def _sibling(mod: str):
    """SR-2668's netlist helper, loaded by path (tests/ is not a package)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(f"_2685_{mod}", HERE / f"{mod}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _l412_injected_extractor(*_a, **_k):
    rec = json.loads((REC / "L412.json").read_text(encoding="utf-8"))["extraction"]
    rec["pins"] = _with(rec["pins"], {"PB3": ["I2C2_SDA"]})
    rec["peripheral_counts"] = [{"kind": k, "count": v}
                                for k, v in HAND["L412"]["counts"].items()]
    rec["peripheral_counts_column"] = "STM32L412T8"
    return {"ok": True, "model": "recorded", "sliced_pages": [1],
            "extraction": X.PinFunctionExtraction(**rec)}


def test_datasheet_table_carries_the_counts_into_the_drop_and_the_cache(tmp_path):
    table, err = X.datasheet_table(tmp_path / "l412.pdf", part="STM32L412T8",
                                   cache_dir=tmp_path, extractor=_l412_injected_extractor)
    assert err is None
    assert table.peripheral_counts == HAND["L412"]["counts"]
    assert [d["instance"] for d in table.dropped_instances] == ["SPI2", "USART3"]
    assert {d["evidence"] for d in table.dropped_instances} == {"completeness+feature_count"}
    verdicts = {f["kind"]: f["verdict"] for f in table.count_findings}
    assert verdicts == {"I2C": "ambiguous", "LPUART": "confirmed", "SPI": "confirmed",
                        "USART": "confirmed"}
    assert "I2C2_SDA" in table.functions("", "PB3")           # kept, flagged
    amb = [n for n in table.notes if n.startswith("I2C ambiguous")]
    assert len(amb) == 1 and "[feature counts]" in amb[0]
    assert any("column 'STM32L412T8'" in n for n in table.notes)
    d = table.describe()
    assert d["peripheral_counts"] == table.peripheral_counts
    assert d["count_findings"] == table.count_findings
    # the cache round-trips and a re-read changes nothing (no duplicate notes)
    t2, _ = X.datasheet_table(tmp_path / "l412.pdf", cache_dir=tmp_path,
                              extractor=lambda *a, **k: pytest.fail("model called"))
    assert t2.peripheral_counts == table.peripheral_counts
    assert t2.count_findings == table.count_findings
    assert t2.entries == table.entries and t2.notes.count(amb[0]) == 1


def test_a_cache_without_counts_behaves_as_2668_and_a_bad_count_is_ignored(tmp_path):
    rec = json.loads((REC / "L412.json").read_text(encoding="utf-8"))["extraction"]
    cached = tmp_path / "l412.pin_functions.json"
    raw = {"format": PF.TABLE_FORMAT, "kind": "datasheet_extraction",
           "origin": "datasheet extraction (LLM)", "part": rec["part_number"],
           "reviewed": False, "pins": rec["pins"]}
    cached.write_text(json.dumps(raw))
    t, _ = X.datasheet_table(tmp_path / "l412.pdf", cache_dir=tmp_path,
                             extractor=lambda *a, **k: pytest.fail("model called"))
    assert t.count_findings == [] and t.peripheral_counts == {}
    assert {d["evidence"] for d in t.dropped_instances} == {"completeness"}
    # a hand-edited count for a kind with no completeness rule drops nothing
    cached.write_text(json.dumps({**raw, "peripheral_counts": {"TIM": 0, "ADC": "x"}}))
    t, _ = X.datasheet_table(tmp_path / "l412.pdf", cache_dir=tmp_path,
                             extractor=lambda *a, **k: pytest.fail("model called"))
    assert "TIM2_CH3" in t.functions("", "PB10") and t.count_findings == []


def test_the_registered_tool_names_the_ambiguous_kind_on_the_row(monkeypatch, tmp_path):
    """Through the MCP seam: the L412 with I2C2 fully printed and Table 2's
    I2C 2. The I2C2_SCL net on PB10 is undetermined (unreviewed), and its
    reason now says one of the three complete I2Cs is absent — without
    saying which; the USART1 row carries no such note."""
    from kicad_mcp import server
    _l412_netlist = _sibling("test_package_instances_2668")._l412_netlist
    sch = tmp_path / "brd.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (lib_symbols))\n')
    monkeypatch.setattr(MUX, "load_netlist", lambda _s, cli=None: _l412_netlist(
        {"I2C2_SCL": "PB10", "USART1_TX": "PA9"}))
    pdf = tmp_path / "l412.pdf"
    pdf.write_bytes(b"%PDF-1.4 stand-in")
    cache = tmp_path / "cache"
    cache.mkdir()
    table, _ = X.datasheet_table(pdf, cache_dir=cache, extractor=_l412_injected_extractor)
    assert table.count_findings
    res = asyncio.run(server.mcp._tool_manager.call_tool("check_pinmux", {
        "project_path": str(sch), "datasheets": {"U1": str(pdf)},
        "cache_dir": str(cache)}))
    (mcu,) = res["mcus"]
    rows = {r["net"]: r for r in mcu["pins"]}
    i2c = rows["I2C2_SCL"]
    assert i2c["status"] == "undetermined" and i2c["kind"] == "unconfirmed"
    assert "gives I2C 2" in i2c["reason"] and "does not say which" in i2c["reason"]
    assert "[feature counts]" not in rows["USART1_TX"]["reason"]
    kinds = {f["kind"]: f["verdict"] for f in mcu["data_source"]["count_findings"]}
    assert kinds["I2C"] == "ambiguous"
