"""Second-source / drop-in alternates (#461): offline classification on fixed records.

Every record here is hand-written; nothing touches a distributor. The original
is a 3.3 V SOT-23-5 LDO with the common VIN/GND/EN/NC/VOUT pinout.
"""
from __future__ import annotations

import copy

import pytest
from silkroute.parts.footprints.alternates import (
    classify,
    compare_footprint,
    find_alternates,
    pin_role,
)
from silkroute.parts.footprints.triage import triage_parts

LDO_PINS = [
    {"number": "1", "name": "VIN", "function": "power_in"},
    {"number": "2", "name": "GND", "function": "ground"},
    {"number": "3", "name": "EN", "function": "enable"},
    {"number": "4", "name": "NC", "function": "nc"},
    {"number": "5", "name": "VOUT", "function": "power_out"},
]


def _ldo(mpn, *, vout="3.3V", dropout="250mV @ 600mA", iout="600mA",
         vin_max="6V", iq="55µA", package="SOT-23-5", pins=None,
         source="digikey", stock=1000):
    rec = {
        "mpn": mpn,
        "manufacturer": "Acme",
        "source": source,
        "quantity_available": stock,
        "parameters": {
            "Voltage - Output (Min/Fixed)": vout,
            "Voltage Dropout (Max)": dropout,
            "Current - Output": iout,
            "Voltage - Input (Max)": vin_max,
            "Current - Quiescent (Iq)": iq,
            "Output Type": "Fixed",
            "Supplier Device Package": package,
        },
    }
    if pins is not None:
        rec["pins"] = pins
    return rec


ORIGINAL = {**_ldo("ORIG-33", pins=LDO_PINS, stock=0), "part_class": "ldo"}


def _by_mpn(result):
    return {r["mpn"]: r for r in result["alternates"]}


def test_drop_in_needs_footprint_pins_and_parameters():
    # Pin names spelled differently (IN/OUT/VSS) fold to the same roles; the
    # candidate is better on every rating and loss.
    pins = [{"number": "1", "name": "IN"}, {"number": "2", "name": "VSS"},
            {"number": "3", "name": "CE"}, {"number": "4", "name": "N.C."},
            {"number": "5", "name": "OUT"}]
    cand = _ldo("DROP-33", dropout="200mV @ 600mA", iout="700mA",
                iq="40µA", package="SOT-753", pins=pins)
    res = find_alternates(ORIGINAL, [cand])
    row = res["alternates"][0]
    assert res["ok"] and row["class"] == "drop_in", row
    assert row["possible"] == ["drop_in"]
    assert row["footprint"]["status"] == "same"
    assert row["pins"]["status"] == "match" and row["pins"]["differences"] == []
    assert row["parameters"]["status"] == "meets"
    assert {c["field"] for c in row["parameters"]["checks"]} == {
        "output_voltage", "dropout_voltage", "output_current",
        "input_voltage_max", "quiescent_current", "output_type"}
    assert res["counts"]["drop_in"] == 1


def test_same_package_with_a_swapped_pin_is_footprint_compatible():
    pins = copy.deepcopy(LDO_PINS)
    pins[0]["name"], pins[0]["function"] = "EN", "enable"
    pins[2]["name"], pins[2]["function"] = "VIN", "power_in"
    row = find_alternates(ORIGINAL, [_ldo("SWAP-33", pins=pins)])["alternates"][0]
    assert row["class"] == "footprint_compatible", row
    assert row["pins"]["status"] == "differs"
    assert [d["pin"] for d in row["pins"]["differences"]] == ["1", "3"]
    d1 = row["pins"]["differences"][0]
    assert d1["original"] == "VIN (power_in)" and d1["candidate"] == "EN (enable)"
    assert "1, 3" in row["reason"]


def test_a_used_pin_where_the_original_has_nc_is_a_difference():
    pins = copy.deepcopy(LDO_PINS)
    pins[3] = {"number": "4", "name": "BYP", "function": "analog_io"}
    row = find_alternates(ORIGINAL, [_ldo("BYP-33", pins=pins)])["alternates"][0]
    assert row["class"] == "footprint_compatible"
    assert row["pins"]["differences"] == [
        {"pin": "4", "original": "NC (nc)", "candidate": "BYP (analog_io)"}]


