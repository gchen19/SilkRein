"""#588 — a BOM is priced as the order that would be placed: minimum order,
the listing whose stock covers the build, every packaging, one currency."""
from __future__ import annotations

import itertools

import pytest

from kicad_mcp.authoring.mouser_sourcing import price_bom_mouser
from kicad_mcp.footprints.digikey import _parse_part_listings
from kicad_mcp.footprints.mouser import MouserPartListing, _parse_price
from kicad_mcp.footprints.mouser import _parse_part_listings as parse_mouser
from kicad_mcp.footprints.supply import find_parts_all, resolve_supply
from kicad_mcp.footprints.triage import triage_parts
from kicad_mcp.quoting import QuoteSpec
from kicad_mcp.quoting.pcba import estimate_pcba_cost


def _mouser(mpn, breaks, stock, *, moq=None, currency="USD", pn=None):
    return MouserPartListing(
        mpn=mpn, mouser_pn=pn or f"x-{mpn}", manufacturer="ACME", description="",
        unit_price=breaks[0][1] if breaks else None, price_breaks=breaks,
        quantity_available=stock, minimum_order_quantity=moq, currency=currency)


def _price(listings, lines, build_qty, **kw):
    return price_bom_mouser(lines, search_fn=lambda _m, **_kw: (listings, {"calls": 1}),
                            build_qty=build_qty, **kw)


# -- 1. minimum order -----------------------------------------------------------

def test_a_reel_only_part_is_charged_its_minimum_order():
    rep = _price([_mouser("R", [(3000, 0.40)], 9000, moq=3000)],
                 [{"mpn": "R", "qty": 2}], 500)
    d = rep.to_dict()
    assert d["total_cost"] == 1200.0 and d["ok"] is True
    [ln] = d["lines"]
    assert (ln["total_qty"], ln["moq"], ln["buy_qty"], ln["stock"]) == (1000, 3000, 3000, 9000)
    assert (ln["leftover_qty"], ln["leftover_cost"], ln["extended_price"]) == (2000, 800.0, 1200.0)


def test_stock_below_the_minimum_order_is_a_shortage():
    rep = _price([_mouser("R", [(3000, 0.40)], 2000, moq=3000)], [{"mpn": "R"}], 1000)
    assert rep.out_of_stock == ["R"] and rep.lines[0].in_stock_sufficient is False


def test_an_mpn_on_two_lines_is_one_order():
    lines = [{"mpn": "R", "ref": "R1"}, {"mpn": "r", "ref": "R2", "qty": 2}]
    rep = _price([_mouser("R", [(1, 1.0), (3000, 0.40)], 9000, moq=3000)], lines, 500)
    assert rep.total_cost == 1200.0                  # one reel, not two
    assert [(ln.total_qty, ln.buy_qty, ln.leftover_qty) for ln in rep.lines] == [
        (500, 500, 0), (1000, 2500, 1500)]
    # and the stock has to cover both lines together
    rep = _price([_mouser("R", [(1, 1.0)], 1200)], lines, 500)
    assert rep.out_of_stock == ["R", "r"]


# -- 2. which listing -----------------------------------------------------------

def test_the_listing_is_chosen_at_the_build_quantity_with_stock():
    few = _mouser("M", [(1, 0.90)], 10, pn="few")
    many = _mouser("M", [(1, 1.10), (1000, 0.50)], 9000, pn="many")
    for listings in ([few, many], [many, few]):
        rep = _price(listings, [{"mpn": "M"}], 1000)
        assert (rep.lines[0].mouser_pn, rep.total_cost, rep.out_of_stock) == ("many", 500.0, [])
    assert _price([few, many], [{"mpn": "M"}], 5).lines[0].mouser_pn == "few"


def test_a_reel_is_not_bought_when_cut_tape_costs_less_in_all():
    reel = _mouser("M", [(3000, 0.10)], 9000, moq=3000, pn="reel")
    cut = _mouser("M", [(1, 0.50)], 9000, moq=1, pn="cut")
    assert _price([reel, cut], [{"mpn": "M"}], 100).lines[0].mouser_pn == "cut"
    assert _price([reel, cut], [{"mpn": "M"}], 1000).lines[0].mouser_pn == "reel"


