"""The parts of a whole solution are chosen together, and against every other choice (#595)."""
from __future__ import annotations

import random
from itertools import product

import pytest
from silkrein.parts.footprints.solution import search, surface
from silkrein.parts.footprints.solution.choose import Picker, Prices
from silkrein.parts.footprints.solution.totals import area_of
from silkrein.parts.footprints.solution.verdict import STATUS

from tests._solutions_595 import (
    CAPS,
    KNOWN,
    MODULE,
    PASSIVES,
    buck,
    compare,
    inductor,
    line,
    mlcc,
    module,
    q,
    spec,
)

BUCK = {"part": buck(), **KNOWN}
MOD = {"part": module(), **MODULE}
WAYS = ["area_mm2", "cost_per_board", "part_count"]


def coil(mpn, price, area=None, *, isat="6.2 A", value="10µH", size="4.00mm L x 4.00mm W"):
    c = inductor(mpn, value, isat, "5.1 A", '0.071" (1.80mm)', price,
                 **{"Size / Dimension": size})
    return c if area is None else {**c, "courtyard_mm2": area}


def with_coils(*coils):
    return {**PASSIVES, "inductor": list(coils)}


def one(candidate, asked=None, passives=PASSIVES):
    r = compare([candidate], asked, passives=passives)
    assert r["ok"], r
    return r["solutions"][0]


def usd(value):
    return {"value": value, "currency": "USD"}


# --- a further part on offer ------------------------------------------------

LARGE, MID, TINY = coil("LARGE", 0.12, 30.0), coil("MID", 0.16, 20.0), coil("TINY", 1.90, 12.0)


@pytest.mark.parametrize("limits", [
    {"area_mm2": 75}, {"area_mm2": 75, "cost_per_board": usd(1.5)}])
@pytest.mark.parametrize("more", [
    [], [TINY], [coil("TINY", 1.90, 12.0, isat="4.0 A")],          # below the 4.5 A limit
    [coil("OUTLINE", 0.10, size="3.20mm L x 3.00mm W")]])           # and no courtyard
def test_a_further_part_changes_nothing_it_does_not_make_better(limits, more):
    """The 20 mm² inductor at 0.16 USD keeps the 75 mm²; no other one does it as cheaply."""
    s = one(BUCK, spec(limits=limits), with_coils(LARGE, MID, *more))
    assert s["status"] == "meets"
    assert line(s, "inductor")["mpn"] == "MID"
    assert s["totals"]["cost_per_board"]["value"] == pytest.approx(0.836)
    [said] = [n for n in s["notes"] if "cheaper parts were given" in n]
    assert ("summed courtyard area would be broken" in said) is ("OUTLINE" not in str(more))


def test_a_part_that_is_not_taken_does_not_change_the_order():
    other = {**BUCK, "part": buck("BUCK-B", 0.95), "courtyard_mm2": 8.0}
    asked = spec(limits={"area_mm2": 75})
    for coils in ([LARGE, MID], [LARGE, MID, TINY], [TINY, MID, LARGE]):
        r = compare([BUCK, other], asked, passives=with_coils(*coils))
        assert r["verdict"]["best"] == ["BUCK"]
        assert [s["totals"]["cost_per_board"]["value"] for s in r["solutions"]] == [
            pytest.approx(0.836), pytest.approx(1.196)]


def test_a_known_area_goes_before_an_outline_that_looks_smaller():
    outline, known = coil("A-OUTLINE", 0.3), coil("B-KNOWN", 0.3, 18.0)
    asked = spec(limits={"area_mm2": 75})
    s = one(BUCK, asked, with_coils(LARGE, outline, known))
    assert (s["status"], line(s, "inductor")["mpn"]) == ("meets", "B-KNOWN")
    # it is taken where nothing else is there, and then not shown
    s = one(BUCK, asked, with_coils(LARGE, outline))
    assert (s["status"], line(s, "inductor")["mpn"]) == ("marginal", "A-OUTLINE")


def test_a_proven_part_is_not_paid_for_where_the_rest_is_not_proven():
    # the regulator's own area is an outline: no inductor makes the area known
    bare = {**BUCK, "part": buck(**{"Supplier Device Package": "Module",
                                    "Size / Dimension": "3.00mm x 3.00mm x 1.10mm"})}
    asked = spec(limits={"area_mm2": 90})
    cheap, dear = coil("CHEAP", 0.10), coil("DEAR", 1.90, 12.0)
    s = one(bare, asked, with_coils(cheap, dear))
    assert (s["status"], line(s, "inductor")["mpn"]) == ("marginal", "CHEAP")
    assert line(one(BUCK, asked, with_coils(cheap, dear)), "inductor")["mpn"] == "DEAR"


# --- limits on what adds up -------------------------------------------------

