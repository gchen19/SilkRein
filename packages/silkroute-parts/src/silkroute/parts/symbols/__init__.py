"""Schematic-symbol authoring: parametric .kicad_sym generation.

Three surfaces, parallel to ``kicad_mcp.footprints``:
  - :mod:`.layout` — pin classification + side assignment + body sizing.
    Takes :class:`PinSpec` inputs (number / name / extractor-function string)
    and returns a :class:`SymbolLayout` with per-pin (x, y, angle) coords.
  - :mod:`.generators` — parametric S-expression emitter for KiCad v10's
    ``.kicad_sym`` format. Renders :class:`Symbol` (composed from a layout
    plus properties) into text + writes to disk.
  - Per-pin function-to-electrical-type mapping is the bridge between the
    Phase 10b extractor's loose taxonomy (``power_in`` / ``analog_io`` /
    ``unclassified``) and KiCad's strict pin types.

The orchestrator at :mod:`kicad_mcp.extraction.symbol_build` composes these
into ``build_symbol_from_extraction(extraction) → SymbolBuildResult`` —
the schematic-side analog of the footprint dispatcher.
"""
from silkroute.parts.symbols.banking import (
    BANK_RULES,
    BANKED_LAYOUT_MIN_PINS,
    BANKED_MULTI_UNIT_MIN_PINS,
    UNIT_MAX_PINS,
    BankedPin,
    BankingReport,
    BankRule,
    PlannedUnit,
    classify_bank,
    classify_banks,
    diff_pair_key,
    lay_out_banked,
    lay_out_banked_units,
    plan_banked_units,
)
from silkroute.parts.symbols.generators import (
    Symbol,
    SymbolProperty,
    default_properties,
    merge_into_library,
    merge_library_files,
    render_library,
    render_symbol,
    write_symbol_library,
)
from silkroute.parts.symbols.layout import (
    LaidOutPin,
    PinSpec,
    SymbolLayout,
    classify_pin,
    lay_out,
    lay_out_units,
    natural_pin_key,
)
from silkroute.parts.symbols.library_text import SymbolLibraryMergeError
from silkroute.parts.symbols.multi_unit import infer_unit_partition

__all__ = [
    "BANKED_LAYOUT_MIN_PINS",
    "BANKED_MULTI_UNIT_MIN_PINS",
    "BANK_RULES",
    "BankRule",
    "BankedPin",
    "BankingReport",
    "PlannedUnit",
    "UNIT_MAX_PINS",
    "classify_bank",
    "classify_banks",
    "diff_pair_key",
    "lay_out_banked",
    "lay_out_banked_units",
    "plan_banked_units",
    "LaidOutPin",
    "PinSpec",
    "Symbol",
    "SymbolLayout",
    "SymbolLibraryMergeError",
    "SymbolProperty",
    "classify_pin",
    "default_properties",
    "infer_unit_partition",
    "lay_out",
    "lay_out_units",
    "merge_into_library",
    "merge_library_files",
    "natural_pin_key",
    "render_library",
    "render_symbol",
    "write_symbol_library",
]
