"""#579 — price is judged at the build quantity, stock across vendors, and
currencies are never compared without a rate."""
from __future__ import annotations

import random

import pytest

from kicad_mcp.footprints.digikey import _parse_part_listings
from kicad_mcp.footprints.supply import _candidate_from_listing, _merge_candidates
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


def _merged(*offers):
    """One merged candidate from ``(source, breaks, stock, moq)`` rows; no
    breaks is an offer without a price."""
    return _merge_candidates([
        {**_part("S", breaks or [(1, None)], stock=stock, moq=moq), "source": source,
         **({} if breaks else {"price_breaks": []})}
        for source, breaks, stock, moq in offers], ("digikey", "mouser"))


def _stock(cands, spec=SPEC, boards=1000):
    """``(status, note, purchase)`` of the one candidate's stock check."""
    res = triage_parts(_build(boards, spec), cands)
    [row] = res["meets"] + res["marginal"] + res["fails"]
    chk = _checks(row)["stock"]
    return chk["status"], chk["note"], row["purchase"]


def test_an_unpriced_vendor_with_the_stock_covers_the_need():
    status, note, buy = _stock(_merged(("digikey", [(1, 0.5)], 600, 1), ("mouser", [], 5000, 1)))
    assert status == "meets" and "no price at mouser" in note
    # nobody quotes a price for an order that can be filled
    assert (buy["covered"], buy["orders"], buy["unit_price_needed"]) == (True, [], None)
    capped = {**SPEC, "availability": {"min_stock": 1, "max_unit_price": 1}}
    res = triage_parts(_build(1000, capped), _merged(
        ("digikey", [(1, 0.5)], 600, 1), ("mouser", [], 5000, 1)))
    assert _checks(res["marginal"][0])["price"]["note"] == "unit price unknown"


def test_minimum_orders_are_judged_with_no_price_at_all():
    status, note, buy = _stock(_merged(("digikey", [], 2000, 3000)))
    assert status == "fails" and "minimum orders" in note and not buy["covered"]


def test_unknown_stock_is_marginal_when_the_known_stock_cannot_ship():
    status, note, buy = _stock(_merged(("digikey", [(3000, 0.5)], 2000, 3000),
                                       ("mouser", [(1, 0.6)], None, 1)))
    assert status == "marginal" and "stock unknown at mouser" in note
    assert [o["source"] for o in buy["orders"]] == ["mouser"]


def test_unknown_stock_is_marginal_against_a_floor_above_the_need():
    spec = {**SPEC, "availability": {"min_stock": 5000}}
    offers = [("digikey", [(1, 0.5)], 1500, 1), ("mouser", [(1, 0.6)], None, 1)]
    assert _stock(_merged(*offers), spec)[:2] == ("marginal", "stock unknown")
    assert _stock(_merged(offers[0]), spec)[0] == "fails"


def test_one_vendor_listed_twice_fills_from_the_row_with_the_stock():
    status, _, buy = _stock(_merged(("mouser", [(1, 0.4)], 100, 1), ("mouser", [(1, 0.5)], 700, 1),
                                    ("digikey", [(1, 0.6)], 400, 1)))
    assert status == "meets"
    assert [(o["source"], o["qty"]) for o in buy["orders"]] == [("mouser", 700), ("digikey", 300)]


def test_coverage_matches_an_exact_count_for_every_mix_of_offers():
    rng = random.Random(579)
    for _ in range(1500):
        offers = [(rng.choice("abc"), rng.choice([[], [(1, 0.1)], [(1, 0.4)]]),
                   rng.choice([None, 0, 100, 400, 600, 700, 1100, 2000]),
                   rng.choice([1, 100, 500, 700, 1500, 3000]))
                  for _ in range(rng.randint(1, 4))]
        ships = {}
        for src, _, stock, moq in offers:
            if stock is not None and stock >= moq:
                ships[src] = max(ships.get(src, 0), stock)
        want = ("meets" if sum(ships.values()) >= 1000 else
                "marginal" if any(o[2] is None for o in offers) else "fails")
        assert _stock(_merged(*offers))[0] == want, offers


