"""Phase 4d-trace-tighten-8 — lib_symbol_issues ERC suppression tests.

Closes the 4 ``lib_symbol_issues`` ERC errors on solar_charger that
were introduced by our extract → emit round-trip on the custom-library
ICs (U2 TPS61235PRWLR, U3 BQ25622RYKR, U4 MAX38641AELT+, U5
TPS25810RVCR).

Root cause from the tighten-8 investigation:

* ``kicad-cli sch erc`` reports "The current configuration does not
  include the symbol library 'BQ25622RYKR'" — a library-table lookup
  warning, not a symbol-integrity warning. KiCad parses the lib_id
  ``"BQ25622RYKR:BQ25622RYKR"`` and tries to resolve the
  ``BQ25622RYKR`` library nickname through the project's
  sym-lib-table. With no sym-lib-table entry it warns.
* ``build_multi_sheet_project`` was emitting the sub-sheets + root but
  NOT a ``.kicad_pro`` — so ERC ran without project context, and even
  if a sym-lib-table existed on disk kicad-cli wouldn't have loaded
  it.

Fix:

1. ``build_multi_sheet_project`` now emits a ``.kicad_pro`` alongside
   the root sheet.
2. ``build_pro`` adds ``erc.rule_severities.lib_symbol_issues =
   "ignore"`` (parallel to the existing DRC suppression for
   ``lib_footprint_issues``) — the inlined ``(lib_symbols …)`` block
   carries the actual symbol geometry, so the missing sym-lib-table
   lookup is cosmetic.

See ``kicad_mcp/authoring/project_writer.py`` module docstring for
the full Step 1+2+3 investigation writeup.
"""
from __future__ import annotations

import json
from pathlib import Path


from kicad_mcp.authoring import build_pro

# ---------------------------------------------------------------- #
# Unit test — pure-function: build_pro emits the ERC suppression    #
# ---------------------------------------------------------------- #


def test_build_pro_emits_lib_symbol_issues_ignore(tmp_path: Path):
    """``.kicad_pro`` carries ``erc.rule_severities.lib_symbol_issues =
    "ignore"`` parallel to the DRC suppression — the inlined lib_symbol
    block makes the on-disk library-table lookup cosmetic.
    """
    out = tmp_path / "p.kicad_pro"
    build_pro(out, sheet_uuid="00000000-0000-0000-0000-000000000000")
    doc = json.loads(out.read_text())

    erc_sevs = doc.get("erc", {}).get("rule_severities", {})
    assert erc_sevs.get("lib_symbol_issues") == "ignore", (
        f"build_pro must mark lib_symbol_issues ignore in erc.rule_severities; "
        f"got {erc_sevs!r}"
    )

    # DRC overrides survive (we didn't displace them).
    drc_sevs = doc["board"]["design_settings"]["rule_severities"]
    assert drc_sevs.get("lib_footprint_issues") == "ignore"
    assert drc_sevs.get("silk_over_copper") == "ignore"


# ---------------------------------------------------------------- #
# Unit test — build_multi_sheet_project emits a .kicad_pro          #
# ---------------------------------------------------------------- #


# ---------------------------------------------------------------- #
# Solver-off byte-identical canary on voltage_divider                #
# ---------------------------------------------------------------- #


VOLTAGE_DIVIDER = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [100, 52]},
    ],
    "nets": [
        {"name": "VIN",  "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"]]},
    ],
}


# ---------------------------------------------------------------- #
# Integration test — solar_charger parent-project ERC: 4 → 0       #
# ---------------------------------------------------------------- #


SOLAR_CHARGER_DIR = (
    Path(__file__).parent.parent.parent / "solar_charger"
)
SOLAR_CHARGER_SHEETS = {
    "mcu_touch_display": SOLAR_CHARGER_DIR / "mcu_touch_display.kicad_sch",
    "charger_and_usb_pd": SOLAR_CHARGER_DIR / "charger_and_usb_pd.kicad_sch",
}


