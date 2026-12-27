"""#591: every quantity a design needs can be constrained and ranked, for more classes.

``PARAMS`` holds the distributor texts of each class's new fields and ``ROWS`` the
datasheet rows, each for a part that meets the constraint and for one that fails it.
The texts are written by hand in DigiKey's style: no live payload was available."""
from __future__ import annotations

import copy

import pytest
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.footprints.alternates import find_alternates
from silkrein.parts.footprints.supply import find_parts_all
from silkrein.parts.footprints.triage import package_size, triage_parts
from silkrein.parts.footprints.triage_attributes import extract_fields
from silkrein.parts.footprints.triage_classes import CLASS_ATTRIBUTE_MAPS
from silkrein.parts.footprints.triage_directions import (
    AT_LEAST,
    AT_MOST,
    NEEDS_CONSTRAINT,
    SPAN_FIELDS,
    better_direction,
    magnitude,
)
from silkrein.parts.footprints.triage_model import _UNIT_IN_NAME, Constraint
from silkrein.parts.footprints.triage_units import parse_range
from silkrein.parts.footprints.triage_vocabulary import class_vocabulary

ALWAYS = {"package"}        # a special priority with tests of its own
_TEMP = ("-40°C ~ 125°C (TJ)", "0°C ~ 70°C (TA)")
_PER = "Current - Supply"

_SWITCHER = {
    "input_voltage_min": ("Voltage - Input (Min)", "2.7V", "4.5V"),
    "input_voltage_max": ("Voltage - Input (Max)", "36V", "5.5V"),
    "output_voltage": ("Voltage - Output (Min/Fixed)", "3.3V", "5V"),
    "output_voltage_max": ("Voltage - Output (Max)", "12V", "3V"),
    "output_current": ("Current - Output", "3A", "500mA"),
    "switch_current_limit": ("Current - Output", "4A (Switch)", "1A (Switch)"),
    "switching_frequency": ("Frequency - Switching", "2MHz", "500kHz"),
    "fet_integrated": ("FET - Integrated", "Yes", "No"),
    "synchronous": ("Synchronous Rectifier", "Yes", "No"),
    "quiescent_current": ("Current - Quiescent (Iq)", "5µA", "900µA"),
    "operating_temperature": ("Operating Temperature", *_TEMP),
}
#: class -> field -> (parameter, a text that meets ``WANT``, one that fails it)
PARAMS = {
    "buck": _SWITCHER, "boost": _SWITCHER, "buck_boost": _SWITCHER,
    "opamp": {
        "rail_to_rail_input": ("Rail-to-Rail Input", "Yes", "No"),
        "quiescent_current": (_PER, "5µA", "900µA"),
        "quiescent_current_per_channel": (_PER, "5µA (x2 Channels)", "900µA (x2 Channels)"),
        "operating_temperature": ("Operating Temperature", *_TEMP),
    },
    "power_module": {
        "input_voltage_min": ("Voltage - Input (Min)", "2.7V", "4.5V"),
        "input_voltage_max": ("Voltage - Input (Max)", "36V", "5.5V"),
        "output_voltage": ("Voltage - Output 1", "3.3V", "5V"),
        "output_current": ("Current - Output (Max)", "3A", "500mA"),
        "efficiency_pct": ("Efficiency", "95%", "70%"),
        "switching_frequency": ("Frequency - Switching", "2MHz", "500kHz"),
        "isolation_voltage": ("Voltage - Isolation", "3 kV", "1 kV"),
        "quiescent_current": ("Current - Quiescent (Iq)", "5µA", "900µA"),
        "height": ("Size / Dimension", "9.0mm x 7.0mm x 2.0mm", "9.0mm x 7.0mm x 4.3mm"),
        "operating_temperature": ("Operating Temperature", *_TEMP),
    },
    "inductor": {
        "inductance": ("Inductance", "2.2 µH", "10 µH"),
        "tolerance": ("Tolerance", "±10%", "±30%"),
        "saturation_current": ("Current - Saturation (Isat)", "6A", "1A"),
        "rms_current": ("Current Rating (Amps)", "5A", "1A"),
        "dc_resistance": ("DC Resistance (DCR)", "20mOhm Max", "90mOhm Max"),
        "self_resonant_frequency": ("Frequency - Self Resonant", "50MHz", "5MHz"),
        "shielding": ("Shielding", "Shielded", "Unshielded"),
        "height": ("Height - Seated (Max)", '0.079" (2.00mm)', '0.169" (4.30mm)'),
        "operating_temperature": ("Operating Temperature", *_TEMP),
    },
    "comparator": {
        "propagation_delay": ("Propagation Delay (Max)", "50ns", "1.3µs"),
        "supply_voltage_v": ("Voltage - Supply, Single/Dual (±)",
                             "2V ~ 36V, ±1V ~ 18V", "2.7V ~ 5V"),
        "quiescent_current": ("Current - Quiescent (Max)", "5µA", "900µA"),
        "quiescent_current_per_channel": (
            "Current - Quiescent (Max)", "5µA (x2 Channels)", "900µA (x2 Channels)"),
        "number_of_channels": ("Number of Elements", "2", "1"),
        "input_offset_voltage": ("Voltage - Input Offset (Max)", "1mV @ 5V", "9mV @ 5V"),
        "input_bias_current": ("Current - Input Bias (Max)", "1nA @ 5V", "250nA @ 5V"),
        "hysteresis": ("Hysteresis", "5mV", "50mV"),
        "output_type": ("Output Type", "Open Collector", "Push-Pull"),
        "rail_to_rail_input": ("Rail-to-Rail Input", "Yes", "No"),
        "operating_temperature": ("Operating Temperature", *_TEMP),
    },
    "voltage_reference": {
        "output_voltage": ("Voltage - Output (Min/Fixed)", "3.3V", "5V"),
        "output_voltage_accuracy": ("Tolerance", "±0.1%", "±2%"),
        "temperature_drift": ("Temperature Coefficient", "10ppm/°C", "100ppm/°C"),
        "low_frequency_noise": ("Noise - 0.1Hz to 10Hz", "5µVp-p", "90µVp-p"),
        "reference_type": ("Reference Type", "Series", "Shunt"),
        "input_voltage_min": ("Voltage - Input", "2.7V ~ 36V", "4.5V ~ 36V"),
        "input_voltage_max": ("Voltage - Input", "2.7V ~ 36V", "2.7V ~ 5.5V"),
        "output_current": ("Current - Output", "3A", "500mA"),
        "quiescent_current": ("Current - Supply", "5µA", "900µA"),
        "operating_temperature": ("Operating Temperature", *_TEMP),
    },
    "load_switch": {
        "input_voltage_min": ("Voltage - Load", "2.7V ~ 36V", "4.5V ~ 36V"),
        "input_voltage_max": ("Voltage - Load", "2.7V ~ 36V", "2.7V ~ 5.5V"),
        "output_current": ("Current - Output (Max)", "3A", "500mA"),
        "on_resistance": ("Rds On (Typ)", "20mOhm", "90mOhm"),
        "number_of_channels": ("Number of Outputs", "2", "1"),
        "quiescent_current": ("Current - Quiescent (Iq)", "5µA", "900µA"),
        "operating_temperature": ("Operating Temperature", *_TEMP),
    },
    "mosfet": {
        "channel_type": ("FET Type", "N-Channel", "P-Channel"),
        "drain_source_voltage": ("Drain to Source Voltage (Vdss)", "60 V", "20 V"),
        "gate_source_voltage_max": ("Vgs (Max)", "±20V", "±8V"),
        "drain_current": ("Current - Continuous Drain (Id) @ 25°C",
                          "11A (Ta), 52A (Tc)", "3A (Ta), 52A (Tc)"),
        "drain_current_case": ("Current - Continuous Drain (Id) @ 25°C",
                               "11A (Ta), 52A (Tc)", "11A (Ta), 20A (Tc)"),
        "rds_on": ("Rds On (Max) @ Id, Vgs", "20mOhm @ 4A, 4.5V", "90mOhm @ 4A, 4.5V"),
        "gate_threshold_voltage": ("Vgs(th) (Max) @ Id", "1.2V @ 250µA", "2.5V @ 250µA"),
        "gate_charge": ("Gate Charge (Qg) (Max) @ Vgs", "10 nC @ 4.5 V", "60 nC @ 4.5 V"),
        "operating_temperature": ("Operating Temperature", *_TEMP),
    },
}
#: field -> the constraint of both tests
WANT = {
    "input_voltage_min": ("<=", 3, "V"), "input_voltage_max": (">=", 24, "V"),
    "output_voltage": ("==", 3.3, "V"), "output_voltage_max": (">=", 5, "V"),
    "output_current": (">=", 2, "A"), "switch_current_limit": (">=", 3, "A"),
    "switching_frequency": (">=", 1, "MHz"), "fet_integrated": ("==", True, None),
    "synchronous": ("==", True, None), "quiescent_current": ("<=", 100, "uA"),
    "quiescent_current_per_channel": ("<=", 100, "uA"),
    "operating_temperature": ("range", [-20, 85], "°C"),
    "rail_to_rail_input": ("==", True, None), "efficiency_pct": (">=", 90, "%"),
    "isolation_voltage": (">=", 2500, "V"), "height": ("<=", 2.5, "mm"),
    "inductance": ("==", 2.2, "uH"), "tolerance": ("<=", 20, "%"),
    "saturation_current": (">=", 4, "A"), "rms_current": (">=", 4, "A"),
    "dc_resistance": ("<=", 40, "mOhm"), "self_resonant_frequency": (">=", 20, "MHz"),
    "shielding": ("==", "Shielded", None), "propagation_delay": ("<=", 100, "ns"),
    "supply_voltage_v": ("==", 12, "V"), "number_of_channels": (">=", 2, None),
    "input_offset_voltage": ("<=", 3, "mV"), "input_bias_current": ("<=", 50, "nA"),
    "hysteresis": ("<=", 10, "mV"), "output_type": ("==", "Open Collector", None),
    "output_voltage_accuracy": ("<=", 0.5, "%"), "temperature_drift": ("<=", 25, "ppm/°C"),
    "low_frequency_noise": ("<=", 20, "µVp-p"), "reference_type": ("==", "Series", None),
    "on_resistance": ("<=", 40, "mOhm"), "channel_type": ("==", "N-Channel", None),
    "drain_source_voltage": (">=", 40, "V"), "gate_source_voltage_max": (">=", 12, "V"),
    "drain_current": (">=", 8, "A"), "drain_current_case": (">=", 40, "A"),
    "rds_on": ("<=", 40, "mOhm"), "gate_threshold_voltage": ("<=", 1.5, "V"),
    "gate_charge": ("<=", 20, "nC"),
    "input_headroom_low": ("<=", 0, "V"), "input_headroom_high": ("<=", 0, "V"),
    "output_swing_headroom": ("<=", 50, "mV"), "cmrr_db": (">=", 80, "dB"),
    "psrr_db": (">=", 80, "dB"), "input_offset_current": ("<=", 50, "nA"),
    "theta_ja": ("<=", 80, "°C/W"), "light_load_mode": ("==", "PFM", None),
    "high_side_rds_on": ("<=", 100, "mOhm"), "low_side_rds_on": ("<=", 100, "mOhm"),
    "current_limit": ("<=", 2, "A"), "dropout_voltage": ("<=", 300, "mV"),
}
#: field -> (column, meets, fails, unit) of a datasheet row; ``text`` for one in words
ROWS = {
    "input_voltage_min": ("min", 2.7, 4.5, "V"), "input_voltage_max": ("max", 36, 5.5, "V"),
    "output_voltage_max": ("max", 12, 3, "V"), "output_current": ("min", 3, .5, "A"),
    "switch_current_limit": ("min", 4, 1, "A"), "switching_frequency": ("min", 2, .5, "MHz"),
    "quiescent_current": ("max", 5, 900, "µA"),
    "quiescent_current_per_channel": ("max", 5, 900, "µA"),
    "operating_temperature": ("span", (-40, 125), (0, 70), "°C"),
    "rail_to_rail_input": ("text", "yes", "no", ""), "efficiency_pct": ("typ", 95, 70, "%"),
    "isolation_voltage": ("max", 3, 1, "kV"), "height": ("max", 2, 4.3, "mm"),
    "tolerance": ("max", 10, 30, "%"),
    "saturation_current": ("min", 6, 1, "A"), "rms_current": ("max", 5, 1, "A"),
    "dc_resistance": ("max", 20, 90, "mΩ"), "self_resonant_frequency": ("min", 50, 5, "MHz"),
    "shielding": ("text", "Shielded", "Unshielded", ""),
    "propagation_delay": ("max", 50, 1300, "ns"),
    "supply_voltage_v": ("span", (2, 36), (2.7, 5), "V"),
    "number_of_channels": ("min", 2, 1, ""),
    "input_offset_voltage": ("max", 1, 9, "mV"), "input_bias_current": ("max", 1, 250, "nA"),
    "hysteresis": ("max", 5, 50, "mV"), "output_voltage_accuracy": ("max", .1, 2, "%"),
    "temperature_drift": ("max", 10, 100, "ppm/°C"),
    "low_frequency_noise": ("max", 5, 90, "µVPP"),
    "reference_type": ("text", "Series", "Shunt", ""), "on_resistance": ("max", 20, 90, "mΩ"),
    "channel_type": ("text", "N-Channel", "P-Channel", ""),
    "drain_source_voltage": ("min", 60, 20, "V"),
    "gate_source_voltage_max": ("max", 20, 8, "V"), "drain_current": ("max", 11, 3, "A"),
    "drain_current_case": ("max", 52, 20, "A"), "rds_on": ("max", 20, 90, "mΩ"),
    "gate_threshold_voltage": ("max", 1.2, 2.5, "V"), "gate_charge": ("max", 10, 60, "nC"),
    "input_headroom_low": ("max", -.1, .5, "V"), "input_headroom_high": ("max", -.1, 1.4, "V"),
    "output_swing_headroom": ("max", 20, 200, "mV"), "cmrr_db": ("min", 100, 60, "dB"),
    "psrr_db": ("min", 100, 60, "dB"), "input_offset_current": ("max", 1, 250, "nA"),
    "theta_ja": ("typ", 50, 250, "°C/W"), "light_load_mode": ("text", "PFM", "Forced PWM", ""),
    "high_side_rds_on": ("max", 60, 250, "mΩ"), "low_side_rds_on": ("max", 60, 250, "mΩ"),
    "current_limit": ("max", 1.5, 6, "A"), "dropout_voltage": ("max", 200, 900, "mV"),
    "inductance": ("typ", 2.2, 10, "µH"),
}
NEW_CLASSES = ("inductor", "boost", "buck_boost", "power_module", "comparator",
               "voltage_reference", "load_switch", "mosfet")


