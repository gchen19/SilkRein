"""Tests for rail sequencing synthesis (SR-100, final scope slice).

Covers: the declared ``sequencing`` block on the supply spec (validation,
archetype passthrough, never-invent), known-answer power-up/power-down
orderings with per-edge rationale, conflict detection (merged-rail
constraint, cycles, unsatisfiable max-delay) as explicit ``ok=False``
verdicts naming the offending constraints, the enable-chain descriptor
(EN ← previous rail's power-good, load-switch / passive honesty flags),
determinism, and — the acceptance gate — the ``analysis/sequence``
round-trip oracle (synthesis and analysis are inverses), including proof
the oracle can fail (non-vacuity).
"""
from __future__ import annotations

import copy
import json

import pytest

from kicad_mcp.authoring.power_synthesis import (
    adc_supply_spec,
    mcu_supply_spec,
    opamp_supply_spec,
    parse_supply_spec,
    synthesize_power_tree,
    synthesize_rail_sequencing,
    verify_rail_sequencing,
)

_SOURCE_5V = {"name": "+5V", "v_nom": 5.0, "v_min": 4.75, "v_max": 5.25,
              "regulated": True}


def _sequenced_parts() -> list[dict]:
    """MCU (core before IO, 1 ms) + ADC (DVDD before AVDD): 3-step chain."""
    return [
        {"ref": "U1", "value": "MCU-GENERIC",
         "supply_spec": mcu_supply_spec(
             vdd=3.3, i_quiescent_a=0.002, i_active_a=0.045,
             vcore=1.2, i_core_a=0.030,
             sequencing=[{"first": "VCORE", "then": "VDD",
                          "min_delay_ms": 1.0, "note": "core before IO"}])},
        {"ref": "U2", "value": "ADC-GENERIC",
         "supply_spec": adc_supply_spec(
             avdd=3.3, i_avdd_a=0.006, dvdd=3.3, i_dvdd_a=0.004,
             sequencing=[{"first": "DVDD", "then": "AVDD"}])},
    ]


def _shared_rail_parts(seq1: list, seq2: list) -> list[dict]:
    """Two parts whose 1.8 V / 3.3 V rails merge, each declaring an order."""
    return [
        {"ref": "U1", "supply_spec": {"rails": [
            {"name": "X", "v_nom": 1.8, "i_active_a": 0.01},
            {"name": "Y", "v_nom": 3.3, "i_active_a": 0.01}],
            "sequencing": seq1}},
        {"ref": "U2", "supply_spec": {"rails": [
            {"name": "P", "v_nom": 1.8, "i_active_a": 0.01},
            {"name": "Q", "v_nom": 3.3, "i_active_a": 0.01}],
            "sequencing": seq2}},
    ]


# ---------------------------------------------------------------------------
# Declared model: validation + archetype passthrough + never-invent
# ---------------------------------------------------------------------------

