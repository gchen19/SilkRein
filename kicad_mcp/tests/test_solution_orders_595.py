"""One part in several places is one order, and what is said beside a place counts when its
part is chosen (#595)."""
from __future__ import annotations

import random
import time
from itertools import product

import pytest
from silkrein.parts.footprints.compare.display_only import without_display_only

from tests._solutions_595 import (
    CAPS,
    KNOWN,
    MODULE,
    RESISTORS,
    buck,
    compare,
    inductor,
    line,
    mlcc,
    module,
    q,
    spec,
)

MOD = {"part": module(), **MODULE}
STATUS = ["meets", "marginal", "fails"]


def cap(mpn, price, keeps=10, value="10µF", **more):
    """A capacitor that is said to keep ``keeps`` µF up to 25 V."""
    known = {k: more.pop(k) for k in ("courtyard_mm2", "height_mm", "price_breaks") if k in more}
    return {**mlcc(mpn, value, "25V", price, **more), **known,
            "effective_capacitance": {"value": keeps, "unit": "uF", "at": q(25, "V")}}


def offered(record, *offers):
    """The part with a list of offers in place of the one of its own."""
    own = ("source", "quantity_available", "minimum_order_quantity")
    return {**{k: v for k, v in record.items() if k not in own}, "vendor_offers": list(offers)}


def offer(source, price, stock, moq=1, breaks=()):
    return {"source": source, "unit_price": price, "currency": "USD",
            "quantity_available": stock, "minimum_order_quantity": moq,
            "price_breaks": [{"qty": n, "unit_price": p} for n, p in breaks]}


def one(candidate, passives, **limits):
    r = compare([candidate], spec(limits=limits), passives=passives)
    assert r["ok"], r
    return r["solutions"][0]


def cost(sol):
    return sol["totals"]["cost_per_board"]["value"]


def usd(value):
    return {"value": value, "currency": "USD"}


# --- one part in three places -----------------------------------------------

#: In pieces that keep 5 µF: four at the output, two at the input and two given by value.
THREE = {**MOD, "min_output_capacitance": q(20, "uF"), "min_input_capacitance": q(10, "uF"),
         "external_parts": [{"role": "bypass", "value": "10uF", "qty": 2}]}


def test_a_stock_that_a_large_place_needs_alone_is_not_spread_over_small_ones():
    # 1,500 pieces fill one place of two for 500 boards, and neither two of them nor the one of four
    short, plenty = cap("SHORT", 0.01, 5, stock=1500), cap("PLENTY", 0.05, 5)
    alone = one(THREE, {"mlcc": [plenty]})
    both = one(THREE, {"mlcc": [short, plenty]})
    assert (alone["status"], both["status"]) == ("meets", "meets")
    assert cost(both) < cost(alone)
    assert both["totals"]["stock_boards"]["value"] >= 500


def test_a_price_that_only_a_large_order_gets_is_looked_for():
    # a second vendor's price falls at 4,000 pieces, which is all eight places together
    two = offered(cap("TWO", 0.01, 5), offer("digikey", 0.01, 1500),
                  offer("lcsc", 0.5, 100_000, breaks=[(1, 0.5), (4000, 0.02)]))
    plain = cap("PLAIN", 0.03, 5)
    assert cost(one(THREE, {"mlcc": [two, plain]})) <= cost(one(THREE, {"mlcc": [plain]}))


def _by_value(rng):
    """A module, and three places that take any of three parts of one value."""
    parts = []
    for i in range(3):
        price = rng.choice([0.01, 0.05, 0.2, 1.0])
        breaks = [(1, price), (rng.choice([1000, 2000]), round(price / rng.choice([1.5, 8]), 4))]
        parts.append(cap(f"C{i}", price, stock=rng.choice([600, 1100, 1600, 100_000]),
                         breaks=breaks, courtyard_mm2=rng.choice([3.0, 6.0, 9.0])))
    places = [{"role": role, "value": "10uF", "qty": rng.choice([1, 2])}
              for role in ("bypass", "input_capacitor", "output_capacitor")]
    limits = {}
    if rng.random() < 0.6:
        limits["area_mm2"] = rng.choice([30, 36, 42])
    if rng.random() < 0.6:
        limits["cost_per_board"] = usd(rng.choice([3.3, 3.4, 3.6, 4.0]))
    return parts, places, limits


