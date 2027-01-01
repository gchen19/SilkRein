"""Is a part one to buy? The ``(in_bom …)`` flag of a symbol instance (#1177).

KiCad's libraries mark a part that is only copper or a hole (a solder jumper, a net
tie, a fiducial, a mounting hole) on both sides: ``(in_bom no)`` on the symbol and
``exclude_from_bom`` in the footprint's ``(attr …)``. The board keeps the footprint's
mark, so the symbol instance has to keep the symbol's: with ``(in_bom yes)`` KiCad's
parity check reports ``footprint_symbol_mismatch`` and the part gets a row in the BOM.

A part that BOTH libraries mark is written ``(in_bom no)``, also when the spec gives it an
``mpn``. So is a test point whose footprint alone is marked: ``Connector:TestPoint`` is one
symbol for a loop to solder in and for a bare pad, and only the footprint says which it is.
Any other part that one side marks stays in the BOM: a jumper symbol on a pin header is a
header to buy, and KiCad marks the footprints of some parts that are bought (audio jacks, a
coin-cell holder) by themselves.
"""
from __future__ import annotations

from contextlib import suppress
from functools import lru_cache

from silkrein.core import sexpr
from silkrein.core.authoring.pcb.spec_model import PartSpec
from silkrein.parts.authoring.library_footprint import (
    is_library_footprint_id,
    register_library_footprint,
)
from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog


@lru_cache(maxsize=1024)
def _symbol_kept_off(block: str) -> bool:
    return str(sexpr.value_of(sexpr.loads(block), "in_bom")) == "no"


@lru_cache(maxsize=1024)
def _footprint_kept_off(source: str) -> bool:
    attr = sexpr.first(sexpr.loads(source), "attr")
    return attr is not None and "exclude_from_bom" in map(str, attr[1:])


def _is_test_point(part: PartSpec, lib_id: str) -> bool:
    """By the name of the symbol or of the footprint, or by the part's ``role``."""
    names = (n.rpartition(":")[2].lower() for n in (lib_id, part.footprint))
    return part.role == "test_pad" or any(
        n.startswith("testpoint") for n in names)


def in_bom(part: PartSpec, lib_id: str, catalog: SymbolCatalog) -> bool:
    """False when the part's library footprint is marked "Exclude from bill of materials" and
    so is the library symbol ``lib_id``, or the part is a test point. A footprint that is no
    library file (a catalog family, or one that is not installed) has no such mark."""
    source = (FOOTPRINT_CATALOG.get(part.footprint) or {}).get("library_source_text")
    return not (source and _footprint_kept_off(source)
                and (_is_test_point(part, lib_id) or _symbol_kept_off(catalog.block(lib_id))))


def marked_footprints(spec: dict) -> list[str]:
    """The library footprints of ``spec`` whose file carries the mark now: the one thing
    :func:`in_bom` reads that is neither in the spec nor in a symbol library."""
    named = {p.get("footprint") for p in spec.get("parts") or () if isinstance(p, dict)}
    out = []
    for fp_id in sorted(n for n in named if n and is_library_footprint_id(n)):
        with suppress(ValueError, OSError):     # not installed: no mark to read
            source = FOOTPRINT_CATALOG[register_library_footprint(fp_id)].get("library_source_text")
            if source and _footprint_kept_off(source):
                out.append(fp_id)
    return out
