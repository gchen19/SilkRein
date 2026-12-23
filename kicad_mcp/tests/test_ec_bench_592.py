"""#592 — the benchmark of electrical-characteristics extraction: its truth files,
its score, and that it spends nothing unless told to. No network, no key."""
from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace

import pytest
from silkrein.parts.datasheets.fetcher import FetchResult
from silkrein.parts.extraction import ec_bench as B
from silkrein.parts.extraction import ec_table_tool as T
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.footprints.triage import triage_parts
from silkrein.parts.footprints.triage_conditions import read_conditions

from tests._text_pdf import make_pdf

OPAMPS = {"LM358B", "OPA2350", "OPA333", "TLV9001", "TLV9062"}
REGULATORS = {"TLV62569", "TLV755P", "TPS62743", "TPS62840", "TPS7A20"}


def _row(quantity="gain_bandwidth_hz", lo=8, typ=12, hi=None, unit="MHz",
         conditions="VS = 5 V, f = 10 kHz"):
    return {"quantity": quantity, "parameter": "p", "symbol": None, "min": lo, "typ": typ,
            "max": hi, "unit": unit, "conditions": conditions, "page": 1}


VOS = _row("input_offset_voltage", None, 0.5, 2, "mV", "TA = 25 C")
TRUTH = {"mpn": "X1", "parameters": [_row(), VOS],
         "either_way": [_row("output_current", 1, None, None, "A", "switch limit")]}


def _score(*rows, truth=TRUTH):
    return B.score_table(truth, EC.table_from_dict(
        {"format": EC.EC_FORMAT, "mpn": "X1", "parameters": list(rows)}))


# --- the truth --------------------------------------------------------------

def test_the_truth_is_five_opamps_and_five_regulators_with_their_sources():
    truths = {t["mpn"]: t for t in B.load_truth()}
    assert set(truths) == OPAMPS | REGULATORS
    for t in truths.values():
        assert t["reviewed"] is False and "no person" in t["origin"]
        assert t["source"]["url"].startswith("https://www.ti.com/")
        assert len(t["source"]["sha256"]) == 64
        rows = t["parameters"] + t["either_way"]
        assert all(r["page"] in t["source"]["pages"] and r["quantity"] in B.SCOPE for r in rows)


def test_the_truth_scores_full_marks_against_itself():
    for t in B.load_truth():
        s = B.score_table(t, EC.table_from_dict(t))
        assert s["rows"]["missing"] == s["rows"]["extra"] == s["wrong_rows"] == []
        assert s["conditions"]["rows_right"] == len(t["parameters"])


def test_the_truth_states_its_conditions_as_numbers():
    """Every condition a row states as a number is in ``measured_at``, and is what the
    row's words say (#590)."""
    rows = [r for t in B.load_truth() for r in t["parameters"] + t["either_way"]]
    for r in rows:
        said = read_conditions(r["conditions"]).spans
        assert said.items() <= read_conditions(None, r.get("measured_at")).spans.items(), r
    assert T._disagree(rows) == []
    assert sum("measured_at" in r for r in rows) >= len(rows) - 3    # those three state none


def _judged(mpn, listing, part_class, point, field, op, value, unit):
    truth = next(t for t in B.load_truth() if t["mpn"] == mpn)
    got = triage_parts(
        {"part_class": part_class, "operating_point": point,
         "constraints": [{"field": field, "op": op, "value": value, "unit": unit}]},
        [{"mpn": mpn, "parameters": listing}], electrical_characteristics=truth)
    (row,) = [r for b in ("meets", "marginal", "fails") for r in got[b]]
    return row["evaluation"]["checks"][0]


