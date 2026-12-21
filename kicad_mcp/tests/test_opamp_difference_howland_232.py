"""#232 — opamp_difference must not read a Howland current pump as a diff amp.

A Howland pump is the 4-resistor difference amp with one change: the +IN leg R4
returns to the op-amp's own OUT (positive feedback) instead of to GND/REF. With
the load off-sheet its +IN node is exactly {R3, R4, U1.+IN}, so the recognizer
claimed all four resistors and the nets INV / IOUT / VOA, then wired R4 as an
ordinary +IN leg and left the claimed VOA open at R4.2 — the netlist check
refused the build. Whether a later stage happened to label R4.2 depended on
placement, so current main builds it by luck. The recognizer now declines a +IN
leg that ends on OUT; the corpus difference amp still engages
(``test_sch_gd_opamp_difference``).
"""
from __future__ import annotations

import shutil

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.verification import golden
from tests.test_sch_gd_opamp_difference import _ctx, _lib_present


def _part(ref, symbol, value, at, footprint="0402", **extra):
    return {"ref": ref, "symbol": symbol, "value": value, "footprint": footprint,
            "subsystem": "analog", "sheet": "main", "at_mm": list(at), **extra}


def _howland_spec() -> dict:
    """``design/motif_gap_review/howland_current_pump/spec_offsheet_load.json``
    (purposes dropped): R1 VIN_N->INV, R2 INV->VOA, R3 VIN_P->IOUT, R4 VOA->IOUT."""
    return {
        "parts": [
            _part("R1", "Device:R", "10k", (100, 80), rotation_deg=90.0),
            _part("R2", "Device:R", "10k", (120, 65), rotation_deg=90.0),
            _part("R3", "Device:R", "10k", (100, 92), rotation_deg=90.0),
            _part("R4", "Device:R", "10k", (120, 105), rotation_deg=90.0),
            _part("U1", "Amplifier_Operational:OPA197xD", "OPA197x", (120, 85),
                  "SOIC-8"),
            _part("Cvp", "Device:C", "100nF", (150, 80), role="decoupling"),
            _part("Cvn", "Device:C", "100nF", (150, 92), role="decoupling"),
        ],
        "nets": [
            {"name": "VIN_N", "nodes": [["R1", "1"]]},
            {"name": "VIN_P", "nodes": [["R3", "1"]]},
            {"name": "INV", "nodes": [["R1", "2"], ["R2", "1"], ["U1", "2"]]},
            {"name": "VOA", "nodes": [["U1", "6"], ["R2", "2"], ["R4", "2"]]},
            {"name": "IOUT", "nodes": [["R3", "2"], ["R4", "1"], ["U1", "3"]]},
            {"name": "GND", "nodes": [["Cvp", "2"], ["Cvn", "2"]]},
            {"name": "+12V", "nodes": [["U1", "7"], ["Cvp", "1"]]},
            {"name": "-12V", "nodes": [["U1", "4"], ["Cvn", "1"]]},
        ],
    }


pytestmark = pytest.mark.skipif(
    not _lib_present(), reason="KiCad Amplifier_Operational library not installed")


def test_howland_is_declined_and_the_diff_amp_still_fires():
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_difference import (
        OpampDifferencePrimitive,
        detect_difference_matches,
    )
    assert OpampDifferencePrimitive().detect(_ctx(_howland_spec())) == []
    # instrumentation_amp reuses the same detector
    assert detect_difference_matches(_ctx(_howland_spec())) == []
    # control: the corpus difference amp (R4 to GND) still matches
    assert len(OpampDifferencePrimitive().detect(
        _ctx(golden.load_spec("opamp_difference")))) == 1


def test_a_reference_leg_on_out_is_declined_too():
    """With R3 on GND the old code picked R3 as the reference and R4 (to OUT)
    as the +IN signal leg; either way a +IN leg on OUT is not a diff amp."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.opamp_difference import (
        OpampDifferencePrimitive,
    )
    spec = _howland_spec()
    spec["nets"] = [n for n in spec["nets"] if n["name"] != "VIN_P"]
    for n in spec["nets"]:
        if n["name"] == "GND":
            n["nodes"].append(["R3", "1"])
    assert OpampDifferencePrimitive().detect(_ctx(spec)) == []


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_howland_offsheet_load_builds_at_defaults(tmp_path):
    r = build_project(_howland_spec(), tmp_path, project_name="howland")
    assert r["ok"] is True
    assert r["netlist_partition"]["checked"] is True
    assert r["netlist_partition"]["ok"] is True
    engaged = (r.get("layer2") or {}).get("engaged") or []
    assert not any(e.get("template") == "opamp_difference" for e in engaged), engaged
