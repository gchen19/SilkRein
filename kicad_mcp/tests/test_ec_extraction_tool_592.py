"""#592 — from a part number to a table ``triage_parts`` reads, through the MCP
tools, with no key.

Hermetic: the datasheet is a small PDF made here (illustrative numbers), and the
distributor lookup, the download and the model call are fakes.
"""
from __future__ import annotations

import asyncio
import json
import socketserver
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.parts import datasheets
from silkrein.parts.datasheets import fetcher
from silkrein.parts.datasheets.resolvers import _ti_candidates
from silkrein.parts.extraction import bench_cost
from silkrein.parts.extraction import ec_table_tool as T
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.footprints import supply
from silkrein.parts.footprints.triage import triage_parts
from silkrein.parts.footprints.triage_conditions import CONDITION_UNITS
from silkrein.server import server

from tests import _fake_anthropic
from tests._fake_anthropic import streamed
from tests._text_pdf import make_pdf

MPN = "EXAMPLEOPA592IDBVR"
FRONT = ["EXAMPLEOPA592 Low-noise amplifier", "Features: 12 MHz, 1.8 V to 5.5 V"]
TABLE = [
    "EXAMPLEOPA592", "6.5 Electrical Characteristics", "at VS = 5 V, TA = 25 C",
    "PARAMETER                TEST CONDITIONS           MIN   TYP   MAX   UNIT",
    "VOS  Input offset voltage                                0.5   2     mV",
    "GBW  Gain-bandwidth      G = 1                     8     12          MHz",
    "IQ   Quiescent current   IO = 0 mA                       1.25  1.6   mA"]
ROWS = [
    {"quantity": "input_offset_voltage", "parameter": "Input offset voltage", "symbol": "VOS",
     "min": None, "typ": 0.5, "max": 2, "unit": "mV", "conditions": "VS = 5 V, TA = 25 C",
     "page": 2},
    {"quantity": "gain_bandwidth_hz", "parameter": "Gain-bandwidth", "symbol": "GBW",
     "min": 8, "typ": 12, "max": None, "unit": "MHz", "conditions": "G = 1, VS = 5 V, TA = 25 C",
     "page": 2}]
AT_5V = {"vs": {"min": 5, "max": 5, "unit": "V"},
         "temperature": {"min": 25, "max": 25, "unit": "C"}}


def call(tool: str, **args) -> dict:
    """Through the server, as an MCP client does."""
    out = asyncio.run(server.mcp.call_tool(tool, args))
    return json.loads((out[0] if isinstance(out, tuple) else out)[0].text)


class World:
    """The distributor's answer and the web, both editable by a test."""

    def __init__(self, pdf: Path):
        self.pdf, self.asked = pdf, []
        self.offers = [{"mpn": MPN, "manufacturer": "Texas Instruments", "source": "digikey",
                        "datasheet_url": "https://distributor.example/ds.pdf"}]
        self.web = {"https://distributor.example/ds.pdf": pdf.read_bytes()}

    def supply(self, mpn, **kw):
        return {"offers": self.offers}

    def fetch(self, url, out, *, overwrite=False, **kw):
        self.asked.append(url)
        body = self.web.get(url)
        if body is None:
            return fetcher.FetchResult(ok=False, url=url, error="HTTP 403")
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(body)
        return fetcher.FetchResult(ok=True, url=url, path=str(out))


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(make_pdf(tmp_path / "source.pdf", FRONT, TABLE))
    monkeypatch.setattr(supply, "resolve_supply", w.supply)
    monkeypatch.setattr(datasheets, "fetch", w.fetch)
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: "no Anthropic credential")
    return w


@pytest.fixture
def cache(tmp_path):
    return str(tmp_path / "tables")


def get(cache, **kw):
    return call("extract_electrical_characteristics", part_number=MPN,
                electrical_characteristics_dir=cache, **kw)


def save(cache, pdf, rows=ROWS, **kw):
    return call("save_electrical_characteristics", part_number=MPN, pdf_path=str(pdf),
                electrical_characteristics_dir=cache, parameters=rows, **kw)


# --- the route without a key ------------------------------------------------

