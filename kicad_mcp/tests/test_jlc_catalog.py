"""JLC assembly-catalog backend tests (issue SR-85).

No network. The live-endpoint fixtures under ``tests/data/jlc_catalog/``
are REAL responses recorded 2026-07-01 from
``POST jlcpcb.com/.../smtGood/selectSmtComponentList`` (see the module
docstring of ``kicad_mcp.footprints.jlc_catalog`` for the verified flow):

- ``C25804.json``    — basic 10k 0603 resistor (componentLibraryType=base)
- ``C1525.json``     — basic 100nF 0402 cap (base)
- ``C1396897.json``  — extended Vishay resistor (expand), 0 assembly stock
- ``C999999999_fuzzy_mismatch.json`` — the fuzzy-search trap: querying a
  nonexistent code returned a DIFFERENT part (C1396897). The backend must
  treat this as *not found*.

The snapshot fallback is tested against a synthetic SQLite DB with Bouni's
``parts`` FTS5 schema — never the real multi-hundred-MB download.
"""
from __future__ import annotations

import json
import sqlite3
import urllib.error
import zipfile
from pathlib import Path

import pytest

from kicad_mcp.footprints.jlc_catalog import (
    EXTENDED_FEEDER_FEE_USD,
    JlcCatalog,
    JlcCatalogError,
    _parse_snapshot_price,
    download_jlc_snapshot,
    summarize_jlc_lookups,
)
from tests import _withheld_data

FIXTURES = Path(__file__).parent / "data" / "jlc_catalog"


# --- helpers ---------------------------------------------------------------------


def _fixture(name: str) -> dict:
    _withheld_data.require(FIXTURES / name)   # captured JLC responses (SR-3571)
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FixtureTransport:
    """Transport stub serving recorded envelopes; counts calls."""

    def __init__(self, mapping: dict):
        self._mapping = mapping
        self.calls: list = []

    def __call__(self, code: str) -> dict:
        self.calls.append(code)
        entry = self._mapping[code]
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, str):
            return _fixture(entry)
        return entry


def _catalog(tmp_path, transport, **kw) -> JlcCatalog:
    kw.setdefault("cache_dir", tmp_path / "cache")
    kw.setdefault("snapshot_path", tmp_path / "no-snapshot.db")
    kw.setdefault("sleep", lambda s: None)
    return JlcCatalog(transport=transport, **kw)


_SNAPSHOT_COLUMNS = (
    "LCSC Part", "First Category", "Second Category", "MFR.Part", "Package",
    "Solder Joint", "Manufacturer", "Library Type", "Description",
    "Datasheet", "Price", "Stock",
)


def _make_snapshot(path: Path, rows: list) -> None:
    """Synthetic Bouni ``parts-fts5.db``: same table/columns, tiny data."""
    con = sqlite3.connect(path)
    try:
        cols = ", ".join(f'"{c}"' for c in _SNAPSHOT_COLUMNS)
        con.execute(f"CREATE VIRTUAL TABLE parts USING fts5({cols})")
        placeholders = ", ".join("?" for _ in _SNAPSHOT_COLUMNS)
        con.executemany(f"INSERT INTO parts VALUES ({placeholders})", rows)
        con.commit()
    finally:
        con.close()


def _snapshot_row(code: str, lib_type: str, stock: str = "500",
                  price: str = "1-199:0.05,200-:0.04") -> tuple:
    return (code, "Resistors", "Chip Resistor", f"MPN-{code}", "0603", "2",
            "TestCorp", lib_type, f"test part {code}",
            f"https://example.com/{code}.pdf", price, stock)


# --- live-path normalization (recorded fixtures) -----------------------------------