class TestSequencingSpecModel:
    def test_parse_accepts_and_defaults(self):
        spec = parse_supply_spec({"rails": [
            {"name": "VCORE", "v_nom": 1.2},
            {"name": "VDD", "v_nom": 3.3}],
            "sequencing": [{"first": "VCORE", "then": "VDD"}]})
        (req,) = spec.sequencing
        assert (req.first, req.then) == ("VCORE", "VDD")
        assert req.min_delay_ms is None and req.max_delay_ms is None
        assert req.power_down == "reverse"

    def test_no_declaration_contributes_none(self):
        spec = parse_supply_spec({"rails": [{"name": "VDD", "v_nom": 3.3}]})
        assert spec.sequencing == []

    @pytest.mark.parametrize("bad", [
        {"sequencing": "VCORE before VDD"},                    # not a list
        {"sequencing": [{"first": "VCORE"}]},                  # no then
        {"sequencing": [{"first": "VDD", "then": "VDD"}]},     # same rail
        {"sequencing": [{"first": "VCORE", "then": "NOPE"}]},  # unknown rail
        {"sequencing": [{"first": "VCORE", "then": "VDD",
                         "min_delay_ms": -1}]},                # negative
        {"sequencing": [{"first": "VCORE", "then": "VDD",
                         "min_delay_ms": 5, "max_delay_ms": 1}]},  # min > max
        {"sequencing": [{"first": "VCORE", "then": "VDD",
                         "power_down": "bogus"}]},
    ])
    def test_parse_rejects_malformed(self, bad):
        obj = {"rails": [{"name": "VCORE", "v_nom": 1.2},
                         {"name": "VDD", "v_nom": 3.3}], **bad}
        with pytest.raises(ValueError):
            parse_supply_spec(obj)

    def test_ambiguous_duplicate_rail_name_rejected(self):
        with pytest.raises(ValueError, match="ambiguous"):
            parse_supply_spec({"rails": [
                {"name": "VDD", "v_nom": 3.3},
                {"name": "VDD", "v_nom": 3.3},
                {"name": "VCORE", "v_nom": 1.2}],
                "sequencing": [{"first": "VCORE", "then": "VDD"}]})

    def test_archetypes_pass_sequencing_through(self):
        mcu = mcu_supply_spec(vdd=3.3, i_quiescent_a=0.001, i_active_a=0.01,
                              vcore=1.2,
                              sequencing=[{"first": "VCORE", "then": "VDD"}])
        adc = adc_supply_spec(avdd=3.3, i_avdd_a=0.005, dvdd=3.3,
                              sequencing=[{"first": "DVDD", "then": "AVDD"}])
        op = opamp_supply_spec(v_pos=5.0, v_neg=-5.0, i_quiescent_a=0.001,
                               sequencing=[{"first": "V+", "then": "V-"}])
        for spec in (mcu, adc, op):
            assert len(parse_supply_spec(spec).sequencing) == 1
        # omitted → absent, not an empty invention
        assert "sequencing" not in mcu_supply_spec(
            vdd=3.3, i_quiescent_a=0.001, i_active_a=0.01)


# ---------------------------------------------------------------------------
# Known-answer orderings
# ---------------------------------------------------------------------------

class TestKnownAnswerOrder:
    def test_three_step_power_up_and_reverse_power_down(self):
        design = synthesize_power_tree(_sequenced_parts(), _SOURCE_5V)
        seq = design["sequencing"]
        assert design["ok"] and seq["ok"] and not seq["trivial"]
        assert [s["rails"] for s in seq["power_up"]["steps"]] == [
            ["+1V2"], ["+3V3"], ["+3V3_A"]]
        # power-down defaults to reverse
        assert [s["rails"] for s in seq["power_down"]["steps"]] == [
            ["+3V3_A"], ["+3V3"], ["+1V2"]]

    def test_min_delay_accumulates_into_step_times(self):
        design = synthesize_power_tree(_sequenced_parts(), _SOURCE_5V)
        steps = design["sequencing"]["power_up"]["steps"]
        assert [s["t_min_ms"] for s in steps] == [0.0, 1.0, 1.0]

    def test_per_edge_rationale_names_the_declaring_part(self):
        seq = synthesize_power_tree(_sequenced_parts(),
                                    _SOURCE_5V)["sequencing"]
        declared = [c for c in seq["constraints"] if c["kind"] == "declared"]
        assert {c["declared_by"] for c in declared} == {"U1", "U2"}
        u1 = next(c for c in declared if c["declared_by"] == "U1")
        assert u1["part_rails"] == {"first": "VCORE", "then": "VDD"}
        assert "core before IO" in u1["rationale"]
        assert "U1 declares VCORE before VDD" in u1["rationale"]

    def test_power_down_same_and_none_policies(self):
        parts = _shared_rail_parts(
            [{"first": "X", "then": "Y", "power_down": "same"}], [])
        seq = synthesize_power_tree(parts, _SOURCE_5V)["sequencing"]
        assert [s["rails"] for s in seq["power_down"]["steps"]] == [
            ["+1V8"], ["+3V3"]]  # same order down
        parts = _shared_rail_parts(
            [{"first": "X", "then": "Y", "power_down": "none"}], [])
        seq = synthesize_power_tree(parts, _SOURCE_5V)["sequencing"]
        assert [s["rails"] for s in seq["power_down"]["steps"]] == [
            ["+1V8", "+3V3"]]  # unconstrained down: one step

    def test_unrelated_rails_share_a_step(self):
        # constraint only between U1's rails; U2's 2.5 V rail floats free
        parts = [
            {"ref": "U1", "supply_spec": {"rails": [
                {"name": "A", "v_nom": 1.2, "i_active_a": 0.01},
                {"name": "B", "v_nom": 3.3, "i_active_a": 0.01}],
                "sequencing": [{"first": "A", "then": "B"}]}},
            {"ref": "U2", "supply_spec": {"rails": [
                {"name": "C", "v_nom": 2.5, "i_active_a": 0.01}]}},
        ]
        seq = synthesize_power_tree(parts, _SOURCE_5V)["sequencing"]
        assert [s["rails"] for s in seq["power_up"]["steps"]] == [
            ["+1V2", "+2V5"], ["+3V3"]]


