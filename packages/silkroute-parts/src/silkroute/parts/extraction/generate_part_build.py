"""The pinout pass, corpus checkpoint / PDF lookups, extraction, and ``.kicad_mod`` /
``.kicad_sym`` output building.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from silkroute.parts.extraction.generate import (
    _footprint_name,
    _normalize_family,
    build_footprint_from_extraction,
)
from silkroute.parts.extraction.generate_part_checks import (
    _attach_compliance,
    _attach_fidelity,
    _register_extraction_with_library,
)
from silkroute.parts.extraction.generate_part_result import (
    GeneratePartResult,
    _estimate_cost_usd,
)
from silkroute.parts.extraction.generate_part_threed import (
    _attach_3d_to_result,
)
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.extraction.symbol_build import build_symbol_from_extraction


def _should_run_pinout_pass(extraction: FootprintExtraction) -> bool:
    """Decide whether to invoke the BGA pinout-table extractor as a second pass.

    Fires when the geometry extractor identified a ball_grid (BGA / WLCSP)
    but returned fewer pin entries than the grid implies. Non-BGA parts
    (SOIC / QFN / DIP) skip the second pass — their pin tables are short
    enough that the first pass already gets them all.

    When the row/col strings are malformed (extractor returned a ball_grid
    but couldn't fit the rows/cols range in the schema), we default to
    "fire if pins is empty" — better to spend $0.20 on a second pass than
    ship a symbol with no signal names.
    """
    bg = extraction.ball_grid
    if bg is None:
        return False
    expected = _estimate_ball_count(bg)
    if expected is None:
        # Row/col parse failed — fire only when pins is outright empty.
        return len(extraction.pins) == 0
    return len(extraction.pins) < expected


def _estimate_ball_count(ball_grid) -> Optional[int]:
    """Estimate the populated ball count from a BallGrid spec.

    Parses ``rows`` (JEDEC letter range like "A-P") and ``cols`` (numeric
    range like "1-16"); returns rows * cols minus the depopulated count.
    Returns ``None`` when the ranges can't be parsed — caller treats that
    as "fire unconditionally when pins is empty."
    """
    from silkroute.parts.footprints.generators import parse_jedec_row_range
    try:
        rows = parse_jedec_row_range(ball_grid.rows)
    except Exception:
        return None
    cols_str = (ball_grid.cols or "").strip()
    if "-" in cols_str:
        a, _, b = cols_str.partition("-")
        try:
            cols = int(b.strip()) - int(a.strip()) + 1
        except ValueError:
            return None
    else:
        try:
            cols = int(cols_str)
        except ValueError:
            return None
    if rows < 1 or cols < 1:
        return None
    depop = len(ball_grid.depopulated_balls or [])
    return max(0, rows * cols - depop)


def _run_pinout_pass(
    pdf: Path,
    extraction: FootprintExtraction,
    part_number: str,
    warnings: list[str],
) -> Optional["PinoutExtractionResult"]:  # noqa: F821 — forward ref
    """Invoke the pinout extractor for a BGA. Returns the result regardless
    of success — caller handles ``ok=False`` cases.

    Catches import errors so the second pass degrades cleanly when the
    ``[extract]`` extra isn't installed (anthropic SDK missing).
    """
    try:
        from silkroute.parts.extraction.pinout_extractor import extract_pinout_table
    except ImportError as exc:
        warnings.append(
            f"pinout pass skipped: pinout_extractor unavailable: {exc}"
        )
        return None
    return extract_pinout_table(
        pdf,
        part_number_hint=part_number,
        package_hint=extraction.package_family,
    )


def _extract_first_symbol_name(sym_path: Path | str) -> str:
    """Pull the first ``(symbol "NAME"`` from a one-symbol .kicad_sym so
    the catalog's ``symbol_name`` matches what KiCad will look up."""
    text = Path(sym_path).read_text()
    for line in text.splitlines():
        if line.lstrip().startswith('(symbol "'):
            try:
                first = line.index('"') + 1
                return line[first:line.index('"', first)]
            except ValueError:
                continue
    return ""


def _find_checkpoint(corpus: Path, part_number: str) -> Optional[Path]:
    """Search ``<corpus>/extraction_checkpoints/*.extraction.json`` for one
    whose ``extraction.part_number`` matches ``part_number`` (case-insensitive,
    normalized). Returns the most-recently-modified match.
    """
    ckpt_dir = corpus / "extraction_checkpoints"
    if not ckpt_dir.is_dir():
        return None
    normalized = part_number.upper().strip()
    matches: list[Path] = []
    for ckpt in ckpt_dir.glob("*.extraction.json"):
        try:
            data = json.loads(ckpt.read_text())
        except Exception:
            continue
        ext = data.get("extraction") or {}
        ext_pn = str(ext.get("part_number") or "").upper().strip()
        if ext_pn == normalized:
            matches.append(ckpt)
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0]


def _find_corpus_pdf(corpus: Path, part_number: str) -> Optional[Path]:
    """Walk the corpus tier directories for a part folder whose part_number
    matches ``part_number``. Returns the path to its ``datasheet.pdf`` if
    present and non-empty.
    """
    if not corpus.is_dir():
        return None
    normalized = part_number.upper().strip()
    for tier_dir in corpus.iterdir():
        if not tier_dir.is_dir() or not tier_dir.name.startswith("tier"):
            continue
        for part_dir in tier_dir.iterdir():
            if not part_dir.is_dir():
                continue
            meta_path = part_dir / "meta.json"
            if not meta_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text())
            except Exception:
                continue
            ds_pn = str(meta.get("part_number") or "").upper().strip()
            if ds_pn == normalized:
                pdf = part_dir / "datasheet.pdf"
                if pdf.is_file() and pdf.stat().st_size > 0:
                    return pdf
    return None


