"""Tests for authoring/power_synthesis (SR-100 sessions 1-2).

Covers: the declared supply-spec data model (three archetypes), rail
derivation (minimum rail set, noise-domain separation, split/negative
handling, per-rail rationale), the consumption budget + headroom policy,
the LDO-vs-switcher decision table with real dissipation watts vs
package-realistic limits, the SR-89 requirement-dict interchange shape, and —
the acceptance gate — the power_tree round-trip oracle + pin_voltage
grading, including proof the oracle can fail (non-vacuity).
"""
from __future__ import annotations

import copy

import pytest
from silkroute.parts.footprints.triage_model import PartRequirement

import math

from kicad_mcp.authoring.power_synthesis import (
    BIAS_DECOUPLE_CORNER_HZ,
    BIAS_DIVIDER_TOTAL_OHMS,
    BIAS_LOAD_CURRENT_FRACTION,
    DEFAULT_EFFICIENCY_FLOOR,
    DEFAULT_HEADROOM_FRACTION,
    PACKAGE_THERMAL_TABLE,
    adc_supply_spec,
    derive_rails,
    mcu_supply_spec,
    opamp_supply_spec,
    package_usable_w,
    parse_supply_spec,
    synthesize_power_tree,
    verify_power_design,
)


# ---------------------------------------------------------------------------
# Fixtures: the two known-answer designs the issue demands
# ---------------------------------------------------------------------------

def _mixed_signal_parts() -> list[dict]:
    """MCU + ADC + op-amp off one regulated 5V source."""
    opamp = opamp_supply_spec(v_pos=5.0, i_quiescent_a=0.003)
    # rail-to-rail single-supply op-amp: wide window overlapping AVDD
    opamp["rails"][0].update({"v_min": 2.7, "v_max": 5.5})
    return [
        {"ref": "U1", "value": "MCU-GENERIC",
         "supply_spec": mcu_supply_spec(
             vdd=3.3, i_quiescent_a=0.002, i_active_a=0.045)},
        {"ref": "U2", "value": "ADC-GENERIC",
         "supply_spec": adc_supply_spec(
             avdd=3.3, i_avdd_a=0.006, dvdd=3.3, i_dvdd_a=0.004)},
        {"ref": "U3", "value": "OPAMP-GENERIC", "supply_spec": opamp},
        {"ref": "U4", "value": "IO-EXPANDER", "supply_spec": {"rails": [
            {"name": "VCC", "v_nom": 5.0, "v_min": 4.5, "v_max": 5.5,
             "i_active_a": 0.020}]}},
    ]


_SOURCE_5V = {"name": "+5V", "v_nom": 5.0, "v_min": 4.75, "v_max": 5.25,
              "regulated": True}


def _split_rail_parts() -> list[dict]:
    """Split ±5V op-amp off a 12V source."""
    return [{"ref": "U1", "value": "OPAMP-SPLIT",
             "supply_spec": opamp_supply_spec(
                 v_pos=5.0, v_neg=-5.0,
                 i_quiescent_a=0.002, i_active_a=0.013)}]


def _one_rail(v_nom, i_active, *, role="digital", **kw) -> list[dict]:
    rail = {"name": "VDD", "v_nom": v_nom, "i_active_a": i_active,
            "role": role, **kw}
    return [{"ref": "U1", "supply_spec": {"rails": [rail]}}]


# ---------------------------------------------------------------------------
# Supply-spec data model
# ---------------------------------------------------------------------------

class TestSupplySpecModel:
    def test_parse_defaults_window_and_flags(self):
        spec = parse_supply_spec({"rails": [{"name": "VDD", "v_nom": 3.3}]})
        rail = spec.rails[0]
        assert rail.v_min == pytest.approx(3.3 * 0.95)
        assert rail.v_max == pytest.approx(3.3 * 1.05)
        assert rail.analog_clean is False
        assert rail.role == "digital"

    def test_analog_and_reference_roles_default_clean(self):
        spec = parse_supply_spec({"rails": [
            {"name": "AVDD", "v_nom": 3.3, "role": "analog"},
            {"name": "VREF", "v_nom": 2.5, "role": "reference"},
        ]})
        assert all(r.analog_clean for r in spec.rails)

    @pytest.mark.parametrize("bad", [
        {"rails": []},
        {"rails": [{"name": "X"}]},                              # no v_nom
        {"rails": [{"name": "X", "v_nom": 0.0}]},                # zero
        {"rails": [{"name": "X", "v_nom": 3.3, "v_min": 3.6}]},  # inverted
        {"rails": [{"name": "X", "v_nom": 1.0, "v_min": -1.0,
                    "v_max": 2.0}]},                             # spans 0
        {"rails": [{"name": "X", "v_nom": 3.3, "role": "bogus"}]},
        {"rails": [{"name": "X", "v_nom": -2.5, "role": "reference",
                    "v_min": -3.0, "v_max": -2.0}]},             # neg ref
        {"rails": [{"name": "X", "v_nom": 3.3, "i_active_a": -1}]},
        {"rails": [{"name": "X", "v_nom": 3.3}], "split_supply": True},
    ])
    def test_parse_rejects_malformed(self, bad):
        with pytest.raises(ValueError):
            parse_supply_spec(bad)

    def test_archetypes_cover_the_three_shapes(self):
        op = parse_supply_spec(opamp_supply_spec(v_pos=12.0, v_neg=-12.0,
                                                 i_quiescent_a=0.001))
        assert op.split_supply and {r.name for r in op.rails} == {"V+", "V-"}
        assert [r.negative for r in sorted(op.rails, key=lambda r: r.name)] \
            == [False, True]

        adc = parse_supply_spec(adc_supply_spec(
            avdd=3.3, i_avdd_a=0.01, dvdd=1.8, i_dvdd_a=0.005, vref=2.5))
        by_name = {r.name: r for r in adc.rails}
        assert by_name["AVDD"].analog_clean
        assert not by_name["DVDD"].analog_clean
        assert by_name["VREF"].role == "reference"

        mcu = parse_supply_spec(mcu_supply_spec(
            vdd=3.3, i_quiescent_a=0.001, i_active_a=0.05,
            vcore=1.2, i_core_a=0.08))
        assert {r.name for r in mcu.rails} == {"VDD", "VCORE"}