def test_no_pin_map_is_unknown_never_an_assumed_match():
    row = find_alternates(ORIGINAL, [_ldo("NOPINS-33")])["alternates"][0]
    assert row["class"] == "unknown"
    assert row["possible"] == ["drop_in", "footprint_compatible"]
    assert row["pins"] == {"status": "unknown",
                           "reason": "no pin map for the candidate"}
    assert row["provenance"]["pins"] == {"original": "extracted_pinout",
                                         "candidate": None}


def test_another_package_with_parameters_met_is_functional():
    row = find_alternates(ORIGINAL, [_ldo("SOT89-33", package="SOT-89")]
                          )["alternates"][0]
    assert row["class"] == "functional"
    assert row["footprint"]["status"] == "different"
    assert row["pins"]["status"] == "not_compared"


def test_a_failing_parameter_is_no_with_the_field_named():
    row = find_alternates(ORIGINAL, [_ldo("ORIG-18", vout="1.8V", pins=LDO_PINS)]
                          )["alternates"][0]
    assert row["class"] == "no"
    assert row["reason"] == "parameter fails: output_voltage"
    row = find_alternates(ORIGINAL, [_ldo("WEAK-33", iout="150mA",
                                          pins=LDO_PINS)])["alternates"][0]
    assert row["class"] == "no" and "output_current" in row["reason"]


def test_a_field_the_candidate_does_not_publish_is_unknown():
    cand = _ldo("NOIQ-33", pins=LDO_PINS)
    del cand["parameters"]["Current - Quiescent (Iq)"]
    row = find_alternates(ORIGINAL, [cand])["alternates"][0]
    assert row["parameters"]["status"] == "unknown"
    assert row["class"] == "unknown"
    assert row["possible"] == ["drop_in", "no"]
    iq = next(c for c in row["parameters"]["checks"]
              if c["field"] == "quiescent_current")
    assert iq["status"] == "unknown" and iq["actual"] is None


def test_key_parameters_limits_the_derived_comparison():
    cand = _ldo("HIIQ-33", iq="500µA", pins=LDO_PINS)
    assert find_alternates(ORIGINAL, [cand])["alternates"][0]["class"] == "no"
    row = find_alternates(ORIGINAL, [cand], key_parameters=[
        "output_voltage", "output_current"])["alternates"][0]
    assert row["class"] == "drop_in"


def test_a_requirement_replaces_the_derived_comparison():
    # 150 mA is under the original's 600 mA, but the board needs only 100 mA.
    cand = _ldo("SMALL-33", iout="150mA", pins=LDO_PINS)
    spec = {"part_class": "ldo", "constraints": [
        {"field": "output_voltage", "op": "==", "value": 3.3, "unit": "V"},
        {"field": "output_current", "op": ">=", "value": 100, "unit": "mA"}]}
    row = find_alternates(ORIGINAL, [cand], requirement=spec)["alternates"][0]
    assert row["parameters"]["basis"] == "requirement"
    assert row["class"] == "drop_in"


def test_provenance_names_distributor_and_pinout_sources():
    cand = {**_ldo("MOUSER-33", source="mouser", pins=LDO_PINS),
            "pins_source": "symbol"}
    row = find_alternates(ORIGINAL, [cand])["alternates"][0]
    prov = row["provenance"]
    assert prov["footprint"] == {"original": "distributor:digikey",
                                 "candidate": "distributor:mouser"}
    assert prov["pins"] == {"original": "extracted_pinout", "candidate": "symbol"}
    assert prov["parameters"] == {"original": "distributor:digikey",
                                  "candidate": "distributor:mouser"}


def test_kicad_footprint_ids_and_package_dims_decide_the_footprint():
    a = {"footprint": "Package_TO_SOT_SMD:SOT-23-5"}
    assert compare_footprint(a, dict(a))["status"] == "same"
    b = {"footprint": "Package_TO_SOT_SMD:TSOT-23-5"}
    assert compare_footprint(a, b)["status"] == "different"
    q3 = {"package": "16-WQFN (3x3)"}
    q4 = {"package": "16-WQFN (4x4)"}
    fp = compare_footprint(q3, q4)
    assert fp["status"] == "different" and fp["basis"] == "package_dims"
    assert compare_footprint(q3, {"package": "16-VQFN (3x3)"})["status"] == "same"
    assert compare_footprint(q3, {})["status"] == "unknown"


