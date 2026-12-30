"""Slice 1: structural detection of bypass banks (supply rail + GND-returning caps
on one consumer IC). No placement involved."""
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.bypass_bank import detect_bypass_banks, BypassBank
from kicad_mcp.authoring.sch_gd.glue import _catalog_for
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)

_BASE = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"


def _circuit_and_catalog(fx):
    spec_path = _BASE / fx / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    return circuit, catalog


def test_bq25622_banks_exact():
    circuit, catalog = _circuit_and_catalog("bq25622_charger")
    banks = detect_bypass_banks(circuit, catalog)
    # All four supply rails of U1, sorted by (consumer, net): PMID, REGN, SYS, VBUS.
    got = {(b.supply_net, b.consumer_ref, b.ic_pad, b.cap_refs) for b in banks}
    assert got == {
        ("PMID", "U1", "17", ("C3",)),
        ("REGN", "U1", "2", ("C5",)),
        ("SYS", "U1", "9", ("C4",)),
        ("VBUS", "U1", "18", ("C1", "C2")),
    }, got
    # Every cap returns to GND.
    assert all(b.gnd_net == "GND" for b in banks)


def test_bq25622_vbus_is_the_multicap_bank():
    circuit, catalog = _circuit_and_catalog("bq25622_charger")
    banks = detect_bypass_banks(circuit, catalog)
    vbus = next(b for b in banks if b.supply_net == "VBUS")
    assert vbus.cap_refs == ("C1", "C2")
    # Resistor/LED rails are NOT banks (SCL/SDA/STAT_DRV/+3V3 have no GND-returning cap).
    nets = {b.supply_net for b in banks}
    assert nets.isdisjoint({"SCL", "SDA", "STAT_DRV", "+3V3", "GND"})


@pytest.mark.parametrize("fx", [
    "bq25622_charger", "dual_ldo_power_tree", "mcu_quad_decoupling",
    "four_sided_chip", "crystal_load_caps",
])
def test_detect_runs_and_is_structural(fx):
    """Detection must run cleanly on every corpus fixture and return well-formed
    banks (each cap is real, on the supply net, with a GND return)."""
    circuit, catalog = _circuit_and_catalog(fx)
    banks = detect_bypass_banks(circuit, catalog)
    assert isinstance(banks, list)
    parts = {p.ref for p in circuit.parts}
    net_members = {n.name: {r for (r, _pad) in n.nodes} for n in circuit.nets}
    for b in banks:
        assert isinstance(b, BypassBank)
        assert b.consumer_ref in parts and b.consumer_ref in net_members[b.supply_net]
        assert b.cap_refs and len(set(b.cap_refs)) == len(b.cap_refs)  # unique, non-empty
        for c in b.cap_refs:
            assert c in parts and c in net_members[b.supply_net]


def test_multicap_bank_present_in_power_tree():
    """dual_ldo_power_tree has at least one bank with >=2 caps (a real bypass bank)."""
    circuit, catalog = _circuit_and_catalog("dual_ldo_power_tree")
    banks = detect_bypass_banks(circuit, catalog)
    assert any(len(b.cap_refs) >= 2 for b in banks), [(b.supply_net, b.cap_refs) for b in banks]


