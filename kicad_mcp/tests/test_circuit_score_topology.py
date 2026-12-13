"""Tests for refdes-agnostic connectivity scoring (connectivity_topology)."""
from kicad_mcp.extraction.circuit_score import connectivity_topology, score_circuit


def _buck(c_in, c_out, ind, r_set):
    """A tiny synchronous-buck spec, parameterized by passive refdes."""
    return {
        "parts": [
            {"ref": "U1", "type": "TPS62840"},
            {"ref": c_in, "type": "capacitor"},
            {"ref": c_out, "type": "capacitor"},
            {"ref": ind, "type": "inductor"},
            {"ref": r_set, "type": "resistor"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "VIN"], [c_in, "1"]]},
            {"name": "SW", "nodes": [["U1", "SW"], [ind, "1"]]},
            {"name": "VOUT", "nodes": [[ind, "2"], ["U1", "VOS"], [c_out, "1"]]},
            {"name": "VSET", "nodes": [["U1", "VSET"], [r_set, "1"]]},
            {"name": "GND", "nodes": [["U1", "GND"], [c_in, "2"], [c_out, "2"], [r_set, "2"]]},
        ],
    }


def test_self_score_topology_is_one():
    gt = _buck("C1", "C2", "L1", "R1")
    assert connectivity_topology(gt, gt)["f1"] == 1.0


def test_refdes_drift_recovered():
    """Identical topology, functional vs sequential refdes -> old~0, topo=1."""
    gt = _buck("C1", "C2", "L1", "R1")
    ex = _buck("CIN", "COUT", "L", "RSET")
    sc = score_circuit(gt, ex)
    # Plain connectivity is wrecked by the relabeling...
    assert sc["connectivity"]["f1"] < 0.2
    # ...but the topology metric sees the identical wiring.
    assert sc["connectivity_topology"]["f1"] == 1.0
    assert sc["connectivity_topology"]["passives_remapped"] == 4


def test_real_topology_error_still_penalized():
    """A genuine miswire (cap to wrong net) must NOT be forgiven by remapping."""
    gt = _buck("C1", "C2", "L1", "R1")
    bad = _buck("CIN", "COUT", "L", "RSET")
    # Move the input cap's hot pin off VIN onto VOUT — a real error.
    for net in bad["nets"]:
        if net["name"] == "VIN":
            net["nodes"] = [["U1", "VIN"]]
        if net["name"] == "VOUT":
            net["nodes"].append(["CIN", "1"])
    topo = connectivity_topology(gt, bad)["f1"]
    assert topo < 1.0


def test_polarity_preserved_for_diodes():
    """A reversed diode is a real error the topology metric should catch."""
    gt = {
        "parts": [{"ref": "U1", "type": "LM317"}, {"ref": "D1", "type": "diode"}],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "INPUT"], ["D1", "K"]]},
            {"name": "VOUT", "nodes": [["U1", "OUTPUT"], ["D1", "A"]]},
        ],
    }
    flipped = {
        "parts": [{"ref": "U1", "type": "LM317"}, {"ref": "DX", "type": "diode"}],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "INPUT"], ["DX", "A"]]},
            {"name": "VOUT", "nodes": [["U1", "OUTPUT"], ["DX", "K"]]},
        ],
    }
    # Same designator drift but reversed polarity -> not matched, not 1.0.
    assert connectivity_topology(gt, flipped)["f1"] < 1.0
