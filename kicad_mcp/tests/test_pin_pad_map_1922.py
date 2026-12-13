"""SR-1922 — a discrete whose symbol numbers its pins with letters (``Q_NMOS``
G/D/S, ``Q_NPN`` B/C/E) on a footprint that numbers its pads (``SOT-23`` 1/2/3)
used to ship with every pad on net 0 and ``ok: True``. Every pad must now carry
its net, and a node that reaches no pad must be said out loud.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import build_pcb

SOT23 = "Package_TO_SOT_SMD:SOT-23"
REFERENCES = Path(__file__).parent / "datasets" / "hand_authored_references"

# symbol → {letter pin: net}; and the pad each letter lands on (SOT-23 pinout).
CASES = {
    "Device:Q_NMOS": ({"G": "CTRL", "D": "OUT", "S": "GND"}, {"G": "1", "S": "2", "D": "3"}),
    "Device:Q_PMOS": ({"G": "CTRL", "D": "OUT", "S": "VIN"}, {"G": "1", "S": "2", "D": "3"}),
    "Device:Q_NPN": ({"B": "CTRL", "C": "OUT", "E": "GND"}, {"B": "1", "E": "2", "C": "3"}),
    "Device:Q_PNP": ({"B": "CTRL", "C": "OUT", "E": "VIN"}, {"B": "1", "E": "2", "C": "3"}),
}


def _spec(symbol: str, pin_nets: dict[str, str], **q_extra) -> dict:
    nets: dict[str, list] = {}
    for pin, net in pin_nets.items():
        nets.setdefault(net, []).append(["Q1", pin])
    # A resistor on every net, so each one has two nodes.
    parts = [{"ref": "Q1", "value": "Q", "symbol": symbol, "footprint": SOT23,
              "at_mm": [100.0, 50.0], **q_extra}]
    for i, net in enumerate(sorted(nets), start=1):
        parts.append({"ref": f"R{i}", "value": "10k", "symbol": "Device:R",
                      "footprint": "Resistor_SMD:R_0402_1005Metric",
                      "at_mm": [100.0 + 5 * i, 60.0]})
        nets[net].append([f"R{i}", "1"])
    return {"parts": parts,
            "nets": [{"name": n, "nodes": nodes} for n, nodes in sorted(nets.items())]}


def _pad_nets(pcb_text: str, ref: str) -> dict[str, str | None]:
    for m in re.finditer(r'\(footprint "[^"]+"(.*?)\n\t\)\n', pcb_text, re.DOTALL):
        body = m.group(1)
        if f'(property "Reference" "{ref}"' not in body:
            continue
        out = {}
        for pm in re.finditer(r'\(pad "([^"]*)"(.*?)(?=\n\t\t\(pad |\Z)', body, re.DOTALL):
            net = re.search(r'\(net (?:\d+ )?"([^"]*)"\)', pm.group(2))
            out[pm.group(1)] = (net.group(1) or None) if net else None
        return out
    pytest.fail(f"no footprint {ref}")


@pytest.mark.parametrize("symbol", sorted(CASES))
def test_letter_pins_reach_sot23_pads(tmp_path, symbol):
    pin_nets, pin_pad = CASES[symbol]
    res = build_pcb(_spec(symbol, pin_nets), tmp_path / "b.kicad_pcb")
    pads = _pad_nets((tmp_path / "b.kicad_pcb").read_text(), "Q1")
    assert pads == {pin_pad[p]: net for p, net in pin_nets.items()}
    # The pinout is an assumption about the part: it is said, per part.
    assert any(w.startswith("Q1: symbol pins are letters") for w in res["warnings"])
    assert res["pin_pad_map"]["unresolved"] == []
    assert {m["source"] for m in res["pin_pad_map"]["mapped"]} == {"sot23_convention"}


def test_explicit_pin_map_wins_and_is_not_warned(tmp_path):
    pin_nets = {"G": "CTRL", "D": "OUT", "S": "GND"}
    res = build_pcb(_spec("Device:Q_NMOS", pin_nets, pin_map={"G": "1", "D": "2", "S": "3"}),
                    tmp_path / "b.kicad_pcb")
    pads = _pad_nets((tmp_path / "b.kicad_pcb").read_text(), "Q1")
    assert pads == {"1": "CTRL", "2": "OUT", "3": "GND"}
    assert not any("Q1" in w for w in res.get("warnings", []))
    assert {m["source"] for m in res["pin_pad_map"]["mapped"]} == {"pin_map"}


def test_unresolvable_node_is_warned_never_silent(tmp_path):
    # A pin_map that points at a pad the footprint lacks, and a letter pin with
    # no known pinout (an "X" on a SOT-23): both stay off the board, both said.
    spec = _spec("Device:Q_NMOS", {"G": "CTRL", "D": "OUT", "S": "GND"},
                 pin_map={"G": "7"})
    spec["nets"].append({"name": "AUX", "nodes": [["Q1", "X"], ["R1", "2"]]})
    res = build_pcb(spec, tmp_path / "b.kicad_pcb")
    lost = {(u["ref"], u["pin"]) for u in res["pin_pad_map"]["unresolved"]}
    assert lost == {("Q1", "G"), ("Q1", "X")}
    line = [w for w in res["warnings"] if w.startswith("Q1: footprint")]
    assert len(line) == 1 and "NOT connected" in line[0]
    assert "pin_map pad '7' does not exist" in line[0]
    # The pins the convention could still bind are bound.
    pads = _pad_nets((tmp_path / "b.kicad_pcb").read_text(), "Q1")
    assert pads == {"1": None, "2": "GND", "3": "OUT"}


def test_numbered_spec_is_untouched(tmp_path):
    spec = _spec("Device:Q_NMOS", {"G": "CTRL", "D": "OUT", "S": "GND"})
    for net in spec["nets"]:
        net["nodes"] = [[r, {"G": "1", "S": "2", "D": "3"}.get(p, p) if r == "Q1" else p]
                        for r, p in net["nodes"]]
    res = build_pcb(spec, tmp_path / "b.kicad_pcb")
    assert "pin_pad_map" not in res
    assert not any("Q1" in w for w in res.get("warnings", []))


def test_pin_map_must_be_a_dict(tmp_path):
    with pytest.raises(ValueError, match="pin_map must be a dict"):
        build_pcb(_spec("Device:Q_NMOS", {"G": "CTRL"}, pin_map=["G", "1"]),
                  tmp_path / "b.kicad_pcb")


@pytest.mark.parametrize("name", ["level_shifter", "bjt_current_mirror"])
def test_reference_spec_builds_with_every_q_pad_netted(tmp_path, name):
    """The issue's own repro, end to end through ``build_project``."""
    spec = json.loads((REFERENCES / name / "spec.json").read_text())
    res = build_project(spec, tmp_path, project_name=name)
    text = (tmp_path / f"{name}.kicad_pcb").read_text()
    for part in spec["parts"]:
        if part["footprint"] != SOT23:
            continue
        pads = _pad_nets(text, part["ref"])
        assert set(pads) == {"1", "2", "3"}
        assert all(pads.values()), (part["ref"], pads)
        assert any(w.startswith(f"{part['ref']}: symbol pins are letters")
                   for w in res["warnings"])
