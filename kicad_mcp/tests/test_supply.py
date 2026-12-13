"""Unified supply surface (issue SR-85): resolve_supply + LCSC annotation.

Backends are faked at the object level (the same duck-typed surface the
real registry serves) — no network, following the repo's mocked-backend
convention.
"""

from __future__ import annotations

import pytest

from kicad_mcp.footprints.digikey import PartListing
from kicad_mcp.footprints.mouser import MouserPartListing
from kicad_mcp.footprints.supply import (
    DEFAULT_SUPPLY_ORDER,
    annotate_lcsc_part_numbers,
    resolve_supply,
)


# --- fakes ----------------------------------------------------------------------


class FakeDigiKey:
    name = "digikey"

    def __init__(self, listings=None, *, ok=True, why="ok", error=None,
                 raises=False):
        self._listings = listings or []
        self._ok, self._why = ok, why
        self._error = error
        self._raises = raises
        self.calls = []

    def available(self):
        return (self._ok, self._why)

    def search_parts(self, keywords, *, limit=10, manufacturer=None):
        if self._raises:
            raise RuntimeError("digikey exploded")
        self.calls.append((keywords, limit, manufacturer))
        meta = {"total": len(self._listings)}
        if self._error:
            meta["error"] = self._error
        return list(self._listings), meta


class FakeMouser(FakeDigiKey):
    name = "mouser"


class FakeLCSC:
    name = "lcsc"

    def __init__(self, mapping=None, *, ok=True, why="ok"):
        self._mapping = mapping or {}
        self._ok, self._why = ok, why

    def available(self):
        return (self._ok, self._why)

    def resolve_lcsc_id(self, query):
        pn = query.part_number
        if pn in self._mapping:
            return self._mapping[pn], {"source": "search",
                                       "matched_name": f"{pn} 10k 0603",
                                       "matched_package": "0603"}
        return None, {"source": "search", "hits": 0}


def _factory(**backends):
    def make(name):
        try:
            return backends[name]
        except KeyError:
            raise KeyError(name) from None
    return make


def _dk_listing(mpn="LM358DR", price=0.50, stock=1000, status="Active",
                breaks=((1, 0.50), (100, 0.30))):
    return PartListing(
        mpn=mpn, digikey_pn=f"296-{mpn}-ND", manufacturer="Texas Instruments",
        description="op amp", detailed_description=None, unit_price=price,
        currency="USD", price_breaks=list(breaks), quantity_available=stock,
        product_status=status, datasheet_url="https://ds", photo_url=None,
        product_url="https://dk", category="Amplifiers", series=None,
        rohs_status="ROHS3", reach_status=None,
        parameters={"Package / Case": "SOIC-8"},
    )


def _mouser_listing(mpn="LM358DR", price=0.45, stock=500, status="Active"):
    return MouserPartListing(
        mpn=mpn, mouser_pn=f"595-{mpn}", manufacturer="Texas Instruments",
        description="op amp", unit_price=price, currency="USD",
        price_breaks=[(1, price)], quantity_available=stock,
        availability="In Stock", product_status=status,
        datasheet_url="https://ds", product_url="https://mo", photo_url=None,
        category="Amplifiers", lead_time="0 days", rohs_status="RoHS",
        alternate_mpns=[], parameters={},
    )


# --- adapters -------------------------------------------------------------------


def test_digikey_offer_normalization():
    res = resolve_supply(
        "LM358DR", sources=["digikey"],
        backend_factory=_factory(digikey=FakeDigiKey([_dk_listing()])),
    )
    (offer,) = res["offers"]
    assert offer["source"] == "digikey"
    assert offer["source_pn"] == "296-LM358DR-ND"
    assert offer["stock"] == 1000
    assert offer["moq"] == 1
    assert offer["price_breaks"] == [{"qty": 1, "unit_price": 0.50},
                                     {"qty": 100, "unit_price": 0.30}]
    assert offer["lifecycle"] == "Active"
    assert offer["package"] == "SOIC-8"
    assert offer["display_only"] is False


def test_mouser_offer_is_display_only():
    res = resolve_supply(
        "LM358DR", sources=["mouser"],
        backend_factory=_factory(mouser=FakeMouser([_mouser_listing()])),
    )
    (offer,) = res["offers"]
    assert offer["source"] == "mouser"
    assert offer["display_only"] is True
    assert offer["lead_time"] == "0 days"
    assert "attribution" in offer