def test_c25804_is_basic_with_stock_and_tiers(tmp_path):
    t = FixtureTransport({"C25804": "C25804.json"})
    res = _catalog(tmp_path, t).lookup("C25804")
    assert res["ok"] and res["found"] and res["source"] == "live"
    part = res["part"]
    assert part["lcsc"] == "C25804"
    assert part["library_type"] == "basic"
    assert part["library_type_raw"] == "base"
    assert part["preferred"] is False
    assert part["assembly_stock"] > 100_000
    assert part["assembly_moq"] == 20
    assert part["manufacturer"] == "UNI-ROYAL(Uniroyal Elec)"
    assert part["mpn"] == "0603WAF1002T5E"
    tiers = part["price_tiers"]
    assert tiers[0] == {"qty_from": 1, "qty_to": 999, "unit_price": 0.0017}
    assert tiers[-1]["qty_to"] is None  # endNumber: -1 → open-ended top tier
    assert all(t0["qty_from"] <= t1["qty_from"]
               for t0, t1 in zip(tiers, tiers[1:]))


def test_c1396897_is_extended_zero_stock(tmp_path):
    t = FixtureTransport({"C1396897": "C1396897.json"})
    res = _catalog(tmp_path, t).lookup("C1396897")
    assert res["ok"] and res["found"]
    part = res["part"]
    assert part["library_type"] == "extended"
    assert part["library_type_raw"] == "expand"
    assert part["assembly_stock"] == 0
    assert part["assembly_moq"] == 2


def test_fuzzy_mismatch_is_reported_not_found(tmp_path):
    """Live-observed trap: querying nonexistent C999999999 returns C1396897.

    The backend must verify the echoed componentCode and report a miss —
    never silently hand back the wrong part.
    """
    t = FixtureTransport({"C999999999": "C999999999_fuzzy_mismatch.json"})
    res = _catalog(tmp_path, t).lookup("C999999999")
    assert res["ok"] is True
    assert res["found"] is False
    assert res["part"] is None
    assert "C1396897" in res["note"] and "fuzzy" in res["note"]


def test_empty_hit_list_is_not_found(tmp_path):
    raw = {"code": 200, "message": None,
           "data": {"componentPageInfo": {"list": [], "total": 0}}}
    t = FixtureTransport({"C42": raw})
    res = _catalog(tmp_path, t).lookup("C42")
    assert res["ok"] is True and res["found"] is False
    assert "no hits" in res["note"]


def test_shape_drift_is_structured_error(tmp_path):
    """A changed envelope must produce ok=False + an explanation — not a
    silent None and not an exception."""
    t = FixtureTransport({"C1": {"code": 500, "message": "oops"},
                          "C2": ["not", "an", "object"],
                          "C3": {"code": 200, "data": {"componentPageInfo": {}}}})
    cat = _catalog(tmp_path, t)
    for code in ("C1", "C2", "C3"):
        res = cat.lookup(code)
        assert res["ok"] is False and res["found"] is False
        assert "unexpected response shape" in res["error"]
    # shape errors carry the envelope diagnostics where available
    assert "500" in cat.lookup("C1")["error"]


def test_unknown_library_type_is_flagged_not_guessed(tmp_path):
    raw = _fixture("C25804.json")
    raw["data"]["componentPageInfo"]["list"][0]["componentLibraryType"] = "weird"
    t = FixtureTransport({"C25804": raw})
    res = _catalog(tmp_path, t).lookup("C25804")
    part = res["part"]
    assert part["library_type"] is None
    assert part["library_type_raw"] == "weird"
    assert "unrecognized" in part["note"]


def test_exact_code_required():
    with pytest.raises(JlcCatalogError, match="exact 'C<digits>'"):
        JlcCatalog(transport=lambda c: {}).lookup("LM358DR")
    with pytest.raises(JlcCatalogError):
        JlcCatalog(transport=lambda c: {}).lookup("")


# --- retry / backoff -----------------------------------------------------------


def test_unreachable_endpoint_retries_then_structured_error(tmp_path):
    calls, sleeps = [], []

    def transport(code):
        calls.append(code)
        raise urllib.error.URLError("connection refused")

    cat = JlcCatalog(transport=transport, cache_dir=tmp_path / "c",
                     snapshot_path=tmp_path / "none.db",
                     retries=3, sleep=sleeps.append)
    res = cat.lookup("C25804")
    assert res["ok"] is False
    assert "unreachable after 3 attempts" in res["error"]
    assert "connection refused" in res["error"]
    assert len(calls) == 3
    # exponential backoff between attempts (2s, 4s); rate-limit waits may
    # add small extra sleeps but the backoff ones must be present
    assert 2.0 in sleeps and 4.0 in sleeps
    # and the caller is told how to get the offline fallback
    assert "download_jlc_snapshot" in res["note"]


