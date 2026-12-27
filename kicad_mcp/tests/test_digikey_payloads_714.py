"""#714: DigiKey's response shape, read by the real parser for every ``triage_parts`` class,
and the search request the code sends.

The payloads are SYNTHETIC (``_digikey_payloads``). The tests on captured responses are
skipped in the public repository, so these are the ones that fail in CI when a parameter
name is changed in the code. **No test here proves that DigiKey uses a name today**, in a
response or in a request: only a live check, with a key, can."""
from __future__ import annotations

from dataclasses import replace

import pytest
from silkrein.parts.footprints import supply_backends, triage_attributes
from silkrein.parts.footprints.digikey import DigiKeyBackend, _parse_part_listings
from silkrein.parts.footprints.supply import (
    _DigiKeySearchBackend,
    _register_default_supply_backends,
    find_parts_all,
)
from silkrein.parts.footprints.triage import (
    CLASS_ATTRIBUTE_MAPS,
    Quantity,
    extract_fields,
    triage_parts,
)
from silkrein.parts.footprints.triage_vocabulary import class_vocabulary

from tests._digikey_payloads import PAYLOADS, filter_options, product, response


def _plain(value):
    """A read value as the payload table writes it."""
    if isinstance(value, Quantity):
        return pytest.approx(value.value), value.unit
    if isinstance(value, tuple):
        lo, hi = value
        assert lo.unit == hi.unit
        return pytest.approx(lo.value), pytest.approx(hi.value), lo.unit
    return value


def _read(part_class: str) -> list[dict]:
    """The class's payload through the parser and the field extraction."""
    parts = PAYLOADS[part_class].parts
    listings = _parse_part_listings(response(
        [product(f"SYN{i}", params) for i, (params, _) in enumerate(parts)]))
    assert [li.mpn for li in listings] == [f"SYN{i}" for i in range(len(parts))]
    out = []
    for li in listings:
        fields = extract_fields(part_class, li.to_dict())
        fields.pop("package_raw", None)
        out.append({f: _plain(v) for f, v in fields.items()})
    return out


# ---- the response ----------------------------------------------------------

def test_every_class_has_a_payload():
    assert set(PAYLOADS) == set(CLASS_ATTRIBUTE_MAPS)


@pytest.mark.parametrize("part_class", PAYLOADS)
def test_a_payload_gives_every_field_its_value(part_class):
    assert _read(part_class) == [fields for _, fields in PAYLOADS[part_class].parts]


@pytest.mark.parametrize("part_class", PAYLOADS)
def test_a_name_changed_in_the_code_changes_what_is_read(part_class, monkeypatch):
    """Each name of each field is needed for some part of the payload: without this, a
    name that no payload has could be changed unseen."""
    want = [fields for _, fields in PAYLOADS[part_class].parts]
    cmap = CLASS_ATTRIBUTE_MAPS[part_class]
    specs, unseen = cmap["fields"], []
    for i, spec in enumerate(specs):
        for name in spec.attributes:
            new = f"{name} (renamed)"
            renamed = replace(spec, attributes=tuple(
                new if a == name else a for a in spec.attributes))
            with monkeypatch.context() as m:
                m.setitem(cmap, "fields", (*specs[:i], renamed, *specs[i + 1:]))
                for constant in ("_OUTPUT_MAX", "_OUTPUT_TYPE"):    # read beside the map
                    if spec.parser == "output_setting" and \
                            getattr(triage_attributes, constant) == name:
                        m.setattr(triage_attributes, constant, new)
                if _read(part_class) == want:
                    unseen.append((spec.field, name))
    assert not unseen, "give _digikey_payloads a part that states these"


def test_the_listing_around_the_parameters():
    [li] = _parse_part_listings(response([
        product("SYN1", {"Output Type": "-"}, stock=70, moq=250, price=0.4)]))
    assert (li.digikey_pn, li.manufacturer, li.category) == (
        "SYN-SYN1-ND", "Example Semiconductor", "Synthetic category")
    assert (li.quantity_available, li.minimum_order_quantity, li.unit_price) == (70, 250, 0.4)
    assert li.price_breaks == [(250, 0.4)] and li.product_status == "Active"
    assert li.packaging == "Cut Tape (CT)" and li.lead_time == "13 weeks"
    assert li.parameters == {}, "a dash is no value"


