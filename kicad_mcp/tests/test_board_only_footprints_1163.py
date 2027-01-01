"""#1163: a mounting hole, a fiducial and a test pad are on the board on purpose and are
no part of the circuit. They carry KiCad's ``board_only`` flag ("not in schematic"), so
neither ``--schematic-parity`` nor the board sync lists them, and a footprint that is
really extra is not lost among them.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from silkrein.core.authoring.board_spec_model import Fiducial, MountingHole
from silkrein.layout.authoring.pcb import board_schematic_sync as bss
from silkrein.layout.authoring.pcb.board_features import _emit_fiducial, _emit_mounting_hole
from silkrein.layout.authoring.pcb.dft import TestPointProposal, emit_test_point

HOLE = _emit_mounting_hole("MH1", MountingHole(at_mm=(4, 4), diameter_mm=3.2))
PLATED = _emit_mounting_hole(
    "MH2", MountingHole(at_mm=(4, 26), diameter_mm=3.2, plated=True, pad_diameter_mm=6))
DOT = _emit_fiducial("FID1", Fiducial(at_mm=(8, 8)))
PAD = emit_test_point(TestPointProposal("TP1", "V_IN", 1, (30.0, 12.0), "F", 1.0, 0.0))
X9 = PAD.replace('"TP1"', '"X9"').replace(" board_only", "").replace(
    PAD.split('(uuid "')[1].split('"')[0], "0b8c1f0e-1163-4000-8000-000000000009")
EMPTY = {"comps": {}, "duplicates": [], "identity": {"pin_nets": {}}}


def _with(text: str, *blocks: str) -> str:
    at = text.rstrip().rindex(")")
    return text[:at] + "\n".join(blocks) + "\n)\n"


@pytest.mark.parametrize("block", [HOLE, PLATED, DOT, PAD], ids=["hole", "plated", "dot", "pad"])
def test_the_footprint_says_it_is_not_in_the_schematic(block):
    attr = re.search(r"\(attr ([^)]*)\)", block).group(1).split()
    assert attr.count("board_only") == 1
    assert {"exclude_from_pos_files", "exclude_from_bom"} <= set(attr)


def test_the_sync_lists_only_the_footprint_that_is_really_extra():
    text = _with("(kicad_pcb\n)\n", HOLE, DOT, PAD, X9)
    assert bss.check_refusals(text, EMPTY)["extra_footprints"] == ["X9"]


def test_the_grader_still_sees_a_netted_footprint_the_schematic_lacks(monkeypatch):
    """The flag is a word in the delivered file: it does not excuse a part with a net."""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from evals.board_parity import _one_sided_parts
    from silkrein.layout.authoring.pcb.schematic_parity_sync import read_board_pad_nets

    text = _with("(kicad_pcb\n)\n", HOLE, PAD)
    missing, extra, netted, duplicates = _one_sided_parts(
        EMPTY, text, read_board_pad_nets(text), {})
    assert (missing, extra, netted, duplicates) == ([], ["MH1", "TP1"], ["TP1"], [])


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
def test_kicad_and_the_sync_report_the_added_footprint_and_nothing_else(tmp_path):
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.core.drc import run_drc
    from silkrein.core.run_report import read_report

    resistor = {"footprint": "Resistor_SMD:R_0603_1608Metric", "symbol": "Device:R"}
    spec = {
        "parts": [{"ref": r, "value": "1k", **resistor} for r in ("R1", "R2")],
        "nets": [{"name": "V_IN", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "MID", "nodes": [["R1", "2"], ["R2", "2"]]}],
        "board": {"size_mm": [50, 30], "mounting_holes": [
            {"at_mm": [x, y], "diameter_mm": 3.2} for x in (4, 46) for y in (4, 26)]},
    }
    built = build_project(spec, tmp_path, project_name="p", place_board=True, fiducials=True)
    assert built["ok"]
    pcb = tmp_path / "p.kicad_pcb"
    text = pcb.read_text()
    assert text.count("np_thru_hole") == 4 and text.count('"kicad_mcp:Fiducial"') == 3

    def extra() -> list[str]:
        found = read_report(run_drc(pcb, schematic_parity=True))["schematic_parity"]
        return sorted(i["description"].split()[-1] for v in found
                      if v["type"] == "extra_footprint" for i in v["items"])

    def synced() -> list[str]:
        got = bss.sync_board_file(pcb, verify=False)
        assert got["ok"], got
        return got["sync"]["extra_footprints"]

    pcb.write_text(_with(text, PAD))
    assert (extra(), synced()) == ([], [])
    pcb.write_text(_with(text, PAD, X9))
    assert (extra(), synced()) == (["X9"], ["X9"])