def test_transient_failure_then_success(tmp_path):
    attempts = []

    def transport(code):
        attempts.append(code)
        if len(attempts) < 2:
            raise urllib.error.URLError("blip")
        return _fixture("C25804.json")

    res = _catalog(tmp_path, transport).lookup("C25804")
    assert res["ok"] and res["found"]
    assert len(attempts) == 2


# --- TTL cache ------------------------------------------------------------------


def test_second_lookup_served_from_cache(tmp_path):
    t = FixtureTransport({"C25804": "C25804.json"})
    cat = _catalog(tmp_path, t)
    first = cat.lookup("C25804")
    second = cat.lookup("C25804")
    assert len(t.calls) == 1
    assert first["source"] == "live" and second["source"] == "cache"
    assert second["part"] == first["part"]
    # a fresh instance over the same cache dir also hits the cache
    cat2 = _catalog(tmp_path, t)
    assert cat2.lookup("C25804")["source"] == "cache"
    assert len(t.calls) == 1


def test_expired_ttl_refetches(tmp_path):
    t = FixtureTransport({"C25804": "C25804.json"})
    _catalog(tmp_path, t).lookup("C25804")
    expired = _catalog(tmp_path, t, ttl_hours=0.0)
    assert expired.lookup("C25804")["source"] == "live"
    assert len(t.calls) == 2


def test_failures_are_never_cached(tmp_path):
    flaky: dict = {"C25804": urllib.error.URLError("down")}
    t = FixtureTransport(flaky)
    cat = _catalog(tmp_path, t, retries=1)
    assert cat.lookup("C25804")["ok"] is False
    flaky["C25804"] = "C25804.json"  # endpoint recovers
    res = cat.lookup("C25804")
    assert res["ok"] and res["source"] == "live"


def test_not_found_is_cached(tmp_path):
    """Misses are cached too — a BOM full of unknown codes must not hammer
    the endpoint on every rerun."""
    t = FixtureTransport({"C999999999": "C999999999_fuzzy_mismatch.json"})
    cat = _catalog(tmp_path, t)
    assert cat.lookup("C999999999")["found"] is False
    assert cat.lookup("C999999999")["source"] == "cache"
    assert len(t.calls) == 1


# --- snapshot fallback -----------------------------------------------------------


def test_snapshot_fallback_when_live_fails(tmp_path):
    db = tmp_path / "parts-fts5.db"
    _make_snapshot(db, [_snapshot_row("C25804", "Basic"),
                        _snapshot_row("C7777", "Extended", stock="0")])

    def dead(code):
        raise urllib.error.URLError("offline")

    cat = _catalog(tmp_path, dead, snapshot_path=db, retries=1)
    res = cat.lookup("C25804")
    assert res["ok"] and res["found"] and res["source"] == "snapshot"
    part = res["part"]
    assert part["library_type"] == "basic"
    assert part["assembly_stock"] == 500
    assert part["assembly_moq"] is None  # not in the snapshot schema
    assert part["price_tiers"] == [
        {"qty_from": 1, "qty_to": 199, "unit_price": 0.05},
        {"qty_from": 200, "qty_to": None, "unit_price": 0.04},
    ]
    assert "live endpoint failed" in res["note"]

    ext = cat.lookup("C7777")
    assert ext["part"]["library_type"] == "extended"
    assert ext["part"]["assembly_stock"] == 0

    miss = cat.lookup("C123")
    assert miss["ok"] and miss["found"] is False
    assert "snapshot" in miss["note"]


def test_snapshot_preferred_reports_type_unknown(tmp_path):
    """Bouni folds JLC's preferred flag into Library Type='Preferred' —
    basic-vs-extended is genuinely unknown there; don't guess."""
    db = tmp_path / "parts-fts5.db"
    _make_snapshot(db, [_snapshot_row("C888", "Preferred")])

    def dead(code):
        raise urllib.error.URLError("offline")

    res = _catalog(tmp_path, dead, snapshot_path=db, retries=1).lookup("C888")
    part = res["part"]
    assert part["preferred"] is True
    assert part["library_type"] is None
    assert "Preferred" in part["note"]


