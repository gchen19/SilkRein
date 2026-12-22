"""#590 — the test conditions of a datasheet row: the optional ``measured_at``
structure, and what is read (and what is deliberately not) from the free text of
tables that have none. The texts are the forms TI prints for TLV9062, OPA333,
LM358B, TPS7A20 and TPS62840."""
from __future__ import annotations

import math

import pytest
from silkroute.parts.extraction import electrical_characteristics as EC
from silkroute.parts.extraction import electrical_characteristics_extractor as X
from silkroute.parts.footprints import triage_conditions as TC

INF = math.inf


@pytest.mark.parametrize(("text", "spans"), [
    ("VS = 5V, G = +1", {"vs": (5, 5)}),
    ("VS = 1.8V to 5.5V", {"vs": (1.8, 5.5)}),
    ("VS = 1.8V - 5.5V, VCM = (V-)", {"vs": (1.8, 5.5)}),
    ("VS = 5 V - 36 V (±2.5 V - ±18 V), TA = 25°C", {"vs": (5, 36), "temperature": (25, 25)}),
    ("VS = ±15 V", {"vs": (30, 30)}), ("VS = ±2.25 V to ±18 V", {"vs": (4.5, 36)}),
    ("VS = 5V, TA = -40°C to +85°C(1)", {"vs": (5, 5), "temperature": (-40, 85)}),
    ("VDD = 5 V, RL = 10 kOhm, TA = 25 C", {"vs": (5, 5), "temperature": (25, 25)}),
    ("For VS (Total Supply Voltage) = (V+) - (V-) = 1.8V to 5.5V at TA = 25°C",
     {"vs": (1.8, 5.5), "temperature": (25, 25)}),
    ("TJ = -40 to 125 °C", {"temperature": (-40, 125)}),
    ("VEN = VIN = 6 V,\nIOUT = 0 mA\nTJ = -40℃ to +125℃",
     {"vin": (6, 6), "iout": (0, 0), "temperature": (-40, 125)}),
    ("IOUT = 1 mA to 300 mA, VOUT ≥ 1.85 V", {"iout": (.001, .3), "vout": (1.85, INF)}),
    ("IOUT = 300 mA, 1.5 V ≤ VOUT < 2.5 V", {"iout": (.3, .3), "vout": (1.5, 2.5)}),
    ("VOUT < 1.5 V", {"vout": (-INF, 1.5)}),
    ("VS = 5V, f = 0.1Hz to 10Hz", {"vs": (5, 5), "freq": (.1, 10)}),
    ("f = 0.1 to 10 Hz", {"freq": (.1, 10)}),
    ("VDD = 3.3 V ± 10%", {"vs": (2.97, 3.63)}),
])
def test_plain_conditions_are_read(text, spans):
    for dash in ("-", "\u2013", "\u2212"):                # as typed, and as TI prints it
        assert TC.read_conditions(text.replace("-", dash)).spans == spans


@pytest.mark.parametrize("text", [
    "VIN = VOUT(NOM) + 0.3 V or 1.6V, whichever is greater",
    "VIN = (VOUT(NOM) + 0.3 V) to 6.0 V",
    "(V-) - 0.1V < VCM < (V+) - 1.4V", "VCM = 0 V to VS", "VCM = VS / 2",
    "VOUT = 1.55V or VOUT = 1.8V device not switching",   # two values
    "VS = 5 V, 3.3 V", "VS = 5 V, VS = 1.8 V",
    "VS = 5", "VS = 5 mA", "VOUT = 5 V - 0.1 V", "VOUT = 95% x VOUT(NOM)",
    "BW = 10 Hz to 100 kHz", "I = 200mA", "over temperature", "see Figure 6", "",
])
def test_anything_else_stays_unread(text):
    for dash in ("-", "\u2013"):
        assert TC.read_conditions(text.replace("-", dash)).spans == {}


def test_an_unread_clause_is_kept_and_does_not_hide_the_others():
    got = TC.read_conditions("VS = 5.5V, (V-) - 0.1V < VCM < (V+) - 1.4V, TA = -40°C to 125°C")
    assert got.spans == {"vs": (5.5, 5.5), "temperature": (-40, 125)}
    assert got.unread == ("(V-) - 0.1V < VCM < (V+) - 1.4V",)


@pytest.mark.parametrize(("text", "volts", "spans"), [
    ("500mA", None, {"iout": (.5, .5)}), ("1 A", None, {"iout": (1, 1)}),
    ("10kHz", None, {"freq": (1e4, 1e4)}), ("25°C", None, {"temperature": (25, 25)}),
    ("10mA, 25°C", None, {"iout": (.01, .01), "temperature": (25, 25)}),
    ("5V", "vs", {"vs": (5, 5)}), ("5V", None, {}), ("Iout = 50mA", None, {"iout": (.05, .05)}),
    ("4.3A, 4.5V", "vgs", {"iout": (4.3, 4.3), "vgs": (4.5, 4.5)}),
    ("4.3A, -4.5V", "vgs", {"iout": (4.3, 4.3), "vgs": (4.5, 4.5)}),
    ("10mA, 20mA", None, {}), ("light load", None, {}), (None, None, {}),
])
def test_a_distributor_qualifier_is_told_apart_by_its_unit(text, volts, spans):
    assert TC.read_qualifier(text, volts).spans == spans


