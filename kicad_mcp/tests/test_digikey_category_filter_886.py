"""#886: no constraint of a triage reached DigiKey. Its reply to a plain keyword search lists
the makers alone; the parameters come only with a search inside one category (seen live).

The fake below answers as the live service did, field names and nesting included. Its parts,
makers and values are made up; no live search is made."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints import supply_backends
from silkrein.parts.footprints.digikey import DigiKeyBackend
from silkrein.parts.footprints.digikey_parametric import (
    build_filter_request,
    hit_categories,
    parse_filter_options,
)
from silkrein.parts.footprints.supply import (
    _DigiKeySearchBackend,
    _register_default_supply_backends,
    find_parts_all,
)
from silkrein.parts.footprints.triage import (
    PartRequirement,
    evaluate_candidate,
    triage_parts,
)
from silkrein.parts.footprints.triage_search import MAX_SEARCH_CALLS

from tests._digikey_payloads import category_path, filter_options, product

DROPOUT, CURRENT = "Voltage Dropout (Max)", "Current - Output"
LINEAR = category_path((1, "Integrated Circuits"), (2, "Power Management"), (3, "Linear"))
BOARDS = category_path((8, "Development Boards"), (9, "Evaluation Boards"))
DROPOUTS, CURRENTS = ["-", "0.2V @ 1A", "1.2V @ 500mA"], ["150mA", "1A"]
OPTIONS = filter_options(3, {DROPOUT: (61, DROPOUTS), CURRENT: (62, CURRENTS)})
ASKED = [{"field": "dropout_voltage", "op": "<=", "value": 300, "unit": "mV"},
         {"field": "output_current", "op": ">=", "value": 500, "unit": "mA"}]
SPEC = {"part_class": "ldo", "constraints": ASKED, "priorities": ["price"]}


def _ldo(mpn, dropout, current, price=1.0, category=LINEAR):
    return {**product(mpn, {DROPOUT: dropout, CURRENT: current}, price=price),
            "Category": category}


#: 60 poor parts come first by relevance, and the five that fit come last
PARTS = [*(_ldo(f"POOR{i}", "1.2V @ 500mA", "1A", 0.1) for i in range(60)),
         *(_ldo(f"FIT{i}", "0.2V @ 1A", "1A", 5 - i) for i in range(5))]


class Refused(OSError):
    def __str__(self):
        return f"{self.args[0]} refused"


class DigiKey:
    """Lists parameters only inside a category; filters, sorts and pages."""

    def __init__(self, monkeypatch, tmp_path, parts=PARTS, refuse="", deaf=False):
        self.parts, self.refuse, self.deaf, self.sent = parts, refuse, deaf, []
        self.backend = DigiKeyBackend(client_id="synthetic-id", client_secret="synthetic-secret",
                                      token_cache_path=tmp_path / "token.json")
        monkeypatch.setattr(self.backend, "_get_token", lambda: "synthetic-token")
        monkeypatch.setattr("silkrein.parts.footprints.digikey._http_post_json", self._post)

    def _post(self, _url, body, _headers):
        self.sent.append(body)
        asked = body.get("FilterOptionsRequest") or {}
        if self.refuse in asked:
            raise Refused(self.refuse)
        narrow = asked.get("ParameterFilterRequest") or {}
        ids = [c["Id"] for c in asked.get("CategoryFilter") or [narrow.get("CategoryFilter")] if c]
        hits = [p for p in self.parts
                if not ids or hit_categories({"Products": [p]})[0]["id"] in ids]
        for f in [] if self.deaf else narrow.get("ParameterFilters") or []:
            name, texts = {61: (DROPOUT, DROPOUTS), 62: (CURRENT, CURRENTS)}[f["ParameterId"]]
            keep = {texts[int(v["Id"].split("-")[1])] for v in f["FilterValues"]}
            hits = [p for p in hits if {x["ParameterText"]: x["ValueText"]
                                        for x in p["Parameters"]}[name] in keep]
        if body.get("SortOptions"):
            hits = sorted(hits, key=lambda p: p["UnitPrice"])
        return {"Products": hits[body["Offset"]:][:body["Limit"]], "ProductsCount": len(hits),
                "ExactMatches": [], "FilterOptions": {
                    "Manufacturers": [{"Id": 1, "Value": "Example", "ProductCount": 1}],
                    **(OPTIONS if ids else {})}}


@pytest.fixture
def shop(monkeypatch, tmp_path):
    return lambda **kw: DigiKey(monkeypatch, tmp_path, **kw)


def _triage(shop, **kw):
    res = triage_parts(SPEC, None, backend_factory=lambda: shop.backend, limit=20, **kw)
    assert res["ok"], res
    return res


def _said(res, text):
    return [w for w in res.get("warnings", []) if text in w]


def test_the_constraints_reach_digikey(shop):
    shop = shop()
    res = _triage(shop)
    assert res["best"]["mpn"] == "FIT4", "it is hit 65 by relevance"
    first, inside, filtered = shop.sent
    assert "FilterOptionsRequest" not in first
    assert inside["FilterOptionsRequest"] == {"CategoryFilter": [{"Id": "3"}]}
    assert inside["Limit"] == 1, "only its parameters are read"
    assert filtered["FilterOptionsRequest"] == {"ParameterFilterRequest": {
        "CategoryFilter": {"Id": "3"}, "ParameterFilters": [
            {"ParameterId": 61, "FilterValues": [{"Id": "61-0"}, {"Id": "61-1"}]},
            {"ParameterId": 62, "FilterValues": [{"Id": "62-1"}]}]}}
    src = res["source"]
    assert src["parametric_pushdown"] == {
        "pushed": ["dropout_voltage", "output_current"], "residual": []}
    assert (src["keyword_total"], src["total"], src["returned"], src["calls"]) == (65, 5, 5, 3)
    assert src["category"] == {"name": "Linear", "total": 65, "first_hits": 20, "of": 20}
    assert not _said(res, "best is the best of") and not _said(res, "one category only")


def test_the_calls_stay_within_their_number(shop):
    shop = shop(parts=[_ldo(f"FIT{i}", "0.2V @ 1A", "1A") for i in range(200)]
                + [_ldo("POOR", "1.2V @ 500mA", "150mA")])
    res = _triage(shop)
    assert len(shop.sent) == res["source"]["calls"] == MAX_SEARCH_CALLS
    assert _said(res, "best of 40 of 200")


def test_hits_of_another_category_are_named_and_still_judged(shop):
    res = _triage(shop(parts=[_ldo("BOARD", "0.2V @ 1A", "1A", 0.01, BOARDS), *PARTS]))
    [said] = _said(res, "one category only")
    assert "'Linear'" in said and "19 of the first 20" in said
    assert res["best"]["mpn"] == "BOARD"


def test_a_filter_ignored_inside_the_category_is_named(shop):
    """The category alone leaves fewer listings than the keywords, which hides nothing."""
    boards = [_ldo(f"B{i}", "-", "1A", 1, BOARDS) for i in range(30)]
    res = _triage(shop(parts=[*PARTS, *boards], deaf=True))
    assert _said(res, "as many listings as the category alone")


@pytest.mark.parametrize("refuse", ["CategoryFilter", "ParameterFilterRequest"])
def test_a_refused_call_keeps_the_keyword_hits(shop, refuse):
    res = _triage(shop(refuse=refuse))
    assert _said(res, f"{refuse} refused") and _said(res, "No filter was in force")
    assert res["source"]["parametric_pushdown"]["pushed"] == []
    assert "category" not in res["source"] and res["source"]["judged"] > 20


def test_a_refused_category_call_does_not_end_the_sort(shop):
    """That call has no sort, so DigiKey did not refuse one."""
    shop = shop(refuse="CategoryFilter")
    res = _triage(shop)
    assert "price" in res["source"]["sorted_by"] and shop.sent[-1]["SortOptions"]


def test_without_constraints_the_warning_advises_one(shop):
    """DigiKey would be sent it."""
    res = triage_parts({**SPEC, "constraints": []}, None,
                       backend_factory=lambda: shop().backend, limit=10)
    [said] = _said(res, "best is the best of")
    assert "Constrain more" in said and "No filter was in force" not in said


def _find_all(shop):
    supply_backends.register_supply_backend(
        "digikey", lambda _factories: _DigiKeySearchBackend(shop.backend))
    try:
        return find_parts_all("ldo", sources=["digikey"], part_class="ldo", filters=ASKED,
                              limit=20)
    finally:
        _register_default_supply_backends()


def test_find_parts_all_keeps_a_fitting_hit_of_another_category(shop):
    boards = [_ldo("BOARD", "0.2V @ 1A", "1A", 0.01, BOARDS),
              _ldo("POORBOARD", "1.2V @ 500mA", "1A", 0.01, BOARDS)]
    res = _find_all(shop(parts=[*boards, *PARTS]))
    assert {c["mpn"] for c in res["candidates"]} == {"BOARD", *(f"FIT{i}" for i in range(5))}
    assert res["filters"]["dropped"] == 1, "the poor board is judged, and counted"
    assert "category_id" not in res["candidates"][0]


def test_find_parts_all_filters_in_the_same_way(shop):
    res = _find_all(shop())
    src = res["sources"]["digikey"]
    assert src["filtered"] == "server" and src["category"]["name"] == "Linear"
    assert {c["mpn"] for c in res["candidates"]} == {f"FIT{i}" for i in range(5)}
    src = _find_all(shop(refuse="CategoryFilter"))["sources"]["digikey"]
    assert src["filtered"] == "client" and "refused" in src["problem"]


@pytest.mark.parametrize(("products", "ids"), [
    ([{"Category": LINEAR}, {"Category": BOARDS}, {"Category": LINEAR}], [("3", 2), ("9", 1)]),
    ([{"Category": None}, {"Category": "Linear"}, {}, None, {"Category": {"Name": "x"}}], []),
    ([{"Category": {"CategoryId": 4, "Name": "x", "ChildCategories": None}}], [("4", 1)])])
def test_the_last_category_of_a_product(products, ids):
    assert [(c["id"], c["hits"]) for c in hit_categories({"Products": products})] == ids


# --- the filter keeps every part that a triage keeps -------------------------

def _values_sent(part_class, options, constraints, operating_point=None):
    """``(values asked for, by parameter; fields pushed; fields left)``"""
    req = PartRequirement.from_dict({"part_class": part_class, "constraints": constraints,
                                     **({"operating_point": operating_point}
                                        if operating_point else {})})
    request, pushed, left = build_filter_request(
        part_class, req.constraints,
        parse_filter_options({"FilterOptions": filter_options(3, options)}), req.operating_point)
    filters = request["ParameterFilterRequest"]["ParameterFilters"] if request else []
    texts = dict(options.values())
    assert len({f["ParameterId"] for f in filters}) == len(filters), "one filter a parameter"
    return {f["ParameterId"]: [texts[f["ParameterId"]][int(v["Id"].split("-")[1])]
                               for v in f["FilterValues"]] for f in filters}, pushed, left


def test_a_value_given_at_a_harder_load_is_not_filtered_out():
    """1.2 V at 1 A says nothing against a part that is to give 0.5 A. Judged without the
    other constraint it failed, and DigiKey would have left the part out."""
    values = ["0.2V @ 1A", "1.2V @ 1A", "1.2V @ 500mA", "1.2V @ 100mA"]
    sent, pushed, _ = _values_sent("ldo", {DROPOUT: (61, values), CURRENT: (62, CURRENTS)}, ASKED)
    assert sent[61] == ["0.2V @ 1A", "1.2V @ 1A"] and pushed == [c["field"] for c in ASKED]
    sent, _, _ = _values_sent("ldo", {DROPOUT: (61, values)}, ASKED[:1])
    assert sent[61] == ["0.2V @ 1A"], "with no load stated"
    sent, _, _ = _values_sent("ldo", {DROPOUT: (61, values)}, ASKED[:1],
                              {"load_current": {"value": 0.5, "unit": "A"}})
    assert sent[61] == ["0.2V @ 1A", "1.2V @ 1A"], "the operating point counts too"


def test_two_fields_of_one_parameter_are_one_filter():
    spans = ["1V ~ 5.5V", "3V ~ 5.5V", "1V ~ 20V", "3V ~ 20V"]
    asked = [{"field": "input_voltage_min", "op": "<=", "value": 1.8, "unit": "V"},
             {"field": "input_voltage_max", "op": ">=", "value": 12, "unit": "V"}]
    sent, pushed, left = _values_sent("load_switch", {"Voltage - Load": (5, spans)}, asked)
    assert sent == {5: ["1V ~ 20V"]}
    assert pushed == ["input_voltage_min", "input_voltage_max"] and not left


def test_two_limits_on_one_field_are_one_filter():
    asked = [{"field": "output_current", "op": ">=", "value": 500, "unit": "mA"},
             {"field": "output_current", "op": "<=", "value": 2, "unit": "A"}]
    sent, pushed, _ = _values_sent("ldo", {CURRENT: (62, ["150mA", "1A", "5A"])}, asked)
    assert sent == {62: ["1A"]} and pushed == ["output_current"]


@pytest.mark.parametrize("rail", [3.3, -5])
def test_no_part_that_a_triage_keeps_is_filtered_out(rail):
    """Every combination of the values, fixed and adjustable, against what is sent."""
    def high(low):
        return "-37V" if low.startswith("-") else "5V"

    volts = ["0.8V", "1.8V", "3.3V", "5V", "-1.2V", "-5V", "-12V"]
    drops = ["-", "0.2V @ 1A", "0.6V @ 1A", "0.6V @ 500mA", "0.6V @ 1A, 3.3V", "0.6V @ 100mA"]
    amps = ["-", "150mA", "480mA", "1A"]
    options = {"Voltage - Output (Min/Fixed)": (60, volts), DROPOUT: (61, drops),
               CURRENT: (62, amps)}
    asked = [*ASKED, {"field": "output_voltage", "op": "==", "value": rail, "unit": "V"}]
    for point in (None, {"output_voltage": {"value": rail, "unit": "V"}}):
        sent, pushed, _ = _values_sent("ldo", options, asked, point)
        assert len(pushed) == 3
        # "-5V" may be the low end of a part that also gives 3.3 V, so it is asked for too
        assert set(volts) - set(sent[60]) == (
            {"5V"} if rail > 0 else {"0.8V", "1.8V", "3.3V", "5V"})
        req = PartRequirement.from_dict({"part_class": "ldo", "constraints": asked,
                                         **({"operating_point": point} if point else {})})
        lost = [(v, d, a, kind) for v in volts for d in drops for a in amps
                for kind in ({"Output Type": "Fixed"},
                             {"Output Type": "Adjustable", "Voltage - Output (Max)": high(v)})
                if not (v in sent[60] and d in sent[61] and a in sent[62])
                and evaluate_candidate(req, {"mpn": "?", "parameters": {
                    "Voltage - Output (Min/Fixed)": v, DROPOUT: d, CURRENT: a,
                    **kind}}).status != "fails"]
        assert not lost


def test_a_field_that_no_parameter_gives_costs_no_call(shop):
    shop = shop(parts=PARTS[:5])
    res = triage_parts({"part_class": "ldo", "constraints": [
        {"field": "power_loss", "op": "<=", "value": 1, "unit": "W"}]}, None,
        backend_factory=lambda: shop.backend, limit=20)
    assert res["ok"] and len(shop.sent) == 1
    assert res["source"]["parametric_pushdown"] == {"pushed": [], "residual": ["power_loss"]}