def test_an_area_counts_every_piece_of_a_part():
    """Two of 5 mm² are larger than one of 8 mm², though each is smaller."""
    small = {**mlcc("SMALL", "10µF", "25V", 0.04), "courtyard_mm2": 5.0}
    large = {**mlcc("LARGE", "47µF", "25V", 0.10, code="X7R"), "courtyard_mm2": 8.0}
    # the module has 12 mm² and takes two SMALL or one LARGE at each side: 32 or 28 mm²
    s = one(MOD, spec(limits={"area_mm2": 30}), {"mlcc": [small, large]})
    assert s["status"] == "meets"
    assert s["totals"]["area_mm2"]["value"] == pytest.approx(30)
    assert {line(s, r)["mpn"] for r in ("input_capacitor", "output_capacitor")} == {
        "SMALL", "LARGE"}                  # one of them is enough, and is the cheaper way
    s = one(MOD, spec(limits={"area_mm2": 28}), {"mlcc": [small, large]})
    assert s["totals"]["area_mm2"]["value"] == pytest.approx(28)


def test_two_limits_that_only_a_mix_keeps_are_kept():
    large = {**mlcc("LARGE", "10µF", "25V", 0.001), "courtyard_mm2": 20.0}
    dear = {**mlcc("DEAR", "10µF", "25V", 0.5), "courtyard_mm2": 2.0}
    # all LARGE: 92 mm² at 3.20; all DEAR: 20 mm² at 5.20; one of each: 56 mm² at 4.20
    asked = spec(limits={"area_mm2": 60, "cost_per_board": usd(4.5)})
    s = one(MOD, asked, {"mlcc": [large, dear]})
    assert s["status"] == "meets"
    assert s["totals"]["area_mm2"]["value"] == pytest.approx(56)
    # and where no mix does, that is certain
    for limits in ({"area_mm2": 50, "cost_per_board": usd(4.5)},
                   {"area_mm2": 60, "cost_per_board": usd(4)}):
        s = one(MOD, spec(limits=limits), {"mlcc": [large, dear]})
        assert s["status"] == "fails"
        assert "no choice of the parts given keeps every limit" in s["notes"]


def test_a_price_break_that_two_places_reach_together_counts():
    # 1,000 pieces for each side: 1.00 each, and 0.10 each from 2,000 on
    both = mlcc("BOTH", "10µF", "25V", 1.0)
    both["price_breaks"] = [{"qty": 1, "unit_price": 1.0}, {"qty": 2000, "unit_price": 0.10}]
    plain = mlcc("PLAIN", "10µF", "25V", 0.30)
    asked = spec(limits={"cost_per_board": usd(3.7)})
    s = one(MOD, asked, {"mlcc": [both, plain]})
    assert (s["status"], line(s, "output_capacitor")["mpn"]) == ("meets", "BOTH")
    assert s["totals"]["cost_per_board"]["value"] == pytest.approx(3.6)


def test_an_inductor_that_saves_a_capacitor_is_the_cheaper_one():
    """A larger inductance has less ripple, and the output needs less capacitance."""
    low, high = coil("L10", 0.10, 20.0), coil("L22", 0.14, 20.0, value="22µH")
    caps = [mlcc("C", "4.7µF", "25V", 0.10), CAPS[2]]
    few = one(BUCK, None, {**with_coils(high), "mlcc": caps})
    many = one(BUCK, None, {**with_coils(low), "mlcc": caps})
    cost = [s["totals"]["cost_per_board"]["value"] for s in (few, many)]
    assert cost[0] < cost[1]
    both = one(BUCK, None, {**with_coils(low, high), "mlcc": caps})
    assert line(both, "inductor")["mpn"] == "L22"
    assert both["totals"]["cost_per_board"]["value"] == cost[0]


def test_an_inductor_that_keeps_the_switch_below_its_limit_is_looked_for():
    weak = {**BUCK, "current_limit": {"min": 2.35, "max": 4.5, "unit": "A",
                                      "senses": "peak"}}
    low, high = coil("L10", 0.10, 20.0), coil("L22", 0.50, 20.0, value="22µH")
    assert any("below the peak current" in t for t in one(weak, None, with_coils(low))["fails"])
    s = one(weak, None, with_coils(low, high))
    assert (s["status"], line(s, "inductor")["mpn"]) == ("meets", "L22")


