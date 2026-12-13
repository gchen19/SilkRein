"""lt3045 build helper — mirrors the genuine-test shape (_register/_spec) for a
corpus part that has no genuine test. Precision low-noise LDO (guard-ring
isolation archetype: NO hot_loop, keepout VIN->{SET,OUTS,PGFB}). Real
LT3045_DFN10 land pattern from the corpus dir; stock Conn_01x11 symbol (set per
part in spec.json), so no custom symbol load is needed.

⚠ ``_register()`` has no teardown — it seeds the process-global
``FOOTPRINT_CATALOG`` (and ``DEFAULT_SYMBOL_FOR_FOOTPRINT``) permanently (SR-960).
Every module that calls it must wrap its own test module in a module-scoped
autouse fixture using ``seeded_footprints(_FP)`` from ``tests.conftest`` (see
test_sch_gd_label_grouping.py / test_datasheet_recipe_extraction.py /
test_datasheet_intent.py for the pattern) so the seed doesn't leak into
whichever test module runs next.
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.footprints.parse import parse_kicad_mod

_DIR = Path(__file__).resolve().parent / "datasets/hand_authored_references/lt3045"
_FP = "LT3045_DFN10"
_FP_FILE = _DIR / "footprints" / "LT3045_DFN10.kicad_mod"
_SPEC = _DIR / "spec.json"

LIB_SYMBOLS = None  # stock Conn_01x11 symbol, set per-part in spec.json
GOLD_PCB = _DIR / "good_placement.kicad_pcb"  # NOTE: auto-placed placeholder, NOT trustworthy gold


def _register() -> None:
    """Register the real DFN-10 land pattern in the emitter catalog (idempotent)."""
    if _FP in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FP_FILE))
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG[_FP] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(_FP, "Connector_Generic:Conn_01x11")


def _spec() -> dict:
    return json.loads(_SPEC.read_text())
