"""find_alternates compares pin FUNCTION, not each vendor's spelling (#492).

OPA188 (TI) and MCP6V51 (Microchip) are both SOT-23-5 op-amps with the same
pinout; TI writes ``V-`` / ``IN+`` / ``IN-`` where Microchip writes ``VSS`` /
``VIN+`` / ``VIN-``. Records are hand-written; nothing touches a distributor.
"""
from __future__ import annotations

import pytest
from silkroute.parts.footprints.alternates import compare_pins, find_alternates
from silkroute.parts.footprints.pin_functions import (
    PIN_FUNCTION_SYNONYMS,
    pin_function,
)


def _opamp(mpn, pins, manufacturer="Acme"):
    return {
        "mpn": mpn, "manufacturer": manufacturer, "source": "digikey",
        "quantity_available": 500, "package": "SOT-23-5", "pins": pins,
        "parameters": {"Gain Bandwidth Product": "2 MHz"},
    }


OPA188 = _opamp("OPA188AIDBVR", {"1": "OUT", "2": "V-", "3": "IN+",
                                 "4": "IN-", "5": "V+"}, "TI")
MCP6V51 = _opamp("MCP6V51T-E/OT", {"1": "VOUT", "2": "VSS", "3": "VIN+",
                                   "4": "VIN-", "5": "VDD"}, "Microchip")
LMV321 = _opamp("LMV321IDBVR", {"1": "IN+", "2": "V-", "3": "IN-",
                                "4": "OUT", "5": "V+"}, "TI")


def _row(candidate, original=OPA188):
    res = find_alternates(original, [candidate], part_class="opamp",
                          key_parameters=["gain_bandwidth_hz"])
    assert res["ok"], res
    return res["alternates"][0]


def test_another_vendors_names_for_the_same_pins_are_a_drop_in():
    row = _row(MCP6V51)
    assert row["class"] == "drop_in", row
    assert row["pins"]["status"] == "match"
    assert row["pins"]["differences"] == []
    assert row["pins"]["names_differ"] == [
        {"pin": "2", "original": "V-", "candidate": "VSS",
         "function": "supply_negative_or_ground"},
        {"pin": "3", "original": "IN+", "candidate": "VIN+",
         "function": "input_noninverting"},
        {"pin": "4", "original": "IN-", "candidate": "VIN-",
         "function": "input_inverting"},
    ]


def test_a_real_function_swap_is_still_a_difference():
    # LMV321's SOT-23-5 has IN+ on pin 1 where OPA188 has OUT.
    row = _row(LMV321)
    assert row["class"] == "footprint_compatible", row
    assert [d["pin"] for d in row["pins"]["differences"]] == ["1", "3", "4"]
    assert row["pins"]["names_differ"] == []


def test_an_input_swap_spelled_by_another_vendor_is_a_difference():
    swapped = _opamp("SWAP", {"1": "VOUT", "2": "VSS", "3": "VIN-",
                              "4": "VIN+", "5": "VDD"})
    pins = _row(swapped)["pins"]
    assert pins["status"] == "differs"
    assert [d["pin"] for d in pins["differences"]] == ["3", "4"]


def test_a_name_the_table_does_not_know_is_unknown_never_a_match():
    odd = _opamp("ODD", {"1": "VOUT", "2": "VSS", "3": "NONINV",
                         "4": "VIN-", "5": "VDD"})
    row = _row(odd)
    assert row["class"] == "unknown", row
    assert row["possible"] == ["drop_in", "footprint_compatible"]
    assert row["pins"]["status"] == "unknown"
    assert row["pins"]["unknown"] == [
        {"pin": "3", "original": "IN+", "candidate": "NONINV"}]
    assert "3" in row["pins"]["reason"]


def test_an_unknown_name_spelled_identically_still_matches():
    a = {"pins": {"1": "SDA", "2": "SCL"}}
    assert compare_pins(a, {"pins": {"1": "SDA", "2": "SCL"}})["status"] == "match"
    assert compare_pins(a, {"pins": {"1": "SDA", "2": "SCK"}})["status"] == "unknown"


def test_a_published_function_that_differs_beats_matching_names():
    a = {"pins": [{"number": "1", "name": "VSS", "function": "ground"}]}
    b = {"pins": [{"number": "1", "name": "V-", "function": "power_in"}]}
    assert compare_pins(a, b)["status"] == "differs"


def test_a_pin_with_no_name_needs_both_functions():
    a = {"pins": [{"number": "1", "function": "enable"}]}
    assert compare_pins(a, {"pins": {"1": "EN"}})["status"] == "unknown"
    b = {"pins": [{"number": "1", "function": "enable"}]}
    assert compare_pins(a, b)["status"] == "match"


@pytest.mark.parametrize(("folded", "role"), [
    ("V-", "supply_negative_or_ground"), ("GND", "supply_negative_or_ground"),
    ("VIN+", "input_noninverting"), ("+IN", "input_noninverting"),
    ("VIN-", "input_inverting"), ("VOUT", "output"), ("~SHDN", "enable"),
    ("NONINV", None), (None, None),
])
def test_pin_function_table(folded, role):
    assert pin_function(folded) == role


def test_the_table_names_each_spelling_once():
    names = [n for ns in PIN_FUNCTION_SYNONYMS.values() for n in ns]
    assert len(names) == len(set(names))