def _part(mpn: str, **params) -> dict:
    return {"mpn": mpn, "quantity_available": 100, "unit_price": 1.0,
            "product_status": "Active", "parameters": params}


def _row(quantity: str, value, col: str, unit: str, **kw) -> dict:
    base = {"quantity": quantity, "parameter": quantity, "unit": unit, **kw}
    if col == "span":
        return {**base, "min": value[0], "max": value[1]}
    return {**base, col: value}


def _table(mpn: str, *rows: dict) -> dict:
    return {"format": EC.EC_FORMAT, "mpn": mpn, "parameters": list(rows)}


def _spec(cls: str, *cons, **kw) -> dict:
    return {"part_class": cls, "constraints": [
        dict(zip(("field", "op", "value", "unit"), c, strict=True)) for c in cons], **kw}


def _status(res: dict) -> dict[str, str]:
    assert res["ok"], res
    out = {e["candidate"]["mpn"]: e["evaluation"]["status"] for e in res["ranked"]}
    return out | {e["candidate"]["mpn"]: "fails" for e in res["fails"]}


def _order(res: dict) -> list[str]:
    assert res["ok"], res
    return [e["candidate"]["mpn"] for e in res["ranked"]]


PARAM_CASES = [(c, f) for c, fields in PARAMS.items() for f in fields]
ROW_CASES = [(c, f) for c in PARAMS for f in dict.fromkeys(
    [*PARAMS[c], *CLASS_ATTRIBUTE_MAPS[c].get("datasheet", ())]) if f in ROWS]


def _listed(cls: str, field: str) -> list[dict]:
    key, good, bad = PARAMS[cls][field]
    return [_part("BAD", **{key: bad}), _part("GOOD", **{key: good})]


def _tabled(field: str) -> list[dict]:
    col, good, bad, unit = ROWS[field]
    return [_table("GOOD", _row(field, good, col, unit)),
            _table("BAD", _row(field, bad, col, unit))]


# -- each field as a constraint, a priority and a datasheet row -----------------

def test_the_tables_cover_every_field_of_the_new_classes():
    for cls in NEW_CLASSES:
        cmap = CLASS_ATTRIBUTE_MAPS[cls]
        assert {s.field for s in cmap["fields"]} - ALWAYS == set(PARAMS[cls]), cls
        assert {f for f in cmap.get("datasheet", ()) if f not in ROWS} == set(), cls
    # every quantity is usable in some row; output_voltage has tests of its own (#582)
    used = {f for _, f in ROW_CASES}
    before = {"gain_bandwidth_hz", "slew_rate_v_per_us", "input_noise_density_nv_sqrthz",
              "output_voltage"}
    # and those of an op-amp's datasheet (#713), which have theirs too
    before |= {"input_offset_drift", "input_current_noise_density", "open_loop_gain_db",
               "phase_margin", "min_stable_gain"}
    before |= {"feedback_voltage"}      # read by the rail budget, not by triage (#867)
    assert set(EC.QUANTITIES) - used == before