def test_the_original_itself_is_skipped_and_order_is_best_first():
    cands = [_ldo("ORIG-18", vout="1.8V"), _ldo("SOT89-33", package="SOT-89"),
             _ldo("ORIG33", pins=LDO_PINS),  # same MPN, other punctuation
             _ldo("A-33", pins=LDO_PINS, stock=0),
             _ldo("B-33", pins=LDO_PINS, stock=50)]
    res = find_alternates({**ORIGINAL, "mpn": "orig-33"}, cands)
    assert res["skipped_self"] == ["ORIG33"]
    assert [r["mpn"] for r in res["alternates"]] == [
        "B-33", "A-33", "SOT89-33", "ORIG-18"]
    assert res["counts"] == {"drop_in": 2, "footprint_compatible": 0,
                             "functional": 1, "unknown": 0, "no": 1}


def test_a_candidate_of_another_class_is_no():
    row = find_alternates(ORIGINAL, [{**_ldo("BUCK-33", pins=LDO_PINS),
                                      "part_class": "buck"}])["alternates"][0]
    assert row["class"] == "no" and row["reason"] == "part class differs"


def test_bad_inputs_are_structured_errors():
    assert not find_alternates("x", [])["ok"]
    assert "unknown part_class" in find_alternates(ORIGINAL, [],
                                                   part_class="flux")["error"]
    assert "invalid requirement" in find_alternates(
        ORIGINAL, [], requirement={"constraints": []})["error"]


@pytest.mark.parametrize(("name", "role"), [
    ("V_IN", "VIN"), ("IN", "VIN"), ("VSS", "GND"), ("SHDN#", "~SHDN"),
    ("~{SHDN}", "~SHDN"), ("/RESET", "~RESET"), ("nRESET", "~RESET"),
    ("IN+", "IN+"), ("IN-", "IN-"), ("ADJ", "FB"), ("", None), (None, None),
])
def test_pin_role_folding(name, role):
    assert pin_role(name) == role


def test_classify_truth_table():
    assert classify("same", "match", "meets", True) == ("drop_in", ["drop_in"])
    assert classify("same", "differs", "unknown", True)[1] == [
        "footprint_compatible", "no"]
    assert classify("unknown", "unknown", "meets", True) == (
        "unknown", ["drop_in", "footprint_compatible", "functional"])
    assert classify("same", "match", "fails", True) == ("no", ["no"])


def test_triage_parts_classifies_its_candidates_for_an_out_of_stock_part():
    """Done-when #2: triage_parts calls it, here on the same fixed records."""
    pins = copy.deepcopy(LDO_PINS)
    pins[0]["name"], pins[2]["name"] = "EN", "VIN"
    pins[0]["function"], pins[2]["function"] = "enable", "power_in"
    cands = [_ldo("GOOD-33", pins=LDO_PINS), _ldo("SWAP-33", pins=pins),
             _ldo("SOT89-33", package="SOT-89")]
    spec = {"part_class": "ldo", "constraints": [
        {"field": "output_voltage", "op": "==", "value": 3.3, "unit": "V"}],
        "availability": {"min_stock": 1}}
    res = triage_parts(spec, cands, alternates_for=ORIGINAL)
    assert res["ok"]
    alt = res["alternates"]
    assert alt["original"] == {"mpn": "ORIG-33", "part_class": "ldo", "stock": 0}
    assert {m: r["class"] for m, r in _by_mpn(alt).items()} == {
        "GOOD-33": "drop_in", "SWAP-33": "footprint_compatible",
        "SOT89-33": "functional"}
    assert "alternates" not in triage_parts(spec, cands)


def test_the_mcp_tool_is_registered_and_passes_through():
    from silkroute.server.tools import parts as tools

    res = tools.find_alternates(ORIGINAL, [_ldo("GOOD-33", pins=LDO_PINS)])
    assert res["alternates"][0]["class"] == "drop_in"
    spec = {"part_class": "ldo"}
    res = tools.triage_parts(spec, [_ldo("GOOD-33", pins=LDO_PINS)],
                             alternates_for=ORIGINAL)
    assert res["alternates"]["counts"]["drop_in"] == 1