def test_from_a_part_number_to_a_triage_verdict(world, cache):
    """Done when: an agent with only MCP tools goes from an MPN to a table
    ``triage_parts`` uses."""
    got = get(cache)
    assert got["status"] == "needs_table" and got["pages"] == [2] and got["pdf_pages"] == 2
    assert "digikey" in got["pdf_source"] and got["warnings"] == []
    assert [p["page"] for p in got["page_text"]] == [2]
    header, gbw = (next(ln for ln in got["page_text"][0]["text"].splitlines() if word in ln)
                   for word in ("PARAMETER", "GBW"))
    assert header.index("MIN") <= gbw.index("8") < header.index("TYP") <= gbw.index("12")

    saved = save(cache, got["pdf_path"])
    assert saved["ok"] and saved["reviewed"] is False and saved["warnings"] == []
    assert saved["number_check"]["checked"] == 9 and Path(saved["table_path"]).is_file()

    out = call("triage_parts", electrical_characteristics_dir=cache,
               candidates=[{"mpn": MPN, "source": "digikey", "parameters": {}}],
               spec={"part_class": "opamp", "constraints": [
                   {"field": "gain_bandwidth_hz", "op": ">=", "value": 5, "unit": "MHz"},
                   {"field": "input_offset_voltage", "op": "<=", "value": 3, "unit": "mV"}]})
    (row,) = out["meets"]
    assert row["candidate"]["mpn"] == MPN
    assert "unreviewed" in row["evaluation"]["checks"][0]["note"]
    assert get(cache)["status"] == "cached"


def _verdict(cache, supply):
    out = call("triage_parts", electrical_characteristics_dir=cache,
               candidates=[{"mpn": MPN, "source": "digikey", "parameters": {}}],
               spec={"part_class": "opamp",
                     "operating_point": {"supply": {"value": supply, "unit": "V"}},
                     "constraints": [{"field": "gain_bandwidth_hz", "op": ">=", "value": 5,
                                      "unit": "MHz"}]})
    (row,) = [r for b in ("meets", "marginal", "fails") for r in out[b]]
    return row["evaluation"]["checks"][0]


def test_structured_conditions_are_shown_saved_and_judged(world, cache):
    """An agent is told of ``measured_at``, its rows with it are saved, and triage holds
    it against the operating point, here with no conditions text to fall back on."""
    got = get(cache)
    assert "measured_at" in got["row_schema"]["row"] and "measured_at" in got["instructions"]
    assert got["row_schema"]["conditions"]["vs"]["unit"] == "V"
    row = {**ROWS[1], "conditions": None, "measured_at": AT_5V}
    saved = save(cache, got["pdf_path"], [row])
    assert saved["ok"] and saved["warnings"] == [] and "operating_point" in saved["next"]
    assert EC.load_ec_json(saved["table_path"]).parameters[0]["measured_at"] == AT_5V
    assert _verdict(cache, 5)["status"] == "meets"
    far = _verdict(cache, 1.8)
    assert far["status"] == "marginal" and "given at 5 V, project is 1.8 V" in far["note"]


def test_the_number_check_covers_the_structured_conditions(world, cache):
    pdf = get(cache)["pdf_path"]
    def vs(v):
        return {**AT_5V, "vs": {"min": v, "max": v, "unit": "V"}}
    rows = [{**ROWS[0], "measured_at": vs(5)}, {**ROWS[0], "measured_at": vs(3.3)},
            {**ROWS[0], "conditions": None, "measured_at": vs(10)}]     # printed as ±5 V
    saved = save(cache, pdf, rows)
    assert [(m["row"], m["where"], m["value"]) for m in
            saved["number_check"]["not_on_page"]] == [(1, "measured_at.vs", 3.3)]
    (differs,) = saved["number_check"]["conditions_disagree"]
    assert (differs["row"], differs["condition"]) == (1, "vs")
    assert any("measured_at gives vs as 3.3 V, its conditions as 5 V" in w
               for w in saved["warnings"])
    assert any("3.3 V" in n for n in EC.load_ec_json(saved["table_path"]).notes)


def test_a_table_header_left_out_is_said(world, cache):
    """The one mistake an agent made again and again on real datasheets."""
    rows = [{**ROWS[0], "conditions": None}, {**ROWS[1], "conditions": "TA = 25 C"}, ROWS[1],
            {"quantity": "psrr_db", "parameter": "PSRR", "typ": 12, "unit": "dB", "page": 2,
             "conditions": "VIN = VOUT + 1 V, TJ = 25 C"}]              # stated, in words
    saved = save(cache, get(cache)["pdf_path"], rows)
    assert saved["number_check"]["conditions_not_stated"] == {
        "supply": [0, 1], "ambient": [0]}
    assert any(w.startswith("rows 0, 1 do not say at which supply") for w in saved["warnings"])


def _noise(typ, freq, quantity="input_noise_density_nv_sqrthz", **more):
    return {"quantity": quantity, "parameter": "Input voltage noise density", "symbol": "en",
            "typ": typ, "unit": "nV/√Hz", "conditions": f"f = {freq} kHz", **more}


