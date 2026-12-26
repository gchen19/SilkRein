"""What a Mouser result does not have, and that it may not be kept (#887, #888, #889)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from silkrein.parts.footprints import mouser
from silkrein.parts.footprints.mouser import ATTRIBUTION, MouserBackend
from silkrein.parts.footprints.mouser_rate import MouserRateLimitError
from silkrein.parts.footprints.supply import resolve_supply
from silkrein.server.tools.parts import find_parts_mouser, lookup_parts_mouser

POST = "silkrein.parts.footprints.mouser._http_post_json"


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")


def _reply(*mpns: str) -> dict:
    return {"Errors": [], "SearchResults": {"NumberOfResult": len(mpns), "Parts": [
        {"ManufacturerPartNumber": m, "MouserPartNumber": f"595-{m}",
         "AvailabilityInStock": "10"} for m in mpns]}}


# --- #887: part numbers Mouser does not have ----------------------------------------------

def test_a_number_nobody_has_is_named():
    with patch(POST, return_value=_reply("TPS54331DDAR", "LM358P", "LM358P")):
        out = lookup_parts_mouser(["TPS54331DDAR", "LM358P", "NOSUCH12345"])
    assert out["ok"] is True
    assert out["not_found"] == ["NOSUCH12345"]
    assert out["not_checked"] == []


@pytest.mark.parametrize("asked", ["lm358p", "595-LM358P", "LM-358P"])
def test_a_number_is_found_however_it_is_written(asked):
    with patch(POST, return_value=_reply("LM358P")):
        assert lookup_parts_mouser([asked])["not_found"] == []


def test_a_relative_is_not_the_part():
    with patch(POST, return_value=_reply("LM358PWR")):
        assert lookup_parts_mouser(["LM358P"])["not_found"] == ["LM358P"]
        # asked loosely, the longer number is what was looked for
        assert lookup_parts_mouser(["LM358P"], exact=False)["not_found"] == []


def test_a_number_asked_twice_is_missing_once():
    with patch(POST, return_value=_reply()):
        assert lookup_parts_mouser(["NOSUCH1", "NOSUCH1", "ab"])["not_found"] == ["NOSUCH1"]


def test_a_failed_batch_says_nothing_about_its_numbers():
    asked = [f"MPN{i:03d}" for i in range(12)]
    replies = [{"Errors": [{"Message": "try later"}], "SearchResults": {}}, _reply("MPN010")]
    with patch(POST, side_effect=replies):
        out = lookup_parts_mouser(asked)
    assert out["not_checked"] == asked[:10]
    assert out["not_found"] == ["MPN011"]
    assert out["errors"]


def test_a_broken_connection_says_nothing_about_its_numbers():
    with patch(POST, side_effect=OSError("down")):
        out = lookup_parts_mouser(["LM358P"])
    assert (out["not_found"], out["not_checked"]) == ([], ["LM358P"])


@pytest.mark.parametrize("reply", [
    {}, [], None, {"SearchResults": None}, {"SearchResults": {}}, {"Errors": [{"Id": 0}]},
    {"Errors": [{"Id": 0}], "SearchResults": {"NumberOfResult": 0, "Parts": []}}])
def test_a_reply_without_a_list_of_parts_says_nothing_about_its_numbers(reply):
    with patch(POST, return_value=reply):
        out = lookup_parts_mouser(["LM358P"])
    assert (out["not_found"], out["not_checked"]) == ([], ["LM358P"])
    assert out["errors"]


@pytest.mark.parametrize("parts", [[], None])
def test_a_reply_that_there_are_none_is_an_answer(parts):
    reply = {"Errors": [], "SearchResults": {"NumberOfResult": 0, "Parts": parts}}
    with patch(POST, return_value=reply):
        out = lookup_parts_mouser(["NOSUCH12345"])
    assert (out["not_found"], out["not_checked"], out["errors"]) == (["NOSUCH12345"], [], [])


def test_the_batches_after_the_daily_limit_were_not_checked():
    asked = [f"MPN{i:03d}" for i in range(25)]
    slots = iter([None, MouserRateLimitError("daily limit")])

    def acquire(_self):
        if (stop := next(slots)) is not None:
            raise stop

    with patch(POST, return_value=_reply("MPN000")), \
            patch.object(mouser.MouserBackend, "_acquire", acquire):
        _, meta = MouserBackend(api_key="k").search_part_numbers(asked)
    assert meta["not_found"] == asked[1:10]
    assert meta["not_checked"] == asked[10:]


# --- #888: loose keyword hits --------------------------------------------------------------

def test_unrelated_hits_are_no_matches():
    with patch(POST, return_value=_reply("ABC-1", "XYZ-2")):
        out = find_parts_mouser("NOSUCH12345")
    assert (out["ok"], out["count"], out["exact_matches"]) == (True, 2, 0)
    assert "NOSUCH12345" in out["warnings"][0]


@pytest.mark.parametrize("asked", ["LM358P", "lm358p", "595-LM358P"])
def test_the_part_itself_is_counted(asked):
    with patch(POST, return_value=_reply("LM358PWR", "LM358P")):
        out = find_parts_mouser(asked)
    assert out["exact_matches"] == 1
    assert "warnings" not in out


@pytest.mark.parametrize("words", [
    "0.1uF 0603 X7R", "op amp", "10uF", "4.7k", "4k7", "100nF", "SOT-23-5", "SOIC-8", "0603",
    "DFN-10-1EP", "BGA-1156", "TO220AB", "relay"])
def test_words_and_values_are_no_part_number(words):
    with patch(POST, return_value=_reply("GRM188R71C104KA01D")):
        out = find_parts_mouser(words)
    assert out["exact_matches"] == 0
    assert "warnings" not in out


@pytest.mark.parametrize("asked", ["1N4148", "2N7002", "74HC595", "24LC256", "SMBJ5.0A",
                                   "TSOP4838"])
def test_numbers_that_start_like_a_value_are_part_numbers(asked):
    with patch(POST, return_value=_reply("ABC-1")):
        assert asked in find_parts_mouser(asked)["warnings"][0]


def test_an_empty_result_speaks_for_itself():
    with patch(POST, return_value=_reply()):
        out = find_parts_mouser("NOSUCH12345")
    assert (out["count"], out["exact_matches"]) == (0, 0)
    assert "warnings" not in out


def test_a_part_that_is_only_out_of_stock_is_not_called_missing():
    with patch(POST, return_value=_reply("ABC-1")):
        out = find_parts_mouser("LM358P", in_stock_only=True)
    assert "in stock" in out["warnings"][0]


# --- #889: the whole supply result ------------------------------------------------------------

def _backend(*listings: object) -> SimpleNamespace:
    return SimpleNamespace(available=lambda: (True, ""),
                           search_parts=lambda *_a, **_k: (list(listings), {}))


def _supply(**ask: object) -> dict:
    row = mouser._parse_part_listings(_reply("LM358P"))[0]
    backends = {"mouser": _backend(row), "digikey": _backend()}
    return resolve_supply("LM358P", sources=["digikey", "mouser"],
                          backend_factory=backends.__getitem__, **ask)


def test_a_result_with_mouser_offers_is_display_only():
    out = _supply()
    assert [o["source"] for o in out["offers"]] == ["mouser"]
    assert (out["display_only"], out["attribution"]) == (True, ATTRIBUTION)


def test_a_result_without_them_carries_no_mark():
    assert not {"display_only", "attribution"} & set(_supply(for_persistence=True))
