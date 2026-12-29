"""#1084, #1083, #1097: matching parts asked for at DigiKey. Every listing here is invented."""
from __future__ import annotations

import copy
import json
import threading

import pytest
from silkrein.em.openems import match_digikey as mdk
from silkrein.em.openems import match_supply as ms
from silkrein.em.openems import match_tuner as mt
from silkrein.em.openems.match_compare import _add_offers, compare_antenna_match
from silkrein.parts.footprints.digikey import _parse_part_listings

from tests._digikey_payloads import product, response
from tests.test_match_tuner_tool import BLE, as_sweep, rlc

STACK = {"h_mm": 1.0, "eps_r": 4.4}
ANT = as_sweep(rlc(18.0, 9.0, 2.62e9))
RIG = mt.Rig(pad_pf=0.04, via_nh=0.2)
SMALL = "0402 (1005 Metric)"


def coil(mpn="SYNL", value="1.5 nH", *, size=SMALL, drop=(), **kw):
    table = {"Type": "Wirewound", "Inductance": value, "Tolerance": "±0.1nH",
             "DC Resistance (DCR)": "50mOhm Max", "Q @ Freq": "25 @ 250MHz",
             "Frequency - Self Resonant": "14GHz", "Package / Case": size}
    return product(mpn, {k: v for k, v in table.items() if k not in drop}, **kw)


def cap(mpn="SYNC", value="0.5 pF", *, features="High Q, Low Loss", **kw):
    return product(mpn, {"Capacitance": value, "Tolerance": "±0.05pF", "Features": features,
                         "Package / Case": SMALL}, **kw)


class Shop:
    """DigiKey's backend: answers each question with a part of the value in it."""

    def __init__(self, make=None, *, no_key=False, error=None, dies_at=None):
        self.make, self.no_key, self.error = make, no_key, error
        self.dies_at = dies_at
        self.asked: list = []
        self.lock = threading.Lock()

    def available(self):
        return (False, "DIGIKEY_CLIENT_ID is not set") if self.no_key else (True, "ok")

    def search_parts(self, keywords, *, limit, filter_request, offset=0):
        with self.lock:
            self.asked.append((keywords, offset))
        assert filter_request == {"SearchOptions": ["InStock"]} and limit <= 50
        if (self.error and self.error in keywords) or offset == self.dies_at:
            return [], {"error": "HTTP 429"}
        label = keywords.split()[0]
        made = (self.make or self.default)(label)
        page = copy.deepcopy(made[offset:offset + limit])
        return _parse_part_listings(response(page)), {"total": len(made)}

    @staticmethod
    def default(label):
        text = f"{label[:-2]} {label[-2:]}"
        return ([coil(f"SYNL-{label}", text, price=0.2)] if label.endswith("nH")
                else [cap(f"SYNC-{label}", text, price=0.1)])


def ask(shop, *labels, **kw):
    pools, why = mdk.buyable([mt.parse_part(x) for x in labels], [2.4835e9], RIG,
                             **{"boards": 100, "slots": 3, **kw}, backend_factory=lambda: shop)
    return pools, why


@pytest.fixture
def compare(monkeypatch):
    def run(shop, **kw):
        monkeypatch.setattr(mdk, "DigiKeyBackend", lambda: shop)
        monkeypatch.setattr(ms, "resolve_supply", lambda mpn, *, sources, limit: {
            "sources": {s: {"returned": 0} for s in sources}, "offers": []})
        return compare_antenna_match(ANT, BLE, **{
            "topology": "pi", "stack": STACK, "suppliers": ["digikey"], **kw})
    return run


# --- one listing -----------------------------------------------------------------

def test_a_listed_part_carries_its_own_figures():
    pools, _ = ask(Shop(), "1.5nH", "0.5pF")
    c, coil_ = pools.closest
    assert coil_.data.basis == "datasheet" and "Q 25 at 250 MHz" in coil_.data.note
    assert coil_.data.srf_hz == pytest.approx(14e9, rel=0.02)
    assert coil_.data.tolerance == (0.0, pytest.approx(1e-10))
    assert c.data.basis == "typical" and c.data.tolerance == (0.0, pytest.approx(5e-14))
    assert pools.about["values_asked"] == ["1.5nH", "0.5pF"]
    assert "DigiKey" in pools.about["attribution"]


