"""A missing price keeps no smaller part out in silence, and equals share a rank (#724)."""
from __future__ import annotations

import random
from itertools import product

import pytest
from silkrein.parts.footprints.solution import surface
from silkrein.parts.footprints.solution.choose import Picker, Prices
from silkrein.parts.footprints.solution.settle import settle
from silkrein.parts.footprints.solution.totals import area_of
from silkrein.parts.footprints.solution.verdict import STATUS

from tests._solutions_595 import (
    KNOWN,
    MODULE,
    PASSIVES,
    buck,
    compare,
    line,
    mlcc,
    module,
    spec,
)
from tests.test_solution_choice_595 import _limits, _lists, coil, with_coils

BUCK = {"part": buck(), **KNOWN}
MOD = {"part": module(), **MODULE}
AREA_FIRST = ["area_mm2", "cost_per_board"]
SAID = "smaller parts were given and are not taken"


def cap(mpn, value, area, price=None, **more):
    return {**mlcc(mpn, value, more.pop("volts", "25V"), price, **more), "courtyard_mm2": area}


def one(candidate, passives, **asked):
    r = compare([candidate], spec(**{"priorities": AREA_FIRST, **asked}), passives=passives)
    assert r["ok"], r
    return r, r["solutions"][0]


def said(r):
    return [w for w in r["warnings"] if SAID in w]


# --- which parts are taken --------------------------------------------------

@pytest.mark.parametrize("price, stock", [(None, 100_000), (None, None)])
def test_what_is_missing_for_every_part_puts_nothing_in_an_order(price, stock):
    """One part for both sides leaves fewer part numbers without a price than two do, and
    just as many places."""
    some = [cap("WIDE", "10µF", 3.0, price, stock=stock, code="C0G"),
            cap("LOW", "22µF", 5.0, price, stock=stock, code="C0G", volts="10V")]
    r, s = one(MOD, {"mlcc": some})
    # one WIDE at the input; at the output one LOW, or two WIDE. The module has 12 mm²
    assert [(x["mpn"], x["qty"]) for x in s["parts"][1:]] == [("WIDE", 1), ("LOW", 1)]
    assert s["totals"]["area_mm2"]["value"] == pytest.approx(20)
    assert not said(r)


LARGE = cap("LARGE", "47µF", 8.0, 0.10, code="X7R")


@pytest.mark.parametrize("lacks, word", [
    ({"price": None}, "no price"), ({"price": 0.05, "stock": None}, "no stock"),
    ({"price": None, "stock": None}, "no price or stock")])
def test_a_smaller_part_that_only_lacks_a_price_or_a_stock_is_named(lacks, word):
    small = cap("SMALL", "47µF", 3.0, code="X7R", **lacks)
    r, s = one(MOD, {"mlcc": [LARGE, small]})
    assert {line(s, k)["mpn"] for k in ("input_capacitor", "output_capacitor")} == {"LARGE"}
    [text] = said(r)
    assert f"only because {word} is known for SMALL" in text and "10 mm² less" in text
    assert any(SAID in n for n in s["notes"])
    assert any(SAID in n.lower() for n in r["verdict"]["notes"])          # it is the first choice


def test_nothing_is_said_where_the_price_is_no_reason():
    small = cap("SMALL", "47µF", 3.0, code="X7R")
    # the cost goes first: a known one before an unknown one is what is asked
    assert not said(one(MOD, {"mlcc": [LARGE, small]}, priorities=["cost_per_board"])[0])
    # it has a price, and is dearer: the cheapest part is taken, as documented
    dear = cap("SMALL", "47µF", 3.0, 0.50, code="X7R")
    r, s = one(MOD, {"mlcc": [LARGE, dear]})
    assert line(s, "output_capacitor")["mpn"] == "LARGE" and not said(r)
    # larger, too high for the limit, or known to be out of stock
    for other, limits in ((cap("OTHER", "47µF", 9.0, code="X7R"), {}),
                          (cap("OTHER", "47µF", 3.0, code="X7R",
                               height='0.106" (2.70mm)'), {"height_mm": 2}),
                          (cap("OTHER", "47µF", 3.0, code="X7R", stock=10), {})):
        r, s = one(MOD, {"mlcc": [LARGE, other]}, limits=limits)
        assert line(s, "output_capacitor")["mpn"] == "LARGE" and not said(r), other


def test_it_is_said_under_a_limit_on_the_cost_too():
    """There the unknown price would leave the limit open, which is the missing price again."""
    r, s = one(MOD, {"mlcc": [LARGE, cap("SMALL", "47µF", 3.0, code="X7R")]},
               limits={"cost_per_board": {"value": 5, "currency": "USD"}})
    assert s["status"] == "meets" and line(s, "output_capacitor")["mpn"] == "LARGE"
    assert len(said(r)) == 1