def test_a_failed_floor_keeps_its_reason_beside_the_split():
    status, note, _ = _stock([_two_vendors(600, 700)], {
        **SPEC, "availability": {"min_stock": 5000}})
    assert status == "fails"
    assert note.startswith("only 1300 in stock; split order: 600 from digikey")


@pytest.mark.parametrize(("cand", "source"), [
    (_part("D", [(1, 1.0)], digikey_pn="D-ND"), "digikey"),
    (_part("M", [(1, 1.0)], mouser_pn="595-M"), "mouser"),
    (_part("P", [(1, 1.0)], source="catalog"), "catalog"),
    (_part("Q", [(1, 1.0)], sources=["lcsc"]), "lcsc"),
    (_part("X", [(1, 1.0)]), "unknown"),
])
def test_every_offer_names_who_sells_it(cand, source):
    assert _stock([cand])[2]["orders"][0]["source"] == source
    assert _stock([{**cand, "quantity_available": None}])[2]["stock_unknown_at"] == [source]


# -- DigiKey packagings ---------------------------------------------------------

REEL = {"DigiKeyProductNumber": "DK-2-ND", "PackageType": {"Name": "Tape & Reel (TR)"},
        "MinimumOrderQuantity": 3000,
        "StandardPricing": [{"BreakQuantity": 3000, "UnitPrice": 0.3}]}
CUT = {"DigiKeyProductNumber": "DK-1-ND", "PackageType": {"Name": "Cut Tape (CT)"},
       "MinimumOrderQuantity": 1, "StandardPricing": [
           {"BreakQuantity": 100, "UnitPrice": 0.5}, {"BreakQuantity": 1, "UnitPrice": 0.9}]}


def _digikey(*variations, stock=50_000):
    return _parse_part_listings({"Products": [{
        "ManufacturerProductNumber": "DK", "UnitPrice": 0.9, "QuantityAvailable": stock,
        "ProductStatus": {"Status": "Active"}, "ProductVariations": list(variations)}]})[0]


@pytest.mark.parametrize("variations", [(REEL, CUT), (CUT, REEL)])
@pytest.mark.parametrize("merged", [False, True])
@pytest.mark.parametrize(("boards", "packaging", "price"), [
    (100, "Cut Tape (CT)", 0.5), (2500, "Tape & Reel (TR)", 0.36),
    (6000, "Tape & Reel (TR)", 0.3)])
def test_a_build_buys_the_cheapest_packaging(variations, merged, boards, packaging, price):
    cand = _digikey(*variations).to_dict()
    if merged:
        [cand] = _merge_candidates([_candidate_from_listing("digikey", cand)], ("digikey",))
    row = triage_parts(_build(boards), [cand, _part("OTHER", [(1, 1.5)])])["ranked"][0]
    assert row["candidate"]["mpn"] == "DK"
    assert [(o["source"], o["packaging"]) for o in row["purchase"]["orders"]] == [
        ("digikey", packaging)]
    assert row["purchase"]["unit_price_needed"] == price


def test_packagings_share_one_stock_and_the_listing_quotes_the_smallest_minimum():
    listing = _digikey(REEL, CUT, stock=600)
    assert (listing.digikey_pn, listing.minimum_order_quantity, listing.price_breaks) == (
        "DK-1-ND", 1, [(1, 0.9), (100, 0.5)])
    assert [p["minimum_order_quantity"] for p in listing.to_dict()["packagings"]] == [1, 3000]
    status, note, buy = _stock([listing])
    assert (status, note, buy["stock_total"]) == ("fails", "only 600 in stock", 600)
    # one packaging is the listing itself, as before
    assert "packagings" not in _digikey(CUT).to_dict()