def test_the_truth_judges_an_opamp_at_1v8():
    at = {"supply": {"value": 1.8, "unit": "V"}, "ambient": {"value": 25, "unit": "C"}}
    dual = {"Number of Circuits": "2"}
    cmrr = _judged("TLV9062", dual, "opamp", at, "cmrr_db", ">=", 70, "dB")
    assert cmrr["actual"] == "81 dB" and "VS = 1.8 V" in cmrr["note"]
    gbw = _judged("TLV9062", dual, "opamp", at, "gain_bandwidth_hz", ">=", 1, "MHz")
    assert gbw["status"] == "marginal" and "given at 5 V, project is 1.8 V" in gbw["note"]
    # 750 µA for each amplifier (#591)
    iq = _judged("TLV9062", dual, "opamp", {"supply": {"value": 5.5, "unit": "V"},
                                            "ambient": {"value": 25, "unit": "C"}},
                 "quiescent_current", "<=", 1.6, "mA")
    assert (iq["status"], iq["actual"]) == ("meets", "0.0015 A")


@pytest.mark.parametrize("volts, limit", [(3.3, "0.258 V"), (2.5, "0.345 V"), (3.0, "0.345 V")])
def test_the_truth_judges_a_regulator_at_its_output_voltage(volts, limit):
    """3.3 V is where one band ends (``VOUT < 3.3 V``) and the next begins."""
    at = {"output_voltage": {"value": volts, "unit": "V"},
          "load_current": {"value": 500, "unit": "mA"},
          "ambient": {"min": -40, "max": 125, "unit": "C"}}
    chk = _judged("TLV755P", {}, "ldo", at, "dropout_voltage", "<=", 400, "mV")
    assert (chk["status"], chk["actual"]) == ("meets", limit)


# --- the score --------------------------------------------------------------

def test_each_kind_of_mistake_is_counted_apart():
    right = _score(_row(), VOS)
    assert right["rows"] == {"truth": 2, "found": 2, "missing": [], "extra": []}
    assert right["values"] == {"right": 4, "wrong": 0, "left_out": 0, "invented": 0}

    s = _score(_row(typ=21), VOS)
    assert (s["values"]["wrong"], s["units"]["wrong"]) == (1, 0) and len(s["wrong_rows"]) == 1
    s = _score(_row(unit="kHz"), VOS)
    assert (s["values"]["wrong"], s["units"]["wrong"]) == (0, 1)
    s = _score(_row(), {**VOS, "min": 0.5, "typ": None})    # a cell put in another column
    assert (s["values"]["left_out"], s["values"]["invented"]) == (1, 1)
    s = _score(_row(conditions="VS = 5 V, f = 1 kHz"), VOS)
    assert s["values"]["right"] == 4 and s["conditions"]["rows_right"] == 1
    assert (s["conditions"]["left_out"], s["conditions"]["extra"]) == (1, 1)
    s = _score({**_row(), "measured_at": {"vs": {"min": 1.8, "max": 1.8, "unit": "V"},
                                          "iout": {"min": 1, "max": 1, "unit": "mA"}}}, {
        **VOS, "conditions": ""})
    assert s["measured_at"] == {"right": 1, "wrong": 1, "left_out": 1, "extra": 1}
    s = _score(VOS, _row("slew_rate_v_per_us", None, 5, None, "V/us"))
    assert "gain_bandwidth_hz 8/12/- MHz" in s["rows"]["missing"][0]
    assert "slew_rate_v_per_us" in s["rows"]["extra"][0]


def test_the_same_value_in_another_unit_is_right():
    s = _score(_row(lo=8000, typ=12000, unit="kHz"), {**VOS, "typ": 500, "max": 2000, "unit": "µV"})
    assert s["values"]["right"] == 4 and s["units"] == {"right": 2, "wrong": 0}


def test_an_arguable_row_counts_neither_way_and_a_plain_row_is_not_scored():
    s = _score(_row(), VOS, TRUTH["either_way"][0], {**_row(), "quantity": None})
    assert s["rows"]["extra"] == [] and s["rows"]["truth"] == 2
    assert _score(_row(), VOS)["rows"]["missing"] == []


