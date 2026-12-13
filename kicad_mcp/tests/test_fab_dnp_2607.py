"""SR-2607 — the fab bundle's pick-and-place file and its BOM name the same parts.

``kicad-cli pcb export pos --exclude-dnp`` reads the footprint's ``dnp``
attribute, ``kicad-cli sch export bom --exclude-dnp`` the symbol's. On
``solar_charger`` the schematic marks J3, J4, J7, J8 DNP (intended — owner,
2026-11-11) and the board does not, so the bundle used to place four parts
its BOM omits. The checks here read the WRITTEN files (pos CSV, vendor BOM)
against each other, not the product's own record.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp import fab_dnp
from kicad_mcp.authoring.pcb import footprint_attrs as fa

REPO_ROOT = Path(__file__).resolve().parent.parent
SOLAR = REPO_ROOT.parent / "solar_charger"
SOLAR_DNP = ["J3", "J4", "J7", "J8"]

def _restale_dnp(pcb: Path) -> None:
    """SR-2697 synced the tracked testbed, so its board now carries ``dnp`` on
    J3/J4/J7/J8 like the schematic. Clear it on this COPY to recreate the stale
    board (the pre-SR-2697 testbed) whose reconciliation this file pins."""
    text = pcb.read_text()
    assert text.count("(attr through_hole dnp)") == len(SOLAR_DNP), "testbed DNP set moved"
    pcb.write_text(text.replace("(attr through_hole dnp)", "(attr through_hole)"))



def _kicad_cli():
    from kicad_mcp.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


def _pos_refs(path: Path) -> set[str]:
    return set(fab_dnp.pos_refs(path))


def _bom_refs(path: Path, column: str) -> set[str]:
    """Every designator of a grouped KiCad BOM; ``C13-C15`` ranges expanded."""
    out: set[str] = set()
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            for raw in row[column].split(","):
                tok = raw.strip()
                m = re.fullmatch(r"([A-Za-z_#]+)(\d+)-([A-Za-z_#]+)(\d+)", tok)
                if m and m[1] == m[3]:
                    out |= {f"{m[1]}{i}" for i in range(int(m[2]), int(m[4]) + 1)}
                elif tok:
                    out.add(tok)
    return out


# --- footprint_attrs: the text pass ------------------------------------------

_BOARD = """(kicad_pcb
\t(footprint "R_0603"
\t\t(layer "F.Cu")
\t\t(attr smd)
\t\t(property "Reference" "R1"
\t\t)
\t)
\t(footprint "R_0603"
\t\t(layer "F.Cu")
\t\t(attr smd exclude_from_pos_files dnp)
\t\t(property "Reference" "R2"
\t\t)
\t)
\t(footprint "TP"
\t\t(layer "F.Cu")
\t\t(property "Reference" "TP1"
\t\t)
\t)
)
"""


def test_board_flags_read_every_footprint():
    flags = fa.board_flags(_BOARD)
    assert flags["R1"] == {"dnp": False, "exclude_from_bom": False,
                           "exclude_from_pos_files": False}
    assert flags["R2"] == {"dnp": True, "exclude_from_bom": False,
                           "exclude_from_pos_files": True}
    assert flags["TP1"] == dict.fromkeys(fa.FLAGS, False)


def test_set_flags_adds_clears_and_creates_the_attr_node():
    new, changes = fa.set_flags(_BOARD, {
        "R1": {"dnp": True}, "R2": {"dnp": False},
        "TP1": {"exclude_from_bom": True}})
    assert "(attr smd dnp)" in new
    assert "(attr smd exclude_from_pos_files)" in new
    assert '\t\t(attr exclude_from_bom)\n\t\t(property "Reference" "TP1"' in new
    assert fa.board_flags(new)["TP1"]["exclude_from_bom"]
    assert sorted((c["ref"], c["attr"], c["from"], c["to"]) for c in changes) == [
        ("R1", "dnp", False, True), ("R2", "dnp", True, False),
        ("TP1", "exclude_from_bom", False, True)]


def test_set_flags_no_op_returns_the_same_object():
    new, changes = fa.set_flags(_BOARD, {"R1": {"dnp": False},
                                         "R2": {"dnp": True}})
    assert new is _BOARD and changes == []


def test_wanted_copies_dnp_and_bom_and_only_adds_the_pos_flag():
    board = fa.board_flags(_BOARD)
    sym = {"R1": {"dnp": True, "exclude_from_bom": False,
                  "exclude_from_pos_files": True},
           "R2": {"dnp": False, "exclude_from_bom": False,
                  "exclude_from_pos_files": False}}
    want = fa.wanted(board, sym)
    assert want["R1"] == {"dnp": True, "exclude_from_bom": False,
                          "exclude_from_pos_files": True}
    # R2's board-side pos exclusion is kept: the symbol never said otherwise.
    assert want["R2"] == {"dnp": False, "exclude_from_bom": False,
                          "exclude_from_pos_files": True}
    assert "TP1" not in want          # no symbol: not compared
    assert [(d["ref"], d["attr"]) for d in fa.differences(board, sym)] == [
        ("R1", "dnp"), ("R1", "exclude_from_pos_files"), ("R2", "dnp")]


def test_check_pos_reads_the_written_file(tmp_path: Path):
    pos = tmp_path / "p.csv"
    pos.write_text('Ref,Val,Package,PosX,PosY,Rot,Side\n"R1","1k","R",0,0,0,top\n'
                   '"R2","1k","R",0,0,0,top\n')
    rec = {"checked": True, "bom_excludes": ["R2", "R9"]}
    assert fab_dnp.check_pos(rec, pos) == ["R2"]
    assert rec["placed_not_in_bom"] == ["R2"]
    assert fab_dnp.check_pos({"checked": False}, pos) == []


# --- solar_charger, through the registered MCP tool --------------------------


@pytest.fixture(scope="module")
def solar_bundle(tmp_path_factory):
    _kicad_cli()
    from kicad_mcp.server import mcp

    if not (SOLAR / "solar_charger.kicad_pcb").is_file():
        pytest.skip("solar_charger not present")
    proj = tmp_path_factory.mktemp("solar_2607")
    for src in SOLAR.iterdir():
        if src.is_file() and (src.suffix.startswith(".kicad_")
                              or src.name.endswith("-lib-table")):
            shutil.copy(src, proj / src.name)
    pcb = proj / "solar_charger.kicad_pcb"
    _restale_dnp(pcb)
    before = hashlib.sha256(pcb.read_bytes()).hexdigest()
    out = tmp_path_factory.mktemp("solar_2607_out")
    res = asyncio.run(mcp.call_tool("export_fab_package", {
        "project": str(proj / "solar_charger.kicad_pro"), "out_dir": str(out),
        "include_3d": False, "bom_variants": ["jlcpcb", "lcsc"]}))
    payload = res[1] if isinstance(res, tuple) else json.loads(res[0].text)
    assert hashlib.sha256(pcb.read_bytes()).hexdigest() == before, \
        "the source board was written to"
    return payload, out, pcb


def test_solar_pos_and_bom_agree_on_the_dnp_connectors(solar_bundle):
    _, out, pcb = solar_bundle
    # The premise: the board itself still carries no dnp flag.
    assert not any(f["dnp"] for f in fa.board_flags(pcb.read_text()).values())
    pos = _pos_refs(out / "pick_and_place.csv")
    jlc = _bom_refs(out / "bom.jlcpcb.csv", "Designator")
    lcsc = _bom_refs(out / "bom.lcsc.csv", "Reference")
    assert not set(SOLAR_DNP) & pos, "the pos file places a DNP connector"
    assert not set(SOLAR_DNP) & jlc and not set(SOLAR_DNP) & lcsc
    # Every placement has a BOM line (the converse need not hold: TP1-TP8 are
    # excluded from position files on the board only, and stay excluded).
    assert pos - jlc == set() and pos - lcsc == set()
    assert jlc - pos == {f"TP{i}" for i in range(1, 9)}


def test_solar_reconciliation_is_reported(solar_bundle):
    res, out, _ = solar_bundle
    rec = res["dnp_reconcile"]
    assert rec["checked"] and rec["source"] == "schematic" and rec["staged"]
    assert [(c["ref"], c["attr"]) for c in rec["changed"]] == [
        (r, "dnp") for r in SOLAR_DNP]
    assert rec["schematic"]["dnp"] == SOLAR_DNP and rec["board"]["dnp"] == []
    assert rec["placed_not_in_bom"] == [] and rec["pos_without_bom"] == []
    assert any("disagree on `dnp` for J3, J4, J7, J8" in w for w in res["warnings"])
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["dnp_reconcile"] == rec
    assert "the same parts the vendor BOMs" in (out / "README.md").read_text()


def test_solar_testbed_board_agrees_with_its_schematic_since_2697():
    """SR-2697 carried the schematic's DNP flags to the tracked board, so the
    fab bundle has nothing left to reconcile on the testbed itself (the stale
    case above is now a re-staled copy)."""
    cli = _kicad_cli()
    if not (SOLAR / "solar_charger.kicad_pcb").is_file():
        pytest.skip("solar_charger not present")
    pcb = SOLAR / "solar_charger.kicad_pcb"
    before = pcb.read_bytes()
    board, rec = fab_dnp.reconcile(cli, pcb, SOLAR / "solar_charger.kicad_sch")
    fab_dnp.cleanup(board, pcb)
    assert pcb.read_bytes() == before
    assert rec["checked"] and not rec["staged"] and rec["changed"] == [], rec
    assert rec["board"]["dnp"] == SOLAR_DNP == rec["schematic"]["dnp"]


# --- a built fixture: agrees by construction ---------------------------------


def test_built_dnp_part_is_dnp_on_both_sides(tmp_path: Path):
    cli = _kicad_cli()
    from kicad_mcp.authoring import build_project
    from kicad_mcp.manufacturing import export_fab_package

    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"},
                  {"ref": "R2", "value": "10k", "footprint": "0603", "dnp": True}],
        "nets": [{"name": "VIN", "nodes": [["R1", "1"]]},
                 {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"]]}],
    }
    proj = tmp_path / "proj"
    build_project(spec, proj, project_name="dnp2607")
    pcb = proj / "dnp2607.kicad_pcb"
    assert fa.board_flags(pcb.read_text())["R2"]["dnp"]
    assert not fa.board_flags(pcb.read_text())["R1"]["dnp"]
    drc = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=True)
    assert "schematic_parity" in (drc.report or {})
    mism = [i for i in drc.report["schematic_parity"]
            if "Do not populate" in i.get("description", "")]
    assert mism == []
    pkg = export_fab_package(proj / "dnp2607.kicad_pro", tmp_path / "out",
                             include_3d=False, bom_variants=["jlcpcb"], cli=cli)
    rec = pkg.dnp_reconcile
    assert rec["changed"] == [] and not rec["staged"]
    assert _pos_refs(tmp_path / "out" / "pick_and_place.csv") == {"R1"}
    assert _bom_refs(tmp_path / "out" / "bom.jlcpcb.csv", "Designator") == {"R1"}
