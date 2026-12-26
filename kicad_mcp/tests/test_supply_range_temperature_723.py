"""#723 — a supply range is not marginal only because its table is headed TA = 25 °C, and one
that is really narrower at the project's temperature is still caught."""
from __future__ import annotations

import itertools

import pytest

from kicad_mcp.footprints.triage import triage_parts

HOT = {"min": -40, "max": 85, "unit": "C"}
UNKNOWN = "operating temperature range, over which a supply range holds, is not known"


def row(quantity, conditions, low, high, unit="V"):
    return {"quantity": quantity, "parameter": quantity, "unit": unit, "conditions": conditions,
            "page": 3, "min": low, "typ": None, "max": high}


def supply(conditions, low=2.7, high=5.5):
    return row("supply_voltage_v", conditions, low, high)


def operates(low, high):
    return row("operating_temperature", None, low, high, "C")


def judge(rows, *, ambient=HOT, listed=None, value=(3.0, 3.6)):
    """``(check, the field's source)`` for a supply of ``value``."""
    res = triage_parts(
        {"part_class": "opamp", "operating_point": {"ambient": ambient}, "constraints": [
            {"field": "supply_voltage_v", "op": "range", "value": list(value), "unit": "V"}]},
        [{"mpn": "AMP1", "parameters": {"Operating Temperature": listed} if listed else {}}],
        electrical_characteristics=[{
            "format": "kicad_mcp.electrical_characteristics/1", "mpn": "AMP1",
            "parameters": list(rows)}])
    assert not res["datasheet"]["problems"]
    entry = next(e for k in ("meets", "marginal", "fails") for e in res[k])
    return entry["evaluation"]["checks"][0], entry["field_sources"]["supply_voltage_v"]


@pytest.mark.parametrize(("rows", "listed"), [
    ([supply("TA = 25 C"), operates(-40, 125)], None),
    ([supply("TA = 25 C")], "-40°C ~ 85°C (TA)"),
    ([{**supply("at room temperature"), "measured_at": {
        "temperature": {"min": 25, "max": 25, "unit": "C"}}}], "-40°C ~ 125°C (TA)"),
])
def test_a_header_s_25_degrees_give_way_to_the_part_s_operating_range(rows, listed):
    chk, src = judge(rows, listed=listed)
    assert chk["status"] == "meets"
    assert chk["note"].count("taken to hold where the part operates at -40 °C to ") == 1
    assert src["operating_point"] == {"shown": True}
    assert "given at 25 °C" in src["basis"]


def test_without_an_operating_range_the_check_says_what_to_look_up():
    chk, src = judge([supply("TA = 25 C")])
    assert chk["status"] == "marginal"
    assert UNKNOWN in chk["note"] and "save it as operating_temperature" in chk["note"]
    assert src["operating_point"]["shown"] is False and UNKNOWN in src["operating_point"]["why"][0]


def test_an_operating_range_that_is_too_narrow_shows_nothing():
    chk, _ = judge([supply("TA = 25 C"), operates(0, 70)])
    assert chk["status"] == "marginal"
    assert "project is -40 °C to 85 °C, and the part operates at 0 °C to 70 °C" in chk["note"]


@pytest.mark.parametrize("conditions", ["TA = 0 to 70 C", "TA = 85 C", "TA = 25 C to 85 C"])
def test_a_row_s_own_temperatures_stand(conditions):
    chk, src = judge([supply(conditions), operates(-40, 125)])
    assert chk["status"] == "marginal" and "ambient: given at " in chk["note"]
    assert "basis" not in src and "operates" not in chk["note"]


def test_a_second_row_that_is_narrower_over_temperature_is_caught():
    rows = [supply("TA = 25 C", 2.7), supply("TA = -40 to 125 C", 3.3), operates(-40, 125)]
    for perm in itertools.permutations(rows):
        chk, _ = judge(perm)
        assert (chk["status"], chk["actual"]) == ("fails", "3.3 V ~ 5.5 V")
        assert judge(perm, value=(3.3, 3.6))[0]["status"] == "meets"


def test_a_second_row_for_a_part_of_the_range_keeps_the_doubt():
    rows = [supply("TA = 25 C", 2.7), supply("TA = 0 to 70 C", 2.9), operates(-40, 125)]
    for perm in itertools.permutations(rows):
        chk, _ = judge(perm)
        assert chk["status"] == "marginal" and "given at 0 °C to 70 °C" in chk["note"]


def test_a_range_that_does_not_cover_the_supply_fails_as_before():
    chk, _ = judge([supply("TA = 25 C", 4.5), operates(-40, 125)])
    assert chk["status"] == "fails"


def test_a_project_at_25_degrees_needs_no_operating_range():
    chk, src = judge([supply("TA = 25 C")], ambient={"value": 25, "unit": "C"})
    assert chk["status"] == "meets" and "basis" not in src


def test_no_other_quantity_is_held_to_the_operating_range():
    res = triage_parts(
        {"part_class": "opamp", "operating_point": {"ambient": HOT}, "constraints": [
            {"field": "input_offset_voltage", "op": "<=", "value": 1, "unit": "mV"}]},
        [{"mpn": "AMP1", "parameters": {"Operating Temperature": "-40°C ~ 125°C (TA)"}}],
        electrical_characteristics=[{
            "format": "kicad_mcp.electrical_characteristics/1", "mpn": "AMP1", "parameters": [
                row("input_offset_voltage", "TA = 25 C", None, 0.5, "mV")]}])
    assert res["marginal"][0]["evaluation"]["checks"][0]["note"].endswith(
        "ambient: given at 25 °C, project is -40 °C to 85 °C")
