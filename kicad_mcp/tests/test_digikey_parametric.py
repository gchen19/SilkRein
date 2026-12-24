"""DigiKey server-side parametric push-down (issue SR-368).

Closes the last residual of epic SR-335: a real *distributor* that honors
``find_parts_all(filters=…, part_class=…)`` server-side, so its source reports
``filtered: "server"`` instead of keyword-then-client-filter.

The push-down resolves DigiKey's numeric ``ParameterId`` / ``ValueId`` at
runtime from the ``FilterOptions`` a keyword call returns — mapped onto our
triage canonical fields via ``CLASS_ATTRIBUTE_MAPS`` (the parameter display
names already live there) — so nothing is hardcoded and nothing goes stale.

Tiers:
1. ``parse_filter_options`` — normalize the response block (tolerant of key
   spellings; garbage → ``[]``).
2. ``build_parameter_filter_requests`` — Constraint → ParameterFilters,
   reusing triage's evaluator to pick buckets (server selection == client
   selection); unmatched / non-narrowing constraints stay client-side.
3. ``DigiKeyBackend.search_parts`` — the ``filter_request`` reaches the POST
   body; ``FilterOptions`` is parsed into meta. All HTTP mocked.
4. ``find_parts_all(sources=["digikey"])`` — end-to-end via a fake underlying
   backend: server push-down marks the source, a partial push-down is honest,
   and no-filters is byte-identical.

The live round-trip is intentionally NOT exercised here (no creds, and the
FilterOptions schema is captured from docs, not verified live) — same
convention as the ``freerouting`` / ``openems`` deselected live lanes.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest

from kicad_mcp.footprints.digikey import DigiKeyBackend, PartListing
from kicad_mcp.footprints.digikey_parametric import (
    build_filter_request,
    build_parameter_filter_requests,
    parse_filter_options,
)
from kicad_mcp.footprints.supply import _DigiKeySearchBackend, find_parts_all
from kicad_mcp.footprints.supply_backends import SupplyQuery
from kicad_mcp.footprints.triage import Constraint


# --- pinned FilterOptions fixture (DigiKey V4 keyword response, UNVERIFIED) ---

def _filter_options_block() -> dict:
    return {
        "FilterOptions": {
            "ParametricFilters": [
                {"ParameterId": 2049, "ParameterName": "Program Memory Size",
                 "FilterValues": [
                     {"ValueId": "v128", "ValueName": "128KB"},
                     {"ValueId": "v256", "ValueName": "256KB"},
                     {"ValueId": "v512", "ValueName": "512KB"},
                     {"ValueId": "v1m", "ValueName": "1MB"},
                 ]},
                {"ParameterId": 771, "ParameterName": "RF Family/Standard",
                 "FilterValues": [
                     {"ValueId": "ble", "ValueName": "BLE"},
                     {"ValueId": "thr", "ValueName": "Thread"},
                     {"ValueId": "zig", "ValueName": "Zigbee"},
                 ]},
            ],
        },
    }


# --- tier 1: parse_filter_options -------------------------------------------

def test_parse_filter_options_normalizes():
    fo = parse_filter_options(_filter_options_block())
    by_name = {p["name"]: p for p in fo}
    assert set(by_name) == {"Program Memory Size", "RF Family/Standard"}
    flash = by_name["Program Memory Size"]
    assert flash["parameter_id"] == 2049
    assert {v["id"] for v in flash["values"]} == {"v128", "v256", "v512", "v1m"}


def test_parse_filter_options_tolerates_alt_spellings():
    raw = {"filterOptions": [
        {"Id": 5, "Parameter": "Program Memory Size",
         "Buckets": [{"ValueID": "a", "ParameterValue": "256KB"}]},
    ]}
    fo = parse_filter_options(raw)
    assert fo == [{"parameter_id": 5, "name": "Program Memory Size",
                   "values": [{"id": "a", "text": "256KB"}]}]


def test_parse_filter_options_garbage_is_empty():
    assert parse_filter_options({}) == []
    assert parse_filter_options({"FilterOptions": {"nope": 1}}) == []
    assert parse_filter_options("not a dict") == []


# --- tier 2: build_parameter_filter_requests --------------------------------

def test_numeric_constraint_pushes_satisfying_buckets():
    fo = parse_filter_options(_filter_options_block())
    reqs, pushed, residual = build_parameter_filter_requests(
        "wireless_soc", [Constraint(field="flash_kb", op=">=", value=256)], fo)
    assert pushed == ["flash_kb"] and residual == []
    assert len(reqs) == 1
    req = reqs[0]
    assert req["ParameterId"] == 2049
    # 128KB fails >=256; the other three are selected.
    assert {fv["Id"] for fv in req["FilterValues"]} == {"v256", "v512", "v1m"}


def test_enum_constraint_selects_matching_value():
    fo = parse_filter_options(_filter_options_block())
    reqs, pushed, residual = build_parameter_filter_requests(
        "wireless_soc", [Constraint(field="protocol", op="enum", value=["BLE"])], fo)
    assert pushed == ["protocol"] and residual == []
    assert reqs[0]["ParameterId"] == 771
    assert [fv["Id"] for fv in reqs[0]["FilterValues"]] == ["ble"]


def test_unmatched_field_is_residual():
    fo = parse_filter_options(_filter_options_block())
    # ram_kb has no matching parameter in the FilterOptions block.
    reqs, pushed, residual = build_parameter_filter_requests(
        "wireless_soc", [Constraint(field="ram_kb", op=">=", value=64)], fo)
    assert reqs == [] and pushed == [] and residual == ["ram_kb"]


def test_non_narrowing_constraint_is_residual():
    fo = parse_filter_options(_filter_options_block())
    # >=64 keeps every bucket (128/256/512/1MB all pass) → no narrowing → client.
    reqs, pushed, residual = build_parameter_filter_requests(
        "wireless_soc", [Constraint(field="flash_kb", op=">=", value=64)], fo)
    assert reqs == [] and pushed == [] and residual == ["flash_kb"]


def test_mixed_constraints_split_server_and_client():
    fo = parse_filter_options(_filter_options_block())
    reqs, pushed, residual = build_parameter_filter_requests(
        "wireless_soc",
        [Constraint(field="flash_kb", op=">=", value=256),
         Constraint(field="ram_kb", op=">=", value=64)],
        fo)
    assert pushed == ["flash_kb"] and residual == ["ram_kb"]


def test_the_request_names_one_category_and_only_its_parameters():
    """DigiKey's schema has one ParameterFilterRequest with one CategoryFilter; the same
    parameter name has other ids in another category."""
    def param(category, pid, name, *values):
        return {"Category": {"Id": category, "Value": "x"}, "ParameterId": pid,
                "ParameterName": name,
                "FilterValues": [{"ValueId": v, "ValueName": v} for v in values]}
    fo = parse_filter_options({"FilterOptions": {"ParametricFilters": [
        param(7, 1, "RAM Size", "32KB", "128KB"),
        param(9, 2, "RAM Size", "32KB", "128KB"),
        param(9, 3, "Program Memory Size", "128KB", "512KB")]}})
    request, pushed, residual = build_filter_request("wireless_soc", [
        Constraint(field="ram_kb", op=">=", value=64),
        Constraint(field="flash_kb", op=">=", value=256)], fo)
    assert request == {"ParameterFilterRequest": {
        "CategoryFilter": {"Id": "9"},
        "ParameterFilters": [{"ParameterId": 2, "FilterValues": [{"Id": "128KB"}]},
                             {"ParameterId": 3, "FilterValues": [{"Id": "512KB"}]}]}}
    assert pushed == ["ram_kb", "flash_kb"] and residual == []
    assert build_filter_request("wireless_soc", [], [])[0] is None


# --- tier 3: search_parts carries the filter_request + parses FilterOptions --

def _product(mpn, flash_text, *, mfr="Nordic Semiconductor"):
    return {
        "ManufacturerProductNumber": mpn,
        "Manufacturer": {"Name": mfr},
        "ProductStatus": {"Status": "Active"},
        "QuantityAvailable": 5000,
        "Parameters": [{"ParameterText": "Program Memory Size",
                        "ValueText": flash_text}],
        "ProductVariations": [{"DigiKeyProductNumber": f"{mpn}-ND"}],
    }


def test_search_parts_posts_filter_request_and_parses_filter_options(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    resp = {"Products": [_product("NRF52832", "512KB")],
            "ProductsCount": 1, "ExactMatches": [], **_filter_options_block()}
    freq = {"ParameterFilterRequest": {"ParameterFilters": [
        {"ParameterId": 2049, "FilterValues": [{"Id": "v512"}]}]}}
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json") as mock_post:
        mock_post.return_value = resp
        listings, meta = backend.search_parts("BLE SoC", filter_request=freq)
    # the FilterOptionsRequest reached the POST body verbatim
    body = mock_post.call_args.args[1]
    assert body["FilterOptionsRequest"] == freq
    assert body["Keywords"] == "BLE SoC"
    # FilterOptions parsed into meta for the push-down resolver
    assert any(p["name"] == "Program Memory Size" for p in meta["filter_options"])
    assert listings[0].mpn == "NRF52832"


def test_search_parts_without_filter_request_is_byte_identical(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json") as mock_post:
        mock_post.return_value = {"Products": [], "ProductsCount": 0}
        backend.search_parts("BLE SoC")
    body = mock_post.call_args.args[1]
    assert "FilterOptionsRequest" not in body
    assert body == {"Keywords": "BLE SoC", "Limit": 10, "Offset": 0}


# --- tier 4: find_parts_all end-to-end via a fake underlying backend --------

class _FakeDigiKeyUnderlying:
    """Stand-in for ``DigiKeyBackend``: a discovery call returns all parts +
    FilterOptions; a filtered call (``filter_request`` set) returns only the
    parts whose flash satisfies the pushed value-ids and records the request."""

    name = "digikey"

    def __init__(self):
        self.calls: list = []
        self._all = [
            PartListing("NRF52810", "n-ND", "Nordic", "BLE SoC",
                        parameters={"Program Memory Size": "192KB"},
                        product_status="Active", quantity_available=1000),
            PartListing("NRF52832", "n-ND", "Nordic", "BLE SoC",
                        parameters={"Program Memory Size": "512KB"},
                        product_status="Active", quantity_available=2000),
            PartListing("NRF52840", "n-ND", "Nordic", "BLE SoC",
                        parameters={"Program Memory Size": "1MB"},
                        product_status="Active", quantity_available=3000),
        ]

    def available(self):
        return (True, "ok")

    def search_parts(self, keywords, *, limit=10, manufacturer=None,
                     filter_request=None):
        self.calls.append(filter_request)
        if filter_request is None:
            # discovery: everything + the FilterOptions buckets
            return list(self._all), {
                "total": 3, "returned": 3,
                "filter_options": parse_filter_options(_filter_options_block()),
            }
        # filtered: apply the pushed flash value-ids server-side
        ids = {fv["Id"] for r in filter_request["ParameterFilterRequest"]["ParameterFilters"]
               for fv in r["FilterValues"]}
        text_by_id = {"v128": "128KB", "v256": "256KB", "v512": "512KB",
                      "v1m": "1MB", "v192": "192KB"}
        keep_texts = {text_by_id.get(i) for i in ids}
        kept = [li for li in self._all
                if li.parameters["Program Memory Size"] in keep_texts]
        return kept, {"total": len(kept), "returned": len(kept)}


@pytest.fixture
def digikey_fake(monkeypatch):
    fake = _FakeDigiKeyUnderlying()
    from kicad_mcp.footprints import supply_backends as sb
    sb.register_supply_backend(
        "digikey", lambda bf: _DigiKeySearchBackend(fake))
    try:
        yield fake
    finally:
        # restore the real digikey adapter registration
        from kicad_mcp.footprints import supply as _supply
        _supply._register_default_supply_backends()


_FLASH_GE_256 = [{"field": "flash_kb", "op": ">=", "value": 256}]


def test_find_parts_all_server_pushdown_marks_source(digikey_fake):
    res = find_parts_all("BLE SoC", sources=["digikey"],
                         filters=_FLASH_GE_256, part_class="wireless_soc")
    assert res["ok"]
    assert res["sources"]["digikey"]["filtered"] == "server"
    assert res["sources"]["digikey"]["parametric_pushdown"] == {
        "pushed": ["flash_kb"], "residual": []}
    # discovery call (None) then a filtered call with the resolved request
    assert digikey_fake.calls[0] is None
    assert digikey_fake.calls[1]["ParameterFilterRequest"]["ParameterFilters"][0][
        "ParameterId"] == 2049
    # server narrowed to the >=256 parts; the 192KB part is gone
    assert {c["mpn"] for c in res["candidates"]} == {"NRF52832", "NRF52840"}


def test_find_parts_all_partial_pushdown_is_honest(digikey_fake):
    res = find_parts_all(
        "BLE SoC", sources=["digikey"], part_class="wireless_soc",
        filters=[{"field": "flash_kb", "op": ">=", "value": 256},
                 {"field": "ram_kb", "op": ">=", "value": 64}])
    assert res["sources"]["digikey"]["filtered"] == "partial"
    pd = res["sources"]["digikey"]["parametric_pushdown"]
    assert pd["pushed"] == ["flash_kb"] and pd["residual"] == ["ram_kb"]


def test_find_parts_all_no_filters_is_byte_identical(digikey_fake):
    res = find_parts_all("BLE SoC", sources=["digikey"])
    assert "filters" not in res
    assert "filtered" not in res["sources"]["digikey"]
    # single keyword call, no filtered follow-up
    assert digikey_fake.calls == [None]
    assert {c["mpn"] for c in res["candidates"]} == {
        "NRF52810", "NRF52832", "NRF52840"}


def test_digikey_capability_is_parametric():
    be = _DigiKeySearchBackend(_FakeDigiKeyUnderlying())
    caps = be.capabilities()
    assert caps.parametric is True and caps.provides_cad is True
