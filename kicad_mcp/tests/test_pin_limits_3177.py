"""SR-3177 — datasheet pin-voltage limits: the file format, the extraction pass
(the SDK on a fake transport), the overlay hook and a seeded over-voltage fault.

Hermetic: no network, no API key, no KiCad. The overlay tests need the
analysis package's own dependencies and skip without them.
"""
from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

from kicad_mcp import pin_limits as PL
from tests import _fake_anthropic
from tests._fake_anthropic import streamed


def _table(**pins) -> PL.PinLimitTable:
    return PL.PinLimitTable(mpn="SENSORX100", pins=[{"name": n, **v} for n, v in pins.items()])


# ---------------------------------------------------------------------------
# the file
# ---------------------------------------------------------------------------

class TestFormat:
    def test_round_trip(self, tmp_path):
        t = PL.PinLimitTable(
            mpn="TPS61235P", aliases=["TPS61235PRWLR"], reviewed=False, notes=["n"],
            pins=[{"name": "VIN", "numbers": ["1"], "abs_max": {"min": -0.3, "max": 6.0},
                   "recommended": {"min": 2.3, "max": 5.5}, "pages": [4]},
                  {"name": "EN", "abs_max": {"min": -0.3, "max": {
                      "ref": "VIN", "offset": 0.3, "cap": 6.0}}},
                  {"name": "BOOT", "pin_to_pin": [{"from": "SW", "min": -0.3, "max": 6.0}]}])
        path = PL.save_limits(t, tmp_path)
        assert path.name == "TPS61235P.pin_limits.json"
        assert json.loads(path.read_text())["format"] == PL.LIMITS_FORMAT
        back = PL.load_limits_json(path)
        assert (back.mpn, back.aliases, back.reviewed, back.notes) == (
            "TPS61235P", ["TPS61235PRWLR"], False, ["n"])
        assert back.pins == t.pins
        assert PL.limits_json(back) == PL.limits_json(t)

    def test_hand_written_file_counts_as_reviewed(self, tmp_path):
        f = tmp_path / "x.pin_limits.json"
        f.write_text(json.dumps({"format": PL.LIMITS_FORMAT, "mpn": "X1",
                                 "pins": [{"name": "A", "abs_max": {"max": 3.6}}]}))
        t = PL.load_limits_json(f)
        assert t.reviewed is True
        assert t.pins == [{"name": "A", "abs_max": {"min": None, "max": 3.6}}]

    @pytest.mark.parametrize("data, needle", [
        ({"format": "kicad_mcp.pin_functions/1", "mpn": "X", "pins": []}, "expected"),
        ({"format": PL.LIMITS_FORMAT, "pins": [{"name": "A"}]}, "no mpn"),
        ({"format": PL.LIMITS_FORMAT, "mpn": "X", "pins": []}, "no pins"),
        ({"format": PL.LIMITS_FORMAT, "mpn": "X", "pins": [{"abs_max": {}}]}, "needs a name"),
        ({"format": PL.LIMITS_FORMAT, "mpn": "X",
          "pins": [{"name": "A", "abs_max": {"max": "6V"}}]}, "a bound is"),
        ({"format": PL.LIMITS_FORMAT, "mpn": "X",
          "pins": [{"name": "A", "abs_max": {"max": {"ref": "VDD", "offset": "x"}}}]},
         "must be numbers"),
    ])
    def test_bad_files_are_refused_with_a_reason(self, tmp_path, data, needle):
        f = tmp_path / "bad.pin_limits.json"
        f.write_text(json.dumps(data))
        with pytest.raises(PL.PinLimitError, match=needle):
            PL.load_limits_json(f)

    def test_cache_dir_reports_unusable_files(self, tmp_path):
        PL.save_limits(_table(A={"abs_max": {"max": 3.6}}), tmp_path)
        (tmp_path / "junk.pin_limits.json").write_text("{not json")
        tables, problems = PL.load_cache_dir(tmp_path)
        assert list(tables) == ["SENSORX100"]
        assert len(problems) == 1 and "junk" in problems[0]
        assert PL.load_cache_dir(tmp_path / "missing") == ({}, [])


