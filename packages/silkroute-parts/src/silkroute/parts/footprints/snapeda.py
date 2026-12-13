"""SnapEDA / SnapMagic Search footprint backend — RETIRED (issue SR-251).

⚠ RETIRED / NOT WIRED IN ⚠
--------------------------
This backend is an **unverified stub** and is deliberately **not registered**
in :mod:`kicad_mcp.footprints.registry` — it is absent from both the backend
registry and ``DEFAULT_BACKEND_ORDER``, so no default ``fetch_footprint`` /
``generate_part`` path can invoke it. We have no approved SnapMagic API key and
the request/response shapes below were never confirmed against the live API, so
keeping it in the fetch order would falsely imply coverage.

The file (and its ``SnapedaBackend`` class) is retained ONLY for reference /
future verification: when an approved key lands and the endpoint shapes are
confirmed live (see ``design/phase_10b_snapeda_backend.md``), flip
:data:`ENABLED` and re-register the backend in ``registry._register_default_backends``.
``SnapedaBackend`` still constructs and its ``available()`` / ``fetch()`` still
return structured results, so the class can be exercised directly in tests.

Fetches KiCad symbols + footprints from SnapMagic Search (formerly SnapEDA)
through its HTTP API. Conforms to the :class:`FootprintBackend` protocol.

Access gate (the real blocker)
------------------------------
SnapMagic's API is **application-gated**: you request a key at
https://www.snapeda.com/get-api/ and they issue one after a manual review
(free + Premium tiers exist). There is no self-serve OAuth flow like DigiKey's
client-credentials. So this backend is *inert until* ``SNAPEDA_API_KEY`` is
set — ``available()`` says so when it's missing.

Licensing (corrected 2026-05-30)
--------------------------------
Earlier notes in this file claimed the license forbids using the content
"within an EDA tool." **That was a misreading.** SnapMagic content is
CC-BY-SA 4.0 **with the Design Exception 1.0**, and the Design Exception
exists precisely to permit design use. Per SnapMagic's own license FAQ
(https://api.snapeda.com/about/FAQ/):

    "you can use CAD symbols, footprints, and 3D models to design and produce
    any printed circuit board, regardless of the license."

So pulling a part into *your own* KiCad design via an authorized API key is
squarely permitted. What the license actually restricts is **re-publishing the
CAD files themselves** (re-hosting them, building a public sharing service) —
and even then CC-BY-SA just requires attribution to SnapMagic + the original
author. The scary "...within an EDA tool" clause lives in the *website* terms
and is an anti-scraping rule about using the *website* as a redistribution
mechanism; an authorized API key is the sanctioned programmatic path, so it
doesn't apply. We stamp attribution metadata on every artifact so a downstream
re-share can honor CC-BY-SA.

⚠ Endpoint shapes are UNVERIFIED
--------------------------------
SnapMagic's API reference sits behind the approval gate (the public surface is
a JS-rendered Postman collection), and this repo has been bitten before by
stale SnapEDA docs (see PHASES.md 10b). So the request/response shapes encoded
below — the search URL, the auth scheme, the download path, and the response
field names — are a **documented best-guess**, isolated in single-purpose
methods (:meth:`_search_url`, :meth:`_auth_headers`, :meth:`_pick_kicad_model`,
:meth:`_parse_search`). The **first live call with a real key** must confirm
them; ``design/phase_10b_snapeda_backend.md`` has the verification checklist
and exactly what to tweak. Until then, failures are structured (``ok=False``
with a reason), never crashes — mirroring how the DigiKey backend shipped with
its ``/media`` shape pending live confirmation.

Environment
-----------
``SNAPEDA_API_KEY`` — the approved key. Optionally ``SNAPEDA_API_BASE`` to
override the base URL (defaults to ``https://api.snapeda.com``).
"""
from __future__ import annotations

import io
import json
import os
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from silkroute.parts.footprints.backends import FootprintArtifact, FootprintBackend, FootprintQuery

# Retirement flag (issue SR-251). This backend is NOT registered by
# ``registry._register_default_backends``; ENABLED documents that state as a
# module-level constant and is the switch to flip once the API is verified.
ENABLED = False