@pytest.mark.parametrize(("cls", "field"), PARAM_CASES)
def test_a_listed_field_is_a_constraint(cls, field):
    res = triage_parts(_spec(cls, (field, *WANT[field])), _listed(cls, field))
    assert _status(res) == {"GOOD": "meets", "BAD": "fails"}


@pytest.mark.parametrize(("cls", "field"), ROW_CASES)
def test_a_datasheet_row_is_a_constraint(cls, field):
    n = {"Number of Circuits": "1", "Number of Elements": "1"}
    parts = [_part("BAD", **n), _part("GOOD", **n)]
    res = triage_parts(_spec(cls, (field, *WANT[field])), parts,
                       electrical_characteristics=_tabled(field))
    assert _status(res) == {"GOOD": "meets", "BAD": "fails"}


@pytest.mark.parametrize(("cls", "field", "tables"), [
    *((*c, False) for c in PARAM_CASES), *((*c, True) for c in ROW_CASES)])
def test_a_field_is_a_priority_by_its_own_direction_or_says_it_needs_a_constraint(
        cls, field, tables):
    ec = _tabled(field) if tables else None
    n = {"Number of Circuits": "1", "Number of Elements": "1"}
    parts = [_part("BAD", **n), _part("GOOD", **n)] if tables else _listed(cls, field)
    res = triage_parts(_spec(cls, priorities=[field]), parts, electrical_characteristics=ec)
    if better_direction(field) is None:
        assert field in NEEDS_CONSTRAINT | SPAN_FIELDS
        assert not res["ok"] and "Add a constraint" in res["error"]
        res = triage_parts(_spec(cls, (field, *WANT[field]), priorities=[field]), parts,
                           electrical_characteristics=ec)
        assert _order(res) == ["GOOD"]
        return
    assert _order(res) == ["GOOD", "BAD"]
    weighted = triage_parts(_spec(cls), parts, ranking="weighted", weights={field: 1},
                            electrical_characteristics=ec)
    assert _order(weighted) == ["GOOD", "BAD"]


def test_every_field_and_quantity_is_in_exactly_one_direction_set():
    sets = (AT_LEAST, AT_MOST, SPAN_FIELDS, NEEDS_CONSTRAINT)
    fields = set(EC.QUANTITIES) | {f for m in CLASS_ATTRIBUTE_MAPS.values() for f in (
        *(s.field for s in m["fields"]), *m.get("datasheet", ()))}
    assert {f: n for f in sorted(fields) if (n := sum(f in s for s in sets)) != 1} == {}
    # and a class names no datasheet field that no table can give
    for m in CLASS_ATTRIBUTE_MAPS.values():
        assert set(m.get("datasheet", ())) <= set(EC.QUANTITIES)


def test_a_quantity_outside_the_class_fields_needs_the_tables():
    spec = _spec("buck", priorities=["efficiency_pct"])
    res = triage_parts(spec, [_part("A")])
    assert not res["ok"] and "Only a datasheet table gives efficiency_pct" in res["error"]
    res = triage_parts(_spec("buck", ("theta_ja", "<=", 50, "°C/W")), [_part("A")])
    assert not res["ok"] and "Only a datasheet table gives theta_ja" in res["error"]
    assert "theta_ja" in res["vocabulary"]["datasheet_fields"]


# -- the two cases the issue names -----------------------------------------------

LISTED = "Current - Quiescent (Iq)"


@pytest.mark.parametrize("kw", [
    {"spec": {"priorities": ["quiescent_current"]}},
    {"spec": {"priorities": ["quiescent_current"]}, "ranking": "pareto"},
    {"spec": {"priorities": ["quiescent_current"]}, "ranking": "weighted"},
])
def test_the_900_ua_buck_does_not_win_over_the_5_ua_one(kw):
    kw = dict(kw)
    parts = [_part("HUNGRY", **{LISTED: "900µA"}), _part("FRUGAL", **{LISTED: "5µA"})]
    res = triage_parts(_spec("buck", **kw.pop("spec")), parts, **kw)
    assert _order(res)[0] == "FRUGAL" == res["best"]["mpn"]
    if kw.get("ranking") == "pareto":
        front = [e["candidate"]["mpn"] for e in res["ranked"] if e.get("pareto_front")]
        assert "HUNGRY" not in front


INDUCTORS = [
    _part("FITS", Inductance="2.2 µH", **{
        "Current - Saturation (Isat)": "6A", "Current Rating (Amps)": "5A",
        "DC Resistance (DCR)": "20mOhm Max", "Package / Case": "Nonstandard",
        "Size / Dimension": '0.157" L x 0.157" W (4.00mm x 4.00mm)',
        "Height - Seated (Max)": '0.083" (2.10mm)'}),
    # the winding takes 5 A, the core does not
    _part("SATURATES", Inductance="2.2 µH", **{
        "Current - Saturation (Isat)": "3A", "Current Rating (Amps)": "5A",
        "DC Resistance (DCR)": "20mOhm Max", "Package / Case": "Nonstandard",
        "Size / Dimension": "4.00mm L x 4.00mm W", "Height - Seated (Max)": "2.10mm"}),
    _part("BIG", Inductance="2.2 µH", **{
        "Current - Saturation (Isat)": "9A", "Current Rating (Amps)": "9A",
        "DC Resistance (DCR)": "8mOhm Max", "Package / Case": "Nonstandard",
        "Size / Dimension": '0.276" L x 0.276" W (7.00mm x 7.00mm)',
        "Height - Seated (Max)": '0.079" (2.00mm)'}),
    _part("TALL", Inductance="2.2 µH", **{
        "Current - Saturation (Isat)": "6A", "DC Resistance (DCR)": "15mOhm Max",
        "Package / Case": "Nonstandard", "Size / Dimension": "4.00mm L x 4.00mm W",
        "Height - Seated (Max)": '0.169" (4.30mm)'}),
    _part("NO_ISAT", Inductance="2.2 µH", **{
        "Current Rating (Amps)": "8A", "DC Resistance (DCR)": "10mOhm Max",
        "Package / Case": "1008 (2520 Metric)", "Height - Seated (Max)": "1.20mm"}),
]


def test_an_inductor_is_triaged_on_l_isat_dcr_size_and_height():
    res = triage_parts(_spec(
        "inductor", ("inductance", "==", 2.2, "uH"), ("saturation_current", ">=", 5, "A"),
        ("dc_resistance", "<=", 30, "mOhm"), ("height", "<=", 2.5, "mm"),
        package_ceiling="4.5mm x 4.5mm", priorities=["package", "dc_resistance"]),
        copy.deepcopy(INDUCTORS))
    # an rms current never stands in for the saturation current
    assert _status(res) == {"FITS": "meets", "SATURATES": "fails", "BIG": "fails",
                            "TALL": "fails", "NO_ISAT": "marginal"}
    assert res["best"]["mpn"] == "FITS"
    checks = {c["field"]: c for c in res["ranked"][0]["evaluation"]["checks"]}
    assert checks["height"]["actual"] == "2.1 mm"
    assert "4.00mm x 4.00mm" in checks["package"]["actual"]


@pytest.mark.parametrize(("text", "mm"), [
    ('0.083" (2.10mm)', 2.1), ("2.1mm Max", 2.1), ("4 x 4 x 2.1mm", 2.1),
    ("(15.0mm x 15.0mm x 4.3mm)", 4.3), ('0.157" L x 0.157" W (4.00mm x 4.00mm)', None),
    ('8-SOIC (0.154", 3.90mm Width)', None),
])
def test_the_height_is_the_third_size_or_one_alone(text, mm):
    got = extract_fields("inductor", _part("A", **{"Height - Seated (Max)": text}))
    assert ("height" in got) == (mm is not None)
    assert mm is None or got["height"].value == pytest.approx(mm)


@pytest.mark.parametrize(("text", "area"), [
    ("1008 (2520 Metric)", 5.0), ("U-DFN2020-6", 4.0), ("4.00mm L x 4.00mm W", 16.0),
    ("PowerPAK® SO-8", 31.7), ("PowerPAK® 1212-8", 10.9), ("TO-252AA", 66.0),
    ("0603 (1608 Metric)", 1.28), ("Nonstandard", None),
])
def test_the_new_classes_packages_have_an_area(text, area):
    got = package_size(text).area
    assert got == (None if area is None else pytest.approx(area, rel=0.01))


# -- supply current, per channel or for the package ------------------------------

def _amp(mpn: str, supply: str, n: str | None) -> dict:
    return _part(mpn, **{"Current - Supply": supply},
                 **({"Number of Circuits": n} if n else {}))


