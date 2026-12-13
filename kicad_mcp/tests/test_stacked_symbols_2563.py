"""SR-2563 — two different-ref symbols drawn on one point are reported.

Eight +3V3/GND caps stacked pin-on-pin (bga100_stm32f103) were ERC-clean and
netlist-identical to the spec, so no gate on the build result said anything.
The emit-block scan here reports such a stack as a warning and as the
result's ``stacked_symbols`` field.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.authoring.emit_scans import (
    _scan_stacked_symbols,
    stacked_symbol_warnings,
    stacked_symbols_in_sheet,
)


def _sym(ref: str, x: float, y: float, unit: int = 1) -> str:
    return (f'\t(symbol (lib_id "Device:C") (at {x} {y} 0) (unit {unit})\n'
            f'\t\t(property "Reference" "{ref}" (at {x} {y} 0))\n'
            f'\t\t(property "Value" "100nF" (at {x} {y} 0))\n\t)\n')


def _sheet(tmp_path: Path, body: str, name: str = "t.kicad_sch") -> Path:
    p = tmp_path / name
    p.write_text('(kicad_sch (version 20250114) (generator "eeschema")\n'
                 '\t(lib_symbols\n\t\t(symbol "Device:C" (at 1 1 0))\n\t)\n'
                 + body + ')\n')
    return p


def test_a_stack_of_different_refs_is_reported(tmp_path):
    p = _sheet(tmp_path, _sym("C1", 185.42, 217.17) + _sym("C2", 185.42, 217.17)
               + _sym("C3", 185.42, 217.17) + _sym("C4", 190.5, 217.17))
    assert stacked_symbols_in_sheet(p) == [
        {"at": [185.42, 217.17], "refs": ["C1", "C2", "C3"]}]


def test_power_glyphs_and_units_of_one_part_are_not_a_stack(tmp_path):
    p = _sheet(tmp_path, _sym("#PWR01", 10, 10) + _sym("#PWR02", 10, 10)
               + _sym("U1", 50, 50, 1) + _sym("U1", 50, 50, 2)
               + _sym("C1", 60, 60) + _sym("C2", 60.01, 60))
    assert stacked_symbols_in_sheet(p) == []


def test_the_scan_covers_every_sheet_and_warns_per_stack(tmp_path):
    _sheet(tmp_path, _sym("C1", 1, 2) + _sym("C2", 1, 2), "a.kicad_sch")
    _sheet(tmp_path, _sym("R1", 1, 2), "b.kicad_sch")
    rep = _scan_stacked_symbols(tmp_path)
    assert rep == {"total": 1, "items": [
        {"sheet": "a.kicad_sch", "at": [1.0, 2.0], "refs": ["C1", "C2"]}]}
    (w,) = stacked_symbol_warnings(rep)
    assert "C1, C2" in w and "a.kicad_sch" in w and "SR-2563" not in w
    assert stacked_symbol_warnings({"total": 0, "items": []}) == []


# ---- the cause: the pin-field eviction collapsed a row of caps onto one x ----

def _evict_fixture():
    from kicad_mcp.authoring.pcb.spec_model import PartSpec
    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
    cat = SymbolCatalog()
    parts = {"L1": PartSpec(ref="L1", value="600R", footprint="0603",
                            symbol="Device:FerriteBead", at_mm=(100.0, 100.0))}
    for i in range(6):   # a row of caps well clear of L1 on BOTH axes
        r = f"C{i + 1}"
        parts[r] = PartSpec(ref=r, value="100nF", footprint="0402", symbol="Device:C",
                            at_mm=(120.0 + 10.16 * i, 60.0))
    outward = {r: (-1.0, 0.0, "L1", "1") for r in parts if r != "L1"}
    return parts, outward, cat


def test_a_cap_row_clear_of_the_pin_field_is_not_evicted_onto_one_point():
    """bga100_stm32f103: eight +3V3 caps resolved to the ferrite bead L1, sat in a
    row away from it, and the outward-axis-only test pushed every one of them to
    L1's field edge — one x for all, so eight symbols on one point."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.decoupler import _evict_decaps_from_pin_field
    parts, outward, cat = _evict_fixture()
    before = {r: p.at_mm for r, p in parts.items()}
    assert _evict_decaps_from_pin_field(parts, outward, cat) == 0
    assert {r: p.at_mm for r, p in parts.items()} == before
    assert len({p.at_mm for p in parts.values()}) == len(parts)


def test_a_cap_on_the_pin_field_is_still_evicted_outward():
    from dataclasses import replace

    from kicad_mcp.authoring.sch_gd.layer2_templates.decoupler import _evict_decaps_from_pin_field
    parts, outward, cat = _evict_fixture()
    parts = {"L1": parts["L1"], "C1": replace(parts["C1"], at_mm=(100.0, 100.0))}
    assert _evict_decaps_from_pin_field(parts, {"C1": outward["C1"]}, cat) == 1
    assert parts["C1"].at_mm[0] < 100.0 and parts["C1"].at_mm[1] == 100.0
