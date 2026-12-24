"""What triage passed over in silence (#675, #677, #678): a common mode the inputs do not
take, a caption it did not read, a drift row, a missing operating point and an unknown price.

The rows are TI's, for the OPA376, OPA320 and TLV9061; a changed one says so."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.triage import triage_parts
from silkrein.parts.footprints.triage_conditions import read_conditions

VOS = "input_offset_voltage"


def span(low, high, unit):
    return {"min": low, "max": high, "unit": unit}


def row(quantity, unit, cond=None, name=None, at=None, **bounds):
    return {"quantity": quantity, "parameter": name or quantity, "unit": unit, "page": 6,
            "conditions": cond, **({"measured_at": at} if at else {}), **bounds}


OPA376 = [row(VOS, "µV", "VS = 2.2 V to 5.5 V, TA = 25°C, VCM = VS / 2",
              at={"vs": span(2.2, 5.5, "V"), "temperature": span(25, 25, "C")}, typ=5, max=25),
          row("input_headroom_low", "V", max=-0.1), row("input_headroom_high", "V", max=1.3)]
OPA320 = [row(VOS, "µV", "VS = 1.8 V to 5.5 V, TA = 25°C", typ=40, max=150),
          row(None, "µV/°C", "VS = 5.5 V, TA = -40°C to 125°C",
              "Input offset voltage vs temperature", typ=1.5, max=5)]
TLV9061 = [row(VOS, "mV", "VS = 5V, TA = 25°C, VCM = VS / 2", typ=0.3)]


def triage(parts, limit=200, point=None, prices=None, **more):
    tables = [{"format": "kicad_mcp.electrical_characteristics/1", "mpn": m, "reviewed": True,
               "parameters": rows} for m, rows in parts.items()]
    listings = [{"mpn": m, "quantity_available": 100, "product_status": "Active",
                 "unit_price": (prices or {}).get(m)} for m in parts]
    res = triage_parts({"part_class": "opamp", **({"operating_point": point} if point else {}),
                        "constraints": [{"field": VOS, "op": "<=", "value": limit, "unit": "uV"}],
                        **more}, listings, electrical_characteristics=tables)
    assert res["ok"], res
    return res


def check(res, mpn):
    [e] = [e for s in ("meets", "marginal", "fails") for e in res[s]
           if e["candidate"]["mpn"] == mpn]
    return e["evaluation"]["checks"][0]


def at(low, high, supply=(3.0, 3.6)):
    return {"supply": span(*supply, "V"), "input_common_mode": span(low, high, "V")}


# --- #675: the common mode --------------------------------------------------

def test_an_offset_at_half_the_supply_is_not_one_for_an_input_at_ground():
    c = check(triage({"OPA376": OPA376}, point=at(0, 0.05)), "OPA376")
    assert c["status"] == "marginal"
    assert "given at half the supply, here 1.5 V to 1.8 V, project is 0 V to 0.05 V" in c["note"]


def test_half_the_supply_follows_the_projects_supply():
    point = {**at(1.6, 1.7), "supply": span(3.0, 3.6, "V")}
    assert check(triage({"OPA376": OPA376}, point=point), "OPA376")["status"] == "meets"
    # within the 1.1 V to 2.75 V that the row's whole supply range would span
    c = check(triage({"OPA376": OPA376}, point=at(2.5, 2.6)), "OPA376")
    assert c["status"] == "marginal"


def test_without_a_supply_the_half_is_of_the_rows_own():
    point = {"input_common_mode": span(2.5, 2.5, "V")}
    assert check(triage({"TLV9061": TLV9061}, 400, point), "TLV9061")["status"] == "meets"
    c = check(triage({"OPA376": OPA376}, point=point), "OPA376")
    assert c["status"] == "marginal" and "a supply that is not stated" in c["note"]


def test_an_offset_that_says_nothing_of_its_common_mode_is_not_shown():
    c = check(triage({"OPA320": OPA320}, point=at(0, 0.05)), "OPA320")
    assert c["status"] == "marginal" and "common mode: not stated" in c["note"]


@pytest.mark.parametrize(("text", "half"), [
    ("VS = 5 V, VCM = VS / 2", True), ("VCM = VOUT = VS/2", True), ("VCM = (V+) / 2", True),
    ("VIC = VCC/2", True), ("VCM = mid-supply", True),
    ("VDD = 5 V, VCM = VDD / 2, RL = 10 kΩ", True),
    ("VCM = VS / 2 - 0.5 V", False), ("VS = ±2.5 V, VCM = VS / 2", False),
    ("VCM = VS / 2, VCM = 0 V", False), ("VCM = VOUT", False), ("VCM = VS / 20", False),
    ("VOUT = VS / 2", False), ("VCC = 5 V, VEE = -5 V, VCM = VCC / 2", False),
])
def test_what_is_read_as_half_the_supply(text, half):
    assert read_conditions(text).mid_supply is half


def test_a_common_mode_given_as_a_number_goes_before_the_text():
    got = read_conditions("VCM = VS / 2", {"vcm": span(1, 1, "V")})
    assert not got.mid_supply and got.spans["vcm"] == (1, 1)


def test_inputs_that_do_not_reach_the_common_mode_are_named():
    """The low end is changed: 1 V above V-."""
    rows = [OPA376[0], row("input_headroom_low", "V", max=1.0), OPA376[2]]
    [low] = triage({"X": rows}, point=at(0, 0.05))["warnings"][-1:]
    assert low.startswith("X does not cover the operating point: its inputs start 1 V above")
    seen = triage({"OPA376": OPA376}, point=at(0, 2.0))["warnings"]
    assert any("its inputs go up to 1.7 V at the lowest supply" in w for w in seen)
    assert not any("cover the operating point" in w for w in triage(
        {"OPA376": OPA376}, point=at(0, 1.7)).get("warnings", []))


def test_a_table_without_an_input_range_is_named_and_a_bare_listing_is_not():
    seen = triage({"OPA320": OPA320}, point=at(0, 0.05))["warnings"]
    assert any("not known for OPA320 (low and high end)" in w for w in seen)
    alone = triage_parts({"part_class": "opamp", "operating_point": at(0, 0.05), "constraints": [
        {"field": VOS, "op": "<=", "value": 200, "unit": "uV"}]}, [{"mpn": "Y"}])
    assert not any("take the common mode" in w for w in alone.get("warnings", []))


# --- #677: a word after the value -------------------------------------------

@pytest.mark.parametrize("caption", [
    "TPS563201 VOUT = 3.3 V Efficiency, L = 2.2 µH", "VOUT = 3.3 V Load Regulation",
    "VOUT = 3.3 V efficiency vs Load Current", "VOUT = 3.3 V Output Voltage Ripple",
])
def test_what_the_figure_shows_does_not_hide_its_voltage(caption):
    assert read_conditions(caption).spans == {"vout": (3.3, 3.3)}


@pytest.mark.parametrize("caption", [
    "VOUT = 3.3 V or 5 V Efficiency", "VOUT = 3.3 V Efficiency, 5 V", "VOUT = 3.3 V nominal",
    "VOUT = 3.3 V Efficiency, VOUT = 5 V", "VOUT = 3.3 V to VIN Efficiency",
    "VIN - VOUT = 3 V Efficiency",
])
def test_a_caption_that_may_mean_another_voltage_stays_unread(caption):
    assert "vout" not in read_conditions(caption).spans


# --- #678: drift, no operating point, an unknown price ----------------------

HOT = {"supply": span(3.0, 3.6, "V"), "ambient": span(-40, 85, "C")}


def test_the_drift_row_says_what_the_temperature_adds():
    c = check(triage({"OPA320": OPA320}, 500, HOT), "OPA320")
    assert c["status"] == "marginal"
    assert "drift of 5 µV/°C (max) adds up to 325 µV over 65 °C: 475 µV with the offset" in c["note"]
    assert c["note"].endswith("before any error from the common mode or the supply")


@pytest.mark.parametrize("rows", [
    [OPA320[0]],
    [OPA320[0], row(None, "pA/°C", name="Input bias current drift", max=5)],
    [OPA320[0], row(None, "µV/°C", name="Output voltage drift", max=5)],
    [row(VOS, "µV", "VS = 1.8 V to 5.5 V, TA = -40°C to 85°C", max=475), OPA320[1]],
])
def test_no_drift_is_added_where_none_belongs(rows):
    assert "adds up" not in check(triage({"A": rows}, 500, HOT), "A")["note"]


def test_a_typical_drift_is_called_that():
    rows = [OPA320[0], {**OPA320[1], "max": None}]
    assert "1.5 µV/°C (typ) adds up to 97.5 µV" in check(
        triage({"A": rows}, 500, HOT), "A")["note"]


def test_the_drift_row_of_the_projects_range_is_the_one_used():
    """The OPA376 has two: 1 µV/°C to 85 °C and 2 µV/°C to 125 °C."""
    drift = [row(None, "µV/°C", f"TA = -40°C to {top}°C", "Input offset voltage drift", max=most)
             for top, most in ((85, 1), (125, 2))]
    for rows in (drift, drift[::-1]):
        assert "drift of 1 µV/°C (max)" in check(
            triage({"A": [OPA376[0], *rows]}, 500, HOT), "A")["note"]
    assert "drift of 2 µV/°C (max)" in check(
        triage({"A": [OPA376[0], *drift]}, 500, {**HOT, "ambient": span(-40, 105, "C")}),
        "A")["note"]


def test_what_a_half_filled_operating_point_leaves_out_is_named():
    supply = {"supply": span(3.0, 3.6, "V")}
    seen = triage({"OPA376": OPA376}, point=supply)["warnings"]
    [w] = [w for w in seen if w.startswith("operating_point.ambient is not stated")]
    assert w.endswith("not held to it: input_offset_voltage at 25 °C (OPA376)")
    assert any(w.startswith("operating_point.input_common_mode") and "half the supply" in w
               for w in seen)
    whole = {**supply, "ambient": span(25, 25, "C"), "input_common_mode": span(1.65, 1.65, "V")}
    assert not any("is not stated" in w for w in triage(
        {"OPA376": OPA376}, point=whole).get("warnings", []))
    # over the whole range: nothing that an ambient would change
    wide = [row(VOS, "µV", "VS = 1.8 V to 5.5 V, TA = -40°C to 125°C", max=25)]
    assert not any("ambient" in w for w in triage({"A": wide}, point=supply).get("warnings", []))


def test_no_operating_point_is_said_with_the_passes_that_are_typical():
    res = triage({"TLV9061": TLV9061, "OPA376": OPA376}, 400)
    [w] = [w for w in res["warnings"] if w.startswith("no operating_point")]
    assert "input_offset_voltage was judged" in w
    assert "only a typical figure passes for TLV9061 (input_offset_voltage)" in w
    assert "OPA376" not in w
    res = triage({"TLV9061": TLV9061}, 400, {"supply": span(5, 5, "V")})
    assert not any(w.startswith("no operating_point") for w in res.get("warnings", []))


def test_a_class_without_such_conditions_needs_no_operating_point():
    res = triage_parts({"part_class": "resistor", "constraints": [
        {"field": "resistance", "op": "==", "value": 10, "unit": "kohm"}]},
        [{"mpn": "R", "parameters": {"Resistance": "10 kOhms"}}])
    assert not any("operating_point" in w for w in res.get("warnings", []))


def test_a_price_nobody_knows_is_named_in_the_reason():
    parts = {"OPA376": OPA376, "OPA320": OPA320}
    ask = {"priorities": ["price", VOS]}
    assert "; price could not decide: unknown for both" in triage(parts, **ask)["rationale"]
    known = triage(parts, prices={"OPA376": 1.0, "OPA320": 2.0}, **ask)
    assert "could not decide" not in known["rationale"]
    # not asked for, so not missed
    assert "could not decide" not in triage(parts, priorities=[VOS])["rationale"]