# ---------------------------------------------------------------------------
# Rail derivation
# ---------------------------------------------------------------------------

class TestRailDerivation:
    def test_mixed_signal_minimum_rail_set(self):
        rails = derive_rails(_mixed_signal_parts(), _SOURCE_5V)
        by_name = {r["name"]: r for r in rails}
        # digital 3.3 merges MCU VDD + ADC DVDD; analog 3.3 merges ADC AVDD
        # + the wide-window op-amp; the 5V digital load rides the source.
        assert set(by_name) == {"+3V3", "+3V3_A", "+5V"}
        assert {f"{m['ref']}.{m['rail']}"
                for m in by_name["+3V3"]["members"]} == {"U1.VDD", "U2.DVDD"}
        assert {f"{m['ref']}.{m['rail']}"
                for m in by_name["+3V3_A"]["members"]} == {"U2.AVDD", "U3.V+"}
        assert by_name["+5V"]["direct"] is True
        assert by_name["+3V3_A"]["analog_clean"] is True

    def test_analog_never_merges_with_digital_and_rationale_says_why(self):
        rails = derive_rails(_mixed_signal_parts(), _SOURCE_5V)
        by_name = {r["name"]: r for r in rails}
        assert by_name["+3V3"]["v_target"] == by_name["+3V3_A"]["v_target"]
        text = " ".join(by_name["+3V3"]["rationale"]
                        + by_name["+3V3_A"]["rationale"])
        assert "analog-clean" in text
        assert "not merged" in text

    def test_disjoint_windows_do_not_merge(self):
        rails = derive_rails([
            {"ref": "U1", "supply_spec": {"rails": [
                {"name": "VDD", "v_nom": 1.8, "v_min": 1.71, "v_max": 1.89}]}},
            {"ref": "U2", "supply_spec": {"rails": [
                {"name": "VDD", "v_nom": 3.3, "v_min": 3.0, "v_max": 3.6}]}},
        ])
        assert {r["name"] for r in rails} == {"+1V8", "+3V3"}
        text = " ".join(sum((r["rationale"] for r in rails), []))
        assert "windows disjoint" in text

    def test_split_rail_flags_negative_domain(self):
        rails = derive_rails(_split_rail_parts())
        by_name = {r["name"]: r for r in rails}
        assert set(by_name) == {"+5V_A", "VEE_A"}
        neg = by_name["VEE_A"]
        assert neg["negative"] and neg["v_target"] == -5.0
        assert any("inverting topology" in line for line in neg["rationale"])

    def test_every_rail_records_rationale(self):
        for rails in (derive_rails(_mixed_signal_parts(), _SOURCE_5V),
                      derive_rails(_split_rail_parts())):
            for r in rails:
                assert r["rationale"], f"rail {r['name']} has no rationale"

    def test_direct_requires_regulated_source(self):
        unregulated = dict(_SOURCE_5V, regulated=False)
        rails = derive_rails(_mixed_signal_parts(), unregulated)
        assert not any(r["direct"] for r in rails)

    def test_duplicate_refs_rejected(self):
        parts = _one_rail(3.3, 0.1) * 2
        with pytest.raises(ValueError, match="duplicate"):
            derive_rails(parts)


# ---------------------------------------------------------------------------
# Consumption budget
# ---------------------------------------------------------------------------

class TestBudget:
    def test_budget_sums_iq_plus_active_with_default_headroom(self):
        r = synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V)
        b = r["budget"]["per_rail"]["+3V3"]
        assert b["i_quiescent_a"] == pytest.approx(0.002)
        assert b["i_active_a"] == pytest.approx(0.049)
        assert b["i_budget_a"] == pytest.approx(
            0.051 * (1 + DEFAULT_HEADROOM_FRACTION))
        assert b["p_budget_w"] == pytest.approx(3.3 * b["i_budget_a"])
        assert b["headroom_fraction"] == DEFAULT_HEADROOM_FRACTION

    def test_headroom_override(self):
        r = synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V,
                                  headroom=0.0, verify=False)
        b = r["budget"]["per_rail"]["+3V3"]
        assert b["i_budget_a"] == pytest.approx(0.051)

    def test_source_totals_surface_for_sizing(self):
        r = synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V)
        b = r["budget"]
        # source current = both LDO inputs (pass + ground current) + direct load
        regs = {reg["output_rail"]: reg for reg in r["regulators"]}
        expected = (regs["+3V3"]["i_in_a"] + regs["+3V3_A"]["i_in_a"]
                    + b["per_rail"]["+5V"]["i_budget_a"])
        assert b["source_current_a"] == pytest.approx(expected, abs=1e-6)
        assert b["source_power_w"] == pytest.approx(5.0 * expected, abs=1e-5)
        assert b["regulator_dissipation_w"] > 0

    def test_source_overcurrent_warns(self):
        r = synthesize_power_tree(
            _one_rail(3.3, 2.0),
            {"name": "+5V", "v_nom": 5.0, "i_max_a": 1.0}, verify=False)
        assert any("exceeds the declared source capability" in w
                   for w in r["warnings"])


