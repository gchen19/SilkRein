"""Tests for kicad_mcp.footprints.digikey + integration with generate_part.

All HTTP is mocked at the ``_http_post_form`` / ``_http_post_json`` /
``_http_get_json`` / ``_http_get_bytes`` boundary — the test suite must
never hit the network or require DIGIKEY_CLIENT_ID/SECRET to be set.
Live-API smoke tests are documented in commit messages but kept out of
CI to keep the suite deterministic and offline-runnable.
"""
from __future__ import annotations

import io
import json
import time
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kicad_mcp.footprints import (
    DigiKeyBackend, FootprintArtifact, FootprintBackend, FootprintQuery,
)
from kicad_mcp.footprints.digikey import (
    DEFAULT_BASE_URL, TOKEN_REFRESH_MARGIN_S,
    _client_id_hash, _describe_payload, _extract_ul_bundle,
    _looks_like_digikey_pn, _looks_like_zip, _load_token_from_disk,
    _MediaLink, _parse_media_response, _parse_part_listings,
    _parse_search_response, _pick_cad_bundle_link, _rank_for_manufacturer,
    _save_token_to_disk, _SearchHit, _vendor_label, PartListing,
)


# --- pure helpers ----------------------------------------------------------


@pytest.mark.parametrize(
    "input,expected",
    [
        ("296-1395-5-ND", True),
        ("LM358N-ND", True),
        ("MCP2221A-I/SL-ND", True),
        ("  296-1395-5-ND  ", True),  # whitespace tolerated
        ("c7950-ND", True),            # case-insensitive
        ("LM358", False),
        ("C1234", False),               # LCSC-style — not DigiKey
        ("ND", False),                  # too short
        ("", False),
    ],
)
def test_looks_like_digikey_pn(input, expected):
    assert _looks_like_digikey_pn(input) is expected


def test_parse_search_response_extracts_v4_fields():
    """V4 response wraps results in Products[] with ManufacturerProductNumber."""
    raw = {
        "ProductsCount": 2,
        "Products": [
            {
                "DigiKeyProductNumber": "296-1395-5-ND",
                "ManufacturerProductNumber": "LM358N",
                "Manufacturer": {"Name": "Texas Instruments"},
                "DetailedDescription": "Dual op-amp DIP-8",
            },
            {
                "DigiKeyProductNumber": "497-2305-1-ND",
                "ManufacturerProductNumber": "LM358D",
                "Manufacturer": {"Name": "STMicroelectronics"},
                "DetailedDescription": "Dual op-amp SOIC-8",
            },
        ],
    }
    hits = _parse_search_response(raw)
    assert len(hits) == 2
    assert hits[0].digikey_pn == "296-1395-5-ND"
    assert hits[0].mpn == "LM358N"
    assert hits[0].manufacturer == "Texas Instruments"


def test_parse_search_response_handles_variations_for_pn():
    """When the top-level DigiKey-PN is missing, fall back to ProductVariations."""
    raw = {
        "Products": [{
            "ManufacturerProductNumber": "X",
            "ProductVariations": [{"DigiKeyProductNumber": "VAR-1-ND"}],
            "Manufacturer": {"Name": "Acme"},
        }],
    }
    hits = _parse_search_response(raw)
    assert len(hits) == 1
    assert hits[0].digikey_pn == "VAR-1-ND"


def test_parse_search_response_empty_and_garbage():
    assert _parse_search_response({}) == []
    assert _parse_search_response({"Products": []}) == []
    assert _parse_search_response(None) == []  # type: ignore[arg-type]
    # Malformed entries dropped, not crashed on.
    assert _parse_search_response({"Products": [None, "x", 42]}) == []


def test_rank_for_manufacturer_prioritizes_matches():
    hits = [
        _SearchHit("D1", "LM358D", "STMicroelectronics", ""),
        _SearchHit("D2", "LM358N", "Texas Instruments", ""),
        _SearchHit("D3", "LM358P", "Texas Instruments", ""),
        _SearchHit("D4", "MC1458", "ON Semiconductor", ""),
    ]
    ranked = _rank_for_manufacturer(hits, "Texas Instruments")
    # TI hits come first; ST / ON pushed back.
    assert [h.digikey_pn for h in ranked] == ["D2", "D3", "D1", "D4"]


def test_rank_for_manufacturer_uses_aliases():
    """Passing ``TI`` should match ``Texas Instruments`` via the alias table."""
    hits = [
        _SearchHit("D1", "LM358", "Microchip Technology", ""),
        _SearchHit("D2", "LM358", "Texas Instruments", ""),
    ]
    ranked = _rank_for_manufacturer(hits, "Texas Instruments")
    assert ranked[0].digikey_pn == "D2"


def test_rank_for_manufacturer_no_filter_is_identity():
    hits = [_SearchHit("D1", "x", "A", ""), _SearchHit("D2", "y", "B", "")]
    assert _rank_for_manufacturer(hits, None) == hits
    assert _rank_for_manufacturer(hits, "") == hits


