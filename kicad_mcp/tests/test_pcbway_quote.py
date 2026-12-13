"""Issue SR-262 (PCBWay half): fixture-parsed quotes, key gating, redaction.

No live network in the default suite — the transport seam is stubbed with
a response shaped per the PcbQuotation schema (api-partner.pcbway.com/Help,
captured 2026-07-16). A live round-trip would need a partner key and gets
a deselected marker once one exists.
"""
from __future__ import annotations

import urllib.error

import pytest

from kicad_mcp.quoting import FabQuoteBackend, FabQuoteError, QuoteSpec
from kicad_mcp.quoting.pcbway import PcbwayQuoteBackend, _build_body

# Response shaped after the documented PcbQuotation schema.
FIXTURE_RESPONSE = {
    "Status": "ok",
    "ErrorText": "",
    "Code": 200,
    "priceList": [
        {"BuildDays": 3, "BuildText": "3 days", "Express": False,
         "Price": 52.0, "Standard": True},
        {"BuildDays": 1, "BuildText": "24 hours", "Express": True,
         "Price": 89.0, "Standard": False},
    ],
    "Shipping": {"ShipCost": 21.0, "ShipDays": "3-5", "Weight": 1.2,
                 "IsRas": False},
}


def _spec(**kw) -> QuoteSpec:
    base = dict(quantity=10, board_width_mm=100.0, board_height_mm=100.0,
                area_mm2=10000.0, layers=2, surface_finish="HASL",
                thickness_mm=1.6)
    base.update(kw)
    return QuoteSpec(**base)


def _backend(tmp_path, response=FIXTURE_RESPONSE, **kw):
    calls = []

    def transport(body, api_key, **_):
        calls.append((body, api_key))
        if isinstance(response, Exception):
            raise response
        return response

    b = PcbwayQuoteBackend(api_key=kw.pop("api_key", "test-key-123"),
                           cache_dir=tmp_path / "cache",
                           transport=transport,
                           sleep=lambda s: None, **kw)
    return b, calls


def test_protocol_and_key_gating(tmp_path, monkeypatch):
    b, _ = _backend(tmp_path)
    assert isinstance(b, FabQuoteBackend)
    assert b.available() == (True, "api key configured")

    monkeypatch.delenv("PCBWAY_API_KEY", raising=False)
    unconfigured = PcbwayQuoteBackend(cache_dir=tmp_path / "c2")
    ok, why = unconfigured.available()
    assert ok is False
    assert "PCBWAY_API_KEY" in why
    with pytest.raises(FabQuoteError, match="unavailable"):
        unconfigured.quote(_spec())


def test_env_key_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("PCBWAY_API_KEY", "env-key")
    b = PcbwayQuoteBackend(cache_dir=tmp_path)
    assert b.available()[0] is True


def test_fixture_quote_parses(tmp_path):
    b, calls = _backend(tmp_path)
    q = b.quote(_spec())

    assert q.backend == "pcbway"
    assert q.currency == "USD"
    # Standard row wins over the express upsell.
    assert q.total_price == pytest.approx(52.0)
    assert q.qty == 10
    assert q.unit_price == pytest.approx(5.2)
    assert q.lead_time_days == 3
    assert q.display_only is False
    assert q.meta["shipping"]["cost"] == pytest.approx(21.0)
    assert len(q.meta["express_options"]) == 2

    body, key = calls[0]
    assert key == "test-key-123"
    assert body["Layers"] == 2
    assert body["Qty"] == 10
    assert body["SurfaceFinish"] == "HASL with lead"
    assert body["Material"] == "FR-4"
    assert body["ImpedanceControl"] == "No"


def test_body_mapping_process_axes():
    warnings: list[str] = []
    body = _build_body(
        _spec(layers=6, surface_finish="ENIG", controlled_impedance=True,
              has_microvia=True, outer_copper_oz=2.0, min_track_mm=0.09,
              min_space_mm=0.09, min_drill_mm=0.2, quantity=12),
        warnings)
    assert body["Layers"] == 6
    assert body["SurfaceFinish"] == "Immersion gold"
    assert body["ImpedanceControl"] == "Yes"
    assert body["Material"] == "HDI"
    assert body["FinishedCopper"] == "2 oz Cu"
    # 0.09 mm ≈ 3.5 mil → the 3/3mil tier.
    assert body["MinTrackSpacing"] == "3/3mil"
    assert body["MinHoleSize"] == pytest.approx(0.2)
    # qty 12 snaps up to the 15 tier, with a warning.
    assert body["Qty"] == 15
    assert any("quantity tiers" in w for w in warnings)


def test_unsupported_layers_raise():
    with pytest.raises(ValueError, match="layer counts"):
        _build_body(_spec(layers=16), [])


def test_caching_and_ttl(tmp_path):
    b, calls = _backend(tmp_path)
    q1 = b.quote(_spec())
    q2 = b.quote(_spec())
    assert len(calls) == 1                      # second quote from cache
    assert q2.meta.get("served_from_cache") is True
    assert q1.unit_price == q2.unit_price

    # A different spec is a different cache key.
    b.quote(_spec(layers=4))
    assert len(calls) == 2


def test_errors_not_cached_and_key_redacted(tmp_path):
    err = urllib.error.URLError("boom test-key-123 leaked")
    b, calls = _backend(tmp_path, response=err, retries=2)
    with pytest.raises(FabQuoteError) as ei:
        b.quote(_spec())
    assert "test-key-123" not in str(ei.value)
    assert "***" in str(ei.value)
    assert len(calls) == 2                      # retried, nothing cached
    assert not list((tmp_path / "cache").glob("*.json")) \
        or not (tmp_path / "cache").exists()


def test_vendor_error_envelope(tmp_path):
    b, _ = _backend(tmp_path, response={"Status": "error",
                                        "ErrorText": "bad size"})
    with pytest.raises(FabQuoteError, match="bad size"):
        b.quote(_spec())


def test_no_price_rows(tmp_path):
    b, _ = _backend(tmp_path, response={"Status": "ok", "priceList": []})
    with pytest.raises(FabQuoteError, match="no price rows"):
        b.quote(_spec())
