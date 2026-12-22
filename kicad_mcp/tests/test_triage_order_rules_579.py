"""#579 — the rules an order for a build follows, one test each: which break,
which vendor, which packaging, which minimum order, which currency."""
from __future__ import annotations

import pytest
from silkroute.parts.footprints.triage_purchase import break_price, currency_plan

from kicad_mcp.footprints.digikey import _parse_part_listings
from kicad_mcp.footprints.supply import _merge_candidates
from kicad_mcp.footprints.triage import triage_parts
from kicad_mcp.footprints.triage_model import PartRequirement

SPEC = {"part_class": "buck", "priorities": ["price"], "availability": {"min_stock": 1}}


def _offer(source, price, stock, moq=None, breaks=None, **extra):
    return {"source": source, "unit_price": price, "currency": "USD",
            "quantity_available": stock, "minimum_order_quantity": moq,
            "price_breaks": [{"qty": q, "unit_price": p} for q, p in breaks or []], **extra}


def _cand(*offers, mpn="P", **extra):
    return {**offers[0], "mpn": mpn, "product_status": "Active", "parameters": {},
            "vendor_offers": list(offers), **extra}


def _buy(cand, boards=1000, **spec):
    """The purchase plan of the only candidate, and its result."""
    res = triage_parts({**SPEC, "build": {"boards": boards}, **spec}, [cand])
    assert res["ok"], res
    [row] = res["meets"] + res["marginal"] + res["fails"]
    return row["purchase"], res


def _orders(cand, boards=1000, **spec):
    return [(o["source"], o["qty"]) for o in _buy(cand, boards, **spec)[0]["orders"]]


def test_break_price_takes_the_break_the_quantity_reaches():
    rows = [(100, 0.4), (10, 0.5), ("reel", 0.1), None, {"qty": 5, "unit_price": None},
            {"qty": 1000, "unit_price": 0.3}]
    assert [break_price(rows, q) for q in (1, 10, 99, 100, 5000)] == [0.5, 0.5, 0.5, 0.4, 0.3]
    assert break_price([], 5, 0.9) == 0.9


# -- which vendor ---------------------------------------------------------------

def test_a_split_buys_the_cheapest_first_and_stops_when_the_need_is_filled():
    cand = _cand(_offer("dear", 0.9, 900), _offer("mid", 0.5, 400), _offer("cheap", 0.4, 600))
    assert _orders(cand) == [("cheap", 600), ("mid", 400)]


def test_one_offer_that_just_covers_the_need_is_not_split():
    cand = _cand(_offer("whole", 0.5, 1000), _offer("part", 0.4, 500))
    assert _orders(cand) == [("whole", 1000)]
    assert _orders(cand, 1) == [("part", 1)]


def test_a_split_reaches_the_last_piece_and_the_last_minimum_order():
    assert _orders(_cand(_offer("a", 0.4, 999), _offer("b", 0.5, 500))) == [("a", 999), ("b", 1)]
    buy, _ = _buy(_cand(_offer("a", 0.4, 600), _offer("b", 0.5, 800, 500)))
    assert [(o["source"], o["qty"]) for o in buy["orders"]] == [("a", 600), ("b", 500)]
    assert (buy["buy_qty"], buy["leftover_qty"]) == (1100, 100)


def test_a_split_takes_each_vendors_cheapest_packaging():
    packs = [{"packaging": "bag", "minimum_order_quantity": 1,
              "price_breaks": [{"qty": 1, "unit_price": 0.8}]},
             {"packaging": "reel", "minimum_order_quantity": 500,
              "price_breaks": [{"qty": 500, "unit_price": 0.3}]}]
    buy, _ = _buy(_cand(_offer("a", 0.8, 600, packagings=packs), _offer("b", 0.5, 700)))
    assert [(o["source"], o.get("packaging"), o["qty"]) for o in buy["orders"]] == [
        ("a", "reel", 600), ("b", None, 400)]
    # the cheapest for the pieces still missing: 400 at 0.8, not a reel of 500 at 0.7
    packs[1]["price_breaks"][0]["unit_price"] = 0.7
    buy, _ = _buy(_cand(_offer("a", 0.8, 600, packagings=packs), _offer("b", 0.5, 600)))
    assert [(o["source"], o.get("packaging"), o["qty"]) for o in buy["orders"]] == [
        ("b", None, 600), ("a", "bag", 400)]


@pytest.mark.parametrize(("stock", "orders"), [
    (600, [("a", 600), ("b", 400)]), (5000, [("a", 1000)])])
