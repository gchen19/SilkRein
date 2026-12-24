"""#671 — an input pin is not a regulator's output because of its name.

``annotate`` tagged every regulator pin named like an output ``power_out``, a
pin typed ``input`` included. The pin-voltage check leaves outputs out, so 12 V
on the TPS25810's ``CHG`` input (absolute maximum 7 V) passed.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.analysis import NetGraph, annotate, build_power_tree
from kicad_mcp.analysis.pin_voltage import build_pin_voltage_overlay, check_pin_voltage_tolerance

REPO = Path(__file__).resolve().parents[2]
TABLES = Path(__file__).parent / "data" / "pin_limits"


def _graph(value: str, nets: dict[str, list[str]]) -> NetGraph:
    """``nets``: name -> ["U1.3 EN input", ...]; U1 is the part ``value``."""
    rows, refs = [], set()
    for i, (name, nodes) in enumerate(nets.items()):
        split = [n.replace(".", " ", 1).split() for n in nodes]
        refs.update(r for r, *_ in split)
        rows.append({"code": str(i), "name": name, "nodes": [
            {"ref": r, "pin": p, "pinfunction": f"{f}_{p}", "pintype": t}
            for r, p, f, t in split]})
    g = NetGraph.from_describe({"components": [
        {"ref": r, "value": value if r == "U1" else r, "lib_id": "Lib:X", "description": ""}
        for r in sorted(refs)], "nets": rows})
    annotate(g)
    return g


def _tps25810(rail: str, chg_type: str = "input") -> NetGraph:
    return _graph("TPS25810", {
        "+5V": ["U1.2 IN1 power_in"], "GND": ["U1.9 REF_RTN input"],
        "VBUS": ["U1.14 OUT power_in", "U1.15 OUT power_in"],
        rail: ["U1.7 CHG " + chg_type, "J1.1 Pin_1 passive"]})


def _check(g: NetGraph) -> dict:
    return check_pin_voltage_tolerance(g, build_pin_voltage_overlay(g, pin_limits_dir=TABLES))


# "unspecified" is what symbols converted from vendor CAD often carry
@pytest.mark.parametrize("chg_type", ["input", "unspecified", "passive", "power_in"])
def test_12v_on_chg_is_a_violation(chg_type):
    g = _tps25810("+12V", chg_type)
    assert g.pin_function("U1", "7") != "power_out"     # why it used to pass
    got = _check(g)
    assert [(v["pin"], v["v_max_allowed"], v["driving_v"], v["overlay_source"])
            for v in got["violations"]] == [("7", 7, 12.0, "datasheet")]


def test_a_rated_level_on_chg_is_clean():
    got = _check(_tps25810("+3V3"))
    assert (got["violation_count"], got["warning_count"]) == (0, 0)


def test_the_outputs_typed_power_in_are_still_outputs():
    tree = build_power_tree(_tps25810("+3V3"))
    assert [r["output_rails"] for r in tree["regulators"]] == [["VBUS"]]


@pytest.mark.parametrize("name", ["VOUT", "OUT", "VO"])
def test_an_input_typed_sense_pin_behind_its_own_inductor_is_the_output(name):
    """KiCad types the sense pin of many bucks ``input`` (LM5165X VOUT, TPS62912
    VO); the inductor from the part's SW pin shows whose rail it is on."""
    g = _graph("TPS62912", {
        "+12V": ["U1.1 VIN power_in"], "SW_NODE": ["U1.2 SW power_out", "L1.1 1 passive"],
        "+3V3": [f"U1.3 {name} input", "L1.2 2 passive"], "GND": ["U1.4 GND power_in"]})
    assert g.pin_function("U1", "3") == "power_out"
    assert g.pin_tags["U1", "3"].sources["function"] == "regulator_output:own_inductor"


def test_an_input_typed_pin_beside_an_output_pin_is_the_output():
    g = _graph("TPS73633", {"+12V": ["U1.1 IN power_in"],
                             "+3V3": ["U1.2 OUT power_out", "U1.3 VOUT input"]})
    assert g.pin_tags["U1", "3"].sources["function"] == "regulator_output:output_pin_on_net"


@pytest.mark.parametrize("extra", [
    {"+3V3": ["U1.3 VOUT input", "J1.1 Pin_1 passive"]},
    # another part's inductor is no evidence for this one
    {"SW_NODE": ["U2.2 SW power_out", "L1.1 1 passive"],
     "+3V3": ["U1.3 VOUT input", "L1.2 2 passive"]},
])
def test_an_input_typed_pin_with_no_evidence_stays_an_input(extra):
    g = _graph("TPS62912", {"+12V": ["U1.1 VIN power_in"], **extra})
    assert g.pin_function("U1", "3") == "power_in"


def test_a_pin_left_out_because_of_its_class_is_counted_and_named():
    got = _check(_tps25810("+12V"))
    assert got["skipped_by_class_count"] == len(got["skipped_by_class"]) == 2
    assert got["skipped_by_class"] == [
        {"ref": "U1", "pin": p, "net": "VBUS", "kind": "power_out",
         "v_max": 5.5, "driving_v": 5.0} for p in ("14", "15")]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_solar_charger_keeps_its_outputs_and_checks_chg():
    from kicad_mcp.server import check_pin_voltage_tolerance_tool
    got = check_pin_voltage_tolerance_tool(
        str(REPO / "solar_charger" / "solar_charger.kicad_pro"), pin_limits_dir=str(TABLES))
    outputs = {(s["ref"], s["pin"]) for s in got["skipped_by_class"] if s["kind"] == "power_out"}
    assert {("U2", "9"), ("U3", "9"), ("U4", "5"), ("U5", "14"), ("U5", "15"),
            ("U7", "6")} <= outputs
    assert ("U5", "7") not in outputs
    assert got["violations"] == []
