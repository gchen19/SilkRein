"""#701: an I2C line's pull-up against the rise time and the low level.

Reference numbers are the worked example of TI SLVA689A section 4: Fast-mode, 200 pF,
3.3 V gives 966.667 ohm to 1.77 kohm.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from silkrein.analysis.analysis.annotate import annotate
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.i2c_pullups import check_i2c_pullups

SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pro"
FAST = {"i2c_bus_speed_hz": 400e3, "i2c_bus_capacitance_pf": 200}


def _bus(pullups=(("R1", "1k5", "+3V3"),), *, net="I2C_SDA", pins=("SDA", "PB7"),
         more=(), **nets) -> NetGraph:
    """One line between U1 and U2; ``more`` is (ref, value, lib_id, far net)."""
    comps = [("U1", "SENSOR", "X:Y"), ("U2", "MCU", "X:Z")]
    nodes = {net: [("U1", "1", pins[0]), ("U2", "9", pins[1])]}
    for ref, value, far in pullups:
        comps.append((ref, value, "Device:R"))
        nodes[net].append((ref, "1", None))
        nodes.setdefault(far, []).append((ref, "2", None))
    for ref, value, lib, far in more:
        comps.append((ref, value, lib))
        nodes[net].append((ref, "1", None))
        if far:
            nodes.setdefault(far, []).append((ref, "2", None))
    for name, extra in nets.items():
        nodes.setdefault(name, []).extend(extra)
    g = NetGraph.from_describe({
        "components": [{"ref": r, "value": v, "lib_id": lib, "properties": {}}
                       for r, v, lib in comps],
        "nets": [{"name": n, "code": i, "nodes": [
            {"ref": r, "pin": p, "pinfunction": f, "pintype": "passive"} for r, p, f in ns]}
            for i, (n, ns) in enumerate(nodes.items())]})
    annotate(g)
    return g


def test_the_application_notes_worked_example():
    rep = check_i2c_pullups(_bus(), **FAST)
    line = rep["lines"][0]
    assert rep["status"] == "no_findings"
    assert line["low_level"]["by_mode"][0]["r_min_ohm"] == pytest.approx(966.7, abs=0.1)
    assert line["rise_time"]["by_mode"][0]["r_max_ohm"] == pytest.approx(1770, abs=1)


@pytest.mark.parametrize(("value", "check"), [
    ("966", "low_level"), ("970", None), ("1k77", None), ("1k78", "rise_time")])
def test_both_ends_of_the_window(value, check):
    rep = check_i2c_pullups(_bus([("R1", value, "+3V3")]), **FAST)
    assert [f["check"] for f in rep["findings"]] == ([check] if check else [])


def test_parallel_pull_ups_count_together():
    rep = check_i2c_pullups(_bus([("R1", "1k5", "+3V3"), ("R2", "1k5", "+3V3")]), **FAST)
    assert rep["lines"][0]["r_parallel_ohm"] == 750
    assert [f["check"] for f in rep["findings"]] == ["low_level"]


def test_without_capacitance_the_rise_is_not_assessed_and_says_what_the_resistor_supports():
    rep = check_i2c_pullups(_bus(), i2c_bus_speed_hz=400e3)
    assert rep["status"] == "partly_assessed"
    assert rep["not_assessed"][0]["needs"] == ["i2c_bus_capacitance_pf"]
    got = rep["lines"][0]["rise_time"]["by_mode"][0]["cb_supported_pf"]
    assert got == pytest.approx(300e-9 / (0.8473 * 1500) * 1e12, abs=0.1)


def test_without_speed_only_an_answer_true_in_every_mode_counts():
    # 200 pF, 1.5 k: 254 ns passes Standard and Fast, fails Fast Plus
    rep = check_i2c_pullups(_bus(), i2c_bus_capacitance_pf=200)
    assert rep["not_assessed"][0]["needs"] == ["i2c_bus_speed_hz"]
    slow = check_i2c_pullups(_bus([("R1", "47k", "+3V3")]), i2c_bus_capacitance_pf=200)
    assert slow["status"] == "findings"
    # 330 ohm sinks 8.8 mA: too much for 3 mA, fine for 20 mA
    strong = check_i2c_pullups(_bus([("R1", "330", "+3V3")]))
    assert strong["lines"][0]["low_level"]["status"] == "not_assessed"


def test_a_drawn_capacitor_can_fail_a_line_but_not_pass_it():
    slow = _bus(more=[("C1", "1n", "Device:C", "GND")])
    assert check_i2c_pullups(slow, i2c_bus_speed_hz=400e3)["findings"][0]["check"] == "rise_time"
    small = _bus(more=[("C1", "10p", "Device:C", "GND")])
    rep = check_i2c_pullups(small, i2c_bus_speed_hz=400e3)
    assert rep["lines"][0]["rise_time"]["status"] == "not_assessed"


def test_more_capacitance_than_the_mode_allows_is_a_finding_at_any_resistor():
    rep = check_i2c_pullups(_bus([("R1", "1k", "+3V3")]), i2c_bus_speed_hz=100e3,
                            i2c_bus_capacitance_pf=450)
    assert "over the 400 pF" in rep["findings"][0]["message"]


def test_low_supply_uses_the_2_ma_row():
    rep = check_i2c_pullups(_bus([("R1", "1k", "+1V8")]), i2c_bus_speed_hz=400e3)
    low = rep["lines"][0]["low_level"]["by_mode"][0]
    assert (low["vol_max_v"], low["limit_ma"]) == (0.36, 2.0)
    assert low["r_min_ohm"] == pytest.approx(720)


def test_no_pull_up():
    assert check_i2c_pullups(_bus([]), **FAST)["findings"][0]["check"] == "pull_up"
    off_board = _bus([], more=[("J1", "Conn", "Connector:Conn_01x04", None)])
    assert check_i2c_pullups(off_board, **FAST)["status"] == "not_assessed"
    by_pin = _bus([], net="Net-(U1-SDA)")
    assert check_i2c_pullups(by_pin, **FAST)["status"] == "not_assessed"


@pytest.mark.parametrize("pullup", [("R1", "TBD", "+3V3"), ("R1", "4k7", "VIO")])
def test_an_unreadable_pull_up_is_not_an_absent_one(pullup):
    rep = check_i2c_pullups(_bus([pullup]), **FAST)
    assert rep["status"] == "not_assessed" and rep["findings"] == []


def test_a_stated_rail_voltage_unlocks_it():
    rep = check_i2c_pullups(_bus([("R1", "1k5", "VIO")]), **FAST, rail_voltages={"VIO": 3.3})
    assert rep["status"] == "no_findings"


def test_a_series_resistor_joins_one_line():
    g = _bus([], more=[("R9", "33", "Device:R", "SDA_MCU")],
             SDA_MCU=[("R1", "1", None)], **{"+3V3": [("R1", "2", None)]})
    g.components["R1"] = {"ref": "R1", "value": "1k5", "lib_id": "Device:R", "properties": {}}
    rep = check_i2c_pullups(g, **FAST)
    assert len(rep["lines"]) == 1 and rep["lines"][0]["nets"] == ["I2C_SDA", "SDA_MCU"]
    assert rep["status"] == "no_findings"


def test_other_buses_and_interrupts_are_not_lines():
    assert check_i2c_pullups(_bus(net="SPI_MOSI"))["lines"] == []
    rep = check_i2c_pullups(_bus(net="I2C_INT", pins=("INT", "PB1")))
    assert rep["lines"] == [] and rep["status"] == "not_assessed" and rep["reason"]


@pytest.mark.parametrize("bad", [
    {"i2c_bus_speed_hz": 0}, {"i2c_bus_capacitance_pf": -5}, {"i2c_bus_speed_hz": True},
    {"i2c_bus_capacitance_pf": {"NOPE": 100}}])
def test_bad_input_is_refused(bad):
    with pytest.raises(ValueError, match="i2c_bus"):
        check_i2c_pullups(_bus(), **bad)


def test_above_1_mhz_is_not_assessed():
    rep = check_i2c_pullups(_bus(), i2c_bus_speed_hz=3.4e6, i2c_bus_capacitance_pf=100)
    assert rep["status"] == "not_assessed"


def _tool(**args) -> dict:
    from kicad_mcp.server import mcp
    out = asyncio.run(mcp.call_tool("enhanced_erc_report", {"project_path": str(SOLAR), **args}))
    content = out[0] if isinstance(out, tuple) else out
    return json.loads(content[0].text)["i2c_pullups"]


def test_solar_charger_through_the_tool():
    bare = _tool()
    assert bare["status"] == "partly_assessed" and bare["findings"] == []
    assert {n["net"] for n in bare["not_assessed"]} == {"BQ25622_I2C_SCL", "BQ25622_I2C_SDA"}
    fast = _tool(i2c_bus_speed_hz=400e3, i2c_bus_capacitance_pf=100)
    assert len(fast["findings"]) == 2 and "3540.7 ohm" in fast["findings"][0]["message"]
    slow = _tool(i2c_bus_speed_hz=100e3, i2c_bus_capacitance_pf={"BQ25622_I2C_SCL": 100})
    assert slow["findings"] == [] and len(slow["not_assessed"]) == 1
