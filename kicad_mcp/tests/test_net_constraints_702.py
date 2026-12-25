"""#702 — what a net declares about itself reaches the project, DRC and the net graph.

Before: ``diff_pair_with``, ``impedance_ohm``, ``max_length_mm``, ``net_class`` and
``voltage_v`` on a net were unknown keys. Pairs and rail voltages came from net names
only, so ``LANE_A`` / ``SIG_B`` was no pair and ``MOTOR_SUPPLY`` was a signal of
unknown voltage.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.analysis.analysis import NetGraph, annotate
from silkrein.analysis.analysis.clamp_rating import line_voltage
from silkrein.analysis.analysis.declared_nets import board_rail_voltages, declared_voltage
from silkrein.analysis.analysis.derating import _net_voltage
from silkrein.analysis.analysis.pin_voltage import (
    build_pin_voltage_overlay,
    check_pin_voltage_tolerance,
)
from silkrein.analysis.authoring.circuit_to_netgraph import circuit_to_netgraph
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.authoring.authoring.stackup_recommend import _targets
from silkrein.core.authoring.net_constraints import (
    CONSTRAINTS_VAR,
    for_graph_nets,
    net_constraints,
    project_net_constraints,
)
from silkrein.core.schematic import describe_project
from silkrein.layout.authoring.net_settings import _board_net_settings
from silkrein.layout.authoring.pcb.auto_net_follow import follow_in_sidecars
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

CI = {"layers": 4, "fab_profile": "jlcpcb_4layer", "size_mm": [60, 50],
      "origin_mm": [85, 25], "controlled_impedance": True}
PLAIN = {k: v for k, v in CI.items() if k != "controlled_impedance"}


def _spec(nets: dict[str, dict], board: dict | None = PLAIN) -> dict:
    """Two 8-pin headers joined pin to pin, one net per pin."""
    spec = {
        "parts": [{"ref": ref, "value": "H", "footprint": "PinHeader_1x08",
                   "symbol": "Connector_Generic:Conn_01x08", "at_mm": [x, 50],
                   "pcb_at_mm": [x, 50]} for ref, x in (("J1", 100), ("J2", 130))],
        "nets": [{"name": name, "nodes": [["J1", str(i)], ["J2", str(i)]], **extra}
                 for i, (name, extra) in enumerate(nets.items(), 1)]}
    if board is not None:
        spec["board"] = copy.deepcopy(board)
    return spec


def _build(out: Path, spec: dict, **kw) -> dict:
    kw = {"schematic": False, "place_board": False, **kw}
    return build_project(spec, out, project_name="p", **kw)


def _dru(out: Path) -> str:
    path = out / "p.kicad_dru"
    return path.read_text() if path.exists() else ""


def _ns(spec: dict) -> tuple[dict[str, str], dict[str, dict]]:
    ns = _board_net_settings(parse_spec(spec))
    return ({p["pattern"]: p["netclass"] for p in ns["netclass_patterns"]},
            {c["name"]: c for c in ns["classes"]})


def _tags(spec: dict, **kw) -> dict:
    graph = circuit_to_netgraph(parse_spec(spec))
    annotate(graph, **kw)
    return graph.net_tags


# --- refused --------------------------------------------------------------------

@pytest.mark.parametrize(("nets", "said"), [
    ({"A": {"diff_pair_with": "Z"}}, "not another net"),
    ({"A": {"diff_pair_with": "A"}}, "not another net"),
    ({"A": {"diff_pair_with": "B"}, "B": {"diff_pair_with": "C"}, "C": {}}, "paired with both"),
    ({"A": {"diff_pair_with": "C"}, "B": {"diff_pair_with": "C"}, "C": {}}, "paired with both"),
    ({"A": {"diff_pair_with": "B", "impedance_ohm": 90}, "B": {"impedance_ohm": 100}},
     r"\[90.0, 100.0\]"),
    ({"A": {"diff_pair_with": "B", "net_class": "X"}, "B": {"net_class": "Y"}}, "two net classes"),
    ({"A": {"diff_pair_with": "B", "voltage_v": 5}, "B": {}}, "no supply rail"),
    ({"A": {"net_class": "short"}}, "length_class value"),
    ({"A": {"net_class": "a,b"}}, "letters, digits"),
    ({"A": {"net_class": 3}}, "a net class name"),
    ({"A": {"voltage_v": 0}}, "other than zero"),
    ({"A": {"voltage_v": True}}, "volts"),
    ({"A": {"max_length_mm": -1}}, "above zero"),
    ({"A": {"impedance_ohm": "fifty"}}, "ohms"),
    ({"A": {"impedance_ohm": float("nan")}}, "ohms"),
])
def test_a_contradiction_is_refused_by_name(nets, said):
    with pytest.raises(ValueError, match=said):
        parse_spec(_spec(nets))


# --- nothing declared, nothing written ------------------------------------------

@pytest.mark.parametrize("board", [None, PLAIN, CI])
def test_a_spec_without_the_fields_carries_no_trace_of_them(tmp_path, board):
    circuit = parse_spec(_spec({"GND": {}, "+3V3": {}, "USB_D+": {}, "USB_D-": {}}, board))
    assert net_constraints(circuit) == {}
    _build(tmp_path, _spec({"GND": {}, "+3V3": {}, "USB_D+": {}, "USB_D-": {}}, board))
    pro = json.loads((tmp_path / "p.kicad_pro").read_text())
    assert CONSTRAINTS_VAR not in pro["text_variables"]
    assert ("net_settings" in pro) == (board is not None)
    assert "max_length" not in _dru(tmp_path)


# --- pairs and impedance --------------------------------------------------------

def test_a_declared_pair_gets_its_own_solved_class_whatever_it_is_called(tmp_path):
    spec = _spec({"USB_D+": {}, "USB_D-": {}, "LANE_A": {"diff_pair_with": "SIG_B"},
                  "SIG_B": {"impedance_ohm": 100}, "RF": {"impedance_ohm": 50}}, CI)
    res = _build(tmp_path, spec)
    pro = json.loads((tmp_path / "p.kicad_pro").read_text())
    class_of = {p["pattern"]: p["netclass"] for p in pro["net_settings"]["netclass_patterns"]}
    own = "DiffPair_LANE_A_SIG_B"
    assert class_of["LANE_A"] == class_of["SIG_B"] == own
    assert class_of["USB_D+"] == "DiffPair_USB"
    assert class_of["RF"] == "Z50_RF"
    rows = {r["netclass"]: r for r in res["diff_pair_impedance"]}
    assert rows[own]["zdiff_ohm"] == 100 and rows[own]["pairs"] == [["LANE_A", "SIG_B"]]
    assert abs(rows[own]["achieved_zdiff_ohm"] - 100) < 2
    assert rows["DiffPair_USB"]["zdiff_ohm"] == 90          # its default is untouched
    dru = _dru(tmp_path)
    assert f'(rule "zdiff100_{own}"' in dru
    assert "A.NetName == 'LANE_A' || A.NetName == 'SIG_B'" in dru
    assert '(rule "z50_RF"' in dru


def test_an_impedance_the_board_block_gives_too_must_agree():
    board = {**CI, "impedance_targets": [{"net": "RF", "z0": 50, "layer": "F.Cu"}]}
    assert parse_spec(_spec({"RF": {"impedance_ohm": 50}}, board)).board.impedance_targets == [
        {"net": "RF", "z0": 50, "layer": "F.Cu"}]
    with pytest.raises(ValueError, match="declare it once"):
        parse_spec(_spec({"RF": {"impedance_ohm": 75}}, board))


def test_impedance_without_controlled_impedance_is_said_not_built(tmp_path):
    res = _build(tmp_path, _spec({"A": {"diff_pair_with": "B", "impedance_ohm": 90}, "B": {}}))
    assert any("set controlled_impedance" in w for w in res["warnings"])
    assert any("holds its skew" in w for w in res["warnings"])
    dru = _dru(tmp_path)
    assert "zdiff" not in dru
    assert dru.count("constraint skew") == 1
    assert project_net_constraints(tmp_path / "p.kicad_pcb")["B"] == {
        "diff_pair_with": "A", "impedance_ohm": 90.0}


def test_a_declared_partner_beats_the_name():
    tags = _tags(_spec({"TX_P": {"diff_pair_with": "RET"}, "TX_N": {}, "RET": {}}))
    assert tags["TX_P"].diff_partner == "RET" and tags["RET"].diff_partner == "TX_P"
    assert tags["TX_N"].diff_partner is None
    # ``VIDEO_P`` starts like a supply name
    tags = _tags(_spec({"VIDEO_P": {"diff_pair_with": "VIDEO_N"}, "VIDEO_N": {}}))
    assert {tags[n].kind for n in ("VIDEO_P", "VIDEO_N")} == {"signal"}


def test_the_stackup_advisor_reads_the_nets_impedance():
    single, diff = _targets(_spec({"RF": {"impedance_ohm": 50}, "A": {"diff_pair_with": "B"},
                                   "B": {"impedance_ohm": 100}}, None))
    assert single == [{"net": "RF", "z0": 50}]
    assert diff == [{"pair": ["A", "B"], "zdiff": 100}]


# --- net_class ------------------------------------------------------------------

def test_naming_a_class_keeps_the_width_the_net_had():
    nets = {"+3V3": {}, "MOTOR": {"current_a": 3.0}, "CLK": {}}
    was_of, was = _ns(_spec(nets))
    now_of, now = _ns(_spec({n: {**row, "net_class": f"My{i}"}
                             for i, (n, row) in enumerate(nets.items())}))
    for i, net in enumerate(nets):
        assert now_of[net] == f"My{i}"
        before = was[was_of.get(net, "Default")]
        for key in ("clearance", "track_width", "via_diameter", "via_drill"):
            assert now[f"My{i}"][key] == before[key], (net, key)
        assert now[f"My{i}"]["priority"] < now["Default"]["priority"]


def test_a_class_shared_by_unlike_nets_takes_the_wider_geometry():
    of, classes = _ns(_spec({"MOTOR": {"current_a": 3.0, "net_class": "Drive"},
                             "SENSE": {"net_class": "Drive"}}))
    alone_of, alone = _ns(_spec({"MOTOR": {"current_a": 3.0}, "SENSE": {}}))
    assert of == {"MOTOR": "Drive", "SENSE": "Drive"}
    assert classes["Drive"]["track_width"] == alone[alone_of["MOTOR"]]["track_width"]


def test_an_existing_class_is_joined_and_default_leaves_the_derived_one():
    of, classes = _ns(_spec({"+3V3": {"net_class": "Default"}, "+1V8": {}, "AUX": {
        "net_class": "Power"}}))
    assert of == {"+1V8": "Power", "AUX": "Power"}
    assert sum(1 for c in classes if c == "Power") == 1


def test_a_solved_pair_carries_its_rules_into_the_class_it_names(tmp_path):
    spec = _spec({"USB_D+": {"net_class": "HS"}, "USB_D-": {"net_class": "HS"}}, CI)
    res = _build(tmp_path, spec)
    (row,) = res["diff_pair_impedance"]
    assert row["netclass"] == "HS" and row["zdiff_ohm"] == 90
    dru = _dru(tmp_path)
    assert "A.NetClass == 'HS'" in dru and "DiffPair_USB" not in dru


def test_a_net_that_cannot_join_without_losing_its_impedance_stays_and_is_named(tmp_path):
    spec = _spec({"RF": {"impedance_ohm": 50, "net_class": "Radio"},
                  "CTRL": {"net_class": "Radio"}}, CI)
    res = _build(tmp_path, spec)
    of, _ = _ns(spec)
    assert of == {"RF": "Z50_RF", "CTRL": "Radio"}
    assert any("'RF' names net class 'Radio' but is in 'Z50_RF'" in w for w in res["warnings"])


def test_a_board_less_spec_that_names_a_class_gets_net_settings(tmp_path):
    _build(tmp_path, _spec({"CLK": {"net_class": "Fast", "max_length_mm": 20}}, None))
    pro = json.loads((tmp_path / "p.kicad_pro").read_text())
    assert {"pattern": "CLK", "netclass": "Fast"} in pro["net_settings"]["netclass_patterns"]
    assert "(constraint length (max 20mm))" in _dru(tmp_path)


# --- max_length_mm, judged by KiCad ---------------------------------------------

@needs_cli
@pytest.mark.parametrize(("limit", "too_long"), [(25, True), (35, False)])
def test_kicad_reports_a_track_longer_than_the_net_allows(tmp_path, limit, too_long):
    _build(tmp_path, _spec({"CLK": {"max_length_mm": limit}, "OTHER": {}}))
    pcb = tmp_path / "p.kicad_pcb"
    text = pcb.read_text()
    net = re.search(r'\(net (\d+) "CLK"\)', text)[1]
    y = 50 + float(re.search(r'\(pad "1" \w+ \w+\s+\(at \S+ ([^\s)]+)', text)[1])
    seg = (f'\t(segment (start 100 {y}) (end 130 {y}) (width 0.2) (layer "F.Cu") '
           f'(net {net}))\n')                                  # pin 1 to pin 1, 30 mm
    pcb.write_text(text.rstrip()[:-1] + seg + ")\n")
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    kinds = [v["type"] for v in json.loads(out.read_text())["violations"]]
    assert ("length_out_of_range" in kinds) is too_long, kinds


# --- voltage_v ------------------------------------------------------------------

def test_a_declared_voltage_replaces_the_name_and_makes_a_rail():
    spec = _spec({"VBAT": {"voltage_v": 12}, "MOTOR_SUPPLY": {"voltage_v": 24},
                  "NEG": {"voltage_v": -5}, "+3V3": {}, "GND": {"voltage_v": 1}})
    tags = _tags(spec)
    assert {n: (t.kind, t.voltage_nominal_v) for n, t in tags.items()} == {
        "VBAT": ("power", 12.0), "MOTOR_SUPPLY": ("power", 24.0), "NEG": ("power", -5.0),
        "+3V3": ("power", 3.3), "GND": ("ground", None)}
    assert tags["VBAT"].sources["voltage_nominal_v"] == "spec"
    assert _ns(spec)[0]["MOTOR_SUPPLY"] == "Power"


def test_a_callers_rail_voltage_beats_the_specs():
    spec = _spec({"VBAT": {"voltage_v": 12}, "RAIL": {}})
    tags = _tags(spec, rail_voltages={"VBAT": 14.4, "RAIL": 9})
    assert tags["VBAT"].voltage_nominal_v == 14.4
    assert (tags["RAIL"].kind, tags["RAIL"].voltage_nominal_v) == ("power", 9.0)
    assert tags["RAIL"].sources["voltage_nominal_v"] == "caller"


def test_a_ground_that_declares_a_voltage_is_said(tmp_path):
    res = _build(tmp_path, _spec({"GND": {"voltage_v": 5}, "A": {}}))
    assert any("named as a ground" in w for w in res["warnings"])


def test_a_negative_rail_makes_no_false_violation():
    def node(ref, pin, name, kind):
        return {"ref": ref, "pin": pin, "pinfunction": name, "pintype": kind}
    graph = NetGraph.from_describe({
        "components": [{"ref": "U1", "value": "OPA"}],
        "nets": [{"code": "1", "name": "VNEG", "nodes": [node("U1", "4", "V-", "power_in")]},
                 {"code": "2", "name": "+12V", "nodes": [node("U1", "8", "V+", "power_in")]},
                 {"code": "3", "name": "SHDN_TIE", "nodes": [node("U1", "5", "EN", "input")]}],
        "net_constraints": {"VNEG": {"voltage_v": -12.0}, "SHDN_TIE": {"voltage_v": -12.0}}})
    annotate(graph)
    got = check_pin_voltage_tolerance(graph, build_pin_voltage_overlay(graph))
    assert got["violations"] == got["warnings"] == []


def test_derating_and_clamp_ratings_read_the_declared_voltage():
    circuit = parse_spec(_spec({"VBAT": {"voltage_v": 12}}))
    assert _net_voltage(circuit.nets[0]) == 12.0
    graph = circuit_to_netgraph(circuit)
    annotate(graph)
    assert declared_voltage(graph, "VBAT") == 12.0
    # by name alone a battery is not a voltage anyone stated
    assert line_voltage(graph, ["VBAT"], [], lambda _n: True) == (
        12.0, "declared voltage of VBAT")


def test_a_board_tool_reads_the_record_beside_the_board(tmp_path):
    _build(tmp_path, _spec({"VBAT": {"voltage_v": 12}, "NEG": {"voltage_v": -5}, "A": {}}))
    pcb = tmp_path / "p.kicad_pcb"
    assert board_rail_voltages(pcb, ["VBAT", "NEG", "A"]) == {"VBAT": 12.0, "NEG": 5.0}
    assert board_rail_voltages(pcb, ["VBAT"], {"VBAT": 14}) == {"VBAT": 14}
    assert board_rail_voltages(tmp_path / "none.kicad_pcb", ["VBAT"]) == {}


# --- the record -----------------------------------------------------------------

@needs_cli
def test_the_graph_of_the_emitted_project_carries_every_field(tmp_path):
    _build(tmp_path, _spec({"MOTOR_SUPPLY": {"voltage_v": 24}, "LANE_A": {
        "diff_pair_with": "SIG_B", "impedance_ohm": 100}, "SIG_B": {}, "CLK": {
        "max_length_mm": 20, "net_class": "Fast"}, "GND": {}}, CI), schematic=True)
    graph = NetGraph.from_describe(describe_project(tmp_path / "p.kicad_pro"))
    annotate(graph)
    # a small sheet may draw these as sheet-local labels (``/CLK``): look up by leaf
    tags = {name.rsplit("/", 1)[-1]: t for name, t in graph.net_tags.items()}
    assert (tags["MOTOR_SUPPLY"].kind, tags["MOTOR_SUPPLY"].voltage_nominal_v) == ("power", 24.0)
    assert tags["SIG_B"].diff_partner.rsplit("/", 1)[-1] == "LANE_A"
    assert tags["SIG_B"].impedance_ohm == 100.0
    assert (tags["CLK"].max_length_mm, tags["CLK"].net_class) == (20.0, "Fast")


def test_a_sheet_local_net_is_found_by_its_leaf_unless_two_sheets_share_it():
    row = {"SIG": {"diff_pair_with": "RET"}, "RET": {"diff_pair_with": "SIG"},
           "X": {"voltage_v": 5}}
    names = ["/a/SIG", "/a/RET", "/a/X", "/b/X"]
    assert for_graph_nets(row, names) == {"/a/SIG": {"diff_pair_with": "/a/RET"},
                                          "/a/RET": {"diff_pair_with": "/a/SIG"}}


def test_the_record_follows_a_net_kicad_renames(tmp_path):
    _build(tmp_path, _spec({"Net-(J1-Pad1)": {"max_length_mm": 9}, "A": {}}))
    pcb = tmp_path / "p.kicad_pcb"
    follow_in_sidecars(pcb, [{"spec_net": "Net-(J1-Pad1)", "board_net": "Net-(J1-Pin_1)"}])
    assert project_net_constraints(pcb) == {"Net-(J1-Pin_1)": {"max_length_mm": 9.0}}
    assert "'Net-(J1-Pin_1)'" in _dru(tmp_path)
