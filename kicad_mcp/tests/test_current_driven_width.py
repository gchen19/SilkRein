"""Phase 16 B′.1 — current-driven trace width.

When a net's steady-state current is known (``NetSpec.current_a``), the net-class
deriver sizes its track from the IPC-2221 ampacity curve (the width that holds
ΔT ≤ a budget) instead of the name-based default — so a high-current rail gets a
wide trace whatever its name, and the width provably clears the ampacity check it
was derived from. Current-less nets stay name-based (byte-identical).
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.circuit_to_netgraph import (
    circuit_to_netgraph, derive_circuit_layout_rules,
)
from kicad_mcp.authoring import _board_net_settings
from kicad_mcp.analysis.annotate import annotate
from kicad_mcp.analysis.layout_rules import derive_layout_rules
from kicad_mcp.analysis.pdn import trace_temp_rise_c, trace_min_width_mm


def _spec(nets, parts=None, board=None):
    parts = parts or [
        {"ref": "U1", "value": "reg", "footprint": "SOIC-8"},
        {"ref": "J1", "value": "in", "footprint": "0805"},
        {"ref": "C1", "value": "10u", "footprint": "0805"},
    ]
    d = {"parts": parts, "nets": nets}
    if board is not None:
        d["board"] = board
    return parse_spec(d)


def _graph(spec):
    g = circuit_to_netgraph(spec)
    annotate(g)
    return g


# --- byte-identical canary -------------------------------------------------

def test_no_currents_is_name_based_identical():
    spec = _spec([
        {"name": "+5V", "nodes": [["J1", "1"], ["U1", "1"]]},
        {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"], ["C1", "2"]]},
        {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"]]},
    ])
    g = _graph(spec)
    base = derive_layout_rules(g)
    none = derive_layout_rules(g, currents=None)
    empty = derive_layout_rules(g, currents={})
    assert base.to_dict() == none.to_dict() == empty.to_dict()
    # No current-driven classes appear.
    assert not any(c.name.startswith("Current_") for c in base.classes)


# --- a known current widens the track --------------------------------------

def test_high_current_rail_gets_wide_track():
    spec = _spec([
        {"name": "+5V", "nodes": [["J1", "1"], ["U1", "1"]], "current_a": 5.0},
        {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"]]},
    ])
    patch = derive_circuit_layout_rules(spec)
    a = next(a for a in patch.assignments if a.pattern == "+5V")
    cls = next(c for c in patch.classes if c.name == a.netclass)
    assert cls.name.startswith("Current_")
    # Wider than the name-based HighCurrent_Power default (0.50 mm).
    assert cls.track_width > 0.50
    assert patch.summary["current_driven"] == 1


def test_unnamed_rail_with_current_is_widened():
    """The kickoff's motivating case: +VSOLAR_IN isn't in the high-current name
    list, so by name it lands on the generic Power class (0.30 mm) — far too thin
    for the 5 A it actually carries. With the current annotation it's widened."""
    base = derive_circuit_layout_rules(_spec([
        {"name": "+VSOLAR_IN", "nodes": [["J1", "1"], ["U1", "1"]]},
    ]))
    base_a = next(a for a in base.assignments if a.pattern == "+VSOLAR_IN")
    base_cls = next(c for c in base.classes if c.name == base_a.netclass)
    assert base_cls.name == "Power" and base_cls.track_width == 0.30  # name-based, thin

    driven = derive_circuit_layout_rules(_spec([
        {"name": "+VSOLAR_IN", "nodes": [["J1", "1"], ["U1", "1"]], "current_a": 5.0},
    ]))
    a = next(a for a in driven.assignments if a.pattern == "+VSOLAR_IN")
    cls = next(c for c in driven.classes if c.name == a.netclass)
    assert cls.track_width >= 2.0  # 5 A wants a fat trace


# --- the gate: derived width clears the ampacity check ----------------------

@pytest.mark.parametrize("amps", [0.5, 1.0, 3.0, 5.0, 8.0])
def test_derived_width_clears_ampacity_gate(amps):
    spec = _spec([{"name": "PWR", "nodes": [["J1", "1"], ["U1", "1"]],
                   "current_a": amps}])
    patch = derive_circuit_layout_rules(spec)
    cls = next(c for c in patch.classes if c.name.startswith("Current_"))
    # The width it set must hold ΔT at/under the 10 °C budget it was sized to
    # (external, 1 oz) — the gate the kickoff names.
    assert trace_temp_rise_c(amps, cls.track_width) <= 10.0 + 1e-6
    # …and the tier never undershoots the raw ampacity minimum.
    assert cls.track_width >= trace_min_width_mm(amps) - 1e-9