def test_when_none_covers_the_build_one_with_stock_is_reported():
    rep = _price([_mouser("M", [(1, 0.10)], 0, pn="empty"),
                  _mouser("M", [(1, 0.20)], 700, pn="some")], [{"mpn": "M"}], 1000)
    assert (rep.lines[0].stock, rep.out_of_stock) == (700, ["M"])


def test_a_minimum_order_of_zero_is_not_given():
    rep = _price([_mouser("R", [(3000, 0.10)], 9000, moq=0)], [{"mpn": "R"}], 100)
    assert (rep.lines[0].moq, rep.lines[0].buy_qty, rep.total_cost) == (3000, 3000, 300.0)


def test_a_known_shortage_is_reported_before_an_unknown_stock():
    unknown = _mouser("M", [(1, 0.10)], None, pn="unknown")
    rep = _price([unknown, _mouser("M", [(1, 0.20)], 90, pn="short")], [{"mpn": "M"}], 100)
    assert (rep.lines[0].mouser_pn, rep.out_of_stock, rep.ok) == ("short", ["M"], False)
    # an unknown stock still beats an empty one
    rep = _price([_mouser("M", [(1, 0.05)], 0, pn="empty"), unknown], [{"mpn": "M"}], 100)
    assert rep.lines[0].mouser_pn == "unknown"


def test_a_line_without_a_price_is_named_and_not_ok():
    rep = _price([_mouser("Q", [], 5000), _mouser("A", [(1, 1.0)], 5000)],
                 [{"mpn": "Q"}, {"mpn": "A"}], 10)
    assert (rep.unpriced, rep.total_cost, rep.ok) == (["Q"], 10.0, False)


# -- 3. currencies --------------------------------------------------------------

USD = _mouser("U", [(1, 0.50)], 9000)
JPY = _mouser("J", [(1, 50.0)], 9000, currency="JPY")
BOTH = [{"mpn": "U"}, {"mpn": "J"}]


def test_two_currencies_are_not_added_without_a_rate():
    d = _price([USD, JPY], BOTH, 1000).to_dict()
    assert (d["total_cost"], d["currency"], d["ok"]) == (None, None, False)
    assert d["totals_by_currency"] == {"USD": 500.0, "JPY": 50000.0}
    assert '"JPY": <USD per JPY>' in d["errors"][0]


def test_a_rate_gives_one_total():
    rep = _price([USD, JPY], BOTH, 1000, currency={"base": "USD", "rates": {"JPY": 0.01}})
    assert (rep.total_cost, rep.currency, rep.ok) == (1000.0, "USD", True)
    assert [ln.currency for ln in rep.lines] == ["USD", "USD"]
    # a rate that is missing leaves that line out, by name
    rep = _price([USD, JPY], BOTH, 1000, currency={"base": "USD", "rates": {"EUR": 1.1}})
    assert (rep.total_cost, rep.unpriced, rep.ok) == (500.0, ["J"], False)
    assert "no exchange rate for JPY" in rep.errors[0]


def test_listings_of_one_mpn_in_two_currencies_are_not_compared():
    pair = [_mouser("J", [(1, 0.5)], 9000, pn="usd"), JPY]
    rep = _price(pair, [{"mpn": "J"}], 10)
    assert rep.unpriced == ["J"] and "J: listings are priced in JPY, USD" in rep.errors[0]
    rep = _price(pair, [{"mpn": "J"}], 10, currency={"base": "USD", "rates": {"JPY": 0.001}})
    assert rep.total_cost == 0.5


def test_only_the_listing_without_a_rate_is_left_out():
    pair = [_mouser("J", [(1, 0.5)], 9000, pn="usd"), JPY]
    rep = _price(pair, [{"mpn": "J"}], 10, currency={"base": "USD", "rates": {"EUR": 1.1}})
    assert (rep.total_cost, rep.unpriced, rep.lines[0].mouser_pn) == (5.0, [], "usd")
    assert "no exchange rate for JPY" in rep.errors[0]      # still said


