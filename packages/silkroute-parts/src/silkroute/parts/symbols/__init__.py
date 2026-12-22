"""Schematic-symbol authoring: parametric .kicad_sym generation.

Three surfaces, parallel to ``kicad_mcp.footprints``:
  - :mod:`.layout` — pin classification + side assignment + body sizing.
    Takes :class:`PinSpec` inputs (number / name / extractor-function string)
    and returns a :class:`SymbolLayout` with per-pin (x, y, angle) coords.
  - :mod:`.generators` — parametric S-expression emitter for KiCad v10's
    ``.kicad_sym`` format. Renders :class:`Symbol` (composed from a layout
    plus properties) into text + writes to disk.
  - :mod:`.pin_functions` — the function vocabulary, and the one rule set that
    turns a pin's function and name into a KiCad pin type.
  - :mod:`.banking`, :mod:`.role_layout`, :mod:`.device_layout` — the layouts
    for big parts, power converters, and op-amps.
  - :mod:`.symbol_pins`, :mod:`.adopted_types` — read a symbol file's pins back,
    and type the untyped pins of a downloaded one.

The orchestrator at :mod:`kicad_mcp.extraction.symbol_build` composes these
into ``build_symbol_from_extraction(extraction) → SymbolBuildResult`` —
the schematic-side analog of the footprint dispatcher.
"""
from silkroute.parts.symbols.adopted_types import settle_adopted_symbol_types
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
from silkroute.parts.symbols.multi_unit import infer_unit_partition, plan_units
from silkroute.parts.symbols.pin_functions import electrical_type, normalize_function
from silkroute.parts.symbols.role_layout import is_converter, lay_out_by_role
from silkroute.parts.symbols.symbol_pins import read_symbol_pins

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
    "electrical_type",
    "infer_unit_partition",
    "is_converter",
    "lay_out",
    "lay_out_by_role",
    "lay_out_units",
    "merge_into_library",
    "merge_library_files",
    "natural_pin_key",
    "normalize_function",
    "plan_units",
    "read_symbol_pins",
    "render_library",
    "render_symbol",
    "settle_adopted_symbol_types",
    "write_symbol_library",
]
