"""Phase 14d, Thread C — topology-derived net classes in the emitted .kicad_pro.

When a spec carries a ``board`` config, ``build_project`` now classifies the
nets by name (power / ground / high-current / diff-pair) and writes per-net-class
rules + ``netclass_patterns`` into the project, so the autorouter honors them —
the thing only hand-authored projects (or a manual ``derive_layout_rules`` pass)
could do before.

The bridge (``circuit_to_netgraph``) reuses the existing, tested name-based
classifier: no pin-function metadata is needed on the authored spec. These tests
pin (a) the bridge, (b) the classification, (c) the .kicad_pro merge with the
Default class kept first + fab geometry, and (d) the board-less byte-identical
canary.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from silkrein.layout.authoring.pcb.board_net_names import followed_names

from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.circuit_to_netgraph import (
    circuit_to_netgraph, derive_circuit_layout_rules,
)
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


# Two 8-pin parts so the schematic side has valid pins for a USB pair + rails.
USB_LINK = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
        {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]},
    ],
    "nets": [
        {"name": "+5V",    "nodes": [["U1", "1"], ["J1", "1"]]},
        {"name": "+3V3",   "nodes": [["U1", "2"], ["J1", "2"]]},
        {"name": "GND",    "nodes": [["U1", "3"], ["J1", "3"]]},
        {"name": "USB_DP", "nodes": [["U1", "4"], ["J1", "4"]]},
        {"name": "USB_DM", "nodes": [["U1", "5"], ["J1", "5"]]},
        {"name": "SDA",    "nodes": [["U1", "6"], ["J1", "6"]]},
    ],
}

# Board-less twin (no "board" key).
PLAIN = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [100, 52]},
    ],
    "nets": [
        {"name": "VIN",  "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"]]},
    ],
}


def _with_board(spec: dict, board: dict) -> dict:
    return {**spec, "board": board}


# --- the bridge -------------------------------------------------------------

def test_bridge_builds_components_and_nets():
    g = circuit_to_netgraph(parse_spec(USB_LINK))
    assert set(g.components) == {"U1", "J1"}
    assert g.components["U1"]["value"] == "MCU"
    assert set(g.nets) == {"+5V", "+3V3", "GND", "USB_DP", "USB_DM", "SDA"}
    # pin_to_net resolves both ends of a net.
    assert g.net_of("U1", "4") == "USB_DP"
    assert g.net_of("J1", "5") == "USB_DM"
    # nodes carry no pin function (authored spec) — that's fine for name rules.
    assert g.nodes_on("GND")[0]["pinfunction"] is None


def test_derive_classifies_without_pin_metadata():
    patch = derive_circuit_layout_rules(parse_spec(USB_LINK))
    by_net = {a.pattern: a.netclass for a in patch.assignments}
    assert by_net["+5V"] == "HighCurrent_Power"
    assert by_net["+3V3"] == "Power"
    assert by_net["GND"] == "Ground"
    assert by_net["USB_DP"] == "DiffPair_USB"
    assert by_net["USB_DM"] == "DiffPair_USB"
    # SDA stays on Default (no explicit assignment).
    assert "SDA" not in by_net


def test_derive_is_deterministic():
    a = derive_circuit_layout_rules(parse_spec(USB_LINK))
    b = derive_circuit_layout_rules(parse_spec(USB_LINK))
    assert a.to_dict() == b.to_dict()


# --- .kicad_pro merge -------------------------------------------------------

def _net_settings(tmp_path: Path, spec: dict, name: str = "proj") -> dict:
    build_project(spec, tmp_path, project_name=name)
    return json.loads((tmp_path / f"{name}.kicad_pro").read_text())


def _on_board(tmp_path: Path, spec: dict, net: str, name: str = "proj") -> str:
    """The board's name of a net: the one its sheet gives it (#366)."""
    names = followed_names(parse_spec(spec), tmp_path / f"{name}.kicad_pcb")
    return names.get(net, net)


def test_pro_carries_derived_classes(tmp_path: Path):
    pro = _net_settings(tmp_path, _with_board(
        USB_LINK, {"layers": 4, "fab_profile": "jlcpcb_4layer"}))
    ns = pro["net_settings"]
    names = [c["name"] for c in ns["classes"]]
    # Default first; the derived classes present.
    assert names[0] == "Default"
    assert {"HighCurrent_Power", "DiffPair_USB", "Ground", "Power"} <= set(names)
    patterns = {p["pattern"]: p["netclass"] for p in ns["netclass_patterns"]}
    assert patterns[_on_board(tmp_path, USB_LINK, "USB_DP")] == "DiffPair_USB"
    assert patterns["GND"] == "Ground"
    assert patterns["+5V"] == "HighCurrent_Power"


def test_default_class_keeps_fab_geometry(tmp_path: Path):
    """The derived patch's own Default is overridden with the board's resolved
    design rules — the autorouter's catch-all matches the fab."""
    pro = _net_settings(tmp_path, _with_board(
        USB_LINK, {"layers": 4, "fab_profile": "jlcpcb_4layer",
                   "design_rules": {"default_track_width_mm": 0.25}}))
    default = pro["net_settings"]["classes"][0]
    assert default["name"] == "Default"
    assert default["track_width"] == pytest.approx(0.25)
    assert default["clearance"] == pytest.approx(0.15)


def test_diff_pair_class_has_controlled_impedance_geometry(tmp_path: Path):
    pro = _net_settings(tmp_path, _with_board(
        USB_LINK, {"layers": 4, "fab_profile": "jlcpcb_4layer"}))
    dpc = next(c for c in pro["net_settings"]["classes"]
               if c["name"] == "DiffPair_USB")
    assert dpc["diff_pair_gap"] == pytest.approx(0.15)
    assert dpc["diff_pair_width"] == pytest.approx(0.20)


def test_power_only_board_still_gets_power_ground(tmp_path: Path):
    """No diff pair, just rails — still classifies power + ground."""
    pro = _net_settings(tmp_path, _with_board(
        PLAIN, {"layers": 2, "fab_profile": "jlcpcb_2layer"}))
    names = {c["name"] for c in pro["net_settings"]["classes"]}
    assert "Ground" in names and "Power" in names
    patterns = {p["pattern"]: p["netclass"] for p in pro["net_settings"]["netclass_patterns"]}
    assert patterns["GND"] == "Ground"
    assert patterns["VIN"] == "Power"
    assert patterns[_on_board(tmp_path, PLAIN, "VOUT")] == "Power"


# --- canary -----------------------------------------------------------------

def test_board_less_has_no_net_settings(tmp_path: Path):
    pro = _net_settings(tmp_path, PLAIN)
    assert "net_settings" not in pro


def test_pro_is_deterministic(tmp_path: Path):
    a = _net_settings(tmp_path, _with_board(
        USB_LINK, {"layers": 4, "fab_profile": "jlcpcb_4layer"}), name="a")
    b = _net_settings(tmp_path, _with_board(
        USB_LINK, {"layers": 4, "fab_profile": "jlcpcb_4layer"}), name="b")
    assert a["net_settings"] == b["net_settings"]


# --- DRC stays clean with the extra classes ---------------------------------

def test_derived_classes_drc_clean(cli: KiCadCli, tmp_path: Path):
    build_project(_with_board(USB_LINK, {"layers": 4, "fab_profile": "jlcpcb_4layer"}),
                  tmp_path, project_name="ncdrc")
    pcb = tmp_path / "ncdrc.kicad_pcb"
    res = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    assert "invalid_layer" not in types and "invalid_outline" not in types
