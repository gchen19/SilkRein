"""#577 / #578 / #579 — which constraint a field is ranked by, which fields have
a better direction or no marginal band, and what a build or currency may say."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkrein.parts.footprints.triage_checks import _interval_check, _numeric_check
from silkrein.parts.footprints.triage_directions import (
    HARD_LIMIT_FIELDS,
    better_direction,
)
from silkrein.parts.footprints.triage_model import Build, Constraint
from silkrein.parts.footprints.triage_ranking import _ranking_constraint
from silkrein.parts.footprints.triage_units import parse_quantity

from kicad_mcp.footprints.triage import PartRequirement, triage_parts

GBW, VOUT = "gain_bandwidth_hz", "output_voltage"
NO_DIRECTION = {
    # a nominal value: neither more nor less is better
    "output_voltage", "switching_frequency", "capacitance", "resistance", "frequency_hz",
    "supply_voltage_v", "core_size", "inductance", "hysteresis", "gate_threshold_voltage",
    "operating_temperature",
    # text and yes/no
    "amplifier_type", "antenna", "architecture", "connectivity", "core", "dielectric",
    "channel_type", "fet_integrated", "gnss", "host_interface", "input_type", "interface",
    "output_type", "package", "protocol", "rail_to_rail_input", "rail_to_rail_output",
    "reference_type", "shielding", "synchronous", "temp_coefficient",
    "wifi_standard"}


@pytest.mark.parametrize(("field", "cons", "want"), [
    # two of a kind: the tighter one, whatever the units
    (GBW, [(">=", 900, "kHz"), (">=", 5, "MHz")], (">=", 5)),
    (GBW, [("<=", 900, "kHz"), ("<=", 5, "MHz")], ("<=", 900)),
    # a target before a bound, and a point before a window
    (GBW, [(">=", 1, "MHz"), ("range", [2, 4], "MHz")], ("range", [2, 4])),
    (GBW, [("==", 3, "MHz"), ("range", [2, 4], "MHz")], ("==", 3)),
    (GBW, [("range", [1, 5], "MHz"), ("range", [2, 4], "MHz")], ("range", [1, 5])),
    ("dielectric", [("enum", ["X7R"], None), ("==", "X7R", None)], ("==", "X7R")),
    # neither side better: the window, or the floor when there is none to make
    (VOUT, [(">=", 3, "V"), ("<=", 3600, "mV")], ("range", [3, 3.6])),
    (VOUT, [(">=", 3, "V"), ("<=", 5, "mA")], (">=", 3)),
    (VOUT, [(">=", 3, "V"), ("<=", 5, "furlong")], (">=", 3)),
    (VOUT, [(">=", 3, "furlong"), ("<=", 5, "V")], (">=", 3)),
    # a bound in a unit nobody can read is no floor
    (GBW, [(">=", 9, "furlong"), (">=", 1, "MHz")], (">=", 1)),
])
def test_the_constraint_a_field_is_ranked_by(field, cons, want):
    for order in (cons, cons[::-1]):
        req = PartRequirement.from_dict({"part_class": "opamp", "constraints": [
            {"field": field, "op": op, "value": v, "unit": u} for op, v, u in order]})
        got = _ranking_constraint(req, field)
        assert (got.op, got.value) == (want[0], pytest.approx(want[1])
                                       if want[0] == "range" else want[1])


def test_only_nominal_and_text_fields_have_no_better_direction():
    fields = {s.field for m in CLASS_ATTRIBUTE_MAPS.values() for s in m["fields"]}
    assert {f for f in fields if better_direction(f) is None} == NO_DIRECTION


@pytest.mark.parametrize("field", sorted(HARD_LIMIT_FIELDS | {
    "supply_voltage_v", "input_voltage_min", "input_voltage_max", "voltage_rating"}))
def test_an_operating_limit_has_no_marginal_band(field):
    assert field in HARD_LIMIT_FIELDS
    con = PartRequirement.from_dict({"part_class": "ldo", "constraints": [
        {"field": field, "op": "==", "value": 36, "unit": "V"}]}).constraints[0]
    assert con.tolerance == 0.0


def test_a_35_v_part_fails_a_36_v_rail():
    spec = {"part_class": "buck", "constraints": [
        {"field": "input_voltage_max", "op": ">=", "value": 36, "unit": "V"}]}
    res = triage_parts(spec, [{"mpn": "P", "parameters": {"Voltage - Input (Max)": "35V"}}])
    assert res["counts"]["fails"] == 1


@pytest.mark.parametrize("listed", ["700 mV", "0.7 V"])
def test_a_listing_in_mv_meets_a_rail_in_volts(listed):
    # 700 mV parses as 0.7000000000000001 V, above a 0.7 V rail
    res = triage_parts({"part_class": "opamp", "constraints": [
        {"field": "supply_voltage_v", "op": "==", "value": 0.7, "unit": "V"}]},
        [{"mpn": "P", "parameters": {"Voltage - Supply Span (Min)": listed,
                                     "Voltage - Supply Span (Max)": "5.5 V"}}])
    assert res["counts"]["meets"] == 1


@pytest.mark.parametrize(("bad", "says"), [
    ({"build": 5}, "build must be"), ({"build": {"qty_per_board": 2}}, "build must be"),
    ({"build": {"boards": True}}, "> 0"), ({"build": {"boards": "5"}}, "> 0"),
    ({"build": {"boards": float("inf")}}, "> 0"), ({"build": {"boards": float("nan")}}, "> 0"),
    ({"build": {"boards": 5, "z": 1, "b": 2, "y": 3, "a": 4}}, "a, b, y, z"),
    ({"currency": "USD"}, "currency must be"),
    ({"currency": {"base": "USD", "rate": {"EUR": 1}}}, "unknown key(s) rate"),
])
def test_a_bad_build_or_currency_says_what_is_wrong(bad, says):
    res = triage_parts({"part_class": "buck", **bad}, [])
    assert res["ok"] is False and says in res["error"]


def test_a_build_and_a_currency_have_defaults_and_round_trip():
    assert (Build(10).need, Build(7, 3).need) == (10, 21)
    assert Build(100, 0.07).need == 7                # 7.000000000000001 is not 8
    spec = {"part_class": "buck", "build": {"boards": 10},
            "currency": {"base": "usd", "rates": None}}
    out = PartRequirement.from_dict(spec).to_dict()
    assert out["currency"] == {"base": "USD", "rates": {"USD": 1.0}}
    assert PartRequirement.from_dict(out).to_dict() == out


def test_an_unknown_priority_and_an_unused_weight():
    res = triage_parts({"part_class": "ldo", "priorities": ["bogus"]}, [])
    assert res["error"].startswith(
        "priorities name unknown fields: bogus (fields: package, stock, price,")
    assert "did_you_mean" not in res
    # a weight of 0 ranks on nothing, so it needs no direction
    assert triage_parts({"part_class": "ldo"}, [], ranking="weighted",
                        weights={VOUT: 0, "price": 1})["ok"]


# -- the edge of the marginal band ------------------------------------------------

LIMITS = (1, 3, 5, 7, 10, 15, 20, 36, 40, 50, 60, 70, 80, 100, 150, 200, 300, 330, 500,
          600, 700, 800, 1500, 3000, 3300, 5000)


@pytest.mark.parametrize("limit", LIMITS)
def test_a_value_exactly_ten_percent_off_is_marginal(limit):
    """0.33 against 0.3 failed and 0.22 against 0.2 did not: float rounding."""
    def verdict(op, value, actual):
        return _numeric_check(Constraint("f", op, value, "mV"), parse_quantity(actual))[0]

    over, under = f"{limit * 1.1:.6g}mV", f"{limit * 0.9:.6g}mV"
    assert verdict("<=", limit, over) == verdict(">=", limit, under) == "marginal"
    assert verdict("==", limit, over) == verdict("==", limit, under) == "marginal"
    assert verdict("range", [limit * 0.5, limit], over) == "marginal"
    assert verdict("<=", limit, f"{limit * 1.101:.6g}mV") == "fails"
    assert verdict(">=", limit, f"{limit * 0.899:.6g}mV") == "fails"

    def span(op, value, lo, hi):
        ends = tuple(parse_quantity(f"{x:.6g}mV") for x in (lo, hi))
        return _interval_check(Constraint("f", op, value, "mV"), ends)[0]

    # ==: 10 % of the target; range: 10 % of its larger end
    assert span("==", limit, limit * 1.1, limit * 2) == "marginal"
    assert span("==", limit, limit * 0.5, limit * 0.9) == "marginal"
    assert span("range", [limit * 0.5, limit], limit * 0.6, limit * 2) == "marginal"
    assert span("range", [limit * 0.5, limit], limit * 0.4, limit * 0.9) == "marginal"
    assert span("==", limit, limit * 1.101, limit * 2) == "fails"


# -- equally far from the target --------------------------------------------------

@pytest.mark.parametrize("ranking", ["lexicographic", "weighted", "pareto"])
@pytest.mark.parametrize(("target", "off"), [
    (3.3, 0.0001), (1.8, 0.001), (1.2, 0.00001), (5, 0.0001), (12, 0.01), (0.6, 0.001)])
def test_parts_equally_far_from_the_target_are_ranked_on_price(target, off, ranking):
    def part(mpn, volts, price):
        return {"mpn": mpn, "unit_price": price, "quantity_available": 1,
                "product_status": "Active", "parameters": {
                    "Output Type": "Fixed", "Voltage - Output (Min/Fixed)": f"{volts:.6g}V"}}
    for con in ({"op": "==", "value": target}, {"op": "range", "value": [target - 1, target + 1]}):
        spec = {"part_class": "buck", "priorities": ["output_voltage", "price"], "constraints": [
            {"field": "output_voltage", "unit": "V", **con}]}
        for sign in (1, -1):
            res = triage_parts(spec, [part("Z", target + sign * off, 0.1),
                                      part("A", target - sign * off, 5)], ranking=ranking)
            assert res["best"]["mpn"] == "Z", (con, sign, res["rationale"])
