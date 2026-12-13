"""Enhanced ERC (Phase 13a) — tests against solar_charger ground truth.

Expectations encoded here come from the manual netlist walk documented in
``design/phase_13_enhanced_erc.md`` and the exploratory session where we
identified 7 power rails, 6 regulators, and concluded solar_charger has no
power-cycle violations.

A synthetic-cycle test proves the detector catches real issues.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis import (
    CausalityGraph, NetGraph,
    annotate, build_enable_tree, build_power_tree,
    check_floating_control_pins, check_power_cycles, check_voltage_mismatch,
    classify_net, classify_pin_function, infer_rail_voltage,
    derive_boot_sequence, verify_boot_sequence, render_sequence_mermaid,
    identify_regulators, render_enable_tree, render_power_tree,
)
from kicad_mcp.schematic import describe_project

REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "solar_charger" / "solar_charger.kicad_pro"


@pytest.fixture(scope="module")
def describe():
    return describe_project(PROJECT)


@pytest.fixture(scope="module")
def graph(describe) -> NetGraph:
    g = NetGraph.from_describe(describe)
    annotate(g)
    return g


# --- unit: classifiers ---

def test_classify_net_power_rails():
    assert classify_net("+3V0") == "power"
    assert classify_net("+5V") == "power"
    assert classify_net("+VSYS") == "power"
    assert classify_net("VBUS") == "power"
    assert classify_net("+BATT") == "power"
    assert classify_net("VCC_3V3") == "power"


def test_classify_net_ground():
    assert classify_net("GND") == "ground"
    assert classify_net("AGND") == "ground"
    assert classify_net("/sheet1/GND") == "ground"


def test_classify_net_signals():
    assert classify_net("BQ25622_I2C_SDA") == "signal"
    assert classify_net("DISPLAY_SPI_CLK") == "signal"
    assert classify_net("TPS61235P_EN_N") == "signal"


def test_classify_pin_function_enable_and_reset():
    assert classify_pin_function("EN_7") == "enable"
    assert classify_pin_function("NRST_7") == "reset"
    assert classify_pin_function("PG_3") == "power_good"
    assert classify_pin_function("ON_3") == "enable"


def test_classify_pin_function_power():
    assert classify_pin_function("VIN_3") == "power_in"
    assert classify_pin_function("VCC_24") == "power_in"
    assert classify_pin_function("VOUT_12") == "power_out"
    assert classify_pin_function("GND_1") == "ground"


# --- integration: solar_charger ground truth ---

def test_solar_charger_power_nets_identified(graph: NetGraph):
    """Rule classifier should flag the 7 known power rails + 1 ground."""
    power_nets = {name for name, t in graph.net_tags.items() if t.kind == "power"}
    ground_nets = {name for name, t in graph.net_tags.items() if t.kind == "ground"}
    expected_power = {"+3V0", "+3V0_Display", "+5V", "+BATT", "+VDC", "+VSYS", "VBUS"}
    assert expected_power.issubset(power_nets), f"missing: {expected_power - power_nets}"
    assert "GND" in ground_nets


def test_solar_charger_regulators_identified(graph: NetGraph):
    """Should find U2 (boost), U3 (charger), U4 (LDO), U5 (USB), U7 (load sw)."""
    regs = identify_regulators(graph)
    refs = {r.ref for r in regs}
    expected = {"U2", "U3", "U4", "U5", "U7"}
    missing = expected - refs
    assert not missing, f"missing regulators: {missing}; found: {sorted(refs)}"


def test_solar_charger_power_tree_shape(graph: NetGraph):
    """Shape invariants for solar_charger's power tree."""
    pt = build_power_tree(graph)
    sources = set(pt["sources"])
    rails_by_name = {r["name"]: r for r in pt["rails"]}

    # +VDC (solar) and +BATT (battery) are pure external sources — no regulator.
    for name in ("+VDC", "+BATT"):
        assert name in sources, f"{name} should be in sources; got {sorted(sources)}"
        assert rails_by_name[name]["source_component"] is None

    # VBUS may or may not be listed as a source — depends on whether the USB
    # power controller (U5/U6) has pins classified as power_out on VBUS. What
    # must be true is that VBUS appears as a rail at all.
    assert "VBUS" in rails_by_name

    # +VSYS is produced by U3 (BQ25622 charger).
    assert rails_by_name["+VSYS"]["source_component"] == "U3", \
        f"+VSYS should be produced by U3, got {rails_by_name['+VSYS']['source_component']}"

    # +3V0 has many consumers.
    assert rails_by_name["+3V0"]["consumer_count"] > 5