# ---- the whole way: search, parse, judge -----------------------------------

class Wire:
    """A real ``DigiKeyBackend`` whose HTTP goes here. A request with a filter gets the
    last of ``answers``, one without the first."""

    def __init__(self, monkeypatch, tmp_path, *answers: dict):
        self.sent, self.answers = [], answers
        self.backend = DigiKeyBackend(client_id="synthetic-id", client_secret="synthetic-secret",
                                      token_cache_path=tmp_path / "token.json")
        monkeypatch.setattr(self.backend, "_get_token", lambda: "synthetic-token")
        monkeypatch.setattr("silkrein.parts.footprints.digikey._http_post_json", self._post)

    def _post(self, url, body, headers):
        self.sent.append((url, body, headers))
        return self.answers[-1 if "FilterOptionsRequest" in body else 0]


# class: (constraints, package ceiling, a change that fails, the field it fails on)
_JUDGED = {
    "ldo": ([("output_voltage", "==", 3.3, "V"), ("dropout_voltage", "<=", 300, "mV"),
             ("output_current", ">=", 500, "mA")], "SOT-23-5",
            {"Current - Output": "150mA"}, "output_current"),
    "buck": ([("input_voltage_max", ">=", 24, "V"), ("output_current", ">=", 2, "A"),
              ("fet_integrated", "==", True, None)], "SOT-23-5",
             {"FET - Integrated": "No"}, "fet_integrated"),
    "mlcc": ([("capacitance", "==", 4.7, "uF"), ("dielectric", "==", "X7R", None),
              ("voltage_rating", ">=", 16, "V")], "0603",
             {"Temperature Coefficient": "Y5V"}, "dielectric"),
    "opamp": ([("gain_bandwidth_hz", ">=", 1, "MHz"), ("slew_rate_v_per_us", ">=", 1, "V/us"),
               ("supply_voltage_v", "range", [3.3, 3.3], "V"),
               ("rail_to_rail_output", "==", True, None)], "SOT-23-5",
              {"Voltage - Supply Span (Min)": "4.6 V"}, "supply_voltage_v"),
    "adc": ([("bits", ">=", 12, None), ("sample_rate_hz", ">=", 150, "kHz"),
             ("interface", "enum", ["SPI"], None), ("supply_voltage_v", "==", 3.3, "V")],
            "SOT-23-5", {"Data Interface": "Parallel"}, "interface"),
}


@pytest.mark.parametrize("part_class", _JUDGED)
def test_a_search_is_judged_from_the_response(part_class, monkeypatch, tmp_path):
    constraints, ceiling, change, field = _JUDGED[part_class]
    good = PAYLOADS[part_class].params
    wire = Wire(monkeypatch, tmp_path, response([
        product("SYN-WRONG", {**good, **change}), product("SYN-REEL", good, moq=3000),
        product("SYN-OTHER", {"Colour": "Blue"}), product("SYN-GOOD", good)]))
    res = triage_parts({
        "part_class": part_class, "package_ceiling": ceiling,
        "constraints": [dict(zip(("field", "op", "value", "unit"), c, strict=True))
                        for c in constraints],
        "availability": {"min_stock": 1, "lifecycle": "active", "max_moq": 100}},
        None, backend_factory=lambda: wire.backend)
    assert res["ok"], res
    assert res["best"]["mpn"] == "SYN-GOOD" and res["best"]["digikey_pn"] == "SYN-SYN-GOOD-ND"
    assert {k: [e["candidate"]["mpn"] for e in res[k]] for k in ("meets", "marginal")} == {
        "meets": ["SYN-GOOD"], "marginal": ["SYN-OTHER"]}
    assert {e["candidate"]["mpn"]: [v["field"] for v in e["evaluation"]["violations"]]
            for e in res["fails"]} == {"SYN-WRONG": [field], "SYN-REEL": ["moq"]}
    # a part of another category states none of the fields: missing, never a pass
    [other] = res["marginal"]
    assert {c[0] for c in constraints} <= {
        r["field"] for r in other["evaluation"]["marginal_reasons"]}


# ---- the request -----------------------------------------------------------

_GBW, _SLEW = "Gain Bandwidth Product", "Slew Rate"
_OPTIONS = filter_options(77, {_GBW: (501, ["100 kHz", "3.4 MHz"]),
                               _SLEW: (502, ["0.1V/µs", "2.7V/µs", "9V/µs"])})
