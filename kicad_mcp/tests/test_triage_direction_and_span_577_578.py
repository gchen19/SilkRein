"""#577 — an unconstrained priority ranks in the field's better direction.
#578 — an operating span takes only ``==`` / ``range``, with no marginal band.

Before #577 every unconstrained number was lower-is-better, so asking for
bandwidth ranked the slowest op-amp first. Before #578 ``supply_voltage_v >=
1.8`` passed a 10..36 V part.
"""
from __future__ import annotations

import pytest
from silkroute.parts.extraction.electrical_characteristics import QUANTITIES
from silkroute.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkroute.parts.footprints.triage_directions import (
    AT_LEAST,
    AT_MOST,
    NEEDS_CONSTRAINT,
    SPAN_FIELDS,
    better_direction,
)

from kicad_mcp.footprints.supply import find_parts_all
from kicad_mcp.footprints.triage import (
    Constraint,
    Quantity,
    _check_constraint,
    triage_parts,
)

MODES = ("lexicographic", "weighted", "pareto")


def _part(mpn, **params):
    return {"mpn": mpn, "quantity_available": 1000, "product_status": "Active",
            "unit_price": 1.0, "currency": "USD", "parameters": params}


def _mpns(rows):
    return [r["candidate"]["mpn"] for r in rows]


# -- #577 -----------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(("field", "key", "good", "bad"), [
    ("gain_bandwidth_hz", "Gain Bandwidth Product", "20MHz", "1MHz"),
    ("slew_rate_v_per_us", "Slew Rate", "10V/µs", "0.5V/µs"),
    ("quiescent_current", "Current - Supply", "10µA", "1mA"),
])
def test_unconstrained_priority_ranks_the_better_part_first(mode, field, key, good, bad):
    # the worse part has the earlier MPN, so MPN order cannot pass this
    cands = [_part("A-WORSE", **{key: bad}), _part("Z-BETTER", **{key: good})]
    res = triage_parts({"part_class": "opamp", "priorities": [field]}, cands, ranking=mode)
    assert _mpns(res["ranked"]) == ["Z-BETTER", "A-WORSE"]
    assert res["best"]["mpn"] == "Z-BETTER"


@pytest.mark.parametrize(("field", "direction", "basis"), [
    ("gain_bandwidth_hz", "higher", "value (no requirement)"),
    ("quiescent_current", "lower", "-value (no requirement)")])
def test_scored_modes_state_the_direction_they_used(field, direction, basis):
    res = triage_parts({"part_class": "opamp", "priorities": [field]},
                       [_part("A")], ranking="weighted")
    axis = res["ranking"]["attributes"][0]
    assert (axis["direction"], axis["basis"]) == (direction, basis)


@pytest.mark.parametrize(("spec", "kwargs"), [
    ({"part_class": "ldo", "priorities": ["output_voltage"]}, {}),
    ({"part_class": "mlcc", "priorities": ["dielectric"]}, {}),
    ({"part_class": "ldo"}, {"ranking": "weighted", "weights": {"output_voltage": 1}}),
])
def test_a_directionless_field_needs_a_constraint(spec, kwargs):
    res = triage_parts(spec, [], **kwargs)
    assert res["ok"] is False
    assert "Add a constraint" in res["error"]


def test_a_constraint_gives_a_directionless_field_its_target():
    spec = {"part_class": "ldo", "priorities": ["output_voltage"], "constraints": [
        {"field": "output_voltage", "op": "range", "value": [3.0, 3.6], "unit": "V"}]}
    key = "Voltage - Output (Min/Fixed)"
    res = triage_parts(spec, [_part("A", **{key: "3V"}), _part("B", **{key: "3.3V"})])
    assert _mpns(res["ranked"]) == ["B", "A"]


def test_a_pareto_front_of_one_part_is_the_best():
    cands = [_part("A", **{"Current - Supply": "1mA"}), _part("B", **{"Current - Supply": "10µA"})]
    res = triage_parts({"part_class": "opamp", "priorities": ["quiescent_current"]},
                       cands, ranking="pareto")
    assert res["ranking"]["pareto_front"] == ["B"] and res["best"]["mpn"] == "B"


def _reg(mpn, price, current, stock=1000):
    return {**_part(mpn, **({"Current - Output": current} if current else {})),
            "unit_price": price, "quantity_available": stock}


