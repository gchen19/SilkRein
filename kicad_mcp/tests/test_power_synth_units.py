"""Direct unit tests for the helpers the SR-1667 ``power_synthesis.py`` split isolates.

Measured before writing these: 20 of the module's 33 definitions were never
named by any test. They are the decision points — which voltage a merged rail
targets, what it is called, which package takes the heat, how a stage's current
chains upstream, what order rails come up in — reached only through
``synthesize_power_tree`` on a whole supply spec, where a wrong tiebreak shows
up as "the design changed", not as a failure that names the rule.

Every case asserts something checkable by hand: arithmetic, a documented
tiebreak, or a contract with the extractor. Helpers are imported from the
``power_synth_*`` module that OWNS them, which is also what makes a diff to
that module select this file in ``ci_affected``.
"""
from __future__ import annotations

import pytest

from kicad_mcp.analysis.annotate import classify_net, infer_rail_voltage
from kicad_mcp.authoring import power_synthesis
from kicad_mcp.authoring.power_synth_bias import _fmt_farads, _fmt_ohms
from kicad_mcp.authoring.power_synth_policy import (
    LDO_GROUND_CURRENT_A,
    PACKAGE_THERMAL_TABLE,
    SWITCHER_EFFICIENCY,
    T_AMBIENT_C,
    T_JUNCTION_MAX_C,
    THERMAL_DERATING,
    junction_c,
    package_usable_w,
)
from kicad_mcp.authoring.power_synth_rails import (
    _budget_rail,
    _need_family,
    _pick_target,
    _rail_name,
)
from kicad_mcp.authoring.power_synth_sequencing import _chain_stages, _topo_steps
from kicad_mcp.authoring.power_synth_spec import RailNeed, _format_rail_voltage, _parse_source
from kicad_mcp.authoring.power_synth_stages import (
    _pick_package,
    _pre_window,
    _rail_name_intermediate,
    _stage,
)

# --- power_synth_spec: voltage tokens and the source model --------------------------

@pytest.mark.parametrize("volts,token", [
    (3.3, "3V3"), (5.0, "5V"), (2.5, "2V5"), (3.25, "3V25"), (12.0, "12V"),
    (1.8, "1V8"), (0.9, "0V9"), (-5.0, "5V"), (-3.3, "3V3"),      # magnitude only
])
def test_format_rail_voltage(volts, token):
    assert _format_rail_voltage(volts) == token


@pytest.mark.parametrize("volts", [0.9, 1.2, 1.8, 2.5, 3.3, 5.0, 12.0])
def test_rail_voltage_token_round_trips_through_the_extractor(volts):
    """The whole point of the token: ``analysis.annotate`` must read it back."""
    assert infer_rail_voltage(f"+{_format_rail_voltage(volts)}") == pytest.approx(volts)


def test_parse_source_defaults_a_5_percent_window_and_a_legible_name():
    src = _parse_source({"v_nom": 5})
    assert src == {"name": "+5V", "v_nom": 5.0, "v_min": pytest.approx(4.75),
                   "v_max": pytest.approx(5.25), "regulated": False, "i_max_a": None}


def test_parse_source_keeps_explicit_fields():
    src = _parse_source({"name": "VBUS", "v_nom": 5, "v_min": 4.4, "v_max": 5.5,
                         "regulated": 1, "i_max_a": "0.5"})
    assert (src["name"], src["v_min"], src["v_max"]) == ("VBUS", 4.4, 5.5)
    assert src["regulated"] is True and src["i_max_a"] == 0.5


@pytest.mark.parametrize("source,fragment", [
    ("+5V", "must be a dict"),
    ({}, "needs 'v_nom'"),
    ({"v_nom": -5}, "must be positive"),
    ({"v_nom": 0}, "must be positive"),
    ({"v_nom": 5, "v_min": 5.2}, "v_min <= v_nom <= v_max"),
    ({"v_nom": 5, "v_max": 4.9}, "v_min <= v_nom <= v_max"),
    ({"v_nom": 5, "name": "SDA"}, "not power-classified"),
    ({"v_nom": 5, "name": "+3V3"}, "implies 3.3 V but v_nom is 5.0 V"),
])
def test_parse_source_refusals(source, fragment):
    with pytest.raises(ValueError, match=fragment.replace("(", r"\(")):
        _parse_source(source)


# --- power_synth_rails: family, target, name, budget --------------------------------------