def test_snapshot_missing_table_is_structured_error(tmp_path):
    db = tmp_path / "parts-fts5.db"
    sqlite3.connect(db).close()  # valid sqlite file, no parts table

    def dead(code):
        raise urllib.error.URLError("offline")

    res = _catalog(tmp_path, dead, snapshot_path=db, retries=1).lookup("C1")
    assert res["ok"] is False
    assert "snapshot query failed" in res["error"]


def test_snapshot_price_parser_tolerates_both_formats():
    assert _parse_snapshot_price("1-9:0.5,10-:0.4") == [
        {"qty_from": 1, "qty_to": 9, "unit_price": 0.5},
        {"qty_from": 10, "qty_to": None, "unit_price": 0.4},
    ]
    assert _parse_snapshot_price(
        '[{"qFrom": 1, "qTo": 9, "price": 0.5}, {"qFrom": 10, "qTo": null, "price": 0.4}]'
    ) == [
        {"qty_from": 1, "qty_to": 9, "unit_price": 0.5},
        {"qty_from": 10, "qty_to": None, "unit_price": 0.4},
    ]
    assert _parse_snapshot_price("") == []
    assert _parse_snapshot_price("garbage") == []
    assert _parse_snapshot_price(None) == []


def test_download_snapshot_reassembles_chunks(tmp_path):
    """Full chunked-download path against file:// URLs — no real network."""
    # Build the "published" artifacts: a zipped db split into 2 chunks.
    db_src = tmp_path / "src.db"
    _make_snapshot(db_src, [_snapshot_row("C25804", "Basic")])
    zip_whole = tmp_path / "whole.zip"
    with zipfile.ZipFile(zip_whole, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(db_src, "parts-fts5.db")
    blob = zip_whole.read_bytes()
    half = len(blob) // 2
    site = tmp_path / "site"
    site.mkdir()
    (site / "parts-fts5.db.zip.001").write_bytes(blob[:half])
    (site / "parts-fts5.db.zip.002").write_bytes(blob[half:])
    (site / "chunk_num_fts5.txt").write_text("2\n")

    dest = tmp_path / "landed" / "parts-fts5.db"
    out = download_jlc_snapshot(dest, base_url=site.as_uri())
    assert out["ok"], out
    assert out["chunks"] == 2 and Path(out["path"]) == dest
    # the landed DB is queryable through the normal fallback path
    def dead(code):
        raise urllib.error.URLError("offline")
    res = _catalog(tmp_path, dead, snapshot_path=dest, retries=1).lookup("C25804")
    assert res["found"] and res["part"]["library_type"] == "basic"


def test_download_snapshot_failure_is_structured(tmp_path):
    out = download_jlc_snapshot(
        tmp_path / "x.db", base_url=(tmp_path / "nonexistent").as_uri()
    )
    assert out["ok"] is False and "snapshot download failed" in out["error"]


# --- summaries -------------------------------------------------------------------


def test_summarize_counts_and_feeder_fee():
    def found(lib, preferred=False, stock=100):
        return {"ok": True, "found": True, "source": "live",
                "part": {"library_type": lib, "preferred": preferred,
                         "assembly_stock": stock}}

    results = {
        "C1": found("basic"),
        "C2": found("extended"),
        "C3": found("extended", stock=0),
        "C4": found("extended", preferred=True),   # preferred → no feeder fee
        "C5": found(None),
        "C6": {"ok": True, "found": False, "source": "cache",
               "note": "not in catalog"},
        "C7": {"ok": False, "found": False, "source": "live", "error": "down"},
    }
    s = summarize_jlc_lookups(results)
    assert s["parts_total"] == 7
    assert s["basic"] == 1
    assert s["extended"] == 3
    assert s["preferred"] == 1
    assert s["unknown_type"] == 1
    assert s["not_in_catalog"] == 1
    assert s["lookup_errors"] == 1
    assert s["extended_feeder_fee_usd"] == 2 * EXTENDED_FEEDER_FEE_USD
    assert s["out_of_assembly_stock"] == ["C3"]
    assert s["sources"] == {"live": 6, "cache": 1}
