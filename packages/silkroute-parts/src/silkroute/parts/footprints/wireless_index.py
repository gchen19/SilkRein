"""Wireless module + dev-kit + firmware-ecosystem index (SR-332 → SR-333).

Part selection is component-level everywhere else in SilkRoute; this adds the
*systems* layer for wireless work: given a requirement (protocol, firmware
ecosystem, vendor, band) it answers "what silicon/module fits, which dev kit do
I order, and what firmware stack (Zephyr board target / vendor SDK) supports
it". It is a **curated, offline-first** index (``data/wireless_modules.json``) +
a resolver — deliberately NOT a live crawler of vendor/Zephyr sites (that would
be a separate, ToS-gated effort).

Pairs with SR-330 (the vendor knowledge that makes ``generate_part`` build the
silicon) and SR-331 (the ``wireless_soc``/``cellular_module`` triage classes that
score its parametrics). The orderable dev-kit / module MPNs each match returns
feed straight into ``find_parts_all`` for live price/stock.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

_INDEX_PATH = Path(__file__).parent / "data" / "wireless_modules.json"
_INDEX_CACHE: Optional[dict] = None


def load_index() -> dict:
    """Load (and cache) the curated wireless index."""
    global _INDEX_CACHE
    if _INDEX_CACHE is None:
        _INDEX_CACHE = json.loads(_INDEX_PATH.read_text())
    return _INDEX_CACHE


def _norm(s: str) -> str:
    """Fold a protocol/ecosystem token for matching: lowercase, drop spaces,
    hyphens and dots so ``"Wi-Fi"``/``"wifi"`` and ``"LTE-M"``/``"lte m"`` and
    ``"802.15.4"``/``"802154"`` all compare equal."""
    return "".join(c for c in str(s).lower() if c.isalnum())


def _entry_protocols_norm(entry: dict) -> set:
    return {_norm(p) for p in entry.get("protocols", [])}


def _ecosystem_blob(entry: dict) -> str:
    eco = entry.get("ecosystems", {}) or {}
    parts = [eco.get("zephyr_board", ""), eco.get("vendor_sdk", ""),
             eco.get("arduino", "")]
    parts.extend(eco.get("rtos", []) or [])
    return _norm(" ".join(p for p in parts if p))


def _matches_ecosystem(entry: dict, query: str) -> bool:
    q = _norm(query)
    if not q:
        return True
    eco = entry.get("ecosystems", {}) or {}
    if q == "zephyr":                       # precise: needs a board target
        return bool(eco.get("zephyr_board"))
    return q in _ecosystem_blob(entry)


def _orderable_mpns(entry: dict) -> list:
    """Dev-kit ordering codes + pre-certified modules an agent can price."""
    out = [k.get("order") for k in entry.get("dev_kits", []) if k.get("order")]
    out.extend(entry.get("modules", []) or [])
    return out


def find_wireless_module(
    *,
    protocol: Optional[str] = None,
    ecosystem: Optional[str] = None,
    vendor: Optional[str] = None,
    band: Optional[str] = None,
    silicon: Optional[str] = None,
    limit: int = 10,
) -> dict:
    """Resolve a wireless requirement to silicon/modules with dev kits +
    firmware support. AND semantics across the provided criteria; unmatched
    criteria are ignored. Matches are ranked Zephyr-supported first, then by
    protocol breadth, for determinism.

    Returns ``{"ok", "count", "query", "matches", "provenance"}`` where each
    match is the index entry plus ``orderable_mpns`` (dev-kit codes + modules)
    ready for ``find_parts_all``.
    """
    idx = load_index()
    p = _norm(protocol) if protocol else None
    matches = []
    for entry in idx.get("entries", []):
        if p and p not in _entry_protocols_norm(entry):
            continue
        if ecosystem and not _matches_ecosystem(entry, ecosystem):
            continue
        if vendor and _norm(vendor) not in _norm(entry.get("vendor", "")):
            continue
        if band and _norm(band) not in _norm(entry.get("band", "")):
            continue
        if silicon and _norm(silicon) not in _norm(entry.get("silicon", "")):
            continue
        m = dict(entry)
        m["orderable_mpns"] = _orderable_mpns(entry)
        matches.append(m)

    matches.sort(key=lambda e: (
        0 if (e.get("ecosystems", {}) or {}).get("zephyr_board") else 1,
        -len(e.get("protocols", [])),
        e.get("id", ""),
    ))
    return {
        "ok": True,
        "count": len(matches),
        "query": {"protocol": protocol, "ecosystem": ecosystem,
                  "vendor": vendor, "band": band, "silicon": silicon},
        "matches": matches[: max(1, int(limit))],
        "provenance": idx.get("provenance", ""),
    }


def suggest_dev_kit(part: str) -> dict:
    """Given a silicon name, module, or MPN, return the dev kit(s) + firmware
    ecosystem for the matching index entries.

    Matches by silicon, by pre-certified module name, or by entry id — so
    ``"nRF52840"`` → the Nordic DK and ``"ESP32-C6-WROOM-1"`` → the C6 DevKit.
    Returns ``{"ok", "part", "count", "matches", "provenance"}``.
    """
    idx = load_index()
    q = _norm(part)
    matches = []
    if q:
        for entry in idx.get("entries", []):
            hay = {_norm(entry.get("silicon", "")), _norm(entry.get("id", ""))}
            hay.update(_norm(m) for m in entry.get("modules", []) or [])
            if any(q in h or h in q for h in hay if h):
                matches.append({
                    "id": entry.get("id"),
                    "vendor": entry.get("vendor"),
                    "silicon": entry.get("silicon"),
                    "dev_kits": entry.get("dev_kits", []),
                    "ecosystems": entry.get("ecosystems", {}),
                    "orderable_mpns": _orderable_mpns(entry),
                })
    return {
        "ok": True,
        "part": part,
        "count": len(matches),
        "matches": matches,
        "provenance": idx.get("provenance", ""),
    }
