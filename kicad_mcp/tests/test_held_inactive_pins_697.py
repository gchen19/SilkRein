"""#697 — an enable or reset pin whose only pull holds it inactive.

``enable_tree`` counted any pull as "hardware-enabled", so an LDO with EN pulled to
GND and an MCU with NRST pulled to GND passed the floating-pin check and got a boot
order. Now the pull is compared with the pin's active level, read from its name or
the part; a level neither tells is undecided. Hand-written netlists, no KiCad.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.analysis.analysis import (
    NetGraph,
    annotate,
    build_enable_tree,
    build_power_tree,
    check_floating_control_pins,
    check_power_cycles,
    derive_boot_sequence,
    render_enable_tree,
    verify_boot_sequence,
)
from silkrein.analysis.analysis.control_level import control_level
from silkrein.analysis.analysis.fmea import _Context
from silkrein.analysis.analysis.held_pins import BUCKETS
from silkrein.server import verify_summary as vs

from tests.test_verify_bring_up_402 import _described

PARTS = {"U1": ("STM32F103C8Tx", "MCU:STM32"), "U2": ("TPS73633", "Regulator_Linear:TPS73633"),
         "R1": ("100k", "Device:R"), "R2": ("10k", "Device:R")}


def _board(en=("R1.1 ~ passive",), nrst=("R2.1 ~ passive",), *, r1="GND", r2="GND",
           en_pin="EN", parts=None, **extra) -> dict:
    """An LDO feeding an MCU; ``r1`` / ``r2`` are the rails the EN / NRST pulls go to."""
    nets = {"+5V": ["U2.1 IN power_in"], "+3V3": ["U2.5 OUT power_out", "U1.1 VDD power_in"],
            "GND": ["U2.2 GND power_in", "U1.2 VSS power_in"],
            "LDO_EN": [f"U2.3 {en_pin} input", *en], "MCU_RST": ["U1.7 NRST input", *nrst]}
    for net, nodes in extra.items():
        nets[net] = nets.get(net, []) + nodes
    for rail, pull in ((r1, "R1.2 ~ passive"), (r2, "R2.2 ~ passive")):
        if rail:
            nets[rail].append(pull)
    return _described({**PARTS, **(parts or {})}, nets)


def _run(described: dict):
    graph = NetGraph.from_describe(described)
    annotate(graph)
    causality = build_power_tree(graph)["causality"]
    tree = build_enable_tree(graph, causality=causality)
    return graph, causality, tree


def _where(tree: dict, ref: str) -> list[str]:
    return [k for k in ("active_edges", "hw_enabled", "rail_tied", "floating", *BUCKETS)
            if any(r["target"] == ref for r in tree[k])]


# --- the reported board -----------------------------------------------------------------

def test_the_reported_board_has_two_findings_and_no_boot_order():
    graph, causality, tree = _run(_board())
    assert _where(tree, "U1") == _where(tree, "U2") == ["held_inactive"]
    rep = check_floating_control_pins(graph, enable_tree_result=tree)
    assert rep["violation_count"] == 2
    assert {(v["ref"], v["kind"], v["severity"], v["held_by"]) for v in rep["violations"]} == {
        ("U1", "held_inactive", "error", "R2 to GND"),
        ("U2", "held_inactive", "error", "R1 to GND")}
    seq = derive_boot_sequence(graph, causality)
    assert (seq["ok"], seq["steps"]) == (False, [])
    assert {b["ref"] for b in seq["blocked_by"]} == {"U1", "U2"}
    assert "U2 pin 3 (EN) is held low" in seq["reason"]
    assert "held low: inactive!" in render_enable_tree(tree)


def test_a_proposed_order_for_it_is_refused():
    order = [{"step": 1, "nodes": ["+5V"]}, {"step": 2, "nodes": ["U2"]},
             {"step": 3, "nodes": ["+3V3"]}, {"step": 4, "nodes": ["U1"]}]
    graph, causality, _ = _run(_board(r1="+5V", r2="+3V3"))
    assert verify_boot_sequence(graph, causality, order)["ok"]
    graph, causality, _ = _run(_board())
    got = verify_boot_sequence(graph, causality, order)
    assert not got["ok"]
    assert {v["node"] for v in got["violations"]} == {"U1", "U2"}


def test_verify_reports_it_in_both_checks():
    checks = vs.bring_up(Path("x"), lambda _p: _board())["checks"]
    assert checks["floating_control_pins"]["findings"] == 2
    boot = checks["boot_sequence"]
    assert (boot["status"], boot["findings"], boot["derivable"]) == ("findings", 2, False)


def test_the_right_pulls_are_still_hardware_enabled():
    graph, causality, tree = _run(_board(r1="+5V", r2="+3V3"))
    assert _where(tree, "U1") == _where(tree, "U2") == ["hw_enabled"]
    assert check_floating_control_pins(graph, enable_tree_result=tree)["violation_count"] == 0
    seq = derive_boot_sequence(graph, causality)
    assert seq["ok"] and seq["blocked_by"] == seq["undecided"] == seq["waits_for_driver"] == []
    checks = vs.bring_up(Path("x"), lambda _p: _board(r1="+5V", r2="+3V3"))["checks"]
    assert checks["boot_sequence"]["status"] == "no_findings"


# --- the active level -------------------------------------------------------------------

@pytest.mark.parametrize("name, run", [
    ("EN", "high"), ("EN_7", "high"), ("ON", "high"), ("CHG_EN", "high"),
    ("!EN", "low"), ("~{EN}", "low"), ("EN_N", "low"), ("EN#", "low"), ("/EN", "low"),
    ("nEN", "low"), ("~{CE}", "low"), ("~{CE}_4", "low"),
    ("NRST", "high"), ("RESET_N", "high"), ("~{RESET}", "high"), ("nRESET", "high"),
    ("RSTN", "high"), ("~{RESETB}", "high"), ("~{SHDN}", "high"), ("!SHDN", "high"),
    # Both polarities exist under these names, so the name alone decides nothing.
    ("RESET", None), ("RST", None), ("POR", None), ("CE", None), ("SHDN", None),
    ("PS", None), ("ENN", None), (None, None),
])
def test_the_level_a_name_gives(name, run):
    got = control_level(name, {"value": "XYZ123"})
    assert (got.run, got.basis) == (run, "name" if run else None)


@pytest.mark.parametrize("value, name, run", [
    ("BQ24074", "CE", "low"), ("BQ25622", "CE", "low"), ("BQ24610", "CE", "high"),
    ("BQ24999", "CE", None), ("ATMEGA328P", "RESET", "high"), ("AT89S52", "RST", "low"),
    ("ESP-WROOM-02", "RST", "high"), ("8086", "RESET", None),
])
def test_the_level_a_part_gives(value, name, run):
    assert control_level(name, {"value": value}).run == run
    assert control_level(name, {"value": "?", "lib_id": f"Lib:{value}"}).run == run


@pytest.mark.parametrize("name, rail, where", [
    ("!EN", "+5V", ["held_inactive"]), ("!EN", "GND", ["hw_enabled"]),
    ("!SHDN", "GND", ["held_inactive"]), ("SHDN", "GND", ["undecided"]),
    ("CE", "+5V", ["undecided"]),
    # Spellings the pin annotation does not tag at all.
    ("~{SHDN}", "GND", ["held_inactive"]), ("~{EN}", "+5V", ["held_inactive"]),
    ("RESET_N", "GND", ["held_inactive"]), ("RESET_N", "+5V", []),
])
def test_pull_direction_against_active_level(name, rail, where):
    _, _, tree = _run(_board(r1=rail, r2="+3V3", en_pin=name))
    assert _where(tree, "U2") == where


def test_an_undecided_level_is_listed_and_not_passed():
    described = _board(r2="+3V3", en_pin="CE")
    graph, causality, tree = _run(described)
    rep = check_floating_control_pins(graph, enable_tree_result=tree)
    assert (rep["violation_count"], rep["undecided_count"]) == (0, 1)
    assert rep["undecided"][0]["ref"] == "U2"
    seq = derive_boot_sequence(graph, causality)
    assert seq["ok"] and [r["ref"] for r in seq["undecided"]] == ["U2"]
    assert verify_boot_sequence(graph, causality, [])["warnings"][0]["undecided"]
    checks = vs.bring_up(Path("x"), lambda _p: described)["checks"]
    for name in ("floating_control_pins", "boot_sequence"):
        assert checks[name]["status"] == "partly_assessed"
        assert checks[name]["undecided_pins"] == ["U2.3 CE"]
    assert "active level undecided" in render_enable_tree(tree)


# --- what can still move the pin ----------------------------------------------------------

def _en(described: dict) -> tuple[list[str], dict, object]:
    graph, causality, tree = _run(described)
    return _where(tree, "U2"), tree, derive_boot_sequence(graph, causality)


def test_a_gpio_behind_a_series_resistor_is_a_driver():
    where, tree, seq = _en(_board(
        ("R1.1 ~ passive", "R3.1 ~ passive"), r2="+3V3",
        parts={"R3": ("1k", "Device:R"), "U3": ("SUPERVISOR", "X:S")},
        PWR_ON=["R3.2 ~ passive", "U3.1 Q output"]))
    assert where == ["waits_for_driver"]
    (row,) = tree["waits_for_driver"]
    assert row["confirmed"] and row["possible_drivers"][0]["ref"] == "U3"
    step = {n: s["step"] for s in seq["steps"] for n in s["nodes"]}
    assert seq["ok"] and step["U3"] < step["U2"]


@pytest.mark.parametrize("ref, lib, far, where", [
    ("SW1", "Switch:SW_Push", "+5V", "waits_for_driver"),
    ("SW1", "Switch:SW_Push", "GND", "held_inactive"),       # it only pulls low as well
    ("D1", "Device:D_Zener", "GND", "held_inactive"),
    ("J1", "Connector:Conn_01x02", "+5V", "waits_for_driver"),
    ("C1", "Device:C", "GND", "held_inactive"),
    ("TP1", "Connector:TestPoint", None, "held_inactive"),
])
def test_what_counts_as_something_that_can_move_it(ref, lib, far, where):
    extra = {far: [f"{ref}.2 ~ passive"]} if far else {}
    described = _board(("R1.1 ~ passive", f"{ref}.1 ~ passive"), r2="+3V3",
                       parts={ref: ("X", lib)}, **extra)
    got, tree, _ = _en(described)
    assert got == [where]
    if where == "waits_for_driver":
        assert tree[where][0]["confirmed"] is False
        status = vs.bring_up(Path("x"), lambda _p: described)["checks"]
        assert status["boot_sequence"]["status"] == "partly_assessed"


def test_a_debug_header_does_not_excuse_a_reset_pulled_low():
    _, _, tree = _run(_board(nrst=("R2.1 ~ passive", "J1.3 ~ passive"), r1="+5V",
                             parts={"J1": ("SWD", "Connector:Conn_01x04")},
                             SWDIO=["J1.1 ~ passive", "U1.8 PA13 bidirectional"]))
    assert _where(tree, "U1") == ["held_inactive"]


def test_a_divider_and_a_dnp_pull_up():
    both = ("R1.1 ~ passive", "R3.1 ~ passive")
    divider = _board(both, r2="+3V3", parts={"R3": ("1M", "Device:R")}, **{
        "+5V": ["R3.2 ~ passive"]})
    assert _en(divider)[0] == ["hw_enabled"]
    unfitted = _board(both, r2="+3V3", parts={"R3": ("DNP", "Device:R")}, **{
        "+5V": ["R3.2 ~ passive"]})
    where, tree, _ = _en(unfitted)
    assert where == ["held_inactive"]
    assert tree["held_inactive"][0]["held_by"] == "R1 to GND"


# --- ties, supervisors, chargers, cycles ----------------------------------------------------

@pytest.mark.parametrize("name, rail, where", [
    ("EN", "GND", ["held_inactive"]), ("EN", "+5V", ["rail_tied"]),
    ("!EN", "GND", ["rail_tied"]), ("!EN", "+5V", ["held_inactive"]),
    ("CE", "GND", ["undecided"]), ("~{EN}", "+5V", ["held_inactive"]),
])
def test_a_direct_tie_is_judged_like_a_pull(name, rail, where):
    parts = {"U1": PARTS["U1"], "U2": PARTS["U2"]}
    nets = {"+5V": ["U2.1 IN power_in"], "+3V3": ["U2.5 OUT power_out", "U1.1 VDD power_in"],
            "GND": ["U2.2 GND power_in"]}
    nets[rail].append(f"U2.3 {name} input")
    graph, causality, tree = _run(_described(parts, nets))
    assert _where(tree, "U2") == where
    assert derive_boot_sequence(graph, causality)["ok"] is (where != ["held_inactive"])


def test_a_supervisors_reset_output_is_not_a_held_pin():
    _, _, tree = _run(_described(
        {"U1": ("TPS3839", "X:S"), "R1": ("10k", "Device:R")},
        {"+3V3": ["U1.3 VDD power_in", "R1.2 ~ passive"], "GND": ["U1.1 GND power_in"],
         "RST": ["U1.2 RESET open_collector", "R1.1 ~ passive"]}))
    assert not any(tree[k] for k in BUCKETS)


def test_a_charge_enable_is_a_finding_that_blocks_no_boot_order():
    parts = {"U2": ("BQ24074", "Battery_Management:BQ24074")}
    graph, causality, tree = _run(_board(r1="+5V", r2="+3V3", en_pin="CE", parts=parts))
    (row,) = check_floating_control_pins(graph, enable_tree_result=tree)["violations"]
    assert row["severity"] == "warning" and "from charging" in row["reason"]
    assert derive_boot_sequence(graph, causality)["blocked_by"] == []


def test_a_pull_that_holds_a_part_off_is_no_entry_into_a_power_cycle():
    """U2 makes the +3V3 its own reference needs; a pull-down on EN starts nothing."""
    for rail, critical in (("GND", 1), ("+5V", 0)):
        graph, causality, _ = _run(_board(r1=rail, r2="+3V3"))
        causality.graph.remove_edges_from([("+5V", "U2")] if rail == "GND" else [])
        causality.add_power_edge("+3V3", "U2")
        assert len(check_power_cycles(graph, causality)["critical"]) == critical


def test_fmea_still_knows_the_pull_of_a_held_pin():
    graph, _, _ = _run(_board())
    assert _Context(graph).pulls["R1"][0]["target"] == "U2"