# ---------------------------------------------------------------------------
# Regulator selection decision table (real watts, package limits)
# ---------------------------------------------------------------------------

class TestDecisionTable:
    def test_small_drop_small_current_is_ldo(self):
        r = synthesize_power_tree(_one_rail(3.3, 0.05),
                                  {"name": "+5V", "v_nom": 5.0})
        (reg,) = r["regulators"]
        assert reg["kind"] == "ldo"
        # (5.0 - 3.3) V x 0.065 A = 0.1105 W, inside SOT-23-5's derated limit
        assert reg["dissipation_w"] == pytest.approx(1.7 * 0.065)
        assert reg["package"] == "SOT-23-5"

    def test_package_escalates_with_dissipation(self):
        # 0.325 A budget -> 0.634 W at 5.25 V in: above SOT-23-5 (0.24 W) and
        # SOT-89 (0.5 W), inside SOT-223 (0.85 W).
        r = synthesize_power_tree(_one_rail(3.3, 0.25),
                                  {"name": "+5V", "v_nom": 5.0})
        (reg,) = r["regulators"]
        assert reg["kind"] == "ldo"
        assert reg["dissipation_w"] == pytest.approx(1.7 * 0.325)
        assert reg["dissipation_max_w"] == pytest.approx(1.95 * 0.325)
        assert reg["package"] == "SOT-223"
        assert any("rejected" in line for line in reg["rationale"])

    def test_thermal_infeasible_ldo_becomes_buck(self):
        # (12.6 - 1.8) V x 1.56 A = 16.8 W at the source maximum: no package
        # survives -> buck.
        r = synthesize_power_tree(_one_rail(1.8, 1.2, role="core"),
                                  {"name": "+12V", "v_nom": 12.0})
        (reg,) = r["regulators"]
        assert reg["kind"] == "buck"
        text = " ".join(reg["rationale"])
        assert "16.8" in text and "rejected" in text

    def test_efficiency_floor_forces_buck_at_meaningful_current(self):
        # 3.3/12 = 0.275 < 0.60 at 260 mA -> buck even though thermal also fails
        r = synthesize_power_tree(_one_rail(3.3, 0.2),
                                  {"name": "+12V", "v_nom": 12.0})
        (reg,) = r["regulators"]
        assert reg["kind"] == "buck"
        assert any("efficiency" in line.lower() for line in reg["rationale"])

    def test_efficiency_floor_waived_below_current_threshold(self):
        # 20 mA at eta=0.42: milliwatts wasted, LDO stays.
        r = synthesize_power_tree(_one_rail(5.0, 0.015),
                                  {"name": "+12V", "v_nom": 12.0})
        (reg,) = r["regulators"]
        assert reg["kind"] == "ldo"
        assert any("waived" in line for line in reg["rationale"])

    def test_analog_large_drop_is_ldo_post_switcher(self):
        r = synthesize_power_tree(_one_rail(5.0, 0.15, role="analog"),
                                  {"name": "+12V", "v_nom": 12.0})
        kinds = [reg["kind"] for reg in r["regulators"]]
        assert kinds == ["buck", "ldo"]
        pre, post = r["regulators"]
        assert pre["output_rail"] == "+6V_PRE"
        assert post["input_rail"] == "+6V_PRE"
        # post-LDO dissipation is the 1 V margin x budget current: real watts
        assert post["dissipation_w"] == pytest.approx(1.0 * 0.15 * 1.3)
        assert r["intermediate_rails"][0]["name"] == "+6V_PRE"

    @pytest.mark.parametrize(("v_min", "kind"), [(4.0, "buck_boost"), (4.6, "buck")])
    def test_pre_stage_is_a_buck_only_above_its_own_output(self, v_min, kind):
        # #587: heat at 14 V rules the LDO out; a buck cannot make 4.3 V from 4.0 V.
        r = synthesize_power_tree(_one_rail(3.3, 0.3, role="analog"),
                                  {"v_nom": 5.0, "v_min": v_min, "v_max": 14.0})
        pre, post = r["regulators"]
        assert (pre["kind"], post["kind"]) == (kind, "ldo")
        assert pre["output_v"] == pytest.approx(4.3)

    def test_boost_when_target_above_source(self):
        r = synthesize_power_tree(_one_rail(5.0, 0.1),
                                  {"name": "+3V3", "v_nom": 3.3})
        (reg,) = r["regulators"]
        assert reg["kind"] == "boost"
        assert any("boost topology mandatory" in line
                   for line in reg["rationale"])

    def test_buck_boost_when_source_window_straddles_target(self):
        r = synthesize_power_tree(
            _one_rail(3.3, 0.1),
            {"name": "VBAT", "v_nom": 3.7, "v_min": 3.0, "v_max": 4.2})
        (reg,) = r["regulators"]
        assert reg["kind"] == "buck_boost"
        assert any("straddles" in line for line in reg["rationale"])

    def test_split_rail_negative_analog_gets_inverter_plus_ldo(self):
        r = synthesize_power_tree(_split_rail_parts(),
                                  {"name": "+12V", "v_nom": 12.0})
        by_rail = {}
        for reg in r["regulators"]:
            by_rail.setdefault(reg["for_rail"], []).append(reg["kind"])
        assert by_rail["+5V_A"] == ["ldo"]
        assert by_rail["VEE_A"] == ["inverting", "negative_ldo"]

    def test_reference_rail_selects_voltage_reference(self):
        r = synthesize_power_tree(
            [{"ref": "U1", "supply_spec": adc_supply_spec(
                avdd=3.3, i_avdd_a=0.01, vref=2.5)}],
            {"name": "+5V", "v_nom": 5.0})
        by_class = {reg["requirement"]["part_class"] for reg in r["regulators"]}
        assert "voltage_reference" in by_class

    @pytest.mark.parametrize(("vref", "v_in", "kinds"), [
        (5.0, 3.3, ["boost", "reference"]),
        (3.3, 3.3, ["buck_boost", "reference"]),
        (3.0, 3.3, ["buck_boost", "reference"]),   # 3.135 V at worst: no dropout
        (2.5, 3.3, ["reference"])])
    def test_a_reference_without_headroom_gets_a_switcher_in_front(self, vref, v_in, kinds):
        """A 5 V series reference was fed from 3.3 V, at a loss of -0.2 W."""
        r = synthesize_power_tree(_one_rail(vref, 0.1, role="reference"), {"v_nom": v_in})
        assert r["ok"] and [reg["kind"] for reg in r["regulators"]] == kinds
        last = r["regulators"][-1]
        assert last["value"].startswith("VREF-LDO_")
        assert last["input_window"][0] >= vref + r["policy"]["ldo_dropout_v"]
        assert last["dissipation_w"] > 0 and last["thermal"]["loss_w"] > 0
        assert last["requirement"]["part_class"] == "voltage_reference"

    def test_direct_rail_emits_no_regulator(self):
        r = synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V)
        direct = [rail for rail in r["rails"] if rail["direct"]]
        assert len(direct) == 1 and direct[0]["topology"] == "direct"
        assert not any(reg["for_rail"] == direct[0]["name"]
                       for reg in r["regulators"])

    def test_every_regulator_records_rationale(self):
        for r in (synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V),
                  synthesize_power_tree(_split_rail_parts(),
                                        {"name": "+12V", "v_nom": 12.0})):
            for reg in r["regulators"]:
                assert reg["rationale"], f"{reg['ref']} has no rationale"

    def test_package_limits_are_real_watts(self):
        # The table's derated limits must match theta-JA arithmetic.
        for name, theta in PACKAGE_THERMAL_TABLE:
            assert package_usable_w(theta) == pytest.approx(
                0.70 * (125.0 - 50.0) / theta)


