"""#581 — a cached table is found by the part it is for, not by its file name.

``LT1763-5.0`` and ``LT1763-50`` once shared a file name. No network, no model.
"""
from __future__ import annotations

import pytest
from silkroute.core import pin_limits as PL
from silkroute.parts.extraction import electrical_characteristics as EC

DOT, NO_DOT = "LT1763-5.0", "LT1763-50"


def _limits(mpn, value):
    return PL.PinLimitTable(mpn=mpn, pins=[{"name": "IN", "abs_max": {"max": value}}])


def _characteristics(mpn, value):
    return EC.ECTable(mpn=mpn, parameters=[{
        "quantity": "dropout_voltage", "parameter": "Dropout", "min": None, "typ": value,
        "max": None, "unit": "V", "symbol": None, "conditions": None, "page": None}])


def _refuse(*_a, **_kw):
    return {"ok": False, "error": "model called"}


@pytest.fixture(params=["pin_limits", "electrical_characteristics"])
def kind(request):
    """``(suffix, write, read, a table, its text, its value)`` of one table format."""
    if request.param == "pin_limits":
        X = pytest.importorskip("silkroute.parts.extraction.pin_limit_extractor")
        return (PL.FILE_SUFFIX, PL.save_limits, X.datasheet_limits, _limits, PL.limits_json,
                lambda t: t.pins[0]["abs_max"]["max"])
    X = pytest.importorskip("silkroute.parts.extraction.electrical_characteristics_extractor")
    return (EC.FILE_SUFFIX, EC.save_ec, X.datasheet_characteristics, _characteristics,
            EC.ec_json, lambda t: t.parameters[0]["typ"])


def test_a_file_named_without_the_decimal_point_is_still_found(kind, tmp_path):
    suffix, _, read, table, text, value = kind
    (tmp_path / f"LT176350{suffix}").write_text(text(table(DOT, 0.5)))
    t, why = read("missing.pdf", mpn=DOT, cache_dir=tmp_path, extractor=_refuse)
    assert why is None and t.mpn == DOT and t.reviewed and value(t) == 0.5
    # and it is not the other part's
    assert read("missing.pdf", mpn=NO_DOT, cache_dir=tmp_path, extractor=_refuse) == (
        None, "model called")


def test_writing_the_other_part_keeps_the_older_table(kind, tmp_path):
    suffix, write, read, table, text, value = kind
    (tmp_path / f"LT176350{suffix}").write_text(text(table(DOT, 0.5)))
    assert write(table(NO_DOT, 0.7), tmp_path).name == f"LT176350{suffix}"
    for mpn, want in ((DOT, 0.5), (NO_DOT, 0.7)):
        t, _ = read("missing.pdf", mpn=mpn, cache_dir=tmp_path, extractor=_refuse)
        assert (t.mpn, value(t)) == (mpn, want)


def test_an_alias_is_the_part_and_a_broken_file_is_not_extracted_again(kind, tmp_path):
    suffix, _, read, table, text, _ = kind
    held = table("LT1763", 0.5)
    held.aliases = [NO_DOT]
    (tmp_path / f"LT176350{suffix}").write_text(text(held))
    assert read("missing.pdf", mpn=NO_DOT, cache_dir=tmp_path, extractor=_refuse)[0].mpn == "LT1763"
    (tmp_path / f"LT176350{suffix}").write_text("{not json")
    for mpn in (DOT, NO_DOT):
        t, why = read("missing.pdf", mpn=mpn, cache_dir=tmp_path, extractor=_refuse)
        assert t is None and "unusable" in why


def test_the_plan_of_a_run_counts_the_same_files_as_cached(tmp_path):
    R = pytest.importorskip("silkroute.parts.extraction.pin_limits_run")
    pdfs = []
    for i, mpn in enumerate((DOT, NO_DOT)):
        pdf = tmp_path / f"{i}.pdf"
        pdf.write_bytes(b"%PDF-1.4 " + bytes([i]))
        pdfs.append(f"{pdf}:{mpn}")
    (tmp_path / f"LT176350{PL.FILE_SUFFIX}").write_text(PL.limits_json(_limits(DOT, 20)))
    assert {j["mpn"]: j["cached"] for j in R.plan(pdfs, [], tmp_path)} == {
        DOT: True, NO_DOT: False}


def test_a_table_answers_to_its_own_mpn_before_anothers_alias():
    other, own = _limits("B2", 1.0), _limits("A1", 2.0)
    other.aliases = ["A1"]
    for tables in ((other, own), (own, other)):
        assert PL.match_table(["A1"], {t.mpn: t for t in tables})[0] is own