class TestBoundsAndMatching:
    def test_absolute_bound_ignores_the_rail(self):
        assert PL.resolve_bound(3.6, None) == 3.6
        assert PL.resolve_bound(None, 3.3) is None

    def test_relative_bound_resolves_against_the_supply(self):
        b = {"ref": "VDD", "offset": 0.3, "cap": None}
        assert PL.resolve_bound(b, 3.3) == pytest.approx(3.6)
        assert PL.resolve_bound(b, None) is None

    def test_cap_limits_an_upper_bound_only_from_above(self):
        b = {"ref": "VDD", "offset": 0.3, "cap": 4.0}
        assert PL.resolve_bound(b, 5.0) == 4.0
        assert PL.resolve_bound(b, 1.8) == pytest.approx(2.1)
        assert PL.resolve_bound({"ref": "VDD", "offset": -0.3, "cap": 0.0}, 0.1,
                                upper=False) == 0.0

    def test_match_exact_alias_and_prefix(self):
        tables = {"TPS61235P": PL.PinLimitTable(mpn="TPS61235P", pins=[],
                                                aliases=["TPS61235PRWLT"])}
        assert PL.match_table(["tps61235p"], tables)[1] == "exact"
        assert PL.match_table(["TPS61235PRWLT"], tables)[1] == "exact"
        assert PL.match_table(["TPS61235PRWLR"], tables)[1] == "prefix"
        assert PL.match_table(["TPS6123"], tables) is None

    def test_short_key_never_prefix_matches(self):
        tables = {"LM35": PL.PinLimitTable(mpn="LM35", pins=[])}
        assert PL.match_table(["LM358"], tables) is None

    def test_pin_names(self):
        assert PL.name_tokens("EN/UVLO") == {"EN/UVLO", "EN", "UVLO"}
        assert PL.name_tokens("~{RESET}") == {"RESET"}
        assert PL.is_ground_name("PGND") and PL.is_ground_name("VSS")
        assert not PL.is_ground_name("VDD")


class TestRowsToTable:
    def _row(self, table, pins, lo=None, hi=None, **kw):
        return {"table": table, "parameter": kw.pop("parameter", "row"),
                "pins": [{"name": p, "number": n} for p, n in pins],
                "min": lo, "max": hi, **kw}

    def test_group_rows_expand_to_pins_and_tables_merge(self):
        rows = [
            self._row("absolute_maximum", [("EN", "3"), ("PG", "4")],
                      {"volts": -0.3}, {"volts": 0.3, "relative_to": "VIN", "cap_volts": 6.0},
                      page=5),
            self._row("absolute_maximum", [("VIN", "1")], {"volts": -0.3}, {"volts": 6.0}),
            self._row("recommended_operating", [("VIN", "1")], {"volts": 2.3}, {"volts": 5.5},
                      page=6),
            self._row("absolute_maximum", [("BOOT", "7")], {"volts": -0.3}, {"volts": 6.0},
                      measured_from="SW"),
            self._row("absolute_maximum", [("BOOT", "7")], {"volts": -0.3}, {"volts": 12.0},
                      measured_from="GND"),
        ]
        t = PL.table_from_rows(rows, mpn="X")
        by = {p["name"]: p for p in t.pins}
        assert set(by) == {"EN", "PG", "VIN", "BOOT"}
        assert by["EN"]["abs_max"]["max"] == {"ref": "VIN", "offset": 0.3, "cap": 6.0}
        assert by["PG"]["numbers"] == ["4"] and by["PG"]["pages"] == [5]
        assert by["VIN"]["recommended"] == {"min": 2.3, "max": 5.5}
        assert by["BOOT"]["pin_to_pin"] == [{"from": "SW", "min": -0.3, "max": 6.0}]
        assert by["BOOT"]["abs_max"]["max"] == 12.0
        assert t.reviewed is False

    def test_two_rows_for_one_pin_keep_the_tighter(self):
        rows = [self._row("absolute_maximum", [("A", None)], None, {"volts": 6.0}),
                self._row("absolute_maximum", [("A", None)], None, {"volts": 4.0})]
        t = PL.table_from_rows(rows, mpn="X")
        assert t.pins[0]["abs_max"]["max"] == 4.0
        assert any("two abs_max rows" in n for n in t.notes)

    def test_relative_to_ground_is_absolute(self):
        rows = [self._row("absolute_maximum", [("A", None)],
                          {"volts": -0.3, "relative_to": "GND"}, {"volts": 3.6})]
        assert PL.table_from_rows(rows, mpn="X").pins[0]["abs_max"]["min"] == -0.3


