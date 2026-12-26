"""A Mouser call that failed says nothing about a part (#921, #922, #923)."""
from __future__ import annotations

from unittest.mock import patch

import pytest
from silkrein.parts.authoring import mouser_sourcing
from silkrein.parts.footprints.mouser import MouserBackend
from silkrein.parts.footprints.mouser_rate import MouserRateLimitError
from silkrein.parts.footprints.supply import find_parts_all, resolve_supply
from silkrein.server.tools.parts import (
    find_parts_mouser,
    generate_part_from_mouser,
    lookup_parts_mouser,
    price_bom_mouser,
)

POST = "silkrein.parts.footprints.mouser._http_post_json"
BROKEN = [{}, [], None, {"SearchResults": None}, {"SearchResults": {}}, {"Errors": [{"Id": 0}]}]


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")


def _reply(*mpns: str) -> dict:
    return {"Errors": [], "SearchResults": {"NumberOfResult": len(mpns), "Parts": [
        {"ManufacturerPartNumber": m, "AvailabilityInStock": "100",
         "PriceBreaks": [{"Quantity": 1, "Price": "$1.00", "Currency": "USD"}]} for m in mpns]}}


def _bom(*mpns: str) -> list[dict]:
    return [{"mpn": m, "qty": 1} for m in mpns]


# --- #921: keyword search ---------------------------------------------------------------------

@pytest.mark.parametrize("reply", BROKEN)
def test_a_broken_reply_is_an_error(reply):
    with patch(POST, return_value=reply):
        out = find_parts_mouser("LM358P")
    assert out["ok"] is False
    assert "no list of parts" in out["error"]


@pytest.mark.parametrize("parts", [[], None])
def test_a_reply_that_there_are_none_is_an_empty_result(parts):
    with patch(POST, return_value={"SearchResults": {"NumberOfResult": 0, "Parts": parts}}):
        out = find_parts_mouser("NOSUCH12345")
    assert (out["ok"], out["count"], out["total"]) == (True, 0, 0)


@pytest.mark.parametrize("search", [find_parts_all, resolve_supply])
def test_the_searches_across_vendors_name_it_too(search):
    with patch(POST, return_value={}):
        out = search("LM358P", sources=["mouser"])
    assert "no list of parts" in out["sources"]["mouser"]["error"]


# --- #922: BOM --------------------------------------------------------------------------------

@pytest.mark.parametrize("call", [{"side_effect": OSError("down")}, {"return_value": {}}])
def test_a_part_whose_call_failed_is_not_called_missing(call):
    with patch(POST, **call):
        out = price_bom_mouser(_bom("LM358P"))
    assert (out["ok"], out["not_found"], out["not_checked"]) == (False, [], ["LM358P"])
    assert out["errors"]


def test_only_the_failed_batch_is_unchecked():
    asked = [f"MPN{i:03d}" for i in range(12)]
    with patch(POST, side_effect=[OSError("down"), _reply("MPN010")]):
        out = price_bom_mouser(_bom(*asked))
    assert out["not_checked"] == asked[:10]
    assert out["not_found"] == ["MPN011"]
    assert [row["mpn"] for row in out["lines"] if row["found"]] == ["MPN010"]


def test_the_batches_after_the_daily_limit_are_unchecked():
    asked = [f"MPN{i:03d}" for i in range(15)]
    slots = iter([None, MouserRateLimitError("daily limit")])

    def acquire(_self):
        if (stop := next(slots)) is not None:
            raise stop

    with patch(POST, return_value=_reply(*asked[:10])), \
            patch.object(MouserBackend, "_acquire", acquire):
        out = price_bom_mouser(_bom(*asked))
    assert (out["not_found"], out["not_checked"]) == ([], asked[10:])


def test_a_part_mouser_does_not_have_is_still_missing():
    with patch(POST, return_value=_reply("LM358P")):
        out = price_bom_mouser(_bom("LM358P", "NOSUCH12345"))
    assert (out["not_found"], out["not_checked"], out["errors"]) == (["NOSUCH12345"], [], [])


def test_without_a_key_nothing_was_checked(monkeypatch):
    monkeypatch.delenv("MOUSER_API_KEY")
    report = mouser_sourcing.price_bom_mouser(_bom("LM358P"))
    assert (report.not_found, report.not_checked) == ([], ["LM358P"])
    assert "MOUSER_API_KEY" in report.errors[0]


def test_a_number_mouser_cannot_have_is_missing():
    with patch(POST, return_value=_reply("LM358P")):
        assert price_bom_mouser(_bom("LM358P", "ab"))["not_found"] == ["ab"]
    assert price_bom_mouser(_bom("ab"))["not_found"] == ["ab"]


def test_a_failed_search_function_checked_nothing():
    def boom(_mpns, **_kw):
        raise RuntimeError("down")

    report = mouser_sourcing.price_bom_mouser(_bom("X", "x", "Y"), search_fn=boom)
    assert (report.not_found, report.not_checked) == ([], ["X", "x", "Y"])


# --- the datasheet bridge -----------------------------------------------------------------------

@pytest.mark.parametrize("call", [{"side_effect": OSError("down")}, {"return_value": {}}])
def test_a_failed_call_does_not_say_the_part_is_missing(call):
    with patch(POST, **call):
        out = generate_part_from_mouser("LM358P")
    assert out["ok"] is False
    assert out["error"]
    assert "no Mouser part found" not in out["reason"]


def test_the_daily_limit_is_named():
    with patch.object(MouserBackend, "_acquire", side_effect=MouserRateLimitError("daily limit")):
        out = generate_part_from_mouser("LM358P")
    assert (out["ok"], out["rate_limited"], out["error"]) == (False, True, "daily limit")


# --- #923: what the match ignores ---------------------------------------------------------------

def test_an_order_is_for_the_number_as_written():
    with patch(POST, return_value=_reply("MAX3232ESE+")):
        assert price_bom_mouser(_bom("MAX3232ESE"))["not_found"] == ["MAX3232ESE"]
        assert price_bom_mouser(_bom("max3232ese+"))["not_found"] == []


def test_an_order_is_for_the_makers_number_and_the_tool_says_so():
    reply = _reply("LM358P")
    reply["SearchResults"]["Parts"][0]["MouserPartNumber"] = "595-LM358P"
    with patch(POST, return_value=reply):
        found = lookup_parts_mouser(["595-LM358P"])
        assert (found["not_found"], found["listings"][0]["mpn"]) == ([], "LM358P")
        assert price_bom_mouser(_bom("595-LM358P"))["not_found"] == ["595-LM358P"]
        assert price_bom_mouser(_bom("LM358P"))["not_found"] == []
    assert "as written" in price_bom_mouser.__doc__
    assert "lookup_parts_mouser" in price_bom_mouser.__doc__


def test_the_lead_free_mark_is_ignored_and_the_tools_say_so():
    with patch(POST, return_value=_reply("MAX3232ESE+")):
        assert find_parts_mouser("MAX3232ESE")["exact_matches"] == 1
        assert lookup_parts_mouser(["MAX3232ESE"])["not_found"] == []
    for tool in (find_parts_mouser, lookup_parts_mouser):
        assert "MAX3232ESE+" in tool.__doc__
