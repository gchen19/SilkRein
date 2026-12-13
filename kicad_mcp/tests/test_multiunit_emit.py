"""Multi-unit + derived (``extends``) symbol emission.

Covers the op-amp multi-gate fix: a dual op-amp (LM358) splits its pins across KiCad
units and is a *derived* symbol (``(extends "LM2904")``). The catalog must resolve the
inheritance (flatten the parent's per-unit pins under the child name) and the emitter
must render a chosen ``(unit N)`` with only that unit's pins — so a multi-gate part can
place its shared V± supply unit as its own instance instead of dropping those pins.

Library-dependent: skips cleanly when the KiCad stock symbols aren't installed
(matching the corpus's other live-library tests)."""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb_writer import PartSpec
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch.emit import emit_part_symbol
from kicad_mcp.authoring.symbol_lib import SymbolNotFound

LM358 = "Amplifier_Operational:LM358"   # derived (extends LM2904) + multi-unit
SHEET = "00000000-0000-0000-0000-000000000000"


@pytest.fixture
def catalog():
    cat = SymbolCatalog()
    try:
        cat.ensure(LM358)
    except SymbolNotFound:
        pytest.skip("KiCad Amplifier_Operational library not installed")
    return cat


def test_extends_resolves_to_parent_pins(catalog):
    """A derived symbol with no body of its own inherits the parent's full pin set."""
    assert set(catalog.pin_numbers(LM358)) == {"1", "2", "3", "4", "5", "6", "7", "8"}


def test_per_unit_pin_partition(catalog):
    """Pins partition by unit: gate A (1), gate B (2), shared V± supply (3)."""
    assert catalog.pin_numbers(LM358, 1) == ["1", "2", "3"]
    assert catalog.pin_numbers(LM358, 2) == ["5", "6", "7"]
    assert catalog.pin_numbers(LM358, 3) == ["4", "8"]
    assert catalog.pin_unit(LM358, "8") == 3   # V+
    assert catalog.pin_unit(LM358, "4") == 3   # V-


def test_flattened_block_is_self_contained(catalog):
    """The embedded block carries its own sub-units (no unresolved ``extends``) so
    KiCad renders the pins directly — embedded extends doesn't reliably resolve."""
    block = catalog.block(LM358)
    assert "(extends" not in block
    assert '"LM358_1_1"' in block and '"LM358_3_1"' in block


def test_emit_unit_selects_that_units_pins(catalog):
    """``emit_part_symbol`` honours ``PartSpec.unit``: the supply unit (3) emits
    ``(unit 3)`` and only its pins (4, 8) — not gate A's."""
    pwr = PartSpec(ref="U1", value="LM358", footprint="SOIC-8",
                   symbol=LM358, unit=3, at_mm=(100.0, 100.0))
    text = emit_part_symbol(pwr, SHEET, catalog)
    assert "(unit 3)" in text
    assert '(pin "4"' in text and '(pin "8"' in text
    assert '(pin "1"' not in text and '(pin "2"' not in text


def test_two_units_share_reference_distinct_uuids(catalog):
    """Gate A (unit 1) and the supply unit (unit 3) both reference U1 but get
    distinct symbol UUIDs so the two ``(symbol …)`` blocks don't collide."""
    import re
    gate = PartSpec(ref="U1", value="LM358", footprint="SOIC-8",
                    symbol=LM358, unit=1, at_mm=(100.0, 100.0))
    pwr = PartSpec(ref="U1", value="LM358", footprint="SOIC-8",
                   symbol=LM358, unit=3, at_mm=(120.0, 100.0))
    ga, pa = emit_part_symbol(gate, SHEET, catalog), emit_part_symbol(pwr, SHEET, catalog)
    uuid_of = lambda t: re.search(r'\(uuid "([0-9a-f-]+)"\)', t).group(1)
    assert ga.count('(reference "U1")') == 1 and pa.count('(reference "U1")') == 1
    assert uuid_of(ga) != uuid_of(pa)


def test_single_unit_default_is_unit_one():
    """A plain single-unit part defaults to unit 1 and emits all its pins — the
    byte-identical pre-multi-unit behavior (no library needed: Device:R is stock)."""
    cat = SymbolCatalog()
    try:
        cat.ensure("Device:R")
    except SymbolNotFound:
        pytest.skip("KiCad Device library not installed")
    r = PartSpec(ref="R1", value="10k", footprint="0402", symbol="Device:R",
                 at_mm=(100.0, 100.0))
    assert r.unit == 1
    text = emit_part_symbol(r, SHEET, cat)
    assert "(unit 1)" in text
    assert '(pin "1"' in text and '(pin "2"' in text
