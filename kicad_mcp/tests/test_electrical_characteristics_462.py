"""#462 — datasheet electrical-characteristics tables: the file format and its
validator, the page finder, the extraction pass (fake client only) and the
merge into ``triage_parts`` (datasheet over distributor, reviewed over
unreviewed, a ``typ``-only value is not a guaranteed limit).

Hermetic: no network, no API key, no pypdf, no KiCad. The two fixtures under
``tests/data/electrical_characteristics/`` are hand-written, with
illustrative numbers for parts that do not exist.
"""
from __future__ import annotations

import copy
import json
import sys
import types
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.footprints.triage import triage_parts

DATA = Path(__file__).parent / "data" / "electrical_characteristics"
OPAMP = DATA / "EXAMPLEOPA321.electrical_characteristics.json"
LDO = DATA / "EXAMPLELDO733.electrical_characteristics.json"


def _raw(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _row(**kw) -> dict:
    return {"parameter": "Slew rate", "quantity": "slew_rate_v_per_us",
            "min": None, "typ": 6, "max": None, "unit": "V/µs", **kw}


def _table(rows, **kw) -> dict:
    return {"format": EC.EC_FORMAT, "mpn": "PARTX1", "parameters": rows, **kw}


# ---------------------------------------------------------------------------
# the file and its validator
# ---------------------------------------------------------------------------

class TestSchema:
    @pytest.mark.parametrize("path", [OPAMP, LDO])
    def test_fixtures_validate(self, path):
        assert EC.validate_table(_raw(path)) == []
        t = EC.load_ec_json(path)
        assert t.reviewed is True            # no "reviewed" key: a person's table
        assert all(r["quantity"] is None or r["quantity"] in EC.QUANTITIES
                   for r in t.parameters)

    def test_round_trip(self, tmp_path):
        t = EC.load_ec_json(OPAMP)
        t.reviewed = False
        path = EC.save_ec(t, tmp_path)
        assert path.name == "EXAMPLEOPA321" + EC.FILE_SUFFIX
        back = EC.load_ec_json(path)
        assert back.reviewed is False
        assert back.parameters == t.parameters
        assert EC.ec_json(back) == EC.ec_json(t)

    def test_unit_conversion(self):
        assert EC.row_quantity(10, "MHz").value == pytest.approx(1e7)
        assert EC.row_quantity(12, "nV/√Hz").unit == "V/sqrtHz"
        assert EC.row_quantity(600, "µA").value == pytest.approx(6e-4)
        assert EC.row_quantity(80, "dB").unit == "dB"
        assert EC.row_quantity(1, "furlongs") is None

    @pytest.mark.parametrize("data, needle", [
        ({"format": "kicad_mcp.pin_limits/1", "mpn": "X", "parameters": []}, "expected"),
        (_table([_row()], mpn=""), "no mpn"),
        (_table([]), "no parameters"),
        (_table([_row(parameter="")]), "needs its parameter"),
        (_table([_row(typ=None)]), "no min, typ or max"),
        (_table([_row(typ="6 V/us")]), "must be a number"),
        (_table([_row(typ=True)]), "must be a number"),
        (_table([_row(min=8, typ=6)]), "min <= typ <= max"),
        (_table([_row(quantity=5)]), "a quantity is a name"),
        (_table([_row(quantity="shielding")]), "the row has none"),
        (_table([_row(unit="MHz")]), "does not convert"),
        (_table([_row(quantity="supply_voltage_v", unit="V", min=1.8)]), "needs both"),
        (_table([_row(page=0)]), "a page is"),
        (_table([_row()], reviewed="yes"), "reviewed is"),
    ])
    def test_validator_names_the_problem(self, data, needle):
        problems = EC.validate_table(data)
        assert problems and any(needle in p for p in problems), problems
        with pytest.raises(EC.ECError):
            EC.table_from_dict(data)

    def test_validator_lists_every_problem(self):
        problems = EC.validate_table(_table([_row(typ=None), _row(unit="MHz")]))
        assert len(problems) == 2

    def test_plain_row_needs_no_known_unit(self):
        assert EC.validate_table(_table([_row(quantity=None, unit="V/mV")])) == []

    def test_dir_reports_bad_files(self, tmp_path):
        (tmp_path / ("BAD" + EC.FILE_SUFFIX)).write_text("{not json")
        EC.save_ec(EC.load_ec_json(LDO), tmp_path)
        tables, problems = EC.load_ec_dir(tmp_path)
        assert [t.mpn for t in tables] == ["EXAMPLELDO733"]
        assert len(problems) == 1 and "not readable JSON" in problems[0]
        assert EC.load_ec_dir(tmp_path / "missing")[1]

    def test_match_reviewed_first(self):
        mine = EC.load_ec_json(OPAMP)
        llm = copy.deepcopy(mine)
        llm.reviewed = False
        hits = EC.match_tables(["EXAMPLEOPA321IDBVR"], [llm, mine])
        assert [t.reviewed for t, _ in hits] == [True, False]
        assert hits[0][1] == "exact"                 # alias
        assert EC.match_tables(["EXAMPLEOPA321-TR"], [mine])[0][1] == "prefix"
        assert EC.match_tables(["EXAMPLEOPA321XYZ"], [mine]) == []        # may be another part
        assert EC.match_tables(["LM358"], [mine]) == []


# ---------------------------------------------------------------------------
# the page finder (text in, pages out)
# ---------------------------------------------------------------------------

class TestPages:
    TOC = "Table of Contents\n6.5 Electrical Characteristics ........ 5\n" + "....... 1\n" * 6
    ABS = "6.1 Absolute Maximum Ratings\nSupply voltage 6 V\nMIN MAX UNIT"
    EC1 = "6.5 Electrical Characteristics\nat TA = 25 C\nPARAMETER MIN TYP MAX UNIT\nVOS 0.5 2 mV"
    EC2 = "PARAMETER TEST CONDITIONS MIN TYP MAX UNIT\nGBW 10 MHz"
    GRAPH = "6.6 Typical Characteristics\nFigure 1. Offset vs temperature"

    def test_table_run_spans_pages(self):
        texts = [self.TOC, self.ABS, self.EC1, self.EC2, self.GRAPH, self.EC2]
        assert X.pick_ec_pages(texts) == [2, 3]

    def test_contents_page_never_picked(self):
        assert 0 not in X.pick_ec_pages([self.TOC + "\nMIN TYP MAX", self.EC1])

    def test_no_heading_uses_column_pages(self):
        assert X.pick_ec_pages([self.ABS, self.EC2, self.GRAPH]) == [1]

    def test_nothing_found_sends_the_front(self):
        assert X.pick_ec_pages(["x"] * 30) == list(range(X.FALLBACK_FRONT_PAGES))


# ---------------------------------------------------------------------------
# the extraction pass, with a fake client
# ---------------------------------------------------------------------------

def _extraction(rows=None) -> X.ECExtraction:
    rows = rows if rows is not None else [
        X.ECRow(quantity="gain_bandwidth_hz", parameter="GBW", typ=10, unit="MHz", page=2),
        X.ECRow(quantity="slew", parameter="Slew rate", typ=6, unit="V/µs", page=2),
        X.ECRow(quantity="psrr_db", parameter="PSRR", typ=90, unit="dB/V", page=1),
        X.ECRow(parameter="Unreadable", unit="mV", page=1)]
    return X.ECExtraction(part_number="PARTX1-Q1", rows=rows, notes="row 9 unreadable")


class _Client:
    def __init__(self, parsed, stop="end_turn"):
        self.calls = []
        self.messages = SimpleNamespace(stream=self._stream)
        text = "" if parsed is None else parsed.model_dump_json()
        self._resp = SimpleNamespace(content=[SimpleNamespace(type="text", text=text)],
                                     stop_reason=stop,
                                     usage=SimpleNamespace(input_tokens=9000,
                                                           output_tokens=2000))

    def _stream(self, **kw):
        self.calls.append(kw)
        return nullcontext(SimpleNamespace(get_final_message=lambda: self._resp))


@pytest.fixture
def no_pypdf(monkeypatch, tmp_path):
    """The extractor's PDF steps replaced: pages 4 and 5 (0-indexed 3, 4)."""
    slicer = types.ModuleType("silkrein.parts.extraction.pdf_slicer")
    slicer.slice_to_pages = lambda path, pages: b"%PDF-sliced"
    slicer.slice_datasheet = lambda path: b"%PDF-whole"
    monkeypatch.setitem(sys.modules, slicer.__name__, slicer)
    monkeypatch.setattr(X, "find_ec_pages", lambda path: [3, 4])
    pdf = tmp_path / "partx1.pdf"
    pdf.write_bytes(b"%PDF-1.4 stub")
    return pdf


class TestExtractor:
    def test_request_carries_the_vocabulary(self, no_pypdf):
        client = _Client(_extraction())
        res = X.extract_electrical_characteristics(no_pypdf, client=client,
                                                   part_number_hint="PARTX1")
        assert res["ok"] and res["sliced_pages"] == [4, 5]
        kw = client.calls[0]
        schema = kw["output_config"]["format"]["schema"]
        assert schema["properties"].keys() == X.ECExtraction.model_fields.keys()
        assert "input_noise_density_nv_sqrthz" in kw["system"][0]["text"]
        assert "PARTX1" in kw["messages"][0]["content"][1]["text"]
        assert res["model"] == kw["model"] and res["model_reported"] is None

    def test_the_model_that_answers_is_reported(self, no_pypdf):
        client = _Client(_extraction())
        client._resp.model = "another-model"
        res = X.extract_electrical_characteristics(no_pypdf, client=client, model="asked-for")
        assert (res["model"], res["model_reported"]) == ("asked-for", "another-model")

    @pytest.mark.parametrize("parsed, stop, needle", [
        (None, "max_tokens", "no usable structured output"),
        (_extraction(), "refusal", "no usable structured output"),
        (_extraction(rows=[]), "end_turn", "gives no row"),
    ])
    def test_failures_never_raise(self, no_pypdf, parsed, stop, needle):
        res = X.extract_electrical_characteristics(no_pypdf, client=_Client(parsed, stop))
        assert not res["ok"] and needle in res["error"]

    def test_missing_pdf(self, tmp_path):
        res = X.extract_electrical_characteristics(tmp_path / "none.pdf", client=object())
        assert not res["ok"] and "not found" in res["error"]

    def test_conversion_validates_rows(self):
        res = {"ok": True, "extraction": _extraction(), "sliced_pages": [4, 5],
               "model": "fake"}
        table, dropped = X.table_from_extraction(res, mpn="PARTX1", pdf_name="x.pdf")
        by = {r["parameter"]: r for r in table.parameters}
        assert table.reviewed is False and table.aliases == ["PARTX1-Q1"]
        assert by["GBW"]["page"] == 5                 # sliced page 2 → PDF page 5
        assert by["Slew rate"]["quantity"] is None    # unknown key kept as a plain row
        assert by["PSRR"]["quantity"] is None         # dB/V is not dB
        assert "Unreadable" not in by
        assert any("Unreadable: dropped" in d for d in dropped)
        assert EC.validate_table(json.loads(EC.ec_json(table))) == []

    def test_cache_bills_once_and_keeps_hand_edits(self, tmp_path):
        calls = []

        def fake(path, **kw):
            calls.append(kw)
            return {"ok": True, "extraction": _extraction(), "sliced_pages": None,
                    "model": "fake"}

        t, why = X.datasheet_characteristics(tmp_path / "x.pdf", mpn="PARTX1",
                                             cache_dir=tmp_path, extractor=fake)
        assert why is None and t.reviewed is False and Path(t.file).is_file()
        data = json.loads(Path(t.file).read_text())
        data["reviewed"] = True
        Path(t.file).write_text(json.dumps(data))
        again, _ = X.datasheet_characteristics(tmp_path / "x.pdf", mpn="PARTX1",
                                               cache_dir=tmp_path, extractor=fake)
        assert len(calls) == 1 and again.reviewed is True

    def test_failed_extraction_is_a_reason(self, tmp_path):
        t, why = X.datasheet_characteristics(
            tmp_path / "x.pdf", mpn="PARTX1",
            extractor=lambda p, **kw: {"ok": False, "error": "no key"})
        assert t is None and why == "no key"


# ---------------------------------------------------------------------------
# the merge into triage_parts
# ---------------------------------------------------------------------------

def _opamp(mpn="EXAMPLEOPA321IDBVR", **params) -> dict:
    return {"mpn": mpn, "quantity_available": 1000, "unit_price": 0.5,
            "product_status": "Active",
            "parameters": {"Gain Bandwidth Product": "8 MHz", "Slew Rate": "5V/µs",
                           "Voltage - Input Offset": "500 µV", **params}}


def _spec(*constraints, part_class="opamp") -> dict:
    return {"part_class": part_class,
            "constraints": [dict(zip(("field", "op", "value", "unit"), c, strict=True))
                            for c in constraints]}


def _checks(result, mpn=None) -> dict:
    entries = result["meets"] + result["marginal"] + result["fails"]
    e = next(x for x in entries if mpn is None or x["candidate"]["mpn"] == mpn)
    return {c["field"]: c for c in e["evaluation"]["checks"]}, e


class TestTriageMerge:
    def test_no_tables_changes_nothing_but_says_distributor(self):
        spec = _spec(("gain_bandwidth_hz", ">=", 5, "MHz"))
        a = triage_parts(spec, [_opamp()])
        b = triage_parts(spec, [_opamp()], electrical_characteristics=[])
        for r in (a, b):
            checks, e = _checks(r)
            assert checks["gain_bandwidth_hz"]["actual"] == "8e+06 Hz"
            assert e["field_sources"]["gain_bandwidth_hz"] == {"source": "distributor"}
        assert "datasheet" not in a and b["datasheet"]["tables"] == 0

    def test_datasheet_over_distributor(self):
        spec = _spec(("psrr_db", ">=", 70, "dB"), ("quiescent_current", "<=", 1, "mA"))
        # the table's current is per amplifier, so the number of them matters (#591)
        r = triage_parts(spec, [_opamp(**{"Current - Supply": "550µA",
                                          "Number of Circuits": "1"})],
                         electrical_characteristics=DATA)
        checks, e = _checks(r)
        assert e["evaluation"]["status"] == "meets"
        # PSRR: no distributor field at all; the datasheet's guaranteed min
        assert checks["psrr_db"]["actual"] == "80 dB"
        src = e["field_sources"]["quiescent_current"]
        assert (src["source"], src["replaced"], src["guaranteed"]) == (
            "datasheet", "0.00055 A", True)
        assert src["bounds"][0]["bound"] == "max" and src["bounds"][0]["page"] == 6
        assert checks["quiescent_current"]["actual"] == "0.0009 A"
        assert "datasheet EXAMPLEOPA321" in checks["quiescent_current"]["note"]
        assert r["datasheet"]["fields_by_candidate"]["EXAMPLEOPA321IDBVR"]
        assert "warning" not in r["datasheet"]

    def test_typ_only_is_not_a_guaranteed_limit(self):
        # GBW is typ-only in the table: 10 MHz >= 5 MHz passes, as a distributor's
        # typical does (#590), and the note says that nothing is guaranteed
        r = triage_parts(_spec(("gain_bandwidth_hz", ">=", 5, "MHz")), [_opamp()],
                         electrical_characteristics=DATA)
        checks, e = _checks(r)
        assert checks["gain_bandwidth_hz"]["status"] == "meets"
        assert "not a guaranteed min limit" in checks["gain_bandwidth_hz"]["note"]
        assert e["field_sources"]["gain_bandwidth_hz"]["guaranteed"] is False
        assert e["evaluation"]["status"] == "meets"

    def test_typ_only_failure_stands(self):
        r = triage_parts(_spec(("gain_bandwidth_hz", ">=", 50, "MHz")), [_opamp()],
                         electrical_characteristics=DATA)
        checks, _ = _checks(r)
        assert checks["gain_bandwidth_hz"]["status"] == "fails"

    def test_typ_only_unconstrained_field_is_used_plainly(self):
        r = triage_parts(_spec(("psrr_db", ">=", 70, "dB")), [_opamp()],
                         electrical_characteristics=DATA)
        _, e = _checks(r)
        src = e["field_sources"]["slew_rate_v_per_us"]
        assert src["bounds"][0]["bound"] == "typ" and src["guaranteed"] is True
        assert src["replaced"] == "5 V/us"

    def test_conservative_bound_across_rows(self):
        # VOS max is 2 mV at 25 C and 3 mV over temperature: 3 mV is the limit
        r = triage_parts(_spec(("input_offset_voltage", "<=", 2.5, "mV")), [_opamp()],
                         electrical_characteristics=DATA)
        checks, _ = _checks(r)
        assert checks["input_offset_voltage"]["status"] == "fails"
        assert checks["input_offset_voltage"]["actual"] == "0.003 V"

    def test_range_checks_both_bounds(self):
        ok = triage_parts(_spec(("output_voltage", "range", [3.2, 3.4], "V"),
                                part_class="ldo"),
                          [{"mpn": "EXAMPLELDO733", "parameters": {}}],
                          electrical_characteristics=LDO)
        checks, _ = _checks(ok)
        assert checks["output_voltage"]["status"] == "meets"
        assert checks["output_voltage"]["actual"] == "3.267 V .. 3.333 V"
        tight = triage_parts(_spec(("output_voltage", "range", [3.28, 3.32], "V"),
                                   part_class="ldo"),
                             [{"mpn": "EXAMPLELDO733", "parameters": {}}],
                             electrical_characteristics=LDO)
        assert _checks(tight)[0]["output_voltage"]["status"] != "meets"

    def test_ldo_dropout_reads_the_worst_max(self):
        cand = {"mpn": "EXAMPLELDO733",
                "parameters": {"Voltage Dropout (Max)": "0.25V @ 500mA"}}
        r = triage_parts(_spec(("dropout_voltage", "<=", 300, "mV"), part_class="ldo"),
                         [cand], electrical_characteristics=DATA)
        checks, e = _checks(r)
        assert checks["dropout_voltage"]["actual"] == "0.38 V"
        assert checks["dropout_voltage"]["status"] == "fails"
        assert e["field_sources"]["dropout_voltage"]["replaced"] == "0.25 V"

    def test_interval_supply_span(self):
        r = triage_parts(_spec(("supply_voltage_v", "==", 3.3, "V")),
                         [_opamp()], electrical_characteristics=DATA)
        checks, e = _checks(r)
        assert checks["supply_voltage_v"]["status"] == "meets"
        assert e["field_sources"]["supply_voltage_v"]["source"] == "datasheet"

    def test_reviewed_over_unreviewed(self):
        mine = _raw(OPAMP)
        llm = copy.deepcopy(mine)
        llm["reviewed"] = False
        for row in llm["parameters"]:
            if row["quantity"] == "psrr_db":
                row["min"] = 60          # the extraction misread the cell
            if row["quantity"] == "cmrr_db":
                row["min"] = 90
        mine["parameters"] = [r for r in mine["parameters"] if r["quantity"] != "cmrr_db"]
        r = triage_parts(_spec(("psrr_db", ">=", 70, "dB"), ("cmrr_db", ">=", 80, "dB")),
                         [_opamp()], electrical_characteristics=[llm, mine])
        checks, e = _checks(r)
        assert checks["psrr_db"]["actual"] == "80 dB"          # the reviewed table
        assert e["field_sources"]["psrr_db"]["reviewed"] is True
        # a field only the unreviewed table has is still used, and says so
        assert checks["cmrr_db"]["actual"] == "90 dB"
        assert e["field_sources"]["cmrr_db"]["reviewed"] is False
        assert "unreviewed extraction" in checks["cmrr_db"]["note"]
        assert "EXAMPLEOPA321" in r["datasheet"]["warning"]

    def test_unmatched_candidate_keeps_distributor_values(self):
        r = triage_parts(_spec(("gain_bandwidth_hz", ">=", 5, "MHz")),
                         [_opamp(mpn="OTHER100")], electrical_characteristics=DATA)
        checks, e = _checks(r)
        assert checks["gain_bandwidth_hz"]["status"] == "meets"
        assert e["field_sources"]["gain_bandwidth_hz"]["source"] == "distributor"

    def test_bad_table_is_a_problem_not_an_error(self):
        r = triage_parts(_spec(("gain_bandwidth_hz", ">=", 5, "MHz")), [_opamp()],
                         electrical_characteristics=[_table([_row(typ=None)])])
        assert r["ok"] and r["datasheet"]["problems"]

    def test_a_researched_typical_does_not_lose_to_an_unresearched_one(self):
        # the datasheet's typical 6 V/us replaces the distributor's 2 V/us and is
        # compared with the other part's 5.5 V/us, a typical as well (#590)
        spec = {**_spec(("slew_rate_v_per_us", ">=", 1, "V/us")),
                "priorities": ["slew_rate_v_per_us"]}
        other = _opamp(mpn="OTHER100", **{"Slew Rate": "5.5V/µs"})
        mine = _opamp(**{"Slew Rate": "2V/µs"})
        r = triage_parts(spec, [mine, other], electrical_characteristics=DATA)
        assert [e["candidate"]["mpn"] for e in r["ranked"]] == ["EXAMPLEOPA321IDBVR",
                                                                 "OTHER100"]
        assert _checks(r, "EXAMPLEOPA321IDBVR")[0]["slew_rate_v_per_us"]["actual"] == "6 V/us"