@pytest.mark.parametrize(("listing", "why"), [
    (coil(size="01005 (0402 Metric)"), "another size"),
    (coil(size="0402 (1106 Metric)"), "another size"),
    (coil(value="15 nH"), "another value"),
    (cap(value="1.5 pF"), "another value"),
    (coil(stock=299), "not enough in stock"),
    (coil(moq=5000), "not enough in stock"),
    (coil(status="Obsolete"), "not enough in stock"),
    (coil(drop=("Q @ Freq",)), "no Q or self-resonance listed"),
    (coil(drop=("Frequency - Self Resonant",)), "no Q or self-resonance listed"),
    (coil(drop=("Tolerance",)), "no tolerance listed"),
])
def test_what_is_left_out_is_counted(listing, why):
    pools, _ = ask(Shop(lambda _label: [listing, coil("GOOD")]), "1.5nH")
    assert [p.data.mpn for p in pools.closest] == ["GOOD"]
    assert pools.about["left_out"] == {why: 1}


def test_a_capacitor_has_to_be_listed_as_high_q():
    rows = [cap("PLAIN", features="", price=0.01), cap("HIQ", price=0.5)]
    pools, _ = ask(Shop(lambda _label: rows), "0.5pF")
    assert [p.data.mpn for p in pools.cheapest] == ["HIQ"]
    assert pools.about["left_out"] == {"not listed as high Q": 1}


def test_a_known_family_goes_before_listed_figures_and_price_decides_the_cheap_one():
    rows = [coil("SYNL", price=0.01), coil("LQW15AN1N5C00D", price=0.3, drop=("Q @ Freq",))]
    pools, _ = ask(Shop(lambda _label: rows), "1.5nH")
    assert pools.closest[0].data.mpn == "LQW15AN1N5C00D"
    assert pools.closest[0].data.basis == "typical"
    assert pools.cheapest[0].data.mpn == "SYNL"


def test_the_loss_of_listed_figures_is_doubted_at_5_ghz_only():
    for top, said in ((2.4835e9, False), (5.85e9, True)):
        pools, _ = mdk.buyable([mt.parse_part("1.5nH")], [top], RIG, boards=1, slots=1,
                               backend_factory=Shop)
        assert ("four times" in pools.closest[0].data.note) is said


# --- what is asked ---------------------------------------------------------------

def test_the_values_asked_for_are_few_and_whole_networks():
    c, ind, m = (mt.parse_part(x) for x in ("1pF", "1nH", "2nH"))
    nets = [{"n_parts": 2, "parts": (c, ind), "delivered_worst_db": -0.1},
            {"n_parts": 1, "parts": (m, mt.JUMPER), "delivered_worst_db": -3.0},
            {"n_parts": 0, "parts": (mt.JUMPER,), "delivered_worst_db": -5.0}]
    nets += [{"n_parts": 2, "delivered_worst_db": -0.2,
              "parts": (mt.make_part("C", k * 1e-12), mt.make_part("L", k * 1e-9))}
             for k in range(3, 20)]
    got = mdk.values_in_play(nets, 0.5)
    assert {p.label for p in got} >= {"1pF", "1nH", "2nH"}      # the best of each part count
    assert max(sum(p.kind == k for p in got) for k in "LC") == 6
    assert mdk.values_in_play(nets[2:3], 0.5) == []


def test_a_value_that_failed_is_named_and_no_answer_at_all_is_an_error():
    pools, _ = ask(Shop(error="0.5pF"), "1.5nH", "0.5pF")
    assert pools.about["problems"] == ["0.5pF: HTTP 429"] and len(pools.closest) == 1
    with pytest.raises(ConnectionError, match="429"):
        ask(Shop(error="0402"), "1.5nH", "0.5pF")
    with pytest.raises(ConnectionError, match="300 in stock"):
        ask(Shop(lambda _label: []), "1.5nH")
    shop = Shop(no_key=True)
    assert ask(shop, "1.5nH") == (None, "DIGIKEY_CLIENT_ID is not set") and not shop.asked


