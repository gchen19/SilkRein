"""#579 — price is judged at the build quantity, stock across vendors, and
currencies are never compared without a rate."""
from __future__ import annotations

import pytest

from kicad_mcp.footprints.supply import _merge_candidates
from kicad_mcp.footprints.triage import triage_parts
from kicad_mcp.footprints.triage_model import Build

MODES = ("lexicographic", "weighted", "pareto")
SPEC = {"part_class": "buck", "priorities": ["price"], "availability": {"min_stock": 1}}


def _part(mpn, breaks, *, stock=100_000, currency="USD", moq=None, **extra):
    return {"mpn": mpn, "quantity_available": stock, "product_status": "Active",
            "unit_price": breaks[0][1], "currency": currency,
            "minimum_order_quantity": moq,
            "price_breaks": [{"qty": q, "unit_price": p} for q, p in breaks],
            "parameters": {}, **extra}


A = _part("A", [(1, 0.90), (1000, 0.80)])
B = _part("B", [(1, 1.00), (1000, 0.35)])


def _build(boards, spec=SPEC, **kw):
    return {**spec, "build": {"boards": boards, **kw}}


def _checks(row):
    return {c["field"]: c for c in row["evaluation"]["checks"]}


# -- price ----------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_the_part_cheaper_at_the_build_quantity_ranks_first(mode):
    res = triage_parts(_build(1000), [A, B], ranking=mode)
    assert res["best"]["mpn"] == "B"
    row = res["ranked"][0]["purchase"]
    assert (row["one_off_unit_price"], row["unit_price"], row["cost_per_board"]) == (
        1.00, 0.35, 0.35)
    # the listing itself comes back as it was given
    assert res["ranked"][0]["candidate"] == B
    assert "price_basis" not in res


@pytest.mark.parametrize("mode", MODES)
def test_without_a_build_the_order_stands_and_the_result_says_so(mode):
    res = triage_parts(SPEC, [A, B], ranking=mode)
    assert res["best"]["mpn"] == "A"
    assert res["price_basis"]["basis"] == "one_off"
    assert res["price_basis"]["best_at_quantity"] == {"1000": ["B"], "10000": ["B"]}
    assert "at 1000 pieces the best part is B instead of A" in res["warnings"][0]


def test_no_warning_when_quantity_changes_nothing():
    res = triage_parts(SPEC, [A, _part("C", [(1, 2.0), (1000, 1.9)])])
    assert "warnings" not in res and "best_at_quantity" not in res["price_basis"]


def test_need_counts_pieces_per_board_and_attrition():
    assert Build(100, 3, 5).need == 315
    assert Build(100, 1, 0.5).need == 101            # rounded up, never short
    assert Build(10, 1, 10).need == 11               # not 12 from float noise
    res = triage_parts(_build(100, qty_per_board=2), [B])
    assert res["ranked"][0]["purchase"]["cost_per_board"] == 2.0


def test_a_minimum_order_the_build_cannot_use_counts_against_the_part():
    reel = _part("REEL", [(3000, 0.10)], moq=3000)
    each = _part("EACH", [(1, 0.50)], moq=1)
    res = triage_parts(_build(100), [reel, each])
    assert res["best"]["mpn"] == "EACH"              # $50 against a $300 reel
    got = res["ranked"][1]["purchase"]
    assert (got["buy_qty"], got["leftover_qty"], got["leftover_cost"]) == (3000, 2900, 290.0)
    assert got["unit_price_needed"] == 3.0
    # and at a volume that uses it, the reel wins
    assert triage_parts(_build(5000), [reel, each])["best"]["mpn"] == "REEL"


def test_the_price_cap_is_judged_at_the_build_quantity():
    spec = {**SPEC, "availability": {"min_stock": 1, "max_unit_price": 0.5}}
    assert triage_parts(spec, [B])["counts"]["fails"] == 1
    res = triage_parts(_build(1000, spec), [A, B])
    assert [r["candidate"]["mpn"] for r in res["meets"]] == ["B"]
    assert "1000 needed" in _checks(res["fails"][0])["price"]["note"]


# -- stock across vendors -------------------------------------------------------

def _two_vendors(s1, s2, **kw):
    offers = [{"source": n, **_part("S", br, stock=s, **kw)} for n, s, br in (
        ("digikey", s1, [(1, 1.0), (500, 0.5)]), ("mouser", s2, [(1, 1.1), (100, 0.6)]))]
    return {**offers[0], "vendor_offers": offers}


def test_stock_is_summed_across_vendors_and_reported_as_split():
    res = triage_parts(_build(1000), [_two_vendors(600, 700)])
    chk = _checks(res["meets"][0])["stock"]
    assert chk["actual"] == "1300"
    assert chk["note"] == ("split order: 600 from digikey + 400 from mouser; "
                           "the largest single source has 700")
    buy = res["ranked"][0]["purchase"]
    assert [o["qty"] for o in buy["orders"]] == [600, 400]
    assert buy["unit_price"] == pytest.approx((600 * 0.5 + 400 * 0.6) / 1000)