def test_vendors_at_one_price_are_taken_by_name(stock, orders):
    offers = [_offer(s, 0.5, stock) for s in "ba"]
    assert _orders(_cand(*offers)) == _orders(_cand(*offers[::-1])) == orders


def test_a_part_nobody_can_ship_still_shows_what_it_would_cost():
    buy, res = _buy(_cand(_offer("a", 0.5, 10), _offer("b", 0.4, 20)))
    assert res["counts"]["fails"] == 1
    assert (buy["orders"][0]["source"], buy["unit_price_needed"]) == ("b", 0.4)


def test_an_offer_of_unknown_stock_is_shown_before_a_cheaper_one_that_is_short():
    buy, res = _buy(_cand(_offer("short", 0.1, 10), _offer("ask", 0.6, None)))
    assert res["counts"]["marginal"] == 1
    assert [o["source"] for o in buy["orders"]] == ["ask"]


def test_an_id_only_offer_is_not_a_place_to_buy():
    lcsc = {"source": "lcsc", "source_pn": "C1", "id_only": True}
    cand = _cand(_offer("digikey", 0.5, 600), lcsc)
    buy, res = _buy(cand)
    assert buy["stock_unknown_at"] == buy["price_unknown_at"] == []
    assert res["counts"]["fails"] == 1               # 600 of 1,000, and no maybe


def test_unknown_figures_are_named_and_not_counted_as_zero():
    buy, _ = _buy(_cand(*(_offer(s, None, None) for s in ("c", "a", "d", "b"))))
    assert buy["stock_unknown_at"] == buy["price_unknown_at"] == ["a", "b", "c", "d"]
    assert (buy["stock_total"], buy["stock_largest_source"]) == (None, None)


# -- which price ----------------------------------------------------------------

def test_a_merged_record_without_breaks_per_offer_uses_its_own_for_the_first():
    offers = [{"source": s, "unit_price": p, "currency": "USD", "quantity_available": 9000}
              for s, p in (("digikey", 1.0), ("mouser", 0.7))]
    cand = _cand(*offers, price_breaks=[{"qty": 1000, "unit_price": 0.2}],
                 minimum_order_quantity=1500)
    buy, _ = _buy(cand)
    assert (buy["orders"][0]["source"], buy["buy_qty"], buy["unit_price"]) == (
        "digikey", 1500, 0.2)


def test_the_listing_price_is_not_lent_to_a_packaging_without_one():
    packs = [{"packaging": "reel", "minimum_order_quantity": 1, "price_breaks": []},
             {"packaging": "cut", "minimum_order_quantity": 1,
              "price_breaks": [{"qty": 1, "unit_price": 0.5}]}]
    buy, _ = _buy(_cand(_offer("a", 0.1, 9000, packagings=packs)))
    assert (buy["orders"][0]["packaging"], buy["unit_price"]) == ("cut", 0.5)
    assert buy["price_unknown_at"] == ["a"]


def test_digikey_packagings_keep_their_number_name_and_whole_breaks():
    variations = [
        {"DigiKeyProductNumber": "P-1-ND", "PackageType": "Bulk", "MinimumOrderQuantity": 1,
         "StandardPricing": [{"BreakQuantity": 1, "UnitPrice": 0.5}, {"BreakQuantity": 10},
                             {"UnitPrice": 0.1}]},
        {"DigiKeyProductNumber": "P-2-ND", "PackageType": {"Name": "Tray"}},
        {"PackageType": "no number: not an offer beside those that have one"}]
    [part] = _parse_part_listings({"Products": [{
        "ManufacturerProductNumber": "P", "QuantityAvailable": 9,
        "ProductVariations": variations}]})
    assert part.to_dict()["packagings"] == [
        {"packaging": "Bulk", "source_pn": "P-1-ND", "minimum_order_quantity": 1,
         "price_breaks": [{"qty": 1, "unit_price": 0.5}], "unit_price": 0.5,
         "quantity_available": 9},
        {"packaging": "Tray", "source_pn": "P-2-ND", "minimum_order_quantity": None,
         "price_breaks": [], "unit_price": None, "quantity_available": 9}]


# -- which minimum order --------------------------------------------------------