# -- 4. prices by locale --------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("1.234,56 €", 1234.56), ("$1,234", 1234.0), ("$1,234.56", 1234.56),
    ("0,012 €", 0.012), ("$0.012", 0.012),
    ("1 234,56 zł", 1234.56), ("1\u202f234,56 €", 1234.56), ("CHF 1'234.50", 1234.5),
    ("$1,234,567", 1234567.0), ("1.234.567 Ft", 1234567.0), ("¥1,234", 1234.0),
    ("$.05", 0.05), (",05 €", 0.05), ("$.125", 0.125), ("Rs.50", 50.0),
    ("Rs. 1,234.50", 1234.5), ("€1,234.56", 1234.56), ("1.234", 1.234),
])
def test_a_price_is_read_in_its_own_locale(raw, expected):
    assert _parse_price(raw) == expected


def _parsed(prices, currency, **part):
    raw = {"SearchResults": {"Parts": [{
        "ManufacturerPartNumber": "X", "PriceBreaks": [
            {"Quantity": q, "Price": p, "Currency": currency} for q, p in prices], **part}]}}
    return parse_mouser(raw)[0]


def test_the_other_prices_of_a_listing_settle_an_ambiguous_one():
    # euro prices written the English way, against the currency's default
    assert _parsed([(1, "€1,234"), (10, "€980.50")], "EUR").price_breaks == [
        (1, 1234.0), (10, 980.5)]
    # with nothing else to go by, the currency decides
    assert _parsed([(1, "1,234")], "USD").price_breaks == [(1, 1234.0)]
    assert _parsed([(1, "1,234 €")], "EUR").price_breaks == [(1, 1.234)]
    assert _parsed([(1, "1.234 €")], "EUR").price_breaks == [(1, 1234.0)]


@pytest.mark.parametrize("text,count", [("2,500", 2500), ("2.500", 2500), ("1", 1),
                                        ("N/A", None), ("", None), (3000, 3000)])
def test_minimum_order_and_stock_are_read_in_any_locale(text, count):
    assert _parsed([(1, "$1.00")], "USD", Min=text).minimum_order_quantity == count
    if isinstance(text, str):
        got = _parsed([(1, "$1.00")], "USD", Availability=f"{text} In Stock")
        assert got.quantity_available == count


# -- 5. estimate_pcba_cost ------------------------------------------------------

SPEC = {"board_width_mm": 50.0, "board_height_mm": 40.0, "area_mm2": 2000.0, "layers": 2}


def _pcba(bom, qty=10, **kw):
    kw.setdefault("quantities", [qty])
    return estimate_pcba_cost(QuoteSpec(quantity=qty, **SPEC), bom=bom,
                              board_backend="analytical", **kw)


def _jlc(moq, stock, price=0.01, qty_from=1):
    part = {"library_type": "basic", "assembly_stock": stock, "assembly_moq": moq,
            "price_tiers": [{"qty_from": qty_from, "qty_to": 999, "unit_price": price},
                            {"qty_from": 1000, "qty_to": None, "unit_price": price / 2}]}
    return lambda _code: {"ok": True, "found": True, "part": part}


JLC_LINE = [{"lcsc": "C1", "mpn": "P1", "qty_per_board": 1}]


def test_a_jlc_line_is_charged_its_minimum_order_at_that_quantitys_price():
    comp = _pcba(JLC_LINE, jlc_lookup=_jlc(1000, 5000))["components"]
    [ln] = comp["lines"]
    assert (ln["needed"], ln["buy_qty"], ln["moq"], ln["stock"]) == (10, 1000, 1000, 5000)
    assert (ln["unit_price"], ln["cost_per_board"]) == (0.005, 0.5)
    assert (ln["leftover_qty"], ln["leftover_cost"]) == (990, 4.95)
    assert ln["stock_covers_order"] is True and comp["short_stock"] == []


def test_a_jlc_line_whose_stock_is_short_says_so():
    res = _pcba(JLC_LINE, 100, jlc_lookup=_jlc(1, 60))
    assert res["components"]["short_stock"] == ["C1"]
    assert any("stock does not cover" in w for w in res["warnings"])


