"""#701: each regulator of an existing schematic against the load it carries.

The rule under test is that an unread quantity is never a pass: every pass case here
has a twin with one input taken away that must turn ``not_assessed``.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from silkrein.analysis.analysis.annotate import annotate
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.authoring.authoring.power_synth_policy import junction_c
from silkrein.authoring.authoring.rail_budget import check_rail_budget

HERE = Path(__file__).resolve().parent
SOLAR = HERE.parents[1] / "solar_charger" / "solar_charger.kicad_pro"
EC_DIR = str(HERE / "datasets" / "ec_bench_592")

LDO = ("U1", "TLV75533", "Regulator_Linear:TLV75533PDBV", "Package_TO_SOT_SMD:SOT-23-5")
MCU = ("U2", "MCU", "MCU:X", "")


def _graph(parts, nets) -> NetGraph:
    """``parts``: (ref, value, lib_id, footprint); ``nets``: {name: [(ref, pin, name, type)]}."""
    g = NetGraph.from_describe({
        "components": [{"ref": r, "value": v, "lib_id": lib, "footprint": fp, "properties": {}}
                       for r, v, lib, fp in parts],
        "nets": [{"name": n, "code": i, "nodes": [
            {"ref": r, "pin": p, "pinfunction": f, "pintype": t} for r, p, f, t in nodes]}
            for i, (n, nodes) in enumerate(nets.items())]})
    annotate(g)
    return g


def _ldo(extra_parts=(), out=(), vin="+5V", **nets) -> NetGraph:
    return _graph([LDO, MCU, *extra_parts], {
        vin: [("U1", "1", "IN", "power_in")],
        "+3V3": [("U1", "5", "OUT", "power_out"), ("U2", "1", "VDD", "power_in"), *out],
        "GND": [("U1", "2", "GND", "power_in"), ("U2", "2", "VSS", "power_in"),
                *nets.pop("gnd", ())], **nets})


FULL = {"loads": {"U2": 0.1}, "rail_voltages": {"+5V": [4.75, 5.25]},
        "regulators": {"U1": {"i_out_max_a": 0.5, "dropout_v": 0.3, "theta_ja_c_per_w": 100}}}


def _row(rep, check, ref="U1"):
    return next(r for r in rep["regulators"] if r["ref"] == ref)[check]


def _without(path: str) -> dict:
    kw = json.loads(json.dumps(FULL))
    *outer, last = path.split("/")
    at = kw
    for k in outer:
        at = at[k]
    del at[last]
    return kw


def test_everything_stated_passes_with_the_right_numbers():
    rep = check_rail_budget(_ldo(), **FULL)
    assert rep["status"] == "no_findings" and not rep["findings"] and not rep["not_assessed"]
    assert _row(rep, "output_current")["load_a"] == 0.1
    assert _row(rep, "dropout")["headroom_v"] == pytest.approx(4.75 - 3.3)
    heat = _row(rep, "dissipation")
    loss = (5.25 - 3.3) * 0.1                     # worst input, not nominal
    assert heat["loss_max_w"] == pytest.approx(loss, abs=1e-4)
    assert heat["t_junction_c"] == pytest.approx(50 + loss * 100, abs=0.1)
    assert heat["t_junction_derated_c"] == pytest.approx(junction_c(loss, 100, 50), abs=0.1)


@pytest.mark.parametrize(("gone", "check", "needs"), [
    ("loads/U2", "output_current", "loads: U2"),
    ("loads/U2", "dissipation", "loads: U2"),
    ("regulators/U1/i_out_max_a", "output_current", "regulators.U1.i_out_max_a"),
    ("regulators/U1/dropout_v", "dropout", "regulators.U1.dropout_v"),
    ("rail_voltages/+5V", "dropout", "rail_voltages.+5V"),
    ("rail_voltages/+5V", "dissipation", "rail_voltages.+5V"),
])
def test_one_missing_input_is_never_a_pass_and_is_named(gone, check, needs):
    rep = check_rail_budget(_ldo(), **_without(gone))
    assert rep["status"] in ("partly_assessed", "not_assessed")
    assert _row(rep, check)["status"] == "not_assessed"
    entry = next(e for e in rep["not_assessed"] if e["check"] == check)
    assert entry["reason"]
    assert any(n.startswith(needs) for n in entry["needs"]), entry["needs"]


def test_a_partial_sum_proves_an_overload_but_not_a_pass():
    g = _ldo([("U3", "RADIO", "RF:X", "")], [("U3", "1", "VCC", "power_in")])
    rep = check_rail_budget(g, **FULL)
    assert _row(rep, "output_current")["status"] == "not_assessed"
    assert _row(rep, "output_current")["load_is_lower_bound"] is True
    over = check_rail_budget(g, **{**FULL, "loads": {"U2": 0.6}})
    assert _row(over, "output_current")["severity"] == "error"
    assert over["status"] == "findings"


def test_less_than_the_synthesis_margin_is_a_warning():
    rep = check_rail_budget(_ldo(), **{**FULL, "loads": {"U2": 0.4}})
    assert _row(rep, "output_current")["severity"] == "warning"      # 0.4 x 1.3 > 0.5
    ok = check_rail_budget(_ldo(), **{**FULL, "loads": {"U2": 0.38}})
    assert _row(ok, "output_current")["status"] == "no_findings"


def test_a_connector_and_a_transistor_on_the_rail_are_loads_nobody_stated():
    g = _ldo([("J1", "Conn", "Connector_Generic:Conn_01x02", ""), ("Q1", "BSS84", "Device:Q", ""),
              ("C1", "1u", "Device:C", ""), ("TP1", "TP", "Connector:TestPoint", "")],
             [("J1", "1", "Pin_1", "passive"), ("Q1", "2", "S", "passive"),
              ("C1", "1", None, "passive"), ("TP1", "1", "1", "passive")])
    needs = check_rail_budget(g, **FULL)["not_assessed"][0]["needs"]
    assert [n.split()[1] for n in needs] == ["J1", "Q1"]


def test_resistors_are_computed_and_a_pull_up_is_only_a_bound():
    g = _ldo([("R1", "330", "Device:R", ""), ("R2", "10", "Device:R", "")],
             [("R1", "1", None, "passive"), ("R2", "1", None, "passive")],
             gnd=[("R1", "2", None, "passive")], SIG=[("R2", "2", None, "passive")])
    rep = check_rail_budget(g, **FULL)
    row = rep["regulators"][0]
    assert row["loads"]["R1"] == pytest.approx(0.01)
    assert row["loads_at_most"]["R2"] == pytest.approx(0.33)
    # 0.11 A for certain, 0.44 A at most: neither proves anything against 0.3 A
    tight = json.loads(json.dumps(FULL))
    tight["regulators"]["U1"]["i_out_max_a"] = 0.3
    assert _row(check_rail_budget(g, **tight), "output_current")["status"] == "not_assessed"


def test_a_rail_with_no_load_recognised_is_not_a_pass():
    g = _graph([LDO], {"+5V": [("U1", "1", "IN", "power_in")],
                       "+3V3": [("U1", "5", "OUT", "power_out")]})
    rep = check_rail_budget(g, **{**FULL, "loads": {}})
    assert "no load recognised" in _row(rep, "output_current")["needs"][0]
    assert _row(rep, "dissipation")["status"] == "not_assessed"        # 0 W is not known either
    stated = check_rail_budget(g, **{**FULL, "loads": {"+3V3": 0.1}})
    assert _row(stated, "output_current")["status"] == "no_findings"


def test_dropout_and_heat_findings():
    low = check_rail_budget(_ldo(), **{**FULL, "rail_voltages": {"+5V": [3.5, 5.25]}})
    assert _row(low, "dropout")["severity"] == "error"                  # 0.2 V, needs 0.3 V
    hot = check_rail_budget(_ldo(), **{**FULL, "loads": {"U2": 0.45}})   # 0.88 W x 100
    assert _row(hot, "dissipation")["severity"] == "error"
    warm = check_rail_budget(_ldo(), **{**FULL, "loads": {"U2": 0.3}})   # 58.5 K, 83.6 derated
    assert _row(warm, "dissipation")["severity"] == "warning"


def test_an_input_below_the_output_needs_no_dropout_figure():
    rep = check_rail_budget(_ldo(vin="+3V0"), loads={"U2": 0.1})
    assert _row(rep, "dropout")["severity"] == "error"


def test_the_input_current_reaches_the_rail_above():
    """+12V -> buck U3 -> +5V -> ferrite -> LDO U1 -> +3V3."""
    g = _graph([LDO, MCU, ("U3", "TPS62133", "Regulator_Switching:TPS62133", ""),
                ("L1", "2u2", "Device:L", ""), ("FB1", "600R", "Device:FerriteBead", "")], {
        "+12V": [("U3", "1", "VIN", "power_in")],
        "SWN": [("U3", "2", "SW", "output"), ("L1", "1", None, "passive")],
        "+5V": [("L1", "2", None, "passive"), ("FB1", "1", None, "passive")],
        "LDO_IN": [("FB1", "2", None, "passive"), ("U1", "1", "IN", "power_in")],
        "+3V3": [("U1", "5", "OUT", "power_out"), ("U2", "1", "VDD", "power_in")],
        "GND": [("U1", "2", "GND", "power_in"), ("U2", "2", "VSS", "power_in")]})
    kw = {"loads": {"U2": 0.1}, "regulators": {
        "U1": {"i_out_max_a": 0.5, "quiescent_a": 0.001, "dropout_v": 0.3},
        "U3": {"i_out_max_a": 3, "efficiency": 0.8, "theta_ja_c_per_w": 50}}}
    rep = check_rail_budget(g, **kw)
    buck = next(r for r in rep["regulators"] if r["ref"] == "U3")
    assert (buck["topology"], buck["output_rail"]) == ("switcher", "+5V")
    assert buck["output_current"]["load_a"] == pytest.approx(0.101)
    assert buck["dropout"]["status"] == "not_applicable"
    assert buck["dissipation"]["loss_max_w"] == pytest.approx(5 * 0.101 * 0.25, abs=1e-4)
    # +5V is made on the sheet, so its range is known: 4.75 V at least
    ldo = next(r for r in rep["regulators"] if r["ref"] == "U1")
    assert ldo["dropout"]["headroom_v"] == pytest.approx(1.45)
    del kw["regulators"]["U1"]["quiescent_a"]
    again = check_rail_budget(g, **kw)
    buck = next(r for r in again["regulators"] if r["ref"] == "U3")
    assert buck["output_current"]["load_a"] == pytest.approx(0.102)
    assert buck["assumptions"] == ["U1: 2 mA of its own"]


def test_two_regulators_feeding_each_other_end():
    g = _graph([("U1", "TPS61235", "X:Y", ""), ("U3", "TPS62133", "X:Z", "")], {
        "+5V": [("U1", "1", "VOUT", "power_out"), ("U3", "1", "VIN", "power_in")],
        "+3V3": [("U3", "2", "VOUT", "power_out"), ("U1", "2", "VIN", "power_in")]})
    rep = check_rail_budget(g, rail_voltages={"+5V": [5, 5], "+3V3": [3, 3.6]})
    assert rep["status"] == "not_assessed"


def test_the_datasheet_table_gives_the_dropout_at_this_output_and_load():
    kw = {"loads": {"U2": 0.4}, "rail_voltages": {"+5V": [4.75, 5.25]},
          "electrical_characteristics_dir": EC_DIR}
    g = _ldo()
    g.components["U1"]["value"] = "TLV755P"
    drop = _row(check_rail_budget(g, **kw), "dropout")
    # 3.3 V rows only, all at 500 mA: an upper bound at 400 mA, no lower one
    assert drop["dropout"]["high"] == pytest.approx(0.258)
    assert drop["dropout"]["low"] is None and drop["status"] == "no_findings"
    assert "not reviewed" in drop["dropout"]["source"]
    over = _row(check_rail_budget(g, **{**kw, "loads": {"U2": 0.6}}), "dropout")
    assert over["status"] == "not_assessed"          # no row says what it needs at 600 mA


def test_one_rating_does_not_clear_two_outputs():
    g = _ldo(**{"+1V8": [("U1", "6", "OUT2", "power_out")]})
    rep = check_rail_budget(g, **{**FULL, "loads": {"U2": 0.1, "+1V8": 0.1}})
    for row in rep["regulators"]:
        assert row["output_current"]["status"] == row["dissipation"]["status"] == "not_assessed"


def test_an_op_amp_numbered_like_a_regulator_makes_no_rail():
    g = _graph([("U1", "LM358", "Amplifier_Operational:LM358", "")], {
        "+5V": [("U1", "8", "V+", "power_in")], "SIG": [("U1", "1", "OUT", "output")]})
    rep = check_rail_budget(g)
    assert rep["status"] == "not_assessed" and rep["regulators"] == [] and rep["reason"]


@pytest.mark.parametrize("bad", [
    {"loads": {"U9": 0.1}}, {"loads": {"U2": -1}}, {"loads": {"U2": float("nan")}},
    {"loads": {"U2": True}}, {"loads": {"U2": {"+5V": 0.1}}},
    {"rail_voltages": {"+9V": "nine"}}, {"rail_voltages": {"+5V": [5.5, 4.5]}},
    {"regulators": {"U2": {"i_out_max_a": 1}}}, {"regulators": {"U1": {"imax": 1}}},
    {"regulators": {"U1": {"efficiency": 90}}}, {"regulators": {"U1": {"topology": "ldo"}}},
    {"regulators": {"U1": {"input_rail": "+9V"}}}, {"ambient_c": float("nan")},
])
def test_an_input_that_fits_nothing_is_refused_not_ignored(bad):
    with pytest.raises(ValueError, match=r"\w"):
        check_rail_budget(_ldo(), **bad)


# --- the real board, through the MCP tool ------------------------------------

def _tool(**args) -> dict:
    from kicad_mcp.server import mcp
    out = asyncio.run(mcp.call_tool("analyze_power_tree", {"project_path": str(SOLAR), **args}))
    content = out[0] if isinstance(out, tuple) else out
    return json.loads(content[0].text)["rail_budget"]


def test_solar_charger_with_no_inputs_is_not_assessed():
    rep = _tool()
    assert rep["status"] == "not_assessed" and rep["findings"] == []
    assert {r["ref"]: r["topology"] for r in rep["regulators"]} == {
        "U2": "switcher", "U3": "switcher", "U4": "switcher", "U5": "unknown",
        "U7": "load_switch"}
    assert all(e["needs"] for e in rep["not_assessed"])


def test_solar_charger_overload_is_found():
    rep = _tool(loads={"+3V0": 0.2}, regulators={"U4": {"i_out_max_a": 0.1}})
    assert [(f["check"], f["ref"]) for f in rep["findings"]] == [("output_current", "U4")]


def test_a_charger_is_never_cleared_of_heat():
    rep = _tool(loads={"+VSYS": 0.1}, rail_voltages={"+VSYS": [3.5, 4.2]}, regulators={
        "U3": {"efficiency": 0.95, "theta_ja_c_per_w": 20, "input_rail": "+VDC"}})
    assert _row(rep, "dissipation", "U3")["status"] == "not_assessed"
