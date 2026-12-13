"""SR-1863 — a multi-sheet build decided each PWR_FLAG on one sheet's slice of the net.

Every sub-sheet is its own sch_gd run on the parts that live on it, and
``classify_pwr_flag_nets`` asked that slice whether the net was driven. A net
whose driver is on another sheet therefore looked undriven on every sheet that
only consumes it, and got a PWR_FLAG there. A PWR_FLAG is a power OUTPUT, so
against the real driver KiCad reports ``pin_to_pin`` (an error by default).

Measured on this fixture before the fix — two errors, one per mechanism:

* ``CLK`` — driven by U2's output on ``src``, read by U3's input on ``dst``.
  ``dst`` saw an input-only net (the SR-1651 branch) and flagged it.
* ``+3V3`` — the regulator is on ``src``; ``dst`` holds only ``power_in`` pins,
  and ``dst`` sorts first, so the rail-name election made it the flag owner.

On the SR-1810 bench this was QSPI_SCLK / RUN / SWCLK and +3V3 on a sheet-split
rp2040_min; the agents worked around it with ``pwr_flag: false`` per net.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch import hierarchy

_INV = {"value": "74LVC1G04", "symbol": "74xGxx:74LVC1G04",
        "footprint": "Package_TO_SOT_SMD:SOT-23-5"}

SPEC = {
    "parts": [
        {"ref": "U1", "value": "AMS1117-3.3", "symbol": "Regulator_Linear:AMS1117-3.3",
         "footprint": "Package_TO_SOT_SMD:SOT-223-3_TabPin2", "sheet": "src"},
        {"ref": "C1", "value": "10uF", "footprint": "0603", "sheet": "src"},
        {"ref": "U2", **_INV, "sheet": "src"},
        {"ref": "R1", "value": "10k", "footprint": "0603", "sheet": "src"},
        {"ref": "U3", **_INV, "sheet": "dst"},
        {"ref": "C2", "value": "100nF", "footprint": "0603", "sheet": "dst"},
        {"ref": "R2", "value": "1k", "footprint": "0603", "sheet": "dst"},
        {"ref": "D1", "value": "LED", "symbol": "Device:LED",
         "footprint": "LED_SMD:LED_0603_1608Metric", "sheet": "dst"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"], ["C1", "1"]]},
        {"name": "+3V3", "nodes": [["U1", "2"], ["U2", "5"], ["R1", "1"],
                                   ["U3", "5"], ["C2", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["U2", "3"],
                                  ["U3", "3"], ["C2", "2"], ["D1", "1"]]},
        {"name": "SIG_IN", "nodes": [["R1", "2"], ["U2", "2"]]},
        {"name": "CLK", "nodes": [["U2", "4"], ["U3", "2"]]},
        {"name": "LED_DRV", "nodes": [["U3", "4"], ["R2", "1"]]},
        {"name": "LED_A", "nodes": [["R2", "2"], ["D1", "2"]]},
    ],
}


def _overrides(spec):
    circuit = pcb_writer.parse_spec(spec, strict=False)
    part_sheet = {p.ref: p.sheet for p in circuit.parts}
    return hierarchy._cross_sheet_pwr_flag_overrides(circuit, part_sheet, {})


def test_a_net_driven_on_another_sheet_is_flagged_on_no_sheet():
    got = _overrides(SPEC)
    assert got["dst"]["CLK"] is False and got["src"]["CLK"] is False
    assert got["dst"]["+3V3"] is False and got["src"]["+3V3"] is False


def test_nets_the_old_machinery_already_handles_are_left_alone():
    got = _overrides(SPEC)
    named = {n for flags in got.values() for n in flags}
    # GND: undriven and drawn with power symbols — ``power_flag_owner`` elects.
    # VIN / SIG_IN / LED_*: one sheet each, so the slice is the whole net.
    assert named == {"CLK", "+3V3"}


def _two_sheet_rail(**net_keys):
    """An externally-fed rail (not a rail NAME, so it is label-drawn) feeding a
    ``power_in`` pin on each of two sheets, with no ``power_out`` anywhere."""
    return {
        "parts": [{"ref": "U2", **_INV, "sheet": "a"}, {"ref": "U3", **_INV, "sheet": "b"},
                  {"ref": "R1", "value": "1k", "footprint": "0603", "sheet": "a"},
                  {"ref": "R2", "value": "1k", "footprint": "0603", "sheet": "b"}],
        "nets": [
            {"name": "VFEED", "nodes": [["U2", "5"], ["U3", "5"]], **net_keys},
            {"name": "GND", "nodes": [["U2", "3"], ["U3", "3"]]},
            {"name": "A", "nodes": [["R1", "1"], ["U2", "2"]]},
            {"name": "B", "nodes": [["R2", "1"], ["U3", "2"]]},
        ],
    }


@pytest.mark.parametrize("net_keys", [{}, {"pwr_flag": True}, {"driven_external": True}])
def test_an_undriven_cross_sheet_net_gets_its_flag_on_exactly_one_sheet(net_keys):
    """Both sheets used to flag it: two power outputs on one net."""
    got = _overrides(_two_sheet_rail(**net_keys))
    assert {s: flags.get("VFEED") for s, flags in got.items()} == {"a": True, "b": False}


def test_an_authors_suppression_is_not_overridden():
    assert _overrides(_two_sheet_rail(pwr_flag=False)) == {}


_KICAD_CLI = shutil.which("kicad-cli")


@pytest.mark.skipif(_KICAD_CLI is None, reason="kicad-cli not on PATH")
def test_the_sheet_split_build_is_erc_clean(tmp_path):
    res = build_project(SPEC, tmp_path, project_name="s1863")
    root = Path(res["files"]["sch"])
    flagged = {}
    for sheet in sorted(root.parent.glob("*.kicad_sch")):
        text = sheet.read_text()
        flagged[sheet.stem] = len(re.findall(r'\(lib_id "power:PWR_FLAG"\)', text))
        assert "#PWR_flag_+3V3" not in text, sheet.name
    # VIN on src (no source in the schematic), GND on its elected sheet.
    assert flagged == {"dst": 1, "s1863": 0, "src": 1}

    report = tmp_path / "erc.json"
    subprocess.run([_KICAD_CLI, "sch", "erc", "--format", "json", "--severity-all",
                    "-o", str(report), str(root)], check=False, capture_output=True)
    errors = [(s.get("path"), v["type"], [i.get("description") for i in v.get("items", [])])
              for s in json.loads(report.read_text()).get("sheets", [])
              for v in s.get("violations", []) if v["severity"] == "error"]
    assert errors == []
