"""SR-2612 — ``sync_board_to_schematic`` carries the symbol's DNP / BOM /
position-file flags to the footprint's ``(attr …)``.

The oracle is ``kicad-cli pcb drc --schematic-parity`` run separately on the
written board, and the pick-and-place file of a fab bundle exported from it:
after one sync the bundle needs no SR-2607 reconciliation.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp import fab_dnp
from kicad_mcp.authoring.pcb import board_schematic_sync as bss
from kicad_mcp.authoring.pcb import footprint_attrs as fa
from kicad_mcp.authoring.pcb import schematic_parity_sync as sps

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

_DNP_ITEM = "'Do not populate' settings differ"


def _cli():
    from kicad_mcp.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


def _parity(pcb: Path, tmp: Path) -> list[dict]:
    rep = _cli().drc(pcb, report_path=tmp / "oracle.json",
                     schematic_parity=True).report or {}
    assert "schematic_parity" in rep
    return rep["schematic_parity"]


def _dnp_items(pcb: Path, tmp: Path) -> list[str]:
    return sorted(
        (re.sub(r"^Footprint ", "", i["items"][0]["description"])
         for i in _parity(pcb, tmp) if _DNP_ITEM in i.get("description", "")),
        key=fa._ref_key)


# --- the pure pass --------------------------------------------------------------

_BOARD = """(kicad_pcb
\t(footprint "R_0603"
\t\t(layer "F.Cu")
\t\t(attr smd exclude_from_pos_files)
\t\t(property "Reference" "R1"
\t\t)
\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "A"))
\t)
\t(footprint "R_0603"
\t\t(layer "F.Cu")
\t\t(attr smd dnp)
\t\t(property "Reference" "R2"
\t\t)
\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "A"))
\t)
)
"""


def _netlist(flags: dict) -> dict:
    pins = {k: next(iter(v)) for k, v in sps.read_board_pad_nets(_BOARD).items()}
    return {"identity": {"fields": {}, "single_pin_nets": {}, "pin_nets": pins},
            "comps": {r: {"value": None, "footprint": "", "sheet": None, "attrs": {}}
                      for r in ("R1", "R2")},
            "flags": flags, "duplicates": []}


def _f(**on) -> dict:
    return {f: f in on for f in (*fa.FLAGS, "exclude_from_board")}


def test_attrs_follow_the_symbol_and_are_reported():
    new, rep = bss.sync_text(_BOARD, _netlist({
        "R1": _f(dnp=1, exclude_from_bom=1), "R2": _f()}))
    assert sorted((a["ref"], a["attr"], a["from"], a["to"])
                  for a in rep["attrs_updated"]) == [
        ("R1", "dnp", False, True), ("R1", "exclude_from_bom", False, True),
        ("R2", "dnp", True, False)]
    flags = fa.board_flags(new)
    assert flags["R1"] == {"dnp": True, "exclude_from_bom": True,
                           "exclude_from_pos_files": True}   # board-side pos flag kept
    assert flags["R2"] == dict.fromkeys(fa.FLAGS, False)


def test_attrs_in_sync_return_the_same_object():
    new, rep = bss.sync_text(_BOARD, _netlist({
        "R1": _f(), "R2": _f(dnp=1)}))
    assert new is _BOARD and rep["attrs_updated"] == []


def test_read_netlist_carries_the_flags():
    import xml.etree.ElementTree as ET
    root = ET.fromstring(
        '<export><components>'
        '<comp ref="J3"><value>x</value><property name="dnp"/>'
        '<property name="exclude_from_bom"/></comp>'
        '<comp ref="R1"><value>1k</value></comp>'
        '</components><nets/></export>')
    flags = bss.read_netlist(root)["flags"]
    assert flags["J3"] == _f(dnp=1, exclude_from_bom=1)
    assert flags["R1"] == _f()


# --- the oracle: solar_charger --------------------------------------------------


def test_solar_charger_one_sync_clears_the_dnp_parity_and_the_fab_needs_no_reconcile(
        tmp_path):
    cli = _cli()
    if not (SOLAR / "solar_charger.kicad_pcb").is_file():
        pytest.skip("solar_charger not present")
    d = tmp_path / "solar"
    d.mkdir()
    for f in [*SOLAR.glob("*.kicad_sch"), SOLAR / "solar_charger.kicad_pro",
              SOLAR / "solar_charger.kicad_pcb"]:
        shutil.copy(f, d / f.name)
    pcb = d / "solar_charger.kicad_pcb"
    _restale_dnp(pcb)
    assert _dnp_items(pcb, tmp_path) == SOLAR_DNP

    r = bss.sync_board_file(pcb, in_place=True)
    assert r["ok"] and r["changed"]
    assert sorted((a["ref"], a["attr"], a["to"]) for a in r["sync"]["attrs_updated"]) == [
        (ref, "dnp", True) for ref in SOLAR_DNP]
    removed = [i["description"] for i in
               r["drc_delta"]["by_kind"]["schematic_parity"]["removed"]]
    assert sum(_DNP_ITEM in s for s in removed) == 4
    # independent check on the written file
    assert _dnp_items(pcb, tmp_path) == []
    # TP1-TP8's board-side exclusion from position files survives
    assert sorted((r for r, f in fa.board_flags(pcb.read_text()).items()
                   if f["exclude_from_pos_files"]), key=fa._ref_key) == [
        f"TP{i}" for i in range(1, 9)]

    synced = pcb.read_bytes()
    again = bss.sync_board_file(pcb, in_place=True, verify=False)
    assert again["changed"] is False and again["sync"]["attrs_updated"] == []
    assert pcb.read_bytes() == synced

    from kicad_mcp.manufacturing import export_fab_package
    pkg = export_fab_package(d / "solar_charger.kicad_pro", tmp_path / "fab",
                             include_3d=False, bom_variants=["jlcpcb"], cli=cli)
    assert pkg.dnp_reconcile["changed"] == [] and not pkg.dnp_reconcile["staged"]
    pos = set(fab_dnp.pos_refs(tmp_path / "fab" / "pick_and_place.csv"))
    assert not pos & set(SOLAR_DNP)


# --- a built fixture: mark a resistor DNP in the schematic ----------------------


def test_a_resistor_marked_dnp_in_the_schematic_leaves_the_pick_and_place(tmp_path):
    cli = _cli()
    from kicad_mcp.authoring import project_builder as pb
    from kicad_mcp.manufacturing import export_fab_package
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"},
                  {"ref": "R2", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "VIN", "nodes": [["R1", "1"]]},
                 {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"]]}],
    }
    proj = tmp_path / "proj"
    pb.build_project(spec, proj, project_name="p")
    pcb, sch = proj / "p.kicad_pcb", proj / "p.kicad_sch"
    text = sch.read_text()
    ref_at = text.index('(property "Reference" "R2"')
    flag_at = text.rfind("(dnp no)", 0, ref_at)
    assert flag_at > 0
    sch.write_text(text[:flag_at] + "(dnp yes)" + text[flag_at + len("(dnp no)"):])
    assert _dnp_items(pcb, tmp_path) == ["R2"]

    r = bss.sync_board_file(pcb, in_place=True)
    assert r["ok"] and r["sync"]["attrs_updated"] == [
        {"ref": "R2", "attr": "dnp", "from": False, "to": True}]
    assert _dnp_items(pcb, tmp_path) == []

    pkg = export_fab_package(proj / "p.kicad_pro", tmp_path / "fab",
                             include_3d=False, bom_variants=["jlcpcb"], cli=cli)
    assert pkg.dnp_reconcile["changed"] == []
    assert set(fab_dnp.pos_refs(tmp_path / "fab" / "pick_and_place.csv")) == {"R1"}
