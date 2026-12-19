"""#252 — a credited clamp is checked against the voltage of its line.

Same fixture as the SR-2590 tests: a USB-C receptacle on 5 V VBUS whose data
pair runs through 27 R into a 3.3 V MCU.
"""
from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path

import pytest
from silkroute.analysis.analysis.clamp_rating import rate, vrwm_from_part_number

from kicad_mcp.analysis.connector_protection import check_connector_protection
from kicad_mcp.analysis.graph import NetGraph
from kicad_mcp.authoring.connector_graph import graph_from_spec

FIXTURE = (Path(__file__).resolve().parent
           / "datasets/hand_authored_references/usb_front_end_c/spec.json")


def _spec(clamp: dict, net: str = "VBUS", rename: dict | None = None, **parts) -> dict:
    """The fixture with its array replaced by ``clamp`` from ``net`` to GND;
    ``rename`` renames nets, ``parts`` (ref -> dict) updates parts."""
    out = copy.deepcopy(json.loads(FIXTURE.read_text()))
    out["parts"] = [{**p, **parts.get(p["ref"], {})} for p in out["parts"]
                    if p["ref"] != "U2"]
    out["parts"].append({"ref": "D1", "symbol": "Device:D_TVS", "footprint": "0402", **clamp})
    for n in out["nets"]:
        n["nodes"] = [x for x in n["nodes"] if x[0] != "U2"]
        if n["name"] in (net, "GND"):
            n["nodes"].append(["D1", "1" if n["name"] == net else "2"])
        n["name"] = (rename or {}).get(n["name"], n["name"])
    return out


def _run(spec: dict, **kw) -> tuple[dict, dict]:
    rep = check_connector_protection(graph_from_spec(spec), **kw)
    (row,) = rep["clamp_ratings"]
    return rep, row


@pytest.mark.parametrize("clamp, verdict, vrwm", [
    ({"value": "SMBJ24A"}, "far_above_line", 24.0),
    ({"value": "PESD3V3L1BA"}, "below_line", 3.3),
    ({"value": "array", "role": "protection", "ratings": {"voltage_v": 3.3}}, "below_line", 3.3),
    ({"value": "PESD5V0S1BA"}, "ok", 5.0),
    ({"value": "TVS", "properties": {"VRWM": "5.5 V"}}, "ok", 5.5),
    ({"value": "SMBJ24A", "ratings": {"voltage_v": 5.0}}, "ok", 5.0),     # declared wins
    ({"value": "TPD1E10B06"}, "unchecked", None),
])
def test_clamp_on_vbus(clamp, verdict, vrwm):
    rep, row = _run(_spec(clamp))
    assert (row["verdict"], row["vrwm_v"], row["line_v"]) == (verdict, vrwm, 5.0)
    assert row["source"]["line"] == "net name VBUS"
    assert row["pins"] == ["J1.A4", "J1.A9", "J1.B4", "J1.B9"]      # one finding, four pins
    assert rep["ratings_unchecked"] == (verdict == "unchecked")
    severity = {"below_line": "error", "far_above_line": "warning"}.get(verdict)
    assert row["severity"] == severity
    # The four unclamped D+/D- pins are errors with or without the rating.
    assert rep["error_count"] == 4 + (severity == "error")
    assert rep["warning_count"] == (severity == "warning")
    pin = next(p for p in rep["connectors"][0]["pins"] if p["pin"] == "A4")
    assert pin["status"] == "protected"
    assert pin["protection"][0]["rating"]["verdict"] == verdict
    if verdict == "unchecked":
        assert "ratings.voltage_v" in row["detail"]


def test_a_signal_line_takes_the_supply_of_the_ic_it_reaches():
    rep, row = _run(_spec({"value": "SMAJ24CA"}, net="USB_DP_CONN"))
    assert (row["line_v"], row["verdict"]) == (3.3, "far_above_line")
    assert row["source"]["line"] == "supply of U1"
    # A supply bounds the level, it does not state it: never an error.
    rep, row = _run(_spec({"value": "PESD3V3L1BA"}, net="USB_DP_CONN",
                          rename={"+3V3": "+5V"}))
    assert (row["verdict"], row["severity"]) == ("below_line", "warning")
    assert rep["error_count"] == 2                       # D- alone is unprotected


@pytest.mark.parametrize("why, kwargs", [
    ("behind 10 k the IC's supply says nothing about the line",
     {"R1": {"value": "10k"}}),
    ("a transceiver drives levels its supply does not set",
     {"U1": {"value": "MAX3485 RS-485"}}),
    ("the supply rail names no voltage", {"rename": {"+3V3": "VCC"}}),
    ("a battery name states no voltage", {"rename": {"+3V3": "VBAT"}}),
])
def test_an_unknown_line_is_unchecked_not_guessed(why, kwargs):
    rep, row = _run(_spec({"value": "SMAJ24CA"}, net="USB_DP_CONN", **kwargs))
    assert (row["line_v"], row["verdict"], row["severity"]) == (None, "unchecked", None), why
    assert rep["ratings_unchecked"] == 1 and rep["warning_count"] == 4