# --- in the comparison -----------------------------------------------------------

def test_digikey_alone_gives_networks_with_no_loading_fee(compare):
    shop = Shop()
    out = compare(shop)
    assert out["ok"] and out["buyable"]["ok"] and "error" not in out["buyable"], out
    assert 0 < len(shop.asked) <= 12 and len(set(shop.asked)) == len(shop.asked)
    lead = out["buyable"]["options"][0]
    assert lead["supplier"] == "DigiKey" and lead["meets_bar"]
    assert out["comparison"][1]["set"].startswith("DigiKey: recommended")
    assert lead["cost"]["loading_fee_usd_per_order"] == 0
    assert lead["cost"]["parts_usd_per_board"] == pytest.approx(
        sum(p["digikey"]["unit_price_usd"] for p in lead["parts"].values()))
    for slot, p in lead["parts"].items():
        assert p["mpn"].startswith("SYN") and p["digikey"]["source_pn"].startswith("SYN-")
        assert "jlcpcb" not in p
        # DigiKey's own number is not put on the board.
        assert lead["assignments"][slot] == {"value": p["value"], "mpn": p["mpn"]}
    assert not any("no part in stock" in w for w in out["warnings"])
    json.dumps(out)


def test_no_key_is_said_and_is_no_failure(compare):
    out = compare(Shop(no_key=True))
    assert out["ok"] and out["not_asked"] == {"digikey": "DIGIKEY_CLIENT_ID is not set"}
    assert out["buyable"]["options"] == [] and "digikey" not in out["buyable"]
    assert out["buyable"]["error"] == "DigiKey: DIGIKEY_CLIENT_ID is not set"


def test_a_digikey_that_fails_is_a_warning(compare):
    out = compare(Shop(error="0402"))
    assert out["ok"] and not out["buyable"]["ok"] and out["typical"]["values"]
    assert out["buyable"]["error"].startswith("DigiKey: ") and "429" in out["buyable"]["error"]
    assert sum("429" in w for w in out["warnings"]) == 1
    assert "JLCPCB" not in json.dumps([out["buyable"], out["warnings"]])


def test_a_jlcpcb_that_fails_leaves_digikeys_networks(compare, monkeypatch):
    def down(*_a, **_kw):
        msg = "unreachable"
        raise ConnectionError(msg)
    monkeypatch.setattr(ms, "buyable", down)
    out = compare(Shop(), suppliers=["jlcpcb", "digikey"])
    assert out["buyable"]["ok"] and "JLCPCB: unreachable" in out["warnings"]
    assert {o["supplier"] for o in out["buyable"]["options"]} == {"DigiKey"}


# --- #1083 -----------------------------------------------------------------------

@pytest.mark.parametrize(("size", "named"), [
    (SMALL, False), ("0402", False), ("01005 (0402 Metric)", True), ("0201 (0603 Metric)", True)])
def test_an_own_part_of_another_size_is_named(monkeypatch, size, named):
    listing = _parse_part_listings(response([coil("OWN", size=size)]))[0].to_dict()
    monkeypatch.setattr(ms, "find_parts_all", lambda *_a, **_kw: {"candidates": [listing]})
    _part, _slot, notes = ms.own_part("OWN", need_hz=(2.4e9, 2.5e9), suppliers=["digikey"])
    assert any("modelled for 0402" in n for n in notes) is named


@pytest.mark.parametrize(("total", "each", "stock"), [
    (None, (0, 0), 0), (None, (40, 6000), 6000), (None, (0, None), None), (None, (), None),
    (0, (5, 5), 0), (7000, (0, 6000), 7000)])
def test_stock_comes_from_the_packagings_where_there_is_no_total(total, each, stock):
    p = product("Z", {})
    p["QuantityAvailable"] = total
    p["ProductVariations"] = [
        {**p["ProductVariations"][0], "DigiKeyProductNumber": f"Z-{i}",
         "QuantityAvailableforPackageType": n} for i, n in enumerate(each)]
    assert _parse_part_listings(response([p]))[0].quantity_available == stock


# --- #1097 -----------------------------------------------------------------------