def test_rank_for_manufacturer_resolves_abbreviation():
    """Passing the *abbreviation* 'TI' must rank Texas Instruments first even
    though 'ti' is not a substring of 'Texas Instruments' — the reverse-alias
    lookup expands it to the full alias group."""
    hits = [
        _SearchHit("D1", "LM358", "Microchip Technology", ""),
        _SearchHit("D2", "LM358", "Texas Instruments", ""),
    ]
    ranked = _rank_for_manufacturer(hits, "TI")
    assert ranked[0].digikey_pn == "D2"


# --- part-selection listings -----------------------------------------------

def _search_product(**over) -> dict:
    """A realistic Product Search V4 product dict (shape from live API)."""
    base = {
        "ManufacturerProductNumber": "LM358DR",
        "Manufacturer": {"Name": "Texas Instruments"},
        "UnitPrice": 0.23,
        "QuantityAvailable": 96179,
        "DatasheetUrl": "https://www.ti.com/lit/gpn/lm358",
        "PhotoUrl": "https://example.com/p.jpg",
        "ProductUrl": "https://www.digikey.com/x",
        "ProductStatus": {"Id": 0, "Status": "Active"},
        "Description": {
            "ProductDescription": "IC OPAMP GP 2 CIRCUIT 8SOIC",
            "DetailedDescription": "Standard Amplifier 2 Circuit 8-SOIC",
        },
        "Category": {"Name": "Integrated Circuits (ICs)"},
        "Series": {"Name": "LM358"},
        "Classifications": {"RohsStatus": "ROHS3 Compliant",
                            "ReachStatus": "REACH Unaffected"},
        "Parameters": [
            {"ParameterText": "Number of Circuits", "ValueText": "2"},
            {"ParameterText": "Output Type", "ValueText": "-"},  # filtered
            {"ParameterText": "Slew Rate", "ValueText": "0.3V/µs"},
        ],
        "ProductVariations": [
            {"DigiKeyProductNumber": "296-LM358DRTR-ND",
             "StandardPricing": [
                 {"BreakQuantity": 5000, "UnitPrice": 0.088},
                 {"BreakQuantity": 1, "UnitPrice": 0.23},
             ]},
        ],
    }
    base.update(over)
    return base


def test_parse_part_listings_extracts_selection_fields():
    raw = {"Products": [_search_product()], "ProductsCount": 142}
    listings = _parse_part_listings(raw)
    assert len(listings) == 1
    l = listings[0]
    assert l.mpn == "LM358DR"
    assert l.digikey_pn == "296-LM358DRTR-ND"
    assert l.manufacturer == "Texas Instruments"
    assert l.unit_price == 0.23
    assert l.quantity_available == 96179
    assert l.product_status == "Active"
    assert l.datasheet_url.endswith("lm358")
    assert l.rohs_status == "ROHS3 Compliant"
    assert l.category == "Integrated Circuits (ICs)"
    # price breaks sorted ascending by quantity
    assert l.price_breaks == [(1, 0.23), (5000, 0.088)]
    # parameters skip the "-" placeholder value
    assert l.parameters == {"Number of Circuits": "2", "Slew Rate": "0.3V/µs"}


def test_parse_part_listings_extracts_moq():
    """MinimumOrderQuantity of the quoted variation (SR-89 max_moq floor)."""
    prod = _search_product(ProductVariations=[
        {"DigiKeyProductNumber": "296-LM358DRTR-ND",
         "MinimumOrderQuantity": 2500,
         "StandardPricing": [{"BreakQuantity": 2500, "UnitPrice": 0.088}]},
    ])
    [l] = _parse_part_listings({"Products": [prod]})
    assert l.minimum_order_quantity == 2500
    assert l.to_dict()["minimum_order_quantity"] == 2500
    # absent → None (and the dict form still carries the key)
    [sparse] = _parse_part_listings(
        {"Products": [{"ManufacturerProductNumber": "X"}]})
    assert sparse.minimum_order_quantity is None
    assert sparse.to_dict()["minimum_order_quantity"] is None


def test_parse_part_listings_tolerates_sparse_product():
    """Missing nested objects must default cleanly, not raise."""
    raw = {"Products": [{
        "ManufacturerProductNumber": "X",
        "DigiKeyProductNumber": "X-ND",
    }]}
    listings = _parse_part_listings(raw)
    assert len(listings) == 1
    l = listings[0]
    assert l.digikey_pn == "X-ND"
    assert l.unit_price is None
    assert l.price_breaks == [] and l.parameters == {}
    assert l.to_dict()["price_breaks"] == []


def test_search_parts_ranks_manufacturer_and_returns_meta(tmp_path: Path):
    # Per-test token cache: _get_token's fresh-fetch path writes the token to
    # disk, so a shared /tmp path would leak box-wide state (and feed the
    # concurrent-mutation surface behind issue SR-267). tmp_path is hermetic.
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "token.json")
    products = [
        _search_product(ManufacturerProductNumber="LM358D",
                        Manufacturer={"Name": "STMicroelectronics"},
                        ProductVariations=[{"DigiKeyProductNumber": "ST-ND"}]),
        _search_product(),  # TI
    ]
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json",
               return_value={"Products": products, "ProductsCount": 2,
                             "ExactMatches": []}):
        listings, meta = backend.search_parts("LM358", limit=5,
                                               manufacturer="TI")
    assert meta["total"] == 2 and meta["returned"] == 2
    assert listings[0].manufacturer == "Texas Instruments"  # TI floated up


