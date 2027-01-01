"""#1246: a rebuild names the rules of the user's that test a net the board does not have.

A board sync carries a user's rule to a net's new name. A build from the old spec then brings
the old name back on the board, and the rule stays on the new one, where it checks nothing.
"""
from __future__ import annotations

import copy
import re
import shutil
from pathlib import Path

import pytest
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.layout.authoring.pcb import board_schematic_sync as bss
from silkrein.layout.authoring.pcb import schematic_parity_sync as sps

_HEADER = {"footprint": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
           "symbol": "Connector_Generic:Conn_01x04"}
SPEC = {"parts": [{"ref": r, "value": r, **_HEADER} for r in ("J1", "J2")],
        "nets": [{"name": n, "nodes": [["J1", str(i)], ["J2", str(i)]]}
                 for i, n in enumerate(("HEATER", "X", "Y", "GND"), 1)],
        "board": {"size_mm": [50, 30], "fab_profile": "jlcpcb_2layer"}}


def _rule(net: str, name: str = "mine") -> str:
    return (f'(rule "{name}"\n\t(condition "A.NetName == \'{net}\'")\n'
            "\t(constraint clearance (min 0.3mm)))\n")


def _build(folder: Path, **kw) -> dict:
    got = build_project(copy.deepcopy(SPEC), folder, project_name="p", place_board=True, **kw)
    assert got["ok"], got
    return got


def _dead(got: dict) -> list[str]:
    return [w for w in got["warnings"] if "is not on the board" in w]


def _net(pcb: Path, pad: str) -> str:
    return next(iter(sps.read_board_pad_nets(pcb.read_text())[("J1", pad)]))


def test_a_rule_of_the_users_on_a_dead_name_is_named_by_each_build(tmp_path):
    assert not _dead(_build(tmp_path, schematic=False))
    pcb, dru = tmp_path / "p.kicad_pcb", tmp_path / "p.kicad_dru"
    built = dru.read_text()
    dru.write_text(built + _rule(_net(pcb, "2"), "alive"))
    assert not _dead(_build(tmp_path, schematic=False))
    dru.write_text(text := dru.read_text() + _rule("NEWX"))
    for _ in range(2):                          # the second one finds no new edit
        (said,) = _dead(_build(tmp_path, schematic=False))
        assert "rule 'mine' names net 'NEWX'" in said and "'alive'" not in said
        assert dru.read_text() == text


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_a_rebuild_after_a_sync_names_the_rule_the_sync_had_carried(tmp_path):
    _build(tmp_path)
    pcb, dru, sch = (tmp_path / f"p{e}" for e in (".kicad_pcb", ".kicad_dru", ".kicad_sch"))
    old = _net(pcb, "2")
    dru.write_text(dru.read_text() + _rule(old))
    sch.write_text(re.sub(r'"(/?)X"', r'"\1NEWX"', sch.read_text()))
    got = bss.sync_board_file(pcb, in_place=True)
    new = _net(pcb, "2")
    assert new != old and [r["file"] for r in got["rules_carried"]] == ["p.kicad_dru"]
    assert f"'{new}'" in dru.read_text()

    (said,) = _dead(_build(tmp_path))
    assert _net(pcb, "2") == old
    assert "'mine'" in said and repr(new) in said
    assert f"'{new}'" in dru.read_text()