def _offer(source, price, stock, *, moq=1, mpn="P1", **kw):
    return {"source": source, "mpn": mpn, "unit_price": price, "currency": "USD",
            "price_breaks": [{"qty": moq, "unit_price": price}], "moq": moq,
            "stock": stock, **kw}


def _resolver(*offers):
    return lambda _q: {"ok": True, "best": offers[0], "offers": list(offers)}


def test_a_short_jlc_line_is_bought_from_a_source_that_covers_it():
    line = _pcba(JLC_LINE, 100, jlc_lookup=_jlc(1, 60),
                 supply_resolver=_resolver(_offer("digikey", 0.03, 5000)))["components"]["lines"][0]
    assert (line["source"], line["stock"], line["cost_per_board"]) == ("digikey", 5000, 0.03)
    # nobody covers it: the first source stays, flagged
    comp = _pcba(JLC_LINE, 100, jlc_lookup=_jlc(1, 60),
                 supply_resolver=_resolver(_offer("digikey", 0.03, 50)))["components"]
    assert comp["lines"][0]["source"] == "jlc_catalog" and comp["short_stock"] == ["C1"]


def test_the_resolver_path_chooses_by_order_cost_and_stock():
    offers = (_offer("mouser", 0.10, 9000, moq=3000, display_only=True),
              _offer("digikey", 0.50, 9000), _offer("digikey", 0.01, 9000, mpn="OTHER"))
    bom = [{"mpn": "P1", "qty_per_board": 1}]
    res = _pcba(bom, 100, supply_resolver=_resolver(*offers), quantities=[100, 1000])
    [ln] = res["components"]["lines"]
    assert (ln["source"], ln["buy_qty"], ln["display_only"]) == ("digikey", 100, False)
    # the curve does buy the Mouser reel at 1,000, so the rollup is tainted
    assert res["components"]["curve"] == {100: 0.5, 1000: 0.3}
    assert res["display_only"] is True


def test_the_resolver_path_sees_every_digikey_packaging():
    packs = [{"packaging": "Cut Tape", "unit_price": 0.5, "minimum_order_quantity": 1,
              "price_breaks": [{"qty": 1, "unit_price": 0.5}], "quantity_available": 9000},
             {"packaging": "Reel", "unit_price": 0.1, "minimum_order_quantity": 3000,
              "price_breaks": [{"qty": 3000, "unit_price": 0.1}], "quantity_available": 9000}]
    run = [_pcba([{"mpn": "P1", "qty_per_board": 1}], n, supply_resolver=_resolver(
        _offer("digikey", 0.5, 9000, packagings=packs)))["components"]["lines"][0]
        for n in (100, 2000)]
    assert [(ln["buy_qty"], ln["cost_per_board"]) for ln in run] == [(100, 0.5), (3000, 0.15)]


OTHER = _offer("digikey", 0.01, 9999, mpn="OTHER")


@pytest.mark.parametrize("line", [
    JLC_LINE[0], {"lcsc": "C1", "value": "10uF"},
    {"mpn": "P1", "unit_price": 2.0, "stock": 10}, {"value": "10uF", "unit_price": 2.0,
                                                    "stock": 10}])
def test_a_short_line_is_not_priced_as_another_part(line):
    comp = _pcba([{**line, "qty_per_board": 1}], 100, jlc_lookup=_jlc(1, 60, price=2.0),
                 supply_resolver=_resolver(OTHER))["components"]
    assert comp["lines"][0]["source"] in ("jlc_catalog", "bom_line")
    assert (comp["unit_cost"], len(comp["short_stock"])) == (2.0, 1)


def test_a_foreign_price_is_not_replaced_by_another_part():
    bom = [{"mpn": "P1", "qty_per_board": 1, "unit_price": 2.0, "currency": "EUR"}]
    comp = _pcba(bom, supply_resolver=_resolver(OTHER))["components"]
    assert (comp["unit_cost"], comp["missing"]) == (0, ["P1"])