def test_search_parts_empty_keywords_refuses():
    backend = DigiKeyBackend(client_id="x", client_secret="y")
    listings, meta = backend.search_parts("  ")
    assert listings == [] and "empty" in meta["error"]


def test_search_parts_surfaces_network_error_in_meta(tmp_path: Path):
    # Hermetic per-test token cache (see the ranking test above); no shared
    # /tmp write.
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "token.json")
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json",
               side_effect=RuntimeError("search 503")):
        listings, meta = backend.search_parts("LM358")
    assert listings == [] and "search 503" in meta["error"]


def test_parse_media_response_accepts_both_cases():
    """V4 may return PascalCase (MediaLinks) or snake_case (media_links)."""
    pascal = {"MediaLinks": [{"MediaType": "EDA / CAD", "Title": "UL bundle",
                              "Url": "https://example.com/x.zip"}]}
    snake = {"media_links": [{"media_type": "datasheet", "title": "PDF",
                              "url": "https://example.com/y.pdf"}]}
    assert len(_parse_media_response(pascal)) == 1
    assert _parse_media_response(pascal)[0].url == "https://example.com/x.zip"
    assert len(_parse_media_response(snake)) == 1


def test_parse_media_response_skips_entries_with_no_url():
    """A media entry without a URL is unusable; drop it silently."""
    raw = {"MediaLinks": [
        {"MediaType": "EDA / CAD", "Title": "no url"},  # no Url field
        {"Url": "https://example.com/x.zip", "Title": "real"},
    ]}
    parsed = _parse_media_response(raw)
    assert len(parsed) == 1
    assert parsed[0].url == "https://example.com/x.zip"


def test_pick_cad_bundle_link_priority_order():
    """Ultra Librarian hits beat generic 'CAD' hits even when both present."""
    links = [
        _MediaLink("CAD Model", "Generic", "https://example.com/cad.zip"),
        _MediaLink("EDA / CAD", "Ultra Librarian KiCad",
                   "https://example.com/ul-kicad.zip"),
    ]
    picked = _pick_cad_bundle_link(links)
    assert picked is not None
    assert picked.url == "https://example.com/ul-kicad.zip"


def test_pick_cad_bundle_link_returns_none_when_no_cad():
    """A media response with only datasheets/photos returns None."""
    links = [
        _MediaLink("Datasheet", "Datasheet PDF", "https://example.com/ds.pdf"),
        _MediaLink("Product Photo", "Photo", "https://example.com/photo.jpg"),
    ]
    assert _pick_cad_bundle_link(links) is None


def test_pick_cad_bundle_link_matches_title_when_type_is_generic():
    """A 'Documents and Media' type with title naming CAD should still hit."""
    links = [
        _MediaLink("Documents and Media", "EDA / CAD Models",
                   "https://example.com/cad.zip"),
    ]
    picked = _pick_cad_bundle_link(links)
    assert picked is not None


# --- ZIP extraction --------------------------------------------------------


def _make_ul_zip(
    *, with_sym: bool = True, with_mod: bool = True, with_step: bool = False,
    nested_path: bool = False,
) -> bytes:
    """Helper: build an in-memory ZIP that mimics an Ultra Librarian bundle."""
    buf = io.BytesIO()
    prefix = "KiCAD V6/" if nested_path else "KiCAD/"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if with_sym:
            zf.writestr(f"{prefix}part.kicad_sym",
                        "(kicad_symbol_lib (version 20250114))\n")
        if with_mod:
            zf.writestr(f"{prefix}part.kicad_mod",
                        "(module mock (layer F.Cu))\n")
        if with_step:
            zf.writestr(f"{prefix}part.step", b"ISO-10303-21;\n")
        # Always include some extra non-KiCad files like a real UL bundle would.
        zf.writestr("Altium/part.IntLib", b"fake")
        zf.writestr("README.txt", b"hi")
    return buf.getvalue()


def test_extract_ul_bundle_happy_path(tmp_path: Path):
    sym, mod, step, warnings = _extract_ul_bundle(
        _make_ul_zip(with_step=True), tmp_path, base_name="296-1395-5-ND",
    )
    assert sym is not None and sym.is_file()
    assert mod is not None and mod.is_file()
    assert step is not None and step.is_file()
    assert sym.name == "296-1395-5-ND.kicad_sym"
    assert mod.parent.name == "296-1395-5-ND.pretty"
    assert mod.name == "296-1395-5-ND.kicad_mod"
    assert warnings == []


def test_extract_ul_bundle_finds_nested_paths(tmp_path: Path):
    """UL ZIPs sometimes put .kicad_mod under KiCAD V6/ rather than KiCAD/."""
    sym, mod, _, _ = _extract_ul_bundle(
        _make_ul_zip(nested_path=True), tmp_path, base_name="X-ND",
    )
    assert sym is not None
    assert mod is not None


