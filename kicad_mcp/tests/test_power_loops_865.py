"""#865 — a regulator that enables itself, a loop whose only "entry" is a regulator's
input rail, and a pull-up that is not fitted. Hand-written netlists, no KiCad, but for
the two boards of the repo at the end.
"""
from __future__ import annotations

import shutil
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
    verify_boot_sequence,
)
from silkrein.server import verify_summary as vs

from tests.test_verify_bring_up_402 import _described

REPO = Path(__file__).resolve().parents[2]
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

PARTS = {"J1": ("12V_IN", "Connector_Generic:Conn_01x02"), "L1": ("2.2uH", "Device:L"),
         "U3": ("STM32F030F4P6", "MCU_ST_STM32F0:STM32F030F4Px"),
         "R3": ("100k", "Device:R"), "SW1": ("ON", "Switch:SW_Push"),
         "Q1": ("2N7002", "Transistor_FET:2N7002")}
BUCK = ("TPS562200", "Regulator_Switching:TPS562200")
LDO = ("AP2112K-3.3", "Regulator_Linear:AP2112K-3.3")


def _board(kind: str, en: list[str], *, en_net: str = "PWR_CTL", dnp: tuple[str, ...] = (),
           **extra: list[str]) -> dict:
    """+12V feeds regulator U1 (buck or LDO), U1 makes +3V3, +3V3 feeds MCU U3."""
    nets = {"+12V": ["J1.1 Pin_1 passive", "U1.3 VIN power_in"],
            "GND": ["J1.2 Pin_2 passive", "U1.1 GND power_in", "U3.15 VSS power_in"],
            "+3V3": ["U3.16 VDD power_in"], "PWR_CTL": []}
    if kind == "buck":
        nets["SW"] = ["U1.2 SW output", "L1.1 ~ passive"]
        nets["+3V3"].append("L1.2 ~ passive")
    else:
        nets["+3V3"].append("U1.5 VOUT power_out")
    for net, nodes in extra.items():
        nets[net] = nets.get(net, []) + nodes
    nets.setdefault(en_net, []).append("U1.6 EN input")
    nets["PWR_CTL"] += en
    used = {n.split(".")[0] for nodes in nets.values() for n in nodes}
    got = _described({k: v for k, v in {**PARTS, "U1": BUCK if kind == "buck" else LDO}.items()
                      if k in used}, {k: v for k, v in nets.items() if v})
    for comp in got["components"]:
        if comp["ref"] in dnp:
            comp["properties"] = {"dnp": ""}
    return got


def _run(described: dict):
    graph = NetGraph.from_describe(described)
    annotate(graph)
    power = build_power_tree(graph)
    enable = build_enable_tree(graph, causality=power["causality"])
    return graph, power, enable


def _cycles(described: dict) -> dict:
    graph, power, _ = _run(described)
    return check_power_cycles(graph, power["causality"])


def _pull(rail: str) -> dict:
    return {"en": ["R3.1 ~ passive"], rail: ["R3.2 ~ passive"]}


MCU_DRIVES = ["U3.6 PA0 bidirectional"]
#: name -> (enable wiring, what the message has to say)
SELF_ENABLED = {
    "EN tied to its own output": ({"en": [], "en_net": "+3V3"},
                                  "tied to +3V3, which U1 itself makes"),
    "EN pulled up to its own output": (_pull("+3V3"), "pulled only to +3V3, which U1 itself"),
    "MCU enables its own supply": ({"en": MCU_DRIVES},
                                   "driven only by U3, which U1 powers through +3V3"),
}


