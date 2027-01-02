"""The pinout pass, corpus checkpoint / PDF lookups, extraction, and ``.kicad_mod`` /
``.kicad_sym`` output building.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

from silkrein.parts.extraction import generate_part_checks
from silkrein.parts.extraction.dimension_check import TURNED
from silkrein.parts.extraction.generate import (
    _footprint_name,
    _normalize_family,
    build_footprint_from_extraction,
)
from silkrein.parts.extraction.generate_part_register import register_result
from silkrein.parts.extraction.generate_part_result import (
    GeneratePartResult,
    _estimate_cost_usd,
)
from silkrein.parts.extraction.generate_part_threed import (
    _attach_3d_to_result,
)
from silkrein.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.part_checkpoint import (
    find_checkpoints,
    record_verdict,
    write_checkpoint,
)
from silkrein.parts.extraction.stray_leads import stand_so_in
from silkrein.parts.extraction.symbol_build import build_symbol_from_extraction
from silkrein.parts.extraction.turned_part import verify_in_any_turn
from silkrein.parts.footprints.owned import editing

# Pins a datasheet may leave without a name.
_NAMELESS_OK = ("nc", "reserved", "exposed_pad")


def _should_run_pinout_pass(extraction: FootprintExtraction) -> bool:
    """Is the pin list incomplete, so that a second pass over the pin table pays?

    True when it is shorter than ``pin_count``, or than what the ball grid
    implies, or when a pin has no name (#576: a QFN whose first pass returned
    half its pins, or bare numbers, got a symbol like that).
    """
    leads = [p for p in extraction.pins if p.function != "exposed_pad"]
    if any(not (p.name or "").strip() and p.function not in _NAMELESS_OK for p in leads):
        return True
    if extraction.pin_count and len(leads) >= extraction.pin_count:
        return False
    expected = _estimate_ball_count(extraction.ball_grid) if extraction.ball_grid else None
    return len(leads) < (expected or extraction.pin_count or 1)


def _merge_pinout(extraction: FootprintExtraction, pins: list, warnings: list[str]) -> bool:
    """Take the pin table's ``pins`` unless the first pass already had more."""
    def named(ps: list) -> int:
        return sum(1 for p in ps if (p.name or "").strip())

    if named(pins) < named(extraction.pins):
        warnings.append(
            f"pinout pass: read only {named(pins)} named pins, the first pass had "
            f"{named(extraction.pins)}; kept those")
        return False
    extraction.pins = pins
    return True


def _estimate_ball_count(ball_grid) -> Optional[int]:
    """Estimate the populated ball count from a BallGrid spec.

    Parses ``rows`` (JEDEC letter range like "A-P") and ``cols`` (numeric
    range like "1-16"); returns rows * cols minus the depopulated count.
    Returns ``None`` when the ranges can't be parsed — caller treats that
    as "fire unconditionally when pins is empty."
    """
    from silkrein.parts.footprints.generators import parse_jedec_row_range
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
    """Invoke the pinout extractor. Returns the result regardless
    of success — caller handles ``ok=False`` cases.

    Catches import errors so the second pass degrades cleanly when the
    ``[extract]`` extra isn't installed (anthropic SDK missing).
    """
    try:
        from silkrein.parts.extraction.pinout_extractor import extract_pinout_table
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
    """The checkpoint :func:`generate_part` would build ``part_number`` from:
    the best of :func:`~.part_checkpoint.find_checkpoints` that was not
    contradicted."""
    return next(
        (c.path for c in find_checkpoints(corpus, part_number) if not c.contradicted), None)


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


