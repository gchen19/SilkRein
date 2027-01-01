"""SR-968 — the multi-unit symbol refusal gate in ``build_project``.

Both engines had a spec class they emitted with a silently-wrong netlist
(``ok: True``, distinct spec nets bonded): legacy with a SINGLE entry whose
nets wire pins across units, and sch_gd when its auto ``extra_units`` are
gate-shaped (congruent pin coords ⇒ the coincident instances stack pin tips).
The gate refuses those pre-emit; the SUPPORTED forms — legacy SR-229 per-unit
entries and sch_gd's supply-bank extra units (LM358 pins 4/8) — must keep
building exactly as before, or the op-amp/comparator motif family breaks.

Hermetic tests drive the gate through a synthetic preloaded 3-unit symbol
(``_lib_symbols``), so they run without KiCad's stock libraries; the stock-lib
integration tests skip cleanly when ``Amplifier_Operational`` is absent.
"""
from __future__ import annotations

import copy
import re

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.multi_unit_gate import (
    MultiUnitEmissionError,
    check_multi_unit_emission,
)
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog

# A dual-gate + supply-bank symbol in stock-library shape: gate B's pins sit at
# EXACTLY gate A's coords (as LM358 / LM393 / ECC83 draw their congruent
# units); the supply unit's pins are elsewhere.
_DUALGATE_BLOCK = """(symbol "TestLib:DUALGATE"
  (property "Reference" "U" (at 0 0 0))
  (symbol "DUALGATE_1_1"
    (rectangle (start -5.08 -5.08) (end 5.08 5.08))
    (pin input line (at -7.62 2.54 0) (length 2.54)
      (name "A" (effects)) (number "1" (effects)))
    (pin output line (at 7.62 0 180) (length 2.54)
      (name "Y" (effects)) (number "2" (effects))))
  (symbol "DUALGATE_2_1"
    (rectangle (start -5.08 -5.08) (end 5.08 5.08))
    (pin input line (at -7.62 2.54 0) (length 2.54)
      (name "A" (effects)) (number "3" (effects)))
    (pin output line (at 7.62 0 180) (length 2.54)
      (name "Y" (effects)) (number "4" (effects))))
  (symbol "DUALGATE_3_1"
    (pin power_in line (at -2.54 7.62 270) (length 2.54)
      (name "V+" (effects)) (number "5" (effects)))
    (pin power_in line (at -2.54 -7.62 90) (length 2.54)
      (name "V-" (effects)) (number "6" (effects)))))"""

_LIBS = {"TestLib:DUALGATE": _DUALGATE_BLOCK}


def _spec(nets, parts=None):
    return {
        "parts": parts or [{"ref": "U1", "value": "DG", "symbol": "TestLib:DUALGATE",
                            "footprint": "SOIC-8"}],
        "nets": nets,
        "_lib_symbols": _LIBS,
    }


def _gate(spec, engine):
    circuit = parse_spec(spec, strict=False)
    check_multi_unit_emission(circuit, spec["_lib_symbols"], engine)


_CROSS_UNIT_NETS = [
    {"name": "IN_A", "nodes": [["U1", "1"]]},
    {"name": "OUT_A", "nodes": [["U1", "2"]]},
    {"name": "IN_B", "nodes": [["U1", "3"]]},   # unit 2 — congruent with unit 1
    {"name": "OUT_B", "nodes": [["U1", "4"]]},
]

_SUPPLY_ONLY_NETS = [
    {"name": "IN_A", "nodes": [["U1", "1"]]},
    {"name": "OUT_A", "nodes": [["U1", "2"]]},
    {"name": "VCC", "nodes": [["U1", "5"]]},    # unit 3 — distinct coords
    {"name": "GND", "nodes": [["U1", "6"]]},
]


def test_sch_gd_congruent_gate_units_refuse():
    with pytest.raises(MultiUnitEmissionError) as ei:
        _gate(_spec(_CROSS_UNIT_NETS), "sch_gd")
    assert "coincident" in str(ei.value) or "congruent" in str(ei.value)


def test_sch_gd_supply_bank_extra_unit_allowed():
    """The op-amp family's contract: a supply-bank extra unit (pins at coords
    no gate pin occupies) emits coincident soundly — the gate must not touch
    it, or every LM358-style motif fixture refuses."""
    _gate(_spec(_SUPPLY_ONLY_NETS), "sch_gd")   # no raise


def test_229_per_unit_entries_pass_the_gate():
    parts = [
        {"ref": "U1", "value": "DG", "symbol": "TestLib:DUALGATE",
         "footprint": "SOIC-8", "unit": 1},
        {"ref": "U1", "value": "DG", "symbol": "TestLib:DUALGATE",
         "footprint": "SOIC-8", "unit": 2},
    ]
    _gate(_spec(_CROSS_UNIT_NETS, parts=parts), "sch_gd")   # no raise


def test_sch_gd_229_per_unit_entries_pass_the_gate():
    """SR-1038: sch_gd supports the SR-229 multi-entry form — glue expands the
    sibling entries into per-unit placement aliases before anything keys by
    ref, so the gate no longer refuses (the old 'silent collapse' reason)."""
    parts = [
        {"ref": "U1", "value": "DG", "symbol": "TestLib:DUALGATE",
         "footprint": "SOIC-8", "unit": 1},
        {"ref": "U1", "value": "DG", "symbol": "TestLib:DUALGATE",
         "footprint": "SOIC-8", "unit": 2},
    ]
    _gate(_spec(_CROSS_UNIT_NETS, parts=parts), "sch_gd")   # no raise