@pytest.mark.parametrize("seed", range(24))
def test_three_places_by_value_get_the_best_of_every_mix(seed):
    parts, places, limits = _by_value(random.Random(seed))
    every = []
    for mix in product(parts, repeat=3):
        given = [{"role": p["role"], "part": part, "qty": p["qty"]}
                 for p, part in zip(places, mix, strict=True)]
        s = one({**MOD, "external_parts": given}, {}, **limits)
        every.append((STATUS.index(s["status"]), len(s["fails"]), cost(s)))
    s = one({**MOD, "external_parts": places}, {"mlcc": parts}, **limits)
    got, best = (STATUS.index(s["status"]), len(s["fails"]), cost(s)), min(every)
    assert got[:2] == best[:2]
    if best[0] == 0:
        assert got[2] == pytest.approx(best[2], abs=2e-6)


def test_many_places_of_many_shared_parts_take_seconds():
    # 40 parts of one value for 16 places in four roles: this took over four minutes
    rng = random.Random(1)
    caps = [cap(f"N{i}", round(rng.uniform(0.002, 0.05), 4), 0.1, "0.1µF",
                stock=rng.choice([900, 2100, 5000, 100_000]), courtyard_mm2=rng.uniform(1, 4),
                height_mm=rng.uniform(0.4, 3)) for i in range(40)]
    places = [{"role": r, "value": "100nF"}
              for r in ("input_capacitor", "output_capacitor", "bypass", "other")] * 4
    coils = [inductor("L1", "10µH", "6.2 A", "5.1 A", '0.071" (1.80mm)', 0.3)]
    start = time.process_time()
    s = one({"part": buck(), **KNOWN, "not_needed": ["compensation"], "external_parts": places},
            {"mlcc": [*caps, *CAPS], "inductor": coils, "resistor": RESISTORS},
            area_mm2=90, cost_per_board=usd(1.2), part_count=20, height_mm=2.2)
    assert time.process_time() - start < 25
    assert any("not every" in x for x in s["notes"]), s["notes"]


# --- a complete solution goes first -----------------------------------------

def test_an_inductor_that_leaves_no_capacitor_to_choose_does_not_win_on_cost():
    # the smaller inductor needs an output capacitor that is not in the lists
    own = {k: v for k, v in KNOWN.items() if k != "not_needed"}     # so nothing "meets"
    c = {"part": buck(), **own, "external_parts": [
        {"role": "input_capacitor", "part": CAPS[0], "qty": 3}]}
    small = [mlcc("C-1U", "1µF", "25V", 0.03), CAPS[2]]
    l22 = inductor("L22", "22µH", "6.2 A", "5.1 A", '0.071" (1.80mm)', 0.40)
    l10 = inductor("L10", "10µH", "6.2 A", "5.1 A", '0.071" (1.80mm)', 0.38)

    def chosen(*coils):
        return one(c, {"inductor": list(coils), "mlcc": small, "resistor": RESISTORS})
    assert line(chosen(l10), "output_capacitor")["mpn"] is None
    assert line(chosen(l22), "output_capacitor")["mpn"] == "C-1U"
    both = chosen(l10, l22)
    assert line(both, "inductor")["mpn"] == "L22"
    assert line(both, "output_capacitor")["mpn"] == "C-1U"


# --- what is said beside a place --------------------------------------------

@pytest.mark.parametrize("limit", [{"height_mm": 2}, {"area_mm2": 30}])
def test_a_size_given_for_a_place_is_the_one_its_part_is_chosen_by(limit):
    # the record of the cheap part is too high and too large; the caller says what is built
    cheap = {**mlcc("CHEAP", "10µF", "25V", 0.03, height='0.140" (3.55mm)'), "courtyard_mm2": 9.0}
    dear = {**mlcc("DEAR", "10µF", "25V", 0.60), "courtyard_mm2": 3.0}
    c = {**MOD, "external_parts": [
        {"role": r, "value": "10uF", "height_mm": 1.5, "courtyard_mm2": 4.0, "qty": 2}
        for r in ("input_capacitor", "output_capacitor")]}
    s = one(c, {"mlcc": [cheap, dear]}, **limit)
    assert {p["mpn"] for p in s["parts"][1:]} == {"CHEAP"}
    assert s["fails"] == []