def test_extract_ul_bundle_returns_warning_when_no_kicad_files(tmp_path: Path):
    """Bundle has Altium-only contents — no KiCad files. Don't crash."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Altium/part.IntLib", b"fake")
    sym, mod, _, warnings = _extract_ul_bundle(buf.getvalue(), tmp_path, "X")
    assert sym is None
    assert mod is None
    assert any("no .kicad_sym" in w for w in warnings)


def test_extract_ul_bundle_handles_corrupt_zip(tmp_path: Path):
    sym, mod, _, warnings = _extract_ul_bundle(b"not-a-zip", tmp_path, "X")
    assert sym is None
    assert mod is None
    assert any("not a valid ZIP" in w for w in warnings)


def test_extract_ul_bundle_symbol_only(tmp_path: Path):
    """Some bundles ship .kicad_sym without .kicad_mod. Both files independent."""
    sym, mod, _, _ = _extract_ul_bundle(
        _make_ul_zip(with_sym=True, with_mod=False), tmp_path, "X-ND",
    )
    assert sym is not None
    assert mod is None


# --- OAuth token cache -----------------------------------------------------


def test_token_cache_round_trip(tmp_path: Path):
    """save_token_to_disk → load_token_from_disk returns the same token."""
    path = tmp_path / "token.json"
    expires_at = time.time() + 600
    _save_token_to_disk(
        path, access_token="ABC", expires_at=expires_at, client_id="my-app",
    )
    loaded = _load_token_from_disk(path, "my-app")
    assert loaded is not None
    token, exp = loaded
    assert token == "ABC"
    assert abs(exp - expires_at) < 0.01


def test_token_cache_rejected_when_expired(tmp_path: Path):
    """A token whose expires_at is in the past is treated as cache miss."""
    path = tmp_path / "token.json"
    _save_token_to_disk(
        path, access_token="OLD", expires_at=time.time() - 10, client_id="x",
    )
    assert _load_token_from_disk(path, "x") is None


def test_token_cache_rejected_at_safety_margin(tmp_path: Path):
    """A token expiring within the 30s margin is treated as expired."""
    path = tmp_path / "token.json"
    _save_token_to_disk(
        path, access_token="EDGE",
        expires_at=time.time() + (TOKEN_REFRESH_MARGIN_S - 1),
        client_id="x",
    )
    assert _load_token_from_disk(path, "x") is None


def test_token_cache_rejected_under_different_client_id(tmp_path: Path):
    """A token cached under client_id A is invisible to client_id B."""
    path = tmp_path / "token.json"
    _save_token_to_disk(
        path, access_token="A", expires_at=time.time() + 600, client_id="app-A",
    )
    assert _load_token_from_disk(path, "app-B") is None
    assert _load_token_from_disk(path, "app-A") is not None


def test_token_cache_handles_missing_or_corrupt_file(tmp_path: Path):
    """Missing or unparseable cache file returns None, never raises."""
    missing = tmp_path / "nope.json"
    assert _load_token_from_disk(missing, "x") is None
    bad = tmp_path / "bad.json"
    bad.write_text("this is not json {")
    assert _load_token_from_disk(bad, "x") is None


def test_client_id_hash_is_deterministic():
    assert _client_id_hash("x") == _client_id_hash("x")
    assert _client_id_hash("x") != _client_id_hash("y")


# --- DigiKeyBackend.available() / ._get_token() ---------------------------


def test_backend_unavailable_without_credentials(monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    backend = DigiKeyBackend()
    ok, msg = backend.available()
    assert ok is False
    assert "DIGIKEY_CLIENT_ID" in msg


def test_backend_available_when_credentials_present(monkeypatch):
    backend = DigiKeyBackend(client_id="x", client_secret="y")
    ok, msg = backend.available()
    assert ok is True
    assert "DigiKey" in msg


def test_backend_implements_footprint_backend_protocol(monkeypatch):
    backend = DigiKeyBackend(client_id="x", client_secret="y")
    assert isinstance(backend, FootprintBackend)


def test_get_token_fetches_fresh_when_no_cache(tmp_path: Path):
    """First call hits the OAuth endpoint and saves to disk."""
    backend = DigiKeyBackend(
        client_id="x", client_secret="y",
        token_cache_path=tmp_path / "token.json",
    )
    with patch("kicad_mcp.footprints.digikey._http_post_form") as mock_post:
        mock_post.return_value = {"access_token": "FRESH", "expires_in": 600,
                                  "token_type": "Bearer"}
        token = backend._get_token()
    assert token == "FRESH"
    mock_post.assert_called_once()
    # And the token is now on disk for next time.
    assert (tmp_path / "token.json").is_file()


def test_get_token_uses_in_memory_cache(tmp_path: Path):
    """Second call within token lifetime doesn't re-hit OAuth."""
    backend = DigiKeyBackend(
        client_id="x", client_secret="y",
        token_cache_path=tmp_path / "token.json",
    )
    with patch("kicad_mcp.footprints.digikey._http_post_form") as mock_post:
        mock_post.return_value = {"access_token": "MEM", "expires_in": 600}
        backend._get_token()
        backend._get_token()
        backend._get_token()
    mock_post.assert_called_once()


