"""SR-2296 — KiCad 5 legacy schematics under kicad-cli 10: recognise them, and never
report their ERC as a verdict on the design.

The fixture here is a two-symbol legacy sheet written for this test (no third-party
content); the real board it was measured on is in ``test_discovery_reference_2296.py``.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.drc import rules_in_board
from kicad_mcp.legacy_schematic import (
    diagnose_legacy_erc,
    is_legacy_schematic,
    legacy_sibling,
    legacy_symbols,
    netlist_component_count,
)

HERE = Path(__file__).parent
NATIVE_BOARD = (HERE / "datasets" / "hand_authored_references" / "ams1117"
                / "good_placement.kicad_pcb")

_LEGACY_SCH = """\
EESchema Schematic File Version 4
LIBS:demo-cache
EELAYER 26 0
EELAYER END
$Descr A4 11693 8268
encoding utf-8
Sheet 1 1
Title ""
Date ""
Rev ""
Comp ""
Comment1 ""
Comment2 ""
Comment3 ""
Comment4 ""
$EndDescr
$Comp
L Device:R R1
U 1 1 5CAE0001
P 2000 2000
F 0 "R1" H 2070 2046 50  0000 L CNN
F 1 "10k" H 2070 1955 50  0000 L CNN
F 2 "" V 1930 2000 50  0001 C CNN
F 3 "~" H 2000 2000 50  0001 C CNN
	1    2000 2000
	1    0    0    -1
$EndComp
$Comp
L power:GND #PWR01
U 1 1 5CAE0002
P 2000 2400
F 0 "#PWR01" H 2000 2150 50  0001 C CNN
F 1 "GND" H 2005 2227 50  0000 C CNN
F 2 "" H 2000 2400 50  0001 C CNN
F 3 "" H 2000 2400 50  0001 C CNN
	1    2000 2400
	1    0    0    -1
$EndComp
Wire Wire Line
	2000 2150 2000 2400
Wire Wire Line
	2000 1850 2000 1600
Wire Wire Line
	2000 1600 2400 1600