@pytest.mark.parametrize("kind", ["buck", "ldo"])
@pytest.mark.parametrize("case", SELF_ENABLED)
def test_a_loop_that_cannot_start_is_critical(kind, case):
    wiring, says = SELF_ENABLED[case]
    board = _board(kind, **wiring)
    rep = _cycles(board)
    (loop,) = rep["critical"]
    assert {"U1", "+3V3"} <= set(loop["cycle"])
    assert "U1 cannot start: its EN" in loop["reason"] and says in loop["reason"]
    assert loop["entries"] == [] and rep["info"] == []
    graph, power, _ = _run(board)
    assert derive_boot_sequence(graph, power["causality"])["ok"] is False
    row = vs.bring_up(Path("b.kicad_sch"), lambda _p: board)["checks"]["power_cycles"]
    assert (row["status"], row["findings"]) == ("findings", 1)
    assert row["worst"][0]["reason"] == loop["reason"]


@pytest.mark.parametrize("extra", [
    pytest.param({"en": [*MCU_DRIVES, "R3.1 ~ passive"], "+12V": ["R3.2 ~ passive"]}, id="pull-up"),
    pytest.param({"en": [*MCU_DRIVES, "SW1.1 1 passive"], "+12V": ["SW1.2 2 passive"]},
                 id="button"),
])
def test_an_enable_released_from_outside_moves_the_loop_to_info(extra):
    rep = _cycles(_board("ldo", **extra))
    assert rep["critical"] == []
    (loop,) = rep["info"]
    assert loop["confirmed"] is True
    assert [(e["from"], e["to"], e["kind"]) for e in loop["entries"]] == [("+12V", "U1", "enable")]


@pytest.mark.parametrize("extra", [
    pytest.param({"en": [*MCU_DRIVES, "R3.1 ~ passive"], "GND": ["R3.2 ~ passive"]},
                 id="pull-down"),
    pytest.param({"en": [*MCU_DRIVES, "R3.1 ~ passive"], "+3V3": ["R3.2 ~ passive"]},
                 id="own-rail"),
    pytest.param({"en": [*MCU_DRIVES, "SW1.1 1 passive"], "GND": ["SW1.2 2 passive"]},
                 id="off-button"),
    pytest.param({"en": [*MCU_DRIVES, "R3.1 ~ passive"], "+12V": ["R3.2 ~ passive"],
                  "dnp": ("R3",)}, id="pull-up-not-fitted"),
])
def test_what_does_not_release_the_enable_leaves_the_loop_critical(extra):
    assert len(_cycles(_board("ldo", **extra))["critical"]) == 1


def test_a_part_that_may_or_may_not_drive_the_enable_is_undecided_not_clean():
    board = _board("ldo", en=[*MCU_DRIVES, "Q1.3 D passive"], GND=["Q1.2 S passive"],
                   X=["Q1.1 G input"])
    rep = _cycles(board)
    assert rep["critical"] == []
    assert rep["info"][0]["confirmed"] is False
    assert rep["info"][0]["unconfirmed"][0]["ref"] == "Q1"
    row = vs.bring_up(Path("b.kicad_sch"), lambda _p: board)["checks"]["power_cycles"]
    assert row["status"] == "partly_assessed" and row["undecided"] == 1


def test_an_mcu_that_switches_one_of_its_own_two_supplies_is_no_finding():
    """It may start on the other one: a question, not a deadlock."""
    parts = {"U1": LDO, "U3": PARTS["U3"]}
    rep = _cycles(_described(parts, {
        "+3V3": ["U1.1 VIN power_in", "U3.16 VDD power_in"],
        "GND": ["U1.2 GND power_in", "U3.15 VSS power_in"],
        "PWR_CTL": ["U1.3 EN input", "U3.6 PA0 bidirectional"],
        "+1V8": ["U1.5 VOUT power_out", "U3.5 VDDIO2 power_in"]}))
    assert rep["critical"] == [] and rep["info"][0]["confirmed"] is False


def test_a_supply_loop_between_two_regulators_is_critical():
    (loop,) = _cycles(_described({"U1": LDO, "U2": LDO}, {
        "+5V": ["U1.1 VIN power_in", "U1.3 EN input", "U2.5 VOUT power_out"],
        "+3V3": ["U1.5 VOUT power_out", "U2.1 VIN power_in", "U2.3 EN input"],
        "GND": ["U1.2 GND power_in", "U2.2 GND power_in"]}))["critical"]
    assert loop["cycle"] == ["+3V3", "+5V", "U1", "U2"]


