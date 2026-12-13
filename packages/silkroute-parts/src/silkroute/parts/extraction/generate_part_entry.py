"""``generate_part`` — the five-tier entry point.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from silkroute.parts import datasheets
from silkroute.parts.corpus.phase_10b import corpus_root as default_corpus_root
from silkroute.parts.extraction.generate_part_build import (
    _build_outputs,
    _extract_and_build,
    _find_checkpoint,
    _find_corpus_pdf,
)
from silkroute.parts.extraction.generate_part_result import (
    GeneratePartResult,
    _slugify_part_number,
    infer_manufacturer,
)
from silkroute.parts.extraction.generate_part_sources import (
    _find_ul_bundle_in_dir,
    _try_digikey,
    _try_kicad_builtin,
    _try_lcsc,
    _try_ultralibrarian,
)
from silkroute.parts.extraction.models import FootprintExtraction

# --- main entry point ------------------------------------------------------


def generate_part(
    part_number: str,
    *,
    manufacturer: Optional[str] = None,
    out_dir: Optional[Path | str] = None,
    corpus_root: Optional[Path | str] = None,
    allow_fetch: bool = True,
    allow_extract: bool = True,
    allow_lcsc_fallback: bool = True,
    allow_digikey_fallback: bool = False,
    allow_pinout_pass: bool = True,
    save_checkpoint: bool = True,
    footprint_lib_namespace: str = "kicad_mcp_generated",
    library_dir: Optional[Path | str] = None,
    attach_3d: bool = True,
    ul_bundle: Optional[Path | str] = None,
    ul_dir: Optional[Path | str] = None,
    allow_kicad_lib: bool = True,
    banking: str = "auto",
    multi_unit: str = "auto",
) -> GeneratePartResult:
    """Generate a complete KiCad part (``.kicad_mod`` + ``.kicad_sym``) from
    just a part number.

    Five-tier resolution (cheapest first):

      1. **Checkpoint** — search ``<corpus_root>/extraction_checkpoints/``
         for a JSON whose ``extraction.part_number`` matches (case-
         insensitive, normalized). Zero API cost; immediate build.
      2. **Local PDF** — search the corpus for a ``datasheet.pdf`` whose
         slug matches the part number. Calls the extractor once; the
         resulting JSON is written as a fresh checkpoint (unless
         ``save_checkpoint=False``).
      3. **Fetch + extract** — when ``allow_fetch=True`` and no local PDF
         is found, resolve a manufacturer-specific URL (via
         :func:`infer_manufacturer` if ``manufacturer`` is omitted),
         download the PDF to ``<out_dir>/<slug>/datasheet.pdf``, then
         extract + build.
      4. **LCSC / EasyEDA fallback** — when tier 3 fails (no resolvable
         manufacturer URL, fetch error, extraction failure) and
         ``allow_lcsc_fallback=True``, search LCSC's catalog and convert
         the EasyEDA CAD model via ``easyeda2kicad``. Free, fast, covers
         the long tail (Microchip / Infineon / AMD / Maxim / etc. that
         the datasheet URL resolver can't reach). Requires the optional
         ``[lcsc]`` dependency.
      5. **DigiKey + Ultra Librarian fallback — OFF by default
         (``allow_digikey_fallback=False``).** DEMOTED 2026-05-30: a live
         cross-backend evaluation showed DigiKey returns **0 usable CAD**
         (0/15) — its ``/media`` "EDA Models" link is an interactive Ultra
         Librarian *portal page* (login + export form), not a downloadable
         bundle, so every fetch fails after burning ~2.6 s + quota. Linking a
         UL account to DigiKey does NOT help: the API uses app-level OAuth
         with no user context, so the link still returns the gated portal URL
         (re-verified after linkage). DigiKey's value is *selection metadata*
         (the ``find_parts`` tool), not CAD. Opt in with
         ``allow_digikey_fallback=True`` if you want to try it for a specific
         part, but expect it to contribute nothing on current evidence.
         See ``design/phase_10b_retrieval_coverage_findings.md``.

    Set ``allow_extract=False`` to refuse the extraction step entirely —
    useful for "use only what's cached" workflows where token-spending
    requires explicit opt-in. Set ``allow_fetch=False`` to refuse network
    PDF downloads (LCSC still allowed unless explicitly disabled; DigiKey
    tier 5 is off by default — see above). Set ``allow_lcsc_fallback=False``
    to refuse tier 4; set ``allow_digikey_fallback=True`` to opt back into the
    (currently CAD-useless) tier 5.

    **KiCad built-in libraries** (``allow_kicad_lib=True`` default) are a free,
    local, no-cost **tier 1.5** — right after the checkpoint, *before* any
    token-spending extraction. When KiCad's installed stock libraries already
    carry the part as a **complete** symbol+footprint (e.g. ``AMS1117``,
    ``NE555P``, ``ATmega328P`` — anything whose symbol names a default
    footprint), we adopt it and stop: zero network, zero API cost, verified
    CAD. If KiCad has only a *generic* symbol with no default footprint (e.g.
    ``LM358``), this tier doesn't terminate — it falls through so a downstream
    tier can supply a footprint. Set ``allow_kicad_lib=False`` to skip it.

    **Ultra Librarian local bundles** (``ul_bundle`` / ``ul_dir``) slot in as
    tier 3.5 — *ahead of* the LCSC/DigiKey aggregators, because a hand-
    exported, account-verified UL bundle beats a generic auto-convert. UL
    gives no scriptable download API, so the workflow is: log into your UL
    account, export the part as a KiCad bundle, and point kicad_mcp at it.
      * ``ul_bundle=<dir-or-zip>`` — an explicit bundle for *this* part.
      * ``ul_dir=<folder>`` — a standing cache of exports; the folder is
        scanned for a sub-dir or ``.zip`` whose name contains the MPN
        (e.g. ``ul_BQ25622RYKR/`` or ``BQ25622RYKR.zip``).
    ``ul_bundle`` wins if both are given. The tier only fires when the
    extraction tiers (1-3) miss — which, for the long-tail parts UL is good
    for, they usually do. No network, no key.

    **BGA pinout second-pass** (``allow_pinout_pass=True`` default): when
    the footprint extractor returns a ``ball_grid`` AND fewer pin entries
    than the grid implies, a second LLM pass via
    :func:`extract_pinout_table` reads the pin-assignment table and
    merges the resulting pins. Only fires for BGA / WLCSP (where the
    geometry extractor often can't fit the whole pin list); skipped for
    SOIC / QFN / DIP since their pin tables are short enough that the
    first pass already gets them all. Adds ~$0.20-0.50 to tiers 2/3
    when triggered; never fires for tiers 1, 4, or 5.

    ``banking`` ("auto" | "on" | "off", SR-87) selects the single-unit symbol
    pin layout: "auto" role-banks mid-size parts (≥12 pins; power top, ground
    bottom, control/analog left, ports in contiguous runs) and keeps the legacy
    alternate-L/R layout below that; "on"/"off" force it regardless of pin
    count. The classification report is surfaced on ``GeneratePartResult.banks``
    (None when the legacy layout ran or no symbol was built).

    ``multi_unit`` ("auto" | "on" | "off", SR-87 session 2) selects the banked
    MULTI-UNIT emission for large parts: "auto" splits banks across
    separately-placeable KiCad units (control/analog unit, IO port units,
    dedicated power unit last) at ≥64 pins; "on"/"off" force it either way.
    The unit plan rides in ``GeneratePartResult.banks["units"]``.

    ``out_dir`` defaults to ``./kicad_mcp_generated/<slug>/``. Returns a
    :class:`GeneratePartResult` — the ``source`` field tells the caller
    which tier hit (``"checkpoint" | "local_pdf" | "fetched_pdf" | "lcsc"
    | "digikey"``), and ``estimated_cost_usd`` is 0 for tiers 1, 4, and 5,
    ~$0.50 for tiers 2 and 3.

    When ``library_dir`` is set, the generated part is ALSO registered with
    the HTTP-library workflow: the symbol is merged into
    ``<library_dir>/<namespace>.kicad_sym`` (one growing library), the
    footprint is copied to ``<library_dir>/<namespace>.pretty/``, and the
    part is added to the catalog at ``<library_dir>/catalog.json`` for
    :class:`~kicad_mcp.library_server.PartsHttpServer` to serve. Defaults
    off — when unset, the per-part output layout from prior versions is
    preserved (backward-compat).
    """
    t0 = time.monotonic()
    slug = _slugify_part_number(part_number)
    corpus = Path(corpus_root) if corpus_root else default_corpus_root()
    out_root = Path(out_dir) if out_dir else Path.cwd() / footprint_lib_namespace / slug
    out_root.mkdir(parents=True, exist_ok=True)
    library_dir_p = Path(library_dir) if library_dir else None
    ul_bundle_p = Path(ul_bundle) if ul_bundle else None
    ul_dir_p = Path(ul_dir) if ul_dir else None

    result = GeneratePartResult(ok=False, part_number=part_number)

    # Which vendor tiers may be consulted for a fidelity *reference* when the
    # footprint is extraction-built (issue SR-86). kicad_builtin is local +
    # free; LCSC needs the network, so it also gates on allow_fetch.
    fidelity_reference = {
        "kicad_builtin": allow_kicad_lib,
        "lcsc": allow_lcsc_fallback and allow_fetch,
    }

    # --- Tier 1: checkpoint hit -------------------------------------------
    ckpt = _find_checkpoint(corpus, part_number)
    if ckpt is not None:
        ckpt_data = json.loads(ckpt.read_text())
        if ckpt_data.get("ok") and ckpt_data.get("extraction"):
            try:
                extraction = FootprintExtraction.model_validate(ckpt_data["extraction"])
            except Exception as exc:
                result.error = f"checkpoint {ckpt} failed schema validation: {exc}"
                result.wall_seconds = time.monotonic() - t0
                return result
            result.source = "checkpoint"
            result.checkpoint_path = ckpt
            return _build_outputs(
                result, extraction, out_root, slug,
                footprint_lib_namespace=footprint_lib_namespace,
                library_dir=library_dir_p,
                manufacturer=manufacturer,
                t0=t0,
                attach_3d=attach_3d,
                fidelity_reference=fidelity_reference,
                banking=banking,
                multi_unit=multi_unit,
            )

    # --- Tier 1.5: KiCad built-in libraries -------------------------------
    # Free, local, no API cost. Only *terminates* the cascade when KiCad has a
    # COMPLETE part (symbol + a resolvable default footprint); a generic
    # symbol-only hit falls through so a later tier can supply a footprint.
    kb_reason: str | None = "allow_kicad_lib=False so it was skipped"
    if allow_kicad_lib:
        kb_res = _try_kicad_builtin(
            part_number, out_root, t0,
            library_dir=library_dir_p,
            footprint_lib_namespace=footprint_lib_namespace,
            manufacturer=manufacturer,
        )
        if kb_res.ok:
            return kb_res
        kb_reason = kb_res.error

    # --- Tier 2: local PDF + extract --------------------------------------
    pdf = _find_corpus_pdf(corpus, part_number)
    if pdf is not None:
        if not allow_extract:
            result.error = (
                f"local PDF found at {pdf} but allow_extract=False — "
                f"set it to True to spend API tokens on extraction"
            )
            result.pdf_path = pdf
            result.wall_seconds = time.monotonic() - t0
            return result
        return _extract_and_build(
            result, pdf, out_root, slug, source_label="local_pdf",
            footprint_lib_namespace=footprint_lib_namespace,
            library_dir=library_dir_p,
            manufacturer=manufacturer,
            corpus_root=corpus, save_checkpoint=save_checkpoint, t0=t0,
            allow_pinout_pass=allow_pinout_pass,
            attach_3d=attach_3d,
            fidelity_reference=fidelity_reference,
            banking=banking,
            multi_unit=multi_unit,
        )

    # --- Tier 3: fetch + extract ------------------------------------------
    # Failures here cascade into Tier 4 (LCSC) when allowed. The exact
    # failure reason is preserved in ``tier3_reason`` so the final error
    # surfaces both tier 3 and tier 4 attempts when neither works.
    tier3_reason: Optional[str] = None

    if not allow_fetch:
        tier3_reason = (
            f"no checkpoint or local PDF for {part_number!r}; "
            f"allow_fetch=False so refusing to download a fresh datasheet"
        )
    elif not allow_extract:
        tier3_reason = (
            f"no checkpoint or local PDF for {part_number!r}; "
            f"allow_extract=False so refusing to extract a freshly-fetched PDF"
        )
    else:
        mfg = manufacturer or infer_manufacturer(part_number)
        if not mfg:
            tier3_reason = (
                f"cannot guess manufacturer from part number {part_number!r} "
                f"for datasheet URL resolution (pass manufacturer= for "
                f"tier-3 retry)"
            )
        else:
            pdf_dest = out_root / "datasheet.pdf"
            fetch_res = datasheets.fetch_datasheet(part_number, mfg, pdf_dest)
            if not fetch_res.ok:
                tier3_reason = (
                    f"datasheet fetch failed for {part_number!r} "
                    f"(mfg={mfg!r}): {fetch_res.error}"
                )
            else:
                # Tier 3 fetch succeeded — extract + build.
                result.pdf_path = Path(fetch_res.path) if fetch_res.path else pdf_dest
                built = _extract_and_build(
                    result, result.pdf_path, out_root, slug,
                    source_label="fetched_pdf",
                    footprint_lib_namespace=footprint_lib_namespace,
                    library_dir=library_dir_p,
                    manufacturer=manufacturer,
                    corpus_root=corpus, save_checkpoint=save_checkpoint, t0=t0,
                    allow_pinout_pass=allow_pinout_pass,
                    attach_3d=attach_3d,
                    fidelity_reference=fidelity_reference,
                    banking=banking,
                    multi_unit=multi_unit,
                )
                if built.ok:
                    return built
                # Extraction failed despite successful fetch — preserve
                # reason and let Tier 4 retry.
                tier3_reason = built.error or "tier-3 extraction failed"
                # Reset partial state so Tier 4 starts clean.
                result.error = None
                result.warnings = []

    # --- Tier 3.5: Ultra Librarian local bundle --------------------------
    # A hand-exported, account-verified UL bundle beats a generic LCSC/DigiKey
    # auto-convert, so it runs ahead of those aggregators. ``ul_bundle`` is an
    # explicit per-part path; ``ul_dir`` is a standing cache scanned by MPN.
    ul_reason: Optional[str] = None
    ul_src: Optional[Path] = None
    if ul_bundle_p is not None:
        ul_src = ul_bundle_p
    elif ul_dir_p is not None:
        ul_src = _find_ul_bundle_in_dir(ul_dir_p, part_number)
        if ul_src is None:
            ul_reason = (
                f"no UL bundle whose name contains {part_number!r} found in "
                f"ul_dir={ul_dir_p}"
            )
    if ul_src is not None:
        ul_res = _try_ultralibrarian(
            part_number, ul_src, out_root, t0,
            manufacturer=manufacturer,
            library_dir=library_dir_p,
            footprint_lib_namespace=footprint_lib_namespace,
            attach_3d=attach_3d,
        )
        if ul_res.ok:
            if tier3_reason:
                ul_res.warnings.append(
                    f"tiers 1-3 missed, adopted Ultra Librarian bundle: {tier3_reason}"
                )
            return ul_res
        ul_reason = ul_res.error or "Ultra Librarian bundle adoption failed"

    # --- Tier 4: LCSC / EasyEDA fallback ---------------------------------
    # Failures here cascade into Tier 5 (DigiKey) when allowed. The exact
    # tier-4 reason is preserved in ``tier4_reason`` so the final error
    # surfaces all attempts when neither tier works.
    tier4_reason: Optional[str] = None
    if allow_lcsc_fallback:
        lcsc_res = _try_lcsc(
            part_number, manufacturer, out_root, t0,
            library_dir=library_dir_p,
            footprint_lib_namespace=footprint_lib_namespace,
            attach_3d=attach_3d,
        )
        if lcsc_res.ok:
            # Stitch in the tier-3 reason as a warning so the caller knows
            # the upstream path failed (might be a bug worth fixing).
            if tier3_reason:
                lcsc_res.warnings.append(
                    f"tier-3 (fetch+extract) failed, fell through to LCSC: {tier3_reason}"
                )
            if ul_reason:
                lcsc_res.warnings.append(
                    f"tier-3.5 (Ultra Librarian) skipped/failed, fell through to LCSC: {ul_reason}"
                )
            return lcsc_res
        tier4_reason = lcsc_res.error or "tier-4 LCSC fetch failed"
    else:
        tier4_reason = "allow_lcsc_fallback=False so tier-4 LCSC was skipped"

    # --- Tier 5: DigiKey + Ultra Librarian fallback ---------------------
    if allow_digikey_fallback:
        dk_res = _try_digikey(
            part_number, manufacturer, out_root, t0,
            library_dir=library_dir_p,
            footprint_lib_namespace=footprint_lib_namespace,
            attach_3d=attach_3d,
        )
        if dk_res.ok:
            # Stitch upstream reasons in as warnings so the caller can
            # see why we fell through this far.
            if tier3_reason:
                dk_res.warnings.append(
                    f"tier-3 (fetch+extract) failed, fell through to DigiKey: {tier3_reason}"
                )
            if tier4_reason:
                dk_res.warnings.append(
                    f"tier-4 (LCSC) failed, fell through to DigiKey: {tier4_reason}"
                )
            if ul_reason:
                dk_res.warnings.append(
                    f"tier-3.5 (Ultra Librarian) skipped/failed: {ul_reason}"
                )
            return dk_res
        # All tiers failed — combined error.
        result.error = (
            f"all resolution tiers failed for {part_number!r}:\n"
            f"  tier-1.5 (KiCad stock): {kb_reason}\n"
            f"  tier-3: {tier3_reason}\n"
            f"  tier-3.5 (Ultra Librarian): {ul_reason or 'no ul_bundle/ul_dir provided'}\n"
            f"  tier-4 (LCSC): {tier4_reason}\n"
            f"  tier-5 (DigiKey): {dk_res.error}"
        )
    else:
        result.error = (
            f"all enabled resolution tiers failed for {part_number!r}:\n"
            f"  tier-1.5 (KiCad stock): {kb_reason}\n"
            f"  tier-3: {tier3_reason}\n"
            f"  tier-3.5 (Ultra Librarian): {ul_reason or 'no ul_bundle/ul_dir provided'}\n"
            f"  tier-4 (LCSC): {tier4_reason}\n"
            f"  tier-5 (DigiKey): allow_digikey_fallback=False so refusing retry"
        )

    result.wall_seconds = time.monotonic() - t0
    return result