def test_a_supply_current_is_ranked_on_the_whole_package():
    parts = [_amp("QUAD", "60µA (x4 Channels)", "4"), _amp("SINGLE", "70µA", "1")]
    res = triage_parts(_spec("opamp", priorities=["quiescent_current"]), parts)
    assert _order(res) == ["SINGLE", "QUAD"]
    quad = res["ranked"][1]
    assert "0.00024 A" in res["ranked"][0]["why_over_next"]
    assert "4 channels at 60µA each" in quad["field_sources"]["quiescent_current"]["basis"]
    per = triage_parts(_spec("opamp", priorities=["quiescent_current_per_channel"]), parts)
    assert _order(per) == ["QUAD", "SINGLE"]


def test_an_unmarked_supply_current_says_that_it_is_taken_as_the_total():
    res = triage_parts(_spec("opamp", ("quiescent_current", "<=", 1, "mA")),
                       [_amp("DUAL", "800µA", "2")])
    check = res["ranked"][0]["evaluation"]["checks"][0]
    assert check["status"] == "meets" and "listing does not say" in check["note"]
    fields = extract_fields("opamp", _amp("DUAL", "800µA", "2"))
    assert fields["quiescent_current_per_channel"].value == pytest.approx(400e-6)
    # one channel's share of an unknown number of them is not a number
    assert "quiescent_current_per_channel" not in extract_fields(
        "opamp", _amp("ANY", "800µA", None))


@pytest.mark.parametrize("row", [
    _row("quiescent_current", 538, "max", "µA", parameter="Quiescent current per amplifier"),
    _row("quiescent_current_per_channel", 538, "max", "µA", parameter="Supply current"),
])
@pytest.mark.parametrize(("n", "status", "actual"), [
    ("1", "meets", "0.000538 A"), ("2", "fails", "0.001076 A"), (None, "marginal", None)])
def test_a_datasheets_current_per_amplifier_is_multiplied(row, n, status, actual):
    amp = _part("A", **({"Number of Circuits": n} if n else {}))
    res = triage_parts(_spec("opamp", ("quiescent_current", "<=", 700, "uA")), [amp],
                       electrical_characteristics=[_table("A", row)])
    entry = (res["ranked"] + res["fails"])[0]
    check = entry["evaluation"]["checks"][0]
    assert check["status"] == status
    if actual:
        assert check["actual"] == actual
    else:
        assert "how many channels the part has is not known" in str(entry)


# -- a wrong row costs only itself ------------------------------------------------

def test_an_unknown_quantity_row_is_skipped_and_reported():
    table = _table("A", _row("quiescent_curent", 5, "max", "µA"), _row("psrr_db", 90, "min", "dB"))
    res = triage_parts(_spec("opamp", ("psrr_db", ">=", 80, "dB")), [_part("A")],
                       electrical_characteristics=[table])
    assert _status(res) == {"A": "meets"}
    problem, = res["datasheet"]["problems"]
    assert "skipped, 'quiescent_curent'" in problem and "'quiescent_current'" in problem


def test_a_skipped_row_is_reported_from_a_file_too_and_kept_in_it(tmp_path):
    table = EC.table_from_dict(_table("A", _row("slew", 5, "typ", "V/µs"),
                                      _row("psrr_db", 90, "min", "dB")))
    EC.save_ec(table, tmp_path)
    tables, problems = EC.load_ec_dir(tmp_path)
    assert [r["quantity"] for r in tables[0].parameters] == ["slew", "psrr_db"]
    assert len(problems) == 1 and "'slew' is not a quantity" in problems[0]


@pytest.mark.parametrize("row", [
    _row("psrr_db", 90, "min", "MHz"), {**_row("slew", 5, "typ", ""), "typ": "5"},
    {**_row("psrr_db", 90, "min", "dB"), "max": 10},
])
def test_every_other_fault_still_refuses_the_table(row):
    with pytest.raises(EC.ECError):
        EC.table_from_dict(_table("A", row))


# -- signs, ratings and conditions --------------------------------------------------

P_CHANNEL = _table(
    "P", _row("drain_source_voltage", -30, "min", "V"),
    _row("gate_source_voltage_max", 20, "max", "V"),
    _row("drain_current", -5, "max", "A"), _row("gate_charge", -10, "max", "nC"),
    _row("gate_threshold_voltage", None, "typ", "V", min=-1.0, max=-2.2),    # as printed
    _row("rds_on", 40, "max", "mΩ", conditions="VGS = -10 V, ID = -5 A"),
    _row("rds_on", 70, "max", "mΩ", conditions="VGS = -4.5 V, ID = -4 A"))


@pytest.mark.parametrize(("field", "op", "value", "unit", "status"), [
    ("drain_source_voltage", ">=", 30, "V", "meets"),
    ("drain_source_voltage", ">=", 31, "V", "fails"),       # no marginal band
    ("gate_source_voltage_max", ">=", 12, "V", "meets"),
    ("drain_current", ">=", 4, "A", "meets"), ("gate_charge", "<=", 5, "nC", "fails"),
    ("gate_charge", "<=", 12, "nC", "meets"),
    ("gate_threshold_voltage", "<=", 2.5, "V", "meets"),
    ("gate_threshold_voltage", "<=", 1.5, "V", "fails"),
])
def test_a_p_channel_part_is_compared_by_size(field, op, value, unit, status):
    res = triage_parts(_spec("mosfet", (field, op, value, unit)), [_part("P")],
                       electrical_characteristics=[P_CHANNEL])
    assert _status(res) == {"P": status}


@pytest.mark.parametrize(("volts", "limit", "status"), [
    (10, 50, "meets"), (4.5, 50, "fails"), (4.5, 75, "meets"),
    (-4.5, 75, "meets"),                         # the sign does not matter
    (2.5, 75, "marginal"),                       # no row says anything at 2.5 V
])
def test_rds_on_is_read_at_the_gate_voltage(volts, limit, status):
    res = triage_parts(
        _spec("mosfet", ("rds_on", "<=", limit, "mOhm"),
              operating_point={"gate_voltage": {"value": volts, "unit": "V"}}),
        [_part("P")], electrical_characteristics=[P_CHANNEL])
    assert _status(res) == {"P": status}


@pytest.mark.parametrize(("row", "want"), [
    ((-.4, None, -1.0), (.4, None, 1.0)), ((-1.0, -.7, -.4), (.4, .7, 1.0)),
    ((None, -9, -14), (None, 9, 14)), ((-30, None, None), (30, None, None)),
    ((-3, 1, 5), (None, 1, 5)), ((1, 2, 3), (1, 2, 3)), ((None, None, 0), (None, None, 0))])
def test_a_rows_bounds_by_size(row, want):
    assert magnitude("gate_charge", *row) == want
    assert magnitude("input_voltage_max", *row) == row


def test_a_listed_rds_on_at_10_v_does_not_pass_at_4_5_v():
    key = "Rds On (Max) @ Id, Vgs"
    parts = [_part("LOGIC", **{key: "12mOhm @ 5A, 4.5V"}),
             _part("AT10", **{key: "9mOhm @ 5A, 10V"})]
    spec = _spec("mosfet", ("rds_on", "<=", 20, "mOhm"), priorities=["rds_on"])
    res = triage_parts(spec, copy.deepcopy(parts))
    # nothing stated: the lower number leads, and the warning says what it hides
    assert _order(res)[0] == "AT10"
    warning, = [w for w in res["warnings"] if "different conditions" in w]
    assert "LOGIC" in warning and "AT10" in warning and "gate_voltage" in warning
    res = triage_parts({**spec, "operating_point": {"gate_voltage": {"value": 4.5, "unit": "V"}}},
                       parts)
    assert _status(res) == {"LOGIC": "meets", "AT10": "marginal"}
    assert _order(res)[0] == "LOGIC"
    assert not [w for w in res.get("warnings", []) if "different conditions" in w]


def test_datasheet_losses_at_other_loads_or_temperatures_are_named():
    def tables(a, b):
        return [_table(m, _row("efficiency_pct", v, "typ", "%", conditions=c))
                for m, v, c in (("A", 95, a), ("B", 90, b))]

    base = "VIN = 5 V, VOUT = 3.3 V, IOUT = {}, TA = {}"
    spec = _spec("buck", priorities=["efficiency_pct"])
    for a, b, word in ((("1 A", "25 °C"), ("3 A", "25 °C"), "load_current"),
                       (("1 A", "25 °C"), ("1 A", "85 °C"), "ambient")):
        res = triage_parts(spec, [_part("A"), _part("B")],
                           electrical_characteristics=tables(base.format(*a), base.format(*b)))
        warning, = [w for w in res["warnings"] if "different conditions" in w]
        assert warning.endswith(f"state operating_point.{word}")
    res = triage_parts(spec, [_part("A"), _part("B")], electrical_characteristics=tables(
        base.format("1 A", "25 °C"), base.format("1 A", "25 °C")))
    assert not any("different conditions" in w for w in res.get("warnings", []))