def test_single_unit_symbols_untouched():
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0402"},
            {"ref": "R2", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "A", "nodes": [["R1", "1"]]},
            {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "B", "nodes": [["R2", "2"]]},
        ],
        "_lib_symbols": {},
    }
    circuit = parse_spec(spec, strict=False)
    check_multi_unit_emission(circuit, {}, "sch_gd")
    check_multi_unit_emission(circuit, {}, "sch_gd")


def test_unresolvable_symbol_is_skipped():
    spec = _spec(_CROSS_UNIT_NETS)
    spec["parts"][0]["symbol"] = "NoSuchLib:NOPE"
    circuit = parse_spec(spec, strict=False)
    check_multi_unit_emission(circuit, {}, "sch_gd")   # no raise — later stages own it


def test_one_raise_names_every_offender():
    parts = [
        {"ref": "U1", "value": "DG", "symbol": "TestLib:DUALGATE", "footprint": "SOIC-8"},
        {"ref": "U2", "value": "DG", "symbol": "TestLib:DUALGATE", "footprint": "SOIC-8"},
    ]
    nets = [
        {"name": "N1", "nodes": [["U1", "1"], ["U2", "3"]]},
        {"name": "N2", "nodes": [["U1", "3"], ["U2", "1"]]},
    ]
    with pytest.raises(MultiUnitEmissionError) as ei:
        _gate(_spec(nets, parts=parts), "sch_gd")
    assert ei.value.refs == ["U1", "U2"]


# --- build_project integration: the gate fires pre-emit, and the supported
# --- stock-lib supply pattern still builds end-to-end.

def _stock_lib_present() -> bool:
    try:
        SymbolCatalog().ensure("Amplifier_Operational:LM358")
    except Exception:
        return False
    return True


needs_stock_lib = pytest.mark.skipif(
    not _stock_lib_present(),
    reason="KiCad Amplifier_Operational library not installed")


_BOTH_GATES = {
    "parts": [{"ref": "U1", "value": "LM358",
               "symbol": "Amplifier_Operational:LM358", "footprint": "SOIC-8"}],
    "nets": [
        {"name": "OUT_A", "nodes": [["U1", "1"]]},
        {"name": "IN_A", "nodes": [["U1", "3"]]},
        {"name": "OUT_B", "nodes": [["U1", "7"]]},   # gate B — congruent unit
        {"name": "IN_B", "nodes": [["U1", "5"]]},
    ],
}


@needs_stock_lib
def test_build_project_expands_both_gates_of_one_lm358(tmp_path):
    """Refused until SR-1862; a dict spec is now rewritten to one entry per wired
    unit before the gate, and each gate ships as its own body."""
    spec = copy.deepcopy(_BOTH_GATES)
    spec["parts"][0]["no_connect"] = {"4": "not the subject", "8": "not the subject"}
    r = build_project(spec, tmp_path, project_name="dual", engine="sch_gd")
    assert r["ok"] is True
    assert any(w.startswith("multi-unit: U1 ") and "[1, 2]" in w for w in r["warnings"])
    text = (tmp_path / "dual.kicad_sch").read_text()
    assert {'(unit 1)', '(unit 2)'} <= set(re.findall(r"\(unit \d+\)", text))


@needs_stock_lib
def test_build_project_builds_a_circuit_spec_with_both_gates_board_only(tmp_path):
    """A parsed ``CircuitSpec`` has no dict to rewrite, and only a board-only
    build accepts one (SR-1729). The gate's subject is the sheet, so that build
    is not refused (SR-1889): the board ships and the refusal is a warning.
    (Until SR-1889 this asserted the raise — with ``schematic=False``.)"""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    r = build_project(parse_spec(_BOTH_GATES, strict=False), tmp_path,
                      project_name="dual", schematic=False)
    assert r["ok"] is True
    assert any("would be REFUSED" in w and "U1" in w for w in r["warnings"])
    assert (tmp_path / "dual.kicad_pcb").exists()
    assert not (tmp_path / "dual.kicad_sch").exists()


@needs_stock_lib
def test_build_project_sch_gd_lm358_supply_pattern_still_builds(tmp_path):
    """Regression guard for the supported path: one gate + the V± supply unit
    (auto extra_units) must keep building ok — this is the exact shape every
    op-amp motif fixture uses."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "LM358",
             "symbol": "Amplifier_Operational:LM358", "footprint": "SOIC-8"},
            {"ref": "R1", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "3"]]},
            {"name": "VOUT", "nodes": [["U1", "1"], ["R1", "1"]]},
            {"name": "FB", "nodes": [["U1", "2"], ["R1", "2"]]},
            {"name": "VCC", "nodes": [["U1", "8"]]},
            {"name": "GND", "nodes": [["U1", "4"]]},
        ],
    }
    r = build_project(spec, tmp_path, project_name="buf", engine="sch_gd")
    assert r["ok"] is True