def _left_out(*rows):
    return [(r["row"], r["quantity"]) for r in T._unlabelled(
        EC.table_from_dict({"format": EC.EC_FORMAT, "mpn": "X", "parameters": list(rows)}
                           ).parameters)]


def test_a_row_without_the_quantity_of_its_like_is_said(world, cache):
    """The paid run of 2026-12-23 read both noise rows of two parts, and labelled one."""
    rows = [_noise(30, 1, None, page=None), _noise(27, 10, page=None)]
    saved = save(cache, world.pdf, rows)
    assert [(r["row"], r["quantity"]) for r in saved["number_check"]["quantity_left_out"]] == [
        (0, "input_noise_density_nv_sqrthz")]
    held = json.loads(Path(saved["table_path"]).read_text())
    assert any("triage does not see this one" in n for n in held["notes"])


def test_only_a_like_row_is_said_to_lack_its_quantity():
    left, given = _noise(30, 1, None), _noise(27, 10)
    assert _left_out(left, given) == [(0, given["quantity"])]
    assert _left_out({**left, "parameter": "INPUT  voltage noise density"}, given) != []
    assert _left_out(left) == [] and _left_out(_noise(30, 1), given) == []
    assert _left_out({**left, "symbol": "in"}, given) == []             # another symbol
    assert _left_out({**left, "unit": "µVPP"}, given) == []             # another measure
    assert _left_out({**left, "parameter": "Input current noise density"}, given) == []


def test_a_row_of_an_unknown_quantity_is_said(world, cache):
    saved = save(cache, get(cache)["pdf_path"], [ROWS[0], {**ROWS[1], "quantity": "gbw_hz"}])
    assert saved["ok"] and saved["quantities"] == ["input_offset_voltage"]
    assert "'gbw_hz' is not a quantity triage reads" in saved["warnings"][0]


def test_a_number_that_is_not_on_its_page_is_listed(world, cache):
    pdf = get(cache)["pdf_path"]
    rows = [ROWS[0], {**ROWS[1], "typ": 21, "conditions": "G = 1, CL = 47 pF"}]
    saved = save(cache, pdf, rows)
    missing = saved["number_check"]["not_on_page"]
    assert [(m["row"], m["where"], m["value"], m["page"]) for m in missing] == [
        (1, "typ", 21, 2), (1, "conditions", 47, 2)]
    table = EC.load_ec_json(saved["table_path"])
    assert any("typ 21 is not in the text of page 2" in n for n in table.notes)


def test_a_row_without_a_page_is_said_to_be_unchecked(world, cache):
    saved = save(cache, get(cache)["pdf_path"], [{**ROWS[0], "page": None}])
    assert saved["ok"] and saved["number_check"]["rows_without_page"] == [0]
    assert "not looked up" in saved["warnings"][0]


def test_rows_that_do_not_validate_write_nothing(world, cache):
    pdf = get(cache)["pdf_path"]
    bad = save(cache, pdf, [{**ROWS[0], "unit": "MHz"}, {**ROWS[1], "min": -10, "typ": -35}])
    assert not bad["ok"] and len(bad["problems"]) == 2
    assert "magnitude" in bad["problems"][1]
    beyond = save(cache, pdf, [{**ROWS[0], "page": 9}])
    assert not beyond["ok"] and "2 pages" in beyond["problems"][0]
    assert not list(Path(cache).glob("*" + EC.FILE_SUFFIX))
    assert "not a readable PDF" in save(cache, __file__)["error"]


@pytest.mark.parametrize("reviewed", [True, False])
def test_a_held_table_is_only_replaced_when_told_to(world, cache, reviewed):
    pdf = get(cache)["pdf_path"]
    path = Path(save(cache, pdf)["table_path"])
    held = {**json.loads(path.read_text()), "reviewed": reviewed}
    path.write_text(json.dumps(held))
    refused = save(cache, pdf, ROWS[:1])
    assert not refused["ok"] and "overwrite=True" in refused["error"]
    assert ("a reviewed" if reviewed else "an unreviewed") in refused["error"]
    assert json.loads(path.read_text()) == held
    assert get(cache)["status"] == "cached"

    assert save(cache, pdf, ROWS[:1], overwrite=True)["rows"] == 1
    assert EC.load_ec_json(path).reviewed is False


def test_a_broken_held_table_is_reported_not_replaced(world, cache):
    path = EC.cache_path(cache, MPN)
    path.parent.mkdir()
    path.write_text("{not json")
    assert "cannot be used" in get(cache)["error"]
    assert path.read_text() == "{not json"
    assert get(cache, overwrite=True)["status"] == "needs_table"


