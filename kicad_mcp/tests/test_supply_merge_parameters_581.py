"""#581: a second vendor's listing cannot hide a value that fails the spec, and
vendors that disagree are named and judged on the least favourable value."""
from __future__ import annotations

import itertools

import pytest
from silkroute.parts.footprints.alternates import find_alternates
from silkroute.parts.footprints.digikey import PartListing, _parse_part_listings
from silkroute.parts.footprints.digikey_parametric import parse_filter_options
from silkroute.parts.footprints.mouser import MouserPartListing
from silkroute.parts.footprints.supply import (
    DEFAULT_SUPPLY_ORDER,
    _DigiKeySearchBackend,
    _merge_candidates,
    find_parts_all,
)
from silkroute.parts.footprints.supply_backends import SupplyQuery
from silkroute.parts.footprints.triage import extract_fields, triage_parts

NEED_3A = {"field": "output_current", "op": ">=", "value": 3, "unit": "A"}
SPEC = {"part_class": "buck", "constraints": [NEED_3A]}


def _row(source: str, price: float, params: dict, *, stock: int = 100,
         status: str = "Active", **extra) -> dict:
    return {"mpn": "BUCK-1", "source": source, "unit_price": price, "currency": "USD",
            "quantity_available": stock, "product_status": status,
            "price_breaks": [{"qty": 1, "unit_price": price}],
            "minimum_order_quantity": 1, "parameters": params, **extra}


def _merged(*rows: dict) -> dict:
    (cand,) = _merge_candidates(list(rows), DEFAULT_SUPPLY_ORDER)
    return cand


def _check(res: dict, field: str) -> dict:
    (entry,) = res["meets"] + res["marginal"] + res["fails"]
    return next(c for c in entry["evaluation"]["checks"] if c["field"] == field)


HALF_AMP = _row("digikey", 1.00, {"Current - Output": "500mA"})
SPARSE = _row("mouser", 0.50, {"Packaging": "Reel"})
THREE_AMP = _row("mouser", 0.50, {"Current - Output": "3A"})


@pytest.mark.parametrize("rows", [
    [HALF_AMP], *itertools.permutations([HALF_AMP, SPARSE])])
def test_a_sparse_listing_does_not_hide_a_failing_value(rows):
    cand = _merged(*rows)
    res = triage_parts(SPEC, [cand])
    assert (res["counts"]["fails"], res["best"]) == (1, None)
    if len(rows) > 1:
        assert cand["unit_price"] == 0.50          # the price is still the best offer's
        assert cand["parameter_sources"] == {"Packaging": ["mouser"],
                                             "Current - Output": ["digikey"]}
        assert "parameter_conflicts" not in cand


@pytest.mark.parametrize("rows", list(itertools.permutations([HALF_AMP, THREE_AMP])))
def test_vendors_that_disagree_are_named_and_the_worse_value_is_judged(rows):
    cand = _merged(*rows)
    (conflict,) = cand["parameter_conflicts"]
    assert conflict["parameter"] == "Current - Output"
    assert {v["source"]: v["value"] for v in conflict["values"]} == {
        "digikey": "500mA", "mouser": "3A"}
    assert isinstance(cand["parameters"]["Current - Output"], str)   # still a flat map
    res = triage_parts(SPEC, [cand])
    chk = _check(res, "output_current")
    assert chk["status"] == "fails"
    assert "vendors differ: " in chk["note"]
    assert "digikey 500mA" in chk["note"]
    assert "mouser 3A" in chk["note"]
    differ = res["fails"][0]["field_sources"]["output_current"]["vendors_differ"]
    assert {v["source"] for v in differ} == {"digikey", "mouser"}


def test_the_worse_value_depends_on_what_is_asked():
    cand = _merged(HALF_AMP, THREE_AMP)
    cap = {**SPEC, "constraints": [{**NEED_3A, "op": "<=", "value": 1}]}
    assert _check(triage_parts(cap, [cand]), "output_current")["status"] == "fails"
    # two constraints on one field: each is judged on its own worst value
    both = {**SPEC, "constraints": [NEED_3A, *cap["constraints"]]}
    checks = triage_parts(both, [cand])["fails"][0]["evaluation"]["checks"]
    assert [c["status"] for c in checks] == ["fails", "fails"]
    # unconstrained: more current is better, so the smaller is assumed
    assert extract_fields("buck", cand)["output_current"].value == pytest.approx(0.5)