def test_two_supplies_on_the_ic_are_ambiguous():
    spec = _spec({"value": "SMAJ24CA"}, net="USB_DP_CONN")
    spec["nets"].append({"name": "+1V8", "nodes": [["U1", "20"]]})
    assert _run(spec)[1]["verdict"] == "unchecked"


def test_a_pull_up_states_the_level():
    spec = _spec({"value": "PESD3V3L1BA"}, net="USB_DP_CONN")
    spec["parts"].append({"ref": "R9", "value": "4k7", "symbol": "Device:R",
                          "footprint": "0402"})
    for n in spec["nets"]:
        if n["name"] in ("USB_DP_CONN", "VBUS"):
            n["nodes"].append(["R9", "1" if n["name"] == "VBUS" else "2"])
    _, row = _run(spec)
    assert (row["line_v"], row["verdict"], row["severity"]) == (5.0, "below_line", "error")
    assert row["source"]["line"] == "pull-up on USB_DP_CONN"


def test_a_battery_line_is_unchecked():
    _, row = _run(_spec({"value": "SMAJ5.0A"}, rename={"VBUS": "VBAT"}))
    assert row["verdict"] == "unchecked" and row["vrwm_v"] == 5.0


def test_a_fuse_has_no_rating():
    spec = _spec({"value": "500mA", "symbol": "Device:Polyfuse"})
    rep = check_connector_protection(graph_from_spec(spec))
    assert rep["clamp_ratings"] == []
    pin = next(p for p in rep["connectors"][0]["pins"] if p["pin"] == "A4")
    assert pin["protection"][0]["kind"] == "fuse" and "rating" not in pin["protection"][0]


@pytest.mark.parametrize("name, volts", [
    ("SMAJ5.0A", 5.0), ("SMBJ24CA-TR", 24.0), ("SMCJ33A", 33.0), ("SMBJ12", 12.0),
    ("SMF5.0A", 5.0), ("SMAJ15A-13-F", 15.0),
    ("P6KE15A", 12.8), ("1.5KE27CA", 23.1), ("P6KE6.8A", 5.8),   # named for breakdown
    ("PESD5V0S1BA", 5.0), ("PESD12VS1UB", 12.0), ("PESD3V3L4UG", 3.3), ("PTVS20VS1UR", 20.0),
    ("ESD9B5.0ST5G", 5.0), ("SZESD5Z3.3T1G", 3.3),
    # digits that are not a working voltage, or not certainly
    ("SMF4L5.0A", None), ("P6KE15", None), ("PESD1CAN", None), ("TPD4E05U06", None),
    ("TPD1E10B06", None), ("USBLC6-2SC6", None), ("ESD5Z12T1G", None), ("SMAJ", None),
    ("D_TVS", None), ("", None), (None, None),
])
def test_what_a_part_number_states(name, volts):
    assert vrwm_from_part_number(name) == volts


@pytest.mark.parametrize("vrwm, line, verdict", [
    (5.0, 5.0, "ok"), (4.99, 5.0, "below_line"), (11.0, 5.0, "ok"),
    (11.1, 5.0, "far_above_line"), (None, 5.0, "unchecked"), (5.0, None, "unchecked"),
])
def test_verdict_limits(vrwm, line, verdict):
    assert rate((vrwm, "a"), (line, "b"))["verdict"] == verdict


def test_project_input_reads_the_property_and_the_mpn():
    """A netlist carries no ratings block: the symbol's properties do."""
    def board(props: dict) -> NetGraph:
        return NetGraph.from_describe({
            "components": [
                {"ref": "J1", "value": "Jack", "lib_id": "Connector:Barrel_Jack"},
                {"ref": "D1", "value": "TVS", "lib_id": "Device:D_TVS", "properties": props}],
            "nets": [
                {"code": "1", "name": "+12V", "nodes": [
                    {"ref": "J1", "pin": "1", "pinfunction": None, "pintype": "passive"},
                    {"ref": "D1", "pin": "1", "pinfunction": "A1", "pintype": "passive"}]},
                {"code": "2", "name": "GND", "nodes": [
                    {"ref": "J1", "pin": "2", "pinfunction": None, "pintype": "passive"},
                    {"ref": "D1", "pin": "2", "pinfunction": "A2", "pintype": "passive"}]}]})

    def verdict(props):
        return check_connector_protection(board(props))["clamp_ratings"][0]["verdict"]

    assert verdict({"VRWM": "5V"}) == "below_line"
    assert verdict({"MPN": "SMBJ12A"}) == "ok"
    assert verdict({"VRWM": "see datasheet"}) == "unchecked"


def test_mcp_seam():
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(
        "check_connector_protection", {"spec": _spec({"value": "SMBJ24A"})}))
    out = out if isinstance(out, dict) else out[1]
    assert out["clamp_ratings"][0]["verdict"] == "far_above_line"
    assert out["warning_count"] == 1 and out["ratings_unchecked"] == 0
