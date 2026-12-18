"""#100 — a footprint's own copper against its own NPTH pegs gets a per-reference
``hole_clearance`` rule (``silkroute.core.authoring.own_npth_rule``).

kicad-cli 10.0.9 reports the stock GCT USB4105 USB-C footprint's own GND pads
0.1944 mm from its own locating pegs, against the board's 0.25 mm; 10.0.0 does
not. The DRC test below holds on both: with the rule the board is clean, and
where the release reports the pegs (the control, rule removed) the rule is what
clears them.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest
from silkroute.core.authoring.own_npth_rule import (
    OWN_NPTH_MIN_MM,
    merge_own_npth_rules,
    own_npth_dru_rules,
    own_npth_refs,
    rule_name,
)

_USB = "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"


def _fp(ref: str, *pads: str) -> str:
    return (f'(footprint "x:y" (layer "F.Cu")\n'
            f'\t(property "Reference" "{ref}" (at 0 0 0))\n'
            + "".join(f"\t{p}\n" for p in pads) + ")\n")


_NPTH = ('(pad "" np_thru_hole circle (at 0 0) (size 0.65 0.65) (drill 0.65)'
         ' (layers "*.Cu" "*.Mask"))')
_SMD = '(pad "1" smd rect (at 1 0) (size 0.6 1) (layers "F.Cu" "F.Paste" "F.Mask"))'
_PTH = '(pad "2" thru_hole circle (at 2 0) (size 1.6 1.6) (drill 1) (layers "*.Cu" "*.Mask"))'


def test_only_footprints_with_pegs_and_copper_are_named():
    board = ("(kicad_pcb\n" + _fp("J1", _SMD, _NPTH, _NPTH) + _fp("H1", _NPTH)
             + _fp("R1", _SMD, _SMD) + _fp("J2", _PTH, _NPTH) + _fp("J1", _SMD, _NPTH) + ")")
    assert own_npth_refs(board) == ["J1", "J2"]


def test_the_rule_names_one_footprint_on_both_sides():
    (block,) = own_npth_dru_rules(["J1"])
    assert block.startswith(f'(rule "{rule_name("J1")}"')
    assert f"(constraint hole_clearance (min {OWN_NPTH_MIN_MM:g}mm))" in block
    assert ("A.memberOfFootprint('J1') && B.memberOfFootprint('J1')"
            " && B.Pad_Type == 'NPTH, mechanical'") in block


def test_merge_keeps_the_users_rules_and_is_idempotent(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb\n" + _fp("J1", _SMD, _NPTH) + ")")
    dru = pcb.with_suffix(".kicad_dru")
    mine = '(version 1)\n(rule "mine"\n\t(constraint clearance (min 0.3mm)))'
    dru.write_text(mine)
    first = merge_own_npth_rules(pcb)
    assert first["action"] == "appended" and first["added"] == ["J1"]
    text = dru.read_text()
    assert text.startswith(mine + "\n") and text.count("(version 1)") == 1
    assert merge_own_npth_rules(pcb)["action"] == "kept_existing"
    assert dru.read_text() == text


def test_no_pegs_writes_nothing(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb\n" + _fp("R1", _SMD) + ")")
    assert merge_own_npth_rules(pcb) is None
    assert not pcb.with_suffix(".kicad_dru").exists()


def _hole_clearance(pcb, out) -> list:
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-error",
                    "-o", str(out), str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    return [v for v in json.loads(out.read_text())["violations"]
            if v["type"] == "hole_clearance"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_build_pcb_ships_the_rule_and_the_usb_c_pegs_pass(tmp_path):
    from kicad_mcp.authoring import build_pcb

    pcb = tmp_path / "b.kicad_pcb"
    res = build_pcb({"parts": [
        {"ref": "J1", "value": "USB_C", "footprint": _USB,
         "symbol": "Connector_Generic:Conn_01x02"}],
        "nets": [{"name": "GND", "nodes": [["J1", "A1"], ["J1", "A12"],
                                            ["J1", "B1"], ["J1", "B12"]]}]}, pcb)
    if res.get("skipped_parts"):
        pytest.skip(f"stock footprint not installed: {res['skipped_parts']}")
    assert res["own_npth_rules"]["refs"] == ["J1"]
    assert _hole_clearance(pcb, tmp_path / "with.json") == []

    # the control: the same board without the rule. Where this release reports
    # the pegs (10.0.9 does, 10.0.0 does not) they are the footprint's own.
    dru = pcb.with_suffix(".kicad_dru")
    dru.write_text("(version 1)\n")
    for v in _hole_clearance(pcb, tmp_path / "without.json"):
        assert all(" of J1" in i["description"] for i in v["items"]), v