def test_enable_tree_known_patterns(graph: NetGraph):
    """Concrete enable patterns from the manual walk:

    - U7.ON driven actively by U1 (MCU) via DISPLAY_PWR_EN
    - U5.EN tied to +5V (rail-tied)
    - U4.EN hardware-pulled (no GPIO, has R13)
    """
    pt = build_power_tree(graph)
    enable = build_enable_tree(graph, causality=pt["causality"])

    # DISPLAY_PWR_EN: MCU GPIO drives U7.ON
    mcu_to_u7 = [
        e for e in enable["active_edges"]
        if e["driver"] == "U1" and e["target"] == "U7"
    ]
    assert mcu_to_u7, f"expected MCU→U7 active edge; active_edges={enable['active_edges'][:5]}"

    # U5.EN tied directly to +5V
    u5_rail_tied = [r for r in enable["rail_tied"] if r["target"] == "U5"]
    assert u5_rail_tied, f"expected U5 rail-tied; rail_tied={enable['rail_tied']}"
    assert u5_rail_tied[0]["rail"] == "+5V"


def test_solar_charger_has_no_critical_power_cycles(graph: NetGraph):
    """Solar_charger's design should be cycle-free (manual walk confirmed this)."""
    pt = build_power_tree(graph)
    build_enable_tree(graph, causality=pt["causality"])  # populates enable edges
    result = check_power_cycles(graph, pt["causality"])
    assert result["critical"] == [], (
        f"solar_charger should have no critical cycles but detector flagged: {result['critical']}"
    )


def test_synthetic_cycle_is_detected(graph: NetGraph):
    """Inject a fake MCU → LDO enable edge on top of the real dependency,
    creating a cycle: U4 produces +3V0 which powers U1, so if U1 also enables
    U4, we close the loop. Detector must flag it."""
    pt = build_power_tree(graph)
    enable = build_enable_tree(graph, causality=pt["causality"])
    causality = pt["causality"]

    # Real edges already present: U4 → +3V0 (derive), +3V0 → U1 (power).
    # Fake edge closes the loop: U1 → U4 via a pretend GPIO-as-EN.
    causality.add_enable_edge("U1", "U4", via_net="SYNTHETIC_FAKE_EN")

    result = check_power_cycles(graph, causality)
    assert result["cycle_count"] > 0, \
        f"synthetic cycle should produce at least one SCC; got {result}"
    all_cycles = result["critical"] + result["info"]
    found = any("U1" in c["cycle"] and "U4" in c["cycle"] for c in all_cycles)
    assert found, f"expected cycle containing U1 and U4; got {all_cycles}"


# --- mermaid output ---

def test_power_tree_mermaid_has_expected_structure(graph: NetGraph):
    pt = build_power_tree(graph)
    diagram = render_power_tree(pt)
    assert diagram.startswith("flowchart TD")
    # External sources should appear
    assert "VBUS" in diagram
    # At least one regulator
    assert "U3" in diagram or "BQ25622" in diagram
    # Edges use -->
    assert "-->" in diagram


def test_enable_tree_mermaid_renders(graph: NetGraph):
    pt = build_power_tree(graph)
    enable = build_enable_tree(graph, causality=pt["causality"])
    diagram = render_enable_tree(enable)
    assert diagram.startswith("flowchart LR")
    # MCU driving U7 (display enable) should show up
    assert "U1" in diagram
    assert "U7" in diagram


# --- end-to-end: print the real diagrams so a human can eyeball them ---

# --- phase 13b: algorithm C — floating control pins ---

def test_floating_pin_detection_and_suppression(graph: NetGraph):
    """Solar_charger has U1.NRST connecting only to RC filter; algorithm C
    should suppress it by default (STM32 internal pull-up) but surface it."""
    pt = build_power_tree(graph)
    et = build_enable_tree(graph, causality=pt["causality"])
    result = check_floating_control_pins(graph, enable_tree_result=et)

    # STM32 NRST case should appear in suppressed, not violations.
    stm32_nrst = [
        s for s in result["suppressed"]
        if s["ref"] == "U1" and s["function"] == "reset"
    ]
    assert stm32_nrst, (
        f"Expected STM32 NRST to be suppressed by internal-pull rule; "
        f"violations={result['violations']} suppressed={result['suppressed']}"
    )
    # And its record should indicate which rule matched.
    assert "STM32" in stm32_nrst[0]["suppressed_by"]