_ASKED = [{"field": "gain_bandwidth_hz", "op": ">=", "value": 1, "unit": "MHz"},
          {"field": "slew_rate_v_per_us", "op": ">=", "value": 1, "unit": "V/us"}]

#: THE request shape: what goes to DigiKey for ``_ASKED`` once ``_OPTIONS`` were read. It
#: follows the published v4 schema, and a live LDO search took a request of this shape
#: (#886). When one shows that a name is wrong, correct it here and in the code that this
#: then fails on.
SEARCH_URL = "https://api.digikey.com/products/v4/search/keyword"
FILTER_REQUEST = {
    "ParameterFilterRequest": {
        "CategoryFilter": {"Id": "77"},
        "ParameterFilters": [
            {"ParameterId": 501, "FilterValues": [{"Id": "501-1"}]},
            {"ParameterId": 502, "FilterValues": [{"Id": "502-1"}, {"Id": "502-2"}]},
        ],
    },
}
SORT_CHEAPEST = {"Field": "Price", "SortOrder": "Ascending"}
SORT_MOST_STOCK = {"Field": "QuantityAvailable", "SortOrder": "Descending"}
HEADERS = {"Authorization": "Bearer synthetic-token", "X-DIGIKEY-Client-Id": "synthetic-id",
           "X-DIGIKEY-Locale-Site": "US", "X-DIGIKEY-Locale-Language": "en",
           "X-DIGIKEY-Locale-Currency": "USD"}


@pytest.fixture
def wire(monkeypatch, tmp_path):
    good = PAYLOADS["opamp"].params
    found = product("SYN-GOOD", good)
    return Wire(monkeypatch, tmp_path,
                response([product("SYN-SLOW", {**good, _GBW: "100 kHz"}), found], _OPTIONS),
                response([found], _OPTIONS))


@pytest.mark.parametrize(("priority", "sort"), [
    ("price", SORT_CHEAPEST), ("stock", SORT_MOST_STOCK), ("gain_bandwidth_hz", None)])
def test_the_request_that_triage_parts_sends(wire, priority, sort):
    res = triage_parts({"part_class": "opamp", "constraints": _ASKED, "priorities": [priority]},
                       None, backend_factory=lambda: wire.backend, limit=20)
    assert res["ok"] and res["best"]["mpn"] == "SYN-GOOD"
    first, second = [body for _, body, _ in wire.sent]
    words = first["Keywords"]
    assert words.startswith("op amp")
    assert first == {"Keywords": words, "Limit": 20, "Offset": 0}
    assert second == {"Keywords": words, "Limit": 20, "Offset": 0,
                      "FilterOptionsRequest": FILTER_REQUEST,
                      **({"SortOptions": sort} if sort else {})}
    assert all((url, headers) == (SEARCH_URL, HEADERS) for url, _, headers in wire.sent)


def test_the_request_that_find_parts_all_sends(wire):
    supply_backends.register_supply_backend(
        "digikey", lambda _factories: _DigiKeySearchBackend(wire.backend))
    try:
        res = find_parts_all("op amp", sources=["digikey"], part_class="opamp", filters=_ASKED,
                             limit=20)
    finally:
        _register_default_supply_backends()
    assert res["sources"]["digikey"]["filtered"] == "server"
    assert [c["mpn"] for c in res["candidates"]] == ["SYN-GOOD"]
    plain = {"Keywords": "op amp", "Limit": 20, "Offset": 0}
    assert [body for _, body, _ in wire.sent] == [
        plain, {**plain, "FilterOptionsRequest": FILTER_REQUEST}]


# ---- what the vocabulary claims --------------------------------------------

@pytest.mark.parametrize("part_class", CLASS_ATTRIBUTE_MAPS)
def test_the_vocabulary_says_what_its_names_were_checked_against(part_class):
    vocab = class_vocabulary(part_class)
    said, unverified = vocab["parameter_keys_checked"], vocab.get("unverified_fields", [])
    if part_class in ("opamp", "adc"):
        assert "2026-07-11" in said and "not in this repository" in said
        assert ("(except unverified_fields)" in said) is bool(unverified)
    elif unverified == list(vocab["fields"]):
        assert said.startswith("never")
    else:
        assert "no dated capture is recorded" in said
