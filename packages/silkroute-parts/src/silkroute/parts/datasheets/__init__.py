"""Datasheet acquisition — Phase 10b-auto.

Closes the "download 16 datasheets by hand" blocker that was gating the
10b extractor work. Given ``(part_number, manufacturer)``, derives a
candidate URL via vendor-specific pattern resolvers and downloads the PDF
to disk with PDF-signature validation.

Coverage isn't 100% by design — some vendors (Xilinx family-level DS
require document IDs; Microchip / Infineon pin revision suffixes into
their URLs) can't be resolved without an external lookup table. For those
cases ``fetch_datasheet`` returns ``ok=False`` with a structured reason
and the reviewer drops a PDF at the expected path manually.

The corpus populator (:func:`populate_corpus`) sweeps the committed
``tests/datasets/phase_10b/`` scaffold, fills missing ``datasheet_url_hint``
fields from resolvers, attempts downloads, and reports per-part status.
Tier 4 ("pathological") is skipped by default — those are hard on purpose
and we're tracking them separately.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkroute.parts.datasheets.fetcher import FetchResult, fetch, fetch_first
from silkroute.parts.datasheets.resolvers import resolve

__all__ = [
    "FetchResult", "fetch", "fetch_first", "resolve",
    "fetch_datasheet", "populate_corpus", "extract_circuit",
]


def extract_circuit(*args, **kwargs):
    """Phase 11a entry point named per ``PHASES.md``.

    The implementation lives in :mod:`kicad_mcp.extraction.circuit_extractor`
    alongside its sibling LLM passes (footprint, pinout) which share
    ``models.py`` / ``page_finder.py`` / ``pdf_slicer.py``. This thin
    re-export keeps the spec-named ``kicad_mcp.datasheets.extract_circuit``
    path resolvable. Lazy import so this module stays import-cheap (no
    ``anthropic`` / pydantic pull-in until actually called).
    """
    from silkroute.parts.extraction.circuit_extractor import extract_circuit as _impl
    return _impl(*args, **kwargs)


def fetch_datasheet(
    part_number: str,
    manufacturer: str,
    out_path: Path | str,
    *,
    url_hint: Optional[str] = None,
    overwrite: bool = False,
) -> FetchResult:
    """Download a datasheet PDF for ``(part_number, manufacturer)``.

    ``url_hint`` short-circuits the resolver — use it when meta.json
    already records a known-good URL. Otherwise consult the vendor
    resolver; empty candidate list → structured ``ok=False`` with
    ``error="no resolver matched manufacturer"``.
    """
    if url_hint:
        return fetch(url_hint, out_path, overwrite=overwrite)
    urls = resolve(part_number, manufacturer)
    if not urls:
        return FetchResult(
            ok=False, url="",
            error=(f"no URL resolver for manufacturer {manufacturer!r} "
                   f"(part {part_number!r}) — drop PDF at {out_path} manually"),
        )
    return fetch_first(urls, out_path, overwrite=overwrite)


# --- corpus populator -------------------------------------------------------


@dataclass
class CorpusPopulateResult:
    """Per-part outcome of :func:`populate_corpus`."""
    slug: str
    tier: str
    part_number: str
    manufacturer: str
    ok: bool
    url: Optional[str]
    hint_written: bool           # True if we populated meta.json's url_hint field
    path: Optional[str]
    bytes_written: int
    error: Optional[str]

    def to_dict(self) -> dict:
        return {
            "slug": self.slug, "tier": self.tier,
            "part_number": self.part_number,
            "manufacturer": self.manufacturer,
            "ok": self.ok, "url": self.url,
            "hint_written": self.hint_written,
            "path": self.path, "bytes_written": self.bytes_written,
            "error": self.error,
        }


def populate_corpus(
    corpus_root: Optional[Path | str] = None,
    *,
    tiers: Optional[list[str]] = None,
    skip_tiers: Optional[list[str]] = None,
    write_url_hints: bool = True,
    overwrite: bool = False,
    dry_run: bool = False,
) -> list[CorpusPopulateResult]:
    """Walk the phase_10b corpus, resolve + download datasheets per part.

    ``tiers`` / ``skip_tiers`` control which tiers participate. By default
    tier4 ("pathological") is skipped — those parts are chosen to stress
    the extractor, not to be easily downloadable.

    When ``write_url_hints`` is True, parts whose resolver finds a URL get
    that URL written back to their ``meta.json``'s ``datasheet_url_hint``
    field (pretty-printed JSON, trailing newline preserved). Future runs
    short-circuit the resolver and hit the cached hint directly.

    ``dry_run=True`` runs the resolver + logs what WOULD be done but
    doesn't touch the network or the filesystem. Useful for seeing
    coverage before paying for downloads.
    """
    import json

    from silkroute.parts.corpus.phase_10b import load_corpus

    skip_tiers = skip_tiers if skip_tiers is not None else ["pathological"]
    corpus = load_corpus(corpus_root)

    results: list[CorpusPopulateResult] = []
    for part in corpus.parts:
        if tiers is not None and part.tier not in tiers:
            continue
        if part.tier in skip_tiers:
            continue

        slug = part.slug
        tier = part.tier
        part_number = part.part_number
        manufacturer = part.meta.get("manufacturer", "")
        meta_path = part.path / "meta.json"
        existing_hint = part.meta.get("datasheet_url_hint")

        if part.has_datasheet() and not overwrite:
            results.append(CorpusPopulateResult(
                slug=slug, tier=tier, part_number=part_number,
                manufacturer=manufacturer, ok=True,
                url=existing_hint, hint_written=False,
                path=str(part.datasheet_path),
                bytes_written=part.datasheet_path.stat().st_size,
                error=None,
            ))
            continue

        # Pick URL: hint wins if present, else first resolver candidate.
        candidates: list[str] = []
        if existing_hint:
            candidates = [existing_hint]
        else:
            candidates = resolve(part_number, manufacturer)

        if not candidates:
            results.append(CorpusPopulateResult(
                slug=slug, tier=tier, part_number=part_number,
                manufacturer=manufacturer, ok=False, url=None,
                hint_written=False, path=None, bytes_written=0,
                error=f"no resolver for {manufacturer!r}",
            ))
            continue

        if dry_run:
            results.append(CorpusPopulateResult(
                slug=slug, tier=tier, part_number=part_number,
                manufacturer=manufacturer, ok=True, url=candidates[0],
                hint_written=False, path=None, bytes_written=0,
                error="dry_run (no download attempted)",
            ))
            continue

        fetch_result = fetch_first(
            candidates, part.datasheet_path, overwrite=overwrite,
        )

        # Write hint back on success if meta.json didn't already have one.
        wrote_hint = False
        if (fetch_result.ok and write_url_hints
                and not existing_hint):
            meta = json.loads(meta_path.read_text())
            meta["datasheet_url_hint"] = fetch_result.url
            meta_path.write_text(json.dumps(meta, indent=2) + "\n")
            wrote_hint = True

        results.append(CorpusPopulateResult(
            slug=slug, tier=tier, part_number=part_number,
            manufacturer=manufacturer,
            ok=fetch_result.ok,
            url=fetch_result.url or (candidates[0] if candidates else None),
            hint_written=wrote_hint,
            path=fetch_result.path,
            bytes_written=fetch_result.bytes_written,
            error=fetch_result.error,
        ))

    return results