def _need(**kw) -> RailNeed:
    base = {"part": "U1", "name": "VDD", "v_nom": 3.3, "v_min": 3.0, "v_max": 3.6,
            "i_quiescent_a": 0.0, "i_active_a": 0.01}
    fields = set(RailNeed.__dataclass_fields__)
    return RailNeed(**{k: v for k, v in {**base, **kw}.items() if k in fields})


def test_need_family_reference_wins_over_analog_clean():
    assert _need_family(_need(role="digital", analog_clean=False)) == "digital"
    assert _need_family(_need(role="analog", analog_clean=True)) == "analog"
    assert _need_family(_need(role="reference", analog_clean=False)) == "reference"
    assert _need_family(_need(role="reference", analog_clean=True)) == "reference"


def test_pick_target_prefers_the_most_common_nominal_in_the_window():
    assert _pick_target(3.0, 3.6, [3.3, 3.3, 3.0]) == 3.3
    assert _pick_target(3.0, 3.6, [3.0, 3.0, 3.3]) == 3.0


def test_pick_target_breaks_a_count_tie_toward_the_window_midpoint():
    assert _pick_target(3.0, 3.6, [3.0, 3.3]) == 3.3           # mid = 3.3
    assert _pick_target(3.0, 3.6, [3.5, 3.2]) == 3.2           # |3.2-3.3| < |3.5-3.3|


def test_pick_target_ignores_nominals_outside_the_window():
    assert _pick_target(3.0, 3.6, [5.0, 5.0, 5.0, 3.3]) == 3.3


def test_pick_target_falls_back_to_a_10mv_grid_value_nearest_the_midpoint():
    got = _pick_target(3.11, 3.19, [5.0])
    assert got == 3.15 and round(got, 2) == got


def test_pick_target_refuses_a_window_with_no_representable_voltage():
    with pytest.raises(ValueError, match="narrower than 10 mV"):
        _pick_target(3.301, 3.304, [])


def test_rail_name_encodes_voltage_and_family_and_stays_extractor_legible():
    used: set[str] = set()
    names = [_rail_name(3.3, "digital", used), _rail_name(3.3, "analog", used),
             _rail_name(2.5, "reference", used)]
    assert names == ["+3V3", "+3V3_A", "+2V5_REF"]
    assert used == set(names)
    for n, v in zip(names, (3.3, 3.3, 2.5), strict=True):
        assert classify_net(n) == "power" and infer_rail_voltage(n) == pytest.approx(v)


def test_rail_name_uniquifies_with_letters_from_b():
    used = {"+5V"}
    assert _rail_name(5.0, "digital", used) == "+5V_B"
    assert _rail_name(5.0, "digital", used) == "+5V_C"


def test_negative_rails_are_named_vee_not_by_voltage():
    used: set[str] = set()
    assert _rail_name(-5.0, "digital", used) == "VEE"
    assert _rail_name(-5.0, "analog", used) == "VEE_A"
    assert _rail_name(-12.0, "digital", used) == "VEE_B"


def test_budget_rail_sums_members_and_applies_headroom_to_current_and_power():
    rail = {"v_target": -5.0, "members": [
        {"i_quiescent_a": 0.001, "i_active_a": 0.020},
        {"i_quiescent_a": 0.002, "i_active_a": 0.030}]}
    b = _budget_rail(rail, 0.25)
    assert (b["i_quiescent_a"], b["i_active_a"], b["i_load_a"]) == (0.003, 0.05, 0.053)
    assert b["i_budget_a"] == pytest.approx(0.053 * 1.25)
    # |V|: a negative rail still dissipates
    assert b["p_load_w"] == pytest.approx(5.0 * 0.053)
    assert b["p_budget_w"] == pytest.approx(5.0 * 0.053 * 1.25)
    assert b["headroom_fraction"] == 0.25


# --- power_synth_policy / power_synth_stages: heat, packages, stage chaining --------------------

def test_package_usable_w_is_derated_delta_t_over_theta_ja():
    assert package_usable_w(100.0) == pytest.approx(
        THERMAL_DERATING * (T_JUNCTION_MAX_C - T_AMBIENT_C) / 100.0)
    # The comments in the table are the design intent; hold the code to them.
    expect = {"SOT-23-5": 0.24, "SOT-89": 0.50, "SOT-223": 0.85, "TO-252": 1.05, "TO-263": 1.75}
    for name, theta in PACKAGE_THERMAL_TABLE:
        assert package_usable_w(theta) == pytest.approx(expect[name], abs=0.006), name


def test_junction_reads_the_limit_at_the_usable_loss():
    for _, theta in PACKAGE_THERMAL_TABLE:
        for ambient in (25.0, 50.0, 85.0):
            assert junction_c(package_usable_w(theta, ambient), theta, ambient) == \
                pytest.approx(T_JUNCTION_MAX_C)


