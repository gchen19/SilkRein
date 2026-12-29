"""A capacitor to ground on every supply net of a chip (#701), judged on the schematic."""
from __future__ import annotations

from pathlib import Path

import pytest
from silkrein.analysis.analysis import NetGraph, annotate
from silkrein.analysis.analysis.decoupling_presence import check_decoupling_presence
from silkrein.server.verify_summary import bring_up

import kicad_mcp  # noqa: F401

BOTH = pytest.mark.parametrize("neutral", [False, True], ids=["named", "neutral"])
PARTS = {
    "U1": ("AP2112K-3.3", "Regulator_Linear:AP2112K-3.3"), "U2": ("BME280", "Sensor:BME280"),
    "U3": ("ESP32-WROOM-32E", "RF_Module:ESP32-WROOM-32E"),
    "U4": ("OPA197", "Amplifier_Operational:OPA197xD"),
    "J1": ("PWR", "Connector_Generic:Conn_01x02"), "FB1": ("600R", "Device:FerriteBead"),
}
NETS = {
    "VBUS": "J1.1 U1.1.VIN.power_in C1.1",
    "GND": "J1.2 U1.2.GND.power_in U2.1.GND.power_in C1.2 C2.2",
    "+3V3": "U1.5.VOUT.power_out U2.8.VDD.power_in U2.6.VDDIO.power_in C2.1",
}


def _described(neutral: bool = False, add: dict | None = None, **values: str) -> dict:
    """``add``: net -> more pins; ``values``: ref -> value, ``None`` to leave the part out."""
    text = {n: " ".join((NETS.get(n, ""), (add or {}).get(n, "")))
            for n in (*NETS, *(k for k in add or {} if k not in NETS))}
    nets = []
    for i, (name, pins) in enumerate(text.items(), 1):
        nodes = []
        for ref, pad, *more in (p.split(".") for p in pins.split()):
            fn, kind = more or (None, "passive")
            if values.get(ref, "") is not None:
                nodes.append({"ref": ref, "pin": pad, "pinfunction": fn, "pintype": kind})
        nets.append({"name": f"N{i}" if neutral else name, "code": i, "nodes": nodes})
    parts = []
    for ref in sorted({n["ref"] for net in nets for n in net["nodes"]}):
        value, lib = PARTS.get(ref, ("100nF", "Device:C") if ref[0] == "C" else
                               ("10k", "Device:R"))
        parts.append({"ref": ref, "value": values.get(ref, value), "lib_id": lib})
    return {"components": parts, "nets": nets}


def _check(**kw) -> dict:
    graph = NetGraph.from_describe(_described(**kw))
    annotate(graph)
    return check_decoupling_presence(graph)


def _row(rep: dict, pin: str) -> dict:
    return next(r for r in rep["supplies"] if pin in r["pins"])


@BOTH
def test_a_decoupled_board_is_clean(neutral):
    rep = _check(neutral=neutral)
    assert rep["status"] == "no_findings"
    assert [(r["pins"], r["capacitors"]) for r in rep["supplies"]] == [
        (["U2.8", "U2.6"], ["C2"]), (["U1.1"], ["C1"])][::-1 if neutral else 1]


@BOTH
@pytest.mark.parametrize(("kw", "refs", "words"), [
    ({"C2": None}, ["U2"], "supply of U2"), ({"C1": None}, ["U1"], "supply of U1"),
    ({"C2": "DNP"}, ["U2"], "C2 is marked as not fitted"),
    ({"C2": "10pF"}, ["U2"], "supply of U2"),
], ids=["sensor", "regulator_input", "dnp", "10pF"])
def test_a_supply_with_no_capacitor_is_a_warning(kw, refs, words, neutral):
    rep = _check(neutral=neutral, **kw)
    (row,) = rep["findings"]
    assert row["refs"] == refs and row["severity"] == "warning" and words in row["message"]


def test_it_is_presence_per_net_and_not_per_chip():
    """What it does not see: U4 has no capacitor of its own."""
    assert _check(add={"+3V3": "U4.7.V+.power_in"})["status"] == "no_findings"


@pytest.mark.parametrize(("part", "value", "status"), [
    ("FB1", "600R", "no_findings"), ("R1", "4.7", "no_findings"), ("R1", "10k", "findings")])
def test_a_capacitor_behind_a_bead_or_a_small_resistor(part, value, status):
    rep = _check(add={"+3V3": f"{part}.1", "VDDA": f"{part}.2 U4.7.V+.power_in",
                      "GND": "U4.4.V-.power_in"}, **{part: value})
    row = _row(rep, "U4.7")
    assert row["status"] == status and row.get("via") == (part if status != "findings" else None)