# --- floors: name-based class + fab minimum --------------------------------

def test_small_current_floored_by_name_class():
    """A tiny current on a named power rail keeps at least the name-based width."""
    spec = _spec([{"name": "+5V", "nodes": [["J1", "1"], ["U1", "1"]],
                   "current_a": 0.05}])  # 0.05 A needs a hair of copper
    patch = derive_circuit_layout_rules(spec)
    cls = next(c for c in patch.classes if c.name.startswith("Current_"))
    assert cls.track_width >= 0.50  # HighCurrent_Power floor preserved


def test_fab_floor_respected():
    spec = _spec([{"name": "SIG", "nodes": [["J1", "1"], ["U1", "1"]],
                   "current_a": 0.01}])
    patch = derive_circuit_layout_rules(spec, fab_floor_mm=0.25)
    cls = next(c for c in patch.classes if c.name.startswith("Current_"))
    assert cls.track_width >= 0.25


# --- honesty flag for un-annotated power rails ------------------------------

def test_power_rail_without_current_is_flagged():
    spec = _spec([
        {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"]]},
    ])
    patch = derive_circuit_layout_rules(spec)
    assert patch.summary["width_not_current_verified"] == 2
    assert all("current not specified" in patch.rationale[n]
               for n in ("+3V3", "GND"))


# --- a pair class guessed from the name yields to a current it cannot carry ---

def test_usb_pair_keeps_its_class_at_a_data_current():
    spec = _spec(
        [{"name": "USB_D+", "nodes": [["J1", "1"], ["U1", "1"]], "current_a": 0.02},
         {"name": "USB_D-", "nodes": [["J1", "2"], ["U1", "2"]], "current_a": 0.02}],
    )
    patch = derive_circuit_layout_rules(spec)
    for pat in ("USB_D+", "USB_D-"):
        a = next(a for a in patch.assignments if a.pattern == pat)
        assert a.netclass == "DiffPair_USB"  # not a Current_ class
    assert patch.summary["current_driven"] == 0
    assert patch.pair_overrides == []


# --- width tiers are shared -------------------------------------------------

def test_equal_currents_share_one_class():
    spec = _spec(
        [{"name": "PWRA", "nodes": [["J1", "1"], ["U1", "1"]], "current_a": 3.0},
         {"name": "PWRB", "nodes": [["J1", "2"], ["U1", "2"]], "current_a": 3.0}],
    )
    patch = derive_circuit_layout_rules(spec)
    cur_classes = [c for c in patch.classes if c.name.startswith("Current_")]
    assert len(cur_classes) == 1  # same tier → one shared class
    assert {a.netclass for a in patch.assignments
            if a.pattern in ("PWRA", "PWRB")} == {cur_classes[0].name}


# --- spec parsing ----------------------------------------------------------

def test_spec_parses_current_a():
    spec = _spec([{"name": "P", "nodes": [["J1", "1"], ["U1", "1"]], "current_a": 2.5}])
    assert spec.nets[0].current_a == 2.5


@pytest.mark.parametrize("bad", [0, -1.0, "lots"])
def test_spec_rejects_bad_current(bad):
    with pytest.raises(ValueError):
        _spec([{"name": "P", "nodes": [["J1", "1"], ["U1", "1"]], "current_a": bad}])


# --- end-to-end through the board net-settings -----------------------------

def test_board_net_settings_current_driven():
    spec = _spec(
        [{"name": "+VSOLAR_IN", "nodes": [["J1", "1"], ["U1", "1"]], "current_a": 5.0},
         {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"]]}],
        board={"size_mm": [40.0, 30.0]},
    )
    ns = _board_net_settings(spec)
    names = [c["name"] for c in ns["classes"]]
    assert any(n.startswith("Current_") for n in names)
    pat = next(p for p in ns["netclass_patterns"] if p["pattern"] == "+VSOLAR_IN")
    assert pat["netclass"].startswith("Current_")
    # Default class still first + carries the fab geometry.
    assert ns["classes"][0]["name"] == "Default"


def test_board_net_settings_no_current_byte_identical():
    nets = [{"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["J1", "2"], ["U1", "5"]]}]
    with_field = _board_net_settings(_spec(nets, board={"size_mm": [40.0, 30.0]}))
    assert not any(c["name"].startswith("Current_") for c in with_field["classes"])
