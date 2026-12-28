"""JLCPCB assembly-catalog lookups: basic/extended flag + assembly stock.

Issue SR-85's remaining leg. LCSC's catalog surfaces (EasyEDA API) do not carry
JLCPCB's *assembly* attributes — whether a part is a **basic** (no feeder fee)
or **extended** (per-part feeder fee) library part, how much JLC assembly
stock exists, and the assembly MOQ. Those live only in JLCPCB's own parts
catalog. This module wires two sources behind one lookup:

1. **Primary — the unauthenticated JLCPCB web XHR API** (the same backend
   ``jlcpcb.com/parts`` uses, and what Bouni/kicad-jlcpcb-tools +
   CDFER's scraper depend on). Flow, live-verified 2026-07-01:

   - ``GET  .../smtGood/getXSRFToken`` → HTTP **404 by design**, but it sets
     the ``XSRF-TOKEN`` cookie; echo it back as the ``x-xsrf-token`` header
     plus the cookie jar.
   - ``POST .../smtGood/selectSmtComponentList`` with
     ``{"keyword": "<C-code>", "currentPage": 1, "pageSize": 1,
     "componentLibraryType": ""}`` →
     ``data.componentPageInfo.list[0]``: ``componentLibraryType``
     (``"base"``/``"expand"``), ``stockCount``, ``componentPrices[]``
     (tiered), ``preferredComponentFlag``, ``leastPatchNumber`` (assembly
     MOQ).

   **The keyword search is fuzzy** — a nonexistent code can return a
   *different* part (live-observed: ``C999999999`` → ``C1396897``). Every
   hit is therefore verified against the queried code; a mismatch is
   reported as *not found*, never silently returned.

2. **Fallback — Bouni's ``parts-fts5.db`` snapshot** (daily-rebuilt SQLite
   published chunked on GitHub Pages, itself refreshed from source 1).
   Used automatically when the live endpoint fails *and* the snapshot is
   already on disk. Downloading it is an explicit user action (hundreds of
   MB) — see :func:`download_jlc_snapshot`.

Politeness/robustness contract (the endpoint is an undocumented internal
API): exact C-code point lookups only here (:mod:`.jlc_series` reads one
maker's series by its part-number prefix, page by page), an on-disk TTL cache (default 24 h —
parts migrate basic↔extended), serialized requests with a minimum interval,
exponential backoff on transient failures, and **honest structured errors**
— an unreachable endpoint or a shape change produces
``{"ok": False, "error": ...}``, never a silent ``None``.

ToS note: unlike Mouser search results, JLC catalog data carries no
display-only restriction in our pipeline — it is fine to persist into BOMs
(that is its whole purpose here).
"""
from __future__ import annotations

import datetime as _dt
import http.cookiejar
import json
import re
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

__all__ = [
    "JlcCatalog",
    "JlcCatalogError",
    "download_jlc_snapshot",
    "snapshot_default_path",
    "summarize_jlc_lookups",
    "EXTENDED_FEEDER_FEE_USD",
    "spaced_request",
]


_JLC_BASE = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood"
_XSRF_URL = _JLC_BASE + "/getXSRFToken"
_SEARCH_URL = _JLC_BASE + "/selectSmtComponentList"

_BOUNI_BASE_URL = "https://bouni.github.io/kicad-jlcpcb-tools"

_USER_AGENT = "kicad_mcp/0.0.1 (+https://github.com/gchen19/SilkRein)"

_LCSC_CODE_RE = re.compile(r"^C\d+$", re.IGNORECASE)

# JLCPCB's published per-unique-extended-part feeder/loading fee (USD). Used
# only for the "extended-feeder-fee exposure" estimate in summaries — the
# authoritative number is whatever JLC quotes at order time.
EXTENDED_FEEDER_FEE_USD = 3.0

# Politeness: never hit the live endpoint more often than this (seconds).
_MIN_REQUEST_INTERVAL_S = 0.5

# Module-level serialization of live requests (the JlcCatalog instances all
# funnel through one lock so parallel callers can't stampede the endpoint).
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST_TS = 0.0


