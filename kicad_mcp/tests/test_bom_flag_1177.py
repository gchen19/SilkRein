"""#1177 — a part that KiCad's libraries keep off the bill of materials is not written
as a part to buy.

A solder jumper, a net tie and a mounting hole are marked on their symbol and on their
footprint. The build wrote ``(in_bom yes)`` for every symbol, so the jumper had a row in
the BOM and KiCad's parity check found the build's own two files to differ.
"""
from __future__ import annotations

import csv
import shutil
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
from silkrein.schematic.authoring.sch import bom_flag, sheet_reuse

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, parse_spec

R = ("Device:R", "Resistor_SMD:R_0603_1608Metric")
JUMPER = ("Jumper:SolderJumper_2_Open", "Jumper:SolderJumper-2_P1.3mm_Open_RoundedPad1.0x1.5mm")
NET_TIE = ("Device:NetTie_2", "NetTie:NetTie-2_SMD_Pad0.5mm")
HOLE = ("Mechanical:MountingHole_Pad", "MountingHole:MountingHole_3.2mm_M3_Pad")
HEADER_JUMPER = ("Jumper:Jumper_3_Open",
                 "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical")
TEST_PAD = ("Connector:TestPoint", "TestPoint:TestPoint_Pad_D1.5mm")
TEST_LOOP = ("Connector:TestPoint", "TestPoint:TestPoint_Loop_D2.50mm_Drill1.0mm")
#: A jack to buy, whose footprint alone is marked in KiCad's library.
AUDIO_JACK = ("Connector_Audio:AudioJack3", "Connector_Audio:Jack_3.5mm_CUI_SJ1-3523N_Horizontal")
OWN_LAND = ("Jumper:SolderJumper_2_Open", "0603")

needs_libraries = pytest.mark.skipif(
    lf.resolve_library_footprint_path(JUMPER[1])[0] is None, reason="KiCad libraries not installed")
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
pytestmark = needs_libraries


@pytest.fixture(autouse=True)
def _restore_catalog():
    before = set(FOOTPRINT_CATALOG)
    yield
    for key in set(FOOTPRINT_CATALOG) - before:
        del FOOTPRINT_CATALOG[key]


def _spec(**parts) -> dict:
    return {"parts": [{"ref": ref, "value": ref, "symbol": sym, "footprint": fp}
                      for ref, (sym, fp) in parts.items()],
            "nets": [{"name": "A", "nodes": [[ref, "1"] for ref in parts]},
                     {"name": "B", "nodes": [[ref, "2"] for ref in parts
                                             if ref[0] not in "HT"]}]}


@needs_kicad
def test_kicad_finds_board_and_schematic_alike_and_no_jumper_to_buy(tmp_path: Path):
    from silkrein.fab.manufacturing import export_fab_package
    build_project(_spec(R1=R, JP1=JUMPER, NT1=NET_TIE, H1=HOLE, TP1=TEST_PAD),
                  tmp_path / "p", project_name="b")
    sheet = sexpr.load(tmp_path / "p/b.kicad_sch")
    flags = {next(p[2] for p in sexpr.find_all(s, "property") if p[1] == "Reference"):
             str(sexpr.value_of(s, "in_bom")) for s in sheet[1:]
             if sexpr.tag_of(s) == "symbol"}
    assert {r: flags[r] for r in ("R1", "JP1", "NT1", "H1", "TP1")} == {
        "R1": "yes", "JP1": "no", "NT1": "no", "H1": "no", "TP1": "no"}
    drc = KiCadCli().drc(tmp_path / "p/b.kicad_pcb", report_path=tmp_path / "drc.json",
                         schematic_parity=True)
    assert drc.report["schematic_parity"] == []
    pkg = export_fab_package(tmp_path / "p/b.kicad_pro", tmp_path / "out",
                             include_3d=False, bom_variants=["jlcpcb"])
    assert pkg.errors == []
    assert pkg.dnp_reconcile["changed"] == []
    with (tmp_path / "out/bom.jlcpcb.csv").open(newline="") as fh:
        assert [row["Designator"] for row in csv.DictReader(fh)] == ["R1"]


@pytest.mark.parametrize(("part", "bought"), [
    (R, True), (JUMPER, False), (NET_TIE, False), (HOLE, False),
    # a bare test pad is marked on its footprint alone, and a loop to solder in is not marked
    (TEST_PAD, False), (("Connector_Generic:Conn_01x01", TEST_PAD[1]), False), (TEST_LOOP, True),
    # any other part that only one side marks stays in the BOM, as it always was
    (HEADER_JUMPER, True), (OWN_LAND, True), (AUDIO_JACK, True)])
@pytest.mark.parametrize("more", [{}, {"mpn": "ABC-1"}], ids=["plain", "mpn"])
def test_a_part_leaves_the_bom_when_the_libraries_say_so(part, bought, more):
    """An ``mpn`` in the spec does not bring one back: the libraries are followed."""
    circuit = parse_spec({"parts": [{"ref": "X1", "value": "x", "symbol": part[0],
                                     "footprint": part[1], **more}], "nets": []}, strict=True)
    assert bom_flag.in_bom(circuit.parts[0], part[0], SymbolCatalog()) is bought


def test_a_changed_mark_in_the_footprint_file_is_a_new_sheet(tmp_path, monkeypatch):
    """A kept sheet is only right while the footprint's mark is what it was drawn from."""
    source = lf.resolve_library_footprint_path(JUMPER[1])[0].read_text()
    file = tmp_path / "own.pretty/JP.kicad_mod"
    file.parent.mkdir()
    file.write_text(source)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path))
    spec = _spec(R1=R, JP1=(JUMPER[0], "own:JP"))
    marked = sheet_reuse.run_key(spec, {}, {})
    assert bom_flag.marked_footprints(spec) == ["own:JP"]
    assert sheet_reuse.run_key(spec, {}, {}) == marked
    file.write_text(source.replace(" exclude_from_bom", ""))
    assert bom_flag.marked_footprints(spec) == []
    assert sheet_reuse.run_key(spec, {}, {}) != marked