def test_lcsc_offer_is_id_only():
    res = resolve_supply(
        "LM358DR", sources=["lcsc"],
        backend_factory=_factory(lcsc=FakeLCSC({"LM358DR": "C7950"})),
    )
    (offer,) = res["offers"]
    assert offer["source_pn"] == "C7950"
    assert offer["stock"] is None and offer["unit_price"] is None
    assert res["best"]["source"] == "lcsc"  # only offer → still the best


# --- merge / rank / policy --------------------------------------------------------


def test_cross_source_ranking_prefers_cheaper_in_stock():
    res = resolve_supply(
        "LM358DR",
        backend_factory=_factory(
            digikey=FakeDigiKey([_dk_listing(price=0.50)]),
            mouser=FakeMouser([_mouser_listing(price=0.45)]),
            lcsc=FakeLCSC({"LM358DR": "C7950"}),
        ),
    )
    assert [o["source"] for o in res["offers"]] == ["mouser", "digikey", "lcsc"]
    assert res["best"]["source"] == "mouser"
    assert "cheaper" in res["rationale"]


def test_in_stock_and_lifecycle_outrank_price():
    res = resolve_supply(
        "X",
        backend_factory=_factory(
            digikey=FakeDigiKey([
                _dk_listing(mpn="CHEAP-OOS", price=0.01, stock=0),
                _dk_listing(mpn="EOL-CHEAP", price=0.02, status="Obsolete"),
                _dk_listing(mpn="GOOD", price=0.10),
            ]),
        ),
        sources=["digikey"],
    )
    assert [o["mpn"] for o in res["offers"]] == ["GOOD", "EOL-CHEAP", "CHEAP-OOS"]


def test_stocked_offer_outranks_lcsc_id_only():
    res = resolve_supply(
        "LM358DR",
        backend_factory=_factory(
            digikey=FakeDigiKey([_dk_listing()]),
            lcsc=FakeLCSC({"LM358DR": "C7950"}),
        ),
        sources=["digikey", "lcsc"],
    )
    assert res["best"]["source"] == "digikey"


def test_for_persistence_excludes_mouser():
    res = resolve_supply(
        "LM358DR", for_persistence=True,
        backend_factory=_factory(
            digikey=FakeDigiKey([_dk_listing()]),
            mouser=FakeMouser([_mouser_listing()]),
            lcsc=FakeLCSC(),
        ),
    )
    assert all(o["source"] != "mouser" for o in res["offers"])
    assert "display-only" in res["sources"]["mouser"]["skipped"]
    assert all(not o["display_only"] for o in res["offers"])


def test_in_stock_only_filters():
    res = resolve_supply(
        "X", sources=["digikey"], in_stock_only=True,
        backend_factory=_factory(
            digikey=FakeDigiKey([_dk_listing(mpn="OOS", stock=0),
                                 _dk_listing(mpn="OK", stock=5)]),
        ),
    )
    assert [o["mpn"] for o in res["offers"]] == ["OK"]


# --- graceful degradation ----------------------------------------------------------


def test_unavailable_backend_is_skipped_not_fatal():
    res = resolve_supply(
        "LM358DR",
        backend_factory=_factory(
            digikey=FakeDigiKey(ok=False, why="set DIGIKEY_CLIENT_ID"),
            mouser=FakeMouser([_mouser_listing()]),
            lcsc=FakeLCSC(),
        ),
    )
    assert res["ok"]
    assert res["sources"]["digikey"]["skipped"] == "set DIGIKEY_CLIENT_ID"
    assert res["best"]["source"] == "mouser"


def test_backend_crash_is_a_diagnostic():
    res = resolve_supply(
        "LM358DR",
        backend_factory=_factory(
            digikey=FakeDigiKey(raises=True),
            mouser=FakeMouser([_mouser_listing()]),
            lcsc=FakeLCSC(),
        ),
    )
    assert "digikey exploded" in res["sources"]["digikey"]["error"]
    assert res["best"]["source"] == "mouser"


def test_backend_error_meta_is_surfaced():
    res = resolve_supply(
        "LM358DR", sources=["digikey"],
        backend_factory=_factory(
            digikey=FakeDigiKey([], error="HTTP 429 rate limited"),
        ),
    )
    assert res["sources"]["digikey"]["error"] == "HTTP 429 rate limited"
    assert res["offers"] == []
    assert res["best"] is None
    assert res["rationale"] == "no offers found"


def test_unknown_source_name_is_skipped():
    res = resolve_supply(
        "X", sources=["octopart"],
        backend_factory=_factory(),
    )
    assert "unknown supply source" in res["sources"]["octopart"]["skipped"]