# ---------------------------------------------------------------------------
# Worst-case input corners and the heat verdict (#587)
# ---------------------------------------------------------------------------

class TestWorstCaseCorners:
    def test_ldo_heat_is_judged_at_the_input_maximum(self):
        # 0.13 A from 14 V to 3.3 V is 1.39 W, six times SOT-23-5's limit.
        r = synthesize_power_tree(
            _one_rail(3.3, 0.1), {"v_nom": 5.0, "v_min": 4.5, "v_max": 14.0})
        (reg,) = r["regulators"]
        assert reg["kind"] == "ldo" and reg["package"] == "TO-263"
        assert reg["dissipation_w"] == pytest.approx(0.221)
        assert reg["dissipation_max_w"] == pytest.approx(10.7 * 0.13)
        t = reg["thermal"]
        assert t["ok"] is True and t["loss_w"] == reg["dissipation_max_w"]
        # θJA carries the same 0.70 derating the package limit does
        assert t["t_junction_c"] == pytest.approx(50 + 1.391 * 30 / 0.70, abs=0.1)
        assert r["ok"] is True

    def test_no_package_for_the_loss_is_not_ok(self):
        r = synthesize_power_tree(_one_rail(5.0, 5.0, role="analog"),
                                  {"name": "+24V", "v_nom": 24.0})
        post = r["regulators"][-1]
        assert post["kind"] == "ldo" and post["package"] is None
        # 1.3 V at the top of the pre-rail's window, 6.5 A
        assert post["dissipation_max_w"] == pytest.approx(1.3 * 6.5)
        assert post["thermal"]["ok"] is False
        assert post["thermal"]["t_junction_c"] > post["thermal"]["t_junction_max_c"]
        assert r["ok"] is False and r["verification"]["ok"] is True
        assert r["thermal"]["no_package"] == [post["ref"]]
        assert any(post["ref"] in w and "no allowed package" in w
                   for w in r["warnings"])

    def test_a_package_ceiling_can_be_what_leaves_nothing(self):
        kw = {"parts": _one_rail(2.5, 0.2, role="reference"),
              "source": {"name": "+5V", "v_nom": 5.0}, "verify": False}
        assert synthesize_power_tree(**kw)["ok"] is True
        r = synthesize_power_tree(**kw, package_ceiling="SOT-23-5")
        assert r["ok"] is False
        assert r["regulators"][0]["thermal"]["package"] == "SOT-23-5"

    def test_an_unchecked_switcher_loss_warns(self):
        r = synthesize_power_tree(
            _one_rail(5.0, 10.0), {"v_nom": 3.6, "v_min": 3.4, "v_max": 3.8})
        (reg,) = r["regulators"]
        assert reg["kind"] == "boost"
        assert reg["dissipation_max_w"] == pytest.approx(11.47, abs=0.01)
        assert reg["thermal"]["checked"] is False
        assert reg["thermal"]["ok"] is None and reg["thermal"]["t_junction_c"] is None
        assert r["thermal"]["not_checked"] == [reg["ref"]]
        (w,) = [w for w in r["warnings"] if "was not checked" in w]
        assert "11.47 W" in w and "largest package" in w

    def test_source_current_is_judged_at_the_input_minimum(self):
        src = {"v_nom": 3.7, "v_min": 2.7, "v_max": 4.2, "i_max_a": 1.5}
        r = synthesize_power_tree(_one_rail(5.0, 0.7), src)
        assert r["budget"]["source_current_a"] == pytest.approx(1.447, abs=1e-3)
        assert r["budget"]["source_current_max_a"] == pytest.approx(1.983, abs=1e-3)
        assert any("1.983 A at the 2.7 V source minimum" in w for w in r["warnings"])
        roomy = synthesize_power_tree(_one_rail(5.0, 0.7), {**src, "i_max_a": 2.0})
        assert not any("source current" in w for w in roomy["warnings"])

    def test_ambient_changes_the_package_choice(self):
        src = {"name": "+5V", "v_nom": 5.0}
        picks = {}
        for ambient in (None, 25.0, 50.0, 85.0):
            r = synthesize_power_tree(_one_rail(3.3, 0.1), src, ambient_c=ambient)
            picks[ambient] = r["regulators"][0]["package"]
            assert r["policy"]["t_ambient_c"] == (50.0 if ambient is None else ambient)
        # 0.25 W at 5.25 V in
        assert picks == {None: "SOT-89", 25.0: "SOT-23-5", 50.0: "SOT-89",
                         85.0: "SOT-89"}
        hot = synthesize_power_tree(_one_rail(3.3, 0.1), src, ambient_c=100.0)
        assert hot["regulators"][0]["package"] == "SOT-223"

    @pytest.mark.parametrize("ambient", [125.0, 200.0, float("nan")])
    def test_ambient_at_or_past_the_junction_limit_is_refused(self, ambient):
        with pytest.raises(ValueError, match="ambient_c"):
            synthesize_power_tree(_one_rail(3.3, 0.1),
                                  {"name": "+5V", "v_nom": 5.0}, ambient_c=ambient)

    def test_ambient_reaches_the_mcp_tool(self):
        from kicad_mcp import server
        r = server.synthesize_power_tree(
            _one_rail(3.3, 0.1), {"name": "+5V", "v_nom": 5.0}, {"ambient_c": 100})
        assert r["policy"]["t_ambient_c"] == 100.0
        assert r["regulators"][0]["package"] == "SOT-223"