def test_floating_pin_synthetic_error(graph: NetGraph):
    """Inject an unsuppressed floating enable by pretending a component's
    enable pin has no driver/pull. Achieved by bypassing the default rule
    with an empty ``extra_internal_pulls`` and validating result shape."""
    pt = build_power_tree(graph)
    et = build_enable_tree(graph, causality=pt["causality"])

    # Fake an unsuppressed floating pin by mutating enable_tree output directly.
    et_copy = {
        **et,
        "floating": [
            {"target": "FAKE_U99", "target_pin": "3", "function": "enable",
             "net": "FAKE_NET"},
        ],
    }
    graph.components["FAKE_U99"] = {"ref": "FAKE_U99", "value": "FAKE_PART"}
    result = check_floating_control_pins(graph, enable_tree_result=et_copy)
    assert result["violation_count"] == 1
    v = result["violations"][0]
    assert v["ref"] == "FAKE_U99"
    assert v["severity"] == "warning"  # enable → warning; reset → error
    assert v["suggested_fix"]


# --- phase 13b: algorithm D — voltage mismatch ---

def test_voltage_inference_for_known_rails():
    assert infer_rail_voltage("+3V3") == 3.3
    assert infer_rail_voltage("+5V") == 5.0
    assert infer_rail_voltage("+1V8") == 1.8
    assert infer_rail_voltage("+3V0") == 3.0
    assert infer_rail_voltage("+3V0_Display") == 3.0
    assert infer_rail_voltage("VBUS") == 5.0
    assert infer_rail_voltage("+VSYS") is None  # varies with battery
    assert infer_rail_voltage("+VDC") is None   # external, unknown


def test_solar_charger_rail_voltages_populated(graph: NetGraph):
    """After annotate(), power rails with parseable names should have voltages."""
    rails = {name: t for name, t in graph.net_tags.items() if t.kind == "power"}
    assert rails["+3V0"].voltage_nominal_v == 3.0
    assert rails["+3V0_Display"].voltage_nominal_v == 3.0
    assert rails["+5V"].voltage_nominal_v == 5.0
    assert rails["VBUS"].voltage_nominal_v == 5.0
    # +VSYS and +VDC intentionally unset — both are variable supplies.
    assert rails["+VSYS"].voltage_nominal_v is None


def test_voltage_mismatch_check_runs_on_solar_charger(graph: NetGraph):
    """The check must at least run without error and return a structured shape.

    solar_charger is a mixed-domain board (3.3V digital + 5V USB), so some
    warnings are expected at USB-C interfaces. We assert structure here; the
    specific violation list is too dependent on signal naming to hard-assert.
    """
    build_power_tree(graph)
    result = check_voltage_mismatch(graph)
    for key in ("violation_count", "warning_count", "violations", "warnings"):
        assert key in result
    # Every violation/warning record has the required structure.
    for rec in result["violations"] + result["warnings"]:
        assert "net" in rec and "voltage_domains" in rec and "severity" in rec
        assert "reason" in rec and "suggested_fix" in rec
        assert len(rec["voltage_domains"]) >= 2  # must actually span domains


# --- phase 12a close-out: pull-up rails + diff pairs ---

def test_pull_up_detection_on_i2c_net(graph: NetGraph):
    """I²C nets on solar_charger have pull-ups to +3V0 — must surface
    effective_voltage_v = 3.0V so the mismatch check stops false-flagging."""
    scl = graph.net_tags.get("BQ25622_I2C_SCL")
    sda = graph.net_tags.get("BQ25622_I2C_SDA")
    assert scl and scl.pull_up_rail == "+3V0"
    assert sda and sda.pull_up_rail == "+3V0"
    assert scl.effective_voltage_v == 3.0
    assert sda.effective_voltage_v == 3.0


def test_pull_up_detection_on_u4_enable(graph: NetGraph):
    """U4 LDO's EN is hw-pulled up to +BATT via R13."""
    et = graph.net_tags.get("Net-(U4-EN)")
    assert et and et.pull_up_rail == "+BATT"
    assert et.effective_voltage_v == 3.7


def test_voltage_mismatch_dropped_after_pull_up_inference(graph: NetGraph):
    """After Phase 12a pull-up detection, previously-warned I²C and status
    signals with pull-ups to +3V0 must no longer be flagged — because their
    effective logic voltage is set by the pull-up, not the chip VDD."""
    build_power_tree(graph)
    result = check_voltage_mismatch(graph)
    # I²C/INT/PG signals on BQ25622 (which is on +BATT rail) now have
    # effective_voltage_v=3.0V via pull-ups and should NOT appear in warnings.
    flagged = {v["net"] for v in result["violations"] + result["warnings"]}
    for pulled_net in ("BQ25622_I2C_SCL", "BQ25622_I2C_SDA", "BQ25622_INT",
                       "BQ25622_PG", "BQ25622_STAT"):
        assert pulled_net not in flagged, (
            f"{pulled_net} should not be flagged — it has an effective "
            f"voltage from pull-up. Flagged set: {flagged}"
        )