def test_a_short_stated_price_gives_way_to_the_jlc_catalog():
    bom = [{**JLC_LINE[0], "unit_price": 0.1, "stock": 5}]
    comp = _pcba(bom, 100, jlc_lookup=_jlc(1, 9000, price=0.2))["components"]
    assert (comp["lines"][0]["source"], comp["unit_cost"], comp["short_stock"]) == (
        "jlc_catalog", 0.2, [])
    comp = _pcba(bom, 100, jlc_lookup=_jlc(1, 60, price=0.2))["components"]
    assert (comp["lines"][0]["source"], comp["short_stock"]) == ("bom_line", ["C1"])


def test_mpns_that_differ_in_the_decimal_point_are_two_parts():
    offers = [_offer("digikey", 0.2, 5000, mpn="SMBJ5.0A"),
              _offer("digikey", 0.5, 5000, mpn="SMBJ50A")]
    bom = [{"mpn": "SMBJ5.0A", "qty_per_board": 1}, {"mpn": "SMBJ50A", "qty_per_board": 1}]
    for lines in (bom, bom[1:]):
        got = _pcba(lines, 100, supply_resolver=_resolver(*offers))["components"]["lines"]
        assert [(ln["priced_mpn"], ln["unit_price"], ln["other_part"]) for ln in got] == [
            ("SMBJ5.0A", 0.2, False), ("SMBJ50A", 0.5, False)][-len(lines):]


def test_an_lcsc_id_without_a_price_does_not_hide_the_priced_offer():
    class _Lcsc:
        def available(self):
            return True, "ok"

        def resolve_lcsc_id(self, _q):
            return "C7950", {"matched_name": "Z"}

    def resolver(query):
        return resolve_supply(query, sources=["digikey", "lcsc"], backend_factory=lambda n:
                              _FakeDigiKey() if n == "digikey" else _Lcsc())

    assert {o["mpn"] for o in resolver("Z-BASE")["offers"]} == {"Z", "Z-BASE"}
    comp = _pcba([{"mpn": "Z-BASE", "qty_per_board": 1}], 100,
                 supply_resolver=resolver)["components"]
    [ln] = comp["lines"]
    assert (comp["missing"], ln["priced_mpn"], ln["unit_price"], ln["other_part"]) == (
        [], "Z", 0.3, True)


def test_the_jlc_parts_own_mpn_finds_it_elsewhere():
    part = {**_jlc(1, 60)("C1")["part"], "mpn": "P1"}
    asked = []

    def resolver(query):
        asked.append(query)
        return _resolver(OTHER, _offer("digikey", 0.03, 5000))(query)

    [ln] = _pcba([{"lcsc": "C1", "value": "10uF", "qty_per_board": 1}], 100,
                 jlc_lookup=lambda _c: {"ok": True, "found": True, "part": part},
                 supply_resolver=resolver)["components"]["lines"]
    assert (asked, ln["priced_mpn"], ln["unit_price"]) == (["P1"], "P1", 0.03)


def test_an_unknown_stock_does_not_hide_a_known_shortage():
    comp = _pcba(JLC_LINE, 100, jlc_lookup=_jlc(1, 60),
                 supply_resolver=_resolver(_offer("digikey", 0.03, None)))["components"]
    assert (comp["lines"][0]["source"], comp["short_stock"]) == ("jlc_catalog", ["C1"])


def test_an_unpriced_line_priced_as_another_part_says_so():
    res = _pcba([{"mpn": "P1", "qty_per_board": 1}], supply_resolver=_resolver(OTHER))
    [ln] = res["components"]["lines"]
    assert (ln["mpn"], ln["priced_mpn"], ln["other_part"]) == ("P1", "OTHER", True)
    assert any("P1 (as OTHER)" in w for w in res["warnings"])
    # a line with only a value never named a part: the match is just reported
    res = _pcba([{"value": "10uF", "qty_per_board": 1}], supply_resolver=_resolver(OTHER))
    [ln] = res["components"]["lines"]
    assert (ln["priced_mpn"], ln["other_part"]) == ("OTHER", False)
    assert not any("OTHER" in w for w in res["warnings"])


@pytest.mark.parametrize("bom", [
    [{"lcsc": "C1"}] * 3, [{"lcsc": "C1", "mpn": "P1"}, {"mpn": "p1 "}, {"lcsc": "C1"}],
    [{"mpn": "P1"}, {"lcsc": "C1"}, {"lcsc": "C1", "mpn": "P1"}]])