def test_chosen_pages(world, cache):
    assert [p["page"] for p in get(cache, pages=[1, 2])["page_text"]] == [1, 2]
    for bad in ([0], [3], [], ["2"], [True]):
        assert "page numbers from 1 to 2" in get(cache, pages=bad)["error"]


def test_the_schema_is_the_validators_own():
    schema = EC.row_schema()
    full = {**ROWS[0], "quantity": None, "measured_at": AT_5V, "text": "x", "senses": "peak"}
    kept = EC.table_from_dict({"format": EC.EC_FORMAT, "mpn": "X", "parameters": [full]})
    assert set(schema["row"]) == set(kept.parameters[0]) == set(X.ECRow.model_fields)
    assert set(schema["conditions"]) == set(CONDITION_UNITS)
    assert set(schema["quantities"]) == set(EC.QUANTITIES)
    # what each quantity measures is in the instructions that go with it
    assert all(f"- {q}: " in X.SYSTEM_PROMPT for q in EC.QUANTITIES)


# --- spending ---------------------------------------------------------------

def _model(calls):
    def run(path, *, pages, model, part_number_hint=None, **kw):
        calls.append(pages)
        # the model counts pages in the slice it was sent
        read = X.ECExtraction.model_validate({
            "part_number": MPN, "rows": [{**r, "page": 1} for r in ROWS],
            "overall_confidence": "high", "notes": ""})
        return {"ok": True, "input_tokens": 10_000, "output_tokens": 2_000, "model": model,
                "sliced_pages": [p + 1 for p in pages], "extraction": read}
    return run


def test_nothing_is_spent_without_a_confirmation_and_a_cap(world, cache, monkeypatch):
    calls: list = []
    monkeypatch.setattr(X, "extract_electrical_characteristics", _model(calls))
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)
    worst = get(cache)["estimate"]["usd_worst"]
    assert worst > get(cache)["estimate"]["usd_typical"] > 0
    for kw in ({}, {"max_usd": 100}, {"confirm_spend": True},
               {"confirm_spend": True, "max_usd": worst / 2},
               {"confirm_spend": True, "max_usd": float("nan")}):       # above no cap
        got = get(cache, **kw)
        assert got["status"] == "needs_table" and "max_usd" in got["not_spent"]
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: "no Anthropic credential")
    assert "credential" in get(cache, confirm_spend=True, max_usd=100)["not_spent"]
    assert calls == []


def test_an_unpriced_model_cannot_be_held_to_a_cap(world, cache):
    got = T.get_table(MPN, cache, confirm_spend=True, max_usd=100, model="unpriced")
    assert got["status"] == "needs_table" and "no price" in got["not_spent"]


def test_the_paid_pass_saves_an_unreviewed_table_with_its_cost(world, cache, monkeypatch):
    calls: list = []
    monkeypatch.setattr(X, "extract_electrical_characteristics", _model(calls))
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)
    got = get(cache, confirm_spend=True, max_usd=5)
    assert got["status"] == "extracted", got
    assert got["usd"] > 0 and calls == [[1]]
    assert got["reviewed"] is False and got["number_check"]["not_on_page"] == []
    assert EC.load_ec_json(got["table_path"]).parameters[1]["typ"] == 12


def test_a_failed_paid_pass_still_reports_its_cost(world, cache, monkeypatch):
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)
    got = T.get_table(MPN, cache, confirm_spend=True, max_usd=5, extractor=lambda *a, **k: {
        "ok": False, "error": "truncated", "input_tokens": 10_000, "output_tokens": 32_000})
    assert got["status"] == "extraction_failed" and got["usd"] > 0
    assert not list(Path(cache).glob("*" + EC.FILE_SUFFIX))


def _sdk(monkeypatch, body: bytes | None, status: int = 200) -> list:
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)
    return _fake_anthropic.install(monkeypatch, body, status)


_ROWS_JSON = json.dumps({"part_number": "EXAMPLEOPA592", "rows": [{**ROWS[0], "page": 1}]})


@pytest.mark.parametrize("text, stop, tokens", [
    (_ROWS_JSON[:80], "max_tokens", 32_000), ('{"rows": "x"}', "end_turn", 3000),
    ("", "refusal", 10), (_ROWS_JSON, "end_turn", 2000)])
def test_a_billed_answer_reports_its_cost_whatever_it_says(world, cache, monkeypatch,
                                                           text, stop, tokens):
    sent = _sdk(monkeypatch, streamed(text, stop, tokens))
    got = get(cache, confirm_spend=True, max_usd=5)
    assert got["ok"] is (text == _ROWS_JSON), got.get("error")
    assert got["usd"] == pytest.approx(bench_cost.usd(got["estimate"]["model"], 9500, tokens),
                                       abs=1e-3)
    (request,) = sent
    assert request["output_config"]["format"]["type"] == "json_schema"


