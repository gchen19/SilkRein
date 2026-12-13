"""Phase 4c-keepout-6 — rule-based role inference tests.

Sibling to ``test_subsystem_inference``. Where the subsystem
tests cover graph-clustering invariants (edge weighting, greedy
K-merge, label permutation), these cover the **rule-cascade
invariants**: priority ordering (test_point checked before
connector), confidence levels (high for curated lib_id matches,
low for heuristic / value-only matches), and the "explicit
author intent always wins" guarantee.

The corpus integration test pairs with the unit tests: it asserts
≥ 80 % role coverage on the 115-part solar_charger spec. That's
the inference's "engaged-on-real-design" floor — below 80 %, the
placer's K-series passes don't have enough role signal to escape
the upper-left cramp K20 documents.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import (
    CircuitSpec,
    NetSpec,
    PartSpec,
    RoleInferenceResult,
    infer_roles_from_topology,
)
from kicad_mcp.authoring.pcb_writer import ROLE_ENUM
from kicad_mcp.authoring.role_inference import (
    MCU_LIB_ID_PATTERNS,
    POWER_MGMT_LIB_ID_PATTERNS,
)


# --- 1. Helpers ------------------------------------------------------------


def _circuit(parts: list[PartSpec], nets: list[NetSpec] | None = None) -> CircuitSpec:
    return CircuitSpec(parts=parts, nets=nets or [])


# --- 2. Curated lib_id matches (high confidence) ---------------------------


def test_connector_role_assigned():
    """``Connector:USB_C_Receptacle*`` resolves to ``connector`` (high)."""
    p = PartSpec(
        ref="J1", value="USB_C", footprint="Connector_USB:USB_C_Receptacle",
        symbol="Connector:USB_C_Receptacle_USB2.0_16P",
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles == {"J1": "connector"}
    assert res.confidence_by_ref["J1"] == "high"
    assert res.unrouted_refs == []


def test_test_point_role_assigned():
    """``TP1`` with value ``"TestPoint"`` → ``test_pad``. Note:
    ``Connector:TestPoint`` has *both* the connector lib_id prefix
    and the test-point marker; rule order ensures test_pad wins.
    """
    p = PartSpec(
        ref="TP1", value="TestPoint", footprint="TestPoint:TestPoint_Pad_D1.0mm",
        symbol="Connector:TestPoint",
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles == {"TP1": "test_pad"}
    assert res.confidence_by_ref["TP1"] == "high"


def test_test_point_resolves_before_connector():
    """Locks the priority-ordering invariant: even though
    ``Connector:TestPoint`` matches both rule 1 (test_point) AND rule
    2 (connector via ``Connector:`` prefix), rule 1 fires first.
    """
    p = PartSpec(
        ref="TP3", value="TestPoint",
        footprint="TestPoint:TestPoint_Pad_D1.0mm",
        symbol="Connector:TestPoint",
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles["TP3"] == "test_pad"
    assert res.roles["TP3"] != "connector"


def test_led_role_assigned_by_lib_id():
    """``Device:LED`` → ``indicator`` with high confidence."""
    p = PartSpec(
        ref="D5", value="Green LED", footprint="LED_SMD:LED_0603",
        symbol="Device:LED",
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles == {"D5": "indicator"}
    assert res.confidence_by_ref["D5"] == "high"


def test_led_role_assigned_by_value():
    """Value contains an LED color token but lib_id isn't ``Device:LED``
    → ``indicator`` with **low** confidence (heuristic, not curated).
    """
    p = PartSpec(
        ref="D9", value="Red LED",
        footprint="LED_SMD:LED_0603",
        symbol="Some:OddLEDPart",  # not Device:LED, so triggers value path
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles == {"D9": "indicator"}
    assert res.confidence_by_ref["D9"] == "low"


def test_mcu_role_assigned():
    """``STM32`` substring in lib_id → ``mcu`` (high)."""
    p = PartSpec(
        ref="U1", value="STM32L451CETx",
        footprint="Package_QFP:LQFP-48",
        symbol="MCU_ST_STM32L4:STM32L451CETx",
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles == {"U1": "mcu"}
    assert res.confidence_by_ref["U1"] == "high"


def test_power_mgmt_role_assigned():
    """``BQ25`` (TI battery charger family) → ``power_mgmt`` (high)."""
    p = PartSpec(
        ref="U2", value="BQ25622RYKR",
        footprint="Package_DFN:Custom",
        symbol="BQ25622RYKR:BQ25622RYKR",
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles == {"U2": "power_mgmt"}
    assert res.confidence_by_ref["U2"] == "high"


def test_power_mgmt_lib_id_pattern_coverage():
    """Sanity-check that the curated power-mgmt patterns hit the
    distinct families that solar_charger pulled in (TPS, BQ25, MAX38)."""
    fixtures = [
        ("Power_Management:TPS22917DBV", "power_mgmt"),
        ("TPS25810RVCR:TPS25810RVCR", "power_mgmt"),
        ("TPS61235PRWLR:TPS61235PRWLR", "power_mgmt"),
        ("Interface_USB:TPS2514A", "power_mgmt"),
        ("BQ25622RYKR:BQ25622RYKR", "power_mgmt"),
        ("MAX38641AELT-:MAX38641AELT+", "power_mgmt"),
    ]
    parts = [
        PartSpec(ref=f"U{i}", value="x", footprint="x", symbol=lib_id)
        for i, (lib_id, _) in enumerate(fixtures)
    ]
    res = infer_roles_from_topology(_circuit(parts))
    for i, (_, expected) in enumerate(fixtures):
        assert res.roles[f"U{i}"] == expected, (
            f"part {i}: lib_id {fixtures[i][0]} → {res.roles[f'U{i}']!r}, "
            f"expected {expected!r}"
        )


# --- 3. Topology-based heuristics (low confidence) -------------------------


def test_decoupling_cap_detected():
    """Cap with exactly 2 nets, one is ``+3V3`` and the other is
    ``GND`` → ``decoupling``."""
    parts = [
        PartSpec(ref="C1", value="100nF", footprint="Capacitor_SMD:C_0402_1005Metric",
                 symbol="Device:C"),
        # A power producer / consumer to make the nets non-singleton.
        PartSpec(ref="U1", value="X", footprint="x"),
    ]
    nets = [
        NetSpec(name="+3V3", nodes=[("C1", "1"), ("U1", "1")]),
        NetSpec(name="GND", nodes=[("C1", "2"), ("U1", "2")]),
    ]
    res = infer_roles_from_topology(_circuit(parts, nets))
    assert res.roles["C1"] == "decoupling"
    assert res.confidence_by_ref["C1"] == "low"


def test_decoupling_cap_NOT_detected_for_signal_cap():
    """Cap with 2 nets, both signal nets — should fall through to
    generic ``passive``, not ``decoupling``. (AC-coupling cap is
    the canonical example.)"""
    parts = [
        PartSpec(ref="C2", value="100nF", footprint="Capacitor_SMD:C_0402_1005Metric",
                 symbol="Device:C"),
        PartSpec(ref="U1", value="X", footprint="x"),
        PartSpec(ref="U2", value="X", footprint="x"),
    ]
    nets = [
        NetSpec(name="SIG_A", nodes=[("C2", "1"), ("U1", "1")]),
        NetSpec(name="SIG_B", nodes=[("C2", "2"), ("U2", "1")]),
    ]
    res = infer_roles_from_topology(_circuit(parts, nets))
    assert res.roles["C2"] == "passive"
    assert res.confidence_by_ref["C2"] == "low"


def test_filter_inductor_detected():
    """Inductor with 2 nets, one is power → ``filter``."""
    parts = [
        PartSpec(ref="L1", value="10uH", footprint="Inductor_SMD:L_0805_2012Metric",
                 symbol="Device:L"),
        PartSpec(ref="U1", value="X", footprint="x"),
    ]
    nets = [
        NetSpec(name="VBAT", nodes=[("L1", "1"), ("U1", "1")]),
        NetSpec(name="VBAT_FILT", nodes=[("L1", "2"), ("U1", "2")]),
    ]
    res = infer_roles_from_topology(_circuit(parts, nets))
    assert res.roles["L1"] == "filter"
    assert res.confidence_by_ref["L1"] == "low"


def test_generic_resistor_falls_through_to_passive():
    """Unmatched resistor with arbitrary nets → ``passive`` (low)."""
    parts = [
        PartSpec(ref="R1", value="10k", footprint="Resistor_SMD:R_0402_1005Metric",
                 symbol="Device:R"),
        PartSpec(ref="U1", value="X", footprint="x"),
    ]
    nets = [
        NetSpec(name="SIG_A", nodes=[("R1", "1"), ("U1", "1")]),
        NetSpec(name="SIG_B", nodes=[("R1", "2"), ("U1", "2")]),
    ]
    res = infer_roles_from_topology(_circuit(parts, nets))
    assert res.roles["R1"] == "passive"


# --- 4. Author intent + degenerate cases -----------------------------------


def test_explicit_role_preserved():
    """A part with ``role`` already set by the spec keeps that role —
    inference never overrides explicit author annotation. (Decision
    #2 generalized: explicit author intent wins.)"""
    p = PartSpec(
        ref="U1", value="STM32L451CETx",
        footprint="Package_QFP:LQFP-48",
        symbol="MCU_ST_STM32L4:STM32L451CETx",
        role="sensor",  # author overrode — inference must respect this
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles["U1"] == "sensor"  # not "mcu"
    assert res.confidence_by_ref["U1"] == "high"


def test_unmatched_ic_returns_none_not_passive():
    """An unmatched multi-pin IC (e.g. an op-amp the curated lists
    don't yet cover) returns ``None``, not ``passive``. Bad guesses
    hurt more than missing guesses."""
    p = PartSpec(
        ref="U5", value="UnknownIC", footprint="Package_SO:SOIC-8",
        symbol="Some_Vendor:Mystery_OpAmp",
    )
    res = infer_roles_from_topology(_circuit([p]))
    assert res.roles["U5"] is None
    assert "U5" in res.unrouted_refs
    assert "U5" not in res.confidence_by_ref


def test_empty_circuit_returns_empty_result():
    """No parts → empty result, no errors."""
    res = infer_roles_from_topology(_circuit([]))
    assert isinstance(res, RoleInferenceResult)
    assert res.roles == {}
    assert res.confidence_by_ref == {}
    assert res.unrouted_refs == []


def test_all_inferred_roles_are_in_role_enum():
    """Every value in ``roles`` (when non-None) must come from
    :data:`ROLE_ENUM`. Locks the assertion in the implementation."""
    parts = [
        PartSpec(ref="TP1", value="TestPoint", footprint="x",
                 symbol="Connector:TestPoint"),
        PartSpec(ref="J1", value="J", footprint="x",
                 symbol="Connector:USB_C_Receptacle_USB2.0_16P"),
        PartSpec(ref="D1", value="Red LED", footprint="x", symbol="Device:LED"),
        PartSpec(ref="U1", value="STM32", footprint="x",
                 symbol="MCU_ST_STM32L4:STM32L451CETx"),
        PartSpec(ref="U2", value="X", footprint="x", symbol="BQ25622RYKR:BQ25622RYKR"),
        PartSpec(ref="R1", value="10k", footprint="x", symbol="Device:R"),
    ]
    res = infer_roles_from_topology(_circuit(parts))
    for ref, role in res.roles.items():
        if role is not None:
            assert role in ROLE_ENUM, f"{ref}: {role!r} not in ROLE_ENUM"


def test_determinism():
    """Same input → same output, every call. No randomness, no I/O."""
    parts = [
        PartSpec(ref="C1", value="100nF", footprint="x", symbol="Device:C"),
        PartSpec(ref="L1", value="10uH", footprint="x", symbol="Device:L"),
        PartSpec(ref="U1", value="X", footprint="x", symbol="MCU_ST_STM32L4:STM32"),
    ]
    nets = [
        NetSpec(name="+3V3", nodes=[("C1", "1"), ("U1", "1")]),
        NetSpec(name="GND", nodes=[("C1", "2"), ("U1", "2")]),
    ]
    a = infer_roles_from_topology(_circuit(parts, nets))
    b = infer_roles_from_topology(_circuit(parts, nets))
    assert a.roles == b.roles
    assert a.confidence_by_ref == b.confidence_by_ref
    assert a.unrouted_refs == b.unrouted_refs


def test_pattern_constants_exposed():
    """Patterns are exported so the orchestrator (or future agents) can
    extend them without forking the module."""
    assert "STM32" in MCU_LIB_ID_PATTERNS
    assert "BQ25" in POWER_MGMT_LIB_ID_PATTERNS
    assert "TPS" in POWER_MGMT_LIB_ID_PATTERNS


# --- 5. Real-world corpus integration --------------------------------------


CORPUS_PATH = (Path(__file__).resolve().parents[2]
               / "solar_charger" / "extracted_with_purposes.json")


@pytest.mark.skipif(
    not CORPUS_PATH.exists(),
    reason="solar_charger corpus not present at expected path",
)
def test_solar_charger_corpus_coverage():
    """End-to-end: feed the 115-part solar_charger corpus through the
    inference; expect ≥ 80 % role coverage. Failure here means the
    placer's K-series passes won't have enough role signal to engage
    on auto-inferred specs (the half of K20 this slice closes).

    We don't assert the exact role per part — the corpus's
    ``purpose`` strings make the role obvious to a human but parsing
    them is a different kind of inference; the curated rules are
    deliberately conservative.
    """
    corpus = json.loads(CORPUS_PATH.read_text())
    parts: list[PartSpec] = []
    nets: list[NetSpec] = []
    for sheet in corpus["sheets"].values():
        for p in sheet["parts"]:
            parts.append(PartSpec(
                ref=p["ref"], value=p["value"], footprint=p["footprint"],
                symbol=p.get("lib_id"), at_mm=tuple(p["at_mm"]),
                rotation_deg=p["rotation_deg"], subsystem=None,
            ))
        for n in sheet["nets"]:
            nets.append(NetSpec(name=n["name"],
                                nodes=[tuple(node) for node in n["nodes"]]))

    res = infer_roles_from_topology(_circuit(parts, nets))
    n_total = len(parts)
    n_routed = sum(1 for v in res.roles.values() if v is not None)
    coverage = n_routed / n_total
    assert coverage >= 0.80, (
        f"solar_charger corpus coverage regression: {100*coverage:.1f}% "
        f"({n_routed}/{n_total}) — expected ≥ 80%. "
        f"Unrouted refs: {res.unrouted_refs}"
    )
