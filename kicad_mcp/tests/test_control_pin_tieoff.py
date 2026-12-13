"""Tests for the control-pin tie-off repair pass (tie_off_control_pins)."""
from kicad_mcp.authoring.circuit_to_spec import circuit_to_spec, tie_off_control_pins


def _buck_with_floating_en_mode():
    """Sync buck where EN and MODE were left on their own one-node nets."""
    return {
        "parts": [
            {"ref": "U1", "type": "TPS62840"},
            {"ref": "C1", "type": "capacitor"},
            {"ref": "L1", "type": "inductor"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "VIN"], ["C1", "1"]]},
            {"name": "SW", "nodes": [["U1", "SW"], ["L1", "1"]]},
            {"name": "GND", "nodes": [["U1", "GND"], ["C1", "2"]]},
            {"name": "EN", "nodes": [["U1", "EN"]]},        # dangling
            {"name": "MODE", "nodes": [["U1", "MODE"]]},    # dangling
        ],
    }


def test_en_tied_to_supply_mode_to_ground():
    repaired, rep = tie_off_control_pins(_buck_with_floating_en_mode())
    nets = {n["name"]: {tuple(x) for x in n["nodes"]} for n in repaired["nets"]}
    # EN merged into the VIN net, MODE into GND; the standalone nets are gone.
    assert ("U1", "EN") in nets["VIN"]
    assert ("U1", "MODE") in nets["GND"]
    assert "EN" not in nets and "MODE" not in nets
    assert rep["tied"] == 2
    kinds = {(t["pin"], t["kind"]) for t in rep["ties"]}
    assert ("EN", "supply") in kinds and ("MODE", "ground") in kinds


def test_already_wired_control_pin_untouched():
    """An EN already on a multi-node net (e.g. enable divider) is left alone."""
    spec = {
        "parts": [{"ref": "U1", "type": "TPS54331"},
                  {"ref": "R1", "type": "resistor"}, {"ref": "R2", "type": "resistor"}],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "VIN"]]},
            {"name": "EN", "nodes": [["U1", "EN"], ["R1", "2"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["U1", "GND"], ["R2", "2"]]},
        ],
    }
    repaired, rep = tie_off_control_pins(spec)
    en = next(n for n in repaired["nets"] if n["name"] == "EN")
    assert len(en["nodes"]) == 3       # unchanged
    assert rep["tied"] == 0            # nothing dangling -> nothing tied


def test_unclassified_control_pin_reported_not_tied():
    """CE (active-low, part-specific) is reported as skipped, never force-tied."""
    spec = {
        "parts": [{"ref": "U1", "type": "BQ24074"}, {"ref": "C1", "type": "capacitor"}],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "IN"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "VSS"], ["C1", "2"]]},
            {"name": "CE", "nodes": [["U1", "CE"]]},   # dangling, unclassified
        ],
    }
    repaired, rep = tie_off_control_pins(spec)
    # CE stays on its own net (no safe default) and is surfaced for review.
    ce = [n for n in repaired["nets"] if n["name"] == "CE"]
    assert len(ce) == 1 and len(ce[0]["nodes"]) == 1
    assert rep["tied"] == 0
    assert any(s["pin"] == "CE" for s in rep["skipped"])


def test_no_supply_net_means_skip_not_crash():
    """EN dangling but the IC has no identifiable supply pin -> skipped safely."""
    spec = {
        "parts": [{"ref": "U1", "type": "MYIC"}],
        "nets": [
            {"name": "OUT", "nodes": [["U1", "OUT"]]},
            {"name": "EN", "nodes": [["U1", "EN"]]},
        ],
    }
    repaired, rep = tie_off_control_pins(spec)
    assert rep["tied"] == 0
    assert any(s["pin"] == "EN" for s in rep["skipped"])


def test_disabled_via_flag_is_noop():
    before = _buck_with_floating_en_mode()
    spec_off, _ = circuit_to_spec(before, {"U1": {"VIN": "1", "SW": "2", "GND": "3",
                                                  "EN": "4", "MODE": "5"}},
                                  tie_off_control=False)
    # With the pass off, EN/MODE stay as their own nets in the resolved spec.
    names = {n["name"] for n in spec_off["nets"]}
    assert "EN" in names and "MODE" in names


def test_circuit_to_spec_reports_ties():
    before = _buck_with_floating_en_mode()
    spec, _ = circuit_to_spec(before, {"U1": {"VIN": "1", "SW": "2", "GND": "3",
                                              "EN": "4", "MODE": "5"}})
    tieinfo = spec["_phase11"]["control_pin_tie_off"]
    assert tieinfo["tied"] == 2
    # And the resolved spec has EN(=4) on the VIN net, MODE(=5) on GND.
    vin = next(n for n in spec["nets"] if n["name"] == "VIN")
    gnd = next(n for n in spec["nets"] if n["name"] == "GND")
    assert ["U1", "4"] in vin["nodes"]
    assert ["U1", "5"] in gnd["nodes"]