# ---------------------------------------------------------------------------
# Trivial order (no declarations) with the honesty flag
# ---------------------------------------------------------------------------

class TestTrivialOrder:
    def test_no_requirements_yields_single_step_and_flag(self):
        parts = [{"ref": "U1", "supply_spec": {"rails": [
            {"name": "VDD", "v_nom": 3.3, "i_active_a": 0.01},
            {"name": "AVDD", "v_nom": 3.3, "role": "analog",
             "i_active_a": 0.005}]}}]
        design = synthesize_power_tree(parts, _SOURCE_5V)
        seq = design["sequencing"]
        assert design["ok"] and seq["ok"] and seq["trivial"]
        assert [s["rails"] for s in seq["power_up"]["steps"]] == [
            ["+3V3", "+3V3_A"]]
        assert seq["enable_chain"] == []
        assert any("trivial" in r for r in seq["rationale"])
        assert seq["verification"]["ok"]


# ---------------------------------------------------------------------------
# Conflicts: explicit infeasible verdicts, never a forced pick
# ---------------------------------------------------------------------------

class TestConflicts:
    def test_cycle_is_reported_with_offending_constraints(self):
        parts = _shared_rail_parts([{"first": "X", "then": "Y"}],
                                   [{"first": "Q", "then": "P"}])
        design = synthesize_power_tree(parts, _SOURCE_5V)
        seq = design["sequencing"]
        assert not design["ok"] and not seq["ok"]
        up = seq["power_up"]
        assert not up["ok"] and up["steps"] == []
        assert up["cycle_members"] == ["+1V8", "+3V3"]
        assert {c["declared_by"] for c in up["offending_constraints"]} \
            == {"U1", "U2"}
        assert any(c["kind"] == "cycle" and c["direction"] == "power_up"
                   for c in seq["conflicts"])

    def test_constraint_within_merged_rail_is_a_conflict(self):
        parts = [{"ref": "U1", "supply_spec": {"rails": [
            {"name": "A", "v_nom": 3.3, "i_active_a": 0.01},
            {"name": "B", "v_nom": 3.3, "i_active_a": 0.01}],
            "sequencing": [{"first": "A", "then": "B"}]}}]
        design = synthesize_power_tree(parts, _SOURCE_5V)
        seq = design["sequencing"]
        assert not design["ok"] and not seq["ok"]
        (conflict,) = seq["conflicts"]
        assert conflict["kind"] == "constraint_within_merged_rail"
        assert conflict["constraint"]["declared_by"] == "U1"
        assert "same derived rail" in conflict["detail"]

    def test_unsatisfiable_max_delay_is_a_conflict(self):
        parts = [{"ref": "U1", "supply_spec": {"rails": [
            {"name": "A", "v_nom": 1.2, "i_active_a": 0.01},
            {"name": "B", "v_nom": 1.8, "i_active_a": 0.01},
            {"name": "C", "v_nom": 3.3, "i_active_a": 0.01}],
            "sequencing": [
                {"first": "A", "then": "B", "min_delay_ms": 10.0},
                {"first": "B", "then": "C", "min_delay_ms": 10.0},
                {"first": "A", "then": "C", "max_delay_ms": 5.0}]}}]
        design = synthesize_power_tree(parts, _SOURCE_5V)
        seq = design["sequencing"]
        assert not design["ok"] and not seq["ok"]
        (conflict,) = [c for c in seq["conflicts"]
                       if c["kind"] == "max_delay_unsatisfiable"]
        assert conflict["constraint"]["max_delay_ms"] == 5.0

    def test_satisfiable_max_delay_is_a_bringup_warning_not_conflict(self):
        parts = _shared_rail_parts(
            [{"first": "X", "then": "Y", "max_delay_ms": 10.0}], [])
        seq = synthesize_power_tree(parts, _SOURCE_5V)["sequencing"]
        assert seq["ok"] and not seq["conflicts"]
        assert any("max_delay_ms" in w for w in seq["warnings"])