def test_package_table_runs_smallest_to_largest():
    limits = [package_usable_w(theta) for _, theta in PACKAGE_THERMAL_TABLE]
    assert limits == sorted(limits) and len(set(limits)) == len(limits)


def test_pick_package_takes_the_smallest_that_fits_and_records_the_rejections():
    pkg, notes = _pick_package(0.60, None)
    assert pkg == "SOT-223"
    assert [n.split()[0] for n in notes] == ["SOT-23-5", "SOT-89", "dissipation"]
    assert "0.600 W" in notes[-1] and "SOT-223" in notes[-1]


def test_pick_package_boundary_is_inclusive():
    limit = package_usable_w(PACKAGE_THERMAL_TABLE[0][1])
    assert _pick_package(limit, None)[0] == "SOT-23-5"
    assert _pick_package(limit * 1.001, None)[0] == "SOT-89"


def test_pick_package_stops_at_the_ceiling_and_says_so():
    pkg, notes = _pick_package(0.60, "SOT-89")
    assert pkg is None and notes[-1] == "package ceiling SOT-89 reached"
    # A ceiling at or above the fitting package does not interfere.
    assert _pick_package(0.60, "SOT-223")[0] == "SOT-223"
    assert _pick_package(0.10, "SOT-23-5")[0] == "SOT-23-5"


def test_pick_package_returns_none_when_nothing_is_big_enough():
    pkg, notes = _pick_package(5.0, None)
    assert pkg is None and len(notes) == len(PACKAGE_THERMAL_TABLE)
    assert all("rejected" in n for n in notes)


def _mk_stage(kind, vin, vout, i_out):
    return _stage(kind, value="X", input_rail="IN", input_v=vin,
                  input_window=[vin * 1.05, vin * 0.95], output_rail="OUT", output_v=vout,
                  output_window=[vout, vout], i_out=i_out, rationale=[])


def test_linear_stage_passes_current_through_and_burns_the_headroom():
    s = _mk_stage("ldo", 5.0, 3.3, 0.100)
    assert s["i_in_a"] == pytest.approx(0.100 + LDO_GROUND_CURRENT_A)
    assert s["dissipation_w"] == pytest.approx((5.0 - 3.3) * 0.100)
    assert s["efficiency"] == pytest.approx(3.3 / 5.0, abs=1e-4)
    assert s["input_window"] == [4.75, 5.25]                 # normalized low → high
    # worst case: the loss at the top of the window, the current unchanged
    assert s["dissipation_max_w"] == pytest.approx((5.25 - 3.3) * 0.100)
    assert s["i_in_max_a"] == s["i_in_a"]


def test_negative_linear_stage_uses_magnitudes():
    s = _mk_stage("negative_ldo", -12.0, -5.0, 0.050)
    assert s["dissipation_w"] == pytest.approx(7.0 * 0.050)
    assert s["dissipation_max_w"] == pytest.approx((12.6 - 5.0) * 0.050)
    assert s["i_in_a"] == pytest.approx(0.050 + LDO_GROUND_CURRENT_A)


@pytest.mark.parametrize("kind", sorted(SWITCHER_EFFICIENCY))
def test_switching_stage_conserves_power_at_its_table_efficiency(kind):
    s = _mk_stage(kind, 12.0, 5.0, 1.0)
    eff = SWITCHER_EFFICIENCY[kind]
    p_out = 5.0 * 1.0
    assert s["efficiency"] == eff
    assert s["i_in_a"] == pytest.approx(p_out / eff / 12.0, abs=1e-6)
    assert s["dissipation_w"] == pytest.approx(p_out / eff - p_out, abs=1e-6)
    # worst case: the current at the bottom of the window
    assert s["i_in_max_a"] == pytest.approx(p_out / eff / 11.4, abs=1e-6)
    # energy balance: what goes in is what comes out plus the heat
    assert 12.0 * s["i_in_a"] == pytest.approx(p_out + s["dissipation_w"], abs=1e-4)


def test_pre_window_is_5_percent_either_side_and_ordered_for_negative_rails():
    assert _pre_window(6.0) == pytest.approx([5.7, 6.3])
    lo, hi = _pre_window(-6.0)
    assert lo < hi and [lo, hi] == pytest.approx([-6.3, -5.7])


def test_intermediate_rail_names():
    used: set[str] = set()
    assert _rail_name_intermediate(6.0, used) == "+6V_PRE"
    assert _rail_name_intermediate(6.0, used) == "+6V_PRE_B"
    assert _rail_name_intermediate(-6.0, used) == "VEE_PRE"
    assert infer_rail_voltage("+6V_PRE") == pytest.approx(6.0)
    assert all(classify_net(n) == "power" for n in used)