def test_a_part_that_one_place_has_is_named_where_the_other_does_without():
    large = {**LARGE, "parameters": {**LARGE["parameters"], "Voltage - Rated": "10V"}}
    r, s = one(MOD, {"mlcc": [large, cap("SMALL", "47µF", 3.0, code="X7R")]})
    assert [x["mpn"] for x in s["parts"][1:]] == ["SMALL", "LARGE"]     # 10 V is no input rating
    [text] = said(r)
    assert "known for SMALL" in text and "5 mm² less" in text


def test_a_smaller_inductor_of_another_inductance_is_named():
    big, small = coil("BIG", 0.10, 30.0), coil("LITTLE", None, 12.0, value="15µH")
    r, s = one(BUCK, with_coils(big, small))
    assert line(s, "inductor")["mpn"] == "BIG"
    [text] = said(r)
    assert "LITTLE" in text


# --- against every other choice ---------------------------------------------

def _with_gaps(rng):
    """Lists in which a third of the prices and a few of the stocks are missing."""
    lists = _lists(rng)
    for kind in ("inductor", "mlcc"):
        for part in lists[kind]:
            if rng.random() < 0.35:
                part.update(unit_price=None, price_breaks=[])
            if rng.random() < 0.2:
                part["quantity_available"] = None
    return lists


def _known(s):
    """``(status, places without a covering stock, places without a price, cost)``."""
    bought = s.totals.purchases
    return (STATUS.index(s.status), sum(len(p.lines) for p in bought if not p.plan["covered"]),
            sum(len(p.lines) for p in bought if p.money is None),
            s.totals.metric("cost_per_board").value)


@pytest.mark.parametrize("seed", range(24))
def test_no_other_choice_is_better_where_prices_are_missing(seed):
    rng = random.Random(seed)
    call = surface._Call(spec(limits=_limits(rng), priorities=AREA_FIRST), [BUCK],
                         _with_gaps(rng), None, None, None)
    c, given = call.candidates[0], call.passives
    prices = Prices(call.spec, "USD", lambda part, given: area_of(part, given, None)[:2])

    def solve(picker):
        return call._solve(c, given, picker, prices)

    look = Picker()
    solve(look)
    every = []
    for sizes in {o.sizes for some in look.places for o in some if o.sizes}:
        picker = Picker(sizes=sizes)
        solve(picker)
        every += [solve(Picker([o.part for o in picks], sizes))
                  for picks in product(*picker.places)]
    found = settle(solve, call.spec, prices, None)
    best = min(map(_known, every))
    assert STATUS.index(found.status) == best[0]
    if found.status == "fails":
        return
    assert _known(found) == pytest.approx(best, abs=2e-6)
    area = found.totals.area.value
    assert area == pytest.approx(min(s.totals.area.value for s in every
                                     if _known(s) == pytest.approx(best, abs=2e-6)))
    for text in found.findings.left_out:
        # what is said can be had: a choice of that area that lacks more
        less = float(text.rpartition("would be ")[2].split()[0])
        assert any(s.totals.area.value == pytest.approx(area - less, rel=1e-3)
                   and _known(s)[1:3] > best[1:3] for s in every)


# --- the ranks --------------------------------------------------------------

def _alike(name, price=0.55, area=8.0):
    return {**BUCK, "name": name, "part": buck(f"{name}-PART", price),
            **({"courtyard_mm2": area} if area else {})}


def _ranks(r):
    assert {s["name"]: s["rank"] for s in r["solutions"]} == {
        o["mpn"]: o["rank"] for o in r["order"]}
    return {o["mpn"]: o["rank"] for o in r["order"]}


def test_no_one_is_numbered_where_no_solution_comes_first(tmp_path):
    some = [_alike(n) for n in "ABC"]
    r = compare(some, passives={}, out_dir=str(tmp_path))
    assert r["verdict"]["headline"].startswith("No solution comes first")
    assert _ranks(r) == {"A": None, "B": None, "C": None}
    page = (tmp_path / "solution_comparison.html").read_text(encoding="utf-8")
    assert "not ranked" in page and "ranked 1" not in page
    table = (tmp_path / "solution_comparison.csv").read_text(encoding="utf-8")
    assert table.count("not ranked") == 3


def test_equal_solutions_share_a_rank(tmp_path):
    r = compare([_alike("D", 0.9), _alike("C", 0.7), _alike("B", 0.7), _alike("A", 0.5)],
                passives=PASSIVES, out_dir=str(tmp_path))
    assert _ranks(r) == {"A": 1, "B": 2, "C": 2, "D": 4}
    assert "Nothing asked separates" not in r["verdict"]["headline"]
    page = (tmp_path / "solution_comparison.html").read_text(encoding="utf-8")
    assert "ranked 2" in page and "ranked 3" not in page


def test_a_first_choice_by_its_name_alone_is_said_to_be_one():
    r = compare([_alike("B"), _alike("A"), _alike("C", 0.9)])
    assert _ranks(r) == {"A": 1, "B": 1, "C": 3}
    assert "Nothing asked separates it from B" in r["verdict"]["headline"]
    assert r["verdict"]["best"] == ["A"] and r["selection_ok"]