# ---------------------------------------------------------------------------
# Enable-chain descriptor
# ---------------------------------------------------------------------------

class TestEnableChain:
    def test_en_driven_by_previous_rails_power_good(self):
        seq = synthesize_power_tree(_sequenced_parts(),
                                    _SOURCE_5V)["sequencing"]
        chain = {ec["rail"]: ec for ec in seq["enable_chain"]}
        assert set(chain) == {"+3V3", "+3V3_A"}  # step-1 rail has no gate
        ec33 = chain["+3V3"]
        assert ec33["controllable"] and ec33["pg_primary"] == "+1V2"
        # EN target is the rail's first regulator stage
        first_stage = next(r for r in seq_design_regs(seq, "+3V3"))
        assert ec33["en_target"]["ref"] == first_stage
        (pg,) = ec33["pg_sources"]
        assert pg["rail"] == "+1V2" and pg["pg_from"] is not None
        assert chain["+3V3_A"]["pg_primary"] == "+3V3"

    def test_direct_rail_delayed_needs_load_switch(self):
        parts = [{"ref": "U1", "supply_spec": {"rails": [
            {"name": "A", "v_nom": 3.3, "i_active_a": 0.01},
            {"name": "B", "v_nom": 5.0, "v_min": 4.5, "v_max": 5.5,
             "i_active_a": 0.01}],
            "sequencing": [{"first": "A", "then": "B"}]}}]
        seq = synthesize_power_tree(parts, _SOURCE_5V)["sequencing"]
        (ec,) = seq["enable_chain"]
        assert ec["rail"] == "+5V" and not ec["controllable"]
        assert ec["requires_load_switch"] and ec["en_target"] is None
        assert any("load switch" in w for w in seq["warnings"])
        # the oracle skips what an EN chain cannot realize — honesty flag
        (skipped,) = seq["verification"]["skipped_constraints"]
        assert skipped["constraint"]["then_rail"] == "+5V"

    def test_pg_source_without_regulator_notes_supervisor(self):
        # first rail is direct (source itself) → no regulator to give PG
        parts = [{"ref": "U1", "supply_spec": {"rails": [
            {"name": "A", "v_nom": 5.0, "v_min": 4.5, "v_max": 5.5,
             "i_active_a": 0.01},
            {"name": "B", "v_nom": 3.3, "i_active_a": 0.01}],
            "sequencing": [{"first": "A", "then": "B"}]}}]
        seq = synthesize_power_tree(parts, _SOURCE_5V)["sequencing"]
        (ec,) = seq["enable_chain"]
        assert ec["rail"] == "+3V3" and ec["controllable"]
        (pg,) = ec["pg_sources"]
        assert pg["pg_from"] is None and "supervisor" in pg["note"]
        assert seq["verification"]["ok"]

    def test_min_delay_gets_timing_note(self):
        seq = synthesize_power_tree(_sequenced_parts(),
                                    _SOURCE_5V)["sequencing"]
        ec = next(e for e in seq["enable_chain"] if e["rail"] == "+3V3")
        assert any("order, not timing" in n for n in ec["notes"])


def seq_design_regs(seq: dict, rail: str) -> list[str]:
    """First-stage regulator ref(s) recorded in the enable chain for a rail."""
    return [ec["en_target"]["ref"] for ec in seq["enable_chain"]
            if ec["rail"] == rail and ec["en_target"]]


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------

class TestDeterminism:
    def test_repeat_runs_are_byte_identical(self):
        a = synthesize_power_tree(_sequenced_parts(), _SOURCE_5V)
        b = synthesize_power_tree(_sequenced_parts(), _SOURCE_5V)
        assert json.dumps(a["sequencing"], sort_keys=True) \
            == json.dumps(b["sequencing"], sort_keys=True)

    def test_tiebreak_is_name_sorted_within_step(self):
        parts = [{"ref": "U1", "supply_spec": {"rails": [
            {"name": "A", "v_nom": 1.2, "i_active_a": 0.01},
            {"name": "B", "v_nom": 2.5, "i_active_a": 0.01},
            {"name": "C", "v_nom": 1.8, "i_active_a": 0.01},
            {"name": "D", "v_nom": 3.3, "i_active_a": 0.01}],
            "sequencing": [{"first": "A", "then": "B"},
                           {"first": "A", "then": "C"},
                           {"first": "A", "then": "D"}]}}]
        seq = synthesize_power_tree(parts, _SOURCE_5V)["sequencing"]
        assert [s["rails"] for s in seq["power_up"]["steps"]] == [
            ["+1V2"], ["+1V8", "+2V5", "+3V3"]]


