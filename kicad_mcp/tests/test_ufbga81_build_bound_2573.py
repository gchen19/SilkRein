"""SR-2573 — the 26-part UFBGA-81 fixture no longer runs open-ended, and the comb
planner no longer draws a power glyph on its crystal and reset nets.

Two findings, both measured on ``tests/datasets/bga_2549/ufbga81_stm32u073_hdi``:

* **Cost.** The lever selector's size gate counted PARTS (<= 30), so this
  26-part sheet was swept like a small one. But a candidate's cost follows the
  pins drawn: one pass was ~190 s (the refine descent: 2 365 full-sheet scores
  at ~60 ms, 55 labels), and the sweep + rescue + ship guards ran 3 h 25 min
  with nothing emitted. The gate now has a pin axis (``_AUTO_LEVER_MAX_PINS``),
  and the skip is reported as ``reason: "pin_gate"``.
* **Classification.** ``_looks_like_decoupler`` takes any cap with a pad on
  GND, so the crystal load caps (C12, C13) and the reset cap (C11) reached the
  comb planner, which infers its SUPPLY nets from its bank: OSC_IN / OSC_OUT /
  NRST became rails and each got a PWR_FLAG. The comb now drops those caps by
  the placer's own rule (``decap_infer.is_crystal_or_control_net``).
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.pcb.decap_infer import is_crystal_or_control_net
from kicad_mcp.authoring.sch_gd import selection
from kicad_mcp.authoring.sch_gd.layer2_templates.comb import _supply_decaps

_DS = Path(__file__).parent / "datasets" / "bga_2549"


def _spec(name: str) -> dict:
    return json.loads((_DS / f"{name}.spec.json").read_text())


def _net(name, *nodes):
    return SimpleNamespace(name=name, nodes=[tuple(n) for n in nodes])


def test_the_ufbga81_fixture_is_over_the_pin_gate_not_the_part_gate():
    spec = _spec("ufbga81_stm32u073_hdi")
    assert len(spec["parts"]) <= selection._AUTO_LEVER_MAX_PARTS
    assert selection._connected_pins(spec) > selection._AUTO_LEVER_MAX_PINS
    assert not selection._design_is_small(spec)
    assert selection.auto_lever_gate_report(spec) == (False, "pin_gate", 26)
    assert selection.pin_gate_report(spec) == {
        "pins": selection._connected_pins(spec),
        "max_pins": selection._AUTO_LEVER_MAX_PINS}


def test_a_small_design_under_both_gates_is_still_selected_and_reports_nothing_new():
    spec = {"parts": [{"ref": "R1"}, {"ref": "R2"}],
            "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                     {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}]}
    assert selection._design_is_small(spec)
    assert selection.auto_lever_gate_report(spec) == (True, "selected", 2)
    assert selection.pin_gate_report(spec) == {}


def test_a_design_over_the_part_gate_keeps_its_size_gate_reason():
    spec = {"parts": [{"ref": f"R{i}"} for i in range(40)], "nets": []}
    assert selection.auto_lever_gate_report(spec)[1] == "size_gate"
    assert selection.pin_gate_report(spec) == {}


@pytest.mark.parametrize("net, want", [
    (_net("OSC_IN", ("Y1", "1"), ("U1", "D2"), ("C12", "1")), True),
    (_net("NRST", ("J2", "4"), ("U1", "E2"), ("C11", "1")), True),
    (_net("/MCU/~{RESET}", ("U1", "7"), ("C3", "1")), True),
    (_net("+3V3", ("U1", "D3"), ("C1", "1")), False),
    (_net("VDDA", ("U1", "J1"), ("C7", "1")), False),
])
def test_crystal_and_control_nets_are_not_supplies(net, want):
    assert is_crystal_or_control_net(net) is want


def test_the_comb_bank_drops_the_crystal_load_caps_and_the_reset_cap():
    spec = _spec("ufbga81_stm32u073_hdi")
    circuit = SimpleNamespace(nets=[_net(n["name"], *n["nodes"]) for n in spec["nets"]])
    caps = {"C1", "C2", "C7", "C11", "C12", "C13"}
    # parts={} -> no IC pin names to read; the net-level rule alone decides here
    assert _supply_decaps(caps, circuit, {}, catalog=None) == ["C1", "C2", "C7"]


def test_a_cap_whose_only_ic_pin_is_a_control_pin_is_dropped():
    circuit = SimpleNamespace(nets=[
        _net("RST_LINE", ("U1", "4"), ("C5", "1")),
        _net("GND", ("U1", "1"), ("C5", "2"), ("C6", "2")),
        _net("VCC", ("U1", "8"), ("C6", "1"))])
    names = {"4": "~{MR}", "8": "VDD", "1": "GND"}
    catalog = SimpleNamespace(pin_name=lambda lib, pad: names[pad])
    parts = {"U1": SimpleNamespace(lib_id="X:U", symbol="X:U")}
    assert _supply_decaps({"C5", "C6"}, circuit, parts, catalog) == ["C6"]


def test_the_pin_gate_skip_is_a_build_warning_and_nothing_else_is():
    spec = _spec("ufbga81_stm32u073_hdi")
    rep = {"ran": False, "reason": "pin_gate", **selection.pin_gate_report(spec)}
    (msg,) = selection.pin_gate_warnings(rep)
    assert "pin_gate" in msg and str(selection._connected_pins(spec)) in msg
    assert selection.pin_gate_warnings({"ran": False, "reason": "size_gate"}) == []
    assert selection.pin_gate_warnings({}) == []
