"""#698 — "0 violations" says how many pins were compared.

A supply pin with no table had the limit "its own rail + 10 %", so 24 V on a
74HC04 passed, and pins on a net of unknown voltage were left out uncounted.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.analysis.analysis.pin_voltage_coverage import REASONS
from silkrein.analysis.analysis.rail_voltages import match_rail_voltages
from silkrein.core.pin_limits import PinLimitTable

from kicad_mcp.analysis import NetGraph, annotate
from kicad_mcp.analysis.pin_voltage import build_pin_voltage_overlay, check_pin_voltage_tolerance

SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pro"


def _graph(values: dict[str, str], nets: dict[str, list[str]], **kw) -> NetGraph:
    """``nets``: name -> ["U1.3 EN input", ...]."""
    rows, refs = [], set()
    for i, (name, nodes) in enumerate(nets.items()):
        split = [n.replace(".", " ", 1).split() for n in nodes]
        refs.update(r for r, *_ in split)
        rows.append({"code": str(i), "name": name, "nodes": [
            {"ref": r, "pin": p, "pinfunction": f, "pintype": t} for r, p, f, t in split]})
    g = NetGraph.from_describe({"nets": rows, "components": [
        {"ref": r, "value": values.get(r, r)} for r in sorted(refs)]})
    annotate(g, **kw)
    return g


def _check(g: NetGraph, overrides=None, **kw) -> dict:
    got = check_pin_voltage_tolerance(g, build_pin_voltage_overlay(g, overrides, **kw))
    assert got["not_compared"] == sum(r["count"] for r in got["not_compared_by_reason"].values())
    pins = sum(len(nodes) for nodes in g.nets.values())
    assert got["compared"] + got["not_compared"] == pins, "a pin was left out uncounted"
    return got


def _reasons(got: dict) -> dict[str, str]:
    return {f"{n['ref']}.{n['pin']}": n["reason"] for n in got["not_assessed"]}


# --- counts ---------------------------------------------------------------------

def _issue_board() -> NetGraph:
    return _graph({"U1": "74HC04", "U2": "AP2112K-3.3"}, {
        "+24V": ["U1.14 VCC power_in", "U2.1 VIN power_in", "C1.1 1 passive", "J1.1 P1 passive"],
        "+3V3": ["U2.5 VOUT power_out"], "+1V8": ["U4.1 VDD power_in"],
        "SIG": ["U3.2 Y output", "U4.2 A input"], "GND": ["U1.7 GND power_in"]})


def test_a_supply_pin_without_a_rating_is_not_assessed():
    got = _check(_issue_board())
    assert (got["violation_count"], got["compared"], got["self_referential"]) == (0, 0, 3)
    assert _reasons(got) == {
        "U1.14": "limit_from_own_rail", "U2.1": "limit_from_own_rail",
        "U4.1": "limit_from_own_rail", "U3.2": "no_known_voltage", "U4.2": "no_known_voltage"}
    assert {k: v["count"] for k, v in got["not_compared_by_reason"].items()} == {
        "limit_from_own_rail": 3, "no_known_voltage": 2, "ground": 1, "output": 1,
        "passive": 1, "connector": 1}
    assert all(v["meaning"] == REASONS[k] for k, v in got["not_compared_by_reason"].items())


def test_a_rating_makes_it_a_comparison():
    got = _check(_issue_board(), {("U1", "14"): {"v_max": 7.0}})
    assert [(v["pin"], v["v_max_allowed"]) for v in got["violations"]] == [("14", 7.0)]
    assert (got["compared"], got["self_referential"]) == (1, 2)


def test_an_override_of_the_class_alone_brings_no_rating():
    """The tool's own advice for a misclassed pin was ``{"kind": "io"}``."""
    g = _graph({"U1": "TPS2595"}, {"+24V": ["U1.2 OUT passive"]})
    got = _check(g, {("U1", "2"): {"kind": "io"}})
    assert (got["compared"], got["self_referential"]) == (0, 1)