def test_a_moq_cap_picks_the_packaging_under_it():
    spec = {**SPEC, "availability": {"min_stock": 1, "max_moq": 10}}
    row = triage_parts(_build(6000, spec), [_digikey(REEL, CUT)])["meets"][0]
    assert _checks(row)["moq"]["actual"] == "1"
    assert row["purchase"]["unit_price"] == 0.5


def test_packagings_without_any_price_keep_the_listing_price():
    bare = [{k: v for k, v in x.items() if k != "StandardPricing"} for x in (REEL, CUT)]
    assert _stock([_digikey(*bare)])[2]["unit_price"] == 0.9


# -- what the one-off warning says a build confirms ------------------------------

REEL_ONLY = [_part("REEL", [(3000, 0.10)], moq=3000), _part("EACH", [(1, 0.20)], moq=1)]
LOW_STOCK = [_part("LOW", [(1, 0.10)], stock=20), _part("EACH", [(1, 0.20)])]


@pytest.mark.parametrize("cands", [
    REEL_ONLY, LOW_STOCK,
    [{**_part("REEL", [(3000, 0.1)], moq=3000), "unit_price": 0.9},
     _part("EACH", [(1, 0.8), (10, 0.7), (100, 0.5)], moq=1)],
    [A, _part("SHORT", [(1, 0.95), (1000, 0.1)], stock=20)],
    [_digikey(REEL, CUT).to_dict(), _part("OTHER", [(1, 0.85), (10, 0.6)])],
    [_two_vendors(600, 700), _part("OTHER", [(1, 0.95), (10, 0.9)])],
])
def test_the_one_off_warning_agrees_with_a_build_of_that_many(cands):
    res = triage_parts(SPEC, cands)
    at = res["price_basis"].get("best_at_quantity", {})
    for qty in (10, 100, 1000, 10000):
        best = (triage_parts(_build(qty), cands)["best"] or {}).get("mpn")
        if str(qty) in at:
            assert at[str(qty)] == [best]
        else:
            assert best in (None, res["best"]["mpn"])


def _tops(res):
    """The best part, or the whole Pareto front when it has no single best."""
    if res["best"] or not res["ranked"]:
        return [res["best"]["mpn"]] if res["best"] else []
    return [r["candidate"]["mpn"] for r in res["ranked"] if r["pareto_layer"] == 1]


@pytest.mark.parametrize("mode", MODES)
def test_the_one_off_warning_agrees_with_builds_of_random_lists(mode):
    """Minimum orders, stock and breaks move the winner at any quantity, also
    below the first price break and with no break at all."""
    rng = random.Random(603)
    changed = 0
    for _ in range(60):
        cands = []
        for mpn in "ABC":
            ladder = sorted(rng.sample([1, 10, 100, 1000, 3000], rng.randint(1, 3)))
            price = rng.choice([0.9, 0.7, 0.5, 0.3])
            cands.append(_part(mpn, [(q, round(price * 0.8 ** i, 4))
                                     for i, q in enumerate(ladder)],
                               stock=rng.choice([20, 500, 100_000]), moq=ladder[0]))
        res = triage_parts(SPEC, cands, ranking=mode)
        at = res["price_basis"].get("best_at_quantity", {})
        for qty in (10, 100, 1000, 10000):
            best = _tops(triage_parts(_build(qty), cands, ranking=mode))
            want = best if best and best != _tops(res) else None
            assert at.get(str(qty)) == want, cands
            changed += want is not None
    assert changed > 20


def test_the_one_off_warning_names_every_part_a_build_would_pick():
    res = triage_parts(SPEC, REEL_ONLY)
    assert res["price_basis"]["best_at_quantity"] == {
        "10": ["EACH"], "100": ["EACH"], "1000": ["EACH"]}
    assert res["warnings"] == [
        "ranked on the price of one piece; at 10 pieces the best part is EACH instead of REEL"]
    res = triage_parts(SPEC, LOW_STOCK)
    assert res["price_basis"]["best_at_quantity"] == {
        "100": ["EACH"], "1000": ["EACH"], "10000": ["EACH"]}
    res = triage_parts(SPEC, [*LOW_STOCK, _part("BULK", [(1, 0.5), (1000, 0.15)])])
    assert res["warnings"][0].endswith(
        "at 100 pieces the best part is EACH instead of LOW; at 1000 pieces it is BULK")


