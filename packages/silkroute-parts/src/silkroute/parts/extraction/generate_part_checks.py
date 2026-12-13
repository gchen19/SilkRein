"""Compliance verdict and datasheet-fidelity diff (SR-86), and registering an extraction-built part
with the library.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkroute.parts.extraction.generate_part_format import copy_footprint_to_library
from silkroute.parts.extraction.generate_part_result import (
    GeneratePartResult,
)
from silkroute.parts.extraction.models import FootprintExtraction

# --- compliance verdict (issue SR-86) -----------------------------------------

# Validator issue kinds that count as a compliance failure. Errors (pad
# overlaps, missing copper, mask_covers_pad) always count; these warning
# kinds — the graphics-fidelity pair plus the mask/paste expansion pair
# (issue SR-86 stretch) — are exactly what the compliance verdict exists to
# surface.
_COMPLIANCE_VALIDATOR_KINDS = {
    "courtyard_missing", "silk_over_pad", "silk_over_hole",
    "mask_expansion_excessive", "paste_expansion_positive",
}


def build_footprint_compliance(
    mod_path: Path | str, *, include_drc: bool = True,
) -> dict:
    """Aggregate the graphics-aware structural validator and (optionally)
    kicad-cli DRC hard violations into one typed compliance verdict.

    Returns ``{"ok": bool, "checks": [...]}``. A check is
    ``{"check", "severity", "ok": False, "source", "detail", [pad_a, pad_b]}``.
    ``ok`` is True iff no failing check was found. Never raises — a parse or
    DRC failure degrades to a single ``compliance_error`` check rather than
    propagating.

    ``include_drc`` runs ``kicad-cli pcb drc`` (~1 s, KiCad's authoritative
    engine); disable for a fast, hermetic validator-only verdict.
    """
    from silkroute.parts.footprints import validate_footprint

    checks: list[dict] = []

    try:
        report = validate_footprint(
            mod_path, include_graphics_checks=True,
            include_mask_paste_checks=True,
        )
    except Exception as exc:  # noqa: BLE001 — compliance is best-effort
        return {
            "ok": False,
            "checks": [{
                "check": "compliance_error", "severity": "error", "ok": False,
                "source": "validator", "detail": f"validator raised: {exc}",
            }],
        }

    if report.parse_error:
        checks.append({
            "check": "unparseable", "severity": "error", "ok": False,
            "source": "validator", "detail": report.parse_error,
        })

    for issue in report.issues:
        if issue.severity == "error" or issue.kind in _COMPLIANCE_VALIDATOR_KINDS:
            entry = {
                "check": issue.kind, "severity": issue.severity, "ok": False,
                "source": "validator", "detail": issue.description,
            }
            if issue.pad_a is not None:
                entry["pad_a"] = issue.pad_a
            if issue.pad_b is not None:
                entry["pad_b"] = issue.pad_b
            checks.append(entry)

    if include_drc:
        try:
            from silkroute.parts.footprints import run_drc

            drc = run_drc(mod_path)
            # kicad-cli unavailable degrades silently (matches generate.py).
            if not (drc.error and "kicad-cli" in drc.error.lower()):
                for v in drc.hard_violations():
                    checks.append({
                        "check": v.kind, "severity": "error", "ok": False,
                        "source": "drc", "detail": v.description,
                    })
        except FileNotFoundError:
            pass  # kicad-cli not on PATH
        except Exception as exc:  # noqa: BLE001 — DRC is best-effort
            checks.append({
                "check": "drc_error", "severity": "warning", "ok": False,
                "source": "drc", "detail": f"{type(exc).__name__}: {exc}",
            })

    return {"ok": not checks, "checks": checks}


def _attach_compliance(
    result: GeneratePartResult, *, include_drc: bool = True,
) -> None:
    """Populate ``result.compliance`` for the emitted footprint. Best-effort;
    never flips ``ok`` or raises. Failing checks are also flattened into
    ``result.warnings`` so warning-only consumers still see them."""
    if result.kicad_mod_path is None or not Path(result.kicad_mod_path).is_file():
        return
    try:
        block = build_footprint_compliance(
            result.kicad_mod_path, include_drc=include_drc,
        )
    except Exception as exc:  # noqa: BLE001 — defensive; builder shouldn't raise
        result.compliance = {"status": "error", "detail": str(exc)}
        return
    result.compliance = block
    if not block["ok"]:
        for c in block["checks"]:
            result.warnings.append(
                f"compliance-{c['source'].upper()} ({c['check']}): {c['detail']}"
            )


# --- datasheet-fidelity diff (issue SR-86) ------------------------------------


def _resolve_reference_footprint(
    part_number: str,
    ref_dir: Path,
    *,
    manufacturer: Optional[str],
    fidelity_reference: dict,
) -> tuple[Optional[Path], Optional[str], list[str]]:
    """Find a trusted vendor ``.kicad_mod`` to diff a generated footprint
    against. Tries the free/local KiCad stock libraries first, then LCSC
    (network). Returns ``(path, source, tried)`` — ``path`` is None when no
    tier produced a footprint; ``tried`` collects per-tier miss reasons.
    """
    tried: list[str] = []

    if fidelity_reference.get("kicad_builtin"):
        try:
            from silkroute.parts.footprints import FootprintQuery
            from silkroute.parts.footprints.kicad_builtin import KicadBuiltinBackend

            backend = KicadBuiltinBackend()
            avail, why = backend.available()
            if avail:
                art = backend.fetch(
                    FootprintQuery(part_number=part_number, manufacturer=manufacturer),
                    ref_dir,
                )
                if art.ok and art.kicad_mod_path and Path(art.kicad_mod_path).is_file():
                    return Path(art.kicad_mod_path), "kicad_builtin", tried
                tried.append(f"kicad_builtin: {art.reason or 'no footprint'}")
            else:
                tried.append(f"kicad_builtin: {why}")
        except Exception as exc:  # noqa: BLE001 — reference lookup is best-effort
            tried.append(f"kicad_builtin: {exc}")

    if fidelity_reference.get("lcsc"):
        try:
            from silkroute.parts.footprints import FootprintQuery, LCSCBackend

            backend = LCSCBackend(use_cache=True)
            avail, why = backend.available()
            if avail:
                art = backend.fetch(
                    FootprintQuery(part_number=part_number, manufacturer=manufacturer),
                    ref_dir,
                )
                if art.ok and art.kicad_mod_path and Path(art.kicad_mod_path).is_file():
                    return Path(art.kicad_mod_path), "lcsc", tried
                tried.append(f"lcsc: {art.reason or 'no footprint'}")
            else:
                tried.append(f"lcsc: {why}")
        except Exception as exc:  # noqa: BLE001 — reference lookup is best-effort
            tried.append(f"lcsc: {exc}")

    return None, None, tried


def _attach_fidelity(
    result: GeneratePartResult,
    out_root: Path,
    *,
    manufacturer: Optional[str],
    fidelity_reference: dict,
) -> None:
    """Populate ``result.fidelity`` for an extraction-built footprint.

    Resolves a vendor reference (kicad_builtin / LCSC per
    ``fidelity_reference`` gates), runs
    :func:`kicad_mcp.footprints.diff.diff_footprint`, and attaches the
    structured verdict. ``{"status": "no_reference"}`` when nothing to diff
    against — the hook the confidence/abstain session (SR-86 session 4) builds
    on. A mismatch also lands a loud line in ``result.warnings`` so agents
    that only read warnings still see it. Never raises.
    """
    if result.kicad_mod_path is None or not Path(result.kicad_mod_path).is_file():
        return
    try:
        ref_path, source, tried = _resolve_reference_footprint(
            result.part_number,
            out_root / "_fidelity_reference",
            manufacturer=manufacturer,
            fidelity_reference=fidelity_reference,
        )
        if ref_path is None:
            result.fidelity = {
                "status": "no_reference",
                "detail": "; ".join(tried) or "no reference tiers enabled",
            }
            return

        from silkroute.parts.footprints.diff import diff_footprint

        diff = diff_footprint(result.kicad_mod_path, ref_path)
        block = diff.to_dict()
        block["status"] = "diffed"
        block["reference_source"] = source
        block["reference_path"] = str(ref_path)
        result.fidelity = block
        if diff.fidelity == "mismatch":
            result.warnings.append(
                f"fidelity-MISMATCH vs {source} reference {ref_path.name}: "
                + "; ".join(diff.summary_lines()[:3])
            )
    except Exception as exc:  # noqa: BLE001 — fidelity is best-effort
        result.fidelity = {"status": "error", "detail": str(exc)}


def _register_extraction_with_library(
    result: GeneratePartResult,
    extraction: FootprintExtraction,
    library_dir: Path,
    *,
    footprint_lib_namespace: str,
    manufacturer: Optional[str],
) -> None:
    """Fold an extraction-built part into the shared library + catalog.

    Mirrors :func:`_register_lcsc_with_library` for the extraction path
    where we have both files on disk AND the structured ``FootprintExtraction``.
    The per-part footprint is copied into the shared .pretty; the symbol
    is text-merged into the shared library; the catalog entry uses richer
    metadata (datasheet URL from the extraction, ref prefix from the symbol
    builder).
    """
    from silkroute.parts.library_server import CatalogEntry, register_part
    from silkroute.parts.symbols import merge_library_files

    library_dir.mkdir(parents=True, exist_ok=True)
    shared_sym = library_dir / f"{footprint_lib_namespace}.kicad_sym"
    shared_pretty = library_dir / f"{footprint_lib_namespace}.pretty"
    shared_pretty.mkdir(exist_ok=True)

    if result.kicad_sym_path is not None and result.kicad_sym_path.is_file():
        merge_library_files(shared_sym, result.kicad_sym_path, notes=result.warnings)
    if result.kicad_mod_path is not None and result.kicad_mod_path.is_file():
        copy_footprint_to_library(result, result.kicad_mod_path, shared_pretty)

    fp_stem = result.kicad_mod_path.stem if result.kicad_mod_path else result.part_number
    sym_stem = result.kicad_sym_path.stem if result.kicad_sym_path else result.part_number
    entry = CatalogEntry(
        id=fp_stem,
        name=fp_stem,
        symbol_lib=footprint_lib_namespace,
        # Symbol name inside the library file is the same as the footprint
        # name by convention (build_symbol_from_extraction uses
        # _footprint_name() for the symbol name too).
        symbol_name=fp_stem,
        footprint_lib=footprint_lib_namespace,
        footprint_name=fp_stem,
        mpn=result.part_number,
        manufacturer=manufacturer,
        description=f"Extracted {extraction.part_number} ({result.family_canonical})",
        ref_prefix=result.ref_prefix or "U",
        source=result.source,
    )
    register_part(library_dir, entry)
    result.warnings.append(
        f"registered with HTTP library at {library_dir} as id={entry.id!r}"
    )