def test_diff_pair_detection_usb(graph: NetGraph):
    """solar_charger's U6 USB switcher has DP1/DM1 nets — must be paired."""
    dp = graph.net_tags.get("Net-(U6-DP1)")
    dm = graph.net_tags.get("Net-(U6-DM1)")
    assert dp and dm
    assert dp.diff_partner == "Net-(U6-DM1)"
    assert dm.diff_partner == "Net-(U6-DP1)"
    assert dp.signal_class == "diff_pair"
    assert dm.signal_class == "diff_pair"


# --- phase 12a close-out ---

def test_connector_structural_diff_pair_pads_differ(graph: NetGraph):
    """J1 (USB-C) has Net-(J1-D+-PadA6) / Net-(J1-D--PadA7) — the pad
    numbers differ between positive and negative legs, so name-based
    substitution can't reach the pair. The connector-structural pass must."""
    pn = graph.net_tags.get("Net-(J1-D+-PadA6)")
    nn = graph.net_tags.get("Net-(J1-D--PadA7)")
    assert pn and nn, "expected both J1 USB-C diff-pair nets to exist"
    assert pn.diff_partner == "Net-(J1-D--PadA7)"
    assert nn.diff_partner == "Net-(J1-D+-PadA6)"
    assert pn.signal_class == "diff_pair"
    assert nn.signal_class == "diff_pair"
    # Sourced by the structural matcher, not name-sub.
    assert pn.sources.get("diff_partner") == "connector_structural"
    assert nn.sources.get("diff_partner") == "connector_structural"


def test_passive_traversal_unifies_swdio_through_series_r(graph: NetGraph):
    """SWDIO on solar_charger goes MCU → R20 → J4.SWDIO/TMS header. Both
    nets must land in the same logical_signal_group so downstream
    classification/voltage propagation follows the chain."""
    mcu_side = graph.net_tags.get("/MCU_Touch_Display_GDEY0213B74-T11/SWDIO")
    j4_side = graph.net_tags.get("Net-(J4-SWDIO/TMS)")
    assert mcu_side and j4_side
    assert mcu_side.logical_signal_group is not None
    assert mcu_side.logical_signal_group == j4_side.logical_signal_group
    # Canonical should be deterministic (sorted first).
    assert mcu_side.logical_signal_group == sorted([
        "/MCU_Touch_Display_GDEY0213B74-T11/SWDIO", "Net-(J4-SWDIO/TMS)",
    ])[0]


def test_passive_traversal_propagates_swd_class(graph: NetGraph):
    """The connector-side net Net-(J4-SWDIO/TMS) doesn't match any
    signal-class regex on its own. After passive traversal lands it in the
    MCU SWDIO group, it inherits signal_class=swd."""
    j4 = graph.net_tags.get("Net-(J4-SWDIO/TMS)")
    assert j4 is not None
    assert j4.signal_class == "swd", (
        f"expected swd via passive-traversal; got {j4.signal_class} "
        f"(sources: {j4.sources})"
    )


def test_passive_traversal_stops_at_pullups(graph: NetGraph):
    """A pull-up resistor has one pin on a power rail, so it must NOT
    merge the signal net with the rail (or with any other signal net
    sharing that pull-up). Sanity check: BQ25622_I2C_SDA is pulled to
    +3V0 — its logical group must not include +3V0 or any unrelated net."""
    sda = graph.net_tags.get("BQ25622_I2C_SDA")
    assert sda is not None
    if sda.logical_signal_group:
        # If SDA landed in a group at all, that group must not contain
        # the +3V0 rail name.
        members = {
            n for n, t in graph.net_tags.items()
            if t.logical_signal_group == sda.logical_signal_group
        }
        assert "+3V0" not in members
        # And for this specific solar_charger net, SDA has no series
        # passive so should be a singleton — expect no group tag at all.
    # Stricter: SDA has no series passive. It should have no group.
    assert sda.logical_signal_group is None