def packed(mpn, *packs, total=None):
    """A coil sold as ``(name, stock, minimum order, unit price)`` each."""
    p = coil(mpn)
    p["QuantityAvailable"] = total
    p["ProductVariations"] = [
        {**p["ProductVariations"][0], "DigiKeyProductNumber": f"{mpn}-{name}",
         "PackageType": {"Id": 1, "Name": name}, "MinimumOrderQuantity": moq,
         "QuantityAvailableforPackageType": stock,
         "StandardPricing": [{"BreakQuantity": moq, "UnitPrice": price}]}
        for name, stock, moq, price in packs]
    return p


def test_a_second_page_is_read_and_what_is_left_is_named():
    def rows(n):
        return [coil(f"P{i:03d}", price=1.0 - i / 1000) for i in range(n)]
    for n, asked, best, said in ((50, [0], "P049", []), (80, [0, 50], "P079", []),
                                 (130, [0, 50], "P099", ["1.5nH: 100 of 130 parts read"])):
        shop = Shop(lambda _label, n=n: rows(n))
        pools, _ = ask(shop, "1.5nH")
        assert [offset for _q, offset in shop.asked] == asked
        assert pools.cheapest[0].data.mpn == best and pools.about["problems"] == said


def test_a_second_page_that_fails_keeps_the_first():
    pools, _ = ask(Shop(lambda _label: [coil(f"P{i}") for i in range(80)], dies_at=50), "1.5nH")
    assert pools.about["part_numbers_in_stock"] == 50
    assert pools.about["problems"] == ["1.5nH: HTTP 429", "1.5nH: 50 of 80 parts read"]


def low(mpn, srf="3 GHz"):
    p = coil(mpn, drop=("Frequency - Self Resonant",))
    p["Parameters"].append({"ParameterText": "Frequency - Self Resonant", "ValueText": srf})
    return p


def test_a_part_near_its_self_resonance_is_counted():
    pools, _ = ask(Shop(lambda _label: [low("LOW"), coil("GOOD")]), "1.5nH")
    assert [p.data.mpn for p in pools.closest] == ["GOOD"]
    assert pools.about["left_out"] == {"too near its self-resonance": 1}
    with pytest.raises(ConnectionError, match="self-resonance"):
        ask(Shop(lambda _label: [low("LOW")]), "1.5nH")


@pytest.mark.parametrize(("packs", "total", "sold_as", "stock"), [
    ((("cut", 0, 1, 0.2), ("reel", 6000, 1000, 0.05)), None, "reel", 6000),
    ((("cut", 0, 1, 0.2), ("reel", 6000, 1000, 0.05)), 6000, "reel", 6000),
    ((("cut", 6000, 1, 0.2), ("reel", 6000, 1000, 0.05)), 6000, "cut", 6000),
    ((("cut", 299, 1, 0.2), ("reel", 6000, 1000, 0.05)), 6000, "reel", 6000),
])
def test_number_price_and_stock_are_of_one_packaging(packs, total, sold_as, stock):
    pools, _ = ask(Shop(lambda _label: [packed("K", *packs, total=total)]), "1.5nH")
    row = pools.closest[0].data.row
    assert row["source_pn"] == f"K-{sold_as}" and row["assembly_stock"] == stock
    assert row["price_tiers"][0]["unit_price"] == {"cut": 0.2, "reel": 0.05}[sold_as]


def test_stock_in_no_single_packaging_is_not_enough():
    split = packed("K", ("cut", 200, 1, 0.2), ("reel", 900, 1000, 0.05), total=1100)
    pools, _ = ask(Shop(lambda _label: [split, coil("GOOD")]), "1.5nH")
    assert pools.about["left_out"] == {"not enough in stock": 1}


def test_the_cheap_part_is_cheap_with_its_minimum_order():
    reel = packed("REEL", ("reel", 9000, 5000, 0.05))
    pools, _ = ask(Shop(lambda _label: [reel, coil("CUT", price=0.2)]), "1.5nH")
    assert pools.cheapest[0].data.mpn == "CUT"