def test_an_unknown_cost_is_not_zero(world, cache, monkeypatch):
    _sdk(monkeypatch, streamed(_ROWS_JSON[:80], "", 0, cut=True))
    got = get(cache, confirm_spend=True, max_usd=5)
    assert got["status"] == "extraction_failed" and got["usd"] is None
    assert f"up to ${got['estimate']['usd_worst']:g} may have been billed" in got["error"]


def test_a_request_that_timed_out_is_not_sent_again(world, cache, monkeypatch):
    """It may have been billed, and the SDK would send it twice more by itself."""
    sent = _sdk(monkeypatch, None)
    got = get(cache, confirm_spend=True, max_usd=5)
    assert len(sent) == 1
    assert got["status"] == "extraction_failed" and got["usd"] is None


def test_nothing_is_spent_on_a_table_that_cannot_be_written(world, cache, monkeypatch):
    calls: list = []
    monkeypatch.setattr(X, "extract_electrical_characteristics", _model(calls))
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)
    Path(cache).write_text("a file where the directory should be")
    got = get(cache, pdf_path=str(world.pdf), confirm_spend=True, max_usd=5)
    assert calls == [] and got["status"] == "needs_table"
    assert "nothing can be written" in got["not_spent"]


def test_a_paid_table_that_cannot_be_written_is_returned(world, cache, monkeypatch):
    """The disk fills up while the model answers."""
    calls: list = []
    monkeypatch.setattr(X, "extract_electrical_characteristics", _model(calls))
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)

    def full(*a, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(EC, "save_ec", full)
    got = get(cache, confirm_spend=True, max_usd=5)
    assert got["ok"] is False and got["status"] == "not_written" and len(calls) == 1
    assert got["usd"] > 0 and "No space left" in got["error"]
    assert len(got["parameters"]) == len(ROWS) and got["number_check"]["checked"] > 0
    # the free route says it too
    assert "No space left" in save(cache, world.pdf)["error"]


@pytest.mark.parametrize(("mpn", "printed", "aliases"), [
    ("TPS7A2033PDBVR", "TPS7A20", []), ("TLV75533PDBVR", "TLV755P", []),
    ("TLV9062IDR", "TLV9062", []), ("TLV9062", "TLV9062IDR", ["TLV9062IDR"]),
    ("TLV9062", "TLV9062", []), ("TLV70018DDCR", "TLV70033", [])])
def test_a_familys_name_is_no_alias(mpn, printed, aliases):
    read = X.ECExtraction.model_validate({"part_number": printed, "rows": [ROWS[0]]})
    table, _ = X.table_from_extraction({"extraction": read}, mpn=mpn)
    assert table.aliases == aliases and printed in table.detail


def _outputs(volts, how):
    """The listed 1.8 V part against a 3.3 V one's table."""
    rows = [{"quantity": "output_voltage", "parameter": "Output voltage", "typ": 3.3, "unit": "V"}]
    table = {"format": EC.EC_FORMAT, "mpn": "TPS7A2033PDBVR", "parameters": rows,
             "aliases": [how]}
    out = triage_parts({"part_class": "ldo", "constraints": [
        {"field": "output_voltage", "op": "==", "value": volts, "unit": "V"}]},
        [{"mpn": "TPS7A2018PDBVR", "parameters": {
            "Voltage - Output (Min/Fixed)": "1.8V", "Output Type": "Fixed"}}],
        electrical_characteristics=table)
    (status,) = [b for b in ("meets", "marginal", "fails") if out[b]]
    return status


def test_a_familys_table_does_not_set_a_parts_output_voltage():
    assert (_outputs(1.8, "TPS7A20"), _outputs(3.3, "TPS7A20")) == ("meets", "fails")
    # one that names the part itself does
    assert _outputs(3.3, "TPS7A2018PDBVR") == "meets"


def test_a_refused_request_cost_nothing(world, cache, monkeypatch):
    sent = _sdk(monkeypatch, b'{"type": "error", "error": {"type": "overloaded_error"}}', 529)
    assert get(cache, confirm_spend=True, max_usd=5)["usd"] == 0
    assert len(sent) == 1


def test_a_request_that_was_never_sent_cost_nothing(world, cache, monkeypatch):
    """The SDK looks for a credential when it sends, and raises then."""
    anthropic = pytest.importorskip("anthropic")
    client = anthropic.Anthropic(api_key="not-a-key")
    client.api_key = None
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: client)
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)
    got = get(cache, confirm_spend=True, max_usd=5)
    assert got["usd"] == 0 and "authentication" in got["error"]


# --- finding the datasheet --------------------------------------------------