@pytest.mark.parametrize("name,a,b", [
    ("Current - Output", "500mA", "0.5 A"),
    ("Voltage - Supply", "1.8V ~ 5.5V", "1.8 V ~ 5.5 V"),
    ("Interface", "SPI, I2C", "i2c,SPI"),
    ("Frequency - Switching", "1MHZ", "1000 kHz"),
    ("Voltage Dropout (Max)", "300mV @ 500mA", "0.3V @ 0.5A"),
    ("Package / Case", "SC-74A, SOT-753", "SOT-23-5"),
    ("Supplier Device Package", "12-WQFN (3x2)", "WQFN-12-EP(2x3)"),
    ("Packaging", "Reel", "Cut Tape"),                      # of the offer, not the part
])
def test_the_same_value_spelled_differently_is_no_conflict(name, a, b):
    cand = _merged(_row("digikey", 1, {name: a}), _row("mouser", 2, {name: b}))
    assert "parameter_conflicts" not in cand


@pytest.mark.parametrize("digikey_is_cheaper", [True, False])
@pytest.mark.parametrize("wrong,part_class,field,name,right,target", [
    ("10 MOhms", "resistor", "resistance", "Resistance", "10 mOhms", (0.01, "ohm")),
    ("10UF", "mlcc", "capacitance", "Capacitance", "10uF", (22e-6, "F")),
])
def test_a_prefix_in_another_letter_case_is_another_value(
        digikey_is_cheaper, wrong, part_class, field, name, right, target):
    cand = _merged(_row("digikey", 1 if digikey_is_cheaper else 3, {name: wrong}),
                   _row("mouser", 2, {name: right}))
    assert [c["parameter"] for c in cand["parameter_conflicts"]] == [name]
    spec = {"part_class": part_class, "constraints": [
        {"field": field, "op": "==", "value": target[0], "unit": target[1]}]}
    assert triage_parts(spec, [cand])["counts"]["fails"] == 1


def test_a_value_at_another_condition_is_a_conflict():
    cand = _merged(_row("digikey", 1, {"Voltage Dropout (Max)": "0.3V @ 100mA"}),
                   _row("mouser", 2, {"Voltage Dropout (Max)": "0.3V @ 500mA"}))
    assert cand["parameter_conflicts"][0]["parameter"] == "Voltage Dropout (Max)"


def test_a_vendor_that_spells_a_package_we_cannot_size_does_not_veto_it():
    cand = _merged(_row("digikey", 1, {"Supplier Device Package": "8-SOIC"}),
                   _row("lcsc", 2, {"Package / Case": "SOP-8"}))
    spec = {"part_class": "buck", "constraints": [
        {"field": "package", "op": "enum", "value": ["SOIC-8"]}]}
    assert triage_parts(spec, [cand])["counts"]["meets"] == 1


def test_two_known_packages_are_judged_on_the_larger():
    cand = _merged(_row("digikey", 1, {"Supplier Device Package": "SOT-23-5"}),
                   _row("mouser", 2, {"Supplier Device Package": "8-SOIC"}))
    res = triage_parts({"part_class": "buck", "package_ceiling": "SOT-23-5"}, [cand])
    chk = _check(res, "package")
    assert chk["status"] == "fails"
    assert "vendors differ: digikey SOT-23-5, mouser 8-SOIC" in chk["note"]


@pytest.mark.parametrize("ends", list(itertools.permutations(
    [("digikey", "1.8V", "5.5V"), ("mouser", "2.7V", "5.5V")])))
def test_supply_spans_that_differ_are_judged_on_the_narrower(ends):
    rows = [_row(s, 1, {"Voltage - Supply Span (Min)": lo, "Voltage - Supply Span (Max)": hi})
            for s, lo, hi in ends]
    spec = {"part_class": "opamp", "constraints": [
        {"field": "supply_voltage_v", "op": "==", "value": 2.0, "unit": "V"}]}
    assert triage_parts(spec, [_merged(*rows)])["counts"]["fails"] == 1