def test_rows_of_one_quantity_are_matched_to_their_own():
    truth = {"mpn": "X1", "parameters": [_row(typ=t, lo=None, conditions=c) for t, c in (
        (10, "f = 1 kHz"), (10, "f = 10 kHz"), (20, "f = 100 kHz"))]}
    s = _score(*reversed(truth["parameters"]), truth=truth)
    assert s["values"]["right"] == 3 and s["conditions"]["rows_right"] == 3


@pytest.mark.parametrize("text, numbers", [
    ("VS = 5V, f = 10kHz", {5, 10_000}), ("IOUT = 1 to 300 mA", {0.001, 0.3}),
    ("RL = 10k connected to VS / 2", {10_000}), ("TA = \u221240°C to +125°C", {40, 125}),
    ("", set()), (None, set())])
def test_condition_numbers(text, numbers):
    assert B.condition_numbers(text) == numbers


# --- the runs ---------------------------------------------------------------

@pytest.fixture
def bench(tmp_path, monkeypatch):
    """One truth file, its datasheet, and a model client that counts its calls."""
    pdf = make_pdf(tmp_path / "source.pdf", ["Electrical Characteristics", "MIN TYP MAX UNIT"])
    truth = {"format": EC.EC_FORMAT, "mpn": "X1", "reviewed": False, "origin": "test",
             **copy.deepcopy(TRUTH), "source": {
                 "url": "https://maker.example/x1.pdf",
                 "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest()}}
    (tmp_path / "truth").mkdir()
    path = tmp_path / "truth" / f"X1{EC.FILE_SUFFIX}"
    path.write_text(json.dumps(truth))
    (tmp_path / "key").write_text("not-a-key\n")
    calls: list = []

    def extract(pdf_path, *, client, model, part_number_hint=None, **kw):
        calls.append(client.api_key)
        return {"ok": True, "model": model, "model_reported": f"{model}-x",
                "input_tokens": 9000, "output_tokens": 1000,
                "sliced_pages": [1], "extraction": X.ECExtraction.model_validate(
                    {"part_number": "X1", "rows": [_row(), VOS]})}

    def fetch(url, out, **kw):
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(pdf.read_bytes())
        return FetchResult(ok=True, url=url, path=str(out))

    monkeypatch.setattr(X, "extract_electrical_characteristics", extract)
    monkeypatch.setitem(__import__("sys").modules, "anthropic", SimpleNamespace(
        Anthropic=lambda api_key: SimpleNamespace(api_key=api_key)))

    def run(*args):
        return B.main(["--truth", str(tmp_path / "truth"), "--pdfs", str(tmp_path / "pdfs"),
                       *map(str, args)], fetch=fetch)
    return SimpleNamespace(run=run, calls=calls, dir=tmp_path, truth=path)


def test_a_paid_run_refuses_without_a_cap_and_a_key_file(bench):
    out, key = ("--out", bench.dir / "out"), ("--key-file", bench.dir / "key")
    for args in ((), out, (*out, "--max-usd", 5), (*out, *key)):
        with pytest.raises(SystemExit) as stop:
            bench.run(*args)
        assert stop.value.code == 2
    assert bench.run(*out, *key, "--max-usd", 0.01) == 3        # below the worst case
    assert bench.run(*out, *key, "--max-usd", 5, "--model", "unpriced") == 3
    assert bench.run(*out, *key, "--max-usd", "nan") == 3       # above no cap
    assert bench.calls == []


def test_a_dry_run_prints_the_cost_and_calls_nothing(bench, capsys):
    assert bench.run("--dry-run") == 0
    assert "worst case $" in capsys.readouterr().out and bench.calls == []


def test_a_paid_run_reports_the_score_and_its_cost(bench):
    out = bench.dir / "out"
    assert bench.run("--out", out, "--key-file", bench.dir / "key", "--max-usd", 5) == 0
    report = json.loads((out / "ec_bench_report.json").read_text())
    assert bench.calls == ["not-a-key"] and report["usd"]["X1"] > 0
    assert report["total"]["values"] == {"right": 4, "wrong": 0, "left_out": 0, "invented": 0}
    assert "not-a-key" not in json.dumps(report)
    assert report["model_reported"] == {"X1": f"{report['model']}-x"}   # what answered
    # the saved tables can be scored again for free
    assert B.main(["--truth", str(bench.dir / "truth"), "--score", str(out)]) == 0
    assert len(bench.calls) == 1


def test_an_unknown_cost_is_not_counted_as_zero(bench, monkeypatch, capsys):
    monkeypatch.setattr(X, "extract_electrical_characteristics", lambda *a, **kw: {
        "ok": False, "error": "connection lost", "usage_unknown": True})
    out = bench.dir / "out"
    assert bench.run("--out", out, "--key-file", bench.dir / "key", "--max-usd", 5) == 0
    assert json.loads((out / "ec_bench_report.json").read_text())["usd"] == {"X1": None}
    assert "an unknown cost for X1" in capsys.readouterr().out


def test_a_datasheet_revised_since_is_skipped(bench, capsys):
    truth = json.loads(bench.truth.read_text())
    truth["source"]["sha256"] = "0" * 64
    bench.truth.write_text(json.dumps(truth))
    assert bench.run("--out", bench.dir / "out", "--key-file", bench.dir / "key",
                     "--max-usd", 5) == 0
    assert "not the revision" in capsys.readouterr().out and bench.calls == []


def _paid(bench, out):
    code = bench.run("--out", out, "--key-file", bench.dir / "key", "--max-usd", 5)
    return code, json.loads((out / "ec_bench_report.json").read_text())


def test_a_table_of_an_earlier_run_is_not_scored_as_this_one(bench, monkeypatch, capsys):
    out = bench.dir / "out"
    assert _paid(bench, out)[1]["total"]["values"]["right"] == 4
    monkeypatch.setattr(X, "extract_electrical_characteristics", lambda *a, **kw: {
        "ok": False, "error": "the model refused", "input_tokens": 9000, "output_tokens": 10})
    code, report = _paid(bench, out)
    assert code == 0 and report["parts"] == [] and report["total"] == {}
    assert report["skipped"] == ["X1: the model refused"] and report["usd"]["X1"] > 0


def test_a_run_whose_tables_cannot_be_written_spends_nothing(bench, capsys):
    (bench.dir / "out").write_text("a file where the directory should be")
    assert bench.run("--out", bench.dir / "out", "--key-file", bench.dir / "key",
                     "--max-usd", 5) == 3
    assert "nothing can be written" in capsys.readouterr().out and bench.calls == []


def test_a_table_that_cannot_be_written_ends_the_run_with_its_cost(bench, monkeypatch):
    second = json.loads(bench.truth.read_text())
    (bench.truth.parent / f"X2{EC.FILE_SUFFIX}").write_text(json.dumps({**second, "mpn": "X2"}))

    def full(*a, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(EC, "save_ec", full)
    _, report = _paid(bench, bench.dir / "out")
    assert len(bench.calls) == 1 and list(report["usd"]) == ["X1"] and report["usd"]["X1"] > 0
    first, second = report["skipped"]
    assert "No space left" in first and second.startswith("X2: not run")


def test_the_typical_column_of_the_opa2350_is_at_its_footnotes_supply():
    """"(1) VS = 5 V", on the header of the TYP column."""
    truth = next(t for t in B.load_truth() if t["mpn"] == "OPA2350")
    only_typ = [r for r in truth["parameters"] if r["min"] is None and r["max"] is None]
    assert len(only_typ) == 5
    for r in only_typ:
        assert "VS = 5 V" in r["conditions"], r["parameter"]
        assert r["measured_at"]["vs"] == {"min": 5, "max": 5, "unit": "V"}
    at = {"ambient": {"value": 25, "unit": "C"}}
    for volts, status in ((5, "meets"), (3.3, "marginal")):
        chk = _judged("OPA2350", {}, "opamp", {**at, "supply": {"value": volts, "unit": "V"}},
                      "gain_bandwidth_hz", ">=", 10, "MHz")
        assert chk["status"] == status, chk