# --- the rail behind the inductor -------------------------------------------------------

def test_a_bucks_rail_comes_from_the_buck_and_after_it():
    graph, power, _ = _run(_board("buck", **_pull("+12V")))
    assert power["sources"] == ["+12V"]
    assert {r["name"]: r["source_component"] for r in power["rails"]} == {
        "+12V": None, "+3V3": "U1"}
    order = [["+12V"], ["U1"], ["SW"], ["+3V3"], ["U3"]]
    wrong = [["+3V3"], ["U3"], ["+12V"], ["U1"], ["SW"]]
    ok = [verify_boot_sequence(graph, power["causality"], [
        {"step": i, "nodes": n} for i, n in enumerate(seq)])["ok"] for seq in (order, wrong)]
    assert ok == [True, False]


def test_a_boosts_inductor_does_not_make_its_input_a_product_of_the_boost():
    _, power, _ = _run(_described(
        {"U1": ("MT3608", "Regulator_Switching:MT3608"), "L1": ("22uH", "Device:L"),
         "FB1": ("600R", "Device:FerriteBead"), "J1": ("IN", "Connector_Generic:Conn_01x02")},
        {"+5V": ["J1.1 1 passive", "U1.5 IN power_in", "FB1.1 ~ passive"],
         "+5V_F": ["FB1.2 ~ passive", "L1.1 ~ passive", "J1.3 3 passive"],
         "SW": ["U1.1 SW passive", "L1.2 ~ passive"], "GND": ["U1.2 GND power_in"]}))
    assert power["regulators"][0]["inductor_rails"] == []
    assert power["sources"] == ["+5V", "+5V_F"]


# --- a pull-up that is not fitted -------------------------------------------------------

def test_an_enable_held_only_by_an_unfitted_pull_floats_and_names_it():
    board = _board("buck", **_pull("+12V"), dnp=("R3",))
    graph, _, enable = _run(board)
    (row,) = check_floating_control_pins(graph, enable_tree_result=enable)["violations"]
    assert (row["kind"], row["ref"], row["not_fitted"]) == ("floating", "U1", ["R3"])
    assert "U1.6 (EN) floats" in row["reason"] and "R3" in row["reason"]
    assert graph.net_tags["PWR_CTL"].pull_up_rail is None
    graph, _, enable = _run(_board("buck", **_pull("+12V")))
    assert check_floating_control_pins(graph, enable_tree_result=enable)["violations"] == []


def test_a_regulator_that_is_not_fitted_itself_floats_nothing():
    graph, _, enable = _run(_board("buck", **_pull("+12V"), dnp=("R3", "U1", "L1")))
    assert check_floating_control_pins(graph, enable_tree_result=enable)["violations"] == []


# --- boards of the repo -----------------------------------------------------------------

@needs_kicad
def test_the_buck_fixture_gets_its_output_from_u1():
    from silkrein.core.schematic import describe_project
    graph, power, _ = _run(describe_project(
        REPO / "evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_sch"))
    assert {r["name"]: r["source_component"] for r in power["rails"]}["VOUT"] == "U1"
    assert power["sources"] == ["VIN"]
    step = {n: s["step"] for s in derive_boot_sequence(graph, power["causality"])["steps"]
            for n in s["nodes"]}
    assert step["VIN"] < step["U1"] < step["VOUT"]


@needs_kicad
def test_solar_charger_has_no_rail_the_inductor_walk_moved():
    from silkrein.core.schematic import describe_project
    graph, power, _ = _run(describe_project(REPO / "solar_charger/solar_charger.kicad_sch"))
    assert not any(r["inductor_rails"] for r in power["regulators"])
    assert check_power_cycles(graph, power["causality"])["cycles"] == []