# ---------------------------------------------------------------------------
# The round-trip oracle (analysis/sequence is the inverse)
# ---------------------------------------------------------------------------

class TestSequenceRoundTrip:
    def test_analysis_timeline_reproduces_the_declared_order(self):
        design = synthesize_power_tree(_sequenced_parts(), _SOURCE_5V)
        v = design["sequencing"]["verification"]
        assert v["ok"] and v["analysis"]["ok"]
        assert v["proposed_check"] == {"ok": True, "violations": [],
                                       "warnings": []}
        checks = v["constraint_step_checks"]
        assert len(checks) == 2 and all(c["ok"] for c in checks)
        for c in checks:
            assert c["first_step"] < c["then_step"]

    def test_round_trip_covers_two_stage_chains_and_bias(self):
        # analog rail off 12V source → buck+LDO chain; plus a bias divider
        parts = [
            {"ref": "U1", "supply_spec": {"rails": [
                {"name": "DVDD", "v_nom": 3.3, "i_active_a": 0.02},
                {"name": "AVDD", "v_nom": 5.0, "role": "analog",
                 "i_active_a": 0.08}],
                "sequencing": [{"first": "DVDD", "then": "AVDD"}]}},
            {"ref": "U2", "supply_spec": {"rails": [
                {"name": "VMID", "v_nom": 2.5, "role": "bias",
                 "i_active_a": 0.000001}]}},
        ]
        src = {"name": "VIN", "v_nom": 12.0}
        design = synthesize_power_tree(parts, src)
        seq = design["sequencing"]
        avdd = next(r for r in design["rails"]
                    if r["domain"] == "analog")
        assert avdd["topology"] == "buck+ldo"  # two-stage chain exercised
        assert seq["ok"] and seq["verification"]["ok"]

    def test_oracle_is_not_vacuous(self):
        # Tamper with the synthesized order: reverse the power-up steps.
        design = synthesize_power_tree(_sequenced_parts(), _SOURCE_5V)
        broken = copy.deepcopy(design)
        steps = broken["sequencing"]["power_up"]["steps"]
        steps.reverse()
        for i, s in enumerate(steps, start=1):
            s["step"] = i
        v = verify_rail_sequencing(broken)
        assert not v["ok"]
        assert v["proposed_check"]["violations"]

    def test_infeasible_sequencing_short_circuits_verification(self):
        parts = _shared_rail_parts([{"first": "X", "then": "Y"}],
                                   [{"first": "Q", "then": "P"}])
        design = synthesize_power_tree(parts, _SOURCE_5V)
        v = design["sequencing"]["verification"]
        assert not v["ok"] and v["skipped"]

    def test_verify_requires_sequencing(self):
        design = synthesize_power_tree(_sequenced_parts(), _SOURCE_5V)
        del design["sequencing"]
        with pytest.raises(ValueError, match="sequencing"):
            verify_rail_sequencing(design)


# ---------------------------------------------------------------------------
# Integration with the top-level result
# ---------------------------------------------------------------------------

class TestIntegration:
    def test_sequencing_rides_the_top_level_result(self):
        design = synthesize_power_tree(_sequenced_parts(), _SOURCE_5V)
        assert design["ok"]
        assert design["verification"]["ok"]          # power_tree oracle
        assert design["sequencing"]["verification"]["ok"]

    def test_verify_false_still_reports_feasibility(self):
        parts = _shared_rail_parts([{"first": "X", "then": "Y"}],
                                   [{"first": "Q", "then": "P"}])
        design = synthesize_power_tree(parts, _SOURCE_5V, verify=False)
        assert not design["ok"]
        assert "verification" not in design

    def test_standalone_synthesis_matches_embedded(self):
        parts = _sequenced_parts()
        design = synthesize_power_tree(parts, _SOURCE_5V)
        standalone = synthesize_rail_sequencing(design, parts)
        embedded = dict(design["sequencing"])
        embedded.pop("verification")
        assert json.dumps(standalone, sort_keys=True) \
            == json.dumps(embedded, sort_keys=True)