def test_n_and_p_channel_parts_in_one_ranking_are_named():
    parts = [_part("N", **{"FET Type": "N-Channel"}), _part("P", **{"FET Type": "P-Channel"})]
    res = triage_parts(_spec("mosfet", priorities=["rds_on"]), copy.deepcopy(parts))
    assert any("constrain channel_type" in w for w in res["warnings"])
    res = triage_parts(_spec("mosfet", ("channel_type", "==", "N-Channel", None)), parts)
    assert not any("constrain channel_type" in w for w in res.get("warnings", []))


def test_a_negative_rail_keeps_its_sign_and_ranks_by_distance_from_zero():
    key = "Voltage - Input (Max)"
    parts = [_part("SHORT", **{key: "-20V"}), _part("FAR", **{key: "-40V"})]
    res = triage_parts(_spec("ldo", priorities=["input_voltage_max"]), copy.deepcopy(parts))
    assert _order(res) == ["FAR", "SHORT"]
    res = triage_parts(_spec("ldo", ("input_voltage_max", "<=", -24, "V")), parts)
    assert _status(res) == {"FAR": "meets", "SHORT": "fails"}


def test_an_alternate_on_a_negative_rail_reaches_as_far():
    key = "Voltage - Input (Max)"
    res = find_alternates(_part("OLD", **{key: "-20V"}), [
        _part("FAR", **{key: "-40V"}), _part("SHORT", **{key: "-10V"}),
        _part("POSITIVE", **{key: "40V"})], part_class="ldo")
    assert {a["mpn"]: a["parameters"]["status"] for a in res["alternates"]} == {
        "FAR": "meets", "SHORT": "fails", "POSITIVE": "fails"}


@pytest.mark.parametrize(("cls", "con", "needle"), [
    ("ldo", ("input_voltage_max", ">=", -12, "V"), "write '<='"),
    ("buck", ("input_voltage_min", "<=", -12, "V"), "write '>='"),
    ("mosfet", ("drain_source_voltage", ">=", -20, "V"), "without its sign"),
])
def test_a_negative_value_that_would_read_the_other_way_is_refused(cls, con, needle):
    res = triage_parts(_spec(cls, con), [_part("A")])
    assert not res["ok"] and needle in res["error"]


@pytest.mark.parametrize(("field", "col", "value", "limit"), [
    ("input_voltage_max", "max", 5.5, 5), ("drain_source_voltage", "min", 30, 24),
    ("saturation_current", "max", 6, 5)])
def test_a_rating_is_the_limit_in_whichever_column_it_is_printed(field, col, value, limit):
    cls = {"drain_source_voltage": "mosfet", "saturation_current": "inductor"}.get(field, "buck")
    unit = EC.QUANTITIES[field][0]
    res = triage_parts(_spec(cls, (field, ">=", limit, unit)), [_part("A")],
                       electrical_characteristics=[_table("A", _row(field, value, col, unit))])
    assert _status(res) == {"A": "meets"}


@pytest.mark.parametrize(("cls", "key", "text", "field", "value"), [
    ("boost", "Voltage - Input (Max)", "24V", "input_voltage_max", 25),
    ("mosfet", "Drain to Source Voltage (Vdss)", "38 V", "drain_source_voltage", 40),
])
def test_a_voltage_limit_has_no_marginal_band(cls, key, text, field, value):
    res = triage_parts(_spec(cls, (field, ">=", value, "V")), [_part("A", **{key: text})])
    assert _status(res) == {"A": "fails"}


def test_datasheet_rows_that_disagree_in_words_are_marginal():
    rows = [_row("rail_to_rail_input", t, "text", "") for t in ("yes", "no")]
    res = triage_parts(_spec("opamp", ("rail_to_rail_input", "==", True, None)), [_part("A")],
                       electrical_characteristics=[_table("A", *rows)])
    assert _status(res) == {"A": "marginal"}


def test_a_boosts_switch_current_is_not_its_output_current():
    got = extract_fields("boost", _part("A", **{"Current - Output": "3.7A (Switch)"}))
    assert got["switch_current_limit"].value == pytest.approx(3.7)
    res = triage_parts(_spec("boost", ("output_current", ">=", 2, "A")),
                       [_part("A", **{"Current - Output": "3.7A (Switch)"})])
    assert _status(res) == {"A": "marginal"}


def test_a_gate_rating_of_two_sizes_is_the_smaller():
    got = extract_fields("mosfet", _part("A", **{"Vgs (Max)": "+20V, -16V"}))
    assert got["gate_source_voltage_max"].value == 16


def test_a_junction_range_is_named():
    res = triage_parts(_spec("buck", ("operating_temperature", "range", [-20, 85], "°C")),
                       [_part("A", **{"Operating Temperature": _TEMP[0]})])
    assert "junction's" in res["ranked"][0]["evaluation"]["checks"][0]["note"]


def test_a_range_borrows_the_unit_of_its_high_end():
    lo, hi = parse_range("0.6 ~ 5.5V")
    assert (lo.value, hi.value, lo.unit, hi.unit) == (0.6, 5.5, "V", "V")


# -- hints and lists ------------------------------------------------------------------

def test_a_key_no_field_reads_is_hinted_only_where_it_belongs():
    extra = {"Current - Quiescent (Iq)": "5µA"}
    res = triage_parts(_spec("adc", priorities=["bits"]), [_part("A", **extra)])
    entry, = res["unrecognised_parameters"]
    assert "output_current" not in str(entry) and "bits" not in str(entry)
    # and the buck now reads it
    assert "unrecognised_parameters" not in triage_parts(_spec("buck"), [_part("A", **extra)])


def test_no_key_a_class_reads_is_hinted_as_another_field():
    owners = {}
    for cmap in CLASS_ATTRIBUTE_MAPS.values():
        for s in cmap["fields"]:
            for a in s.attributes:
                owners.setdefault(a, set()).add(s.field)
    from silkrein.parts.footprints.triage_vocabulary import _field_for_key
    for cls in CLASS_ATTRIBUTE_MAPS:
        fields = class_vocabulary(cls)["fields"]
        for key, owner in owners.items():
            assert _field_for_key(key, fields) in owner | {None}, (cls, key)


def test_the_unverified_names_are_marked_and_every_new_class_is():
    for cls in NEW_CLASSES:
        vocab = class_vocabulary(cls)
        assert vocab["unverified_fields"] == list(vocab["fields"]), cls
    assert "unverified_fields" not in class_vocabulary("mlcc")
    assert "gain_bandwidth_hz" not in class_vocabulary("opamp")["unverified_fields"]


def test_the_tool_and_the_error_name_every_class():
    from silkrein.server.tools import parts
    doc = parts.triage_parts.__doc__ or parts.triage_parts.fn.__doc__
    err = triage_parts({"part_class": "thyristor"}, [])
    assert set(err["part_classes"]) == set(CLASS_ATTRIBUTE_MAPS)
    listed = doc.split("``part_class``:")[1].split("``availability``")[0]
    assert {w.strip(" .\n") for w in listed.split(",")} == set(CLASS_ATTRIBUTE_MAPS)


# -- the extractor ----------------------------------------------------------------------

def test_the_extraction_prompt_asks_for_every_quantity_and_takes_text_rows():
    lines = dict(line[2:].split(": ", 1) for line in X.SYSTEM_PROMPT.splitlines()
                 if line.startswith("- ") and ": " in line)
    for key, (_, kind, _) in EC.QUANTITIES.items():
        assert lines[key].endswith("(in text)") == (kind == "text"), key
    ex = X.ECExtraction(part_number="A", rows=[
        X.ECRow(quantity="light_load_mode", parameter="Mode", text="PFM"),
        X.ECRow(quantity="rds_on", parameter="RDS(on)", max=40, unit="mΩ", measured_at=[
            X.ECCondition(name="vgs", min=4.5, max=4.5, unit="V")])])
    table, dropped = X.table_from_extraction({"extraction": ex}, mpn="A")
    assert dropped == [] and table.parameters[0]["text"] == "PFM"
    assert table.parameters[1]["measured_at"]["vgs"]["min"] == 4.5


# -- ranking on an error, a loss or a rating given by two bounds -------------------------

