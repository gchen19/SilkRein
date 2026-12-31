"""#366 — a unit of a package that the spec wires no pin of is left out of the sheet, and told."""
from __future__ import annotations

import json

import pytest
from silkrein.authoring.authoring import project_builder
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout import draw
from silkrein.schematic.authoring.rule_layout.connectivity import netcheck

from tests._circuits_366 import written


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Regulator_Linear:MCP1700x-330xxTT" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _drawn(spec):
    result = draw(spec)
    assert result.drawing is not None, result.report.declined
    assert netcheck(result.drawing) == set()
    return result.drawing, result.report


ONE_GATE = written("""
U1 | LM358 | Amplifier_Operational:LM358 | Package_SO:SOIC-8_3.9x4.9mm_P1.27mm
R1 | 10k
R2 | 10k
J1 | IN | x2
J2 | OUT | x2
""", """
GND: J1.2 J2.2 R2.2
IN: J1.1 U1.3
FB: U1.2 R1.1 R2.1
OUT: U1.1 R1.2 J2.1
""")


def test_a_unit_without_a_wired_pin_is_left_out_and_told(tmp_path):
    d, report = _drawn(ONE_GATE)
    assert {q.num for q in d.pins("U1")} == {"1", "2", "3"}
    assert {u: set(pads) for u, pads in report.left_out["U1"].items()} == {
        "B": {"5", "6", "7"}, "C": {"4", "8"}}
    r = project_builder.build_project(ONE_GATE, tmp_path, project_name="p",
                                      strict_supply_pins=False)   # #854: the supply is open
    block = r["sheet_layout"]
    assert block["drawn_by"] == "rule", block
    assert set(block["units_left_out"]["U1"]) == {"B", "C"}
    assert any("[ B, C ]" in w and "not on the sheet" in w for w in r["warnings"]), r["warnings"]
    assert any("missing_power_pin" in w for w in r["warnings"])


def test_a_wired_supply_unit_is_drawn():
    spec = json.loads(json.dumps(ONE_GATE))
    spec["nets"][0]["nodes"].append(["U1", "4"])
    spec["nets"].append({"name": "+5V", "nodes": [["U1", "8"]]})
    d, report = _drawn(spec)
    assert {q.num for q in d.pins("U1")} == {"1", "2", "3", "4", "8"}
    assert set(report.left_out["U1"]) == {"B"}


def test_a_package_drawn_gate_by_gate_leaves_out_the_same_units():
    spec = json.loads(json.dumps(ONE_GATE))
    spec["nets"][2]["nodes"].append(["U1", "6"])
    spec["nets"][3]["nodes"][0] = ["U1", "7"]
    spec["nets"].append({"name": "MID", "nodes": [["U1", "1"], ["U1", "5"]]})
    d, report = _drawn(spec)
    assert {"U1A", "U1B"} <= d.parts.keys()
    assert {u: set(pads) for u, pads in report.left_out["U1"].items()} == {"C": {"4", "8"}}


def _listing(*units):
    """The circuit of one gate with these units of ``U1`` as entries of their own."""
    spec = json.loads(json.dumps(ONE_GATE))
    chip = spec["parts"].pop(0)
    spec["parts"] = [{**chip, "unit": u} for u in units] + spec["parts"]
    return spec


@pytest.mark.parametrize(("units", "drawn", "left"), [
    ((1, 2), {"1", "2", "3", "5", "6", "7"}, {"C"}),
    ((1, 3), {"1", "2", "3", "4", "8"}, {"B"}),
    ((3,), {"1", "2", "3", "4", "8"}, {"B"}),
])
def test_a_unit_the_spec_lists_is_drawn(units, drawn, left):
    d, report = _drawn(_listing(*units))
    chip = [r for r, p in d.parts.items() if p.ref == "U1"]
    assert {q.num for r in chip for q in d.pins(r)} == drawn
    assert set(report.left_out["U1"]) == left


def test_a_listed_unit_reaches_the_sheet_of_a_build(tmp_path):
    r = project_builder.build_project(_listing(1, 2, 3), tmp_path, project_name="p",
                                      strict_supply_pins=False)   # #854: the supply is open
    assert r["sheet_layout"]["drawn_by"] == "rule", r["sheet_layout"]
    assert not r["sheet_layout"].get("units_left_out")