# ---------------------------------------------------------------------------
# the extraction pass (fake client)
# ---------------------------------------------------------------------------

@pytest.fixture
def X():
    pytest.importorskip("pypdf")
    try:
        from kicad_mcp.extraction import pin_limit_extractor
    except ImportError as e:  # the extraction package's own deps
        pytest.skip(f"extraction package not importable: {e}")
    return pin_limit_extractor


@pytest.fixture
def blank_pdf(tmp_path):
    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    w.write(buf)
    p = tmp_path / "part.pdf"
    p.write_bytes(buf.getvalue())
    return p


def _extraction(X, page=2):
    return X.PinLimitExtraction(part_number="SENSORX100", rows=[
        X.LimitRow(table="absolute_maximum", parameter="EN, SDA, SCL", page=page,
                   pins=[X.PinRef(name="EN", number="3"), X.PinRef(name="SDA", number="4")],
                   min=X.VoltageBound(volts=-0.3),
                   max=X.VoltageBound(volts=0.3, relative_to="VDD", cap_volts=3.6)),
        X.LimitRow(table="absolute_maximum", parameter="VDD", page=page,
                   pins=[X.PinRef(name="VDD", number="1")],
                   min=X.VoltageBound(volts=-0.3), max=X.VoltageBound(volts=4.0)),
        X.LimitRow(table="recommended_operating", parameter="VDD",
                   pins=[X.PinRef(name="VDD", number="1")],
                   min=X.VoltageBound(volts=1.7), max=X.VoltageBound(volts=3.6))])