@pytest.mark.parametrize("ranking", ["lexicographic", "weighted", "pareto"])
@pytest.mark.parametrize(("cls", "field", "unit", "good", "bad"), [
    # the size of an error, whichever side is worse; a typical of 0 % says nothing of it
    ("ldo", "output_voltage_accuracy", "%", {"min": -1, "max": 1}, {"min": -3, "max": 3}),
    ("ldo", "output_voltage_accuracy", "%", {"min": -1, "typ": 0, "max": 1},
     {"min": -1.5, "typ": 0, "max": 1.5}),
    ("inductor", "tolerance", "%", {"min": -20, "max": 20}, {"min": -30, "max": 20}),
    ("voltage_reference", "temperature_drift", "ppm/°C", {"min": -10, "max": 25},
     {"min": -60, "max": 10}),
    # with no typical, the bound that is worse
    ("buck", "quiescent_current", "µA", {"min": 2, "max": 5}, {"min": 1, "max": 900}),
    ("comparator", "propagation_delay", "ns", {"min": 20, "max": 50}, {"min": 10, "max": 500}),
    ("mosfet", "gate_charge", "nC", {"min": 8, "max": 12}, {"min": 5, "max": 60}),
    # a gate rated -8 to +12 V takes 8 V of either sign
    ("mosfet", "gate_source_voltage_max", "V", {"min": -16, "max": 16}, {"min": -6, "max": 20}),
])
def test_two_bounds_rank_by_the_worse_one(cls, field, unit, good, bad, ranking):
    tables = [_table(m, {"quantity": field, "parameter": field, "unit": unit, **b})
              for m, b in (("B-GOOD", good), ("A-BAD", bad))]
    res = triage_parts({"part_class": cls, "priorities": [field]},
                       [_part("A-BAD"), _part("B-GOOD")], ranking=ranking,
                       electrical_characteristics=tables)
    assert _order(res) == ["B-GOOD", "A-BAD"]


def test_the_shipped_tables_rank_an_accuracy_by_its_size():
    from pathlib import Path
    res = triage_parts({"part_class": "ldo", "priorities": ["output_voltage_accuracy"]},
                       [_part("TPS7A20"), _part("TLV755P")],
                       electrical_characteristics=str(
                           Path(__file__).parent / "datasets" / "ec_bench_592"))
    assert _order(res) == ["TLV755P", "TPS7A20"]


@pytest.mark.parametrize(("cls", "con", "bounds", "status"), [
    ("ldo", ("output_voltage_accuracy", "<=", 2, "%"), {"min": -3, "max": 1.5}, "fails"),
    ("ldo", ("output_voltage_accuracy", "<=", 3, "%"), {"min": -3, "max": 1.5}, "meets"),
    ("inductor", ("tolerance", "<=", 20, "%"), {"min": -30, "max": 20}, "fails"),
    ("voltage_reference", ("temperature_drift", "<=", 25, "ppm/°C"),
     {"min": -60, "max": 10}, "fails"),
    ("mosfet", ("gate_source_voltage_max", ">=", 15, "V"), {"min": -8, "max": 12}, "fails"),
    ("mosfet", ("gate_source_voltage_max", ">=", 10, "V"), {"min": -8, "max": 12}, "marginal"),
    ("mosfet", ("gate_source_voltage_max", ">=", 8, "V"), {"min": -8, "max": 12}, "meets"),
    # a rated output current stands under MAX as often as under MIN
    ("buck", ("output_current", ">=", 2, "A"), {"max": 3}, "meets"),
    ("load_switch", ("output_current", ">=", 2, "A"), {"min": 0, "max": 3}, "meets"),
    ("buck", ("output_current", ">=", 4, "A"), {"max": 3}, "fails"),
    # an op-amp's is what a short circuit draws at most
    ("opamp", ("output_current", ">=", 2, "A"), {"max": 3}, "marginal"),
])
def test_two_bounds_pass_only_on_the_worse_one(cls, con, bounds, status):
    row = {"quantity": con[0], "parameter": con[0], "unit": con[3], **bounds}
    res = triage_parts(_spec(cls, con), [_part("A")], electrical_characteristics=[
        _table("A", row)])
    assert _status(res) == {"A": status}


@pytest.mark.parametrize("ranking", ["lexicographic", "weighted", "pareto"])
@pytest.mark.parametrize(("cls", "field", "key", "percent", "absolute"), [
    ("inductor", "tolerance", "Tolerance", "±2%", "±0.3nH"),
    ("mlcc", "tolerance", "Tolerance", "±5%", "±0.5pF"),
    ("voltage_reference", "output_voltage_accuracy", "Tolerance", "±0.1%", "±50mV")])
def test_a_tolerance_in_another_unit_is_unknown_to_a_ranking(
        cls, field, key, percent, absolute, ranking):
    parts = [_part("A-ABS", **{key: absolute}), _part("B-PCT", **{key: percent})]
    res = triage_parts({"part_class": cls, "priorities": [field]}, parts, ranking=ranking)
    assert _order(res) == ["B-PCT", "A-ABS"]


@pytest.mark.parametrize(("cls", "field"), [
    ("ldo", "psrr_db"), ("opamp", "cmrr_db"), ("opamp", "input_noise_density_nv_sqrthz")])
def test_a_rejection_at_another_frequency_is_named(cls, field):
    unit = "dB" if field.endswith("db") else "nV/√Hz"
    tables = [_table(m, _row(field, v, "typ", unit, conditions=f"f = {f}"))
              for m, v, f in (("A", 46, "100 kHz"), ("B", 40, "1 MHz"))]
    spec = {"part_class": cls, "priorities": [field]}
    parts = [_part("A"), _part("B")]
    [said] = [w for w in triage_parts(spec, parts, electrical_characteristics=tables)[
        "warnings"] if "different conditions" in w]
    assert field in said and "frequency 1 MHz (B), 100 kHz (A)" in said
    spec["operating_point"] = {"frequency": {"value": 100, "unit": "kHz"}}
    assert "different conditions" not in str(triage_parts(
        spec, parts, electrical_characteristics=tables).get("warnings"))


def test_negative_and_positive_regulators_in_one_ranking_are_named():
    parts = [_part(m, **{"Voltage - Input (Max)": v}) for m, v in (("NEG", "-40V"),
                                                                    ("POS", "36V"))]
    spec = {"part_class": "ldo", "priorities": ["input_voltage_max"]}
    assert any("input_voltage_max is negative for NEG" in w
               for w in triage_parts(spec, parts)["warnings"])
    assert not any("is negative" in w for w in triage_parts(spec, parts[:1]).get("warnings", []))


# -- listings and rows that say something else -------------------------------------------

@pytest.mark.parametrize(("supply", "status", "actual"), [
    *((f"60µA ({mark})", "fails", "0.00024 A") for mark in (
        "x4 Channels", "x4", "x4 Amplifiers", "per channel", "Per Amplifier")),
    ("60µA", "meets", "6e-05 A"), ("60µA (Max)", "meets", "6e-05 A"),
    ("60µA (half)", "marginal", None)])
def test_every_way_to_say_per_channel(supply, status, actual):
    res = triage_parts(_spec("opamp", ("quiescent_current", "<=", 100, "µA")),
                       [_amp("A", supply, "4")])
    [e] = [*res["meets"], *res["marginal"], *res["fails"]]
    assert (e["evaluation"]["status"], e["evaluation"]["checks"][0]["actual"]) == (status, actual)


@pytest.mark.parametrize(("cls", "outputs", "status"), [
    ("ldo", None, "marginal"), ("ldo", "1", "meets"), ("buck", "2", "fails"),
    ("load_switch", "2", "fails"), ("load_switch", "1", "meets")])
def test_a_regulators_current_per_channel_is_not_the_whole_parts(cls, outputs, status):
    row = _row("quiescent_current", 50, "max", "µA", parameter="Quiescent current per channel")
    part = _part("A", **({"Number of Outputs": outputs} if outputs else {}))
    res = triage_parts(_spec(cls, ("quiescent_current", "<=", 60, "µA")), [part],
                       electrical_characteristics=[_table("A", row)])
    assert _status(res) == {"A": status}


@pytest.mark.parametrize("said", [
    {"parameter": "Operating junction temperature, TJ"}, {"symbol": "TJ"},
    {"conditions": "TJ"}, {}])
def test_a_junction_range_from_a_datasheet_is_named(said):
    row = {**_row("operating_temperature", (-40, 125), "span", "°C"),
           "parameter": "Operating temperature", **said}
    res = triage_parts(_spec("buck", ("operating_temperature", "range", [-20, 85], "°C")),
                       [_part("A")], electrical_characteristics=[_table("A", row)])
    [e] = res["meets"]
    assert ("own heating" in e["evaluation"]["checks"][0]["note"]) == bool(said)