def test_get_token_uses_disk_cache_across_instances(tmp_path: Path):
    """A second DigiKeyBackend pointed at the same cache path skips OAuth."""
    cache = tmp_path / "token.json"
    _save_token_to_disk(
        cache, access_token="DISK", expires_at=time.time() + 600,
        client_id="x",
    )
    backend = DigiKeyBackend(client_id="x", client_secret="y", token_cache_path=cache)
    with patch("kicad_mcp.footprints.digikey._http_post_form") as mock_post:
        token = backend._get_token()
    assert token == "DISK"
    mock_post.assert_not_called()


def test_get_token_raises_when_response_malformed(tmp_path: Path):
    """OAuth endpoint returns a body missing access_token / expires_in."""
    backend = DigiKeyBackend(
        client_id="x", client_secret="y",
        token_cache_path=tmp_path / "token.json",
    )
    with patch("kicad_mcp.footprints.digikey._http_post_form") as mock_post:
        mock_post.return_value = {"error": "invalid_client"}
        with pytest.raises(RuntimeError, match="OAuth response malformed"):
            backend._get_token()


# --- DigiKeyBackend.resolve_digikey_pn() ----------------------------------


def test_resolve_digikey_pn_passes_through_direct(monkeypatch, tmp_path):
    """A part_number ending in -ND skips the search."""
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    with patch("kicad_mcp.footprints.digikey._http_post_json") as mock_post:
        dk_pn, meta = backend.resolve_digikey_pn(
            FootprintQuery(part_number="296-1395-5-ND"),
        )
    assert dk_pn == "296-1395-5-ND"
    assert meta["source"] == "direct"
    mock_post.assert_not_called()


def test_resolve_digikey_pn_searches_mpn(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    fake_resp = {
        "Products": [{
            "DigiKeyProductNumber": "296-1395-5-ND",
            "ManufacturerProductNumber": "LM358N",
            "Manufacturer": {"Name": "Texas Instruments"},
            "DetailedDescription": "Op-amp",
        }],
    }
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json",
               return_value=fake_resp) as mock_post:
        dk_pn, meta = backend.resolve_digikey_pn(
            FootprintQuery(part_number="LM358"),
        )
    assert dk_pn == "296-1395-5-ND"
    assert meta["source"] == "search"
    assert meta["matched_mpn"] == "LM358N"
    # Confirm the body included the keyword.
    args, kwargs = mock_post.call_args
    posted_url, posted_body, posted_headers = args
    assert posted_body["Keywords"] == "LM358"
    assert posted_headers["Authorization"] == "Bearer T"
    assert posted_headers["X-DIGIKEY-Client-Id"] == "x"


def test_resolve_digikey_pn_uses_manufacturer_to_disambiguate(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    fake_resp = {
        "Products": [
            {"DigiKeyProductNumber": "D1", "ManufacturerProductNumber": "LM358D",
             "Manufacturer": {"Name": "STMicroelectronics"}},
            {"DigiKeyProductNumber": "D2", "ManufacturerProductNumber": "LM358N",
             "Manufacturer": {"Name": "Texas Instruments"}},
        ],
    }
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json",
               return_value=fake_resp):
        dk_pn, meta = backend.resolve_digikey_pn(
            FootprintQuery(part_number="LM358", manufacturer="Texas Instruments"),
        )
    assert dk_pn == "D2"


def test_resolve_digikey_pn_returns_none_when_no_matches(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json",
               return_value={"Products": []}):
        dk_pn, meta = backend.resolve_digikey_pn(
            FootprintQuery(part_number="MYSTERY"),
        )
    assert dk_pn is None
    assert meta["hits"] == 0


def test_resolve_digikey_pn_handles_api_exception(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json",
               side_effect=RuntimeError("network broke")):
        dk_pn, meta = backend.resolve_digikey_pn(FootprintQuery(part_number="X"))
    assert dk_pn is None
    assert "network broke" in meta["error"]


# --- DigiKeyBackend.fetch() — end-to-end with mocked HTTP -----------------


def _patch_http_for_happy_path(
    *, media_links: list[dict], zip_bytes: bytes,
    products: list[dict] | None = None,
):
    """Context-manager combo: token + search + media + zip download all mocked."""
    if products is None:
        products = [{
            "DigiKeyProductNumber": "296-1395-5-ND",
            "ManufacturerProductNumber": "LM358N",
            "Manufacturer": {"Name": "Texas Instruments"},
        }]

    p_token = patch(
        "kicad_mcp.footprints.digikey._http_post_form",
        return_value={"access_token": "T", "expires_in": 600},
    )
    p_search = patch(
        "kicad_mcp.footprints.digikey._http_post_json",
        return_value={"Products": products},
    )
    p_media = patch(
        "kicad_mcp.footprints.digikey._http_get_json",
        return_value={"MediaLinks": media_links},
    )
    p_zip = patch(
        "kicad_mcp.footprints.digikey._http_get_bytes",
        return_value=zip_bytes,
    )
    return (p_token, p_search, p_media, p_zip)


