"""#577 / #578 / #579 — which constraint a field is ranked by, which fields have
a better direction or no marginal band, and what a build or currency may say."""
from __future__ import annotations

import pytest
from silkroute.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkroute.parts.footprints.triage_directions import (
    HARD_LIMIT_FIELDS,
    better_direction,
)
from silkroute.parts.footprints.triage_model import Build
from silkroute.parts.footprints.triage_ranking import _ranking_constraint

from kicad_mcp.footprints.triage import PartRequirement, triage_parts

GBW, VOUT = "gain_bandwidth_hz", "output_voltage"
NO_DIRECTION = {
    # a nominal value: neither more nor less is better
    "output_voltage", "switching_frequency", "capacitance", "resistance", "frequency_hz",
    "supply_voltage_v", "core_size",
    # text and yes/no
    "amplifier_type", "antenna", "architecture", "connectivity", "core", "dielectric",
    "fet_integrated", "gnss", "host_interface", "input_type", "interface", "output_type",
    "package", "protocol", "rail_to_rail_output", "synchronous", "temp_coefficient",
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
    assert res["error"] == "priorities name unknown fields: bogus"
    # a weight of 0 ranks on nothing, so it needs no direction
    assert triage_parts({"part_class": "ldo"}, [], ranking="weighted",
                        weights={VOUT: 0, "price": 1})["ok"]
