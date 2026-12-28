"""#990: a whole part series from JLCPCB's catalogue, and what a part number says."""
from __future__ import annotations

import json

import pytest
from silkrein.parts.footprints.jlc_series import JlcSeries, price_at
from silkrein.parts.footprints.rf_series import (
    decode_mpn,
    listed_figures,
    series_row,
    si_value,
)


def hit(mpn, *, stock=1000, price=0.05, package="0402", code="C1", **attributes):
    return {"componentCode": code, "componentModelEn": mpn, "stockCount": stock,
            "componentSpecificationEn": package, "componentBrandEn": "Murata",
            "componentLibraryType": "expand", "describe": attributes.pop("describe", ""),
            "componentPrices": [{"startNumber": 1, "endNumber": 99, "productPrice": price},
                                {"startNumber": 100, "endNumber": -1,
                                 "productPrice": price / 2}],
            "attributes": [{"attribute_name_en": k, "attribute_value_name": v}
                           for k, v in attributes.items()]}


class Pages:
    """The endpoint over a list of hits; ``dies_at`` is a page that never answers."""

    def __init__(self, hits, dies_at=None):
        self.hits, self.dies_at, self.bodies = hits, dies_at, []

    def __call__(self, body):
        self.bodies.append(dict(body))
        page, size = body["currentPage"], body["pageSize"]
        if page == self.dies_at:
            raise OSError("reset")
        return {"data": {"componentPageInfo": {
            "total": len(self.hits), "list": self.hits[(page - 1) * size:page * size]}}}


def series(tmp_path, transport, **kw):
    return JlcSeries(transport=transport, cache_dir=tmp_path, sleep=lambda _s: None, **kw)


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr("silkrein.parts.footprints.jlc_catalog._MIN_REQUEST_INTERVAL_S", 0.0)


@pytest.mark.parametrize(("mpn", "kind", "value", "tolerance"), [
    ("LQW15AN3N0B00D", "L", 3.0e-9, (0.0, 0.1e-9)),
    ("LQW15AN8N2H00D", "L", 8.2e-9, (3.0, 0.0)),
    ("LQW15AN12NJ00D", "L", 12e-9, (5.0, 0.0)),
    ("lqw15anr10j00d", "L", 100e-9, (5.0, 0.0)),
    ("LQG15HS1N0S02D", "L", 1.0e-9, (0.0, 0.3e-9)),
    ("GJM1555C1HR50BB01D", "C", 0.5e-12, (0.0, 0.1e-12)),
    ("GJM1555C1H1R0WB01D", "C", 1.0e-12, (0.0, 0.05e-12)),
    ("GJM1555C1H4R9CB01D", "C", 4.9e-12, (0.0, 0.25e-12)),
    ("GJM1555C1H120JB01D", "C", 12e-12, (5.0, 0.0)),
])
def test_a_part_number_gives_value_and_tolerance(mpn, kind, value, tolerance):
    got = decode_mpn(mpn)
    assert got["kind"] == kind and got["value_si"] == pytest.approx(value, rel=1e-9)
    assert tuple(got["tolerance"]) == pytest.approx(tolerance)


@pytest.mark.parametrize("mpn", ["LQW15AN", "LQW15ANXX0B00D", "LQW15AN3N0Q00D", "0402HP-3N3XJLW",
                                 "GJM1555C1H000JB01D", ""])
def test_a_number_that_is_not_understood_is_no_part(mpn):
    assert decode_mpn(mpn) is None


def test_the_figures_of_a_listing():
    got = listed_figures({"Inductance": "3nH", "Tolerance": "±0.1nH", "Q @ Frequency": "8@100MHz",
                          "Frequency - Self Resonant": "6GHz", "DC Resistance(DCR)": "125mΩ"})
    assert got == {"kind": "L", "value_si": 3e-9, "tolerance": (0.0, 1e-10), "q": 8.0,
                   "q_hz": 1e8, "srf_hz": 6e9, "dcr_ohm": 0.125}
    digikey = listed_figures({"Inductance": "3 nH", "Q @ Freq": "25 @ 250MHz",
                              "DC Resistance (DCR)": "70mOhm Max"})
    assert (digikey["q"], digikey["q_hz"], digikey["dcr_ohm"]) == (25.0, 2.5e8, 0.07)
    assert listed_figures({}, "1pF 50V C0G ±0.1pF 0402")["value_si"] == 1e-12
    # Both an inductance and a capacitance: a filter, not one element.
    assert listed_figures({}, "LC filter 3nH 1pF")["kind"] is None
    assert si_value("2.2 mH", "H") == 2.2e-3 and si_value("50V", "H") is None