class TestExtractor:
    def test_request_follows_the_opus_5_5_contract(self, X, blank_pdf, monkeypatch):
        sent = _fake_anthropic.install(
            monkeypatch, streamed(_extraction(X).model_dump_json(), "end_turn", 3000))
        res = X.extract_pin_limits(blank_pdf, part_number_hint="SENSORX100")
        assert res["ok"], res
        assert res["extraction"] == _extraction(X)
        (kw,) = sent
        assert kw["model"] == "claude-opus-5-5"
        assert kw["output_config"]["effort"] == "high"
        assert kw["output_config"]["format"]["type"] == "json_schema"
        assert "rows" in kw["output_config"]["format"]["schema"]["properties"]
        assert kw["thinking"] == {"type": "adaptive"}
        assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
        for banned in ("temperature", "top_p", "tool_choice", "budget_tokens"):
            assert banned not in kw
        assert kw["messages"][-1]["role"] == "user"
        assert "SENSORX100" in kw["messages"][0]["content"][1]["text"]
        assert res["sliced_pages"] == [1, 2, 3]  # no heading found: the front pages

    @pytest.mark.parametrize("text, stop, needle", [
        ('{"part_number": "SEN', "max_tokens", "max_tokens"), ("", "refusal", "refusal"),
        ('{"rows": "not a model"}', "end_turn", "off-schema")])
    def test_a_billed_answer_without_a_table_keeps_its_usage(self, X, blank_pdf, monkeypatch,
                                                             text, stop, needle):
        _fake_anthropic.install(monkeypatch, streamed(text, stop, 700))
        res = X.extract_pin_limits(blank_pdf)
        assert res["ok"] is False and needle in res["error"]
        assert (res["input_tokens"], res["output_tokens"]) == (9500, 700)
        assert res["usage_unknown"] is False

    def test_an_extraction_with_no_limits_is_an_error(self, X, blank_pdf, monkeypatch):
        empty = X.PinLimitExtraction(part_number="X", rows=[
            X.LimitRow(table="absolute_maximum", parameter="ESD", pins=[])])
        _fake_anthropic.install(monkeypatch, streamed(empty.model_dump_json(), "end_turn", 9))
        res = X.extract_pin_limits(blank_pdf)
        assert res["ok"] is False and "no voltage limit" in res["error"]

    def test_missing_pdf(self, X, tmp_path):
        assert X.extract_pin_limits(tmp_path / "none.pdf")["ok"] is False

    def test_datasheet_limits_caches_and_reuses(self, X, blank_pdf, tmp_path):
        calls = []

        def fake(pdf, **kw):
            calls.append(kw)
            return {"ok": True, "model": "claude-opus-5-5", "sliced_pages": [4, 9],
                    "extraction": _extraction(X, page=2)}
        cache = tmp_path / "cache"
        t, err = X.datasheet_limits(blank_pdf, mpn="SENSORX100", cache_dir=cache, extractor=fake)
        assert err is None and t.reviewed is False
        by = {p["name"]: p for p in t.pins}
        assert by["EN"]["pages"] == [9]  # sliced page 2 → original page 9
        assert by["VDD"]["recommended"] == {"min": 1.7, "max": 3.6}
        again, err = X.datasheet_limits(blank_pdf, mpn="SENSORX100", cache_dir=cache,
                                        extractor=fake)
        assert err is None and len(calls) == 1
        assert again.pins == t.pins

    def test_datasheet_limits_passes_on_the_failure(self, X, blank_pdf, tmp_path):
        cache = tmp_path / "cache"
        t, err = X.datasheet_limits(blank_pdf, mpn="X1", cache_dir=cache,
                                    extractor=lambda pdf, **kw: {"ok": False, "error": "boom"})
        assert t is None and err == "boom"
        assert not cache.exists()

    def test_dry_run_calls_nothing(self, X, blank_pdf, tmp_path, monkeypatch, capsys):
        from kicad_mcp.extraction import pin_limits_run as R

        def no_call(*a, **k):
            msg = "a dry run must not extract"
            raise AssertionError(msg)
        monkeypatch.setattr(X, "extract_pin_limits", no_call)
        dup = tmp_path / "copy.pdf"
        dup.write_bytes(blank_pdf.read_bytes())
        rc = R.main([f"{blank_pdf}:SENSORX100", str(dup), "--dry-run", "--json",
                     "--cache-dir", str(tmp_path / "cache")])
        out = capsys.readouterr().out
        summary = json.loads(out[out.index("{"):])
        assert rc == 0
        assert summary["pdfs"] == 1 and summary["duplicates_skipped"] == 1
        assert summary["usd_typical"] > 0 and summary["usd_worst"] > summary["usd_typical"]

    def test_live_run_refuses_above_max_usd(self, X, blank_pdf, tmp_path, monkeypatch):
        from kicad_mcp.extraction import pin_limits_run as R
        monkeypatch.setattr(X, "extract_pin_limits", lambda *a, **k: pytest.fail("called"))
        args = [str(blank_pdf), "--cache-dir", str(tmp_path / "c")]
        with pytest.raises(SystemExit):
            R.main(args)  # no --max-usd
        assert R.main([*args, "--max-usd", "0.01"]) == 2
        assert R.main([*args, "--max-usd", "nan"]) == 2

    def test_a_cap_that_is_no_number_stops_each_call_too(self, X, tmp_path, monkeypatch):
        from kicad_mcp.extraction import pin_limits_run as R
        monkeypatch.setattr(X, "extract_pin_limits", lambda *a, **k: pytest.fail("called"))
        jobs = [({"mpn": "A", "cached": False, "pdf": tmp_path / "a.pdf"}, {"usd_worst": 1.0})]
        assert R._run(jobs, SimpleNamespace(key_file=None, max_usd=float("nan"), model="m",
                                            max_tokens=1), tmp_path) == 0

    @staticmethod
    def _three_parts(tmp_path, monkeypatch, body, status=200):
        """A live run over three parts under a cap that holds one worst case (and the
        ledger it leaves): ``(requests sent, ledger, worst case of one part)``."""
        from pypdf import PdfWriter

        from kicad_mcp.extraction import pin_limits_run as R
        args = []
        for n in range(3):
            w = PdfWriter()
            w.add_blank_page(width=600 + n, height=792)
            w.write(tmp_path / f"p{n}.pdf")
            args.append(f"{tmp_path / f'p{n}.pdf'}:PART{n}")
        sent = _fake_anthropic.install(monkeypatch, body, status)
        cache = tmp_path / "cache"
        worst = R.estimate({"cached": False, "pdf": tmp_path / "p0.pdf"},
                           R.X.DEFAULT_MODEL, R.X.DEFAULT_MAX_TOKENS)["usd_worst"]
        assert R.main([*args, "--max-usd", str(1.2 * worst), "--cache-dir", str(cache)]) == 1
        return len(sent), json.loads((cache / "ledger.json").read_text()), worst

    def test_an_answer_that_is_cut_off_counts_against_the_cap(self, X, tmp_path, monkeypatch):
        from kicad_mcp.extraction import bench_cost
        sent, ledger, _ = self._three_parts(tmp_path, monkeypatch, streamed(
            '{"part_number": "P', "max_tokens", X.DEFAULT_MAX_TOKENS))
        assert sent == 1                # the SDK's retries included
        assert ledger["total_usd"] == ledger["calls"][0]["usd"] == pytest.approx(
            bench_cost.usd(X.DEFAULT_MODEL, 9500, X.DEFAULT_MAX_TOKENS), abs=1e-3)

    @pytest.mark.parametrize("body", [None, streamed('{"part_number": "P', "", 0, cut=True)])
    def test_a_call_of_unknown_cost_counts_at_its_worst(self, X, tmp_path, monkeypatch, body,
                                                       capsys):
        sent, ledger, worst = self._three_parts(tmp_path, monkeypatch, body)
        assert sent == 1
        (call,) = ledger["calls"]
        assert call["usd"] is None and call["usd_at_most"] == worst
        assert ledger["total_usd"] == 0 and ledger["unknown_usd_at_most"] == worst
        assert "cost unknown, at most $" in capsys.readouterr().out

    def test_a_refused_request_costs_nothing(self, X, tmp_path, monkeypatch):
        sent, ledger, _ = self._three_parts(
            tmp_path, monkeypatch, b'{"type": "error", "error": {"type": "overloaded_error"}}', 529)
        assert sent == 3 and ledger["total_usd"] == 0
        assert "unknown_usd_at_most" not in ledger

    def test_a_measured_cost_is_at_the_models_own_price(self, blank_pdf, tmp_path, capsys):
        from kicad_mcp.extraction import bench_cost
        from kicad_mcp.extraction import pin_limits_run as R
        used = {"input_tokens": 10_000, "output_tokens": 20_000}
        for model in bench_cost.PRICES_USD_PER_MTOK:
            want = bench_cost.usd(model, 10_000, 20_000)
            assert R.measured_usd(used, model) == pytest.approx(want, abs=1e-4), model
            # what the cache held costs no more than a fresh token, and is not free
            held = R.measured_usd({"cache_read_input_tokens": 1_000_000}, model)
            assert 0 < held <= bench_cost.usd(model, 1_000_000, 0)
        with pytest.raises(ValueError, match="no price on file"):
            R.measured_usd(used, "unpriced")
        with pytest.raises(SystemExit):
            R.main([str(blank_pdf), "--cache-dir", str(tmp_path), "--dry-run",
                    "--model", "unpriced"])
        assert "no price on file for unpriced" in capsys.readouterr().err

    def test_labels(self, X):
        from pathlib import Path

        from kicad_mcp.extraction.pin_limits_run import label_for
        assert label_for(Path("a/tps61235p_qfn/datasheet.pdf")) == "TPS61235P"
        assert label_for(Path("a/STM32F407VET6_LQFP100/datasheet.pdf")) == "STM32F407VET6"
        assert label_for(Path("a/LTM4644-4644-1.pdf")) == "LTM4644"