@pytest.mark.parametrize(("field", "want", "text", "status"), [
    ("light_load_mode", "PFM", "Power save mode (PFM)", "meets"),
    ("light_load_mode", "PFM", "PFM/PWM", "meets"),
    ("light_load_mode", "PFM", "Auto PFM", "meets"),
    ("light_load_mode", "PFM", "PFM or forced PWM", "meets"),
    ("light_load_mode", "forced PWM", "PFM or forced PWM", "meets"),
    ("light_load_mode", "forced PWM", "PFM/PWM", "marginal"),
    ("light_load_mode", "PFM", "FPWM", "fails"),
    ("light_load_mode", "forced PWM", "PFM", "fails"),
    ("light_load_mode", "PFM", "no PFM", "marginal"),
    ("light_load_mode", "PFM", "PWM", "marginal"),
    ("shielding", "Shielded", "Semi-Shielded", "fails"),
    ("shielding", "Shielded", "Magnetically shielded", "marginal"),
    ("channel_type", "N-Channel", "P-Channel", "fails"),
    ("reference_type", "Series", "Series, Shunt", "meets"),
])
def test_a_text_that_is_only_worded_otherwise_does_not_fail(field, want, text, status):
    cls = {"light_load_mode": "buck", "shielding": "inductor", "channel_type": "mosfet",
           "reference_type": "voltage_reference"}[field]
    res = triage_parts(_spec(cls, (field, "==", want, None)), [_part("A")],
                       electrical_characteristics=[_table("A", _row(field, text, "text", ""))])
    assert _status(res) == {"A": status}


@pytest.mark.parametrize(("raw", "op", "value", "status"), [
    ("1V @ 250µA (Min)", "<=", 2, "marginal"), ("1V @ 250µA", "<=", 2, "meets"),
    ("1V @ 250µA", ">=", .5, "marginal"), ("1V @ 250µA", ">=", 2, "fails")])
def test_a_listed_gate_threshold_is_a_maximum(raw, op, value, status):
    res = triage_parts(_spec("mosfet", ("gate_threshold_voltage", op, value, "V")),
                       [_part("A", **{"Vgs(th) (Max) @ Id": raw})])
    assert _status(res) == {"A": status}


@pytest.mark.parametrize(("cls", "key", "field"), [
    ("mosfet", "Drive Voltage (Max Rds On, Min Rds On)", None),
    ("mosfet", "Current - Drain (Idss) @ Vds (Vgs=0)", None),
    ("voltage_reference", "Noise - 10Hz to 10kHz", None),
    ("voltage_reference", "Current - Cathode", None),
    ("ldo", "Current - Supply (Max)", "quiescent_current"),
    ("ldo", "Output Current", "output_current"), ("ldo", "output_curent", "output_current"),
    ("load_switch", "Current - Limit", None), ("power_module", "Current - Input", None),
    ("buck", "Output Configuration", None), ("buck", "Current - Shutdown", None)])
def test_a_shared_word_alone_is_no_hint(cls, key, field):
    [row] = triage_parts({"part_class": cls}, [_part("A", **{key: "1"})])[
        "unrecognised_parameters"]
    assert row.get("nearest_field") == field


@pytest.mark.parametrize(("cls", "name", "hint"), [
    ("buck", "supply_current", {"supply_current": "quiescent_current"}),
    ("voltage_reference", "dropout_voltage", None)])
def test_did_you_mean_names_no_other_quantity(cls, name, hint):
    err = triage_parts(_spec(cls, (name, "<=", 1, "V")), [])
    assert not err["ok"] and err.get("did_you_mean") == hint


@pytest.mark.parametrize(("text", "value"), [
    ("Yes", True), ("Input", True), ("Input and Output", True), ("Input, Output", True),
    ("RRIO", True), ("No", False), ("No Rail-to-Rail Input", None), ("Input to V-", None),
    ("Rail-to-Rail Output Only, not input", None)])
def test_only_a_known_text_says_a_rail_to_rail_input(text, value):
    got = extract_fields("comparator", _part("A", **{"Rail-to-Rail Input": text}))
    assert got.get("rail_to_rail_input") is value


def test_a_split_supply_of_one_value_counts_from_rail_to_rail():
    for text, volts in (("±5V", 10), ("5V", 5)):
        got = extract_fields("comparator", _part("A", **{"Voltage - Supply": text}))
        assert [q.value for q in got["supply_voltage_v"]] == [volts, volts]


@pytest.mark.parametrize(("key", "text", "mm"), [
    ("Size / Dimension", "0.157 x 0.157 x 0.083 inch", None),
    ("Size / Dimension", '0.236" (6.00mm)', None),
    ("Size / Dimension", "4.0mm x 4.0mm x 2.1mm", 2.1),
    ("Height - Seated (Max)", '0.083" (2.10mm)', 2.1)])
def test_a_height_is_in_mm_and_is_no_diameter(key, text, mm):
    got = extract_fields("inductor", _part("A", **{key: text})).get("height")
    assert (got and got.value) == mm


@pytest.mark.parametrize(("text", "area"), [
    ("4040 (1010 Metric)", None), ("4030 (1075 Metric)", None), ("1008 (2520 Metric)", 5.0),
    ("2824 (7260 Metric)", 43.2)])
def test_a_metric_code_that_its_inch_code_denies_is_no_size(text, area):
    assert package_size(text).area == area


# -- values with two sides, two figures or two spellings ------------------------------

@pytest.mark.parametrize(("supply", "per", "total"), [
    ("60µA (per channel)", 60, None), ("60µA (Per Amplifier)", 60, None), ("60µA/Ch", 60, None),
    ("60µA per channel", 60, None), ("60µA (x4 Channels)", 60, 240), ("60µA (x4)", 60, 240),
    ("60µA (x1 Channels)", 60, 60), ("60µA", None, 60), ("60µA (Typ)", None, 60),
    ("60µA (both)", None, None)])
@pytest.mark.parametrize("cls", ["opamp", "comparator"])
def test_a_supply_current_without_a_channel_count_is_read(cls, supply, per, total):
    [key] = next(s.attributes for s in CLASS_ATTRIBUTE_MAPS[cls]["fields"]
                 if s.field == "quiescent_current")[:1]
    got = extract_fields(cls, _part("A", **{key: supply}))
    for field, want in (("quiescent_current_per_channel", per), ("quiescent_current", total)):
        q = got.get(field)
        assert (q and round(q.value * 1e6, 6)) == want, field


def _two_vendors(first: str, second: str) -> dict:
    names = ("digikey", "mouser")
    return {**_amp("A", "1mA (per channel)", first), "parameter_conflicts": [
        {"parameter": "Number of Circuits", "values": [
            {"source": s, "value": v} for s, v in zip(names, (first, second), strict=True)]}]}


def test_vendors_that_count_channels_differently_do_not_decide_by_their_order():
    con = _spec("opamp", ("quiescent_current", "<=", 3, "mA"))
    tables = [[], [_table("A", _row("quiescent_current_per_channel", 1, "max", "mA"))]]
    for tab in tables:
        for pair in (("2", "4"), ("4", "2")):
            assert _status(triage_parts(con, [_two_vendors(*pair)],
                                        electrical_characteristics=tab)) == {"A": "fails"}
    # and one channel's share of a total is counted with the fewest
    con = _spec("opamp", ("quiescent_current_per_channel", "<=", 1.5, "mA"))
    tab = [_table("A", _row("quiescent_current", 4, "max", "mA", conditions="all amplifiers"))]
    for pair in (("2", "4"), ("4", "2")):
        part = {**_two_vendors(*pair)}
        part["parameters"] = {k: v for k, v in part["parameters"].items() if "Supply" not in k}
        assert _status(triage_parts(con, [part], electrical_characteristics=tab)) == {
            "A": "fails"}


@pytest.mark.parametrize("field", [
    "input_offset_voltage", "input_bias_current", "input_offset_current",
    "output_voltage_accuracy", "tolerance", "temperature_drift"])
def test_an_error_given_only_as_a_negative_minimum_is_that_large(field):
    assert magnitude(field, -5, None, None) == (None, None, 5)
    assert magnitude(field, -5, 1, None) == (None, 1, 5)


def test_an_offset_of_minus_5_mv_at_worst_fails_a_2_mv_limit():
    res = triage_parts(_spec("opamp", ("input_offset_voltage", "<=", 2, "mV")), [_part("A")],
                       electrical_characteristics=[
                           _table("A", _row("input_offset_voltage", -5, "min", "mV", typ=1))])
    assert _status(res) == {"A": "fails"}


@pytest.mark.parametrize(("cls", "low", "high", "want", "status"), [
    ("ldo", -10, 10, 5, "meets"), ("ldo", -10, 20, 15, "fails"), ("ldo", 0, 3000, 2000, "meets"),
    ("ldo", -20, -5, 5, "meets"),
    # an amplifier's MAX is no guaranteed minimum, whatever its sign
    ("opamp", -30, 30, 20, "marginal")])
def test_an_output_that_sources_and_sinks_is_compared_by_size(cls, low, high, want, status):
    row = {**_row("output_current", low, "min", "mA"), "max": high}
    res = triage_parts(_spec(cls, ("output_current", ">=", want, "mA")), [_part("A")],
                       electrical_characteristics=[_table("A", row)])
    assert _status(res) == {"A": status}