def test_oscillator_net_is_never_a_bank():
    """SR-271: a crystal LOAD cap (chip pin ↔ cap ↔ GND) is topologically a bypass
    cap, but its net carries a CRYSTAL — treating it as a supply bank let the
    bypass_rail motif weave the crystal net into a supply row (kit's
    /CLKIN\\EXTAL ⊕ /VDDPLL netlister merge). Nets with a Device:Crystal /
    Resonator / Oscillator member must never detect as banks, independent of
    whether the oscillator MOTIF detects (kit's bias resistor defeats it)."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "QFN"},
            {"ref": "Y1", "value": "8MHz", "symbol": "Device:Crystal",
             "footprint": "HC49"},
            {"ref": "C1", "value": "10pF", "symbol": "Device:C", "footprint": "0402"},
            {"ref": "C2", "value": "100nF", "symbol": "Device:C", "footprint": "0402"},
            {"ref": "R1", "value": "1M", "symbol": "Device:R", "footprint": "0402"},
        ],
        "nets": [
            # oscillator net: IC pin + crystal + bias R + load cap to GND —
            # exactly the bank shape, minus the crystal.
            {"name": "EXTAL", "nodes": [["U1", "1"], ["Y1", "1"], ["R1", "1"], ["C1", "1"]]},
            # genuine supply bank on the same IC (the control).
            {"name": "VDD", "nodes": [["U1", "2"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"], ["U1", "3"], ["Y1", "2"], ["R1", "2"]]},
        ],
    }
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    banks = detect_bypass_banks(circuit, catalog)
    nets = {b.supply_net for b in banks}
    assert "EXTAL" not in nets, f"crystal net detected as a bank: {banks}"
    assert "VDD" in nets, f"genuine supply bank lost: {banks}"


# --- SR-838 case B: PASSIVE-ONLY rails sourced by an inductor -------------------
#
# A buck's OUTPUT rail is the inductor node: on lmr33630 / tps56a37 / tps7h4012
# the whole of VOUT is {L1.2, C.1, C.1, R1.1} — every member a 2-pin passive — so
# ``ic_pins`` is empty and the V1 "exactly one >=3-pad consumer pin" predicate can
# never see the textbook bulk‖HF pair sitting on it, no matter how the COUNT gate
# is relaxed. That is why case B is a new predicate rather than a loosened one.
#
# This slice is DETECTION ONLY. ``bypass_rail`` filters on ``source_kind`` so the
# emitted corpus is byte-identical (verified on all three fixtures); the placement
# that will own these rails is slice 2.

CASE_B = {
    "lmr33630": ("VOUT", "L1", "2", ("C5", "C6")),
    "tps56a37": ("VOUT", "L1", "2", ("C3", "C4")),
    "tps7h4012": ("VOUT", "L1", "2", ("C4", "C5")),
}


@pytest.mark.parametrize("fx", sorted(CASE_B))
def test_inductor_sourced_rail_is_a_bank(fx):
    from kicad_mcp.authoring.sch_gd.bypass_bank import SOURCE_INDUCTOR
    net, ref, pad, caps = CASE_B[fx]
    circuit, catalog = _circuit_and_catalog(fx)
    banks = detect_bypass_banks(circuit, catalog)
    got = [b for b in banks if b.source_kind == SOURCE_INDUCTOR]
    assert len(got) == 1, f"{fx}: expected exactly one inductor-sourced bank, got {got}"
    b = got[0]
    assert (b.supply_net, b.consumer_ref, b.ic_pad, b.cap_refs) == (net, ref, pad, caps)
    assert b.gnd_net == "GND"


def test_ic_sourced_banks_still_default_to_source_ic():
    """The ``source_kind`` default must not perturb the V1 shape."""
    from kicad_mcp.authoring.sch_gd.bypass_bank import SOURCE_IC
    circuit, catalog = _circuit_and_catalog("bq25622_charger")
    banks = detect_bypass_banks(circuit, catalog)
    assert banks and all(b.source_kind == SOURCE_IC for b in banks)
    assert BypassBank("U1", "VBUS", "18", "GND", ("C1", "C2")).source_kind == SOURCE_IC


def test_passive_rail_needs_an_inductor_and_two_caps():
    """The narrowing that keeps case B from swallowing filter/snubber nets.

    "Zero IC pins and caps to ground" alone would admit any passive net with a
    shunt cap. Case B additionally requires >= 2 ground-returning caps AND exactly
    one ``Device:L`` pad to anchor on. Three near-miss rails, none a bank — plus a
    genuine one in the SAME spec, so a predicate that silently stopped firing
    altogether cannot pass this as a vacuous green.
    """
    from kicad_mcp.authoring.sch_gd.bypass_bank import SOURCE_INDUCTOR
    spec = {
        "parts": [
            {"ref": "L1", "value": "10uH", "symbol": "Device:L", "footprint": "0805"},
            {"ref": "L2", "value": "10uH", "symbol": "Device:L", "footprint": "0805"},
            {"ref": "L3", "value": "10uH", "symbol": "Device:L", "footprint": "0805"},
            {"ref": "R1", "value": "10k", "symbol": "Device:R", "footprint": "0402"},
            {"ref": "R9", "value": "10k", "symbol": "Device:R", "footprint": "0402"},
            {"ref": "C1", "value": "22uF", "symbol": "Device:C", "footprint": "0805"},
            {"ref": "C2", "value": "100nF", "symbol": "Device:C", "footprint": "0402"},
            {"ref": "C3", "value": "22uF", "symbol": "Device:C", "footprint": "0805"},
            {"ref": "C4", "value": "22uF", "symbol": "Device:C", "footprint": "0805"},
            {"ref": "C5", "value": "22uF", "symbol": "Device:C", "footprint": "0805"},
            {"ref": "C8", "value": "22uF", "symbol": "Device:C", "footprint": "0805"},
            {"ref": "C9", "value": "100nF", "symbol": "Device:C", "footprint": "0402"},
        ],
        "nets": [
            # (a) one inductor but only ONE cap — a shunt, not a bulk‖HF pair.
            {"name": "ONECAP", "nodes": [["L1", "2"], ["C1", "1"], ["R1", "1"]]},
            # (b) two caps but NO inductor to source/anchor the rail.
            {"name": "NOSRC", "nodes": [["R1", "2"], ["C2", "1"], ["C3", "1"]]},
            # (c) two caps but TWO inductors — ambiguous anchor (a pi filter).
            {"name": "TWOL", "nodes": [["L1", "1"], ["L2", "1"], ["C4", "1"], ["C5", "1"]]},
            # (d) the POSITIVE control: the real buck-output shape.
            {"name": "GOOD", "nodes": [["L3", "2"], ["C8", "1"], ["C9", "1"], ["R9", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"], ["C3", "2"],
                                      ["C4", "2"], ["C5", "2"], ["C8", "2"],
                                      ["C9", "2"], ["L2", "2"], ["R9", "2"]]},
        ],
    }
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    passive = [b for b in detect_bypass_banks(circuit, catalog)
               if b.source_kind == SOURCE_INDUCTOR]
    assert [(b.supply_net, b.consumer_ref, b.ic_pad, b.cap_refs) for b in passive] == [
        ("GOOD", "L3", "2", ("C8", "C9"))
    ], f"case B fired on the wrong set of rails: {passive}"