def test_each_vendors_minimum_order_survives_the_merge():
    merged = _merge_candidates(
        [{**_offer("digikey", 0.5, 9000, 1), "mpn": "P", "product_status": "Active"},
         {**_offer("mouser", 0.4, 9000, 3000), "mpn": "P", "product_status": "Active"}],
        ("digikey", "mouser"))
    assert {o["source"]: o["minimum_order_quantity"] for o in merged[0]["vendor_offers"]} == {
        "digikey": 1, "mouser": 3000}
    assert _orders(merged[0]) == [("digikey", 1000)]          # not 3,000 at 0.4
    assert _orders(merged[0], 2900) == [("mouser", 3000)]


def test_the_minimum_order_reported_is_that_of_the_order():
    both = [_offer("each", 0.5, 9000, 1), _offer("reel", 0.1, 9000, 3000)]
    assert _buy(_cand(*both))[0]["moq"] == 3000
    # a split has the largest of its orders'; an offer that gives none has none
    split = _cand(_offer("a", 0.5, 600, 100), _offer("b", 0.5, 300, 200), _offer("c", 0.6, 300))
    assert _buy(split)[0]["moq"] == 200
    # nothing priced, nothing ordered: the smallest there is
    unpriced = [{**o, "unit_price": None} for o in both]
    assert _buy(_cand(*unpriced))[0]["moq"] == 1


def test_a_part_only_sold_over_the_moq_cap_fails_the_cap():
    _, res = _buy(_cand(_offer("reel", 0.1, 9000, 3000)), availability={"max_moq": 100})
    checks = {c["field"]: c for c in res["fails"][0]["evaluation"]["checks"]}
    assert (checks["moq"]["status"], checks["moq"]["actual"]) == ("fails", "3000")
    assert checks["stock"]["status"] == "meets"


@pytest.mark.parametrize("moq", [100, None])
def test_an_offer_at_the_moq_cap_or_without_one_is_bought_from(moq):
    cand = _cand(_offer("dear", 0.9, 9000, 1), _offer("a", 0.1, 9000, moq))
    assert _orders(cand, availability={"max_moq": 100}) == [("a", 1000)]


def test_the_price_check_keeps_its_reason_beside_the_order():
    def note(cap):
        _, res = _buy(_cand(_offer("a", 0.5, 9000)), availability={"max_unit_price": cap})
        [row] = res["meets"] + res["fails"]
        return next(c["note"] for c in row["evaluation"]["checks"] if c["field"] == "price")
    order = "per piece needed: 1000 needed, 1000 bought at 0.5 USD"
    assert note(1) == order
    assert note(0.4) == f"unit price 0.5 exceeds 0.4; {order}"


def test_known_stock_that_just_fills_the_need_is_enough_beside_an_unknown():
    _, res = _buy(_cand(_offer("a", 0.5, 1000), _offer("b", 0.5, None)))
    assert res["counts"]["meets"] == 1


def test_the_minimum_order_note_mentions_unknown_stock_only_where_there_is_some():
    _, res = _buy(_cand(_offer("a", 0.1, 2000, 3000)))
    [chk] = [c for c in res["fails"][0]["evaluation"]["checks"] if c["field"] == "stock"]
    assert "minimum orders" in chk["note"] and "unknown" not in chk["note"]


# -- which currency -------------------------------------------------------------

def _eur(offer):
    return {**offer, "currency": "EUR"}


def test_a_vendor_offer_in_another_currency_needs_a_rate_for_a_build():
    cand = _cand(_offer("us", 1.0, 600), _eur(_offer("eu", 1.0, 600)))
    res = triage_parts({**SPEC, "build": {"boards": 1000}}, [cand])
    assert res["ok"] is False and "(EUR, USD)" in res["error"]
    assert res["reason"] == "currencies_not_comparable"
    buy, _ = _buy(cand, currency={"base": "USD", "rates": {"EUR": 2}})
    assert [(o["source"], o["unit_price"]) for o in buy["orders"]] == [("us", 1.0), ("eu", 2.0)]
    assert (buy["currency"], buy["unit_price"]) == ("USD", 1.4)
    assert buy["cost_per_board"] == 1.4


@pytest.mark.parametrize("currency", [None, {"base": "USD", "rates": {}}])
def test_an_offer_without_a_price_needs_no_rate(currency):
    cand = _cand(_offer("us", 1.0, 9000), _eur(_offer("eu", None, 9000)))
    buy, _ = _buy(cand, **({"currency": currency} if currency else {}))
    assert [o["source"] for o in buy["orders"]] == ["us"]


@pytest.mark.parametrize("offer", [
    _offer("eu", 1.0, 9), _offer("eu", None, 9, breaks=[(1, 1.0)])])