DEFAULT_BASE_URL = "https://api.snapeda.com"

# CC-BY-SA 4.0 + Design Exception 1.0. Stamped on every artifact so a
# downstream public re-share can satisfy the attribution requirement.
_LICENSE = "CC-BY-SA-4.0 WITH SnapMagic-Design-Exception-1.0"
_ALTERNATIVES = "use the 'lcsc' (no key) or 'digikey'/'ultralibrarian' backends"


# --- low-level HTTP (module scope so tests can mock at this boundary) -------


def _http_get_json(url: str, headers: dict[str, str]) -> dict:
    """GET and parse a JSON response."""
    req = Request(url, method="GET", headers={"Accept": "application/json", **headers})
    with urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_bytes(url: str, headers: Optional[dict[str, str]] = None) -> bytes:
    """GET raw bytes (for the CAD-bundle download)."""
    req = Request(url, method="GET", headers=headers or {})
    with urlopen(req, timeout=120) as resp:
        return resp.read()


def _looks_like_zip(data: bytes) -> bool:
    return data[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")


# --- search-result model + parsing (UNVERIFIED shape) -----------------------


@dataclass
class _SnapHit:
    """One SnapMagic search match — the fields we use."""
    part_number: str
    manufacturer: str
    uniqueid: str
    download_url: str   # KiCad CAD bundle URL (may be empty → resolve later)
    has_symbol: bool
    has_footprint: bool
    author: str = ""


def _parse_search(raw: dict) -> list[_SnapHit]:
    """Normalize a SnapMagic search response into :class:`_SnapHit`s.

    ⚠ UNVERIFIED field names — tolerant of the common variants so the first
    live response is likely to parse even if a key differs. ``results`` is the
    assumed top-level array; per-result we accept snake_case + CamelCase for
    part number / manufacturer / id and look for a KiCad download link under a
    ``models`` / ``downloads`` map keyed by format.
    """
    if not isinstance(raw, dict):
        return []
    results = raw.get("results") or raw.get("Results") or raw.get("parts") or []
    hits: list[_SnapHit] = []
    for r in results:
        if not isinstance(r, dict):
            continue
        pn = (
            r.get("part_number") or r.get("partnumber")
            or r.get("PartNumber") or r.get("name") or ""
        )
        mfg = r.get("manufacturer") or r.get("Manufacturer") or ""
        if isinstance(mfg, dict):
            mfg = mfg.get("name") or ""
        uid = str(
            r.get("uniqueid") or r.get("unique_id") or r.get("id") or ""
        )
        hits.append(_SnapHit(
            part_number=str(pn),
            manufacturer=str(mfg),
            uniqueid=uid,
            download_url=str(_extract_kicad_download(r) or ""),
            has_symbol=bool(r.get("has_symbol", True)),
            has_footprint=bool(r.get("has_footprint", True)),
            author=str(r.get("author") or r.get("creator") or ""),
        ))
    return hits


# Substrings (lower-cased) that mark a download entry as the KiCad bundle.
_KICAD_KEYS = ("kicad", "kicad_v6", "kicadv6", "kicad6")


def _extract_kicad_download(record: dict) -> Optional[str]:
    """Find a KiCad CAD-bundle URL inside one search result. UNVERIFIED.

    Looks for a ``models`` / ``downloads`` / ``files`` map whose keys or
    nested ``format`` fields mention KiCad, and returns the first URL. Returns
    None when nothing KiCad-shaped is present (caller resolves via the
    download endpoint instead).
    """
    for container_key in ("models", "downloads", "files", "cad"):
        container = record.get(container_key)
        if isinstance(container, dict):
            for fmt, val in container.items():
                if any(k in str(fmt).lower() for k in _KICAD_KEYS):
                    url = val.get("url") if isinstance(val, dict) else val
                    if url:
                        return str(url)
        elif isinstance(container, list):
            for entry in container:
                if not isinstance(entry, dict):
                    continue
                hay = f"{entry.get('format','')} {entry.get('name','')}".lower()
                if any(k in hay for k in _KICAD_KEYS):
                    url = entry.get("url") or entry.get("download_url")
                    if url:
                        return str(url)
    # Some responses expose a single top-level download URL.
    for k in ("kicad_url", "download_url", "url"):
        if record.get(k):
            return str(record[k])
    return None


# --- manufacturer ranking (reuse the simple substring approach) -------------


def _rank(hits: list[_SnapHit], query: FootprintQuery) -> list[_SnapHit]:
    """Float exact-MPN and matching-manufacturer hits to the top; stable."""
    target_pn = _norm(query.part_number)
    mfg = (query.manufacturer or "").lower()

    def score(h: _SnapHit) -> tuple[int, int]:
        pn_exact = 0 if _norm(h.part_number) == target_pn else 1
        mfg_match = 0 if (mfg and mfg in h.manufacturer.lower()) else 1
        return (pn_exact, mfg_match)

    return sorted(hits, key=score)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _safe_stem(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s or "").strip("_") or "part"


# --- bundle extraction (mirrors the other backends' zip-walk) ---------------


def _extract_kicad_bundle(
    zip_bytes: bytes, out_dir: Path, base_name: str,
) -> tuple[Optional[Path], Optional[Path], Optional[Path], list[str]]:
    """Walk a SnapMagic CAD zip for .kicad_mod / .kicad_sym / .step.

    Returns ``(sym, mod, step, warnings)``; any path may be None. Bundle
    layout isn't hard-coded — first member of each suffix wins.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _safe_stem(base_name)
    warnings: list[str] = []
    sym = mod = step = None
    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            members = zf.namelist()
            sym_m = _first_suffix(members, ".kicad_sym")
            mod_m = _first_suffix(members, ".kicad_mod")
            step_m = _first_suffix(members, ".step") or _first_suffix(members, ".stp")
            if sym_m is None and mod_m is None:
                warnings.append(
                    f"SnapMagic bundle has no .kicad_sym/.kicad_mod "
                    f"({len(members)} members)"
                )
                return (None, None, None, warnings)
            if sym_m is not None:
                sym = out_dir / f"{stem}.kicad_sym"
                sym.write_bytes(zf.read(sym_m))
            if mod_m is not None:
                pretty = out_dir / f"{stem}.pretty"
                pretty.mkdir(exist_ok=True)
                mod = pretty / f"{stem}.kicad_mod"
                mod.write_bytes(zf.read(mod_m))
            if step_m is not None:
                step = out_dir / f"{stem}.step"
                step.write_bytes(zf.read(step_m))
    except zipfile.BadZipFile as exc:
        warnings.append(f"downloaded file is not a valid ZIP: {exc}")
        return (None, None, None, warnings)
    return (sym, mod, step, warnings)


def _first_suffix(members: list[str], suffix: str) -> Optional[str]:
    for m in sorted(members):
        if m.lower().endswith(suffix) and not m.endswith("/"):
            return m
    return None


class SnapedaBackend:
    """``FootprintBackend`` for SnapMagic Search (formerly SnapEDA).

    Inert until ``SNAPEDA_API_KEY`` is set. Endpoint shapes are UNVERIFIED
    until the first live call with an approved key — see module docstring +
    ``design/phase_10b_snapeda_backend.md``.
    """

    name: str = "snapeda"

    def __init__(
        self, *,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ):
        self._api_key = api_key or os.getenv("SNAPEDA_API_KEY")
        self._base_url = (
            base_url or os.getenv("SNAPEDA_API_BASE") or DEFAULT_BASE_URL
        ).rstrip("/")

    def available(self) -> tuple[bool, str]:
        if not self._api_key:
            return (
                False,
                "set SNAPEDA_API_KEY (request a key at "
                f"https://www.snapeda.com/get-api/); {_ALTERNATIVES}",
            )
        return (
            True,
            "SnapEDA API key present — note endpoint shapes are UNVERIFIED "
            "until the first live call (see design/phase_10b_snapeda_backend.md)",
        )

    # -- request construction (UNVERIFIED — single source of truth) ----------

    def _auth_headers(self) -> dict[str, str]:
        """How the API key is presented. ⚠ UNVERIFIED auth scheme.

        Best-guess: a bearer-style ``Authorization`` header. If the live API
        wants a query param (``?api_key=``) instead, change this one method +
        :meth:`_search_url`.
        """
        return {"Authorization": f"Apikey {self._api_key}"}

    def _search_url(self, query: FootprintQuery) -> str:
        """Build the keyword-search URL. ⚠ UNVERIFIED path/params."""
        params = {"q": query.part_number, "format": "kicad", "limit": "10"}
        return f"{self._base_url}/v1/parts/search?{urlencode(params)}"

    # -- main entry point ----------------------------------------------------

    def fetch(self, query: FootprintQuery, out_dir: Path) -> FootprintArtifact:
        """Search SnapMagic for ``query`` and materialize a KiCad bundle.

        Never raises on normal-failure paths — returns ``ok=False`` with a
        structured ``reason``. Every successful artifact carries CC-BY-SA
        attribution metadata so a downstream public re-share can honor it.
        """
        avail, why = self.available()
        if not avail:
            return FootprintArtifact(ok=False, source=self.name, reason=why)

        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        # --- step 1: search ------------------------------------------------
        try:
            raw = _http_get_json(self._search_url(query), self._auth_headers())
        except Exception as exc:  # noqa: BLE001 — surface network/HTTP as reason
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"part_number": query.part_number, "error": str(exc)},
                reason=f"SnapMagic search for {query.part_number!r} failed: {exc}",
            )

        hits = _parse_search(raw)
        if not hits:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"part_number": query.part_number, "hits": 0},
                reason=f"no SnapMagic match for {query.part_number!r}",
            )

        best = _rank(hits, query)[0]
        if not best.download_url:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={
                    "part_number": query.part_number,
                    "uniqueid": best.uniqueid,
                    "matched_mpn": best.part_number,
                },
                reason=(
                    f"SnapMagic matched {best.part_number!r} but no KiCad CAD "
                    f"download URL was present in the result (UNVERIFIED "
                    f"response shape — see design/phase_10b_snapeda_backend.md)"
                ),
            )

        # --- step 2: download ---------------------------------------------
        try:
            data = _http_get_bytes(best.download_url, self._auth_headers())
        except Exception as exc:  # noqa: BLE001
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"part_number": query.part_number,
                              "download_url": best.download_url, "error": str(exc)},
                reason=f"SnapMagic CAD download failed for {best.part_number!r}: {exc}",
            )

        if not _looks_like_zip(data):
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"part_number": query.part_number,
                              "download_url": best.download_url},
                reason=(
                    f"SnapMagic download for {best.part_number!r} was not a ZIP "
                    f"(got {len(data)} bytes) — likely an auth/redirect page; "
                    f"verify the download path + auth header"
                ),
            )

        # --- step 3: extract ----------------------------------------------
        sym, mod, step, warnings = _extract_kicad_bundle(
            data, out_dir, base_name=query.part_number,
        )
        attribution = _attribution_meta(best)
        if sym is None and mod is None:
            return FootprintArtifact(
                ok=False, source=self.name,
                raw_metadata={"part_number": query.part_number,
                              "warnings": warnings, **attribution},
                reason=(
                    f"SnapMagic bundle for {best.part_number!r} contained no "
                    f"KiCad files: {'; '.join(warnings) or '(empty)'}"
                ),
            )

        return FootprintArtifact(
            ok=True, source=self.name,
            kicad_mod_path=mod, symbol_path=sym, step_path=step,
            raw_metadata={
                "matched_mpn": best.part_number,
                "matched_manufacturer": best.manufacturer,
                "uniqueid": best.uniqueid,
                "download_url": best.download_url,
                "warnings": warnings,
                **attribution,
            },
            reason=None if mod is not None else "symbol-only (no .kicad_mod in bundle)",
        )


def _attribution_meta(hit: _SnapHit) -> dict:
    """CC-BY-SA attribution block to stamp on artifacts."""
    return {
        "license": _LICENSE,
        "attribution": (
            f"Part by {hit.author or 'SnapMagic community'} via SnapMagic "
            f"Search (https://www.snapeda.com/parts/{hit.part_number}/)"
        ),
        "source_url": f"https://www.snapeda.com/parts/{hit.part_number}/",
    }


__all__ = [
    "SnapedaBackend",
]