def test_every_row_without_a_digikey_block_keeps_digikeys_offer(monkeypatch):
    def supply(mpn, *, sources, limit):
        return {"sources": {s: {"returned": 1} for s in sources},
                "offers": [{"source": s, "mpn": mpn, "stock": 9} for s in sources]}
    monkeypatch.setattr(ms, "resolve_supply", supply)
    sets = [{"parts": {"s": {"mpn": "BOTH", "jlcpcb": {}}}},
            {"parts": {"s": {"mpn": "BOTH", "digikey": {}}, "p": {"mpn": "ONE", "digikey": {}}}}]
    _add_offers(sets, ["jlcpcb", "digikey", "mouser"], [])
    got = [[o["source"] for o in p["offers"]] for x in sets for p in x["parts"].values()]
    assert got == [["digikey", "mouser"], ["mouser"], ["mouser"]]


def test_both_that_fail_are_both_named(compare, monkeypatch):
    def down(*_a, **_kw):
        msg = "unreachable"
        raise ConnectionError(msg)
    monkeypatch.setattr(ms, "buyable", down)
    error = compare(Shop(error="0402"), suppliers=["jlcpcb", "digikey"])["buyable"]["error"]
    assert "JLCPCB: unreachable" in error and "DigiKey: " in error and "429" in error


def test_a_whole_value_is_asked_for_as_listings_write_it():
    """Live, "2nH 0402" found one 2 nH part in its first 50 and "2.0nH 0402" 46."""
    shop = Shop()
    ask(shop, "2nH", "1.5nH", "10nH", "1pF", "0.5pF", "10pF")
    assert {q for q, _offset in shop.asked} == {
        "2.0nH 0402", "1.5nH 0402", "10nH 0402",
        "1.0pF 0402 high Q", "0.5pF 0402 high Q", "10pF 0402 high Q"}


# --- #1102: the cost shown -------------------------------------------------------

def test_the_cost_shown_has_the_minimum_order_in_it(compare):
    """A tight coil by the reel only, and a loose one by the piece. The first is
    recommended for its tolerance, and used to look the cheaper of the two."""
    def stock(label):
        if label.endswith("pF"):
            return Shop.default(label)
        text = f"{label[:-2]} {label[-2:]}"
        loose = coil(f"LOOSE-{label}", text, price=0.2)
        for p in loose["Parameters"]:
            if p["ParameterText"] == "Tolerance":
                p["ValueText"] = "±0.2nH"
        return [coil(f"REEL-{label}", text, price=0.05, moq=5000, stock=9000), loose]
    out = compare(Shop(stock))
    options = out["buyable"]["options"]
    by = {why: o for o in options for why in o["chosen_for"]}
    lead, cheap = by["recommended"], by["lowest part cost"]
    reels = [p for p in lead["parts"].values() if p["mpn"].startswith("REEL")]
    others = [p for p in lead["parts"].values() if not p["mpn"].startswith("REEL")]
    assert reels and lead["cost"]["order_usd_per_board"] == pytest.approx(
        2.5 * len({p["mpn"] for p in reels}) + 0.1 * len(others))
    assert lead["cost"]["parts_usd_per_board"] < cheap["cost"]["parts_usd_per_board"]
    assert lead["cost"]["order_usd_per_board"] > cheap["cost"]["order_usd_per_board"]
    for p in reels:
        assert any(p["mpn"] in n and "5000" in n and "100 needed" in n for n in lead["notes"])
    assert not any("smallest order" in n for n in cheap["notes"])
    assert any("smallest order" in w for w in out["warnings"])
    for line, text, o in zip(out["comparison"][1:], out["tradeoffs"][1:], options, strict=True):
        assert line["order_usd_per_board"] == o["cost"]["order_usd_per_board"]
        assert f"${o['cost']['order_usd_per_board']:g} as ordered" in text


@pytest.mark.parametrize(("moq", "price", "named"), [
    (1, 0.2, False), (100, 0.2, False), (150, 0.01, False), (5000, 0.05, True)])
def test_only_a_minimum_order_that_costs_something_is_named(moq, price, named):
    listing = coil(moq=moq, price=price, stock=9000)
    pools, _ = ask(Shop(lambda _label: [listing]), "1.5nH", slots=1)
    assert bool(ms.over_ordered(pools.closest, 100)) is named