@pytest.mark.parametrize(("want", "status"), [(3, "meets"), (5, "marginal"), (8, "fails")])
@pytest.mark.parametrize("listed", [True, False])
def test_a_gate_rating_that_is_enough_on_one_side_is_marginal(want, status, listed):
    part = _part("A", **({"Vgs (Max)": "+6V, -4V"} if listed else {}))
    row = {**_row("gate_source_voltage_max", -4, "min", "V"), "max": 6}
    res = triage_parts(_spec("mosfet", ("gate_source_voltage_max", ">=", want, "V")), [part],
                       electrical_characteristics=None if listed else [_table("A", row)])
    assert _status(res) == {"A": status}
    if status == "marginal":
        [chk] = res["ranked"][0]["evaluation"]["checks"]
        assert "4 V" in chk["note"] and "6 V" in chk["note"]


@pytest.mark.parametrize(("raw", "want"), [
    ("Open Drain", "Open-Drain"), ("Open-Drain", "open drain"), ("Push-Pull", "Push Pull"),
    ("CMOS, Open Collector", "Open-Collector")])
def test_a_hyphen_is_no_difference(raw, want):
    part = _part("A", **{"Output Type": raw})
    res = triage_parts(_spec("comparator", ("output_type", "enum", [want], None)), [part])
    assert _status(res) == {"A": "meets"}


def test_an_alternate_spelt_with_a_hyphen_is_the_same():
    parts = [_part(m, **{"Output Type": t}) for m, t in (("O", "Open Drain"), ("A", "Open-Drain"))]
    [alt] = find_alternates(parts[0], parts[1:], part_class="comparator")["alternates"]
    assert alt["parameters"]["status"] == "meets"


@pytest.mark.parametrize(("raw", "want", "status"), [
    ("100kHz ~ 2.2MHz", 500, "meets"), ("100kHz ~ 2.2MHz", 3000, "fails"),
    ("500kHz", 500, "meets"), ("2.2MHz", 500, "fails")])
@pytest.mark.parametrize("cls", ["buck", "power_module"])
def test_a_switching_frequency_that_can_be_set_is_a_range(cls, raw, want, status):
    res = triage_parts(_spec(cls, ("switching_frequency", "==", want, "kHz")),
                       [_part("A", **{"Frequency - Switching": raw})])
    assert _status(res) == {"A": status}
    # nor is it told about a feedback network, or as a part fixed at another voltage
    assert "feedback" not in str(res["ranked"])
    low = triage_parts(_spec(cls, ("switching_frequency", "<=", 4, "MHz")),
                       [_part("A", **{"Frequency - Switching": raw})])
    assert "another voltage" not in str(low.get("warnings"))


@pytest.mark.parametrize(("cls", "key", "field"), [
    ("ldo", "Mounting Type", None), ("opamp", "Mounting Type", None),
    ("ldo", "Current - Output (Typ)", "output_current"), ("inductor", "Test Frequency", None),
    ("mcu", "EEPROM Size", None)])
def test_a_common_word_is_no_hint_either(cls, key, field):
    [row] = triage_parts({"part_class": cls}, [_part("A", **{key: "1"})])[
        "unrecognised_parameters"]
    assert row.get("nearest_field") == field


@pytest.mark.parametrize("text", [
    "PFM disabled", "PFM off", "pulse skipping inhibited", "PWM except burst mode"])
def test_a_light_load_mode_that_is_switched_off_is_not_offered(text):
    res = triage_parts(_spec("buck", ("light_load_mode", "==", "PFM", None)), [_part("A")],
                       electrical_characteristics=[_table("A", _row(
                           "light_load_mode", text, "text", ""))])
    assert _status(res) == {"A": "marginal"}


@pytest.mark.parametrize(("raw", "status"), [
    ("0.1W, 1/10W", "meets"), ("1/10W, 0.1W", "meets"), ("0.063W, 1/16W", "fails"),
    ("0.1W", "meets")])
def test_a_resistors_power_is_read_from_either_spelling(raw, status):
    res = triage_parts(_spec("resistor", ("power_rating", ">=", .1, "W")),
                       [_part("A", **{"Power (Watts)": raw})])
    assert _status(res) == {"A": status}


# -- a constraint without a unit ---------------------------------------------------------

@pytest.mark.parametrize(("cls", "field", "value"), [
    ("ldo", "output_current", 300), ("ldo", "dropout_voltage", .3), ("mosfet", "rds_on", 10),
    ("buck", "switching_frequency", 500), ("inductor", "inductance", 2.2),
    ("resistor", "resistance", 10000), ("resistor", "power_rating", .1),
    ("mlcc", "capacitance", 1e-5), ("mlcc", "voltage_rating", 25)])
def test_a_bare_number_that_could_be_milli_or_kilo_is_refused(cls, field, value):
    res = triage_parts(_spec(cls, (field, ">=", value, None)), [_part("A")])
    assert not res["ok"] and "no unit" in res["error"] and field in res["error"]


def test_a_field_whose_name_says_the_unit_needs_none():
    part = _part("A", **{"Gain Bandwidth Product": "10MHz"})
    for value, status in ((5e6, "meets"), (20e6, "fails")):
        res = triage_parts(_spec("opamp", ("gain_bandwidth_hz", ">=", value, None)), [part])
        assert _status(res) == {"A": status}
    noise = [_table("A", _row("input_noise_density_nv_sqrthz", 7, "typ", "nV/√Hz"))]
    for value, status in ((10, "meets"), (5, "fails")):
        res = triage_parts(_spec("opamp", ("input_noise_density_nv_sqrthz", "<=", value, None)),
                           [_part("A")], electrical_characteristics=noise)
        assert _status(res) == {"A": status}


#: Numbers with one usual unit or none, by class field; a new field must be put here,
#: get a unit in ``triage_model``, or say it in its name.
_ONE_UNIT = {"bits", "gpio", "number_of_channels"}


def test_every_listed_number_is_refused_without_its_unit_or_needs_none():
    numeric = {f.field for c in CLASS_ATTRIBUTE_MAPS.values() for f in c["fields"]
               if f.parser not in ("text", "interface", "package", "flag", "rail_to_rail",
                                   "rail_to_rail_input")}
    for field in numeric - set(EC.QUANTITIES) - _ONE_UNIT:
        if not _UNIT_IN_NAME.search(field):
            with pytest.raises(ValueError, match="no unit"):
                Constraint(field, "==", 1)


def test_a_filter_without_a_unit_is_an_error():
    got = find_parts_all("10uF", part_class="mlcc", sources=[], filters=[
        {"field": "voltage_rating", "op": ">=", "value": 16}])
    assert got["ok"] is False and "no unit" in got["error"]


def test_a_tolerance_in_farads_is_not_compared_with_a_bare_number():
    res = triage_parts(_spec("mlcc", ("tolerance", "<=", 5, None)),
                       [_part("A", Tolerance="±0.25pF")])
    [chk] = [c for e in (*res["ranked"], *res["fails"]) for c in e["evaluation"]["checks"]]
    assert chk["status"] == "marginal" and "names no unit" in chk["note"]


@pytest.mark.parametrize("listed", ["I²C", "I2C", "SPI, I²C"])
@pytest.mark.parametrize("wanted", ["I²C", "I2C", "i²c"])
def test_a_superscript_is_no_difference(listed, wanted):
    parts = [_part("A", **{"Data Interface": listed}), _part("B", **{"Data Interface": "SPI"})]
    for op, value in (("==", wanted), ("enum", [wanted, "Parallel"])):
        res = triage_parts(_spec("adc", ("interface", op, value, None)), parts)
        assert _status(res) == {"A": "meets", "B": "fails"}


@pytest.mark.parametrize(("listed", "status"), [
    ("200kHz ~ 2.5MHz", "unknown"), ("100kHz ~ 1MHz", "unknown"), ("80kHz ~ 3MHz", "meets"),
    ("100kHz ~ 2.5MHz", "meets"), ("3MHz ~ 6MHz", "fails"), ("20kHz ~ 90kHz", "fails"),
    ("500kHz", "unknown")])
def test_a_second_source_with_another_settable_range_is_not_ruled_out(listed, status):
    """The original's range says what a board can set, not where this one runs."""
    key = "Frequency - Switching"
    got = find_alternates(_part("A", **{key: "100kHz ~ 2.5MHz"}), [_part("B", **{key: listed})],
                          part_class="buck")
    [row] = got["alternates"]
    [chk] = row["parameters"]["checks"]
    assert chk["status"] == status
    assert (row["class"] == "no") is (status == "fails")
    assert ("is not known" in chk.get("note", "")) is (status == "unknown" and "~" in listed)