def test_fetch_happy_path(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    media_links = [
        {"MediaType": "Datasheet", "Title": "Datasheet PDF",
         "Url": "https://example.com/ds.pdf"},
        {"MediaType": "EDA / CAD", "Title": "Ultra Librarian KiCad",
         "Url": "https://example.com/ul.zip"},
    ]
    p_token, p_search, p_media, p_zip = _patch_http_for_happy_path(
        media_links=media_links,
        zip_bytes=_make_ul_zip(with_step=True),
    )
    with p_token, p_search, p_media, p_zip:
        art = backend.fetch(FootprintQuery(part_number="LM358N"), tmp_path)

    assert art.ok is True, art.reason
    assert art.source == "digikey"
    assert art.kicad_mod_path and art.kicad_mod_path.is_file()
    assert art.symbol_path and art.symbol_path.is_file()
    assert art.step_path and art.step_path.is_file()
    assert art.raw_metadata["digikey_pn"] == "296-1395-5-ND"
    assert "Ultra Librarian" in art.raw_metadata["cad_title"]


def test_fetch_refuses_without_credentials(tmp_path, monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    backend = DigiKeyBackend()
    art = backend.fetch(FootprintQuery(part_number="LM358"), tmp_path)
    assert art.ok is False
    assert "DIGIKEY_CLIENT_ID" in (art.reason or "")


def test_fetch_returns_degraded_result_when_no_cad_link(tmp_path):
    """API confirms the part but /media has no CAD bundle. Surface the URL."""
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    p_token, p_search, p_media, p_zip = _patch_http_for_happy_path(
        media_links=[{"MediaType": "Datasheet", "Title": "PDF",
                      "Url": "https://example.com/ds.pdf"}],
        zip_bytes=b"",
    )
    with p_token, p_search, p_media, p_zip:
        art = backend.fetch(FootprintQuery(part_number="LM358N"), tmp_path)
    assert art.ok is False
    assert "no Ultra Librarian CAD bundle" in (art.reason or "")
    assert "digikey.com/en/models/296-1395-5-ND" in (art.reason or "")


def test_fetch_returns_structured_failure_when_search_misses(tmp_path):
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json",
               return_value={"Products": []}):
        art = backend.fetch(FootprintQuery(part_number="MYSTERY"), tmp_path)
    assert art.ok is False
    assert "no DigiKey match" in (art.reason or "")


def test_fetch_returns_structured_failure_when_media_fails(tmp_path):
    """/media call raises — surface as a clean reason, don't crash."""
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_post_json",
               return_value={"Products": [{
                   "DigiKeyProductNumber": "X-ND",
                   "ManufacturerProductNumber": "LM358N",
                   "Manufacturer": {"Name": "TI"},
               }]}), \
         patch("kicad_mcp.footprints.digikey._http_get_json",
               side_effect=RuntimeError("media endpoint 500")):
        art = backend.fetch(FootprintQuery(part_number="LM358N"), tmp_path)
    assert art.ok is False
    assert "media endpoint 500" in (art.reason or "")


def test_fetch_partial_success_when_only_symbol_in_bundle(tmp_path):
    """Bundle has .kicad_sym but no .kicad_mod — surfaced as ok=False with
    symbol_path populated, mirroring the LCSC partial-success contract."""
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    p_token, p_search, p_media, p_zip = _patch_http_for_happy_path(
        media_links=[{"MediaType": "EDA / CAD", "Title": "UL",
                      "Url": "https://example.com/x.zip"}],
        zip_bytes=_make_ul_zip(with_sym=True, with_mod=False),
    )
    with p_token, p_search, p_media, p_zip:
        art = backend.fetch(FootprintQuery(part_number="LM358N"), tmp_path)
    assert art.ok is False
    assert art.symbol_path is not None and art.symbol_path.is_file()
    assert "no .kicad_mod" in (art.reason or "")


def test_looks_like_zip_recognizes_pk_signatures():
    assert _looks_like_zip(b"PK\x03\x04rest-of-zip")
    assert _looks_like_zip(b"PK\x05\x06")  # empty archive
    assert _looks_like_zip(b"PK\x07\x08")  # spanned archive
    assert not _looks_like_zip(b"<!DOCTYPE html><html>")
    assert not _looks_like_zip(b"")
    assert not _looks_like_zip(b"%PDF-1.7")


def test_describe_payload_labels_common_bodies():
    assert "HTML" in _describe_payload(b"\r\n<!doctype html><html>...")
    assert "HTML" in _describe_payload(b"<html><head>...")
    assert "PDF" in _describe_payload(b"%PDF-1.7\n...")
    assert "JSON" in _describe_payload(b'{"error": "x"}')
    assert _describe_payload(b"") == "empty response"