class JlcCatalogError(RuntimeError):
    """Raised for *caller* errors (bad C-code); transport errors are returned
    as structured ``{"ok": False, "error": ...}`` results instead."""


def _utcnow_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


# --- low-level HTTP boundary -------------------------------------------------
#
# Module-scope so tests can stub the network at one seam
# (``patch("kicad_mcp.footprints.jlc_catalog._live_search")``) while the
# normalization / caching / fallback logic stays exercised. ``JlcCatalog``
# also accepts a ``transport=`` callable for object-level injection.


def _open_session(timeout: float) -> tuple[urllib.request.OpenerDirector, str]:
    """A cookie session and its XSRF token. The bootstrap endpoint 404s by
    design but sets the cookie."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    req = urllib.request.Request(_XSRF_URL, headers={"User-Agent": _USER_AGENT})
    try:
        opener.open(req, timeout=timeout).close()
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        e.close()
    token = next((c.value for c in jar if c.name == "XSRF-TOKEN"), None)
    if not token:
        raise urllib.error.URLError(
            "XSRF bootstrap did not set an XSRF-TOKEN cookie "
            "(JLCPCB session flow may have changed)"
        )
    return opener, token


def _post_search(session: tuple, body: Mapping[str, Any], *, timeout: float) -> dict:
    """One ``selectSmtComponentList`` call on an open session."""
    opener, token = session
    req = urllib.request.Request(
        _SEARCH_URL, data=json.dumps(body).encode("utf-8"), method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "x-xsrf-token": token,
            "User-Agent": _USER_AGENT,
        },
    )
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _live_search(code: str, *, timeout: float = 30.0) -> dict:
    """One XSRF-bootstrapped ``selectSmtComponentList`` call. Returns the
    parsed JSON envelope; raises ``urllib.error.URLError`` /
    ``json.JSONDecodeError`` on transport-level failure."""
    return _post_search(_open_session(timeout), {
        "keyword": code,
        "currentPage": 1,
        "pageSize": 1,
        "componentLibraryType": "",
    }, timeout=timeout)


def spaced_request(call: Callable[[], Any], sleep: Callable[[float], None] = time.sleep) -> Any:
    """``call()`` under the module's one lock, at least the minimum interval
    after the last live request."""
    global _LAST_REQUEST_TS
    with _REQUEST_LOCK:
        wait = _MIN_REQUEST_INTERVAL_S - (time.monotonic() - _LAST_REQUEST_TS)
        if wait > 0:
            sleep(wait)
        try:
            return call()
        finally:
            _LAST_REQUEST_TS = time.monotonic()


# --- response normalization ---------------------------------------------------


def _normalize_library_type(raw: Optional[str]) -> Optional[str]:
    """JLC's wire values → our vocabulary. Unknown values → ``None`` (the
    caller records the raw value so shape drift is visible, not masked)."""
    return {"base": "basic", "expand": "extended"}.get((raw or "").strip().lower())


def _normalize_price_tiers(raw: Any) -> list:
    """``componentPrices[]`` → ``[{"qty_from", "qty_to", "unit_price"}]``.

    JLC uses ``endNumber: -1`` for the open-ended top tier → ``qty_to: None``.
    Malformed rows are skipped (tolerant parse), never fatal.
    """
    tiers = []
    for row in raw or []:
        if not isinstance(row, Mapping):
            continue
        try:
            start = int(row["startNumber"])
            end = int(row["endNumber"])
            price = float(row["productPrice"])
        except (KeyError, TypeError, ValueError):
            continue
        tiers.append({
            "qty_from": start,
            "qty_to": (None if end < 0 else end),
            "unit_price": price,
        })
    tiers.sort(key=lambda t: t["qty_from"])
    return tiers


def _normalize_hit(hit: Mapping) -> dict:
    """One ``componentPageInfo.list[]`` entry → the normalized part dict.

    Field mapping live-verified 2026-07-01 against C25804 / C1525 (basic)
    and C1396897 (extended); fixtures under ``tests/data/jlc_catalog/``.
    """
    raw_type = hit.get("componentLibraryType")
    part = {
        "lcsc": str(hit.get("componentCode") or ""),
        "library_type": _normalize_library_type(raw_type),
        "library_type_raw": raw_type,
        "preferred": bool(hit.get("preferredComponentFlag")),
        "assembly_stock": _maybe_int(hit.get("stockCount")),
        "assembly_moq": _maybe_int(hit.get("leastPatchNumber")),
        "price_tiers": _normalize_price_tiers(hit.get("componentPrices")),
        "mpn": hit.get("componentModelEn"),
        "manufacturer": hit.get("componentBrandEn"),
        "package": hit.get("componentSpecificationEn"),
        "description": hit.get("describe"),
        "product_url": hit.get("lcscGoodsUrl"),
        "datasheet_url": hit.get("dataManualUrl"),
    }
    if part["library_type"] is None and raw_type is not None:
        part["note"] = (
            f"unrecognized componentLibraryType {raw_type!r} "
            f"(expected 'base'/'expand'); treat basic/extended as unknown"
        )
    return part


def _maybe_int(v: Any) -> Optional[int]:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _parse_search_envelope(code: str, raw: Any) -> dict:
    """The live JSON envelope → a lookup result (see :meth:`JlcCatalog.lookup`).

    Never raises on shape drift — a malformed envelope becomes
    ``{"ok": False, "error": "unexpected response shape: ..."}`` so the
    caller can degrade honestly instead of crashing mid-BOM.
    """
    if not isinstance(raw, Mapping):
        return _err(code, f"unexpected response shape: not a JSON object "
                          f"({type(raw).__name__})")
    envelope_code = raw.get("code")
    data = raw.get("data")
    if not isinstance(data, Mapping):
        return _err(code, f"unexpected response shape: no 'data' object "
                          f"(envelope code={envelope_code!r}, "
                          f"message={raw.get('message')!r})")
    page = data.get("componentPageInfo")
    if not isinstance(page, Mapping) or not isinstance(page.get("list"), list):
        return _err(code, "unexpected response shape: no "
                          "'data.componentPageInfo.list' array "
                          f"(envelope code={envelope_code!r})")
    hits = page["list"]
    if not hits:
        return {
            "ok": True, "code": code, "found": False, "part": None,
            "source": "live", "fetched_at": _utcnow_iso(),
            "note": "not in the JLCPCB assembly catalog (search returned "
                    "no hits)",
        }
    part = _normalize_hit(hits[0])
    if part["lcsc"].upper() != code.upper():
        # Fuzzy-match trap (live-observed): the keyword search can return a
        # *different* part for an unknown code. That is a miss, not a hit.
        return {
            "ok": True, "code": code, "found": False, "part": None,
            "source": "live", "fetched_at": _utcnow_iso(),
            "note": f"not in the JLCPCB assembly catalog (fuzzy search "
                    f"returned unrelated part {part['lcsc']}; exact code "
                    f"has no entry)",
        }
    return {
        "ok": True, "code": code, "found": True, "part": part,
        "source": "live", "fetched_at": _utcnow_iso(),
    }


def _err(code: str, message: str) -> dict:
    return {"ok": False, "code": code, "found": False, "part": None,
            "source": "live", "error": message, "fetched_at": _utcnow_iso()}


# --- snapshot fallback (Bouni parts-fts5.db) ----------------------------------


def _cache_root() -> Path:
    import os
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".cache"
    return base / "kicad_mcp" / "jlc_catalog"


def snapshot_default_path() -> Path:
    """Where :func:`download_jlc_snapshot` lands the DB and where
    :class:`JlcCatalog` looks for it by default."""
    return _cache_root() / "parts-fts5.db"


def download_jlc_snapshot(
    dest: Optional[Path] = None,
    *,
    base_url: str = _BOUNI_BASE_URL,
    timeout: float = 60.0,
) -> dict:
    """Download + assemble Bouni's chunked ``parts-fts5.db`` snapshot.

    **Explicit user action** — the snapshot is hundreds of MB. Reads
    ``<base_url>/chunk_num_fts5.txt`` for the chunk count, fetches
    ``parts-fts5.db.zip.001…NNN``, concatenates them into one zip, and
    extracts the ``.db`` to ``dest`` (default
    :func:`snapshot_default_path`). Returns
    ``{"ok", "path", "chunks", "size_bytes"}`` or ``{"ok": False, "error"}``.
    """
    dest = Path(dest) if dest else snapshot_default_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    zip_tmp = dest.with_suffix(".zip.part")
    try:
        with urllib.request.urlopen(
            urllib.request.Request(f"{base_url}/chunk_num_fts5.txt",
                                   headers={"User-Agent": _USER_AGENT}),
            timeout=timeout,
        ) as resp:
            n_chunks = int(resp.read().decode("utf-8").strip())
        with zip_tmp.open("wb") as out:
            for i in range(1, n_chunks + 1):
                url = f"{base_url}/parts-fts5.db.zip.{i:03d}"
                with urllib.request.urlopen(
                    urllib.request.Request(
                        url, headers={"User-Agent": _USER_AGENT}),
                    timeout=timeout,
                ) as resp:
                    while True:
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        out.write(chunk)
        with zipfile.ZipFile(zip_tmp) as zf:
            db_names = [n for n in zf.namelist() if n.endswith(".db")]
            if not db_names:
                return {"ok": False,
                        "error": f"snapshot zip contains no .db member: "
                                 f"{zf.namelist()}"}
            with zf.open(db_names[0]) as src, dest.open("wb") as out:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
        return {"ok": True, "path": str(dest), "chunks": n_chunks,
                "size_bytes": dest.stat().st_size}
    except Exception as exc:  # noqa: BLE001 — a download helper reports, never raises
        return {"ok": False, "error": f"snapshot download failed: {exc}"}
    finally:
        zip_tmp.unlink(missing_ok=True)


def _parse_snapshot_price(raw: Any) -> list:
    """Bouni's ``Price`` column → normalized tiers, tolerantly.

    Handles both a JSON tier list (jlcparts style ``[{"qFrom","qTo","price"}]``)
    and the flat ``"1-199:0.05,200-:0.04"`` string form. Unparseable input
    → ``[]`` (the flag/stock still ship; price is a bonus).
    """
    if not raw:
        return []
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("["):
            try:
                raw = json.loads(s)
            except json.JSONDecodeError:
                return []
        else:
            tiers = []
            for piece in s.split(","):
                if ":" not in piece:
                    continue
                rng, _, price = piece.partition(":")
                lo, _, hi = rng.partition("-")
                try:
                    tiers.append({
                        "qty_from": int(lo),
                        "qty_to": int(hi) if hi.strip() else None,
                        "unit_price": float(price),
                    })
                except ValueError:
                    continue
            tiers.sort(key=lambda t: t["qty_from"])
            return tiers
    if isinstance(raw, list):
        tiers = []
        for row in raw:
            if not isinstance(row, Mapping):
                continue
            try:
                q_to = row.get("qTo")
                tiers.append({
                    "qty_from": int(row["qFrom"]),
                    "qty_to": (int(q_to) if q_to is not None else None),
                    "unit_price": float(row["price"]),
                })
            except (KeyError, TypeError, ValueError):
                continue
        tiers.sort(key=lambda t: t["qty_from"])
        return tiers
    return []


def _snapshot_lookup(code: str, db_path: Path) -> dict:
    """Point lookup in the Bouni FTS5 snapshot. Same result shape as the
    live path, with ``source: "snapshot"`` + the DB file's mtime as
    freshness. ``assembly_moq`` is not in the snapshot → ``None``."""
    fetched = _dt.datetime.fromtimestamp(
        db_path.stat().st_mtime, tz=_dt.timezone.utc
    ).isoformat(timespec="seconds")
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            con.row_factory = sqlite3.Row
            row = con.execute(
                'SELECT * FROM parts WHERE "LCSC Part" = ?', (code,)
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error as exc:
        return {"ok": False, "code": code, "found": False, "part": None,
                "source": "snapshot", "fetched_at": fetched,
                "error": f"snapshot query failed ({db_path}): {exc}"}
    if row is None:
        return {"ok": True, "code": code, "found": False, "part": None,
                "source": "snapshot", "fetched_at": fetched,
                "note": "not in the JLCPCB assembly catalog snapshot"}
    cols = row.keys()

    def col(name: str) -> Any:
        return row[name] if name in cols else None

    raw_type = (col("Library Type") or "").strip()
    lib_type = {"basic": "basic", "extended": "extended"}.get(raw_type.lower())
    part = {
        "lcsc": code,
        # Bouni folds JLC's preferred flag into Library Type="Preferred",
        # which does not say whether the underlying part is basic or
        # extended — report honestly as unknown rather than guessing.
        "library_type": lib_type,
        "library_type_raw": raw_type or None,
        "preferred": raw_type.lower() == "preferred",
        "assembly_stock": _maybe_int(col("Stock")),
        "assembly_moq": None,
        "price_tiers": _parse_snapshot_price(col("Price")),
        "mpn": col("MFR.Part"),
        "manufacturer": col("Manufacturer"),
        "package": col("Package"),
        "description": col("Description"),
        "product_url": None,
        "datasheet_url": col("Datasheet"),
    }
    if part["library_type"] is None and raw_type:
        part["note"] = (
            f"snapshot Library Type {raw_type!r} does not distinguish "
            f"basic vs extended"
        )
    return {"ok": True, "code": code, "found": True, "part": part,
            "source": "snapshot", "fetched_at": fetched}


# --- the catalog object --------------------------------------------------------


class JlcCatalog:
    """Cached, rate-limited JLC catalog lookups with snapshot fallback.

    ``lookup(code)`` returns a structured dict (never a bare ``None``)::

        {"ok": bool,          # transport + shape were sane
         "code": "C25804",    # the code you asked about
         "found": bool,       # in the JLC assembly catalog?
         "part": {...}|None,  # normalized (see _normalize_hit) when found
         "source": "live"|"cache"|"snapshot",
         "fetched_at": iso8601,
         "error": str,        # only when ok=False — WHY it failed
         "note": str}         # non-fatal context (e.g. fuzzy-match miss)

    ``transport`` is the injectable HTTP seam (default hits the live
    endpoint); ``sleep`` is injectable so backoff is testable. Results are
    TTL-cached on disk (default 24 h — the basic/extended flag migrates)
    under ``cache_dir``; errors are never cached.
    """

    def __init__(
        self,
        *,
        cache_dir: Optional[Path] = None,
        ttl_hours: float = 24.0,
        snapshot_path: Optional[Path] = None,
        transport: Callable[[str], dict] = _live_search,
        retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._cache_dir = Path(cache_dir) if cache_dir else _cache_root()
        self._ttl_s = ttl_hours * 3600.0
        self._snapshot_path = (
            Path(snapshot_path) if snapshot_path else snapshot_default_path()
        )
        self._transport = transport
        self._retries = max(1, retries)
        self._sleep = sleep

    # -- cache ----------------------------------------------------------------

    def _cache_file(self, code: str) -> Path:
        return self._cache_dir / f"{code.upper()}.json"

    def _cache_get(self, code: str) -> Optional[dict]:
        f = self._cache_file(code)
        try:
            entry = json.loads(f.read_text(encoding="utf-8"))
            cached_at = _dt.datetime.fromisoformat(entry["cached_at"])
        except (OSError, ValueError, KeyError, json.JSONDecodeError):
            return None
        age = (_dt.datetime.now(_dt.timezone.utc) - cached_at).total_seconds()
        if age > self._ttl_s:
            return None
        result = entry.get("result")
        if not isinstance(result, dict) or not result.get("ok"):
            return None
        return {**result, "source": "cache"}

    def _cache_put(self, code: str, result: dict) -> None:
        if not result.get("ok"):
            return  # never cache failures — retry next call
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            self._cache_file(code).write_text(
                json.dumps({"cached_at": _utcnow_iso(), "result": result},
                           ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
        except OSError:
            pass  # a broken cache dir must not block lookups

    # -- live + fallback --------------------------------------------------------

    def _live_lookup(self, code: str) -> dict:
        last_exc: Optional[Exception] = None
        for attempt in range(self._retries):
            if attempt:
                self._sleep(2.0 ** attempt)  # 2s, 4s, ...
            try:
                raw = spaced_request(lambda: self._transport(code), self._sleep)
            except Exception as exc:  # noqa: BLE001 — network/JSON → retry
                last_exc = exc
                continue
            return _parse_search_envelope(code, raw)
        return _err(
            code,
            f"JLCPCB catalog endpoint unreachable after "
            f"{self._retries} attempts: {last_exc}",
        )

    def lookup(self, code: str) -> dict:
        """Resolve one exact LCSC C-code. See class docstring for the shape."""
        code = (code or "").strip().upper()
        if not _LCSC_CODE_RE.match(code):
            raise JlcCatalogError(
                f"not an LCSC part code: {code!r} (want exact 'C<digits>'; "
                f"fuzzy keyword search is deliberately unsupported)"
            )
        cached = self._cache_get(code)
        if cached is not None:
            return cached
        result = self._live_lookup(code)
        if result["ok"]:
            self._cache_put(code, result)
            return result
        # Live failed → snapshot, if the user has downloaded one.
        if self._snapshot_path.is_file():
            snap = _snapshot_lookup(code, self._snapshot_path)
            snap["note"] = (
                (snap.get("note", "") + "; " if snap.get("note") else "")
                + f"live endpoint failed ({result['error']}); "
                  f"served from on-disk snapshot {self._snapshot_path}"
            )
            return snap
        result["note"] = (
            "no on-disk snapshot fallback — download one explicitly via "
            "download_jlc_snapshot() (hundreds of MB, from "
            f"{_BOUNI_BASE_URL})"
        )
        return result

    def lookup_many(self, codes: Iterable[str]) -> dict:
        """Deduplicated ``{code: lookup_result}`` for a batch of codes."""
        results: dict = {}
        for code in codes:
            key = (code or "").strip().upper()
            if key and key not in results:
                results[key] = self.lookup(key)
        return results


# --- summaries -------------------------------------------------------------------


def summarize_jlc_lookups(results: Mapping[str, Mapping]) -> dict:
    """Counts + extended-feeder-fee exposure over ``{code: lookup_result}``.

    ``extended_feeder_fee_usd`` is ``extended_count × EXTENDED_FEEDER_FEE_USD``
    — JLC charges the loading fee per *unique* extended part per order; treat
    it as an estimate (preferred-extended parts are typically exempt and
    counted separately here).
    """
    summary = {
        "parts_total": len(results),
        "basic": 0,
        "extended": 0,
        "preferred": 0,
        "unknown_type": 0,
        "not_in_catalog": 0,
        "lookup_errors": 0,
        "extended_feeder_fee_usd": 0.0,
        "out_of_assembly_stock": [],
        "sources": {},
    }
    for code, res in sorted(results.items()):
        src = res.get("source", "?")
        summary["sources"][src] = summary["sources"].get(src, 0) + 1
        if not res.get("ok"):
            summary["lookup_errors"] += 1
            continue
        if not res.get("found"):
            summary["not_in_catalog"] += 1
            continue
        part = res.get("part") or {}
        if part.get("preferred"):
            summary["preferred"] += 1
        lib = part.get("library_type")
        if lib == "basic":
            summary["basic"] += 1
        elif lib == "extended":
            summary["extended"] += 1
            if not part.get("preferred"):
                summary["extended_feeder_fee_usd"] += EXTENDED_FEEDER_FEE_USD
        else:
            summary["unknown_type"] += 1
        stock = part.get("assembly_stock")
        if stock is not None and stock <= 0:
            summary["out_of_assembly_stock"].append(code)
    summary["extended_feeder_fee_usd"] = round(
        summary["extended_feeder_fee_usd"], 2
    )
    return summary