# ---------------------------------------------------------------------------
# SR-89 requirement interchange shape (plain dicts; exact contract)
# ---------------------------------------------------------------------------

_REQ_KEYS = {"part_class", "constraints", "package_ceiling", "availability",
             "priorities"}
_OPS = {"==", "<=", ">=", "range", "enum"}


class TestRequirementInterchange:
    def _all_requirements(self):
        designs = [
            synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V,
                                  verify=False),
            synthesize_power_tree(_split_rail_parts(),
                                  {"name": "+12V", "v_nom": 12.0},
                                  verify=False),
            synthesize_power_tree(
                [{"ref": "U1", "supply_spec": adc_supply_spec(
                    avdd=3.3, i_avdd_a=0.01, vref=2.5)}],
                {"name": "+5V", "v_nom": 5.0}, verify=False),
        ]
        reqs = [req for d in designs for req in d["requirements"]]
        assert reqs
        return reqs

    def test_exact_interchange_shape(self):
        for req in self._all_requirements():
            assert set(req) == _REQ_KEYS | {"operating_point"}
            parsed = PartRequirement.from_dict(req)     # triage understands all of it (#594)
            assert set(parsed.operating_point.asked) == {
                "supply", "output voltage", "load", "ambient"}
            assert isinstance(req["part_class"], str) and req["part_class"]
            assert isinstance(req["constraints"], list) and req["constraints"]
            for c in req["constraints"]:
                assert set(c) == {"field", "op", "value", "unit"}
                assert isinstance(c["field"], str)
                assert c["op"] in _OPS
                assert c["unit"] is None or isinstance(c["unit"], str)
                if c["op"] == "range":
                    lo, hi = c["value"]
                    assert lo <= hi
                if c["op"] == "enum":
                    assert isinstance(c["value"], list)
            assert req["package_ceiling"] is None or isinstance(
                req["package_ceiling"], str)
            avail = req["availability"]
            assert avail is None or (
                isinstance(avail["min_stock"], int)
                and isinstance(avail["lifecycle"], str))
            assert isinstance(req["priorities"], list) and req["priorities"]

    def test_analog_final_stage_carries_noise_constraints(self):
        r = synthesize_power_tree(_one_rail(5.0, 0.15, role="analog"),
                                  {"name": "+12V", "v_nom": 12.0},
                                  verify=False)
        pre, post = r["regulators"]
        assert "psrr_db" in {c["field"] for c in post["datasheet_constraints"]}
        assert "output noise" in post["not_in_requirement"][0]["want"]
        assert pre["not_in_requirement"] == []          # pre-stage is noisy ok
        assert post["requirement"]["priorities"][0] == "junction_margin"

    def test_ldo_requirement_carries_dropout_and_junction_limits(self):
        r = synthesize_power_tree(_one_rail(3.3, 0.25),
                                  {"name": "+5V", "v_nom": 5.0}, verify=False)
        (reg,) = r["regulators"]
        by_field = {c["field"]: c for c in reg["requirement"]["constraints"]}
        assert by_field["dropout_voltage"]["op"] == "<="
        assert by_field["dropout_voltage"]["value"] == pytest.approx(4.75 - 3.3)
        assert by_field["junction_temperature"] == {
            "field": "junction_temperature", "op": "<=", "value": 125.0, "unit": "C"}
        assert by_field["junction_margin"]["op"] == ">="
        # the stage's own pick is no ceiling: it would refuse the cooler, larger parts
        assert (reg["package"], reg["requirement"]["package_ceiling"]) == ("SOT-223", None)

    def test_switcher_requirement_names_its_topology_as_the_class(self):
        r = synthesize_power_tree(_one_rail(1.8, 1.2),
                                  {"name": "+12V", "v_nom": 12.0},
                                  verify=False)
        (reg,) = r["regulators"]
        assert reg["requirement"]["part_class"] == "buck"
        assert [c["field"] for c in reg["datasheet_constraints"]] == ["efficiency_pct"]


