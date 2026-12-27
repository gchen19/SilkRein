"""#696: ``triage_parts``' own search judged the first 20 keyword hits and named a best part
with no word about the rest, and an obsolete part with no stock could win unremarked.

All of it runs against a fake distributor; no live search is made."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.digikey import DigiKeyBackend, PartListing
from silkrein.parts.footprints.digikey_parametric import parse_filter_options
from silkrein.parts.footprints.mouser import MouserBackend
from silkrein.parts.footprints.triage import (
    AvailabilityFloor,
    PartRequirement,
    _check_availability,
    derive_search_keywords,
    parse_quantity,
    triage_parts,
)
from silkrein.parts.footprints.triage_search import MAX_SEARCH_CALLS

GBW = "Gain Bandwidth Product"
SPEC = {"part_class": "opamp", "priorities": ["price"], "constraints": [
    {"field": "gain_bandwidth_hz", "op": ">=", "value": 5, "unit": "MHz"}]}


def _part(i: int, price: float, gbw: str = "10MHz", **kw) -> PartListing:
    return PartListing(f"P{i}", f"P{i}-ND", "Acme", "op amp", unit_price=price, **{
        "quantity_available": 100, "product_status": "Active", **kw}, parameters={GBW: gbw})


class Shop:
    """A distributor with ``parts`` in relevance order that filters, sorts and pages."""

    def __init__(self, parts, *, options=True, refuse=()):
        self.parts, self.options, self.refuse, self.calls = parts, options, refuse, []

    def available(self):
        return True, "ok"

    def search_parts(self, keywords, *, limit=10, offset=None, filter_request=None, sort=None):
        self.calls.append({"offset": offset, "filter": filter_request, "sort": sort})
        for name, asked in (("sort", sort), ("filter", filter_request), ("offset", offset)):
            if asked and name in self.refuse:
                return [], {"error": f"{name} refused"}
        hits = self.parts
        if filter_request:
            [one] = filter_request["ParameterFilterRequest"]["ParameterFilters"]
            hits = [p for p in hits if p.parameters[GBW] in {v["Id"] for v in one["FilterValues"]}]
        if sort:
            assert sort in ({"Field": "Price", "SortOrder": "Ascending"},
                            {"Field": "QuantityAvailable", "SortOrder": "Descending"})
            hits = sorted(hits, key=lambda p: p.unit_price if sort["Field"] == "Price"
                          else -p.quantity_available)
        page = hits[offset or 0:][:limit]
        meta = {"total": len(hits), "returned": len(page)}
        if self.options:
            meta["filter_options"] = parse_filter_options({"FilterOptions": {
                "ParametricFilters": [{"ParameterId": 1, "ParameterName": GBW, "FilterValues": [
                    {"ValueId": v, "ValueName": v} for v in ("1MHz", "10MHz")]}]}})
        return page, meta


def _run(shop, spec=SPEC, **kw):
    res = triage_parts(spec, None, backend_factory=lambda s=shop: s, **kw)
    assert res["ok"], res
    return res


def _said(res, text):
    return [w for w in res.get("warnings", []) if text in w]


# 300 parts, dearest first: the cheapest is the last hit, and every third is too slow
CATALOGUE = [_part(i, 30 - i / 10, "1MHz" if i % 3 == 0 else "10MHz") for i in range(300)]


def test_the_constraint_and_the_first_priority_are_pushed_down():
    shop = Shop(CATALOGUE)
    res = _run(shop)
    assert res["best"]["mpn"] == "P299"
    assert shop.calls[0] == {"offset": None, "filter": None, "sort": None}
    assert all(c["filter"] and c["sort"] for c in shop.calls[1:])
    assert [c["offset"] for c in shop.calls[1:]] == [None, 20, 40]
    src = res["source"]
    assert src["parametric_pushdown"] == {"pushed": ["gain_bandwidth_hz"], "residual": []}
    assert (src["total"], src["returned"], src["keyword_total"]) == (200, 60, 300)
    assert src["calls"] == src["max_calls"] == MAX_SEARCH_CALLS == len(shop.calls)
    assert "price" in src["sorted_by"]
    [said] = _said(res, "best of 60 of 200")
    assert "4 of at most 4 search calls" in said


def test_a_filtered_search_read_to_its_end_is_not_warned_of():
    shop = Shop([_part(i, 1 + i, "10MHz" if i > 85 else "1MHz") for i in range(100)])
    res = _run(shop)
    assert res["best"]["mpn"] == "P86" and len(shop.calls) == 2
    assert res["source"]["total"] == res["source"]["returned"] == 14
    assert not _said(res, "best is the best of")


def test_a_search_that_fits_one_page_is_one_call():
    shop = Shop([_part(i, 1 + i) for i in range(5)], options=False)
    res = _run(shop)
    assert len(shop.calls) == 1 and not _said(res, "best is the best")


def test_another_first_priority_is_paged_in_the_distributors_order():
    shop = Shop(CATALOGUE, options=False)
    res = _run(shop, {**SPEC, "priorities": ["gain_bandwidth_hz"]})
    assert [c["offset"] for c in shop.calls] == [None, 20, 40, 60]
    assert not any(c["sort"] for c in shop.calls)
    assert _said(res, "best of 80 of 300") and "sorted_by" not in res["source"]
    assert _said(res, "not the ranking's")


def test_without_a_filter_the_sorted_pages_start_at_the_first():
    shop = Shop(CATALOGUE, options=False)
    res = _run(shop, {**SPEC, "priorities": ["stock"]})
    assert [c["offset"] for c in shop.calls] == [None, 0, 20, 40]
    assert "stock" in res["source"]["sorted_by"]


def test_mouser_is_only_paged():
    shop = Shop(CATALOGUE)
    res = _run(shop, source="mouser")
    assert [c["offset"] for c in shop.calls] == [None, 20, 40, 60]
    assert not any(c["sort"] or c["filter"] for c in shop.calls)
    assert _said(res, "best of 80 of 300")


@pytest.mark.parametrize(("refuse", "options", "read"), [
    (("sort",), False, 60), (("filter",), True, 60), (("offset",), False, 40)])
def test_a_refused_later_call_keeps_what_was_read(refuse, options, read):
    shop = Shop(CATALOGUE, options=options, refuse=refuse)
    res = _run(shop)
    assert _said(res, f"{refuse[0]} refused") and _said(res, f"best of {read} of 300")
    assert len(shop.calls) <= MAX_SEARCH_CALLS


@pytest.mark.parametrize(("source", "shop", "names_the_field"), [
    ("digikey", {"options": False}, True), ("digikey", {"refuse": ("filter",)}, True),
    ("mouser", {}, False)])
def test_without_a_filter_the_warning_does_not_advise_a_constraint(source, shop, names_the_field):
    """#886: a live DigiKey reply listed no parameter, so no constraint was sent, and the
    warning said to constrain more."""
    [said] = _said(_run(Shop(CATALOGUE, **shop), source=source), "best is the best of")
    assert "No filter was in force" in said and "Constrain more" not in said
    assert ("gain_bandwidth_hz only judged" in said) is names_the_field


def test_with_a_filter_the_warning_advises_a_constraint():
    [said] = _said(_run(Shop(CATALOGUE)), "best is the best of")
    assert "Constrain more" in said and "No filter" not in said


def test_a_filter_that_the_distributor_ignores_is_named():
    shop = Shop(CATALOGUE)
    real = shop.search_parts

    def deaf(keywords, *, filter_request=None, **ask):
        return real(keywords, **ask)

    shop.search_parts = deaf
    assert _said(_run(shop), "may have ignored them")


def test_the_result_lists_the_best_limit_and_counts_all():
    res = _run(Shop(CATALOGUE), limit=10)
    assert len(res["ranked"]) == len(res["meets"]) == 10
    assert res["counts"]["candidates"] == res["source"]["judged"] > 10
    assert res["source"]["listed"]["ranked"] == 10
    given = triage_parts(SPEC, [p.to_dict() for p in CATALOGUE], limit=10)
    assert len(given["ranked"]) == 200, "a caller's own candidates are all listed"


# --- the winner's lifecycle and stock ---------------------------------------

DEAD = _part(1, 0.1, product_status="Obsolete", quantity_available=0).to_dict()
LIVE = _part(2, 0.5).to_dict()


def test_an_obsolete_winner_without_stock_is_named():
    res = triage_parts(SPEC, [DEAD, LIVE])
    assert res["best"]["mpn"] == "P1"
    [said] = _said(res, "P1 ranks first")
    assert "Obsolete" in said and "none is in stock" in said and said.endswith("P2")


@pytest.mark.parametrize(("change", "named"), [
    ({"product_status": "End of Life"}, True), ({"quantity_available": 0}, True),
    ({"product_status": "Not Recommended for New Designs"}, True),
    ({"product_status": ""}, False), ({"quantity_available": None}, False), ({}, False)])
def test_what_is_named(change, named):
    res = triage_parts(SPEC, [{**LIVE, **change}])
    assert bool(_said(res, "ranks first, but")) is named


def test_a_build_does_not_hide_the_lifecycle():
    old = {**LIVE, "product_status": "Obsolete"}
    res = triage_parts({**SPEC, "build": {"boards": 5, "qty_per_board": 1}}, [old])
    assert _said(res, "Obsolete")


def test_a_stated_floor_judges_instead():
    res = triage_parts({**SPEC, "availability": {"min_stock": 1}}, [DEAD, LIVE])
    assert res["best"]["mpn"] == "P2" and not _said(res, "ranks first, but")


# --- words and units ---------------------------------------------------------

@pytest.mark.parametrize(("status", "judged"), [
    ("Not Recommended for New Designs", "marginal"), ("New Product", "meets"),
    ("New at Mouser", "meets"), ("End of Life", "fails"), ("EOL", "fails"),
    ("Obsolete", "fails"), ("Restricted Availability", "marginal")])
def test_mouser_lifecycle_wordings(status, judged):
    chk = _check_availability(AvailabilityFloor(), {
        "quantity_available": 5, "product_status": status})[1]
    assert chk.status == judged
    assert ("unrecognized" in chk.note) is (status == "Restricted Availability")
    if "Recommended" in status:
        chk = _check_availability(AvailabilityFloor(lifecycle="active_or_nrnd"), {
            "quantity_available": 5, "product_status": status})[1]
        assert chk.status == "meets"


def test_femto():
    q = parse_quantity("200 fA")
    assert q.unit == "A" and q.value == pytest.approx(200e-15)
    assert parse_quantity("2 fF").value == pytest.approx(2e-15)
    assert parse_quantity("2 F").value == 2


@pytest.mark.parametrize(("constraints", "said"), [
    ([], False), ([("rail_to_rail_output", True)], True), ([("rail_to_rail_output", False)], False),
    ([("rail_to_rail_output", True), ("rail_to_rail_input", True)], True)])
def test_rail_to_rail_is_searched_for_only_when_asked(constraints, said):
    kw = derive_search_keywords(PartRequirement.from_dict({"part_class": "opamp", "constraints": [
        {"field": f, "op": "==", "value": v} for f, v in constraints]}))
    assert kw.count("rail-to-rail") == int(said) and "op amp" in kw


# --- what goes over the wire -------------------------------------------------

def test_digikey_posts_offset_and_sort(monkeypatch, tmp_path):
    sent = []
    be = DigiKeyBackend(client_id="x", client_secret="y", token_cache_path=tmp_path / "t.json")
    monkeypatch.setattr(be, "_api_headers", dict)
    monkeypatch.setattr("silkrein.parts.footprints.digikey._http_post_json",
                        lambda _url, body, _h: sent.append(body) or {"Products": []})
    sort = {"Field": "Price", "SortOrder": "Ascending"}
    be.search_parts("op amp", limit=20, offset=40, sort=sort)
    assert sent == [{"Keywords": "op amp", "Limit": 20, "Offset": 40, "SortOptions": sort}]


def test_mouser_posts_the_starting_record(monkeypatch):
    sent = []
    be = MouserBackend(api_key="k")
    monkeypatch.setattr(be, "_acquire", lambda: None)
    monkeypatch.setattr("silkrein.parts.footprints.mouser._http_post_json",
                        lambda _url, body: sent.append(body) or {"SearchResults": {}})
    be.search_parts("op amp", limit=20, offset=40)
    be.search_parts("op amp", limit=20)
    assert [b["SearchByKeywordRequest"]["startingRecord"] for b in sent] == [40, 0]