def test_an_override_of_the_minimum_alone_is_still_checked():
    got = _check(_issue_board(), {("U4", "1"): {"v_min": 2.7}})
    assert [w["v_min_required"] for w in got["warnings"]] == [2.7]
    assert (got["compared"], got["self_referential"]) == (0, 3)


def test_a_signal_compared_with_its_parts_supply_counts():
    g = _graph({}, {"+5V": ["R1.1 1 passive"], "+1V8": ["U1.1 VDD power_in"],
                    "ALERT": ["R1.2 2 passive", "U1.2 A input"]})
    got = _check(g)
    assert (got["compared"], got["self_referential"]) == (1, 1)
    assert [v["pin"] for v in got["violations"]] == ["2"]


# --- rail voltages ----------------------------------------------------------------

def test_a_given_voltage_replaces_the_one_in_the_name():
    nets = {"/pwr/VBAT": ["U1.1 VDD power_in"]}
    for kw, volts in (({}, 3.7), ({"rail_voltages": {"VBAT": 7.4}}, 7.4)):
        g = _graph({"U1": "STM32G030"}, nets, **kw)
        assert g.net_tags["/pwr/VBAT"].voltage_nominal_v == volts
    got = _check(g)
    assert [(v["driving_v"], v["v_max_allowed"]) for v in got["violations"]] == [(7.4, 3.6)]


def test_a_given_voltage_makes_a_rail_of_any_net_and_reaches_its_pull_ups():
    g = _graph({}, {"MOTOR": ["R1.1 1 passive"], "nFLT": ["R1.2 2 passive", "U1.2 A input"],
                    "+3V3": ["U1.1 VDD power_in"]}, rail_voltages={"MOTOR": 12})
    assert g.net_tags["MOTOR"].kind == "power"
    assert [v["driving_v"] for v in _check(g)["violations"]] == [12.0]


def test_a_negative_rail_is_no_finding_and_no_logic_level():
    g = _graph({}, {"VEE_A": ["U1.4 VEE power_in"], "+5V": ["U1.8 VCC power_in", "R1.1 1 passive"],
                    "IN": ["U1.3 A input", "R1.2 2 passive"]}, rail_voltages={"VEE_A": -5})
    got = _check(g)
    assert (got["violation_count"], got["warning_count"], got["compared"]) == (0, 0, 1)


def test_matching_names():
    nets = ["/a/VBAT", "/b/VBAT", "VBUS"]
    assert match_rail_voltages(nets, {"VBAT": 7.4, "/a/VBAT": 8, "VBUZ": 1}) == (
        {"/a/VBAT": 8.0, "/b/VBAT": 7.4}, ["VBUZ"])
    assert match_rail_voltages(nets, None) == ({}, [])


@pytest.mark.parametrize("bad", ["7.4", None, True, float("nan")])
def test_a_value_that_is_no_voltage_is_refused(bad):
    with pytest.raises(ValueError, match="VBAT"):
        match_rail_voltages(["VBAT"], {"VBAT": bad})


def test_a_ground_net_takes_no_voltage():
    with pytest.raises(ValueError, match="ground net"):
        _graph({}, {"GND": ["U1.1 GND power_in"]}, rail_voltages={"GND": 5})


# --- outputs by name only -----------------------------------------------------------

@pytest.mark.parametrize("pintype", ["passive", "unspecified", "bidirectional", "power_in"])
def test_an_output_by_name_only_is_undecided(pintype):
    """KiCad's LM16255K is a display: its ``VO`` is the contrast INPUT, typed
    ``power_in``, and "LM16255" matches the regulator value pattern."""
    got = _check(_graph({"U1": "LM16255K"}, {"+12V": [f"U1.3 VO {pintype}"]}))
    assert [(u["ref"], u["pin"], u["driving_v"]) for u in got["undecided_outputs"]] == [
        ("U1", "3", 12.0)]
    assert got["not_compared_by_reason"]["undecided_output"]["count"] == 1
    assert "output" not in got["not_compared_by_reason"]