# ---------------------------------------------------------------------------
# the overlay hook and the seeded fault
# ---------------------------------------------------------------------------

@pytest.fixture
def PV():
    pytest.importorskip("networkx")
    from kicad_mcp.analysis import pin_voltage
    return pin_voltage


def _graph(PV, value="SENSORX100", vdd_net="+3V3", props=None):
    """U1 powered from ``vdd_net`` whose EN pin is strapped straight to +5V."""
    from kicad_mcp.analysis import NetGraph, annotate
    g = NetGraph.from_describe({
        "components": [{"ref": "U1", "value": value, "properties": props or {}}],
        "nets": [
            {"name": vdd_net, "code": "1", "nodes": [
                {"ref": "U1", "pin": "1", "pinfunction": "VDD_1", "pintype": "power_in"}]},
            {"name": "+5V", "code": "2", "nodes": [
                {"ref": "U1", "pin": "3", "pinfunction": "EN_3", "pintype": "input"}]},
            {"name": "GND", "code": "3", "nodes": [
                {"ref": "U1", "pin": "2", "pinfunction": "GND_2", "pintype": "power_in"}]},
        ]})
    annotate(g)
    return g


_LIMITS = {
    "VDD": {"abs_max": {"min": -0.3, "max": 4.0}, "recommended": {"min": 1.7, "max": 3.6}},
    "EN": {"abs_max": {"min": -0.3, "max": {"ref": "VDD", "offset": 0.3, "cap": 3.6}}}}