def test_a_part_on_several_lines_is_one_order(bom):
    bom = [{**ln, "qty_per_board": 1} for ln in bom]
    comp = _pcba(bom, 100, jlc_lookup=_jlc(3000, 3500, qty_from=1, price=0.02))["components"]
    assert comp["unit_cost"] == 0.3                         # one 3000-piece order
    assert [(ln["needed"], ln["buy_qty"], ln["leftover_qty"]) for ln in comp["lines"]] == [
        (100, 100, 0), (100, 100, 0), (100, 2800, 2700)]
    assert comp["lines"][2]["leftover_cost"] == 27.0
    # and its stock has to cover all of them
    comp = _pcba(bom, 100, jlc_lookup=_jlc(1, 150))["components"]
    assert len(comp["short_stock"]) == 3


def test_a_repeated_mpn_shares_the_resolvers_stock():
    bom = [{"mpn": "P1", "qty_per_board": 1} for _ in range(3)]
    comp = _pcba(bom, 100, supply_resolver=_resolver(
        _offer("digikey", 0.01, 150)))["components"]
    assert comp["short_stock"] == ["P1"] * 3


def test_different_parts_and_prices_stay_separate_orders():
    def buys(*lines):
        return [ln["buy_qty"] for ln in _pcba(
            [{"qty_per_board": 1, **ln} for ln in lines], 100)["components"]["lines"]]

    priced = {"unit_price": 0.1, "moq": 1000}
    assert buys({"mpn": "A", **priced}, {"mpn": "B", **priced}) == [1000, 1000]
    assert buys({"mpn": "A", **priced}, {"mpn": "A", **priced, "unit_price": 0.2}) == [1000, 1000]
    assert buys({"value": "1k", "footprint": "0402", **priced},
                {"value": "1k", "footprint": "0603", **priced}) == [1000, 1000]
    assert buys({"value": "1k", **priced}, {"value": "1k", **priced}) == [100, 900]
    assert buys({**priced}, {**priced}) == [1000, 1000]     # nothing says they are one part
    # one price, however it is written
    assert buys({"mpn": "A", **priced, "unit_price": 1},
                {"mpn": "A", **priced, "unit_price": 1.0}) == [100, 900]
    # a line that leaves the price to another line of the same part joins it
    assert buys({"mpn": "A", **priced}, {"mpn": "A"}) == [100, 900]


def test_a_stated_one_off_price_holds_below_the_first_volume_break():
    line = {"mpn": "H", "qty_per_board": 1, "unit_price": 0.5,
            "price_breaks": [{"qty": 1000, "unit_price": 0.3}]}
    run = [_pcba([{**line, **kw}], n)["components"]["lines"][0]
           for n, kw in ((100, {}), (2000, {}), (100, {"moq": 200}))]
    assert [(ln["buy_qty"], ln["cost_per_board"]) for ln in run] == [
        (100, 0.5), (2000, 0.3), (200, 1.0)]


def test_a_foreign_price_counts_only_with_a_rate():
    bom = [{"mpn": "E1", "qty_per_board": 1, "unit_price": 2.0, "currency": "EUR"},
           {"mpn": "U1", "qty_per_board": 1, "unit_price": 1.0}]
    res = _pcba(bom)
    assert (res["components"]["unit_cost"], res["components"]["missing"]) == (1.0, ["E1"])
    assert any("priced in EUR were left out" in w for w in res["warnings"])
    res = _pcba(bom, currency={"base": "USD", "rates": {"EUR": 1.1}})
    assert res["components"]["unit_cost"] == pytest.approx(3.2)
    assert res["components"]["missing"] == []
    with pytest.raises(ValueError, match="must be USD"):
        _pcba(bom, currency={"base": "EUR"})


def test_a_hand_filled_line_is_charged_its_minimum_order():
    [ln] = _pcba([{"mpn": "H", "qty_per_board": 1, "unit_price": 0.2, "moq": 100,
                   "stock": 40}])["components"]["lines"]
    assert (ln["buy_qty"], ln["cost_per_board"], ln["stock_covers_order"]) == (100, 2.0, False)