$EndSCHEMATC
"""

_CACHE_LIB = """\
EESchema-LIBRARY Version 2.4
#encoding utf-8
#
# Device_R
#
DEF Device_R R 0 0 N Y 1 F N
F0 "R" 80 0 50 V V C CNN
F1 "Device_R" 0 0 50 V V C CNN
DRAW
S -40 -100 40 100 0 1 10 N
X ~ 1 0 150 50 D 50 50 1 1 P
X ~ 2 0 -150 50 U 50 50 1 1 P
ENDDRAW
ENDDEF
#
# power_GND
#
DEF power_GND #PWR 0 0 Y Y 1 F P
F0 "#PWR" 0 -250 50 H I C CNN
F1 "power_GND" 0 -150 50 H V C CNN
DRAW
P 6 0 1 0 0 0 0 -50 50 -50 0 -100 -50 -50 0 -50 N
X GND 1 0 0 0 D 50 50 1 1 W N
ENDDRAW
ENDDEF
#
#End Library
"""


@pytest.fixture
def legacy_project(tmp_path: Path) -> Path:
    (tmp_path / "demo.sch").write_text(_LEGACY_SCH)
    (tmp_path / "demo-cache.lib").write_text(_CACHE_LIB)
    return tmp_path


def _report(**counts: int) -> dict:
    return {"sheets": [{"path": "/", "violations": [
        {"type": t, "severity": "error"} for t, n in counts.items() for _ in range(n)
    ]}]}


# --- recognition -----------------------------------------------------------------

def test_recognises_the_legacy_format(legacy_project: Path):
    sch = legacy_project / "demo.sch"
    assert is_legacy_schematic(sch)
    assert not is_legacy_schematic(legacy_project / "demo-cache.lib")
    assert not is_legacy_schematic(legacy_project / "missing.sch")


def test_counts_placed_and_power_symbols(legacy_project: Path):
    got = legacy_symbols(legacy_project / "demo.sch")
    assert (got["total"], got["power"], got["placed"]) == (2, 1, 1)
    assert got["lib_ids"] == ["Device:R", "power:GND"]


def test_sibling_resolution(legacy_project: Path):
    sch = legacy_project / "demo.sch"
    for p in ("demo.kicad_pcb", "demo.pro", "demo.kicad_pro", "demo.sch"):
        assert legacy_sibling(legacy_project / p) == sch, p
    # A KiCad 6+ sheet with the same stem IS the schematic; the .sch is history.
    (legacy_project / "demo.kicad_sch").write_text("(kicad_sch (version 20250114))\n")
    assert legacy_sibling(legacy_project / "demo.kicad_pcb") is None


def test_netlist_component_count_reads_both_formats():
    assert netlist_component_count('(components (comp (ref "R1")) (comp (ref "R2")))') == 2
    assert netlist_component_count('<components><comp ref="R1"/></components>') == 1
    assert netlist_component_count("(components)") == 0


# --- the diagnosis ---------------------------------------------------------------

def test_no_symbol_linked_attributes_wire_findings_to_the_import(legacy_project: Path):
    d = diagnose_legacy_erc(legacy_project / "demo.sch",
                            _report(wire_dangling=3, unconnected_wire_endpoint=5,
                                    footprint_link_issues=1), 0)
    assert d["symbols_linked"] is False and d["erc_trustworthy"] is False
    assert d["import_artifacts"] == {"unconnected_wire_endpoint": 5, "wire_dangling": 3}
    assert d["import_artifact_count"] == 8
    # Not a wire finding: reported, never attributed.
    assert d["violations_by_type"]["footprint_link_issues"] == 1
    assert "import artifacts" in d["reason"]


def test_partial_link_is_untrusted_but_attributes_nothing(tmp_path: Path):
    sch = tmp_path / "two.sch"
    sch.write_text(_LEGACY_SCH.replace("L power:GND #PWR01", "L Device:R R2"))
    d = diagnose_legacy_erc(sch, _report(wire_dangling=2), 1)  # 1 of 2 placed linked
    assert d["placed_symbols"] == 2
    assert d["erc_trustworthy"] is False
    assert d["import_artifacts"] == {} and d["import_artifact_count"] == 0
    assert "import artifacts" not in d["reason"]


def test_fully_linked_sheet_is_trusted(legacy_project: Path):
    d = diagnose_legacy_erc(legacy_project / "demo.sch", _report(wire_dangling=1), 1)
    assert d["erc_trustworthy"] is True and d["import_artifact_count"] == 0
    assert "reason" not in d


def test_failed_netlist_export_is_untrusted(legacy_project: Path):
    d = diagnose_legacy_erc(legacy_project / "demo.sch", _report(wire_dangling=1), None)
    assert d["erc_trustworthy"] is False and d["import_artifact_count"] == 0
    assert "exported no netlist" in d["reason"]


# --- rules live in a KiCad 5 board -----------------------------------------------

def test_rules_in_board_by_format_version(tmp_path: Path):
    v5 = tmp_path / "v5.kicad_pcb"
    v5.write_text("(kicad_pcb (version 20171130) (host pcbnew 5.0.1)\n)\n")
    v10 = tmp_path / "v10.kicad_pcb"
    v10.write_text("(kicad_pcb\n\t(version 20241229)\n)\n")
    assert rules_in_board(v5) is True
    assert rules_in_board(v10) is False
    assert rules_in_board(tmp_path / "missing.kicad_pcb") is False


# --- through kicad-cli -----------------------------------------------------------

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


@needs_cli
def test_verify_reports_a_legacy_sheet_as_untrustworthy(legacy_project: Path):
    """kicad-cli 10.0.0 links NONE of a legacy sheet's symbols. If a future kicad-cli
    starts linking them this fails on purpose: re-measure before trusting the diagnosis."""
    from kicad_mcp.tools.core import verify

    out = verify(str(legacy_project / "demo.sch"))
    comp = out["erc_completeness"]
    legacy = comp["legacy_schematic"]
    assert legacy["placed_symbols"] == 1
    assert legacy["netlist_components"] == 0, legacy
    assert legacy["symbols_linked"] is False
    assert comp["trustworthy"] is False and comp["clean"] is False
    assert legacy["import_artifacts"].get("wire_dangling", 0) >= 1, legacy
    assert out["erc"]["report"] is not None
    assert out["drc"] == {"skipped": "no PCB found"}


@needs_cli
def test_drc_skips_parity_next_to_a_legacy_sheet(legacy_project: Path):
    """kicad-cli 10.0.0 segfaults on --schematic-parity against a legacy .sch."""
    from kicad_mcp.drc import run_drc

    board = legacy_project / "demo.kicad_pcb"
    shutil.copy(NATIVE_BOARD, board)
    res = run_drc(board, allow_builtin_rules=True)
    assert res.returncode == 0, res.stderr
    assert res.report is not None
    assert "--schematic-parity" not in res.command
    assert res.parity_skipped and "legacy" in res.parity_skipped
    assert res.to_dict()["parity_skipped"] == res.parity_skipped


def test_fab_package_names_the_legacy_sheet(legacy_project: Path):
    from kicad_mcp.manufacturing import _resolve_project

    shutil.copy(NATIVE_BOARD, legacy_project / "demo.kicad_pcb")
    with pytest.raises(FileNotFoundError, match="KiCad 5 legacy"):
        _resolve_project(legacy_project / "demo.kicad_pcb")