def test_default_sources_order():
    assert DEFAULT_SUPPLY_ORDER == ("digikey", "mouser", "lcsc")


def test_deterministic_tiebreak_on_mpn():
    a = _dk_listing(mpn="AAA", price=0.10)
    b = _dk_listing(mpn="BBB", price=0.10)
    res1 = resolve_supply("X", sources=["digikey"],
                          backend_factory=_factory(digikey=FakeDigiKey([b, a])))
    res2 = resolve_supply("X", sources=["digikey"],
                          backend_factory=_factory(digikey=FakeDigiKey([a, b])))
    assert [o["mpn"] for o in res1["offers"]] == ["AAA", "BBB"]
    assert res1["offers"] == res2["offers"]


# --- LCSC annotation (JLCPCB BOM wiring) ---------------------------------------------


def _circuit():
    return {
        "parts": [
            {"ref": "U1", "value": "LM358DR", "footprint": "SOIC-8"},
            {"ref": "R1", "value": "10k", "footprint": "0603",
             "properties": {"MPN": "RC0603FR-0710KL"}},
            {"ref": "C1", "value": "100n", "footprint": "0603",
             "properties": {"LCSC": "C14663"}},
            {"ref": "TP1", "value": "DNP", "footprint": "0603"},
        ],
        "nets": [],
    }


def test_annotate_lcsc_part_numbers():
    circuit = _circuit()
    annotated, report = annotate_lcsc_part_numbers(
        circuit,
        backend_factory=_factory(lcsc=FakeLCSC({
            "LM358DR": "C7950", "RC0603FR-0710KL": "C98220",
        })),
    )
    by_ref = {p["ref"]: p for p in annotated["parts"]}
    assert by_ref["U1"]["properties"]["LCSC"] == "C7950"
    assert by_ref["R1"]["properties"]["LCSC"] == "C98220"  # via MPN property
    assert by_ref["C1"]["properties"]["LCSC"] == "C14663"  # untouched
    assert "LCSC" not in by_ref["TP1"].get("properties", {})
    assert {r["ref"] for r in report["resolved"]} == {"U1", "R1"}
    assert {s["ref"] for s in report["skipped"]} == {"C1", "TP1"}
    # input not mutated
    assert "LCSC" not in _circuit()["parts"][0].get("properties", {})
    assert "properties" not in circuit["parts"][0]


def test_annotate_reports_unresolved():
    annotated, report = annotate_lcsc_part_numbers(
        {"parts": [{"ref": "U1", "value": "NOPE-123"}], "nets": []},
        backend_factory=_factory(lcsc=FakeLCSC({})),
    )
    assert report["resolved"] == []
    (miss,) = report["unresolved"]
    assert miss["ref"] == "U1" and "no match" in miss["reason"]


def test_annotate_unavailable_backend():
    annotated, report = annotate_lcsc_part_numbers(
        _circuit(),
        backend_factory=_factory(lcsc=FakeLCSC(ok=False, why="not installed")),
    )
    assert "not installed" in report["error"]
    assert all("LCSC" not in p.get("properties", {})
               for p in annotated["parts"] if p["ref"] != "C1")


# --- JLC assembly-catalog enrichment (issue SR-85, opt-in) -----------------------------


class FakeJlcLookup:
    """jlc_catalog-lookup stub: {code: result-dict | Exception}; counts calls."""

    def __init__(self, mapping=None):
        self._mapping = mapping or {}
        self.calls = []

    def __call__(self, code):
        self.calls.append(code)
        entry = self._mapping.get(code)
        if isinstance(entry, Exception):
            raise entry
        if entry is None:
            return {"ok": True, "code": code, "found": False, "part": None,
                    "source": "live", "note": "not in catalog"}
        return entry


def _jlc_found(code, lib="basic", preferred=False, stock=1000, moq=20):
    return {"ok": True, "code": code, "found": True, "source": "live",
            "part": {"lcsc": code, "library_type": lib, "preferred": preferred,
                     "assembly_stock": stock, "assembly_moq": moq,
                     "price_tiers": [{"qty_from": 1, "qty_to": None,
                                      "unit_price": 0.01}]}}


def test_jlc_enrichment_attaches_assembly_block():
    lookup = FakeJlcLookup({"C7950": _jlc_found("C7950", lib="extended")})
    res = resolve_supply(
        "LM358DR", sources=["lcsc"],
        backend_factory=_factory(lcsc=FakeLCSC({"LM358DR": "C7950"})),
        jlc_catalog=True, jlc_lookup=lookup,
    )
    (offer,) = res["offers"]
    assert offer["jlc_assembly"] == {
        "library_type": "extended", "preferred": False,
        "assembly_stock": 1000, "assembly_moq": 20,
        "price_tiers": [{"qty_from": 1, "qty_to": None, "unit_price": 0.01}],
    }
    assert lookup.calls == ["C7950"]
    assert res["sources"]["lcsc"]["jlc_catalog"]["found"] is True
    # JLC data is persistable — the LCSC offer stays non-display-only
    assert offer["display_only"] is False