def test_a_capacitor_that_keeps_enough_goes_before_a_cheaper_one_that_does_not():
    """Of 10 µF, 25 V ceramics a C0G keeps all but its tolerance, an X5R less than 8 µF at 3.3 V."""
    x5r, c0g = CAPS[1], mlcc("C0G-10U", "10µF", "25V", 0.40, code="C0G")
    c = {**BUCK, "min_output_capacitance": q(8, "uF"), "application_circuit": {
        "part_number": "BUCK", "parts": [
            {"ref": "L1", "type": "inductor", "role": "buck_inductor", "value": "10uH"},
            {"ref": "C1", "type": "capacitor", "role": "input_bulk", "value": "10uF"},
            {"ref": "C2", "type": "capacitor", "role": "output_bulk", "value": "10uF"}]}}
    assert one(c, None, {**PASSIVES, "mlcc": [x5r, CAPS[2]]})["status"] == "marginal"
    s = one(c, None, {**PASSIVES, "mlcc": [x5r, c0g, CAPS[2]]})
    assert (s["status"], line(s, "output_capacitor")["mpn"]) == ("meets", "C0G-10U")
    assert line(s, "input_capacitor")["mpn"] == x5r["mpn"]     # nothing is stated of it
    assert any("not everything asked would be shown" in n for n in s["notes"])


def test_two_inductors_by_value_both_get_a_part():
    c = {**BUCK, "external_parts": [{"role": "inductor", "value": v} for v in ("10uH", "22uH")]}
    s = one(c, None, with_coils(MID, coil("L22", 0.2, 20.0, value="22µH")))
    assert [x["mpn"] for x in s["parts"] if x["role"] == "inductor"] == ["MID", "L22"]


def test_a_part_that_the_callers_list_has_is_bought_with_it():
    """Two pieces a board, 1,000 for the build, are on the list already."""
    def output(listed, *others):
        c = {**MOD, "external_parts": [{"role": "input_capacitor", "part": listed, "qty": 2}]}
        return line(one(c, None, {"mlcc": [listed, *others]}), "output_capacitor")["mpn"]

    # its minimum order of 2,000 is paid for, so the other half costs nothing
    reel = mlcc("REEL", "10µF", "25V", 0.10, moq=2000)
    plain = mlcc("PLAIN", "10µF", "25V", 0.05)
    assert output(reel, plain) == "REEL"
    # and its stock is not there a second time
    short = mlcc("SHORT", "10µF", "25V", 0.001, stock=1500)
    assert output(short, plain) == "PLAIN"


def test_a_known_stock_goes_before_a_cheaper_part_of_unknown_stock():
    unknown = mlcc("UNKNOWN", "10µF", "25V", 0.001, stock=None)
    s = one(MOD, None, {"mlcc": [unknown, CAPS[1]]})
    assert (s["status"], line(s, "output_capacitor")["mpn"]) == ("meets", "CAP-10U")
    # nothing is asked of the stock
    s = one(MOD, spec(limits={"stock_boards": 0}), {"mlcc": [unknown, CAPS[1]]})
    assert s["status"] == "meets"


# --- against every other choice ---------------------------------------------

def _offer(rng, mpn, record):
    """The record with a price, a minimum order, breaks, a stock and an area of its own."""
    price = rng.choice([0.01, 0.02, 0.05, 0.2, 0.6])
    area = rng.choice([None, 2.0, 4.0, 9.0, 20.0])
    breaks = rng.choice([[], [(1, price), (1500, price / 2)], [(1, price), (3000, price / 5)]])
    return {**record, "mpn": mpn, "unit_price": price,
            "price_breaks": [{"qty": n, "unit_price": p} for n, p in breaks],
            "minimum_order_quantity": rng.choice([1, 1, 2500]),
            "quantity_available": rng.choice([700, 1600, 100_000, 100_000]),
            **({} if area is None else {"courtyard_mm2": area})}


def _lists(rng):
    coils = [_offer(rng, f"L{i}", coil("L", 1, value=v))
             for i, v in enumerate(rng.sample(["10µH", "10µH", "15µH", "22µH"], 3))]
    caps = [_offer(rng, f"C{i}", mlcc("C", v, "25V", 1))
            for i, v in enumerate(rng.sample(["4.7µF", "10µF", "10µF", "22µF"], 3))]
    caps += [_offer(rng, f"B{i}", CAPS[2]) for i in range(2)]
    return {"inductor": coils, "mlcc": caps, "resistor": PASSIVES["resistor"]}


def _limits(rng):
    some = {"area_mm2": rng.choice([40, 55, 70, 90]), "part_count": rng.choice([7, 8, 9, 11]),
            "cost_per_board": usd(rng.choice([0.7, 0.9, 1.2, 2]))}
    return {k: some[k] for k in rng.sample(WAYS, rng.choice([0, 1, 2, 3]))}


def _every(asked, passives):
    """``(status, cost)`` of each solution that any choice of the parts makes."""
    call = surface._Call(asked, [BUCK], passives, None, None, None)
    c, given = call.candidates[0], call.passives
    prices = Prices(call.spec, "USD", lambda part, given: area_of(part, given, None)[:2])
    look = Picker()
    call._solve(c, given, look, prices)
    out = []
    for sizes in {o.sizes for some in look.places for o in some if o.sizes} or {()}:
        picker = Picker(sizes=sizes)
        call._solve(c, given, picker, prices)
        for picks in product(*picker.places):
            s = call._solve(c, given, Picker([o.part for o in picks], sizes), prices)
            t = s.totals.metric("cost_per_board")
            out.append((STATUS.index(s.status), t.value))
    return out