def test_one_vendor_that_covers_the_need_is_not_split():
    buy = triage_parts(_build(1000), [_two_vendors(600, 5000)])["ranked"][0]["purchase"]
    assert [(o["source"], o["qty"]) for o in buy["orders"]] == [("mouser", 1000)]


def test_an_offer_over_the_moq_cap_is_not_bought_from_nor_judged():
    cand = _two_vendors(600, 700)
    reel = {**_part("S", [(3000, 0.05)], stock=9000, moq=3000), "source": "reel"}
    cand = {**cand, **{k: reel[k] for k in ("price_breaks", "minimum_order_quantity")},
            "vendor_offers": [reel, *cand["vendor_offers"]]}
    spec = _build(1000, {**SPEC, "availability": {"max_moq": 100}})
    row = triage_parts(spec, [cand])["meets"][0]
    assert {o["source"] for o in row["purchase"]["orders"]} == {"digikey", "mouser"}
    assert _checks(row)["moq"]["actual"] == "1"


def test_too_little_stock_everywhere_fails():
    res = triage_parts(_build(1000), [_two_vendors(300, 400)])
    assert _checks(res["fails"][0])["stock"]["note"] == "only 700 in stock"


def test_two_packagings_at_one_vendor_are_one_stock():
    cand = _two_vendors(600, 700)
    for o in cand["vendor_offers"]:
        o["source"] = "digikey"
    assert triage_parts(_build(1000), [cand])["counts"]["fails"] == 1


def test_an_unknown_stock_is_marginal_not_a_pass():
    res = triage_parts(_build(1000), [_two_vendors(600, None)])
    assert _checks(res["marginal"][0])["stock"]["note"] == "stock unknown"


def test_stock_no_order_can_reach_fails():
    # 2,000 there, 1,000 needed, but it only ships 3,000 at a time
    res = triage_parts(_build(1000), [_part("M", [(3000, 0.1)], stock=2000, moq=3000)])
    assert "minimum orders" in _checks(res["fails"][0])["stock"]["note"]


def test_build_need_applies_without_an_availability_floor():
    spec = {"part_class": "buck", "build": {"boards": 1000}}
    assert triage_parts(spec, [_part("X", [(1, 1.0)], stock=10)])["counts"]["fails"] == 1


def test_merged_search_results_carry_each_vendors_breaks():
    merged = _merge_candidates(
        [{**_part("S", [(1, 1.0), (1000, 0.4)], stock=500), "source": "digikey"},
         {**_part("S", [(1, 1.2), (1000, 0.3)], stock=5000), "source": "mouser"}],
        ("digikey", "mouser"))
    buy = triage_parts(_build(1000), merged)["ranked"][0]["purchase"]
    assert (buy["orders"][0]["source"], buy["unit_price"]) == ("mouser", 0.3)


# -- currency -------------------------------------------------------------------

EUR = _part("E", [(1, 0.95)], currency="EUR")
USD = _part("U", [(1, 1.00)])


def test_mixed_currencies_are_refused_when_price_was_asked_for():
    for spec in (SPEC, _build(10, {"part_class": "buck"}),
                 {"part_class": "buck", "availability": {"max_unit_price": 2}}):
        res = triage_parts(spec, [EUR, USD])
        assert res["ok"] is False and "EUR, USD" in res["error"]


def test_mixed_currencies_drop_price_when_it_was_only_the_tie_break():
    res = triage_parts({"part_class": "buck"}, [EUR, USD])
    assert res["ok"] and "price" not in res["priorities"]
    assert "price was left out" in res["warnings"][0]


def test_a_rate_makes_them_comparable():
    spec = {**SPEC, "currency": {"base": "USD", "rates": {"EUR": 1.08}}}
    for s in (spec, _build(10, spec)):
        res = triage_parts(s, [EUR, USD])
        assert res["best"]["mpn"] == "U"             # 0.95 EUR is 1.026 USD
        assert res["ranked"][1]["candidate"]["unit_price"] == 0.95
    res = triage_parts(spec, [EUR, _part("J", [(1, 90)], currency="JPY")])
    assert res["ok"] is False and "no exchange rate for JPY" in res["error"]


# -- validation -----------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    {"build": {"boards": 0}}, {"build": {"boards": 1.5}}, {"build": {"qty": 5}},
    {"build": {"boards": 5, "atrition_pct": 2}}, {"build": {"boards": 5, "attrition_pct": -1}},
    {"currency": {"rates": {"EUR": 1}}}, {"currency": {"base": "USD", "rates": {"EUR": 0}}},
    {"currency": {"base": "USD", "rates": {"USD": 2}}},
])
def test_a_bad_build_or_currency_is_a_structured_error(bad):
    res = triage_parts({**SPEC, **bad}, [A])
    assert res["ok"] is False and res["error"].startswith("invalid spec")


def test_the_spec_round_trips_with_its_build():
    spec = triage_parts(_build(1000), [A])["spec"]
    assert spec["build"] == {"boards": 1000, "qty_per_board": 1.0, "attrition_pct": 0.0}
    assert spec["availability"]["min_stock"] == 1      # the caller's floor, not the raised one
    assert triage_parts(spec, [A, B])["best"]["mpn"] == "B"