def test_the_structure_wins_and_the_text_fills_what_it_leaves_out():
    got = TC.read_conditions("VS = 5 V, TA = 25 °C",
                             {"vs": {"min": 1800, "max": 5500, "unit": "mV"},
                              "iout": {"min": None, "max": 300, "unit": "mA"}})
    assert got.spans == {"vs": (1.8, 5.5), "temperature": (25, 25), "iout": (0, .3)}


# -- the file -----------------------------------------------------------------

def _table(**row):
    return {"format": EC.EC_FORMAT, "mpn": "X1", "parameters": [
        {"quantity": "gain_bandwidth_hz", "parameter": "GBP", "typ": 10, "unit": "MHz",
         "conditions": "VS = 5V", **row}]}


def test_the_structure_is_optional_and_survives_a_round_trip(tmp_path):
    assert "measured_at" not in EC.table_from_dict(_table()).parameters[0]
    at = {"vs": {"min": 5, "max": 5, "unit": "V"},
          "temperature": {"min": -40, "max": 125, "unit": "°C"}}
    path = EC.save_ec(EC.table_from_dict(_table(measured_at=at)), tmp_path)
    [row] = EC.load_ec_json(path).parameters
    assert (row["measured_at"], row["conditions"]) == (at, "VS = 5V")


@pytest.mark.parametrize(("at", "needle"), [
    ("5 V", "must be an object"), ({"VS": {"min": 5, "unit": "V"}}, "'VS' is not one of vs, vin"),
    ({"vs": 5}, "must be"), ({"vs": {"min": 5, "max": 5}}, "unit None"),
    ({"vs": {"min": 5, "unit": "mA"}}, "does not convert to V"),
    ({"vs": {"unit": "V"}}, "needs a number"), ({"vs": {"min": "5", "unit": "V"}}, "a number"),
    ({"iout": {"min": 3, "max": 1, "unit": "A"}}, "above max"),
    ({"vs": {"min": 5, "typ": 5, "unit": "V"}}, "unknown key(s) typ"),
])
def test_a_structure_that_cannot_be_used_is_named(at, needle):
    [problem] = EC.validate_table(_table(measured_at=at))
    assert "(GBP).measured_at: " in problem and needle in problem


def test_the_model_is_asked_for_the_structure_and_a_bad_one_costs_only_itself():
    for key in TC.CONDITION_UNITS:
        assert f"{key} (" in X.SYSTEM_PROMPT and f"``{key}``" in EC.__doc__

    def cond(name, low, high, unit):
        return X.ECCondition(name=name, min=low, max=high, unit=unit)

    row = X.ECRow(quantity="gain_bandwidth_hz", parameter="GBP", typ=10, unit="MHz",
                  conditions="VS = 5V, G = +1", measured_at=[
                      cond("vs", 5, 5, "V"), cond("gain", 1, 1, ""), cond("iout", 1, 1, "V"),
                      cond("freq", 1, 1, "kHz"), cond("freq", 2, 2, "kHz")])
    table, dropped = X.table_from_extraction(
        {"extraction": X.ECExtraction(part_number="X1", rows=[row])}, mpn="X1")
    assert table.parameters[0]["measured_at"] == {"vs": {"min": 5, "max": 5, "unit": "V"}}
    assert table.parameters[0]["conditions"] == "VS = 5V, G = +1"
    assert len(dropped) == 3 and all("condition left out" in d for d in dropped)
    assert all(d in table.notes for d in dropped)


@pytest.mark.parametrize("text", [
    "VCC = +15 V, VEE = -15 V", "VDD = 5 V, VSS = -5 V", "VCC = 15 V, -VCC = -15 V",
    "VCC = 15 V, VEE <= -5 V", "VS = 15 V, V- = -15 V"])
def test_a_positive_rail_beside_a_negative_one_is_not_the_supply(text):
    for dash in ("-", "\u2013", "\u2212"):
        got = TC.read_conditions((text + ", VCM = 0 V, TA = 25°C").replace("-", dash))
        assert got.spans == {"temperature": (25, 25)} and got.unsure >= {"vs"}


@pytest.mark.parametrize("text", [
    "VCC = 5 V, VEE = 0 V", "VCC = 5 V, VEE = GND", "VCC = 5 V, VSS = -0 V",
    "VCC = 5 V, V- = GND", "VCC = 5 V, VCM = (V-) - 0.1 V"])
def test_a_low_rail_at_ground_leaves_the_supply(text):
    assert TC.read_conditions(text).spans["vs"] == (5, 5)


@pytest.mark.parametrize("text", ["IOUT = 0 A", "IOUT = -0 A", "IOUT = 0 mA to 0 mA",
                                  "IOUT = -5 mA to 0 mA"])
def test_no_load_is_not_minus_zero(text):
    low, high = TC.read_conditions(text).spans["iout"]
    assert "-" not in TC.span_text((low, high), "A") and math.copysign(1, low) == 1
