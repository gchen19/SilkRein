"""Tests for kicad_mcp.footprints.mouser.

All HTTP is mocked at the ``_http_post_json`` boundary — the suite never hits
the network or requires MOUSER_API_KEY. The rate limiter is driven by an
injected fake clock so there are no real sleeps.
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from kicad_mcp.footprints import (
    FootprintArtifact, FootprintBackend, FootprintQuery,
    MouserBackend, MouserPartListing, MouserRateLimitError,
)
from kicad_mcp.footprints.mouser import (
    MAX_CALLS_PER_DAY, MAX_CALLS_PER_MINUTE,
    _normalize_search_options, _parse_manufacturer_list,
    _parse_part_listings, _parse_price, _parse_stock,
    _rank_listings_for_manufacturer, _RateLimiter, _response_errors,
    price_at_quantity,
)
from kicad_mcp.footprints.registry import get_backend, registered_backends


# --- price parsing ---------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("$1.23", 1.23),
        ("$0.0750", 0.075),
        ("1,23 €", 1.23),          # EU decimal comma
        ("$1,234.56", 1234.56),    # thousands comma + decimal dot
        ("£2.50", 2.50),
        (0.5, 0.5),                # already numeric
        (3, 3.0),
        ("", None),
        ("N/A", None),
        (None, None),
    ],
)
def test_parse_price(raw, expected):
    assert _parse_price(raw) == expected


# --- stock parsing ---------------------------------------------------------


def test_parse_stock_prefers_in_stock_numeric():
    assert _parse_stock({"AvailabilityInStock": "1234", "Availability": "5 In Stock"}) == 1234


def test_parse_stock_falls_back_to_availability_text():
    assert _parse_stock({"Availability": "2,500 In Stock"}) == 2500


def test_parse_stock_handles_none():
    assert _parse_stock({"Availability": "Non-Stocked"}) is None
    assert _parse_stock({}) is None


# --- response parsing ------------------------------------------------------


def _one_part_response() -> dict:
    return {
        "Errors": [],
        "SearchResults": {
            "NumberOfResult": 1,
            "Parts": [
                {
                    "ManufacturerPartNumber": "GRM188R71C104KA01D",
                    "MouserPartNumber": "81-GRM188R71C104KA1D",
                    "Manufacturer": "Murata Electronics",
                    "Description": "Multilayer Ceramic Capacitors MLCC 0.1uF 16V X7R 0603",
                    "Availability": "125000 In Stock",
                    "AvailabilityInStock": "125000",
                    "LifecycleStatus": "Active",
                    "DataSheetUrl": "https://example.com/ds.pdf",
                    "ProductDetailUrl": "https://www.mouser.com/p/abc",
                    "ImagePath": "https://example.com/img.jpg",
                    "Category": "Multilayer Ceramic Capacitors MLCC - SMD/SMT",
                    "LeadTime": "70 Days",
                    "ROHSStatus": "RoHS Compliant",
                    "PriceBreaks": [
                        {"Quantity": 100, "Price": "$0.022", "Currency": "USD"},
                        {"Quantity": 1, "Price": "$0.10", "Currency": "USD"},
                    ],
                    "ProductAttributes": [
                        {"AttributeName": "Package / Case", "AttributeValue": "0603"},
                        {"AttributeName": "Capacitance", "AttributeValue": "0.1 uF"},
                        {"AttributeName": "Tolerance", "AttributeValue": "-"},  # dropped
                    ],
                }
            ],
        },
    }


def test_parse_part_listings_extracts_fields():
    [lst] = _parse_part_listings(_one_part_response())
    assert lst.mpn == "GRM188R71C104KA01D"
    assert lst.mouser_pn == "81-GRM188R71C104KA1D"
    assert lst.manufacturer == "Murata Electronics"
    assert lst.quantity_available == 125000
    assert lst.product_status == "Active"
    assert lst.currency == "USD"
    # price_breaks sorted ascending by qty; unit_price = lowest-qty break
    assert lst.price_breaks == [(1, 0.10), (100, 0.022)]
    assert lst.unit_price == 0.10
    assert lst.parameters["Package / Case"] == "0603"
    assert "Tolerance" not in lst.parameters  # "-" value dropped
    assert lst.datasheet_url == "https://example.com/ds.pdf"


def test_parse_part_listings_extracts_moq():
    """Mouser's "Min" (order minimum for the quoted packaging) → MOQ
    (SR-89 max_moq floor). Tolerates the thousands-separator spelling."""
    resp = _one_part_response()
    resp["SearchResults"]["Parts"][0]["Min"] = "2,500"
    [l] = _parse_part_listings(resp)
    assert l.minimum_order_quantity == 2500
    assert l.to_dict()["minimum_order_quantity"] == 2500
    # absent / garbage → None, never a raise
    resp["SearchResults"]["Parts"][0]["Min"] = "call"
    [l2] = _parse_part_listings(resp)
    assert l2.minimum_order_quantity is None
    del resp["SearchResults"]["Parts"][0]["Min"]
    [l3] = _parse_part_listings(resp)
    assert l3.minimum_order_quantity is None
    assert l3.to_dict()["minimum_order_quantity"] is None


def test_parse_part_listings_tolerates_sparse_and_garbage():
    assert _parse_part_listings({}) == []
    assert _parse_part_listings({"SearchResults": None}) == []
    assert _parse_part_listings("nope") == []
    sparse = {"SearchResults": {"Parts": [{"ManufacturerPartNumber": "X"}]}}
    [lst] = _parse_part_listings(sparse)
    assert lst.mpn == "X"
    assert lst.unit_price is None
    assert lst.price_breaks == []
    assert lst.quantity_available is None


def test_to_dict_labels_source_mouser():
    [lst] = _parse_part_listings(_one_part_response())
    d = lst.to_dict()
    assert d["source"] == "mouser"  # ToS §1: keep sources distinct
    assert d["mouser_pn"] == "81-GRM188R71C104KA1D"
    assert d["price_breaks"][0] == {"qty": 1, "unit_price": 0.10}


def test_to_dict_carries_attribution_and_links():
    # ToS §5: attribute conspicuously; don't obscure the product/datasheet links.
    [lst] = _parse_part_listings(_one_part_response())
    d = lst.to_dict()
    assert "Mouser Electronics" in d["attribution"]
    assert d["product_url"] == "https://www.mouser.com/p/abc"
    assert d["datasheet_url"] == "https://example.com/ds.pdf"


def test_response_errors_extracts_messages():
    raw = {"Errors": [{"Code": "Invalid", "Message": "Invalid API key"}]}
    assert _response_errors(raw) == ["Invalid API key"]
    assert _response_errors({"Errors": []}) == []


# --- manufacturer ranking --------------------------------------------------


def test_rank_listings_floats_manufacturer_matches():
    listings = [
        MouserPartListing(mpn="A", mouser_pn="", manufacturer="Yageo", description=""),
        MouserPartListing(mpn="B", mouser_pn="", manufacturer="Murata Electronics", description=""),
    ]
    ranked = _rank_listings_for_manufacturer(listings, "Murata")
    assert [l.mpn for l in ranked] == ["B", "A"]


def test_rank_listings_no_manufacturer_is_identity():
    listings = [
        MouserPartListing(mpn="A", mouser_pn="", manufacturer="Yageo", description=""),
        MouserPartListing(mpn="B", mouser_pn="", manufacturer="Murata", description=""),
    ]
    assert _rank_listings_for_manufacturer(listings, None) is listings


# --- rate limiter ----------------------------------------------------------


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, secs: float) -> None:
        self.slept.append(secs)
        self.now += secs


def _limiter(clock: _FakeClock, *, per_minute=3, per_day=5) -> _RateLimiter:
    return _RateLimiter(
        per_minute=per_minute, per_day=per_day,
        time_fn=clock.time, sleep_fn=clock.sleep,
    )


def test_rate_limiter_allows_under_minute_cap():
    clock = _FakeClock()
    rl = _limiter(clock)
    for _ in range(3):
        rl.acquire()
    assert clock.slept == []  # no blocking under the cap


def test_rate_limiter_blocks_on_minute_cap():
    clock = _FakeClock()
    rl = _limiter(clock, per_minute=2, per_day=100)
    rl.acquire()            # t=1000
    rl.acquire()            # t=1000, window now full
    rl.acquire()            # must sleep ~60s for oldest to age out
    assert len(clock.slept) == 1
    assert clock.slept[0] == pytest.approx(60.0)


def test_rate_limiter_raises_on_daily_cap():
    clock = _FakeClock()
    rl = _limiter(clock, per_minute=100, per_day=2)
    rl.acquire()
    rl.acquire()
    with pytest.raises(MouserRateLimitError):
        rl.acquire()


def test_rate_limiter_minute_window_slides():
    clock = _FakeClock()
    rl = _limiter(clock, per_minute=2, per_day=100)
    rl.acquire()
    rl.acquire()
    clock.now += 61.0       # both calls age out of the minute window
    rl.acquire()            # should not block
    assert clock.slept == []


# --- backend behavior ------------------------------------------------------


def test_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("MOUSER_API_KEY", raising=False)
    be = MouserBackend()
    ok, why = be.available()
    assert ok is False
    assert "MOUSER_API_KEY" in why


def test_available_with_key():
    be = MouserBackend(api_key="abc-123")
    ok, why = be.available()
    assert ok is True
    assert "Mouser" in why


def test_api_key_carried_in_query_string_not_header():
    be = MouserBackend(api_key="secret-key")
    url = be._keyword_search_url()
    assert "apiKey=secret-key" in url
    assert url.startswith("https://api.mouser.com/api/v1/search/keyword?")


def test_search_parts_happy_path_and_ranking():
    be = MouserBackend(api_key="k")
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_one_part_response()) as mock_post:
        listings, meta = be.search_parts("0.1uF 0603", limit=5, manufacturer="Murata")
    assert mock_post.call_count == 1
    # key rode in the URL, body carried the nested request wrapper
    url_arg, body_arg = mock_post.call_args.args
    assert "apiKey=k" in url_arg
    assert body_arg["SearchByKeywordRequest"]["keyword"] == "0.1uF 0603"
    assert body_arg["SearchByKeywordRequest"]["records"] == 5
    assert meta["total"] == 1
    assert listings[0].manufacturer == "Murata Electronics"


def test_search_parts_empty_keywords_refuses():
    be = MouserBackend(api_key="k")
    listings, meta = be.search_parts("   ")
    assert listings == []
    assert "empty" in meta["error"]


def test_search_parts_unavailable_surfaces_reason(monkeypatch):
    monkeypatch.delenv("MOUSER_API_KEY", raising=False)
    be = MouserBackend()
    listings, meta = be.search_parts("anything")
    assert listings == []
    assert "MOUSER_API_KEY" in meta["error"]


def test_search_parts_surfaces_network_error():
    be = MouserBackend(api_key="k")
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               side_effect=RuntimeError("connection refused")):
        listings, meta = be.search_parts("x")
    assert listings == []
    assert "connection refused" in meta["error"]


def test_search_parts_redacts_api_key_from_errors():
    # ToS §2: urllib errors can embed the apiKey-bearing URL — must not leak it.
    be = MouserBackend(api_key="SECRETKEY123")
    boom = RuntimeError(
        "HTTP Error 401 for "
        "https://api.mouser.com/api/v1/search/keyword?apiKey=SECRETKEY123"
    )
    with patch("kicad_mcp.footprints.mouser._http_post_json", side_effect=boom):
        listings, meta = be.search_parts("x")
    assert listings == []
    assert "SECRETKEY123" not in meta["error"]
    assert "***REDACTED***" in meta["error"]


def test_call_limits_configurable_via_constructor():
    # ToS §6: ceiling is whatever Mouser assigned to the key, not always 30/1000.
    clock = _FakeClock()
    be = MouserBackend(
        api_key="k", calls_per_day=1,
        rate_limiter=_RateLimiter(
            per_minute=100, per_day=1,
            time_fn=clock.time, sleep_fn=clock.sleep,
        ),
    )
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_one_part_response()) as mock_post:
        be.search_parts("first")
        _, meta = be.search_parts("second")
    assert mock_post.call_count == 1
    assert meta.get("rate_limited") is True


def test_display_only_compliance_markers():
    # ToS §4: machine-readable flags so callers can refuse to persist content.
    be = MouserBackend(api_key="k")
    assert be.display_only is True
    assert be.selection_only is True


def test_resolve_circuit_mpns_refuses_mouser_backend():
    # ToS §4 guard: the persistence path must reject a display-only backend
    # before any network call (the guard fires at function entry).
    from kicad_mcp.authoring.mpn_resolver import (
        ToSComplianceError, resolve_circuit_mpns,
    )
    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "10uF"}]}
    with patch("kicad_mcp.footprints.mouser._http_post_json") as mock_post:
        with pytest.raises(ToSComplianceError) as exc:
            resolve_circuit_mpns(circuit, search_fn=MouserBackend(api_key="k").search_parts)
    assert "display-only" in str(exc.value)
    assert mock_post.call_count == 0  # refused before hitting the API


def test_resolve_circuit_mpns_allows_plain_search_fn():
    # The guard must NOT fire for a plain-function search_fn (no __self__) — the
    # existing duck-typed-fake contract still works.
    from kicad_mcp.authoring.mpn_resolver import resolve_circuit_mpns
    listing = MouserPartListing(
        mpn="GENERIC-1", mouser_pn="", manufacturer="ACME",
        description="cap", unit_price=0.01, quantity_available=100,
        product_status="Active",
    )

    def plain_fn(keywords=None, *, limit=10, manufacturer=None):
        return ([listing], {"total": 1})

    circuit = {"parts": [{"ref": "C1", "type": "capacitor", "value": "10uF"}]}
    annotated, report = resolve_circuit_mpns(circuit, search_fn=plain_fn)
    assert report.resolved[0].mpn == "GENERIC-1"


def test_search_parts_surfaces_api_errors():
    be = MouserBackend(api_key="k")
    err = {"Errors": [{"Message": "Too many requests"}], "SearchResults": {}}
    with patch("kicad_mcp.footprints.mouser._http_post_json", return_value=err):
        listings, meta = be.search_parts("x")
    assert listings == []
    assert "Too many requests" in meta["error"]


def test_search_parts_respects_rate_limit_daily_ceiling():
    clock = _FakeClock()
    rl = _RateLimiter(per_minute=100, per_day=1, time_fn=clock.time, sleep_fn=clock.sleep)
    be = MouserBackend(api_key="k", rate_limiter=rl)
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_one_part_response()) as mock_post:
        be.search_parts("first")            # consumes the only daily slot
        listings, meta = be.search_parts("second")
    assert mock_post.call_count == 1        # second call never hit the network
    assert meta.get("rate_limited") is True
    assert listings == []


def test_search_parts_caps_records_at_50():
    be = MouserBackend(api_key="k")
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_one_part_response()) as mock_post:
        be.search_parts("x", limit=999)
    _, body = mock_post.call_args.args
    assert body["SearchByKeywordRequest"]["records"] == 50


# --- footprint protocol (no-CAD stub) --------------------------------------


def test_fetch_is_selection_only_no_cad(tmp_path: Path):
    be = MouserBackend(api_key="k")
    art = be.fetch(FootprintQuery(part_number="LM358"), tmp_path)
    assert isinstance(art, FootprintArtifact)
    assert art.ok is False
    assert art.source == "mouser"
    assert art.kicad_mod_path is None
    # ToS: no pricing leaks into metadata (nothing for a sidecar to persist)
    assert art.raw_metadata == {}
    assert "selection" in art.reason.lower()


def test_backend_implements_footprint_backend_protocol():
    assert isinstance(MouserBackend(api_key="k"), FootprintBackend)


# --- registry wiring -------------------------------------------------------


def test_registered_under_mouser():
    assert "mouser" in registered_backends()
    assert isinstance(get_backend("mouser"), MouserBackend)


def test_mouser_not_in_default_backend_order():
    from kicad_mcp.footprints.registry import DEFAULT_BACKEND_ORDER
    assert "mouser" not in DEFAULT_BACKEND_ORDER  # no CAD → not a fetch tier


def test_module_constants_match_tos():
    assert MAX_CALLS_PER_MINUTE == 30
    assert MAX_CALLS_PER_DAY == 1000


# --- MCP tool: find_parts_mouser -------------------------------------------


def test_find_parts_mouser_display_only_and_attribution(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")
    from kicad_mcp.server import find_parts_mouser
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_one_part_response()):
        out = find_parts_mouser("0.1uF 0603", limit=5)
    assert out["ok"] is True
    assert out["count"] == 1
    assert out["display_only"] is True            # ToS §4
    assert "Mouser Electronics" in out["attribution"]  # ToS §5
    row = out["listings"][0]
    assert row["source"] == "mouser"
    assert "attribution" in row
    assert row["product_url"] == "https://www.mouser.com/p/abc"  # §5 link kept


def test_find_parts_mouser_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("MOUSER_API_KEY", raising=False)
    from kicad_mcp.server import find_parts_mouser
    out = find_parts_mouser("anything")
    assert out["ok"] is False
    assert "MOUSER_API_KEY" in out["error"]


def test_find_parts_mouser_in_stock_only_filters(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")
    from kicad_mcp.server import find_parts_mouser
    resp = {
        "Errors": [],
        "SearchResults": {"NumberOfResult": 2, "Parts": [
            {"ManufacturerPartNumber": "A", "AvailabilityInStock": "0"},
            {"ManufacturerPartNumber": "B", "AvailabilityInStock": "500"},
        ]},
    }
    with patch("kicad_mcp.footprints.mouser._http_post_json", return_value=resp):
        out = find_parts_mouser("x", in_stock_only=True)
    assert [r["mpn"] for r in out["listings"]] == ["B"]


def test_find_parts_mouser_surfaces_rate_limit(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")
    from kicad_mcp.server import find_parts_mouser
    # Pre-exhaust a 1/day limiter, then make MouserBackend() construct with it.
    exhausted = _RateLimiter(per_minute=100, per_day=1)
    exhausted.acquire()  # consume the only daily slot
    with patch("kicad_mcp.footprints.mouser._RateLimiter", return_value=exhausted):
        with patch("kicad_mcp.footprints.mouser._http_post_json",
                   return_value=_one_part_response()) as mock_post:
            out = find_parts_mouser("x")
    assert out["ok"] is False
    assert out["rate_limited"] is True
    assert mock_post.call_count == 0  # refused before hitting the API


# --- Tier 2: quantity pricing + search options + alternates ----------------


@pytest.mark.parametrize(
    "breaks,qty,expected",
    [
        ([(1, 0.10), (100, 0.022), (1000, 0.015)], 250, 0.022),  # mid tier
        ([(1, 0.10), (100, 0.022)], 1, 0.10),                    # lowest tier
        ([(10, 0.05), (100, 0.02)], 5, 0.05),                    # below MOQ → smallest
        ([(1, 0.10)], 0, None),                                  # qty < 1
        ([], 100, None),                                         # no breaks
    ],
)
def test_price_at_quantity(breaks, qty, expected):
    assert price_at_quantity(breaks, qty) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("InStock", "InStock"), ("in stock", "InStock"), ("in_stock", "InStock"),
        ("RoHS", "Rohs"), ("RohsAndInStock", "RohsAndInStock"),
        ("none", "None"), ("garbage", ""), (None, ""), ("", ""),
    ],
)
def test_normalize_search_options(raw, expected):
    assert _normalize_search_options(raw) == expected


def test_parse_part_listings_captures_alternates():
    resp = {"SearchResults": {"Parts": [{
        "ManufacturerPartNumber": "X",
        "AlternatePackagings": [{"APMfrPN": "X-CUT"}, {"APMfrPN": "X-REEL"}],
    }]}}
    [lst] = _parse_part_listings(resp)
    assert lst.alternate_mpns == ["X-CUT", "X-REEL"]
    assert lst.to_dict()["alternate_mpns"] == ["X-CUT", "X-REEL"]


def test_search_parts_applies_server_side_search_options():
    be = MouserBackend(api_key="k")
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_one_part_response()) as mock_post:
        be.search_parts("cap", search_options="in stock")
    _, body = mock_post.call_args.args
    assert body["SearchByKeywordRequest"]["searchOptions"] == "InStock"


def test_search_parts_manufacturer_id_uses_mfr_endpoint():
    be = MouserBackend(api_key="k")
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_one_part_response()) as mock_post:
        be.search_parts("cap", manufacturer_id=511)
    url, body = mock_post.call_args.args
    assert "/search/keywordandmanufacturer?" in url
    assert body["SearchByKeywordMfrRequest"]["manufacturerId"] == 511


# --- Tier 1: exact part-number batch lookup --------------------------------


def _pn_response(*mpns):
    return {"Errors": [], "SearchResults": {
        "NumberOfResult": len(mpns),
        "Parts": [{"ManufacturerPartNumber": m, "MouserPartNumber": f"x-{m}",
                   "PriceBreaks": [{"Quantity": 1, "Price": "$1.00", "Currency": "USD"}]}
                  for m in mpns]}}


def test_search_part_numbers_batches_by_ten():
    be = MouserBackend(api_key="k")
    mpns = [f"MPN{i:03d}" for i in range(23)]  # 23 → 3 calls (10+10+3)
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               side_effect=lambda url, body: _pn_response()) as mock_post:
        listings, meta = be.search_part_numbers(mpns)
    assert mock_post.call_count == 3
    assert meta["calls"] == 3
    # each call sends ≤10 pipe-joined PNs with Exact option
    for call in mock_post.call_args_list:
        req = call.args[1]["SearchByPartRequest"]
        assert req["partSearchOptions"] == "Exact"
        assert len(req["mouserPartNumber"].split("|")) <= 10


def test_search_part_numbers_skips_out_of_range():
    be = MouserBackend(api_key="k")
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_pn_response("LM358")) as mock_post:
        listings, meta = be.search_part_numbers(["LM358", "ab"])  # "ab" too short
    assert meta["skipped"] == ["ab"]
    assert mock_post.call_count == 1


def test_search_part_numbers_aggregates_chunk_errors():
    be = MouserBackend(api_key="k")
    calls = {"n": 0}

    def flaky(url, body):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"Errors": [{"Message": "rate exceeded"}], "SearchResults": {}}
        return _pn_response("B")

    mpns = [f"MPN{i:03d}" for i in range(11)]  # 2 chunks
    with patch("kicad_mcp.footprints.mouser._http_post_json", side_effect=flaky):
        listings, meta = be.search_part_numbers(mpns)
    assert "rate exceeded" in "; ".join(meta["errors"])
    assert meta["calls"] == 2  # second chunk still attempted


def test_search_part_numbers_no_valid_inputs():
    be = MouserBackend(api_key="k")
    listings, meta = be.search_part_numbers(["", "x"])
    assert listings == []
    assert "3" in meta["error"]  # mentions the 3–40 char range


# --- Tier 2: manufacturer list ---------------------------------------------


def test_list_manufacturers_parses_name_to_id():
    be = MouserBackend(api_key="k")
    raw = {"MouserManufacturerList": {"ManufacturerList": [
        {"ManufacturerName": "Murata", "ManufacturerId": "511"},
        {"ManufacturerName": "TI", "ManufacturerId": 595},
    ]}}
    with patch("kicad_mcp.footprints.mouser._http_get_json", return_value=raw):
        mapping, meta = be.list_manufacturers()
    assert mapping == {"Murata": 511, "TI": 595}
    assert meta["count"] == 2


def test_parse_manufacturer_list_tolerates_garbage():
    assert _parse_manufacturer_list({}) == {}
    assert _parse_manufacturer_list({"MouserManufacturerList": {}}) == {}


# --- MCP tools: lookup / BOM / datasheet bridge ----------------------------


def test_lookup_parts_mouser_tool(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")
    from kicad_mcp.server import lookup_parts_mouser
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_pn_response("LM358", "GRM188R71C104KA01D")):
        out = lookup_parts_mouser(["LM358", "GRM188R71C104KA01D"])
    assert out["ok"] is True
    assert out["count"] == 2
    assert out["display_only"] is True
    assert "Mouser Electronics" in out["attribution"]


def test_price_bom_mouser_tool(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")
    from kicad_mcp.server import price_bom_mouser
    with patch("kicad_mcp.footprints.mouser._http_post_json",
               return_value=_pn_response("LM358")):
        out = price_bom_mouser([{"mpn": "LM358", "qty": 2, "ref": "U1"}], build_qty=5)
    assert out["display_only"] is True
    assert out["build_qty"] == 5
    assert out["lines"][0]["total_qty"] == 10           # 2 * 5
    assert out["lines"][0]["extended_price"] == 10.0    # $1.00 * 10
    assert "Mouser" in out["attribution"]


def test_generate_part_from_mouser_validates_then_generates(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")
    from unittest.mock import MagicMock
    from kicad_mcp.server import generate_part_from_mouser
    resp = {"Errors": [], "SearchResults": {"Parts": [{
        "ManufacturerPartNumber": "LM358", "Manufacturer": "Texas Instruments",
        "DataSheetUrl": "http://ds/lm358.pdf",
        "ProductAttributes": [{"AttributeName": "Package / Case", "AttributeValue": "SOIC-8"}],
    }]}}
    gp = MagicMock(ok=True)
    gp.to_dict.return_value = {"ok": True, "source": "lcsc"}
    with patch("kicad_mcp.footprints.mouser._http_post_json", return_value=resp):
        with patch("kicad_mcp.extraction.generate_part.generate_part",
                   return_value=gp) as mock_gp:
            out = generate_part_from_mouser("LM358")
    assert out["ok"] is True
    assert out["mouser"]["manufacturer"] == "Texas Instruments"
    assert out["mouser"]["package"] == "SOIC-8"
    assert out["mouser"]["datasheet_url"] == "http://ds/lm358.pdf"
    # generate_part got the Mouser-verified manufacturer
    assert mock_gp.call_args.kwargs["manufacturer"] == "Texas Instruments"


def test_generate_part_from_mouser_miss_skips_generation(monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "k")
    from kicad_mcp.server import generate_part_from_mouser
    empty = {"Errors": [], "SearchResults": {"Parts": []}}
    with patch("kicad_mcp.footprints.mouser._http_post_json", return_value=empty):
        with patch("kicad_mcp.extraction.generate_part.generate_part") as mock_gp:
            out = generate_part_from_mouser("NOPE-12345")
    assert out["ok"] is False
    assert mock_gp.call_count == 0  # don't generate a part that isn't buyable