@pytest.mark.parametrize("rivals", [
    [_reg("NEAR1", 0.5, "0.95 A", 500)],                                # shares the front
    [_reg("NEAR1", 1.0, "0.95 A", 2000), _reg("NEAR2", 0.5, "0.94 A")],   # is the front
    [_reg("NODATA1", 1.0, None, 2000), _reg("NODATA2", 0.5, None)],
])
def test_a_marginal_part_does_not_contest_the_one_that_meets(rivals):
    spec = {"part_class": "buck", "priorities": ["price"], "constraints": [
        {"field": "output_current", "op": ">=", "value": 1, "unit": "A"}]}
    res = triage_parts(spec, [_reg("GOOD", 2.0, "2 A"), *rivals], ranking="pareto")
    assert res["counts"]["meets"] == 1
    assert res["best"]["mpn"] == "GOOD" and res["rationale"].startswith("GOOD: meets")


def test_parts_that_meet_and_share_the_front_have_no_single_best():
    spec = {"part_class": "buck", "priorities": ["price", "output_current"], "constraints": [
        {"field": "output_current", "op": ">=", "value": 1, "unit": "A"}]}
    res = triage_parts(spec, [_reg("A", 1.0, "2 A"), _reg("B", 2.0, "3 A"),
                              _reg("NEAR", 0.1, "0.95 A")], ranking="pareto")
    assert res["best"] is None
    assert "none of A, B beats another" in res["rationale"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(("field", "key", "bounds", "unit", "best", "other"), [
    ("gain_bandwidth_hz", "Gain Bandwidth Product", (1, 50), "MHz", "20MHz", "2MHz"),
    ("quiescent_current", "Current - Supply", (0.001, 5), "mA", "10µA", "1mA"),
])
def test_a_floor_and_a_ceiling_rank_the_same_in_either_order(
        mode, field, key, bounds, unit, best, other):
    cons = [{"field": field, "op": op, "value": v, "unit": unit}
            for op, v in zip((">=", "<="), bounds, strict=True)]
    cands = [_part("A-OTHER", **{key: other}), _part("Z-BEST", **{key: best})]
    for order in (cons, cons[::-1]):
        res = triage_parts({"part_class": "opamp", "priorities": [field],
                            "constraints": order}, cands, ranking=mode)
        assert res["counts"]["meets"] == 2
        assert res["best"]["mpn"] == "Z-BEST"


@pytest.mark.parametrize("mode", MODES)
def test_a_directionless_field_ranks_by_the_window_its_two_bounds_make(mode):
    cons = [{"field": "output_voltage", "op": ">=", "value": 3000, "unit": "mV"},
            {"field": "output_voltage", "op": "<=", "value": 3.6, "unit": "V"}]
    key = "Voltage - Output (Min/Fixed)"
    cands = [_part("A", **{key: "3V"}), _part("B", **{key: "3.3V"}), _part("C", **{key: "3.6V"})]
    for order in (cons, cons[::-1]):
        res = triage_parts({"part_class": "ldo", "priorities": ["output_voltage"],
                            "constraints": order}, cands, ranking=mode)
        assert res["best"]["mpn"] == "B"


def test_the_refusal_suggests_an_op_that_can_match_the_field():
    err = triage_parts({"part_class": "ldo", "priorities": ["output_voltage"]}, [])["error"]
    assert "'==' or 'range' for a number" in err and "'enum' for text" in err


def test_direction_table_is_consistent():
    assert not AT_LEAST & AT_MOST
    assert not SPAN_FIELDS & (AT_LEAST | AT_MOST)
    # every one-number datasheet quantity has a direction or is a nominal value
    assert {q for q, (_, kind, _) in QUANTITIES.items()
            if kind == "value" and better_direction(q) is None} <= NEEDS_CONSTRAINT


# -- #578 -----------------------------------------------------------------------

def _amp(mpn, lo, hi):
    return _part(mpn, **{"Voltage - Supply Span (Min)": lo, "Voltage - Supply Span (Max)": hi})


def _supply(op, value, **kw):
    return {"part_class": "opamp", "constraints": [
        {"field": "supply_voltage_v", "op": op, "value": value, "unit": "V", **kw}]}


AMPS = [_amp("HV", "10 V", "36 V"), _amp("LV", "1.7 V", "5.5 V"), _amp("NEAR", "1.95 V", "5.5 V")]


@pytest.mark.parametrize("op", [">=", "<="])
def test_a_one_sided_op_on_a_span_is_refused_and_names_the_fix(op):
    res = triage_parts(_supply(op, 1.8), AMPS)
    assert res["ok"] is False
    assert "'=='" in res["error"] and "'range'" in res["error"]


def test_the_cross_vendor_search_filter_refuses_it_too():
    flt = _supply(">=", 1.8)["constraints"]
    try:
        res = find_parts_all("opamp", filters=flt, part_class="opamp", sources=[])
    except ValueError as exc:
        assert "operating span" in str(exc)
    else:
        assert res["ok"] is False and "operating span" in res["error"]


@pytest.mark.parametrize(("op", "value"), [("==", 1.8), ("range", [1.71, 1.89])])
def test_only_a_part_that_runs_on_the_rail_survives(op, value):
    res = triage_parts(_supply(op, value), AMPS)
    assert _mpns(res["meets"]) == ["LV"]
    assert _mpns(res["fails"]) == ["HV", "NEAR"]      # 1.95 V is not 1.8 V


def test_an_explicit_tolerance_is_still_honoured_and_round_trips():
    con = Constraint.from_dict(_supply("==", 1.8, tolerance=0.1)["constraints"][0])
    assert con.tolerance == 0.1 and con.to_dict()["tolerance"] == 0.1
    assert _mpns(triage_parts(_supply("==", 1.8, tolerance=0.1), AMPS)["marginal"]) == ["NEAR"]
    default = Constraint("supply_voltage_v", "==", 1.8, "V")
    assert default.tolerance == 0.0 and "tolerance" not in default.to_dict()
    assert Constraint("quiescent_current", "<=", 1, "mA").tolerance == 0.10


def test_span_fields_are_exactly_the_interval_valued_ones():
    parsers = {"span_pair", "quantity_range", "temperature_range"}
    from_classes = {s.field for m in CLASS_ATTRIBUTE_MAPS.values()
                    for s in m["fields"] if s.parser in parsers}
    from_tables = {q for q, (_, kind, _) in QUANTITIES.items() if kind == "interval"}
    assert from_classes | from_tables == SPAN_FIELDS


# -- float rounding -------------------------------------------------------------

@pytest.mark.parametrize("con", [
    {"op": "==", "value": 3300}, {"op": "range", "value": [1000, 3300]},
])
def test_a_rail_in_mv_meets_a_span_that_ends_on_it(con):
    # 3300 mV is 3.3000000000000003 V, and a hard limit has no marginal band
    spec = {"part_class": "opamp", "constraints": [
        {"field": "supply_voltage_v", "unit": "mV", **con}]}
    assert _mpns(triage_parts(spec, [_amp("X", "1 V", "3.3 V")])["meets"]) == ["X"]
    assert _mpns(triage_parts(spec, [_amp("X", "1 V", "3.299 V")])["fails"]) == ["X"]


@pytest.mark.parametrize(("op", "value"), [(">=", 3300), ("range", [3300, 9000])])
def test_a_rating_equal_to_a_limit_in_mv_meets_it(op, value):
    con = Constraint("input_voltage_max", op, value, "mV")
    assert _check_constraint(con, {"input_voltage_max": Quantity(3.3, "V")}).status == "meets"
    assert _check_constraint(con, {"input_voltage_max": Quantity(3.29, "V")}).status == "fails"
    cap = Constraint("input_voltage_min", "<=", 3.3, "V")
    at = Quantity(3300 * 1e-3, "V")
    assert at.value > 3.3 and _check_constraint(cap, {"input_voltage_min": at}).status == "meets"


@pytest.mark.parametrize(("op", "value", "unit", "actual"), [
    ("==", 1, "nF", Quantity(100e-12, "F")),
    ("<=", 1, "nA", Quantity(1.2e-9, "A")),
    ("range", [1, 2], "nF", Quantity(100e-12, "F")),
])
def test_the_rounding_slack_is_relative_so_small_values_still_differ(op, value, unit, actual):
    con = Constraint("x", op, value, unit)
    assert _check_constraint(con, {"x": actual}).status == "fails"
