"""#472 — what Mouser's API returned is in no file: not in a requirement trace, not in a
supply cassette. Its terms (section 4) forbid storing it."""
from __future__ import annotations

import json

import pytest
from silkrein.analysis import traceability as tr
from silkrein.parts.footprints.mouser import MouserPartListing
from silkrein.parts.footprints.supply_cassette import ENV_VAR, supply_cassette

LISTING = MouserPartListing(mpn="LM358DR", mouser_pn="595-LM358DR", manufacturer="TI",
                            description="d", unit_price=0.41, quantity_available=88123)
SEARCH = {"ok": True, "display_only": True, "count": 1, "listings": [LISTING.to_dict()]}
#: A comparison: its own verdict beside a block that may only be shown.
COMPARED = {"ok": True, "selection_ok": True, "count": 1,
            "live_view": {"display_only": True, "rows": {"Stock": {"LM358DR": "88,123"}}}}


def _trace(tmp_path):
    path = tmp_path / "b.trace.json"
    trace = tr.new_trace("b")
    tr.upsert_requirements(trace, [{"id": "R1", "text": "in stock",
                                    "verification_method": "analysis"}])
    return trace, path


def _files(folder) -> str:
    return "\n".join(p.name + p.read_text() for p in folder.rglob("*") if p.is_file())


@pytest.mark.parametrize(("result", "field"), [
    (SEARCH, "ok"), (COMPARED, "selection_ok"), (COMPARED, "ok")])
def test_a_check_keeps_the_verdict_and_not_the_data(tmp_path, result, field):
    trace, path = _trace(tmp_path)
    check = tr.record_check(trace, path, tool="t", result=result, verdict_field=field,
                            requirement_ids=["R1"], pass_when={"op": "eq", "value": True})
    tr.save(trace, path)
    assert check["evidence"]["verdict"]["outcome"] == "pass"
    assert check["evidence"]["artifacts"] == []
    said = _files(tmp_path)
    assert "88123" not in said and "88,123" not in said and "595-LM358DR" not in said


@pytest.mark.parametrize(("result", "path_"), [
    (SEARCH, "listings.0.quantity_available"), (SEARCH, "count"),
    (COMPARED, "live_view.rows.Stock.LM358DR"), (COMPARED, "live_view.len()"),
    ({"ok": True, "candidates": [{"vendor_offers": [LISTING.to_dict()]}]},
     "candidates.0.vendor_offers.-1.unit_price")])
def test_a_figure_is_not_read_out_of_it(tmp_path, result, path_):
    trace, path = _trace(tmp_path)
    before = json.dumps(trace, sort_keys=True)
    with pytest.raises(tr.TraceError, match="not stored"):
        tr.record_check(trace, path, tool="t", result=result, verdict_field="ok",
                        key_fields=[path_])
    assert json.dumps(trace, sort_keys=True) == before and not list(tmp_path.iterdir())


def test_a_figure_beside_it_is_kept(tmp_path):
    trace, path = _trace(tmp_path)
    check = tr.record_check(trace, path, tool="t", result=COMPARED, verdict_field="ok",
                            key_fields=["count"])
    assert check["evidence"]["key_numbers"] == {"count": 1}
    other = {"ok": True, "listings": [{"source": "lcsc", "unit_price": 0.4}]}
    check = tr.record_check(trace, path, tool="t", result=other, verdict_field="ok",
                            key_fields=["listings.0.unit_price"])
    assert check["evidence"]["artifacts"], "another vendor's result is saved as before"


def test_a_cassette_does_not_record_mouser(monkeypatch, tmp_path):
    class Fake:
        @supply_cassette("mouser", listing_cls=MouserPartListing)
        def search_parts(self, keywords, *, limit=10):
            return [LISTING], {}

    monkeypatch.setenv(ENV_VAR, f"record:{tmp_path / 'c'}")
    with pytest.warns(UserWarning, match="mouser.search_parts was not recorded"):
        assert Fake().search_parts("LM358") == ([LISTING], {})
    assert not (tmp_path / "c").exists()