def test_vendor_label_names_the_portal():
    ul = _MediaLink(media_type="EDA Models", title="LM358 by Ultra Librarian",
                    url="https://app.ultralibrarian.com/details/X?ref=digikey")
    snap = _MediaLink(media_type="EDA Models", title="BQ25622 by SnapMagic",
                      url="https://www.snapeda.com/x")
    assert "Ultra Librarian" in _vendor_label(ul)
    assert "SnapEDA" in _vendor_label(snap)


def test_fetch_detects_landing_page_instead_of_bundle(tmp_path):
    """The /media CAD link is a referral to an interactive UL portal page that
    returns HTML, not a ZIP. fetch() must say *that* — not the misleading
    'UL bundle extracted but contained no KiCad files'."""
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    landing_html = (
        b"\r\n\r\n<!DOCTYPE html>\r\n<html>\r\n<head>"
        b"<title>Ultra Librarian</title></head><body>login</body></html>"
    )
    p_token, p_search, p_media, p_zip = _patch_http_for_happy_path(
        media_links=[{
            "MediaType": "EDA Models",
            "Title": "LM358DR by Ultra Librarian",
            "Url": "https://app.ultralibrarian.com/details/GUID/TI/LM358DR?ref=digikey",
        }],
        zip_bytes=landing_html,
    )
    with p_token, p_search, p_media, p_zip:
        art = backend.fetch(FootprintQuery(part_number="LM358N"), tmp_path)

    assert art.ok is False
    reason = art.reason or ""
    # Names the real failure: a portal page, not an empty/corrupt bundle.
    assert "portal page" in reason
    assert "an HTML page" in reason
    assert "Ultra Librarian" in reason
    assert "contained no KiCad files" not in reason  # the old misleading text
    # Surfaces a manual-download path.
    assert "https://app.ultralibrarian.com/details/GUID/TI/LM358DR?ref=digikey" in reason
    assert art.raw_metadata["downloaded_kind"] == "an HTML page"
    assert art.raw_metadata["models_url"].endswith("296-1395-5-ND")
    # No bogus files written.
    assert art.kicad_mod_path is None and art.symbol_path is None


def test_fetch_url_encodes_pn_with_slash(tmp_path):
    """MCP2221A-I/SL-ND has a slash that must be URL-encoded in /media path."""
    backend = DigiKeyBackend(client_id="x", client_secret="y",
                             token_cache_path=tmp_path / "t.json")
    with patch("kicad_mcp.footprints.digikey._http_post_form",
               return_value={"access_token": "T", "expires_in": 600}), \
         patch("kicad_mcp.footprints.digikey._http_get_json",
               return_value={"MediaLinks": [{"MediaType": "EDA / CAD",
                                             "Title": "UL",
                                             "Url": "https://example.com/x.zip"}]}) \
              as mock_get, \
         patch("kicad_mcp.footprints.digikey._http_get_bytes",
               return_value=_make_ul_zip()):
        art = backend.fetch(
            FootprintQuery(part_number="MCP2221A-I/SL-ND"), tmp_path,
        )
    # Direct DigiKey-PN path — search not invoked. /media URL should have %2F.
    args, _kwargs = mock_get.call_args
    media_url = args[0]
    assert "MCP2221A-I%2FSL-ND" in media_url
    assert art.ok is True


# --- integration with generate_part tier 5 --------------------------------


def _part_files(root):
    """A sound two-pad part on disk: a source whose files are missing is a miss
    since #576."""
    mod, sym = root / "fake.kicad_mod", root / "fake.kicad_sym"
    mod.write_text(
        '(footprint "fake" (attr smd)'
        ' (pad "1" smd rect (at -1 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste"))'
        ' (pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu" "F.Mask" "F.Paste")))')
    sym.write_text(
        '(kicad_symbol_lib (version 20241209) (generator "t") (symbol "fake"'
        ' (property "Reference" "U" (at 0 0 0)) (property "Value" "fake" (at 0 0 0))'
        ' (property "Footprint" "" (at 0 0 0)) (symbol "fake_1_1"'
        ' (pin passive line (at -5 0 0) (length 2.54) (name "A") (number "1"))'
        ' (pin passive line (at 5 0 180) (length 2.54) (name "B") (number "2")))))')
    return {"kicad_mod_path": mod, "symbol_path": sym}


def test_generate_part_falls_through_to_digikey_when_lcsc_misses(tmp_path):
    """When LCSC tier-4 returns ok=False, tier-5 DigiKey takes over."""
    from kicad_mcp.extraction import generate_part

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=False, source="lcsc", reason="no LCSC match",
    )

    fake_dk = MagicMock()
    fake_dk.available.return_value = (True, "ok")
    fake_dk.fetch.return_value = FootprintArtifact(
        ok=True, source="digikey",
        **_part_files(tmp_path),
        raw_metadata={
            "digikey_pn": "AD9361-ND",
            "matched_mpn": "AD9361BBCZ",
            "matched_manufacturer": "Analog Devices",
            "source": "search",
        },
    )

    with patch("silkrein.parts.footprints.LCSCBackend", return_value=fake_lcsc), \
         patch("silkrein.parts.footprints.DigiKeyBackend", return_value=fake_dk):
        result = generate_part(
            "AD9361BBCZ",
            out_dir=tmp_path / "out",
            corpus_root=tmp_path / "empty_corpus",
            allow_fetch=False,
            allow_digikey_fallback=True,  # tier 5 is off by default; opt in to test it
        )

    assert result.ok is True
    assert result.source == "digikey"
    # Tier-3 + tier-4 reasons cascade into warnings so the agent can debug.
    assert any("tier-3" in w for w in result.warnings)
    assert any("tier-4" in w for w in result.warnings)