# --- power_synth_sequencing: ordering ------------------------------------------------------

def test_topo_steps_layers_by_longest_prerequisite_chain():
    steps, cyc = _topo_steps(["A", "B", "C", "D"], [("A", "B"), ("A", "C"), ("B", "D"), ("C", "D")])
    assert steps == [["A"], ["B", "C"], ["D"]] and cyc == []


def test_topo_steps_places_a_node_after_its_LAST_prerequisite():
    # D needs A (step 0) and C (step 2): it must wait for C.
    steps, _ = _topo_steps(["A", "B", "C", "D"], [("A", "B"), ("B", "C"), ("A", "D"), ("C", "D")])
    assert steps == [["A"], ["B"], ["C"], ["D"]]


def test_topo_steps_is_independent_of_input_order_and_sorts_within_a_step():
    a = _topo_steps(["Z", "M", "A"], [])
    b = _topo_steps(["A", "Z", "M"], [])
    assert a == b == ([["A", "M", "Z"]], [])


def test_topo_steps_sorts_every_layer_not_just_the_first():
    """Later layers are built from a ``set``; unsorted, their order would follow
    PYTHONHASHSEED (the SR-1676 class of bug) and the emitted sequence with it.
    Twelve siblings: an unsorted set passes this by luck 1 time in 12!."""
    kids = [f"RAIL_{c}" for c in "QWERTYUIOPAS"]
    steps, cyc = _topo_steps(["ROOT", *kids], [("ROOT", k) for k in kids])
    assert steps == [["ROOT"], sorted(kids)] and cyc == []


def test_topo_steps_counts_a_duplicate_edge_once():
    steps, cyc = _topo_steps(["A", "B"], [("A", "B"), ("A", "B")])
    assert steps == [["A"], ["B"]] and cyc == []     # a double-counted indegree would strand B


def test_topo_steps_reports_the_cycle_and_not_its_acyclic_tail():
    nodes = ["A", "B", "C", "T", "FREE"]
    steps, cyc = _topo_steps(nodes, [("A", "B"), ("B", "C"), ("C", "A"), ("C", "T")])
    assert cyc == ["A", "B", "C"]                    # T is downstream of the cycle, not in it
    assert steps == [["FREE"]]                       # only what is actually orderable


def test_chain_stages_filters_by_rail_and_keeps_stage_order():
    design = {"regulators": [
        {"for_rail": "+3V3_A", "kind": "buck"}, {"for_rail": "+5V", "kind": "ldo"},
        {"for_rail": "+3V3_A", "kind": "ldo"}]}
    assert [r["kind"] for r in _chain_stages(design, "+3V3_A")] == ["buck", "ldo"]
    assert _chain_stages(design, "+1V8") == []


# --- power_synth_bias: BOM value strings -----------------------------------------------------

@pytest.mark.parametrize("ohms,text", [
    (50e3, "50k"), (220.0, "220"), (1.2e6, "1.2M"), (4700.0, "4.7k"), (1000.0, "1k"),
    (999.0, "999"), (1e6, "1M"), (0.5, "0.5"), (10e3, "10k"),
])
def test_fmt_ohms(ohms, text):
    assert _fmt_ohms(ohms) == text


@pytest.mark.parametrize("farads,text", [
    (100e-9, "100nF"), (3.2e-6, "3.2uF"), (1e-6, "1uF"), (2.2e-12, "2.2pF"),
    (4.7e-3, "4.7mF"), (1.0, "1F"), (10e-9, "10nF"),
])
def test_fmt_farads(farads, text):
    assert _fmt_farads(farads) == text


def test_fmt_values_keep_four_significant_figures_and_no_trailing_zeros():
    assert _fmt_ohms(12345.0) == "12.35k"
    assert _fmt_ohms(10000.4) == "10k"
    assert _fmt_farads(1.5000e-7) == "150nF"


# --- the façade contract -------------------------------------------------------------------

def test_facade_reexports_the_same_objects_and_keeps_its_public_api():
    assert power_synthesis._pick_package is _pick_package
    assert power_synthesis._topo_steps is _topo_steps
    assert power_synthesis.RailNeed is RailNeed
    assert power_synthesis.PACKAGE_THERMAL_TABLE is PACKAGE_THERMAL_TABLE
    missing = [n for n in power_synthesis.__all__ if not hasattr(power_synthesis, n)]
    assert missing == []