def test_a_flat_price_or_a_break_makes_an_offer_priced(offer):
    req = PartRequirement.from_dict(SPEC)
    cands = [_offer("us", 1.0, 9), _eur(offer)]
    assert currency_plan(req, cands, True)[1] is False
    assert currency_plan(req, cands[1:], True) == ("EUR", True, None)


def test_an_offer_without_a_currency_is_in_usd():
    assert _orders(_cand(_offer("us", 1.0, 600), {**_offer("none", 1.1, 600), "currency": None})
                   ) == [("us", 600), ("none", 400)]


def test_missing_rates_are_listed_in_order():
    cands = [{**_offer("x", 1.0, 9), "currency": c} for c in ("SEK", "JPY", "EUR", "GBP", "CHF")]
    req = PartRequirement.from_dict({**SPEC, "currency": {"base": "USD"}})
    assert "for CHF, EUR, GBP, JPY, SEK:" in currency_plan(req, cands, True)[2]


def test_a_listing_without_a_price_passes_a_spec_with_rates():
    spec = {**SPEC, "currency": {"base": "USD", "rates": {"EUR": 2}}}
    cands = [{**_eur(_offer("eu", p, 9)), "mpn": m, "product_status": "Active", "parameters": {}}
             for m, p in (("NOPRICE", None), ("PRICED", 1.0))]
    res = triage_parts(spec, cands)
    assert [r["candidate"]["mpn"] for r in res["ranked"]] == ["PRICED", "NOPRICE"]
    assert res["counts"]["meets"] == 2       # the rest of a converted listing is kept


def _mixed():
    return [{**o, "mpn": m, "product_status": "Active", "parameters": {}} for m, o in (
        ("FEW", _offer("us", 0.1, 5)), ("MANY", _eur(_offer("eu", 9.0, 500))))]


@pytest.mark.parametrize("extra", [{}, {"availability": {"min_stock": 1}}])
def test_leaving_price_out_keeps_the_other_priorities(extra):
    res = triage_parts({"part_class": "buck", "priorities": ["stock"], **extra}, _mixed())
    assert res["priorities"] == ["stock", "lifecycle"]
    assert res["best"]["mpn"] == "MANY"
    assert res["rationale"].startswith("MANY: meets; more stock than FEW")
    assert "price_basis" not in res


def test_a_weight_on_price_asks_for_it():
    def rank(**weights):
        return triage_parts({"part_class": "buck"}, _mixed(), ranking="weighted", weights=weights)
    assert rank(price=1, stock=1)["reason"] == "currencies_not_comparable"
    assert rank(stock=1)["ok"]


def test_no_candidates_have_no_price_basis():
    res = triage_parts(SPEC, [])
    assert res["ok"] and "price_basis" not in res


def test_one_survivor_is_not_compared_with_anything():
    [few, _] = _mixed()
    assert triage_parts(SPEC, [few])["rationale"] == "FEW: meets"


# -- one piece from an offer in a currency without a rate -------------------------

@pytest.mark.parametrize(("code", "price"), [("GBP", 1.9), ("JPY", 150)])
def test_the_offer_one_piece_is_bought_from_needs_a_rate(code, price):
    """The stocked offer was judged and ranked at its raw figure: 1.9 GBP beat
    2 USD, and 150 JPY exceeded a 5 USD cap."""
    a = _cand(_offer("digikey", 1.0, 5), {**_offer("mouser", price, 10000), "currency": code},
              mpn="A")
    b = _cand(_offer("digikey", 2.0, 100000), mpn="B")
    spec = {"part_class": "buck", "currency": {"base": "USD", "rates": {"EUR": 1.08}}}
    for ask in ({"priorities": ["price"], "availability": {"min_stock": 100}},
                {"availability": {"min_stock": 100, "max_unit_price": 5}}):
        res = triage_parts({**spec, **ask}, [a, b])
        assert res["reason"] == "currencies_not_comparable" and code in res["error"]
    # price not asked for: left out of the ranking, and said
    res = triage_parts({**spec, "availability": {"min_stock": 100}}, [a, b])
    assert "price" not in res["priorities"] and code in res["warnings"][0]
    assert not any(c["field"] == "price" for e in res["ranked"]
                   for c in e["evaluation"]["checks"])
    # with the USD offer in stock, the other one is not needed
    res = triage_parts({**spec, "priorities": ["price"], "availability": {"min_stock": 5}}, [a, b])
    assert res["ok"] and res["best"]["mpn"] == "A" and "price" in res["priorities"]
