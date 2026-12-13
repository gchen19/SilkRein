"""Footprint source tiers (LCSC, DigiKey, UltraLibrarian, KiCad built-in) and their library
registration.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Optional

from silkroute.core.unrun_check import mark
from silkroute.parts.extraction.generate_part_build import (
    _extract_first_symbol_name,
)
from silkroute.parts.extraction.generate_part_format import (
    copy_footprint_to_library,
    is_users_library,
    merge_symbol_into_library,
)
from silkroute.parts.extraction.generate_part_result import (
    GeneratePartResult,
)
from silkroute.parts.extraction.generate_part_threed import (
    _attach_3d_to_result,
)

# --- internals -------------------------------------------------------------


def _validate_fetched_footprint(
    res: GeneratePartResult, art: "FootprintArtifact",  # noqa: F821
) -> None:
    """Run :func:`validate_footprint` on a fetched .kicad_mod and surface any
    issues in ``res.warnings``.

    Used for tier-4 (LCSC) and tier-5 (DigiKey) fetches where we're trusting
    third-party CAD. Errors propagate as warnings (we don't reject the part —
    a broken footprint with the right pin names is still better than no part
    at all — but loudly flag the issue so the agent / user knows to inspect).

    No-op when ``art.kicad_mod_path`` is unset (e.g. symbol-only artifacts).
    """
    if art.kicad_mod_path is None:
        return
    mod_path = Path(art.kicad_mod_path)
    if not mod_path.is_file():
        res.warnings.append(
            f"validator: .kicad_mod path {mod_path} doesn't exist on disk; "
            f"skipping structural validation"
        )
        return

    from silkroute.parts.footprints import validate_footprint
    try:
        report = validate_footprint(mod_path)
    except Exception as exc:  # noqa: BLE001 — best-effort
        res.warnings.append(f"validator failed unexpectedly: {exc}")
        # SR-3371: validate_footprint never raises on a malformed file (that is
        # its ``parse_error``), so anything that gets here is a defect in it.
        res.warnings += mark({}, exc, what="fetched-footprint validator")
        return

    if report.parse_error:
        res.warnings.append(
            f"validator: .kicad_mod failed to parse — {report.parse_error}"
        )
        return

    # Surface every issue as a separate warning line so the agent can see
    # what's wrong without having to print the whole report. Errors get a
    # louder prefix.
    for issue in report.issues:
        prefix = (
            "validator-ERROR" if issue.severity == "error"
            else f"validator-{issue.severity}"
        )
        res.warnings.append(f"{prefix} ({issue.kind}): {issue.description}")


def _try_lcsc(
    part_number: str,
    manufacturer: Optional[str],
    out_root: Path,
    t0: float,
    *,
    library_dir: Optional[Path] = None,
    footprint_lib_namespace: str = "kicad_mcp_generated",
    attach_3d: bool = True,
) -> GeneratePartResult:
    """Tier-4 LCSC / EasyEDA fallback. Returns a populated
    :class:`GeneratePartResult` regardless of success/failure.

    The LCSC backend is lazy-imported so the dependency isn't required for
    tiers 1-3 to work; callers without ``easyeda2kicad`` installed see a
    clean refusal here rather than a startup-time ImportError.
    """
    res = GeneratePartResult(ok=False, part_number=part_number, source="lcsc")
    try:
        from silkroute.parts.footprints import FootprintQuery, LCSCBackend
    except ImportError as exc:
        res.error = f"LCSC backend unavailable: {exc}"
        res.wall_seconds = time.monotonic() - t0
        return res

    backend = LCSCBackend(use_cache=True)
    available, why = backend.available()
    if not available:
        res.error = f"LCSC backend not usable: {why}"
        res.wall_seconds = time.monotonic() - t0
        return res

    query = FootprintQuery(part_number=part_number, manufacturer=manufacturer)
    art = backend.fetch(query, out_root)

    if not art.ok:
        res.error = f"LCSC fetch failed: {art.reason}"
        res.wall_seconds = time.monotonic() - t0
        return res

    res.ok = True
    res.kicad_mod_path = art.kicad_mod_path
    res.kicad_sym_path = art.symbol_path
    # Vendor CAD *is* the fidelity reference — nothing generated to diff.
    res.fidelity = {"status": "reference_is_source", "reference_source": res.source}
    # The LCSC backend doesn't return the extractor's structured family
    # info; populate what we can from the raw metadata so the agent has
    # *something* to display.  No token usage / cost (free API).
    meta = art.raw_metadata or {}
    res.family_canonical = meta.get("matched_package") or None
    res.warnings.append(
        f"LCSC ID={meta.get('lcsc_id')!r} matched={meta.get('matched_name')!r}"
        if meta.get("matched_name")
        else f"LCSC ID={meta.get('lcsc_id')!r} (direct lookup)"
    )
    from silkroute.parts.footprints.adopted import settle_adopted
    res.warnings.extend(settle_adopted(art, attach_3d=attach_3d))

    # Run structural validation on the LCSC-converted .kicad_mod. easyeda2kicad
    # ships clean files most of the time but pad-overlaps + missing-copper-
    # layer issues do slip through on edge-case packages — surface those as
    # warnings before the agent commits to the part.
    _validate_fetched_footprint(res, art)

    if library_dir is not None:
        try:
            _register_lcsc_with_library(
                res, art, library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                manufacturer=manufacturer,
            )
        except Exception as exc:  # noqa: BLE001 — library registration is best-effort
            res.warnings.append(f"library registration failed: {exc}")

    if attach_3d:
        try:
            _attach_3d_to_result(
                res,
                out_root=out_root,
                library_dir=library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                extraction=None,
                artifact_step_path=getattr(art, "step_path", None),
            )
        except Exception as exc:  # noqa: BLE001
            res.warnings.append(f"3d: orchestrator failed: {exc}")

    res.wall_seconds = time.monotonic() - t0
    return res


def _try_digikey(
    part_number: str,
    manufacturer: Optional[str],
    out_root: Path,
    t0: float,
    *,
    library_dir: Optional[Path] = None,
    footprint_lib_namespace: str = "kicad_mcp_generated",
    attach_3d: bool = True,
) -> GeneratePartResult:
    """Tier-5 DigiKey + Ultra Librarian fallback. Returns a populated
    :class:`GeneratePartResult` regardless of success/failure.

    The DigiKey backend is lazy-imported so even if the digikey module ever
    grows non-stdlib deps, tiers 1-4 still work without them. Today the
    backend is pure stdlib so this is just defensive.
    """
    res = GeneratePartResult(ok=False, part_number=part_number, source="digikey")
    try:
        from silkroute.parts.footprints import DigiKeyBackend, FootprintQuery
    except ImportError as exc:
        res.error = f"DigiKey backend unavailable: {exc}"
        res.wall_seconds = time.monotonic() - t0
        return res

    backend = DigiKeyBackend()
    available, why = backend.available()
    if not available:
        res.error = f"DigiKey backend not usable: {why}"
        res.wall_seconds = time.monotonic() - t0
        return res

    query = FootprintQuery(part_number=part_number, manufacturer=manufacturer)
    art = backend.fetch(query, out_root)

    if not art.ok:
        res.error = f"DigiKey fetch failed: {art.reason}"
        res.wall_seconds = time.monotonic() - t0
        return res

    res.ok = True
    res.kicad_mod_path = art.kicad_mod_path
    res.kicad_sym_path = art.symbol_path
    # Vendor CAD *is* the fidelity reference — nothing generated to diff.
    res.fidelity = {"status": "reference_is_source", "reference_source": res.source}
    meta = art.raw_metadata or {}
    res.warnings.append(
        f"DigiKey PN={meta.get('digikey_pn')!r} "
        f"matched={meta.get('matched_mpn')!r} via {meta.get('source')!r}"
    )

    from silkroute.parts.footprints.adopted import settle_adopted
    res.warnings.extend(settle_adopted(art, attach_3d=attach_3d))

    # Run structural validation on the UL-shipped .kicad_mod. Ultra Librarian
    # bundles vary in quality across vendors — the validator catches the
    # common issues (pad overlap, stacked-at-origin, missing copper layer)
    # before the part lands in the agent's library.
    _validate_fetched_footprint(res, art)

    if library_dir is not None:
        try:
            _register_digikey_with_library(
                res, art, library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                manufacturer=manufacturer,
            )
        except Exception as exc:  # noqa: BLE001 — registration is best-effort
            res.warnings.append(f"library registration failed: {exc}")

    if attach_3d:
        try:
            _attach_3d_to_result(
                res,
                out_root=out_root,
                library_dir=library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                extraction=None,
                artifact_step_path=getattr(art, "step_path", None),
            )
        except Exception as exc:  # noqa: BLE001
            res.warnings.append(f"3d: orchestrator failed: {exc}")

    res.wall_seconds = time.monotonic() - t0
    return res


def _register_digikey_with_library(
    res: GeneratePartResult,
    art: "FootprintArtifact",  # noqa: F821 — forward ref to avoid top-level import
    library_dir: Path,
    *,
    footprint_lib_namespace: str,
    manufacturer: Optional[str],
) -> None:
    """Fold a DigiKey-fetched part into the shared library + catalog.

    Mirrors :func:`_register_lcsc_with_library` exactly — the DigiKey
    backend writes the same shape of artifact (a one-symbol .kicad_sym +
    a single .kicad_mod), and the catalog entry uses the DigiKey PN as
    its primary id.
    """
    from silkroute.parts.library_server import CatalogEntry, register_part
    from silkroute.parts.symbols import merge_library_files

    library_dir.mkdir(parents=True, exist_ok=True)
    shared_sym = library_dir / f"{footprint_lib_namespace}.kicad_sym"
    shared_pretty = library_dir / f"{footprint_lib_namespace}.pretty"
    shared_pretty.mkdir(exist_ok=True)

    sym_name = ""
    if art.symbol_path is not None and Path(art.symbol_path).is_file():
        merge_library_files(shared_sym, art.symbol_path, notes=res.warnings)
        sym_name = _extract_first_symbol_name(art.symbol_path)
    if art.kicad_mod_path is not None and Path(art.kicad_mod_path).is_file():
        copy_footprint_to_library(res, art.kicad_mod_path, shared_pretty)

    meta = art.raw_metadata or {}
    entry_id = meta.get("digikey_pn") or (
        Path(art.kicad_mod_path).stem if art.kicad_mod_path else res.part_number
    )
    entry = CatalogEntry(
        id=str(entry_id),
        name=meta.get("matched_mpn") or str(entry_id),
        symbol_lib=footprint_lib_namespace,
        symbol_name=sym_name or str(entry_id),
        footprint_lib=footprint_lib_namespace,
        footprint_name=(
            Path(art.kicad_mod_path).stem if art.kicad_mod_path else str(entry_id)
        ),
        mpn=res.part_number,
        manufacturer=manufacturer or meta.get("matched_manufacturer"),
        description=meta.get("matched_description") or meta.get("cad_title"),
        ref_prefix=res.ref_prefix or "U",
        source=res.source,
    )
    register_part(library_dir, entry)
    res.warnings.append(
        f"registered with HTTP library at {library_dir} as id={entry.id!r}"
    )


def _register_lcsc_with_library(
    res: GeneratePartResult,
    art: "FootprintArtifact",  # noqa: F821 — forward ref to avoid top-level import
    library_dir: Path,
    *,
    footprint_lib_namespace: str,
    manufacturer: Optional[str],
) -> None:
    """Fold an LCSC-fetched part into the shared library + catalog.

    The LCSC backend has already written ``art.symbol_path`` (a single-
    symbol .kicad_sym) and ``art.kicad_mod_path`` (a footprint in its own
    .pretty/). We merge the symbol file into the shared library and copy
    the footprint into the shared .pretty so the HTTP server only needs
    one sym-lib-table + one fp-lib-table row per namespace.
    """
    from silkroute.parts.library_server import CatalogEntry, register_part
    from silkroute.parts.symbols import merge_library_files

    library_dir.mkdir(parents=True, exist_ok=True)
    shared_sym = library_dir / f"{footprint_lib_namespace}.kicad_sym"
    shared_pretty = library_dir / f"{footprint_lib_namespace}.pretty"
    shared_pretty.mkdir(exist_ok=True)

    sym_name = ""
    if art.symbol_path is not None and Path(art.symbol_path).is_file():
        merge_library_files(shared_sym, art.symbol_path, notes=res.warnings)
        sym_name = _extract_first_symbol_name(art.symbol_path)
    if art.kicad_mod_path is not None and Path(art.kicad_mod_path).is_file():
        copy_footprint_to_library(res, art.kicad_mod_path, shared_pretty)

    meta = art.raw_metadata or {}
    entry_id = meta.get("lcsc_id") or Path(art.kicad_mod_path).stem
    entry = CatalogEntry(
        id=entry_id, name=meta.get("matched_name") or entry_id,
        symbol_lib=footprint_lib_namespace,
        symbol_name=sym_name or entry_id,
        footprint_lib=footprint_lib_namespace,
        footprint_name=Path(art.kicad_mod_path).stem if art.kicad_mod_path else entry_id,
        mpn=res.part_number,
        manufacturer=manufacturer,
        description=meta.get("matched_name") or meta.get("title"),
        ref_prefix=res.ref_prefix or "U",
        source=res.source,
    )
    register_part(library_dir, entry)
    res.warnings.append(
        f"registered with HTTP library at {library_dir} as id={entry.id!r}"
    )


def _ul_norm_token(s: str) -> str:
    """Lower-case alnum-only normalization for MPN<->bundle-name matching."""
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def _find_ul_bundle_in_dir(ul_dir: Path, part_number: str) -> Optional[Path]:
    """Find a UL bundle (sub-dir or ``.zip``) in ``ul_dir`` matching ``part_number``.

    Matches on a normalized (lower-case, alnum-only) basis: a top-level entry
    whose name *contains* the normalized MPN. Handles the common export
    namings — ``ul_BQ25622RYKR/``, ``BQ25622RYKR.zip``,
    ``BQ25622RYKR-ultralibrarian/``. When several match, the one whose name is
    closest in length to the MPN wins (prefers the tightest match over a
    longer superstring). Returns ``None`` when nothing matches.
    """
    if not ul_dir.is_dir():
        return None
    target = _ul_norm_token(part_number)
    if not target:
        return None
    candidates: list[tuple[int, Path]] = []
    for entry in sorted(ul_dir.iterdir()):
        is_zip = entry.is_file() and entry.suffix.lower() == ".zip"
        if not (entry.is_dir() or is_zip):
            continue
        name = _ul_norm_token(entry.stem if is_zip else entry.name)
        if target and target in name:
            candidates.append((abs(len(name) - len(target)), entry))
    if not candidates:
        return None
    candidates.sort(key=lambda t: (t[0], str(t[1])))
    return candidates[0][1]


def _try_ultralibrarian(
    part_number: str,
    bundle: Path,
    out_root: Path,
    t0: float,
    *,
    manufacturer: Optional[str] = None,
    library_dir: Optional[Path] = None,
    footprint_lib_namespace: str = "kicad_mcp_generated",
    attach_3d: bool = True,
) -> GeneratePartResult:
    """Tier-3.5 Ultra Librarian local-bundle adoption. Returns a populated
    :class:`GeneratePartResult` regardless of success/failure.

    No network, no key — walks a user-supplied UL export (dir or ``.zip``)
    for its ``.kicad_mod`` / ``.kicad_sym`` / ``.step`` and materializes them
    into ``out_root`` via :class:`UltraLibrarianBackend`'s offline path.
    """
    res = GeneratePartResult(
        ok=False, part_number=part_number, source="ultralibrarian",
    )
    try:
        from silkroute.parts.footprints import FootprintQuery
        from silkroute.parts.footprints.ultralibrarian import UltraLibrarianBackend
    except ImportError as exc:
        res.error = f"Ultra Librarian backend unavailable: {exc}"
        res.wall_seconds = time.monotonic() - t0
        return res

    backend = UltraLibrarianBackend()
    query = FootprintQuery(
        part_number=part_number, manufacturer=manufacturer,
        extra={"ul_bundle": str(bundle)},
    )
    art = backend.fetch(query, out_root)

    if not art.ok:
        res.error = f"Ultra Librarian bundle adoption failed: {art.reason}"
        res.wall_seconds = time.monotonic() - t0
        return res

    res.ok = True
    res.kicad_mod_path = art.kicad_mod_path
    res.kicad_sym_path = art.symbol_path
    # Vendor CAD *is* the fidelity reference — nothing generated to diff.
    res.fidelity = {"status": "reference_is_source", "reference_source": res.source}
    meta = art.raw_metadata or {}
    res.warnings.append(
        f"Ultra Librarian bundle adopted from {meta.get('ul_bundle')!r} "
        f"(footprint member {meta.get('member_kicad_mod')!r})"
    )
    if art.symbol_path is None:
        res.warnings.append(
            "UL bundle had no .kicad_sym — footprint-only part (export the "
            "symbol from Ultra Librarian too if you need the schematic symbol)"
        )

    from silkroute.parts.footprints.adopted import settle_adopted
    res.warnings.extend(settle_adopted(art, attach_3d=attach_3d))

    # Same trust posture as LCSC/DigiKey: third-party CAD, validate structurally.
    _validate_fetched_footprint(res, art)

    if library_dir is not None:
        try:
            _register_ultralibrarian_with_library(
                res, art, library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                manufacturer=manufacturer,
            )
        except Exception as exc:  # noqa: BLE001 — registration is best-effort
            res.warnings.append(f"library registration failed: {exc}")

    if attach_3d:
        try:
            _attach_3d_to_result(
                res,
                out_root=out_root,
                library_dir=library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                extraction=None,
                artifact_step_path=getattr(art, "step_path", None),
                bundle_meta=meta,
            )
        except Exception as exc:  # noqa: BLE001
            res.warnings.append(f"3d: orchestrator failed: {exc}")

    res.wall_seconds = time.monotonic() - t0
    return res


def _register_ultralibrarian_with_library(
    res: GeneratePartResult,
    art: "FootprintArtifact",  # noqa: F821 — forward ref to avoid top-level import
    library_dir: Path,
    *,
    footprint_lib_namespace: str,
    manufacturer: Optional[str],
) -> None:
    """Fold an adopted UL bundle into the shared library + catalog.

    Mirrors :func:`_register_lcsc_with_library`. A local UL bundle carries no
    distributor part number, so the catalog id is the requested MPN.
    """
    from silkroute.parts.library_server import CatalogEntry, register_part

    library_dir.mkdir(parents=True, exist_ok=True)
    shared_sym = library_dir / f"{footprint_lib_namespace}.kicad_sym"
    shared_pretty = library_dir / f"{footprint_lib_namespace}.pretty"
    shared_pretty.mkdir(exist_ok=True)

    sym_name = ""
    if art.symbol_path is not None and Path(art.symbol_path).is_file():
        merge_symbol_into_library(res, art.symbol_path, shared_sym, art.raw_metadata)
        sym_name = _extract_first_symbol_name(art.symbol_path)
    if art.kicad_mod_path is not None and Path(art.kicad_mod_path).is_file():
        copy_footprint_to_library(
            res, art.kicad_mod_path, shared_pretty, art.raw_metadata)

    entry_id = res.part_number
    fp_name = Path(art.kicad_mod_path).stem if art.kicad_mod_path else entry_id
    entry = CatalogEntry(
        id=str(entry_id), name=str(entry_id),
        symbol_lib=footprint_lib_namespace,
        symbol_name=sym_name or str(entry_id),
        footprint_lib=footprint_lib_namespace,
        footprint_name=fp_name,
        mpn=res.part_number,
        manufacturer=manufacturer,
        description="Ultra Librarian bundle (local adoption)",
        ref_prefix=res.ref_prefix or "U",
        source=res.source,
    )
    register_part(library_dir, entry)
    res.warnings.append(
        f"registered with HTTP library at {library_dir} as id={entry.id!r}"
    )


def _try_kicad_builtin(
    part_number: str,
    out_root: Path,
    t0: float,
    *,
    library_dir: Optional[Path] = None,
    footprint_lib_namespace: str = "kicad_mcp_generated",
    manufacturer: Optional[str] = None,
) -> GeneratePartResult:
    """Tier-1.5 KiCad stock-library retrieval. Free, local, no API cost.

    Returns ``ok=True`` **only** for a COMPLETE part (symbol + a resolvable
    default footprint). A generic symbol-only hit returns ``ok=False`` with a
    reason so the cascade continues to a tier that can supply a footprint.
    """
    res = GeneratePartResult(
        ok=False, part_number=part_number, source="kicad_builtin",
    )
    try:
        from silkroute.parts.footprints import FootprintQuery
        from silkroute.parts.footprints.kicad_builtin import KicadBuiltinBackend
    except ImportError as exc:
        res.error = f"KiCad built-in backend unavailable: {exc}"
        res.wall_seconds = time.monotonic() - t0
        return res

    backend = KicadBuiltinBackend()
    avail, why = backend.available()
    if not avail:
        res.error = f"KiCad built-in libraries not usable: {why}"
        res.wall_seconds = time.monotonic() - t0
        return res

    art = backend.fetch(
        FootprintQuery(part_number=part_number, manufacturer=manufacturer),
        out_root,
    )
    if not art.ok:
        res.error = f"KiCad built-in: {art.reason}"
        res.wall_seconds = time.monotonic() - t0
        return res

    # Tier semantics: only a complete part terminates the cascade.
    if art.kicad_mod_path is None:
        res.error = (
            f"KiCad stock has symbol {art.raw_metadata.get('lib_id')!r} but no "
            f"paired footprint ({art.reason}); falling through for a footprint"
        )
        res.wall_seconds = time.monotonic() - t0
        return res  # ok stays False → cascade continues

    res.ok = True
    res.kicad_mod_path = art.kicad_mod_path
    res.kicad_sym_path = art.symbol_path
    # Vendor CAD *is* the fidelity reference — nothing generated to diff.
    res.fidelity = {"status": "reference_is_source", "reference_source": res.source}
    meta = art.raw_metadata or {}
    res.warnings.append(
        f"KiCad stock library hit: {meta.get('lib_id')!r} "
        f"(footprint {meta.get('footprint_id')!r}) — free, no API cost"
    )

    # A user's own library root may still hold legacy footprints.
    from silkroute.parts.footprints.adopted import settle_adopted
    res.warnings.extend(settle_adopted(art))
    _validate_fetched_footprint(res, art)

    if library_dir is not None:
        try:
            _register_kicad_builtin_with_library(
                res, art, library_dir,
                footprint_lib_namespace=footprint_lib_namespace,
                manufacturer=manufacturer,
            )
        except Exception as exc:  # noqa: BLE001 — registration is best-effort
            res.warnings.append(f"library registration failed: {exc}")

    # No 3D-attach orchestrator: KiCad's stock footprints already carry their
    # own (model ...) reference to the bundled 3D shape.
    res.wall_seconds = time.monotonic() - t0
    return res


def _register_kicad_builtin_with_library(
    res: GeneratePartResult,
    art: "FootprintArtifact",  # noqa: F821 — forward ref to avoid top-level import
    library_dir: Path,
    *,
    footprint_lib_namespace: str,
    manufacturer: Optional[str],
) -> None:
    """Fold a KiCad stock part into the shared library + catalog.

    Mirrors :func:`_register_lcsc_with_library`; the catalog id is the
    KiCad ``lib_id`` (e.g. ``Regulator_Linear:AMS1117``).
    """
    from silkroute.parts.footprints.kicad_builtin import KicadBuiltinBackend
    from silkroute.parts.library_server import CatalogEntry, register_part
    from silkroute.parts.symbols import merge_library_files

    shared_sym = library_dir / f"{footprint_lib_namespace}.kicad_sym"
    shared_pretty = library_dir / f"{footprint_lib_namespace}.pretty"
    if art.symbol_path is None:  # it is only in a whole library (SR-3077)
        res.warnings.append(
            f"library: {res.part_number} was not registered: no file holds its "
            f"symbol alone")
        return
    shared_mod = (shared_pretty / Path(art.kicad_mod_path).name
                  if art.kicad_mod_path else None)
    if is_users_library(
            res, shared_sym, shared_mod, KicadBuiltinBackend().library_roots()):
        return
    shared_pretty.mkdir(parents=True, exist_ok=True)

    sym_name = ""
    if art.symbol_path is not None and Path(art.symbol_path).is_file():
        merge_library_files(shared_sym, art.symbol_path, notes=res.warnings)
        sym_name = _extract_first_symbol_name(art.symbol_path)
    if art.kicad_mod_path is not None and Path(art.kicad_mod_path).is_file():
        copy_footprint_to_library(res, art.kicad_mod_path, shared_pretty)

    meta = art.raw_metadata or {}
    entry_id = meta.get("lib_id") or res.part_number
    entry = CatalogEntry(
        id=str(entry_id),
        name=str(meta.get("symbol_name") or res.part_number),
        symbol_lib=footprint_lib_namespace,
        symbol_name=sym_name or str(res.part_number),
        footprint_lib=footprint_lib_namespace,
        footprint_name=(
            Path(art.kicad_mod_path).stem if art.kicad_mod_path else str(res.part_number)
        ),
        mpn=res.part_number,
        manufacturer=manufacturer,
        description="KiCad stock library part",
        ref_prefix=res.ref_prefix or "U",
        source=res.source,
    )
    register_part(library_dir, entry)
    res.warnings.append(
        f"registered with HTTP library at {library_dir} as id={entry.id!r}"
    )