class TestPopulate:
    def test_without_limits_nothing_changes(self, PV):
        g = _graph(PV)
        assert PV.build_pin_voltage_overlay(g) == PV.build_pin_voltage_overlay(
            g, pin_limits=None, pin_limits_dir=None)

    def test_structural_entries_are_replaced(self, PV):
        g = _graph(PV)
        ov = PV.build_pin_voltage_overlay(g, pin_limits=[_table(**_LIMITS)])
        vdd, en = ov[("U1", "1")], ov[("U1", "3")]
        assert vdd["source"] == "datasheet"
        assert (vdd["v_max"], vdd["v_min"], vdd["v_rec_max"]) == (4.0, 1.7, 3.6)
        assert en["source"] == "datasheet"
        assert en["v_max"] == pytest.approx(3.6)  # min(3.3 + 0.3, 3.6)
        assert en["datasheet"]["mpn"] == "SENSORX100"

    def test_curated_and_override_entries_are_never_replaced(self, PV):
        g = _graph(PV, value="STM32F103C8")
        bad = PL.PinLimitTable(mpn="STM32F103C8", pins=[
            {"name": "VDD", "abs_max": {"min": None, "max": 1.0}},
            {"name": "EN", "abs_max": {"min": None, "max": 1.0}}])
        ov = PV.build_pin_voltage_overlay(
            g, overrides={("U1", "3"): {"v_max": 9.0}}, pin_limits=[bad])
        assert ov[("U1", "1")]["source"] == "curated_table"
        assert ov[("U1", "1")]["v_max"] == 3.6
        assert ov[("U1", "3")]["source"] == "override"
        assert ov[("U1", "3")]["v_max"] == 9.0

    def test_unresolvable_relative_limit_stays_structural(self, PV):
        g = _graph(PV, vdd_net="VDD_SENSOR")  # a rail with no voltage in its name
        entries = PV.build_pin_voltage_overlay(g)
        report = PV._datasheet_populate(g, entries, [_table(**_LIMITS)])
        assert entries[("U1", "3")]["source"] == "structural"
        assert {"ref": "U1", "pin": "3", "reason": (
            "abs-max upper bound is relative to a supply whose voltage is unknown")
        } in report["skipped"]
        assert ("U1", "1") in report["applied"]

    def test_cache_dir_and_mpn_property(self, PV, tmp_path):
        PL.save_limits(_table(**_LIMITS), tmp_path)
        g = _graph(PV, value="Sensor", props={"MPN": "SENSORX100-TR"})
        entries = PV.build_pin_voltage_overlay(g)
        report = PV._datasheet_populate(g, entries, pin_limits_dir=tmp_path)
        assert report["parts"]["U1"] == {"mpn": "SENSORX100", "match": "prefix"}
        assert entries[("U1", "3")]["source"] == "datasheet"

    def test_seeded_over_voltage_is_caught_only_with_the_datasheet(self, PV):
        """A 3.6 V abs-max EN pin tied to +5 V: the structural guess (rail
        +10 % = 5.5 V) passes it; the datasheet limit flags it as an error."""
        g = _graph(PV)
        structural = PV.check_pin_voltage_tolerance(g, PV.build_pin_voltage_overlay(g))
        assert not [r for r in structural["violations"] + structural["warnings"]
                    if (r["ref"], r["pin"]) == ("U1", "3")]
        ov = PV.build_pin_voltage_overlay(g, pin_limits=[_table(**_LIMITS)])
        flagged = PV.check_pin_voltage_tolerance(g, ov)
        hit = [r for r in flagged["violations"] if (r["ref"], r["pin"]) == ("U1", "3")]
        assert len(hit) == 1
        assert hit[0]["overlay_source"] == "datasheet"
        assert hit[0]["v_max_allowed"] == pytest.approx(3.6)
        assert hit[0]["driving_v"] == 5.0