def test_the_one_off_warning_names_a_part_only_a_build_can_afford():
    spec = {**SPEC, "availability": {"min_stock": 1, "max_unit_price": 0.5}}
    res = triage_parts(spec, [A, B])
    assert res["best"] is None and res["ranked"] == []
    assert res["warnings"][0].endswith("at 1000 pieces the best part is B instead of none")


def test_an_offer_in_another_currency_says_quantity_was_not_checked():
    usd, eur = ({"source": src, "unit_price": 1.0, "currency": code,
                 "quantity_available": 99_999, "price_breaks": [{"qty": 1, "unit_price": 1.0}]}
                for src, code in (("digikey", "USD"), ("mouser", "EUR")))
    two = {**_part("A", [(1, 1.0)]), "vendor_offers": [usd, eur]}
    other = _part("B", [(1, 1.1), (1000, 0.2)])
    res = triage_parts(SPEC, [two, other])
    assert res["best"]["mpn"] == "A" and "best_at_quantity" not in res["price_basis"]
    [warning] = res["warnings"]
    assert "was not checked: prices are in several currencies (EUR, USD)" in warning
    rates = {"currency": {"base": "USD", "rates": {"EUR": 1.08}}}
    assert triage_parts({**SPEC, **rates}, [two, other])["price_basis"][
        "best_at_quantity"] == {"1000": ["B"], "10000": ["B"]}


def test_the_one_off_warning_minds_minimum_orders_and_stock():
    reel = {**_part("REEL", [(3000, 0.1)], moq=3000), "unit_price": 0.9}
    each = _part("EACH", [(1, 0.8), (10, 0.7), (100, 0.5)], moq=1)
    res = triage_parts(SPEC, [reel, each])
    assert res["price_basis"]["best_at_quantity"] == {"1000": ["REEL"], "10000": ["REEL"]}
    res = triage_parts(SPEC, [A, _part("SHORT", [(1, 0.95), (1000, 0.1)], stock=20)])
    assert "warnings" not in res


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


@pytest.mark.parametrize("rates", [{}, {"GBP": 1.3}])
def test_a_missing_rate_is_a_warning_when_price_was_not_asked_for(rates):
    spec = {"part_class": "buck", "currency": {"base": "USD", "rates": rates}}
    res = triage_parts(spec, [EUR, USD])
    assert res["ok"] and "price" not in res["priorities"]
    assert res["warnings"] == [
        "no exchange rate for EUR: add it to the spec's currency.rates (USD per 1 unit)"]


# -- validation -----------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    {"build": {"boards": 0}}, {"build": {"boards": 1.5}}, {"build": {"qty": 5}},
    {"build": {"boards": 5, "atrition_pct": 2}}, {"build": {"boards": 5, "attrition_pct": -1}},
    {"currency": {"rates": {"EUR": 1}}}, {"currency": {"base": "USD", "rates": {"EUR": 0}}},
    {"currency": {"base": "USD", "rates": {"USD": 2}}},
    {"currency": {"base": "USD", "rates": ["EUR"]}}, {"currency": {"base": "USD", "rates": "EUR"}},
])
def test_a_bad_build_or_currency_is_a_structured_error(bad):
    res = triage_parts({**SPEC, **bad}, [A])
    assert res["ok"] is False and res["error"].startswith("invalid spec")


def test_the_spec_round_trips_with_its_build():
    spec = triage_parts(_build(1000), [A])["spec"]
    assert spec["build"] == {"boards": 1000, "qty_per_board": 1.0, "attrition_pct": 0.0}
    assert spec["availability"]["min_stock"] == 1      # the caller's floor, not the raised one
    assert triage_parts(spec, [A, B])["best"]["mpn"] == "B"