# -- 6. DigiKey packagings ------------------------------------------------------

def _variation(pn, kind, breaks, moq, **kw):
    return {"DigiKeyProductNumber": pn, "PackageType": {"Id": 1, "Name": kind},
            "MinimumOrderQuantity": moq,
            "StandardPricing": [{"BreakQuantity": q, "UnitPrice": p} for q, p in breaks], **kw}


REEL = _variation("Z-2-ND", "Tape & Reel (TR)", [(3000, 0.10)], 3000,
                  QuantityAvailableforPackageType=6000)
CUT = _variation("Z-1-ND", "Cut Tape (CT)", [(1, 0.50), (100, 0.30)], 1)
DIGIREEL = _variation("Z-6-ND", "Digi-Reel", [(1, 0.50), (100, 0.30)], 1, DigiReelFee=7)


def _digikey(*variations):
    return _parse_part_listings({"Products": [{
        "ManufacturerProductNumber": "Z", "UnitPrice": 0.50, "QuantityAvailable": 7000,
        "ProductStatus": {"Status": "Active"}, "ProductVariations": list(variations)}]})[0]


@pytest.mark.parametrize("order", [(REEL, CUT, DIGIREEL), (DIGIREEL, CUT, REEL),
                                   (CUT, REEL, DIGIREEL)])
def test_the_listing_quotes_cut_tape_and_keeps_every_packaging(order):
    li = _digikey(*order)
    assert (li.digikey_pn, li.minimum_order_quantity) == ("Z-1-ND", 1)
    assert li.price_breaks == [(1, 0.50), (100, 0.30)]
    assert [(p["source_pn"], p["packaging"], p["minimum_order_quantity"],
             p["quantity_available"]) for p in li.to_dict()["packagings"]] == [
        ("Z-1-ND", "Cut Tape (CT)", 1, 7000), ("Z-6-ND", "Digi-Reel", 1, 7000),
        ("Z-2-ND", "Tape & Reel (TR)", 3000, 6000)]


@pytest.mark.parametrize("moq", [0, 1])
def test_a_packaging_without_a_price_does_not_hide_the_priced_reel(moq):
    li = _digikey(_variation("CT", "Cut Tape (CT)", [], moq), REEL)
    assert (li.digikey_pn, li.minimum_order_quantity, li.price_breaks) == (
        "Z-2-ND", 3000, [(3000, 0.10)])
    assert [p["source_pn"] for p in li.packagings] == ["Z-2-ND", "CT"]
    res = triage_parts({"part_class": "buck", "availability": {"max_moq": 10}}, [li.to_dict()])
    assert res["counts"]["fails"] == 1


class _FakeDigiKey:
    def available(self):
        return True, "ok"

    def search_parts(self, _q, *, limit=10, manufacturer=None, **_kw):
        return [_digikey(REEL, CUT, DIGIREEL)], {"total": 1}


def test_triage_buys_the_packaging_that_suits_the_build():
    found = find_parts_all("Z", sources=["digikey"],
                           backend_factory=lambda _n: _FakeDigiKey())["candidates"]
    assert len(found) == 1                           # still one part, one offer
    for cands in (found, [_digikey(REEL, CUT).to_dict()]):
        for boards, pn, buy in ((100, "Z-1-ND", 100), (2000, "Z-2-ND", 3000)):
            res = triage_parts({"part_class": "buck", "priorities": ["price"],
                                "build": {"boards": boards}}, cands)
            [order] = res["ranked"][0]["purchase"]["orders"]
            assert (order["source_pn"], order["qty"]) == (pn, buy)


def test_resolve_supply_reports_packagings_and_the_listings_own_minimum():
    offer = resolve_supply("Z", sources=["digikey"],
                           backend_factory=lambda _n: _FakeDigiKey())["best"]
    assert offer["moq"] == 1 and len(offer["packagings"]) == 3

    class _Mouser(_FakeDigiKey):
        def search_parts(self, _q, **_kw):
            return [_mouser("R", [(1, 0.40)], 9000, moq=3000)], {}

    offer = resolve_supply("R", sources=["mouser"],
                           backend_factory=lambda _n: _Mouser())["best"]
    assert offer["moq"] == 3000 and "packagings" not in offer


