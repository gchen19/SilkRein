"""Schematic-wide constants.

Format version, namespace tags, and grid sizes shared across the
schematic emission stack. Pure data — no helpers.
"""
from __future__ import annotations

KICAD_SCH_FORMAT_VERSION = 20250114
SHEET_UUID_NAMESPACE_TAG = "sch:sheet"

# Grid constants (mm).
WIRE_GRID = 1.27                   # KiCad schematic wire grid (50 mil)
PLACEMENT_GRID = 2.54              # KiCad symbol placement grid (100 mil)
MIN_SYMBOL_SPACING = 15.24         # 12 × wire grid — minimum between adjacent symbols
PIN_STUB_LENGTH = WIRE_GRID * 4    # 5.08 mm — label-stub length for non-power nets