def test_a_courtyard_given_for_one_place_leaves_less_for_the_others():
    big = cap("BIG", 0.02, 20, "22µF", courtyard_mm2=14.0)
    small = cap("SMALL", 0.10, courtyard_mm2=4.0)
    c = {**MOD, "external_parts": [
        {"role": "input_capacitor", "value": "10uF", "courtyard_mm2": 12.0}]}
    s = one(c, {"mlcc": [small, big]}, area_mm2=32)
    assert s["status"] == "meets", s
    assert line(s, "output_capacitor")["mpn"] == "SMALL"


def test_a_capacitance_given_for_a_place_makes_up_for_a_loss_that_is_not_listed():
    c = {**MOD, "min_output_capacitance": q(8, "uF"), "external_parts": [
        {"role": "output_capacitor", "value": "10uF",
         "effective_capacitance": {"value": 8.5, "unit": "uF", "at": q(3.3, "V")}}]}
    s = one(c, {"mlcc": [mlcc("PLAIN", "10µF", "25V", 0.03, code=""),
                       mlcc("C0G", "10µF", "25V", 0.4, code="C0G")]})
    assert line(s, "output_capacitor")["mpn"] == "PLAIN"


# --- a limit is broken once, or perhaps not ---------------------------------

def test_a_limit_that_two_parts_break_is_one_broken_limit():
    # X alone is too high whatever is chosen; the small second part saves the area
    x = {**mlcc("X22", "22µF", "25V", 0.05, code=""), "height_mm": 3.0, "courtyard_mm2": 4.0}
    tall = cap("T10", 0.02, height_mm=3.0, courtyard_mm2=4.0)
    flat = cap("S10", 0.02, height_mm=1.0, courtyard_mm2=18.0)
    c = {**MOD, "external_parts": [{"role": "bypass", "value": "22uF"}]}
    alone = one(c, {"mlcc": [x, tall]}, height_mm=2, area_mm2=35)
    more = one(c, {"mlcc": [x, tall, flat]}, height_mm=2, area_mm2=35)
    assert len(alone["fails"]) == len(more["fails"]) == 1
    assert "3 mm high" in more["fails"][0]


def test_an_order_that_a_vendor_of_unknown_stock_may_fill_does_not_fail():
    # 1,600 in stock and 2,500 the least that is sold; the other vendor gives no figure
    short, silent = offer("digikey", 0.05, 1600, 2500), offer("lcsc", 0.05, None)
    known = one(MOD, {"mlcc": [offered(cap("TWO", 0.05), short)]})
    assert known["status"] == "fails"
    for offers in ([short, silent], [silent]):
        s = one(MOD, {"mlcc": [offered(cap("TWO", 0.05), *offers)]})
        assert (s["status"], s["fails"]) == ("marginal", []), offers
        assert any("stock" in x for x in s["not_shown"])


# --- a merged record without a number in its offers -------------------------

MERGED = offered(cap("MRG", 0.05), offer("digikey", 0.05, 100_000),
                 offer("mouser", 0.05, 100_000))


def test_a_merged_record_whose_offers_have_no_number_keeps_its_own():
    s = one(MOD, {"mlcc": [MERGED]})
    assert line(s, "output_capacitor")["mpn"] == "MRG"
    kept = without_display_only(MERGED)
    assert kept["mpn"] == "MRG"
    assert [o["source"] for o in kept["vendor_offers"]] == ["digikey"]


def test_a_number_that_only_a_withheld_offer_has_is_withheld():
    digikey, mouser = MERGED["vendor_offers"]
    only = {**MERGED, "vendor_offers": [digikey, {**mouser, "mpn": "MRG"}]}
    assert without_display_only(only) is None
    assert without_display_only(only, ["MRG"])["mpn"] == "MRG"      # the caller has it anyway
    assert without_display_only({**only, "vendor_offers": [
        {**digikey, "mpn": "MRG"}, mouser]})["mpn"] == "MRG"