# ---------------------------------------------------------------------------
# The free oracle: power_tree round trip + pin_voltage grading
# ---------------------------------------------------------------------------

class TestRoundTripOracle:
    def test_mixed_signal_round_trip_is_clean(self):
        r = synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V)
        v = r["verification"]
        assert v["ok"] is True and r["ok"] is True
        assert v["mismatches"] == []
        assert v["tolerance"]["violation_count"] == 0
        assert v["tolerance"]["warning_count"] == 0
        # sources -> regulators -> rails -> consumers all reproduced
        assert v["extracted"]["sources"] == ["+5V"]
        ex_rails = {x["name"]: x for x in v["extracted"]["rails"]}
        assert set(ex_rails) == {"+5V", "+3V3", "+3V3_A"}
        assert ex_rails["+3V3"]["voltage_nominal_v"] == pytest.approx(3.3)
        # +5V source feeds: 2 LDO inputs + the direct consumer pin
        assert ex_rails["+5V"]["consumer_count"] == 3
        assert ex_rails["+3V3"]["consumer_count"] == 2   # U1.VDD + U2.DVDD
        assert ex_rails["+3V3_A"]["consumer_count"] == 2  # U2.AVDD + U3.V+
        regs = {x["ref"]: x for x in v["extracted"]["regulators"]}
        assert regs["VR1"]["kind_guess"] == "ldo"
        # grading was non-vacuous: every synthesized power_in pin resolved
        # 5 consumer rail pins + 2 regulator inputs
        assert v["graded_power_in_pins"] == 7

    def test_split_rail_round_trip_enriches_negative_rails(self):
        r = synthesize_power_tree(_split_rail_parts(),
                                  {"name": "+12V", "v_nom": 12.0})
        v = r["verification"]
        assert v["ok"] is True
        assert v["mismatches"] == []
        # negative rails cannot carry voltage in a name: enriched, and listed
        assert v["enriched_rails"] == ["VEE_A", "VEE_PRE"]
        ex_rails = {x["name"]: x for x in v["extracted"]["rails"]}
        assert set(ex_rails) == {"+12V", "+5V_A", "VEE_PRE", "VEE_A"}
        assert ex_rails["VEE_A"]["voltage_nominal_v"] == pytest.approx(-5.0)
        assert ex_rails["VEE_PRE"]["source_component"] == "VR2"
        assert ex_rails["VEE_A"]["source_component"] == "VR3"
        # grading covered the negative-rail pins too (declared windows)
        assert v["tolerance"]["violation_count"] == 0
        assert v["tolerance"]["warning_count"] == 0
        assert v["graded_power_in_pins"] == 5  # 2 op-amp pins + 3 reg inputs

    def test_round_trip_holds_across_decision_table(self):
        cases = [
            (_one_rail(5.0, 0.15, role="analog"),
             {"name": "+12V", "v_nom": 12.0}),                 # buck+ldo
            (_one_rail(1.8, 1.2), {"name": "+12V", "v_nom": 12.0}),  # buck
            (_one_rail(5.0, 0.1), {"name": "+3V3", "v_nom": 3.3}),   # boost
            (_one_rail(3.3, 0.1),
             {"name": "VBAT", "v_nom": 3.7, "v_min": 3.0,
              "v_max": 4.2}),                                  # buck_boost
            ([{"ref": "U1", "supply_spec": adc_supply_spec(
                avdd=3.3, i_avdd_a=0.01, vref=2.5)}],
             {"name": "+5V", "v_nom": 5.0}),                   # reference
        ]
        for parts, source in cases:
            r = synthesize_power_tree(parts, source)
            assert r["verification"]["ok"] is True, (
                parts, source, r["verification"]["mismatches"],
                r["verification"]["tolerance"])

    def test_oracle_is_not_vacuous_tolerance_side(self):
        base = synthesize_power_tree(_one_rail(3.3, 0.1),
                                     {"name": "+5V", "v_nom": 5.0},
                                     verify=False)
        d = copy.deepcopy(base)
        d["rails"][0]["members"][0]["v_max"] = 2.5  # rail now overdrives pin
        v = verify_power_design(d)
        assert v["ok"] is False
        assert v["tolerance"]["violation_count"] == 1
        assert v["tolerance"]["violations"][0]["net"] == "+3V3"

    def test_oracle_is_not_vacuous_structure_side(self):
        base = synthesize_power_tree(_one_rail(3.3, 0.1),
                                     {"name": "+5V", "v_nom": 5.0},
                                     verify=False)
        d = copy.deepcopy(base)
        d["regulators"][0]["output_rail"] = "+9V"
        d["regulators"][0]["output_v"] = 9.0
        v = verify_power_design(d)
        assert v["ok"] is False and v["mismatches"]

        d = copy.deepcopy(base)
        d["rails"][0]["name"] = "FOO_NET"  # extractor-illegible rail name
        v = verify_power_design(d)
        assert v["ok"] is False
        assert any("expected 'power'" in m for m in v["mismatches"])

    def test_regulator_lookalike_consumer_is_warned_and_survives(self):
        # An op-amp whose value matches power_tree's regulator name patterns
        # (LM358 hits LM\d{3,}) must not break the round trip.
        parts = [{"ref": "U1", "value": "LM358",
                  "supply_spec": opamp_supply_spec(
                      v_pos=5.0, i_quiescent_a=0.001)}]
        r = synthesize_power_tree(parts, {"name": "+12V", "v_nom": 12.0})
        assert any("LM358" in w for w in r["warnings"])
        assert r["verification"]["ok"] is True

    def test_determinism(self):
        a = synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V)
        b = synthesize_power_tree(_mixed_signal_parts(), _SOURCE_5V)
        assert a == b


