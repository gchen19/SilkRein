"""Read a whole part series from JLCPCB's catalogue: what is in stock, at what price.

:mod:`.jlc_catalog` answers "what is C25804"; choosing the parts of a matching
network asks "which LQW15AN values can I order today". The same endpoint answers
that by part-number prefix, 100 rows a page. Requests go through that module's
lock and minimum interval. A series read whole is kept on disk for
``ttl_hours``; one that was cut off is returned with ``complete: False`` and not
kept. Stock and price carry the time they were read (``fetched_at``).
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import time
from collections.abc import Callable, Mapping
from http.client import HTTPException
from pathlib import Path

from .jlc_catalog import (
    _cache_root,
    _maybe_int,
    _normalize_hit,
    _open_session,
    _post_search,
    _utcnow_iso,
    spaced_request,
)
from .rf_series import listed_figures

__all__ = ["JlcSeries", "price_at"]

_PAGE = 100
_MAX_PAGES = 12
_TIMEOUT_S = 20.0


class _Live:
    """The endpoint, one session for all the pages of a search."""

    def __init__(self) -> None:
        self._session = None

    def __call__(self, body: Mapping) -> dict:
        if self._session is None:
            self._session = _open_session(_TIMEOUT_S)
        try:
            return _post_search(self._session, body, timeout=_TIMEOUT_S)
        except Exception:
            self._session = None                 # the next try opens a new one
            raise


def price_at(row: Mapping, quantity: int) -> float | None:
    """The unit price of the tier ``quantity`` falls in (the first tier under it)."""
    tiers = row.get("price_tiers") or []
    fit = [t for t in tiers if t["qty_from"] <= quantity]
    return (fit[-1] if fit else tiers[0])["unit_price"] if tiers else None


def _row(hit: Mapping) -> dict:
    attributes = {str(a.get("attribute_name_en")): a.get("attribute_value_name")
                  for a in hit.get("attributes") or [] if isinstance(a, Mapping)}
    part = _normalize_hit(hit)
    return {**part, "figures": listed_figures(attributes, part["description"] or "")}


class JlcSeries:
    """``search(prefix)`` → ``{ok, rows, complete, total, fetched_at, source, error}``.

    ``rows`` are :func:`.jlc_catalog._normalize_hit`'s with ``figures``
    (:func:`.rf_series.listed_figures`) added, only those whose part number
    starts with ``prefix``: the endpoint's search is fuzzy. ``transport`` takes
    the request body and returns the parsed envelope."""

    def __init__(self, *, transport: Callable[[Mapping], dict] | None = None,
                 cache_dir: Path | None = None, ttl_hours: float = 1.0, retries: int = 2,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self._transport = transport or _Live()
        self._cache_dir = Path(cache_dir) if cache_dir else _cache_root() / "series"
        self._ttl_s = ttl_hours * 3600.0
        self._retries = max(1, retries)
        self._sleep = sleep

    # -- cache ------------------------------------------------------------

    def _file(self, prefix: str, package: str | None, stocked: bool) -> Path:
        name = f"{prefix}_{package or 'any'}_{'stocked' if stocked else 'all'}"
        return self._cache_dir / f"{re.sub(r'[^A-Z0-9_-]', '-', name.upper())}.json"

    def _cached(self, path: Path) -> list | None:
        try:
            kept = json.loads(path.read_text(encoding="utf-8"))
            age = (_dt.datetime.now(_dt.UTC)
                   - _dt.datetime.fromisoformat(kept["fetched_at"])).total_seconds()
            fresh = 0 <= age <= self._ttl_s and isinstance(kept["hits"], list)
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return [kept["fetched_at"], kept["hits"]] if fresh else None

    def _keep(self, path: Path, fetched_at: str, hits: list) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"fetched_at": fetched_at, "hits": hits},
                                       ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass                     # a broken cache dir must not block a search

    # -- live -------------------------------------------------------------

    def _page(self, body: Mapping) -> Mapping:
        """``componentPageInfo`` of one page; raises when it cannot be read."""
        for attempt in range(self._retries):
            if attempt:
                self._sleep(2.0 ** attempt)
            try:
                raw = spaced_request(lambda: self._transport(body), self._sleep)
                break
            except (OSError, ValueError, HTTPException) as exc:     # network or JSON: try again
                failed = exc
        else:
            msg = f"JLCPCB catalogue unreachable: {failed}"
            raise ConnectionError(msg)
        data = raw.get("data") if isinstance(raw, Mapping) else None
        info = data.get("componentPageInfo") if isinstance(data, Mapping) else None
        if not isinstance(info, Mapping) or not isinstance(info.get("list"), (list, type(None))):
            msg = "JLCPCB's catalogue answered in a shape this version does not read"
            raise ConnectionError(msg)
        return info

    def search(self, prefix: str, *, package: str | None = None, stocked: bool = True) -> dict:
        prefix = str(prefix).strip().upper()
        path = self._file(prefix, package, stocked)
        kept = self._cached(path)
        if kept:
            return self._answer(prefix, kept[1], kept[0], "cache", total=len(kept[1]))
        hits: list = []
        total, error, fetched_at = 0, None, _utcnow_iso()
        body = {"keyword": prefix, "pageSize": _PAGE, "componentLibraryType": "",
                **({"componentSpecificationList": [package]} if package else {}),
                **({"stockFlag": True} if stocked else {})}
        for page in range(1, _MAX_PAGES + 1):
            try:
                info = self._page({**body, "currentPage": page})
            except ConnectionError as exc:
                error = str(exc)
                break
            rows = [h for h in info.get("list") or [] if isinstance(h, Mapping)]
            hits += rows
            stated = _maybe_int(info.get("total"))
            if stated is None and (rows or not hits):
                error = ("JLCPCB's catalogue did not say how many rows there are: "
                         "some may be missing")
                break
            total = max(total, stated or 0)       # an empty page may say 0 or nothing
            if not rows or len(hits) >= total:
                break
        if error is None and len(hits) >= total:
            self._keep(path, fetched_at, hits)
        return self._answer(prefix, hits, fetched_at, "live", total=total, error=error)

    @staticmethod
    def _answer(prefix: str, hits: list, fetched_at: str, source: str, *, total: int,
                error: str | None = None) -> dict:
        rows = [_row(h) for h in hits
                if str(h.get("componentModelEn") or "").strip().upper().startswith(prefix)]
        return {"ok": error is None or bool(rows), "rows": rows, "total": total,
                "complete": error is None and len(hits) >= total,
                "fetched_at": fetched_at, "source": source, "error": error}
