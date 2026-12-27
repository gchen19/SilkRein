"""#855 — an ESD clamp counts as protection only when it returns to ground.

A USBLC6-2SC6 with VBUS on its steering pin was credited with its GND pin open, on a
net that reaches only a test point, or on +3V3: it cannot shunt a strike anywhere.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from kicad_mcp.analysis.connector_protection import check_connector_protection
from kicad_mcp.analysis.graph import NetGraph
from kicad_mcp.authoring.connector_graph import graph_from_spec

FIXTURE = (Path(__file__).resolve().parent
           / "datasets/hand_authored_references/usb_front_end_c/spec.json")


def _spec(moves: dict | None = None, part: dict | None = None,
          nodes: dict | None = None, extra: list | None = None) -> dict:
    """The fixture (USBLC6-2SC6 as U2, pin 2 = GND, pin 5 = VBUS) with pins of U2 moved
    (``None`` = open), or with U2 replaced by ``part`` on ``nodes``."""
    out = copy.deepcopy(json.loads(FIXTURE.read_text()))
    if part is not None:
        out["parts"] = [p for p in out["parts"] if p["ref"] != "U2"]
        out["parts"].append({"ref": "D9", "footprint": "0402", **part})
    out["parts"] += extra or []
    nets = {n["name"]: n["nodes"] for n in out["nets"]}

    def put(node, net):
        if net:
            nets.setdefault(net, []).append(node)
    for nodes_on in nets.values():
        nodes_on[:] = [n for n in nodes_on if not (
            n[0] == "U2" and (part is not None or n[1] in (moves or {})))]
    for pin, net in (moves or {}).items():
        put(["U2", pin], net)
    for net, pins in (nodes or {}).items():
        for node in pins:
            put(node, net)
    out["nets"] = [{"name": k, "nodes": v} for k, v in nets.items()]
    return out


def _run(*args, **kw) -> dict:
    return check_connector_protection(graph_from_spec(_spec(*args, **kw)))


def _part(rep: dict) -> dict:
    return next(p for p in rep["protection_parts"] if p["ref"] in ("U2", "D9"))


TP = [{"ref": "TP9", "value": "TP", "symbol": "Connector:TestPoint", "footprint": "0402"}]


@pytest.mark.parametrize("kw, state, said", [
    ({"moves": {"2": None}}, "open", "(not connected)"),
    ({"moves": {"2": "NET_X"}, "extra": TP, "nodes": {"NET_X": [["TP9", "1"]]}},
     "open", "(on NET_X, which reaches no other part)"),
    ({"moves": {"2": "+3V3"}}, "not_ground", "(on +3V3)"),
])
def test_an_array_whose_gnd_pin_is_not_on_ground_protects_nothing(kw, state, said):
    rep = _run(**kw)
    assert _part(rep)["return"] == state and _part(rep)["shunts"] is False
    [row] = rep["clamp_returns"]
    assert (row["ref"], row["severity"], row["return"]) == ("U2", "error", state)
    assert [(p["pin"], p["name"]) for p in row["return_pins"]] == [("2", "GND")]
    assert "U2 (USBLC6-2SC6) is on" in row["detail"]
    assert f"its GND pin 2 is not on a ground net {said}: it protects nothing" in row["detail"]
    errors = {u["pin"] for u in rep["unprotected"] if u["severity"] == "error"}
    assert errors == {"A6", "B6", "A7", "B7"}
    assert rep["error_count"] == 5
    assert all("GND pin 2 is not on a ground net" in u["detail"] for u in rep["unprotected"])


def test_the_good_array_stays_clean():
    rep = _run()
    assert rep["error_count"] == 0 and rep["clamp_returns"] == [] and rep["unprotected"] == []
    assert _part(rep)["return"] == "ground"


def test_the_steering_pin_may_be_open():
    rep = _run(moves={"5": None})
    assert rep["error_count"] == 0 and _part(rep)["return"] == "ground"


@pytest.mark.parametrize("symbol", ["Device:D_TVS", None])
def test_a_two_pin_bidirectional_tvs_to_ground_passes(symbol):
    part = {"value": "PESD5V0S1BA", **({"symbol": symbol} if symbol else {})}
    for line, back in (("1", "2"), ("2", "1")):          # it has no direction
        rep = _run(part=part, nodes={"USB_DP_CONN": [["D9", line]], "GND": [["D9", back]]})
        pins = {p["pin"]: p["status"] for c in rep["connectors"] for p in c["pins"]}
        assert pins["A6"] == pins["B6"] == "protected"
        assert rep["clamp_returns"] == []


def test_a_two_pin_clamp_from_a_line_to_a_rail_is_not_counted():
    rep = _run(part={"value": "PESD5V0S1BA", "symbol": "Device:D_TVS"},
               nodes={"USB_DP_CONN": [["D9", "1"]], "+3V3": [["D9", "2"]]})
    assert _part(rep)["return"] == "not_ground"
    assert {"A6", "B6"} <= {u["pin"] for u in rep["unprotected"]}
    assert rep["clamp_returns"] == []           # it names no return pin: no wiring error of its own
    [a6] = [u for u in rep["unprotected"] if u["pin"] == "A6"]
    assert "D9 (PESD5V0S1BA) is on USB_DP_CONN but has no pin on a ground net" in a6["detail"]


def test_the_common_anode_of_an_array_is_its_return():
    """SP0503BAHT: A = 1, K = 2..4. An unused K tied to ground is no return."""
    part = {"value": "SP0503BAHT", "symbol": "Power_Protection:SP0503BAHT"}
    lines = {"USB_DP_CONN": [["D9", "2"]], "USB_DM_CONN": [["D9", "3"]]}
    good = _run(part=part, nodes={**lines, "GND": [["D9", "1"]]})
    assert good["error_count"] == 0
    bad = _run(part=part, nodes={**lines, "GND": [["D9", "4"]]})
    assert _part(bad)["return"] == "open"
    assert "A pin 1 is not on a ground net" in bad["clamp_returns"][0]["detail"]


@pytest.mark.parametrize("net", ["USB_GND", "SHIELD", "CHASSIS", "AGND"])
def test_a_clamp_may_return_to_another_ground(net):
    rep = _run(moves={"2": net}, extra=[{"ref": "C99", "value": "1nF", "symbol": "Device:C",
                                         "footprint": "0402"}],
               nodes={net: [["C99", "1"]], "GND": [["C99", "2"]]})
    assert rep["error_count"] == 0, rep["clamp_returns"]


def _netlist(gnd_net: str, others: list) -> NetGraph:
    """A netlist as kicad-cli writes it: an open pin sits on an ``unconnected-`` net."""
    def node(ref, pin, name):
        return {"ref": ref, "pin": pin, "pinfunction": name, "pintype": "passive"}
    nets = {"/D+": [node("J1", "3", "D+"), node("D2", "1", "I/O1"), node("U1", "6", "D+")],
            "VBUS": [node("J1", "1", "VBUS"), node("D2", "5", "VBUS")],
            "RTN": [node("J1", "4", "GND"), node("U1", "5", "VSS")]}
    nets.setdefault(gnd_net, []).append(node("D2", "2", "GND"))
    nets[gnd_net] += others
    return NetGraph.from_describe({
        "components": [
            {"ref": "J1", "value": "USB_B", "lib_id": "Connector:USB_B"},
            {"ref": "D2", "value": "USBLC6-2SC6", "lib_id": "Power_Protection:USBLC6-2SC6"},
            {"ref": "U1", "value": "MCU", "lib_id": "MCU:X"}],
        "nets": [{"code": str(i), "name": n, "nodes": v} for i, (n, v) in enumerate(nets.items())]})


def test_a_netlists_unconnected_pin_is_open():
    rep = check_connector_protection(_netlist("unconnected-(D2-GND-Pad2)", []))
    assert rep["clamp_returns"][0]["return"] == "open" and rep["error_count"] == 2


def test_the_net_of_the_connectors_own_ground_pin_is_a_ground():
    assert check_connector_protection(_netlist("RTN", []))["error_count"] == 0


def test_a_dead_clamp_beside_a_good_one_is_still_named():
    spec = _spec(moves={"2": "+3V3"})
    spec["parts"].append({"ref": "D9", "value": "PRTR5V0U2X", "footprint": "SOT-143"})
    for net in spec["nets"]:
        for name, pin in (("GND", "1"), ("USB_DP_CONN", "2"), ("USB_DM_CONN", "3"), ("VBUS", "4")):
            if net["name"] == name:
                net["nodes"].append(["D9", pin])
    rep = check_connector_protection(graph_from_spec(spec))
    assert rep["unprotected"] == [] and rep["error_count"] == 1
    assert rep["clamp_returns"][0]["ref"] == "U2"


def test_the_design_review_row_carries_it():
    from types import SimpleNamespace

    from silkrein.server import design_review_rows as rows
    graph = graph_from_spec(_spec(moves={"2": None}))
    row = rows.connector_protection(SimpleNamespace(
        sch="x", args=lambda _name: {}, graph=lambda: (graph, None)))
    assert (row["status"], row["findings"]) == ("findings", 5)