def test_multiple_pull_ups_synthetic():
    """Solar_charger has no signal with 2 distinct pull-up rails. Build a
    synthetic describe with one resistor to +3V0 and another to +5V on
    the same net and assert ``multiple_pull_ups`` fires."""
    synth = {
        "components": [
            {"ref": "R1", "value": "10k"},
            {"ref": "R2", "value": "10k"},
            {"ref": "U1", "value": "CHIP"},
        ],
        "nets": [
            {"name": "+3V0", "code": "1", "nodes": [
                {"ref": "R1", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "+5V", "code": "2", "nodes": [
                {"ref": "R2", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "WEIRDLY_PULLED", "code": "3", "nodes": [
                {"ref": "R1", "pin": "2", "pinfunction": None, "pintype": None},
                {"ref": "R2", "pin": "2", "pinfunction": None, "pintype": None},
                {"ref": "U1", "pin": "1", "pinfunction": "IO1",
                 "pintype": "bidirectional"},
            ]},
        ],
    }
    g = NetGraph.from_describe(synth)
    annotate(g)
    tags = g.net_tags["WEIRDLY_PULLED"]
    assert tags.multiple_pull_ups is True
    assert set(tags.pull_up_rails) == {"+3V0", "+5V"}
    # Canonical is sorted-first.
    assert tags.pull_up_rail == "+3V0"


def test_voltage_mismatch_catches_chain_through_series_r():
    """A level-shift-required chain (Chip A on 5V -> series R -> Chip B on
    3.3V) must flag as a voltage-domain crossing. Before the Phase 12a
    logical_signal_group upgrade, each side was single-domain and the check
    missed it."""
    synth = {
        "components": [
            {"ref": "U1", "value": "MCU_5V"},
            {"ref": "U2", "value": "MCU_3V3"},
            {"ref": "R1", "value": "100"},
        ],
        "nets": [
            {"name": "+5V", "code": "1", "nodes": [
                {"ref": "U1", "pin": "1", "pinfunction": "VCC",
                 "pintype": "power_in"},
            ]},
            {"name": "+3V3", "code": "2", "nodes": [
                {"ref": "U2", "pin": "1", "pinfunction": "VCC",
                 "pintype": "power_in"},
            ]},
            {"name": "U1_OUT", "code": "3", "nodes": [
                {"ref": "U1", "pin": "2", "pinfunction": "OUT",
                 "pintype": "output"},
                {"ref": "R1", "pin": "1", "pinfunction": None, "pintype": None},
            ]},
            {"name": "U2_IN", "code": "4", "nodes": [
                {"ref": "U2", "pin": "2", "pinfunction": "IN",
                 "pintype": "input"},
                {"ref": "R1", "pin": "2", "pinfunction": None, "pintype": None},
            ]},
        ],
    }
    g = NetGraph.from_describe(synth)
    annotate(g)

    # Sanity: R1 should have unified U1_OUT and U2_IN into a logical group.
    u1_out = g.net_tags.get("U1_OUT")
    u2_in = g.net_tags.get("U2_IN")
    assert u1_out.logical_signal_group == u2_in.logical_signal_group

    result = check_voltage_mismatch(g)
    # Must flag exactly one cross-domain chain covering U1 (5V) + U2 (3.3V).
    all_flagged = result["violations"] + result["warnings"]
    assert any(
        set(d["voltage_v"] for d in rec["voltage_domains"]) == {5.0, 3.3}
        for rec in all_flagged
    ), f"expected 5V/3.3V mismatch on the R1 chain, got {all_flagged}"
    # And the flagged record should cite both member nets via
    # logical_signal_members.
    cross_rec = next(
        r for r in all_flagged
        if set(d["voltage_v"] for d in r["voltage_domains"]) == {5.0, 3.3}
    )
    assert cross_rec["logical_signal_members"] == ["U1_OUT", "U2_IN"]


def test_enable_tree_mermaid_surfaces_ultimate_drivers(graph: NetGraph):
    """Phase 12a close-out: mermaid must render dotted edges from each
    ultimate driver into the gate node so reviewers see the full chain
    U1 -.-> [U8] --> U2.EN — not just U8 --> U2."""
    from kicad_mcp.analysis import build_enable_tree
    from kicad_mcp.analysis.mermaid import render_enable_tree
    et = build_enable_tree(graph)
    diagram = render_enable_tree(et)
    # Proximate edge still present
    assert 'C_U8["U8"] -->' in diagram, "proximate U8→U2 edge missing"
    # Dotted ultimate-driver edge from U1 into U8 via a TPS25810 pin.
    assert 'C_U1["U1"] -.->' in diagram and "C_U8" in diagram, (
        f"U1 ultimate-driver edge into U8 missing: {diagram}"
    )


def test_logic_gate_walkback_u8(graph: NetGraph):
    """U8 is an SN74LVC1G00 single-gate NAND whose output drives U2.EN.
    Walking back must expose U1 (MCU) as an ultimate driver on
    TPS25810_UFP_N / TPS61235P_EN_N — not just U8 as the proximate gate."""
    from kicad_mcp.analysis import build_enable_tree
    tree = build_enable_tree(graph)
    # Find the U8 → U2 edge.
    u2_edge = next(
        (e for e in tree["active_edges"]
         if e["driver"] == "U8" and e["target"] == "U2"),
        None,
    )
    assert u2_edge is not None, "expected U8 → U2.EN edge"
    assert "ultimate_drivers" in u2_edge
    ultimate_refs = {u["ref"] for u in u2_edge["ultimate_drivers"]}
    # U1 (MCU) must appear as an ultimate driver (it drives TPS25810_UFP_N
    # via a GPIO, feeding U8's input).
    assert "U1" in ultimate_refs, (
        f"expected U1 as ultimate driver; got {ultimate_refs}"
    )


# --- phase 13c: boot sequence derivation + verification ---

def test_boot_sequence_derives_ok(graph: NetGraph):
    """solar_charger has a valid boot order (no cycles)."""
    pt = build_power_tree(graph)
    build_enable_tree(graph, causality=pt["causality"])
    seq = derive_boot_sequence(graph, pt["causality"])
    assert seq["ok"], f"expected valid boot sequence; reason={seq.get('reason')}"
    assert len(seq["steps"]) > 0
    assert seq["cycles"] == []


def test_boot_sequence_respects_dependencies(graph: NetGraph):
    """Key ordering invariants that must hold on solar_charger."""
    pt = build_power_tree(graph)
    build_enable_tree(graph, causality=pt["causality"])
    seq = derive_boot_sequence(graph, pt["causality"])

    # Build name → step index map.
    step_of: dict[str, int] = {}
    for step in seq["steps"]:
        for n in step["nodes"]:
            step_of[n] = step["step"]

    # Sanity: every component/rail in the design that's on a power dependency
    # must appear in some step.
    assert "U1" in step_of  # MCU must have a step
    assert "U4" in step_of  # LDO must have a step
    assert "+3V0" in step_of
    assert "+BATT" in step_of

    # Specific orderings that must hold:
    assert step_of["+BATT"] < step_of["U4"], "+BATT must come up before U4 LDO"
    assert step_of["U4"] < step_of["+3V0"], "U4 must come up before +3V0"
    assert step_of["+3V0"] < step_of["U1"], "+3V0 must come up before U1 MCU"
    assert step_of["U1"] < step_of["U7"], "U1 must come up before it enables U7"
    assert step_of["U7"] < step_of["+3V0_Display"], "U7 must come up before +3V0_Display"


def test_boot_sequence_with_cycle_is_undefined():
    """If the causality graph has a real cycle, boot sequence is undefined."""
    # Build a tiny synthetic graph with a cycle. (SR-601: the local re-import of
    # CausalityGraph was dropped — it shadowed the module-level import with the
    # identical object, `kicad_mcp.analysis` just re-exports `.graph`.)
    fake_graph = NetGraph(components={"A": {"ref": "A"}, "B": {"ref": "B"}},
                          nets={}, pin_to_net={})
    cg = CausalityGraph()
    cg.add_enable_edge("A", "B")
    cg.add_enable_edge("B", "A")
    seq = derive_boot_sequence(fake_graph, cg)
    assert seq["ok"] is False
    assert seq["cycles"], "cycle should be reported"


def test_verify_boot_sequence_catches_out_of_order(graph: NetGraph):
    """Placing U3 (charger) before U1 (MCU that enables it) must be flagged."""
    pt = build_power_tree(graph)
    build_enable_tree(graph, causality=pt["causality"])

    # Deliberately incorrect: U3 in step 2, U1 in step 4.
    proposed = [
        {"step": 1, "nodes": ["+BATT", "+VDC"]},
        {"step": 2, "nodes": ["U3"]},             # wrong — needs U1 enable
        {"step": 3, "nodes": ["+VSYS"]},
        {"step": 4, "nodes": ["U1"]},
    ]
    result = verify_boot_sequence(graph, pt["causality"], proposed)
    assert result["ok"] is False
    # Expect a violation on U3 step 2 citing U1.
    u3_violations = [v for v in result["violations"] if v["node"] == "U3"]
    assert u3_violations
    missing = [m["prerequisite"] for m in u3_violations[0]["missing_prereqs"]]
    assert "U1" in missing


def test_verify_boot_sequence_accepts_correct_order(graph: NetGraph):
    """A sequence that matches the derived order should validate cleanly."""
    pt = build_power_tree(graph)
    build_enable_tree(graph, causality=pt["causality"])
    derived = derive_boot_sequence(graph, pt["causality"])
    # Reconstruct the proposed sequence from the derived one.
    proposed = [
        {"step": step["step"], "nodes": step["nodes"]}
        for step in derived["steps"]
    ]
    result = verify_boot_sequence(graph, pt["causality"], proposed)
    assert result["ok"] is True, f"derived sequence should verify clean; violations={result['violations']}"


def test_sequence_mermaid_renders(graph: NetGraph):
    pt = build_power_tree(graph)
    build_enable_tree(graph, causality=pt["causality"])
    seq = derive_boot_sequence(graph, pt["causality"])
    diagram = render_sequence_mermaid(seq)
    assert diagram.startswith("sequenceDiagram")
    assert "participant" in diagram
    assert "U1" in diagram  # MCU must appear
    assert "+3V0" in diagram or "_3V0" in diagram


def test_emit_real_diagrams(graph: NetGraph, capsys):
    """Emit the actual mermaid for solar_charger to stdout for manual inspection."""
    pt = build_power_tree(graph)
    enable = build_enable_tree(graph, causality=pt["causality"])
    cycles = check_power_cycles(graph, pt["causality"])

    print("\n\n--- POWER TREE ---")
    print(render_power_tree(pt))
    print("\n\n--- ENABLE TREE ---")
    print(render_enable_tree(enable))
    print("\n\n--- CYCLE CHECK ---")
    print(f"cycle_count: {cycles['cycle_count']}")
    print(f"critical:    {len(cycles['critical'])}")
    print(f"info:        {len(cycles['info'])}")


# --- Phase 12d: layout rules from classification ---------------------------


def test_derive_layout_rules_solar_charger(graph: NetGraph):
    """solar_charger should produce the classes we expect + assignments for
    every known rail and the USB diff pair."""
    from kicad_mcp.analysis import derive_layout_rules

    patch = derive_layout_rules(graph)

    class_names = {c.name for c in patch.classes}
    assert {"Default", "Ground", "Power", "HighCurrent_Power",
            "DiffPair_USB"}.issubset(class_names), (
        f"expected core classes, got: {sorted(class_names)}"
    )

    assignments = {a.pattern: a.netclass for a in patch.assignments}
    # Ground
    assert assignments.get("GND") == "Ground"
    # High-current power rails
    for rail in ("+BATT", "+VDC", "+VSYS", "+5V", "VBUS"):
        assert assignments.get(rail) == "HighCurrent_Power", (
            f"{rail} should be high-current, got {assignments.get(rail)}"
        )
    # Lower-current logic rails
    assert assignments.get("+3V0") == "Power"
    assert assignments.get("+3V0_Display") == "Power"
    # USB diff pair — solar_charger's USB-C upstream port (U6 switcher) +
    # downstream USB-C receptacle (J1). Both are USB D+/D- nets; the J1 pair
    # is picked up by the Phase 12a close-out connector-structural matcher.
    assert assignments.get("Net-(U6-DM1)") == "DiffPair_USB"
    assert assignments.get("Net-(U6-DP1)") == "DiffPair_USB"
    assert assignments.get("Net-(J1-D+-PadA6)") == "DiffPair_USB"
    assert assignments.get("Net-(J1-D--PadA7)") == "DiffPair_USB"

    # Summary counts should track what we saw.
    assert patch.summary["ground"] == 1
    assert patch.summary["power_high_current"] == 5
    # 4 USB diff-pair nets = 2 pairs × 2 members each.
    assert patch.summary["diff_pair_usb"] == 4


def test_net_class_priority_ordering():
    """More-specific classes must sort before Default in the patch output."""
    from kicad_mcp.analysis import derive_layout_rules

    # Minimal synthetic graph — no components needed, just net tags.
    synthetic = NetGraph(components={}, nets={}, pin_to_net={})
    annotate(synthetic)  # no-op on empty, but exercises the call path

    # Hand-populate net_tags so derivation has something to work with.
    from kicad_mcp.analysis.graph import NetTags
    synthetic.nets = {"+BATT": [], "GND": []}
    synthetic.net_tags = {
        "+BATT": NetTags(kind="power", voltage_nominal_v=3.7),
        "GND": NetTags(kind="ground"),
    }

    patch = derive_layout_rules(synthetic)
    priorities = [c.priority for c in patch.classes]
    # Patch order should be ascending priority (= descending specificity),
    # with Default last.
    assert priorities == sorted(priorities), priorities
    assert patch.classes[-1].name == "Default"


def test_diff_pair_kicad_dict_fills_fields():
    """`to_kicad_dict` must emit a complete diff-pair triple when any is set."""
    from kicad_mcp.analysis import DIFF_PAIR_USB_CLASS

    d = DIFF_PAIR_USB_CLASS.to_kicad_dict()
    assert "diff_pair_gap" in d
    assert "diff_pair_width" in d
    assert "diff_pair_via_gap" in d
    # KiCad requires all three — zero would mean "use clearance," but None
    # would crash KiCad's loader.
    assert d["diff_pair_gap"] > 0
    assert d["diff_pair_width"] > 0


def test_apply_layout_rules_writes_pro_idempotently(graph: NetGraph, tmp_path):
    """Applying the patch twice must produce a byte-identical file."""
    import shutil

    from kicad_mcp.analysis import (
        apply_layout_rules_to_pro, derive_layout_rules,
    )

    src = PROJECT
    dst = tmp_path / "solar_charger.kicad_pro"
    shutil.copy(src, dst)

    patch = derive_layout_rules(graph)
    r1 = apply_layout_rules_to_pro(dst, patch)
    first_bytes = dst.read_bytes()
    r2 = apply_layout_rules_to_pro(dst, patch)
    second_bytes = dst.read_bytes()

    assert r1["ok"] is True and r2["ok"] is True
    assert first_bytes == second_bytes, "apply should be idempotent"
    # Second application should report no changes.
    assert r2["changed_fields"] == []


def test_apply_layout_rules_dry_run_leaves_file_untouched(tmp_path):
    """`dry_run=True` must return the diff without writing."""
    import shutil

    from kicad_mcp.analysis import (
        apply_layout_rules_to_pro, derive_layout_rules,
    )

    src = PROJECT
    dst = tmp_path / "sc.kicad_pro"
    shutil.copy(src, dst)
    before_bytes = dst.read_bytes()

    g = NetGraph.from_describe(describe_project(PROJECT))
    annotate(g)
    patch = derive_layout_rules(g)
    result = apply_layout_rules_to_pro(dst, patch, dry_run=True)

    assert result["dry_run"] is True
    assert dst.read_bytes() == before_bytes, "dry_run should not write"
    # `after` must still reflect what would have been written.
    assert len(result["after"]["netclass_patterns"]) == len(patch.assignments)


def test_apply_layout_rules_preserves_erc_and_drc(tmp_path):
    """A patched project should still pass ERC/DRC — the 4a voltage divider loop.

    Validates that netclass_patterns with literal names don't break KiCad's
    project loader and that the resulting DRC behavior matches the spec
    (one unconnected VOUT group, no other violations).
    """
    from kicad_mcp.authoring import build_project
    from kicad_mcp.analysis import (
        apply_layout_rules_to_pro, derive_layout_rules,
    )
    from kicad_mcp.cli import KiCadCli

    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [100, 52]},
        ],
        "nets": [
            {"name": "+5V",  "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND",  "nodes": [["R2", "2"]]},
        ],
    }
    res = build_project(spec, tmp_path, project_name="vd")
    g = NetGraph.from_describe(describe_project(res["files"]["pro"]))
    annotate(g)
    patch = derive_layout_rules(g)
    apply_layout_rules_to_pro(res["files"]["pro"], patch)

    # +5V is a known high-current rail.
    assignments = {a.pattern: a.netclass for a in patch.assignments}
    assert assignments["+5V"] == "HighCurrent_Power"
    assert assignments["GND"] == "Ground"

    # ERC/DRC still valid after patch.
    cli = KiCadCli()
    erc = cli.erc(res["files"]["sch"], report_path=tmp_path / "erc.json")
    assert erc.returncode == 0
    drc = cli.drc(res["files"]["pcb"], report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    assert drc.returncode == 0
    assert drc.report.get("violations", []) == []


def test_render_rules_report_has_all_classes(graph: NetGraph):
    """Markdown report should include every class header + summary line."""
    from kicad_mcp.analysis import derive_layout_rules, render_rules_report

    patch = derive_layout_rules(graph)
    md = render_rules_report(patch)
    for cls in patch.classes:
        assert f"`{cls.name}` class" in md, f"missing {cls.name} header"
    assert "_Summary:" in md