def test_jlc_enrichment_off_by_default():
    lookup = FakeJlcLookup({"C7950": _jlc_found("C7950")})
    res = resolve_supply(
        "LM358DR", sources=["lcsc"],
        backend_factory=_factory(lcsc=FakeLCSC({"LM358DR": "C7950"})),
        jlc_lookup=lookup,  # provided but gated off
    )
    (offer,) = res["offers"]
    assert "jlc_assembly" not in offer
    assert lookup.calls == []


def test_jlc_lookup_failure_never_blocks_resolution():
    lookup = FakeJlcLookup({"C7950": RuntimeError("endpoint down")})
    res = resolve_supply(
        "LM358DR", sources=["lcsc"],
        backend_factory=_factory(lcsc=FakeLCSC({"LM358DR": "C7950"})),
        jlc_catalog=True, jlc_lookup=lookup,
    )
    assert res["ok"] is True
    (offer,) = res["offers"]           # the offer still ships…
    assert offer["source_pn"] == "C7950"
    assert "jlc_assembly" not in offer  # …just without the block
    assert "endpoint down" in res["sources"]["lcsc"]["jlc_catalog"]["error"]


def test_jlc_not_found_is_a_note_not_a_block():
    lookup = FakeJlcLookup()  # every code → found=False
    res = resolve_supply(
        "LM358DR", sources=["lcsc"],
        backend_factory=_factory(lcsc=FakeLCSC({"LM358DR": "C7950"})),
        jlc_catalog=True, jlc_lookup=lookup,
    )
    (offer,) = res["offers"]
    assert "jlc_assembly" not in offer
    diag = res["sources"]["lcsc"]["jlc_catalog"]
    assert diag["found"] is False and "not in catalog" in diag["note"]


def test_annotate_with_jlc_catalog_reports_summary():
    lookup = FakeJlcLookup({
        "C7950": _jlc_found("C7950", lib="basic"),
        "C98220": _jlc_found("C98220", lib="extended"),
        # C14663 (pre-set on C1) → not found via default mapping
    })
    annotated, report = annotate_lcsc_part_numbers(
        _circuit(),
        backend_factory=_factory(lcsc=FakeLCSC({
            "LM358DR": "C7950", "RC0603FR-0710KL": "C98220",
        })),
        jlc_catalog=True, jlc_lookup=lookup,
    )
    jlc = report["jlc_catalog"]
    # every stamped code — including the pre-existing C14663 — was looked up
    assert sorted(lookup.calls) == ["C14663", "C7950", "C98220"]
    assert jlc["refs"] == {"U1": "C7950", "R1": "C98220", "C1": "C14663"}
    s = jlc["summary"]
    assert s["basic"] == 1 and s["extended"] == 1 and s["not_in_catalog"] == 1
    assert s["extended_feeder_fee_usd"] == 3.0


def test_annotate_jlc_enrichment_survives_lcsc_backend_outage():
    """Pre-stamped codes still get catalog data when the resolver is down."""
    lookup = FakeJlcLookup({"C14663": _jlc_found("C14663")})
    annotated, report = annotate_lcsc_part_numbers(
        _circuit(),
        backend_factory=_factory(lcsc=FakeLCSC(ok=False, why="not installed")),
        jlc_catalog=True, jlc_lookup=lookup,
    )
    assert "not installed" in report["error"]
    assert report["jlc_catalog"]["summary"]["basic"] == 1
    assert lookup.calls == ["C14663"]


def test_annotate_jlc_bad_code_is_per_part_diagnostic():
    lookup = FakeJlcLookup({"C14663": ValueError("not an LCSC part code")})
    annotated, report = annotate_lcsc_part_numbers(
        {"parts": [{"ref": "C1", "properties": {"LCSC": "C14663"}}]},
        backend_factory=_factory(lcsc=FakeLCSC({})),
        jlc_catalog=True, jlc_lookup=lookup,
    )
    res = report["jlc_catalog"]["parts"]["C14663"]
    assert res["ok"] is False and "not an LCSC part code" in res["error"]
    assert report["jlc_catalog"]["summary"]["lookup_errors"] == 1