def test_a_dead_distributor_link_falls_back_to_the_makers_pattern(world, cache):
    world.offers[0]["mpn"] = "TLV9062IDR"
    world.web = {"https://www.ti.com/lit/ds/symlink/tlv9062.pdf": world.pdf.read_bytes()}
    got = call("extract_electrical_characteristics", part_number="TLV9062IDR",
               electrical_characteristics_dir=cache)
    assert world.asked[0] == "https://distributor.example/ds.pdf"
    assert got["status"] == "needs_table" and "URL pattern" in got["pdf_source"]
    assert "does not print TLV9062IDR's name" in got["warnings"][0]     # a wrong datasheet


def test_another_parts_listing_is_not_used(world, cache):
    world.offers[0]["mpn"] = "OTHER100"
    got = get(cache, manufacturer="Nobody Semiconductor")
    assert not got["ok"] and world.asked == []
    assert "datasheet_url=" in got["error"] and "pdf_path=" in got["error"]


def test_a_given_url_is_the_only_one_tried(world, cache):
    got = get(cache, datasheet_url="https://maker.example/gone.pdf")
    assert world.asked == ["https://maker.example/gone.pdf"]
    assert "HTTP 403" in got["tried"][0] and "pdf_path=" in got["error"]


def test_a_file_that_is_not_a_pdf_is_not_kept(world, cache):
    world.web["https://distributor.example/ds.pdf"] = b"%PDF-1.4 cut off"
    got = get(cache)
    assert "datasheet_url=" in got["error"] and "not a readable PDF" in got["tried"][0]
    assert list(Path(cache).iterdir()) == []


def test_a_broken_file_does_not_end_the_search(world, cache):
    world.web = {"https://distributor.example/ds.pdf": b"%PDF-1.4 cut off",
                 "https://www.ti.com/lit/ds/symlink/exampleopa592.pdf": world.pdf.read_bytes()}
    got = get(cache)
    assert got["status"] == "needs_table" and "URL pattern" in got["pdf_source"]


def test_a_bad_download_does_not_replace_the_held_datasheet(world, cache):
    held = Path(get(cache)["pdf_path"])
    world.web["https://maker.example/cut.pdf"] = b"%PDF-1.4 cut off"
    assert not get(cache, datasheet_url="https://maker.example/cut.pdf")["ok"]
    assert held.read_bytes() == world.pdf.read_bytes()
    assert get(cache)["pdf_source"] == "downloaded earlier"


def test_table_pages_past_the_tenth_are_named(world, cache, tmp_path):
    pdf = make_pdf(tmp_path / "long.pdf", FRONT, *[TABLE] * 13)
    got = get(cache, pdf_path=str(pdf))
    assert got["pages"] == [*range(2, 12)]
    (line,) = got["warnings"]
    assert "table pages 12, 13, 14 were left out" in line and "pages=[" in line
    assert get(cache, pdf_path=str(pdf), pages=[14])["warnings"] == []


@pytest.mark.parametrize("mpn, printed, right", [
    ("TPS2553DBVR", "TPS2553D TPS2552D TPS2553DDBVR", False),   # DBV is the package
    ("TPS2553DBVR", "TPS2553 TPS2553-1", True),
    ("TPS7A2033PDBVR", "TPS7A47 TPS7A4700", False), ("TPS7A2033PDBVR", "TPS7A20", True),
    ("LM35DZ", "LM358B LM358", False), ("LM35DZ", "LM35", True),
    ("1N4148W", "TPS7A47 11N", False), ("2N7002", "TLV9062 2N", False),
    ("STM32F407VET6", "STM32G431 STM32", False), ("LP5907MFX-3.3/NOPB", "LP5907", True),
    ("LMV358AIDR", "LMV358A", True), ("SN74LVC1G08DBVR", "SN74LVC1G08", True),
    ("LM74700QDBVRQ1", "LM74700-Q1", True), ("CSD18540Q5B", "CSD18540Q5B", True)])
def test_another_parts_datasheet_is_named(world, cache, tmp_path, mpn, printed, right):
    """By both tools, and the table keeps the line for its reader."""
    pdf = make_pdf(tmp_path / "other.pdf", [printed], TABLE[1:])
    args = {"part_number": mpn, "pdf_path": str(pdf), "electrical_characteristics_dir": cache}
    want = [] if right else [
        f"the PDF does not print {mpn}'s name: check that it is the right datasheet"]
    assert call("extract_electrical_characteristics", **args)["warnings"] == want
    saved = call("save_electrical_characteristics", parameters=ROWS, **args)
    assert saved["ok"] and saved["warnings"] == want
    assert EC.load_ec_json(saved["table_path"]).notes == want