def test_generate_part_refuses_tier5_when_disabled(tmp_path):
    """allow_digikey_fallback=False blocks tier 5 and surfaces a combined error."""
    from kicad_mcp.extraction import generate_part

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=False, source="lcsc", reason="no LCSC match",
    )

    with patch("silkrein.parts.footprints.LCSCBackend", return_value=fake_lcsc):
        result = generate_part(
            "MYSTERY_XYZ_42",
            out_dir=tmp_path / "x",
            corpus_root=tmp_path / "empty",
            allow_fetch=False,
            allow_digikey_fallback=False,
        )
    assert result.ok is False
    err = result.error or ""
    assert "tier-5" in err
    assert "allow_digikey_fallback=False" in err


def test_generate_part_combined_error_when_all_tiers_fail(tmp_path):
    """Both LCSC and DigiKey fail → error message names all three attempts."""
    from kicad_mcp.extraction import generate_part

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=False, source="lcsc", reason="no LCSC match",
    )
    fake_dk = MagicMock()
    fake_dk.available.return_value = (True, "ok")
    fake_dk.fetch.return_value = FootprintArtifact(
        ok=False, source="digikey", reason="no DigiKey match",
    )

    with patch("silkrein.parts.footprints.LCSCBackend", return_value=fake_lcsc), \
         patch("silkrein.parts.footprints.DigiKeyBackend", return_value=fake_dk):
        result = generate_part(
            "MYSTERY_999",
            out_dir=tmp_path / "x",
            corpus_root=tmp_path / "empty",
            allow_fetch=False,
            allow_digikey_fallback=True,  # tier 5 off by default; opt in to test the cascade
        )
    assert result.ok is False
    err = result.error or ""
    assert "tier-3" in err
    assert "tier-4 (LCSC)" in err
    assert "tier-5 (DigiKey)" in err


def test_generate_part_skips_digikey_when_lcsc_succeeds(tmp_path):
    """LCSC tier-4 hit returns early; tier-5 DigiKey is never invoked."""
    from kicad_mcp.extraction import generate_part

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=True, source="lcsc",
        **_part_files(tmp_path),
        raw_metadata={"lcsc_id": "C100"},
    )

    with patch("silkrein.parts.footprints.LCSCBackend", return_value=fake_lcsc), \
         patch("silkrein.parts.footprints.DigiKeyBackend") as mock_dk_cls:
        result = generate_part(
            "ATMEGA328P-PU",
            out_dir=tmp_path / "out",
            corpus_root=tmp_path / "empty",
            allow_fetch=False,
            allow_kicad_lib=False,  # isolate the LCSC/DigiKey cascade under test
        )
    assert result.ok is True
    assert result.source == "lcsc"
    mock_dk_cls.assert_not_called()


def test_generate_part_tier1_checkpoint_still_wins_with_digikey_in_path(tmp_path):
    """A checkpoint hit should NOT fall through to LCSC or DigiKey."""
    from kicad_mcp.extraction import generate_part

    with patch("silkrein.parts.footprints.LCSCBackend") as mock_lcsc_cls, \
         patch("silkrein.parts.footprints.DigiKeyBackend") as mock_dk_cls:
        result = generate_part(
            "LM358", out_dir=tmp_path / "lm358", allow_fetch=False,
        )
    assert result.ok is True
    assert result.source == "checkpoint"
    mock_lcsc_cls.assert_not_called()
    mock_dk_cls.assert_not_called()


def test_generate_part_digikey_skipped_when_credentials_missing(
    tmp_path, monkeypatch,
):
    """Without DIGIKEY env vars, tier 5 reports the credential message in the
    combined-error path — it doesn't try to hit the network."""
    from kicad_mcp.extraction import generate_part

    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)

    fake_lcsc = MagicMock()
    fake_lcsc.available.return_value = (True, "ok")
    fake_lcsc.fetch.return_value = FootprintArtifact(
        ok=False, source="lcsc", reason="no LCSC match",
    )

    with patch("silkrein.parts.footprints.LCSCBackend", return_value=fake_lcsc):
        result = generate_part(
            "MYSTERY_999",
            out_dir=tmp_path / "x",
            corpus_root=tmp_path / "empty",
            allow_fetch=False,
            allow_digikey_fallback=True,  # tier 5 off by default; opt in to test credential msg
        )
    assert result.ok is False
    err = result.error or ""
    assert "DIGIKEY_CLIENT_ID" in err