def _extract_and_build(
    result: GeneratePartResult,
    pdf: Path,
    out_root: Path,
    slug: str,
    *,
    source_label: str,
    footprint_lib_namespace: str,
    corpus_root: Path,
    save_checkpoint: bool,
    t0: float,
    library_dir: Optional[Path] = None,
    manufacturer: Optional[str] = None,
    allow_pinout_pass: bool = True,
    attach_3d: bool = True,
    fidelity_reference: Optional[dict] = None,
    banking: str = "auto",
    multi_unit: str = "auto",
) -> GeneratePartResult:
    """Run the extractor on ``pdf`` and then the dispatcher + symbol builder.

    For BGA / WLCSP parts where the geometry extractor returns a ball_grid
    but fewer pin entries than the grid implies, runs a second LLM pass
    via :func:`extract_pinout_table` and merges the resulting pins.

    Updates ``result`` with token counts + source label + paths; returns it.
    """
    from silkroute.parts.extraction import extract_footprint_dims  # lazy: imports anthropic SDK

    result.pdf_path = pdf
    result.source = source_label

    extract_res = extract_footprint_dims(pdf, part_number_hint=result.part_number)
    result.input_tokens = extract_res.input_tokens
    result.output_tokens = extract_res.output_tokens
    result.cache_read_tokens = extract_res.cache_read_tokens
    result.cache_creation_tokens = extract_res.cache_creation_tokens

    if not extract_res.ok or extract_res.extraction is None:
        # Roll up cost even on failure so the caller knows what was spent.
        result.estimated_cost_usd = _estimate_cost_usd(
            input_tokens=extract_res.input_tokens,
            output_tokens=extract_res.output_tokens,
            cache_read_tokens=extract_res.cache_read_tokens,
            cache_creation_tokens=extract_res.cache_creation_tokens,
        )
        result.error = f"extraction failed: {extract_res.error}"
        result.wall_seconds = time.monotonic() - t0
        return result

    extraction = extract_res.extraction

    # --- BGA second pass: run the pinout extractor when the geometry pass
    #     returned a ball_grid but few/no pins (the common BGA failure mode
    #     where the table doesn't fit in one extractor call). Token totals
    #     are summed across both passes so callers see the true cost.
    pinout_res = None
    if allow_pinout_pass and _should_run_pinout_pass(extraction):
        pinout_res = _run_pinout_pass(
            pdf, extraction, result.part_number, result.warnings,
        )
        if pinout_res is not None and pinout_res.ok and pinout_res.extraction is not None:
            extraction.pins = pinout_res.extraction.pins
            # Mirror notes from the pinout extractor up to the footprint
            # extraction (depopulation hints, alt-function callouts).
            if pinout_res.extraction.notes:
                existing = extraction.notes or ""
                extraction.notes = (
                    (existing + " | " if existing else "")
                    + f"pinout pass: {pinout_res.extraction.notes}"
                )
            result.warnings.append(
                f"pinout pass: merged {len(pinout_res.extraction.pins)} pin "
                f"entries (pages {pinout_res.sliced_pages or 'naive-sliced'})"
            )
        elif pinout_res is not None:
            result.warnings.append(
                f"pinout pass failed: {pinout_res.error or 'unknown'}; "
                f"continuing with geometry-only pins[]"
            )
        # Roll up token usage from the second pass regardless of outcome —
        # the cost was incurred either way.
        if pinout_res is not None:
            result.input_tokens += pinout_res.input_tokens
            result.output_tokens += pinout_res.output_tokens
            result.cache_read_tokens += pinout_res.cache_read_tokens
            result.cache_creation_tokens += pinout_res.cache_creation_tokens

    # Cost rollup: covers BOTH passes when the pinout pass ran.
    result.estimated_cost_usd = _estimate_cost_usd(
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cache_read_tokens=result.cache_read_tokens,
        cache_creation_tokens=result.cache_creation_tokens,
    )

    if save_checkpoint:
        ckpt_dir = corpus_root / "extraction_checkpoints"
        try:
            ckpt_dir.mkdir(parents=True, exist_ok=True)
            ckpt_path = ckpt_dir / f"{slug}.extraction.json"
            # Persist the merged extraction so tier-1 hits skip BOTH passes
            # on next call. The extract_res dict still carries token counts
            # from the geometry pass; we overwrite its extraction field
            # with the merged extraction so the checkpoint's pins[] is
            # authoritative.
            ckpt_data = extract_res.to_dict()
            ckpt_data["extraction"] = extraction.model_dump()
            if pinout_res is not None:
                ckpt_data["pinout_pass"] = pinout_res.to_dict()
            ckpt_path.write_text(json.dumps(ckpt_data, indent=2))
            result.checkpoint_path = ckpt_path
        except OSError as exc:
            result.warnings.append(
                f"could not save checkpoint to {ckpt_dir}: {exc}"
            )

    return _build_outputs(
        result, extraction, out_root, slug,
        footprint_lib_namespace=footprint_lib_namespace,
        library_dir=library_dir,
        manufacturer=manufacturer,
        t0=t0,
        attach_3d=attach_3d,
        fidelity_reference=fidelity_reference,
        banking=banking,
        multi_unit=multi_unit,
    )