# --- find_parts_all: unified cross-vendor keyword search (SR-252) --------------------


from kicad_mcp.footprints.supply import find_parts_all


def test_find_parts_all_merges_dedupes_shared_mpn_across_vendors():
    """Same MPN from DigiKey + Mouser + LCSC collapses to one candidate that
    carries every distributor's offer and vendor name."""
    res = find_parts_all(
        "LM358DR",
        backend_factory=_factory(
            digikey=FakeDigiKey([_dk_listing(mpn="LM358DR", stock=1000, price=0.30)]),
            mouser=FakeMouser([_mouser_listing(mpn="LM358DR", stock=500, price=0.45)]),
            lcsc=FakeLCSC({"LM358DR": "C7950"}),
        ),
    )
    assert res["ok"] is True
    assert res["count"] == 1                       # deduped, not 3 rows
    (cand,) = res["candidates"]
    assert cand["mpn"] == "LM358DR"
    assert cand["sources"] == ["digikey", "lcsc", "mouser"]
    assert len(cand["vendor_offers"]) == 3
    # Primary (top-level triage fields) is DigiKey — cheapest in-stock offer.
    assert cand["quantity_available"] == 1000
    assert cand["unit_price"] == 0.30
    # The LCSC offer surfaces the resolved LCSC part number.
    lcsc_offer = next(o for o in cand["vendor_offers"] if o["source"] == "lcsc")
    assert lcsc_offer["source_pn"] == "C7950" and lcsc_offer["id_only"] is True
    # Mouser data merged in → ToS display-only flag + attribution present.
    assert res["display_only"] is True and "attribution" in res
    assert cand["display_only"] is True
    # Per-vendor raw-count summary.
    assert res["sources"]["digikey"]["returned"] == 1
    assert res["sources"]["mouser"]["returned"] == 1


def test_find_parts_all_ranks_in_stock_first():
    """A merged candidate with stock ranks ahead of a zero-stock one."""
    res = find_parts_all(
        "op amp",
        sources=["digikey"],
        backend_factory=_factory(
            digikey=FakeDigiKey([
                _dk_listing(mpn="OUT-OF-STOCK", stock=0),
                _dk_listing(mpn="IN-STOCK", stock=1000),
            ]),
        ),
    )
    mpns = [c["mpn"] for c in res["candidates"]]
    assert mpns[0] == "IN-STOCK"
    assert mpns == ["IN-STOCK", "OUT-OF-STOCK"]


def test_find_parts_all_degrades_when_one_backend_raises():
    """One vendor exploding never sinks the others."""
    res = find_parts_all(
        "LM358DR",
        backend_factory=_factory(
            digikey=FakeDigiKey(raises=True),
            mouser=FakeMouser([_mouser_listing(mpn="LM358DR")]),
        ),
    )
    assert res["ok"] is True
    assert "digikey exploded" in res["sources"]["digikey"]["error"]
    # Mouser's result still comes through.
    assert res["count"] == 1
    assert res["candidates"][0]["mpn"] == "LM358DR"
    assert res["sources"]["mouser"]["returned"] == 1


def test_find_parts_all_surfaces_lcsc_keyword_limitation():
    """LCSC has no parametric keyword search — the limitation is explicit."""
    res = find_parts_all(
        "LM358DR",
        sources=["lcsc"],
        backend_factory=_factory(lcsc=FakeLCSC({"LM358DR": "C7950"})),
    )
    lcsc_meta = res["sources"]["lcsc"]
    assert lcsc_meta["searched"] is True
    assert lcsc_meta["keyword_search"] is False
    assert "single best LCSC part number" in lcsc_meta["note"]
    # Still contributes the ID-only candidate best-effort.
    assert res["count"] == 1
    (cand,) = res["candidates"]
    assert cand["vendor_offers"][0]["source_pn"] == "C7950"
    assert cand["quantity_available"] is None      # ID-only: no stock/price


def test_find_parts_all_missing_credentials_is_a_skip_not_a_failure():
    """A backend reporting unavailable() is skipped with a diagnostic."""
    res = find_parts_all(
        "LM358DR",
        backend_factory=_factory(
            digikey=FakeDigiKey(ok=False, why="DIGIKEY_CLIENT_ID not set"),
            mouser=FakeMouser([_mouser_listing(mpn="LM358DR")]),
        ),
    )
    assert res["ok"] is True
    assert res["sources"]["digikey"]["searched"] is False
    assert "DIGIKEY_CLIENT_ID" in res["sources"]["digikey"]["skipped"]
    assert res["count"] == 1