# ---------------------------------------------------------------------------
# Mid-supply bias divider (session 3, SR-100): descriptor, not a regulator
# ---------------------------------------------------------------------------

def _bias_parts(v_bias, i_load, *, v_min=None, v_max=None) -> list[dict]:
    """One consumer needing a single ``role="bias"`` mid-supply rail."""
    rail = {"name": "VMID", "v_nom": v_bias, "role": "bias",
            "i_active_a": i_load}
    if v_min is not None:
        rail["v_min"] = v_min
    if v_max is not None:
        rail["v_max"] = v_max
    return [{"ref": "U1", "value": "OPAMP-GENERIC",
             "supply_spec": {"rails": [rail]}}]


class TestBiasDivider:
    def _bias_rail(self, r):
        (rail,) = [x for x in r["rails"] if "bias_network" in x]
        return rail

    def test_vcc_half_yields_equal_legs_reproducing_the_ratio(self):
        # Vcc/2 = 2.5 V off a regulated +5 V source: equal 20 kΩ legs.
        r = synthesize_power_tree(_bias_parts(2.5, 1e-7),
                                  {"name": "+5V", "v_nom": 5.0},
                                  verify=False)
        rail = self._bias_rail(r)
        assert rail["name"] == "+2V5"
        assert rail["topology"] == "bias_divider"
        bn = rail["bias_network"]
        assert bn["kind"] == "resistive_divider"
        assert bn["parent_rail"] == "+5V"
        assert bn["v_parent"] == pytest.approx(5.0)
        assert bn["v_target"] == pytest.approx(2.5)
        assert bn["ratio"] == pytest.approx(0.5)
        assert bn["r_top_ohms"] == pytest.approx(20000.0)
        assert bn["r_bottom_ohms"] == pytest.approx(20000.0)
        assert bn["r_top_ohms"] + bn["r_bottom_ohms"] == pytest.approx(
            BIAS_DIVIDER_TOTAL_OHMS)
        # the legs actually reproduce the mid-supply node voltage
        reproduced = (bn["r_bottom_ohms"]
                      / (bn["r_top_ohms"] + bn["r_bottom_ohms"])
                      * bn["v_parent"])
        assert reproduced == pytest.approx(bn["v_target"])
        # no regulator was emitted for a bias rail
        assert r["regulators"] == []

    def test_general_ratio_not_just_half(self):
        # 1.65 V off +5 V: ratio 0.33, unequal legs, still exact.
        r = synthesize_power_tree(_bias_parts(1.65, 1e-7),
                                  {"name": "+5V", "v_nom": 5.0},
                                  verify=False)
        bn = self._bias_rail(r)["bias_network"]
        assert bn["ratio"] == pytest.approx(0.33)
        assert bn["r_bottom_ohms"] == pytest.approx(0.33 * BIAS_DIVIDER_TOTAL_OHMS)
        assert bn["r_top_ohms"] == pytest.approx(0.67 * BIAS_DIVIDER_TOTAL_OHMS)
        reproduced = (bn["r_bottom_ohms"]
                      / (bn["r_top_ohms"] + bn["r_bottom_ohms"])
                      * bn["v_parent"])
        assert reproduced == pytest.approx(bn["v_target"])

    def test_decouple_cap_matches_rc_corner_formula(self):
        r = synthesize_power_tree(_bias_parts(2.5, 1e-7),
                                  {"name": "+5V", "v_nom": 5.0},
                                  verify=False)
        bn = self._bias_rail(r)["bias_network"]
        # R_th = R_top ‖ R_bottom = 10 kΩ; C = 1/(2π R_th f_c).
        assert bn["r_thevenin_ohms"] == pytest.approx(10000.0)
        assert bn["decouple_corner_hz"] == BIAS_DECOUPLE_CORNER_HZ
        expected_c = 1.0 / (2.0 * math.pi * bn["r_thevenin_ohms"]
                            * BIAS_DECOUPLE_CORNER_HZ)
        assert bn["c_decouple_f"] == pytest.approx(expected_c)

    def test_buffer_required_toggles_with_load_current(self):
        src = {"name": "+5V", "v_nom": 5.0}
        # I_div = 5 V / 40 kΩ = 125 µA; threshold = 1% = 1.25 µA.
        i_div = 5.0 / BIAS_DIVIDER_TOTAL_OHMS
        threshold = BIAS_LOAD_CURRENT_FRACTION * i_div
        assert threshold == pytest.approx(1.25e-6)

        light = synthesize_power_tree(_bias_parts(2.5, threshold / 2),
                                      src, verify=False)
        bn_light = self._bias_rail(light)["bias_network"]
        assert bn_light["buffer_required"] is False
        assert bn_light["buffer_threshold_a"] == pytest.approx(threshold)

        heavy = synthesize_power_tree(_bias_parts(2.5, threshold * 100),
                                      src, verify=False)
        bn_heavy = self._bias_rail(heavy)["bias_network"]
        assert bn_heavy["buffer_required"] is True

    def test_bias_rail_records_rationale(self):
        r = synthesize_power_tree(_bias_parts(2.5, 1e-7),
                                  {"name": "+5V", "v_nom": 5.0}, verify=False)
        bn = self._bias_rail(r)["bias_network"]
        text = " ".join(bn["rationale"])
        assert "divider" in text and "Vcc/2" in text

    def test_bias_above_parent_is_rejected(self):
        with pytest.raises(ValueError, match="step down"):
            synthesize_power_tree(_bias_parts(6.0, 1e-7),
                                  {"name": "+5V", "v_nom": 5.0}, verify=False)