@pytest.mark.parametrize("mpn, first, last", [
    ("TPS2553DBVR", "tps2553", "tps2553d"), ("LMV358AIDR", "lmv358a", "lmv358")])
def test_the_letter_of_a_package_makes_no_other_part(mpn, first, last):
    slugs = [u.rsplit("/", 1)[1][:-4] for u in _ti_candidates(mpn)]
    assert slugs.index(first) < slugs.index(last)


def test_a_pdf_of_the_callers(world, cache, tmp_path):
    assert get(cache, pdf_path=str(world.pdf))["pdf_source"] == "pdf_path"
    assert "no such file" in get(cache, pdf_path=str(tmp_path / "none.pdf"))["error"]
    assert world.asked == [] and world.pdf.is_file()


@pytest.mark.parametrize("mpn, page", [
    ("TLV75533PDBVR", "tlv755p"), ("TPS7A2033PDBVR", "tps7a20"), ("TLV70033DDCR", "tlv700")])
def test_a_fixed_ldo_is_in_its_familys_datasheet(mpn, page):
    assert f"https://www.ti.com/lit/ds/symlink/{page}.pdf" in _ti_candidates(mpn)


def test_a_footnote_mark_in_the_column_header():
    table = "6.6 Electrical Characteristics\nPARAMETER MIN TYP(1) MAX UNIT\nIQ 5.2 7.5 mA"
    assert X.pick_ec_pages(["Features", "Description", table]) == [2]


# --- which URLs are opened --------------------------------------------------

@pytest.mark.parametrize("url", [
    "file:///etc/hostname", "ftp://example.com/a.pdf", "https:///a.pdf", "a.pdf",
    "http://localhost/a.pdf", "http://127.0.0.1/a.pdf", "http://[::1]/a.pdf",
    "http://10.0.0.5/a.pdf", "http://169.254.169.254/latest", "http://[::ffff:10.0.0.5]/a.pdf",
    # as urllib decodes them, and as the system's resolver reads them
    "http://%31%32%37.0.0.1/a.pdf", "http://%6cocalhost/a.pdf", "http://127%2e0.0.1/a.pdf",
    "http://127.0.0.1%3a80/a.pdf", "http://127.1/a.pdf", "http://2130706433/a.pdf",
    "http://0x7f000001/a.pdf", "http://\uff11\uff12\uff17\u30020.0.1/a.pdf",
    "http://user@93.184.216.34/a.pdf", "https://example.com:abc/a.pdf"])
def test_local_and_non_http_urls_are_refused(url, tmp_path):
    class Opener:
        def open(self, *a, **kw):
            raise AssertionError("opened")
    got = fetcher.fetch(url, tmp_path / "a.pdf", opener=Opener())
    assert not got.ok and got.error.startswith("refused: ")


def test_a_name_that_resolves_to_a_private_address_is_refused(monkeypatch):
    monkeypatch.setattr(fetcher.urllib.request, "getproxies", dict)
    monkeypatch.setattr(fetcher.socket, "getaddrinfo",
                        lambda *a: [(2, 1, 6, "", ("192.168.1.9", 0))])
    assert "private or local" in fetcher.url_problem("https://intranet.example/a.pdf")


def test_a_redirect_answers_to_the_same_rule():
    hop = fetcher._CheckedRedirects()
    req = fetcher.urllib.request.Request("https://93.184.216.34/a.pdf")
    for to in ("http://127.0.0.1/a.pdf", "http://%31%32%37.0.0.1/a.pdf", "http://x:abc/a.pdf"):
        with pytest.raises(fetcher.RefusedURL):
            hop.redirect_request(req, None, 302, "Found", {}, to)
    assert hop.redirect_request(req, None, 302, "Found", {}, "https://93.184.216.34/b.pdf")


@pytest.fixture
def site(monkeypatch):
    """A web server on this machine that stands for a public one; ``asked`` holds the
    paths it saw, ``pages`` the raw answers."""
    seen = SimpleNamespace(asked=[], pages={}, url="")

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            path = self.rfile.readline().decode("latin-1").split()[1]
            while self.rfile.readline().strip():
                pass
            seen.asked.append(path)
            self.wfile.write(seen.pages.get(path, b"HTTP/1.1 404 Not Found\r\n\r\n"))

    monkeypatch.setattr(fetcher, "_addresses", lambda *a: ["93.184.216.34"])
    monkeypatch.setattr(fetcher, "RETRY_BACKOFF_S", 0)
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler) as server_:
        threading.Thread(target=server_.serve_forever, daemon=True).start()
        seen.url = f"http://127.0.0.1:{server_.server_address[1]}"
        yield seen
        server_.shutdown()


