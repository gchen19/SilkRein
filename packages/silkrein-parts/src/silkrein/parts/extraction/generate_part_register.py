"""Registering a finished part with the shared library and its catalog.

One function for every source (#576): the id is the ordered number, because two
order codes of one die are two parts, and the entry says whether the part was
confirmed. A contradicted part never gets here.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkrein.parts.extraction.generate_part_format import (
    copy_footprint_to_library,
    footprint_place,
    is_users_library,
    merge_symbol_into_library,
)
from silkrein.parts.extraction.generate_part_result import GeneratePartResult


def register_result(
    res: GeneratePartResult,
    library_dir: Path,
    *,
    namespace: str,
    manufacturer: str | None = None,
    description: str | None = None,
    datasheet: str | None = None,
    meta: dict[str, Any] | None = None,
    library_roots: Iterable[Path] | None = None,
) -> None:
    """Copy ``res``'s files into ``<library_dir>/<namespace>`` and catalogue it.

    ``meta`` is the adopted artifact's metadata: files of the caller's own bundle
    are not written over. ``library_roots`` are the KiCad libraries whose files
    are not either (SR-3077). A footprint of that name that is not ours to replace is
    kept too; ours goes beside it, and the symbol and the entry name that one (#59).
    """
    from silkrein.parts.extraction.generate_part_build import _extract_first_symbol_name
    from silkrein.parts.library_server import CatalogEntry, register_part

    mod = _file(res.kicad_mod_path)
    sym = _file(res.kicad_sym_path)
    shared_sym = library_dir / f"{namespace}.kicad_sym"
    shared_pretty = library_dir / f"{namespace}.pretty"
    if library_roots is not None:
        if sym is None:  # it is only in a whole library (SR-3077)
            res.warnings.append(
                f"library: {res.part_number} was not registered: no file holds its "
                f"symbol alone")
            return
        if is_users_library(
                res, shared_sym, shared_pretty / mod.name if mod else None, library_roots):
            return
    shared_pretty.mkdir(parents=True, exist_ok=True)

    shared_mod = footprint_place(res, mod, shared_pretty, meta, manufacturer) if mod else None
    if sym is not None:
        renamed = shared_mod is not None and shared_mod.stem != mod.stem
        merge_symbol_into_library(
            res, sym, shared_sym, meta,
            footprint_id=f"{namespace}:{shared_mod.stem}" if renamed else None)
    if shared_mod is not None:
        copy_footprint_to_library(res, mod, shared_mod, meta, manufacturer)

    entry = CatalogEntry(
        id=res.part_number,
        name=res.part_number,
        symbol_lib=namespace,
        symbol_name=(_extract_first_symbol_name(sym) if sym else "") or res.part_number,
        footprint_lib=namespace,
        footprint_name=shared_mod.stem if shared_mod else res.part_number,
        mpn=res.part_number,
        manufacturer=manufacturer,
        description=description,
        datasheet=datasheet,
        ref_prefix=res.ref_prefix or "U",
        source=res.source,
        verification=res.verification,
    )
    register_part(library_dir, entry)
    res.warnings.append(
        f"registered with HTTP library at {library_dir} as id={entry.id!r}")


def _file(path: Path | None) -> Path | None:
    return Path(path) if path is not None and Path(path).is_file() else None


__all__ = ["register_result"]