def _span(source: str, low: str | None, high: str | None) -> dict:
    ends = {"Voltage - Supply Span (Min)": low, "Voltage - Supply Span (Max)": high}
    return _row(source, 1, {k: v for k, v in ends.items() if v})


AT_3V3 = {"part_class": "opamp", "constraints": [
    {"field": "supply_voltage_v", "op": "==", "value": 3.3, "unit": "V"}]}


@pytest.mark.parametrize("flip", [False, True])
def test_only_spans_a_vendor_states_are_shown(flip):
    rows = [_span("digikey", "1.8V", "3.6V"), _span("mouser", "4.5V", "36V")]
    res = triage_parts(AT_3V3, [_merged(*(rows[::-1] if flip else rows))])
    assert _check(res, "supply_voltage_v")["status"] == "fails"
    differ = res["fails"][0]["field_sources"]["supply_voltage_v"]["vendors_differ"]
    assert {(v["source"], v["value"]) for v in differ} == {
        ("digikey", "1.8V ~ 3.6V"), ("mouser", "4.5V ~ 36V")}


@pytest.mark.parametrize("second,status", [
    (_span("mouser", "2.7V", None), "meets"),
    (_span("mouser", "4.5V", None), "fails"),       # its one half rules 3.3 V out
    (_span("mouser", None, "3V"), "fails"),
])
def test_a_half_that_one_vendor_leaves_out_comes_from_the_other(second, status):
    cand = _merged(_span("digikey", "1.8V", "5.5V"), second)
    assert _check(triage_parts(AT_3V3, [cand]), "supply_voltage_v")["status"] == status
    halves = _merged(_span("digikey", "1.8V", None), _span("mouser", None, "5.5V"))
    assert _check(triage_parts(AT_3V3, [halves]), "supply_voltage_v")["status"] == "meets"


def test_an_obsolete_part_stays_obsolete_beside_a_silent_or_active_vendor():
    spec = {"part_class": "buck", "availability": {"min_stock": 1, "lifecycle": "active"}}
    gone = _row("digikey", 1.0, {}, status="Obsolete")
    for other in ("", "Active"):
        cand = _merged(gone, _row("mouser", 0.5, {}, status=other))
        res = triage_parts(spec, [cand])
        assert res["counts"]["fails"] == 1
        note = _check(res, "lifecycle")["note"]
        assert ("digikey Obsolete" in note) == bool(other)
    # one shop dropping the line, or calling it new, says nothing about the part
    for shop in ("Discontinued at Digi-Key", "New at Mouser", ""):
        cand = _merged(_row("digikey", 1.0, {}, status=shop), _row("mouser", 0.5, {}))
        assert cand["product_status"] == "Active"


def test_offers_carry_their_own_terms_and_stock_is_totalled():
    cand = _merged(
        _row("digikey", 1.0, {}, stock=300, packaging="Cut Tape (CT)", lead_time="20 weeks"),
        {**_row("mouser", 0.5, {}, stock=200, packaging="Reel", lead_time="70 Days"),
         "minimum_order_quantity": 3000,
         "price_breaks": [{"qty": 3000, "unit_price": 0.5}]})
    offers = {o["source"]: o for o in cand["vendor_offers"]}
    assert offers["mouser"]["minimum_order_quantity"] == 3000
    assert offers["mouser"]["price_breaks"] == [{"qty": 3000, "unit_price": 0.5}]
    assert offers["digikey"]["price_breaks"] == [{"qty": 1, "unit_price": 1.0}]
    assert [offers[s]["lead_time"] for s in ("digikey", "mouser")] == ["20 weeks", "70 Days"]
    assert [offers[s]["packaging"] for s in ("digikey", "mouser")] == ["Cut Tape (CT)", "Reel"]
    assert (cand["stock_total"], cand["stock_largest_source"]) == (500, 300)


