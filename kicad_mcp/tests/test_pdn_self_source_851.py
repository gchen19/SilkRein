"""#851: a rail is never graded from a load to itself.

On a buck the output rail sits behind the inductor, so no regulator pin is on it. The
output connector was then taken as the source of its own load: 0.0 mV whatever the
copper is, and within budget.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from silkrein.analysis.analysis import pdn_analyze
from silkrein.analysis.analysis.annotate import annotate
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.pdn import (
    analyze_all_power_rails,
    analyze_pdn,
    segment_currents,
)
from silkrein.analysis.analysis.pdn_ampacity import check_ampacity
from silkrein.analysis.analysis.regulator_outputs import own_inductor_pads
from silkrein.server import design_review_rows as rows
from silkrein.server import design_review_table as table

BUCK = (Path(__file__).resolve().parents[2]
        / "evals/fixtures/planted_defects/buck_5v_2a/project")
SINK = {"ref": "J2", "pad": "1", "current_a": 2}
FIVE = {"rail_voltages": {"VOUT": 5}}
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


@pytest.fixture
def thin_buck(tmp_path):
    """buck_5v_2a with every VOUT track cut from 0.8 to 0.2 mm."""
    project = tmp_path / "p"
    shutil.copytree(BUCK, project)
    pcb = project / "buck_5v.kicad_pcb"
    text, n = re.subn(
        r"\t\(segment.*?\n\t\)",
        lambda m: (m[0].replace("(width 0.8)", "(width 0.2)") if '"VOUT"' in m[0] else m[0]),
        pcb.read_text(), flags=re.DOTALL)
    assert n
    pcb.write_text(text)
    return pcb


@needs_kicad
def test_the_rail_behind_the_inductor_starts_at_the_inductor(thin_buck):
    got = analyze_all_power_rails(thin_buck, {"VOUT": [SINK]}, **FIVE)
    source = got["rails"][0]["source"]
    assert (source["ref"], source["pad"], source["auto_resolved"]) == ("L1", "2", True)
    assert got["worst"]["voltage_drop_mv"] == pytest.approx(178.8, abs=1)
    stated = analyze_pdn(thin_buck, {"net": "VOUT", "source": {"ref": "L1", "pad": "2"},
                                     "sinks": [SINK], "rail_voltage_v": 5})
    assert got["worst"]["voltage_drop_mv"] == stated["worst"]["voltage_drop_mv"]


@needs_kicad
def test_discovery_starts_there_too(thin_buck):
    got = analyze_all_power_rails(thin_buck, discover={
        "net_pattern": "VOUT", "total_current_a": 2, "include_refs": ["J2"]}, **FIVE)
    assert got["rails"][0]["source"]["ref"] == "L1"
    assert got["worst"]["voltage_drop_mv"] > 100


@needs_kicad
def test_the_review_row_can_fail_for_such_a_rail(thin_buck):
    def status(**given):
        return rows.pdn_drop(table.Review(None, thin_buck, inputs={"pdn_drop": {
            "currents": {"VOUT": [SINK]}, **FIVE, **given}}))
    assert status()["worst_drop"]["voltage_drop_mv"] > 100
    assert status(max_drop_pct=3)["status"] == "findings"       # 179 mV of 150


@pytest.mark.parametrize("coupled", [False, True])
def test_a_sink_that_is_its_source_is_not_judged(coupled):
    got = analyze_pdn(BUCK / "buck_5v.kicad_pcb", {
        "net": "VOUT", "source": {"ref": "J2", "pad": "1"}, "sinks": [SINK],
        "rail_voltage_v": 5}, coupled=coupled)
    assert got["ok"]
    assert got["all_within_budget"] is None
    assert got["worst"] is None
    assert got["paths"][0]["within_budget"] is None
    assert "J2.1 is the source" in got["not_checked"][0]["why"]
    assert got["not_checked"][0]["why"] in got["warnings"]


def test_beside_a_judged_sink_it_neither_passes_nor_hides_a_failure():
    def run(pct):
        return analyze_pdn(BUCK / "buck_5v.kicad_pcb", {
            "net": "VOUT", "source": {"ref": "L1", "pad": "2"}, "max_drop_pct": pct,
            "sinks": [SINK, {"ref": "L1", "pad": "2", "current_a": 1}], "rail_voltage_v": 5})
    assert run(5)["all_within_budget"] is None
    assert run(5)["worst"]["ref"] == "J2"
    assert run(1e-4)["all_within_budget"] is False


def _no_source_but_the_load(monkeypatch):
    monkeypatch.setattr(pdn_analyze, "own_inductor_pads", lambda *_a: [])


@needs_kicad
def test_a_connector_that_is_the_load_is_never_picked_as_source(monkeypatch):
    _no_source_but_the_load(monkeypatch)
    pcb = BUCK / "buck_5v.kicad_pcb"
    got = analyze_all_power_rails(pcb, {"VOUT": [SINK]}, **FIVE)
    assert got["all_within_budget"] is False and got["worst"] is None
    assert got["rails"][0]["ok"] is False
    assert "J2.1" in got["rails"][0]["error"] and "nothing was measured" in got["rails"][0]["error"]
    row = rows.pdn_drop(table.Review(None, pcb, inputs={"pdn_drop": {
        "currents": {"VOUT": [SINK]}, **FIVE}}))
    assert row["status"] == "not_assessed"


@needs_kicad
def test_an_unjudged_rail_is_null_in_the_batch_and_a_gap_in_the_review(monkeypatch):
    monkeypatch.setattr(pdn_analyze, "_auto_resolve_source", lambda *_a: ("J2", "1"))
    pcb = BUCK / "buck_5v.kicad_pcb"
    got = analyze_all_power_rails(pcb, {"VOUT": [SINK]}, **FIVE)
    assert got["all_within_budget"] is None
    assert got["not_checked"] == [
        {"net": "VOUT", "why": got["rails"][0]["not_checked"][0]["why"]}]
    row = rows.pdn_drop(table.Review(None, pcb, inputs={"pdn_drop": {
        "currents": {"VOUT": [SINK]}, **FIVE}}))
    assert row["status"] == "not_assessed"
    assert "is the source" in row["reason"]


def test_ampacity_does_not_pass_a_load_that_is_its_own_source():
    load = {"source": {"ref": "J2", "pad": "1"}, "sinks": [SINK]}
    pcb = BUCK / "buck_5v.kicad_pcb"
    assert segment_currents(pcb, {"net": "VOUT", **load})["excluded_sinks"]
    assert check_ampacity(pcb, loads={"VOUT": load})["all_within_budget"] is None


# --- which rail an inductor belongs to -----------------------------------------------

def _graph(**nets) -> NetGraph:
    """``net="U1.1:VIN L1.2"``"""
    nodes = {n: [{"ref": x.split(".")[0], "pin": x.split(".")[1].split(":")[0],
                  "pinfunction": [*x.split(":"), None][1], "pintype": None}
                 for x in text.split()] for n, text in nets.items()}
    refs = {x["ref"] for ns in nodes.values() for x in ns}
    g = NetGraph.from_describe({
        "components": [{"ref": r, "value": r, "properties": {}} for r in refs],
        "nets": [{"name": n, "code": i, "nodes": ns} for i, (n, ns) in enumerate(nodes.items())]})
    annotate(g)
    return g


def test_a_buck_makes_the_rail_behind_its_inductor():
    g = _graph(VIN="U1.1:VIN J1.1", SW="U1.2:SW L1.1 D1.1", VOUT="L1.2 C1.1", GND="D1.2 C1.2")
    assert own_inductor_pads(g, "U1") == [("L1", "2", "VOUT")]


@pytest.mark.parametrize("nets", [
    {"VBAT": "U1.1:VIN L1.1 J1.1", "SW": "L1.2 U1.2:SW", "V5": "U1.3:VOUT"},
    # the chip's supply is filtered, so its VIN pin is not on the inductor's net
    {"VBAT": "R1.1 L1.1 J1.1", "VF": "R1.2 U1.1:VIN", "SW": "L1.2 U1.2:SW", "V5": "U1.3:VOUT"},
    {"VBAT": "R1.1 L1.1 J1.1", "VF": "R1.2 U1.1:VIN", "SW": "L1.2 U1.2:SW D1.2", "V5": "D1.1"},
    {"VIN": "U1.1:VIN", "A": "U1.2:SW1 L1.1", "B": "U1.4:SW2 L1.2", "V5": "U1.3:VOUT"},
], ids=["boost", "boost_filtered_vin", "boost_with_diode", "buck_boost"])
def test_the_inductor_of_another_topology_makes_no_rail(nets):
    assert own_inductor_pads(_graph(**nets), "U1") == []