def _pass_cost(res: Any) -> float:
    """What one pass cost, by the model that answered it."""
    return _estimate_cost_usd(
        input_tokens=res.input_tokens, output_tokens=res.output_tokens,
        cache_read_tokens=res.cache_read_tokens,
        cache_creation_tokens=res.cache_creation_tokens,
        model=getattr(res, "model", None) or DEFAULT_EXTRACTION_MODEL)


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

    When the pin list is incomplete (:func:`_should_run_pinout_pass`) a second
    LLM pass via :func:`extract_pinout_table` reads the pin table.

    Updates ``result`` with token counts + source label + paths; returns it.
    """
    from silkrein.parts.extraction import extract_footprint_dims  # lazy: imports anthropic SDK

    result.pdf_path = pdf
    result.source = source_label

    extract_res = extract_footprint_dims(pdf, part_number_hint=result.part_number)
    result.input_tokens = extract_res.input_tokens
    result.output_tokens = extract_res.output_tokens
    result.cache_read_tokens = extract_res.cache_read_tokens
    result.cache_creation_tokens = extract_res.cache_creation_tokens

    if not extract_res.ok or extract_res.extraction is None:
        # Roll up cost even on failure so the caller knows what was spent.
        result.estimated_cost_usd = _pass_cost(extract_res)
        result.error = f"extraction failed: {extract_res.error}"
        result.wall_seconds = time.monotonic() - t0
        return result

    extraction = extract_res.extraction

    # --- second pass for an incomplete pin list. Token totals are summed
    #     across both passes so callers see the true cost.
    pinout_res = None
    if allow_pinout_pass and _should_run_pinout_pass(extraction):
        pinout_res = _run_pinout_pass(
            pdf, extraction, result.part_number, result.warnings,
        )
        if pinout_res is not None and pinout_res.ok and pinout_res.extraction is not None:
            merged = _merge_pinout(
                extraction, pinout_res.extraction.pins, result.warnings)
            # Mirror notes from the pinout extractor up to the footprint
            # extraction (depopulation hints, alt-function callouts).
            if pinout_res.extraction.notes:
                existing = extraction.notes or ""
                extraction.notes = (
                    (existing + " | " if existing else "")
                    + f"pinout pass: {pinout_res.extraction.notes}"
                )
            if merged:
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
    result.estimated_cost_usd = sum(
        _pass_cost(res) for res in (extract_res, pinout_res) if res is not None)

    review = [*(getattr(extract_res, "review_reasons", None) or ()),
              *(getattr(pinout_res, "review_reasons", None) or ())]

    if save_checkpoint:
        # Before the build: the tokens are spent, whatever becomes of the part.
        try:
            # Persist the merged extraction so tier-1 hits skip BOTH passes
            # on next call. The extract_res dict still carries token counts
            # from the geometry pass; we overwrite its extraction field
            # with the merged extraction so the checkpoint's pins[] is
            # authoritative.
            ckpt_data = extract_res.to_dict()
            ckpt_data["review_reasons"] = review
            ckpt_data["extraction"] = extraction.model_dump()
            if pinout_res is not None:
                ckpt_data["pinout_pass"] = pinout_res.to_dict()
            result.checkpoint_path = write_checkpoint(
                corpus_root, result.part_number, ckpt_data)
        except OSError as exc:
            result.warnings.append(
                f"could not save checkpoint under {corpus_root}: {exc}"
            )

    built = _build_outputs(
        result, extraction, out_root, slug,
        footprint_lib_namespace=footprint_lib_namespace,
        library_dir=library_dir,
        manufacturer=manufacturer,
        t0=t0,
        attach_3d=attach_3d,
        fidelity_reference=fidelity_reference,
        banking=banking,
        multi_unit=multi_unit,
        review_reasons=review,
        variant=getattr(extract_res, "variant", None),
    )
    if save_checkpoint and built.checkpoint_path is not None:
        record_verdict(built.checkpoint_path, built)
    return built


def report_extraction(
    result: GeneratePartResult, extraction: FootprintExtraction,
    review_reasons: Sequence[str], variant: dict | None,
) -> None:
    """Everything the extractor was unsure about, in ``result.warnings`` (#576):
    the notes hold lines like "PACKAGE MISMATCH WARNING" that nobody saw."""
    if (extraction.overall_confidence or "").lower() == "low":
        result.warnings.append(
            "extraction: low confidence — the dimensions were inferred, not read from "
            "a printed land pattern; compare the part with the datasheet")
    result.warnings.extend(f"extraction: review: {why}" for why in review_reasons)
    if variant and variant.get("family"):
        size = f"-{variant['pins']}" if variant.get("pins") else ""
        result.warnings.append(
            f"extraction: the datasheet's order table says {result.part_number} is "
            f"{variant['family']}{size} (page {variant.get('page')})")
    if (extraction.notes or "").strip():
        result.warnings.append(f"extraction note: {extraction.notes.strip()}")


def _withhold_confirmation(
    result: GeneratePartResult, review_reasons: Sequence[str],
) -> None:
    """A part that matches a reference is not confirmed while the extraction
    itself disagrees with the order table: both may show the wrong package. The catalog
    keeps the verdict and not the warnings, so an unconfirmed part gets the reasons too."""
    verdict = result.verification
    if verdict and verdict.get("status") == "confirmed" and (
            verdict.get("reference") or {}).get("source") == "kicad_builtin":
        review_reasons = [r for r in review_reasons if not r.endswith(TURNED)]
    if not review_reasons or not verdict or verdict.get("status") == "contradicted":
        return
    said = verdict.get("reasons") or []
    result.verification = {
        **verdict, "status": "unconfirmed",
        "reasons": [*(r for r in review_reasons if r not in said), *said]}


#: Doubts of the footprint builder that no reference settles: KiCad's lands do not say
#: which end of a diode the datasheet calls the cathode.
_BUILD_DOUBTS = ("polarity_assumed", "polarity_unmarked")
#: Doubts about the direction the pins run in. KiCad's footprint has the same number at
#: every place when it confirms the part, so then they are settled; a user's drawing may
#: have been copied from the same bottom view.
_HAND_DOUBTS = ("mirrored_balls", "clockwise")


def _build_doubts(result: GeneratePartResult, issues: Sequence[dict]) -> list[str]:
    """What the footprint builder had to assume, where the verdict does not answer it."""
    verdict = result.verification or {}
    source = (verdict.get("reference") or {}).get("source")
    settled = verdict.get("status") == "confirmed" and source == "kicad_builtin"
    kinds = _BUILD_DOUBTS if settled else _BUILD_DOUBTS + _HAND_DOUBTS
    out = [i["detail"] for i in issues if i["kind"] in kinds]
    # A long land still covers most of its place after a shift, so KiCad's footprint
    # confirms the part. It settles this only where its own lead stands off as well.
    path = (verdict.get("reference") or {}).get("path")
    if verdict.get("status") == "confirmed" and path:
        out += [i["detail"] for i in issues
                if i["kind"] == "stray_lead" and not stand_so_in(path, i["detail"])]
    return out


def _pad_numbers(mod_path: Path | None) -> list[str] | None:
    """The numbered pads of the emitted footprint, for the symbol to cover."""
    from silkrein.parts.footprints.parse import parse_kicad_mod
    if mod_path is None:
        return None
    try:
        pads = parse_kicad_mod(mod_path).pads
    except (OSError, ValueError):
        return None
    return list(dict.fromkeys(p.number for p in pads if p.number)) or None


def _upgrade_legacy_footprint_format(
    mod_dir: Path, mod_path: Path, result: GeneratePartResult,
) -> None:
    """SR-564: rewrite a legacy KiCad-5 ``(module …)`` footprint in place.

    Some sources still write the KiCad-5 ``(module …)`` head token, and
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
    from silkrein.parts.footprints import upgrade_saved_footprint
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
    review_reasons: Sequence[str] = (),
    variant: dict | None = None,
) -> GeneratePartResult:
    """Run the footprint dispatcher AND the symbol builder against
    ``extraction``; populate ``result`` with paths and metadata.

    ``banking`` ("auto" | "on" | "off", SR-87) is forwarded to
    :func:`build_symbol_from_extraction`; the resulting role-banking report
    (when the banked layout runs) is copied onto ``result.banks``.

    The part is verified before it is registered; a contradicted one is left on
    disk with ``ok=False`` and never reaches the library (#575).
    """
    report_extraction(result, extraction, review_reasons, variant)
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
        from silkrein.parts.extraction.land_pattern_calc import summary_line
        result.land_pattern = fp_res.land_pattern
        result.warnings.append(f"footprint: {summary_line(fp_res.land_pattern)}")
        result.warnings.extend(f"footprint: {w}" for w in fp_res.land_pattern["warnings"])
    result.warnings.extend(f"footprint: {w}" for w in fp_res.warnings)

    # SR-564: upgrade the freshly written .pretty out of the legacy KiCad-5
    # ``(module …)`` form so build_project can consume the part (all
    # extraction tiers — checkpoint, local PDF, fetched PDF).
    with editing(fp_res.path):
        _upgrade_legacy_footprint_format(mod_dir, fp_res.path, result)

    # --- symbol -----------------------------------------------------------
    # The file that was written, which is beside ``mod_path`` when that is not ours (#59).
    fp_lib_ref = f"{footprint_lib_namespace}:{fp_res.path.stem}"
    sym_path = out_root / f"{slug}.kicad_sym"
    sym_res = build_symbol_from_extraction(
        extraction, sym_path,
        footprint_lib_name=fp_lib_ref,
        banking=banking,
        multi_unit=multi_unit,
        footprint_pad_numbers=_pad_numbers(result.kicad_mod_path),
        part=result.part_number,
    )
    if sym_res.ok:
        result.kicad_sym_path = sym_res.path
        result.ref_prefix = sym_res.ref_prefix
        result.pin_count = sym_res.pin_count
        result.banks = sym_res.banks
        result.pin_renames = dict(sym_res.pin_renames)
        result.warnings.extend(f"symbol: {w}" for w in sym_res.warnings)
    else:
        # Symbol generation is best-effort. A footprint-only result is still
        # useful (BGAs in geometry-only mode, etc.) — record the reason but
        # don't flip ok to False.
        result.warnings.append(f"symbol build skipped: {sym_res.error}")

    # --- verification: fidelity against a reference, compliance, and the
    # verdict. Only a contradicted part comes back with ok=False. A datasheet may
    # draw the part turned, which is no contradiction (#575).
    result.ok = True
    verify_in_any_turn(result, lambda r: generate_part_checks.verify_part(
        r, extraction, out_root,
        manufacturer=manufacturer,
        fidelity_reference=fidelity_reference or {},
    ))
    _withhold_confirmation(
        result, [*review_reasons, *_build_doubts(result, fp_res.issues)])
    if not result.ok:
        result.wall_seconds = time.monotonic() - t0
        return result

    if library_dir is not None:
        try:
            register_result(
                result, library_dir, namespace=footprint_lib_namespace,
                manufacturer=manufacturer,
                description=f"Extracted {extraction.part_number} "
                            f"({result.family_canonical})",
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

    result.wall_seconds = time.monotonic() - t0
    return result