def test_digikey_listing_reads_packaging_and_lead_time():
    (listing,) = _parse_part_listings({"Products": [{
        "ManufacturerProductNumber": "BUCK-1", "ManufacturerLeadWeeks": "20",
        "ProductVariations": [{"DigiKeyProductNumber": "B-ND",
                               "PackageType": {"Id": 2, "Name": "Cut Tape (CT)"}}]}]})
    assert (listing.packaging, listing.lead_time) == ("Cut Tape (CT)", "20 weeks")
    (bare,) = _parse_part_listings({"Products": [{"ManufacturerProductNumber": "B"}]})
    assert (bare.packaging, bare.lead_time) == ("", "")


# -- through the search -------------------------------------------------------

class _DigiKey:
    """Offers one 0.5 A part and a board that states no current. Asked for 3 A, it
    returns only ``good``."""

    good: tuple = ()

    def available(self):
        return True, "ok"

    def search_parts(self, keywords, *, limit=10, manufacturer=None, filter_request=None):
        options = parse_filter_options({"FilterOptions": {"ParametricFilters": [
            {"ParameterId": 1, "ParameterName": "Current - Output", "FilterValues": [
                {"ValueId": "a", "ValueName": "500mA"}, {"ValueId": "b", "ValueName": "3A"}]}]}})
        part = PartListing("BUCK-1", "B-ND", "Acme", "buck", unit_price=1.0,
                           quantity_available=100, product_status="Active",
                           parameters={"Current - Output": "500mA"})
        board = PartListing("EVALBOARD", "E-ND", "Acme", "buck", unit_price=0.1,
                            quantity_available=100, product_status="Active",
                            parameters={"Mounting Type": "SMD"})
        return (list(self.good) if filter_request else [board, part],
                {"total": 1, "filter_options": options})


class _Mouser(_DigiKey):
    def search_parts(self, keywords, *, limit=10, manufacturer=None):
        return [MouserPartListing("BUCK-1", "595-B", "Acme", "buck", unit_price=0.5,
                                  quantity_available=100, product_status="Active",
                                  parameters={"Packaging": "Reel"})], {"total": 1}


def test_a_part_digikey_filtered_out_does_not_return_through_mouser():
    vendors = {"digikey": _DigiKey(), "mouser": _Mouser()}
    res = find_parts_all("buck", sources=["digikey", "mouser"], part_class="buck",
                         filters=[NEED_3A], backend_factory=vendors.__getitem__)
    assert res["sources"]["digikey"]["filtered"] == "server"
    assert res["candidates"] == []
    assert res["filters"]["dropped"] == 1
    found, _ = _DigiKeySearchBackend(_DigiKey()).search(SupplyQuery("buck"))
    assert [c["mpn"] for c in found] == ["EVALBOARD", "BUCK-1"]


def test_what_digikey_filtered_out_does_not_return_by_itself():
    shop = _DigiKey()
    shop.good = tuple(PartListing(f"GOOD{i}", f"G{i}-ND", "Acme", "buck", unit_price=1.0,
                                  quantity_available=100, product_status="Active",
                                  parameters={"Current - Output": "3A"}) for i in range(2))
    res = find_parts_all("buck", sources=["digikey"], part_class="buck", limit=2,
                         filters=[NEED_3A], backend_factory=lambda _: shop)
    assert [c["mpn"] for c in res["candidates"]] == ["GOOD0", "GOOD1"]
    assert res["count"] == res["sources"]["digikey"]["returned"] == 2


# -- alternates ---------------------------------------------------------------

@pytest.mark.parametrize("rows", list(itertools.permutations([HALF_AMP, THREE_AMP])))
def test_alternates_judge_the_worse_value_on_either_side(rows):
    plain = {**_row("digikey", 1, {"Current - Output": "3A"}), "mpn": "OTHER"}
    merged = _merged(*rows)
    for original, cand in ((plain, merged), (merged, {**plain, "parameters": {
            "Current - Output": "1A"}})):
        (row,) = find_alternates(original, [cand], part_class="buck")["alternates"]
        (chk,) = row["parameters"]["checks"]
        assert chk["status"] == "fails"
        assert "mouser 3A" in chk["note"]