def _pdf_answer(body: bytes) -> bytes:
    return (b"HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\nContent-Length: %d\r\n\r\n"
            % len(body) + body)


@pytest.mark.parametrize(("link", "path"), [
    ("/ds/tlv 9062.pdf", "/ds/tlv%209062.pdf"), ("/\u00b5a7805.pdf", "/%C2%B5a7805.pdf"),
    ("/a%20b.pdf?x=1&y=a b", "/a%20b.pdf?x=1&y=a%20b")])
def test_a_link_with_a_space_is_fetched_as_a_browser_does(site, tmp_path, link, path):
    site.pages[path] = _pdf_answer(b"%PDF-1.4" + b"x" * 4000)
    got = fetcher.fetch(site.url + link, tmp_path / "a.pdf")
    assert got.ok, got.error
    assert site.asked == [path]


@pytest.mark.parametrize("answer", [
    b"garbage\r\n\r\n",                              # BadStatusLine
    (b"HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\nTransfer-Encoding: chunked"
    b"\r\n\r\n1000\r\n%PDF")])                       # IncompleteRead
def test_a_broken_server_does_not_end_the_search(world, cache, site, monkeypatch, answer):
    """The distributor's link fails in the HTTP client itself; the maker's is tried."""
    site.pages["/bad.pdf"] = answer
    world.offers[0]["datasheet_url"] = site.url + "/bad.pdf"

    def fetch(url, out, **kw):
        return (world.fetch if url in world.web else fetcher.fetch)(url, out, **kw)
    monkeypatch.setattr(datasheets, "fetch", fetch)
    for url in _ti_candidates(MPN):
        world.web[url] = world.pdf.read_bytes()
    got = get(cache)
    assert got["status"] == "needs_table" and got["pdf_source"].split()[0] in _ti_candidates(MPN)
    assert "/bad.pdf" in site.asked


# --- the input voltage row --------------------------------------------------

def _vin(rows, value=5):
    got = triage_parts(
        {"part_class": "ldo", "constraints": [
            {"field": "input_voltage_max", "op": ">=", "value": value, "unit": "V"}]},
        [{"mpn": "LDOX5921", "parameters": {}}],
        electrical_characteristics={"format": EC.EC_FORMAT, "mpn": "LDOX5921",
                                    "parameters": rows})
    (row,) = [r for b in ("meets", "marginal", "fails") for r in got[b]]
    return row["evaluation"]["checks"][0]


def _vin_row(lo, hi, **kw):
    return {"quantity": "input_voltage_max", "parameter": "Input voltage", "min": lo,
            "typ": None, "max": hi, "unit": "V", **kw}


def test_an_input_range_row_is_read_at_its_max():
    check = _vin([_vin_row(1.45, 5.5)])
    assert (check["status"], check["actual"]) == ("meets", "5.5 V")
    assert "max 5.5 V" in check["note"]
    assert _vin([_vin_row(1.45, 5.5)], 6)["status"] == "fails"
    assert _vin([_vin_row(1.45, 5.5), _vin_row(2, 4.5)])["actual"] == "4.5 V"   # the worst
    assert _vin([_vin_row(5.5, None)])["actual"] == "5.5 V"     # a table made for the old rule


def test_the_lowest_common_mode_is_a_limit_under_min():
    """(V-) - 0.1 V is printed under MIN; as a ``<=`` constraint's typical it was
    marginal for a part that guarantees it (TLV9062)."""
    for bound in ("min", "max"):
        got = triage_parts(
            {"part_class": "opamp", "constraints": [
                {"field": "input_headroom_low", "op": "<=", "value": 0, "unit": "V"}]},
            [{"mpn": "AMPX5921", "parameters": {}}],
            electrical_characteristics={"format": EC.EC_FORMAT, "mpn": "AMPX5921", "parameters": [
                {"quantity": "input_headroom_low", "parameter": "VCM", bound: -0.1, "unit": "V"}]})
        assert len(got["meets"]) == 1


# --- the server -------------------------------------------------------------

def test_the_descriptions_fit_the_cap():
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    for name in ("extract_electrical_characteristics", "save_electrical_characteristics"):
        assert len(tools[name].description) <= 2000


def test_estimate_counts_pages():
    one, ten = (T.estimate(n, T.DEFAULT_EXTRACTION_MODEL) for n in (1, 10))
    assert ten["usd_worst"] > one["usd_worst"] and ten["input_tokens"] > one["input_tokens"]


def test_a_footnote_on_a_columns_header_is_asked_for():
    assert "footnote on a column's header" in X.SYSTEM_PROMPT.replace("\n", " ")