def test_a_listing_that_contradicts_the_part_number_is_dropped():
    figures = listed_figures({"Inductance": "3nH"})
    assert series_row("LQW15AN3N0B00D", figures)["family"] == "wire-wound"
    assert series_row("LQW15AN3N9B00D", figures) is None
    assert series_row("GJM1555C1H3R0BB01D", figures) is None


def test_every_page_is_read_once_and_then_kept(tmp_path):
    pages = Pages([hit(f"LQW15AN{n // 10}N{n % 10}B00D", code=f"C{n}") for n in range(10, 100)]
                  + [hit("LQW15CN1N0B00D")] * 60)
    got = series(tmp_path, pages).search("lqw15an", package="0402")
    assert got["ok"] and got["complete"] and got["total"] == 150 and got["source"] == "live"
    assert len(got["rows"]) == 90                    # the search is fuzzy; the prefix is not
    assert [b["currentPage"] for b in pages.bodies] == [1, 2]
    first = pages.bodies[0]
    assert first["stockFlag"] and first["componentSpecificationList"] == ["0402"]
    again = series(tmp_path, pages).search("LQW15AN", package="0402")
    assert again["source"] == "cache" and again["rows"] == got["rows"]
    assert again["fetched_at"] == got["fetched_at"] and len(pages.bodies) == 2
    # Another question is not answered from it, nor is an old one.
    series(tmp_path, pages).search("LQW15AN", package="0402", stocked=False)
    assert "stockFlag" not in pages.bodies[2]
    assert series(tmp_path, pages, ttl_hours=0).search(
        "LQW15AN", package="0402")["source"] == "live"


def test_a_series_cut_off_is_used_named_and_not_kept(tmp_path):
    pages = Pages([hit(f"LQW15AN{n // 10}N{n % 10}B00D") for n in range(10, 100)] * 2, dies_at=2)
    got = series(tmp_path, pages).search("LQW15AN")
    assert got["ok"] and not got["complete"] and len(got["rows"]) == 100
    assert "unreachable" in got["error"] and not list(tmp_path.iterdir())


def test_rows_without_a_total_are_not_taken_for_the_whole_series(tmp_path):
    pages = Pages([hit(f"LQW15AN{n // 10}N{n % 10}B00D") for n in range(10, 100)] * 2)

    def untold(body):
        got = pages(body)
        del got["data"]["componentPageInfo"]["total"]
        return got
    got = series(tmp_path, untold).search("LQW15AN")
    assert got["ok"] and not got["complete"] and len(got["rows"]) == 100
    assert "how many rows" in got["error"] and not list(tmp_path.iterdir())


@pytest.mark.parametrize("empty", [{"list": None, "total": None}, {"list": [], "total": 0}])
def test_an_empty_page_does_not_end_a_series_that_has_more(tmp_path, empty):
    pages = Pages([hit(f"LQW15AN{n // 10}N{n % 10}B00D") for n in range(10, 100)] * 2)

    def stops(body):
        return pages(body) if body["currentPage"] == 1 else {
            "data": {"componentPageInfo": empty}}
    got = series(tmp_path, stops).search("LQW15AN")
    assert got["ok"] and not got["complete"] and (len(got["rows"]), got["total"]) == (100, 180)
    assert not list(tmp_path.iterdir())
    none = series(tmp_path, lambda _b: {"data": {"componentPageInfo": empty}}).search("LQW15AN")
    assert none["complete"] == none["ok"] == (empty["total"] == 0) and none["rows"] == []


@pytest.mark.parametrize("answer", [None, {}, {"data": None}, {"data": {"componentPageInfo": 3}},
                                    {"data": {"componentPageInfo": {"list": "x"}}}])
def test_an_answer_it_cannot_read_is_an_error_not_an_empty_series(tmp_path, answer):
    got = series(tmp_path, lambda _b: answer).search("LQW15AN")
    assert not got["ok"] and "does not read" in got["error"] and got["rows"] == []


def test_a_damaged_cache_file_is_read_live(tmp_path):
    pages = Pages([hit("LQW15AN3N0B00D")])
    series(tmp_path, pages).search("LQW15AN")
    (kept,) = tmp_path.iterdir()
    for text in ("{", json.dumps({"fetched_at": "x", "hits": []}), json.dumps([1])):
        kept.write_text(text)
        assert series(tmp_path, pages).search("LQW15AN")["source"] == "live"


def test_the_price_of_a_quantity(tmp_path):
    (row,) = series(tmp_path, Pages([hit("LQW15AN3N0B00D", price=0.08)])).search("LQW15AN")["rows"]
    assert [price_at(row, n) for n in (1, 99, 100, 5000)] == [0.08, 0.08, 0.04, 0.04]
    assert price_at({"price_tiers": []}, 5) is None