# ---------------------------------------------------------------------------
# Input validation on the top-level entry point
# ---------------------------------------------------------------------------

class TestEntryValidation:
    def test_source_must_be_power_named(self):
        with pytest.raises(ValueError, match="not power-classified"):
            synthesize_power_tree(_one_rail(3.3, 0.1),
                                  {"name": "MISC", "v_nom": 5.0})

    def test_source_name_voltage_must_agree(self):
        with pytest.raises(ValueError, match="implies"):
            synthesize_power_tree(_one_rail(3.3, 0.1),
                                  {"name": "+5V", "v_nom": 9.0})

    def test_negative_source_rejected(self):
        with pytest.raises(ValueError, match="positive"):
            synthesize_power_tree(_one_rail(3.3, 0.1), {"v_nom": -12.0})

    def test_bad_knobs_rejected(self):
        with pytest.raises(ValueError):
            synthesize_power_tree(_one_rail(3.3, 0.1),
                                  {"v_nom": 5.0}, headroom=-0.1)
        with pytest.raises(ValueError):
            synthesize_power_tree(_one_rail(3.3, 0.1),
                                  {"v_nom": 5.0}, efficiency_floor=1.5)
        with pytest.raises(ValueError):
            synthesize_power_tree(_one_rail(3.3, 0.1),
                                  {"v_nom": 5.0}, package_ceiling="TO-9000")

    def test_package_ceiling_is_honoured(self):
        # 0.5525 W needs SOT-223; capping at SOT-89 forces the buck fallback.
        r = synthesize_power_tree(_one_rail(3.3, 0.25),
                                  {"name": "+5V", "v_nom": 5.0},
                                  package_ceiling="SOT-89")
        (reg,) = r["regulators"]
        assert reg["kind"] == "buck"
        assert any("package ceiling" in line for line in reg["rationale"])
        assert r["verification"]["ok"] is True

    def test_defaults_documented(self):
        r = synthesize_power_tree(_one_rail(3.3, 0.1),
                                  {"name": "+5V", "v_nom": 5.0}, verify=False)
        assert r["policy"]["headroom_fraction"] == DEFAULT_HEADROOM_FRACTION
        assert r["policy"]["efficiency_floor"] == DEFAULT_EFFICIENCY_FLOOR
        assert r["policy"]["packages"][0]["name"] == "SOT-23-5"