def _outcome(asked, passives):
    r = surface.compare_solutions(asked, [BUCK], passives=passives)
    assert r["ok"], r
    [s] = r["solutions"]
    return STATUS.index(s["status"]), s["totals"]["cost_per_board"]["value"]


@pytest.mark.parametrize("seed", range(16))
def test_no_other_choice_is_better(seed):
    rng = random.Random(seed)
    asked, passives = spec(limits=_limits(rng)), _lists(rng)
    best = min(_every(asked, passives))
    status, cost = _outcome(asked, passives)
    assert status == best[0]
    if best[0] < STATUS.index("fails"):
        assert cost == pytest.approx(best[1], abs=2e-6)


@pytest.mark.parametrize("seed", range(16, 32))
def test_a_further_part_never_makes_it_dearer_or_less_proven(seed):
    rng = random.Random(seed)
    asked, whole = spec(limits=_limits(rng)), _lists(rng)
    turned = {k: v[::-1] for k, v in whole.items()}
    assert _outcome(asked, whole) == _outcome(asked, turned)
    for kind, number in (("inductor", 0), ("mlcc", 1), ("mlcc", 2)):
        fewer = {**whole, kind: [r for i, r in enumerate(whole[kind]) if i != number]}
        (after, cost), (before, was) = _outcome(asked, whole), _outcome(asked, fewer)
        assert after <= before
        if after == before < STATUS.index("fails"):
            assert cost <= was + 2e-6


def test_a_search_that_is_cut_short_says_so_and_proves_nothing(monkeypatch):
    monkeypatch.setattr(search, "MOST_JOINS", 0)
    monkeypatch.setattr(search, "KEPT", 1)
    large = {**mlcc("LARGE", "10µF", "25V", 0.001), "courtyard_mm2": 20.0}
    dear = {**mlcc("DEAR", "10µF", "25V", 0.5), "courtyard_mm2": 2.0}

    def tried(**limits):
        s = one(MOD, spec(limits=limits), {"mlcc": [large, dear]})
        assert any("not every mix" in n for n in s["notes"])
        assert not any("no choice" in n for n in s["notes"])
        return s

    # 50 mm² and 4.50 USD is out of reach, and that is not known here
    s = tried(area_mm2=50, cost_per_board=usd(4.5))
    assert s["status"] == "marginal"
    assert any("not every mix of the parts given was looked at" in t for t in s["not_shown"])
    # what the least of each place and the module alone break is certain all the same
    assert tried(area_mm2=19)["status"] == tried(part_count=4)["status"] == "fails"
    assert tried(cost_per_board=usd(3.1))["status"] == "fails"
    assert tried(area_mm2=20)["status"] == "meets"


@pytest.mark.parametrize("seed", range(12))
def test_a_search_that_is_cut_short_claims_no_more_than_there_is(monkeypatch, seed):
    rng = random.Random(seed)
    asked, passives = spec(limits=_limits(rng)), _lists(rng)
    best = _outcome(asked, passives)
    monkeypatch.setattr(search, "MOST_JOINS", 0)
    monkeypatch.setattr(search, "KEPT", 2)
    status, cost = _outcome(asked, passives)
    # "meets" and "fails" are claims, "marginal" is none
    if STATUS[status] != "marginal":
        assert best[0] == status
    if status == best[0] == STATUS.index("meets"):
        assert cost >= best[1] - 2e-6


def test_a_minimum_output_capacitance_beside_many_parts_stays_quick():
    """Sixty capacitors and forty inductors of ten values; no wall time, a count of runs."""
    rng = random.Random(1)
    caps = [_offer(rng, f"C{i}", mlcc("C", v, "25V", 1)) for i, v in enumerate(
        ["4.7µF", "10µF", "22µF"] * 20)]
    coils = [_offer(rng, f"L{i}", coil("L", 1, value=f"{10 + i % 10}µH")) for i in range(40)]
    runs = []
    plain = surface._Call._solve

    def counted(*a, **k):
        runs.append(1)
        return plain(*a, **k)

    with pytest.MonkeyPatch.context() as m:
        m.setattr(surface._Call, "_solve", counted)
        s = one({**BUCK, "min_output_capacitance": q(10, "uF")}, spec(limits={"area_mm2": 60}),
                {**with_coils(*coils), "mlcc": [*caps, CAPS[2]]})
    assert s["status"] in STATUS
    assert len(runs) <= 1 + 3 * 10