@BOTH
def test_a_capacitor_between_the_two_supplies_of_an_op_amp(neutral):
    add = {"VP": "U4.7.V+.power_in C5.1 J1.3", "VN": "U4.4.V-.power_in C5.2 J1.4"}
    rep = _check(neutral=neutral, add=add)
    assert _row(rep, "U4.7")["capacitors"] == _row(rep, "U4.4")["capacitors"] == ["C5"]
    assert len(_check(neutral=neutral, add=add, C5=None)["findings"]) == 2


@BOTH
def test_a_capacitor_between_two_positive_supplies_does_not_count(neutral):
    add = {"VX": "U4.7.V+.power_in C5.1 J1.3", "VY": "U4.8.VDDIO.power_in C5.2 J1.4",
           "GND": "U4.4.V-.power_in"}
    assert _row(_check(neutral=neutral, add=add), "U4.7")["status"] != "no_findings"


@pytest.mark.parametrize("name", ["-", "-IN", "VIN-"])
def test_a_capacitor_to_an_inverting_input_does_not_count(name):
    add = {"VX": "U4.7.V+.power_in C5.1 J1.3", "FB": f"U4.2.{name}.input C5.2 J1.4",
           "GND": "U4.4.V-.power_in"}
    assert _row(_check(add=add), "U4.7")["status"] != "no_findings"


@pytest.mark.parametrize("names", ["V+ V-", "+VS -VS", "VCC VEE", "V+ VA-"])
def test_the_two_supplies_of_an_amplifier_by_other_names(names):
    high, low = names.split()
    rep = _check(add={"VP": f"U4.7.{high}.power_in C5.1", "VN": f"U4.4.{low}.power_in C5.2"})
    assert rep["status"] == "no_findings" and len(rep["supplies"]) == 4


@pytest.mark.parametrize(("part", "add", "values"), [
    ("C8", {"VX": "U4.7.V+.power_in C8.1 C8.2 J1.4", "GND": "U4.4.V-.power_in C8.7 C8.8"}, {}),
    ("R1", {"VX": "U4.7.V+.power_in R1.1", "+3V3": "R1.2", "GND": "U4.4.V-.power_in"},
     {"R1": "10mR"}),
], ids=["capacitor_network", "unread_shunt"])
def test_a_part_that_cannot_be_read_is_no_finding(part, add, values):
    row = _row(_check(add=add, **values), "U4.7")
    assert row["status"] == "not_assessed" and part in row["reason"] and row["needs"]


def test_what_cannot_be_told_is_said():
    module = _check(add={"VMOD": "U3.2.VDD.power_in J1.3"})
    assert module["status"] == "partly_assessed" and "module" in module["not_assessed"][0]["reason"]
    far = _check(add={"VX": "U4.7.V+.power_in C5.1", "SENSE": "C5.2 R1.1"})
    assert "C5" in far["not_assessed"][0]["reason"]
    untyped = {"VX": "U4.7.VCC.passive J1.3"}
    assert "no pin typed" in _check(add=untyped)["not_assessed"][0]["reason"]
    # the answer does not hang on the type when the capacitor is there
    assert _check(add={**untyped, "VX": untyped["VX"] + " C5.1", "GND": "C5.2"})[
        "status"] == "no_findings"


def test_what_is_no_supply_is_left_out():
    rep = _check(add={"SW": "U4.1.SW.power_in", "BST": "U4.2.BOOT.power_in",
                      "unconnected-(U4-V+-Pad7)": "U4.7.V+.power_in",
                      "VJ": "J1.5.VCC.power_in", "GND": "U4.4.V-.power_in"})
    assert rep["status"] == "no_findings" and len(rep["supplies"]) == 2


def test_a_board_with_no_chip_is_not_a_pass():
    rep = _check(U1=None, U2=None)
    assert rep["status"] == "not_assessed" and rep["none_found"] is True and rep["reason"]


def test_the_row_of_verify():
    def row(**kw):
        return bring_up(Path("b.kicad_sch"), lambda _p: _described(**kw))["checks"][
            "decoupling_presence"]
    assert row() == {"status": "no_findings", "findings": 0, "looked_at": 2,
                     "tool": "enhanced_erc_report"}
    wrong = row(C2=None)
    assert wrong["findings"] == 1 and wrong["worst"][0]["refs"] == ["U2"]