def _upgrade_legacy_footprint_format(
    mod_dir: Path, mod_path: Path, result: GeneratePartResult,
) -> None:
    """SR-564: rewrite a legacy KiCad-5 ``(module …)`` footprint in place.

    KicadModTree still writes the KiCad-5 ``(module …)`` head token, and
    ``authoring/library_footprint.build_catalog_entry`` refuses anything but
    a ``(footprint …)`` block — so a "successfully generated" part was
    unusable by our own ``build_project`` (FootprintResolutionError). SR-494
    fixed exactly this for the LCSC backend at ``footprints/lcsc.py``; this
    is the same remedy one level up, covering ALL extraction tiers.
    ``kicad-cli fp upgrade`` is the authoritative converter (the legacy form
    differs by more than its head token). Best-effort: a missing kicad-cli
    must not sink a generation whose geometry is correct, but the
    un-upgraded result gets a loud warning.
    """
    from silkroute.parts.footprints import upgrade_saved_footprint
    note = upgrade_saved_footprint(mod_path)
    if note:
        result.warnings.append(note)


def _build_outputs(
    result: GeneratePartResult,
    extraction: FootprintExtraction,
    out_root: Path,
    slug: str,
    *,
    footprint_lib_namespace: str,
    t0: float,
    library_dir: Optional[Path] = None,
    manufacturer: Optional[str] = None,
    attach_3d: bool = True,
    fidelity_reference: Optional[dict] = None,
    banking: str = "auto",
    multi_unit: str = "auto",
) -> GeneratePartResult:
    """Run the footprint dispatcher AND the symbol builder against
    ``extraction``; populate ``result`` with paths and metadata.

    ``banking`` ("auto" | "on" | "off", SR-87) is forwarded to
    :func:`build_symbol_from_extraction`; the resulting role-banking report
    (when the banked layout runs) is copied onto ``result.banks``.
    """
    fam_canon = _normalize_family(extraction.package_family)
    fp_name = _footprint_name(extraction, fam_canon)

    # --- footprint --------------------------------------------------------
    mod_dir = out_root / f"{fp_name}.pretty"
    mod_path = mod_dir / f"{fp_name}.kicad_mod"
    fp_res = build_footprint_from_extraction(extraction, mod_path)
    if not fp_res.ok:
        result.error = f"footprint build failed: {fp_res.error}"
        result.family_canonical = fp_res.family_canonical
        result.wall_seconds = time.monotonic() - t0
        return result
    result.kicad_mod_path = fp_res.path
    result.family_canonical = fp_res.family_canonical
    result.family_matched = fp_res.family_matched
    if fp_res.land_pattern is not None:
        from silkroute.parts.extraction.land_pattern_calc import summary_line
        result.land_pattern = fp_res.land_pattern
        result.warnings.append(f"footprint: {summary_line(fp_res.land_pattern)}")
        result.warnings.extend(f"footprint: {w}" for w in fp_res.land_pattern["warnings"])
    result.warnings.extend(f"footprint: {w}" for w in fp_res.warnings)

    # SR-564: upgrade the freshly written .pretty out of the legacy KiCad-5
    # ``(module …)`` form so build_project can consume the part (all
    # extraction tiers — checkpoint, local PDF, fetched PDF).
    _upgrade_legacy_footprint_format(mod_dir, mod_path, result)

    # --- symbol -----------------------------------------------------------
    fp_lib_ref = f"{footprint_lib_namespace}:{fp_name}"
    sym_path = out_root / f"{slug}.kicad_sym"
    sym_res = build_symbol_from_extraction(
        extraction, sym_path,
        footprint_lib_name=fp_lib_ref,
        banking=banking,
        multi_unit=multi_unit,
    )
    if sym_res.ok:
        result.kicad_sym_path = sym_res.path
        result.ref_prefix = sym_res.ref_prefix
        result.pin_count = sym_res.pin_count
        result.banks = sym_res.banks
        result.warnings.extend(f"symbol: {w}" for w in sym_res.warnings)
    else:
        # Symbol generation is best-effort. A footprint-only result is still
        # useful (BGAs in geometry-only mode, etc.) — record the reason but
        # don't flip ok to False.
        result.warnings.append(f"symbol build skipped: {sym_res.error}")

    if library_dir is not None:
        try:
            _register_extraction_with_library(
                result, extraction, library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                manufacturer=manufacturer,
            )
        except Exception as exc:  # noqa: BLE001
            result.warnings.append(f"library registration failed: {exc}")

    if attach_3d:
        try:
            _attach_3d_to_result(
                result,
                out_root=out_root,
                library_dir=library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                extraction=extraction,
            )
        except Exception as exc:  # noqa: BLE001 — 3D attachment is best-effort
            result.warnings.append(f"3d: orchestrator failed: {exc}")

    # --- fidelity: diff the extraction-built footprint vs a vendor reference
    # (issue SR-86). Best-effort — never flips ok, never changes emission.
    _attach_fidelity(
        result, out_root,
        manufacturer=manufacturer,
        fidelity_reference=fidelity_reference or {},
    )

    # --- compliance: graphics-aware validator + DRC hard violations on the
    # emitted footprint (issue SR-86). Best-effort — never flips ok.
    _attach_compliance(result)

    result.ok = True
    result.wall_seconds = time.monotonic() - t0
    return result