@pytest.mark.parametrize("nets", [
    {"+5V": ["U1.3 OUT power_out+no_connect"]},
    # how KiCad's libraries draw stacked output pads
    {"+5V": ["U1.3 OUT passive", "U1.4 OUT power_out"]},
    {"+5V": ["U1.3 VOUT power_in", "L1.2 2 passive"],
     "SW_A": ["U1.5 SW passive", "L1.1 1 passive"]},
])
def test_evidence_settles_an_output(nets):
    assert _check(_graph({"U1": "TPS62912"}, nets))["undecided_outputs"] == []


def test_an_input_typed_pin_beside_a_name_only_output_is_undecided_too():
    got = _check(_graph({"U1": "TPS25810"}, {"+12V": ["U1.3 OUT passive", "U1.4 VOUT input"]}))
    assert {u["pin"] for u in got["undecided_outputs"]} == {"3", "4"}


def test_the_callers_word_settles_it():
    g = _graph({"U1": "TPS2595"}, {"+12V": ["U1.3 OUT passive"]})
    assert _check(g, {("U1", "3"): {"kind": "power_out"}})["undecided_outputs"] == []
    got = _check(g, {("U1", "3"): {"kind": "power_in", "v_max": 7}})
    assert (got["undecided_outputs"], got["violation_count"]) == ([], 1)


@pytest.mark.parametrize(("rail", "warned"), [("+12V", ["3"]), ("+5V", [])])
def test_an_undecided_output_above_its_datasheet_limit_is_a_warning(rail, warned):
    """The rating holds whichever way the pin works."""
    table = PinLimitTable(mpn="TPS2595", pins=[
        {"name": "OUT", "numbers": ["3"], "abs_max": {"min": -0.3, "max": 7.0}}])
    got = _check(_graph({"U1": "TPS2595"}, {rail: ["U1.3 OUT passive"]}), pin_limits=[table])
    assert [w["pin"] for w in got["warnings"]] == warned
    assert got["undecided_outputs"][0]["v_max"] == 7.0


# --- the tools ------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
def test_solar_charger_through_the_tools():
    from kicad_mcp import server as S
    got = S.check_pin_voltage_tolerance_tool(str(SOLAR), rail_voltages={"VBUS": 20, "VBUZ": 1})
    assert got["rail_voltages"] == {"applied": {"VBUS": 20.0}, "unmatched": ["VBUZ"]}
    assert got["compared"] >= 20
    assert {"U5.2", "U6.5"} <= {k for k, r in _reasons(got).items() if r == "limit_from_own_rail"}
    # the TPS25810 symbol types its OUT pins power_in
    assert {(u["ref"], u["pin"]) for u in got["undecided_outputs"]} == {("U5", "14"), ("U5", "15")}
    given = {"rail_voltages": {"VBUS": 20}}
    tree = S.analyze_power_tree(str(SOLAR), **given)
    assert {r["name"]: r["voltage_nominal_v"] for r in tree["rails"]}["VBUS"] == 20.0
    for tool in (S.check_voltage_mismatch_tool, S.enhanced_erc_report):
        assert tool(str(SOLAR), **given)["rail_voltages"]["applied"] == {"VBUS": 20.0}
        assert "rail_voltages" not in tool(str(SOLAR))


def test_a_min_max_pair_is_read_as_its_maximum():
    """The rail budget takes ``[min, max]`` under the same argument; a pin sees the top."""
    from silkrein.analysis.analysis.rail_voltages import match_rail_voltages
    assert match_rail_voltages(["+VSYS"], {"+VSYS": [3.5, 4.2]}) == ({"+VSYS": 4.2}, [])