# -- 7. one rule for triage and the BOM tools -------------------------------------

@pytest.mark.parametrize("need", [1, 90, 100, 700, 2500, 3500])
def test_a_triage_build_and_a_bom_line_place_the_same_order(need):
    found = find_parts_all("Z", sources=["digikey"],
                           backend_factory=lambda _n: _FakeDigiKey())["candidates"]
    row = triage_parts({"part_class": "buck", "build": {"boards": need}}, found)["ranked"][0]
    [ln] = _pcba([{"mpn": "Z", "qty_per_board": 1}], need, supply_resolver=lambda q: resolve_supply(
        q, sources=["digikey"], backend_factory=lambda _n: _FakeDigiKey()))["components"]["lines"]
    buy = row["purchase"]
    assert (ln["buy_qty"], ln["unit_price"], ln["cost_per_board"]) == (
        buy["buy_qty"], buy["unit_price"], buy["cost_per_board"])


def test_packagings_with_their_own_stock_are_not_added_up():
    """The small remainder of a split comes from the cut tape, whose stock is the
    lower one, and the two packagings never count as two stocks."""
    def pack(kind, stock, moq, price):
        return {"packaging": kind, "source_pn": kind, "unit_price": price,
                "price_breaks": [{"qty": moq, "unit_price": price}],
                "quantity_available": stock, "minimum_order_quantity": moq}

    cand = {"mpn": "Z", "product_status": "Active", "vendor_offers": [
        {"source": "digikey", "quantity_available": 6000,
         "packagings": [pack("reel", 6000, 3000, 0.10), pack("cut", 5000, 1, 0.30)]},
        {"source": "mouser", "quantity_available": 5900, "unit_price": 0.05,
         "price_breaks": [{"qty": 1, "unit_price": 0.05}], "minimum_order_quantity": 1}]}

    def run(boards):
        res = triage_parts({"part_class": "buck", "build": {"boards": boards}}, [cand])
        return (res["meets"] + res["marginal"] + res["fails"])[0]["purchase"]

    assert [(o["source"], o.get("packaging"), o["qty"]) for o in run(6100)["orders"]] == [
        ("mouser", None, 5900), ("digikey", "cut", 200)]
    assert run(11900)["covered"] is True and run(11901)["covered"] is False


def test_the_bom_order_does_not_change_the_total():
    """Lines that name only the MPN joined whichever LCSC number came first."""
    prices = {"C2": 0.30, "C10": 0.10}
    lines = [{"mpn": "R"}, {"mpn": "r", "qty": 2}, {"mpn": "R", "lcsc": "C10"},
             {"mpn": "R", "lcsc": "C2"}]
    lookup = {c: {"ok": True, "part": {"mpn": "R", "assembly_stock": 100000, "price_tiers": [
        {"qty_from": 1, "unit_price": p}]}} for c, p in prices.items()}
    totals, by_lcsc = set(), set()
    for perm in itertools.permutations(lines):
        comp = _pcba(list(perm), jlc_lookup=lookup.__getitem__)["components"]
        totals.add(comp["unit_cost"])
        by_lcsc.add(tuple(sorted((ln["key"], ln["qty_per_board"], ln["unit_price"])
                                 for ln in comp["lines"])))
    assert totals == {4 * 0.30 + 0.10} and len(by_lcsc) == 1     # C2 is the lowest number


def test_an_lcsc_number_with_two_mpns_does_not_depend_on_the_order_either():
    lines = [{"mpn": "N", "lcsc": "C1"}, {"mpn": "M", "lcsc": "C1"}]
    offers = {"M": 0.5, "N": 0.6}
    seen = {_pcba(p, supply_resolver=lambda q: {"offers": [
        {"mpn": q, "source": "digikey", "unit_price": offers[q], "stock": 1000}]}
        )["components"]["unit_cost"] for p in (lines, lines[::-1])}
    assert seen == {1.0}
