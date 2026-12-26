"""#713: a weighted ranking that no third part can turn, a ceramic capacitor held to the
voltage across it, and what an op-amp's datasheet says of its stability, gain and drift.

Every part here is invented; no distributor was asked."""
from __future__ import annotations

import itertools
import random

import pytest
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.extraction.electrical_characteristics_extractor import SYSTEM_PROMPT
from silkrein.parts.footprints import triage_scales as scales
from silkrein.parts.footprints.alternates import find_alternates
from silkrein.parts.footprints.triage import parse_quantity, triage_parts
from silkrein.parts.footprints.triage_bias import keeps_capacitance


def _listing(mpn: str, params: dict, price: float = 1.0, stock: int = 1000, **own) -> dict:
    return {"mpn": mpn, "unit_price": price, "currency": "USD", "quantity_available": stock,
            "product_status": "Active", "parameters": params, **own}


def _amp(mpn: str, offset: str | None = "1mV", iq: str | None = "1mA", gbw: str = "10MHz",
         **kw) -> dict:
    params = {"Voltage - Input Offset": offset, "Current - Supply": iq,
              "Gain Bandwidth Product": gbw}
    return _listing(mpn, {k: v for k, v in params.items() if v}, **kw)


def _order(res: dict) -> list[str]:
    assert res["ok"], res
    return [r["candidate"]["mpn"] for r in res["ranked"]]


def _score(res: dict, mpn: str) -> float:
    return next(r["score"] for r in res["ranked"] if r["candidate"]["mpn"] == mpn)


def _entry(res: dict, mpn: str) -> dict:
    return next(e for k in ("meets", "marginal", "fails") for e in res[k]
                if e["candidate"]["mpn"] == mpn)


def _status(res: dict) -> dict[str, str]:
    return {r["candidate"]["mpn"]: k for k in ("meets", "marginal", "fails") for r in res[k]}


# -- the weighted ranking -------------------------------------------------------

EVEN = {"input_offset_voltage": 1, "quiescent_current": 1}
A, B = _amp("A", "10µV", "1mA"), _amp("B", "100µV", "20µA")


def _weighted(parts: list[dict], weights: dict = EVEN, **spec) -> dict:
    return triage_parts({"part_class": "opamp", **spec}, parts, ranking="weighted",
                        weights=weights)


@pytest.mark.parametrize("third", [
    _amp("C", "5mV", "1mA"), _amp("C", "100µV", "20mA"), _amp("C", "10mV", "20mA")])
def test_a_dominated_part_changes_neither_the_order_nor_a_score(third):
    """A and B tied at 0.5 each; a third with 5 mV made B win 0.991 to 0.5, one with
    20 mA made A win 0.976 to 0.5."""
    alone, with_it = _weighted([A, B]), _weighted([A, B, third])
    # B has 10 times the offset and a 50th of the current
    assert _order(alone) == ["B", "A"]
    assert _order(with_it) == ["B", "A", "C"]
    for mpn in "AB":
        assert _score(with_it, mpn) == _score(alone, mpn)


def test_no_third_part_turns_the_order_of_two():
    """Parts that are better at something move every score, by the same factor."""
    rng = random.Random(713)
    weights = {"input_offset_voltage": 2, "quiescent_current": 1, "gain_bandwidth_hz": 0.5,
               "price": 1, "stock": 0.5}

    def part(mpn: str) -> dict:
        return _amp(mpn, f"{10 ** rng.uniform(-1, 4):.3f}µV", f"{10 ** rng.uniform(0, 4):.3f}µA",
                    f"{10 ** rng.uniform(-1, 3):.3f}MHz", price=round(rng.uniform(.1, 9), 2),
                    stock=rng.randrange(1, 10 ** 6))

    parts = [part(f"P{i:02d}") for i in range(14)]
    whole = _order(_weighted(parts, weights))
    for pair in itertools.combinations(parts, 2):
        two = _order(_weighted(list(pair), weights))
        assert two == [m for m in whole if m in two]


def test_a_requirement_does_not_bring_the_list_back_in():
    cons = [{"field": "input_offset_voltage", "op": "<=", "value": 10, "unit": "mV"},
            {"field": "quiescent_current", "op": "<=", "value": 30, "unit": "mA"}]
    for third in ([], [_amp("C", "5mV", "1mA")], [_amp("C", "100µV", "20mA")]):
        assert _order(_weighted([A, B, *third], constraints=cons))[:2] == ["B", "A"]


def test_a_missing_value_is_never_better_than_a_present_one():
    parts = [_amp("NONE", None, "20µA"), _amp("GOOD", "1µV", "20µA"), _amp("BAD", "10mV", "20µA")]
    res = _weighted(parts, {"input_offset_voltage": 1})
    scored = {r["candidate"]["mpn"]: r["attributes"]["input_offset_voltage"]["score"]
              for r in res["ranked"]}
    assert scored == {"GOOD": 1.0, "BAD": 1e-4, "NONE": 1e-4}     # 10,000 times worse
    # a small weight keeps a missing value a small matter
    res = _weighted([_amp("NONE", None, "20µA"), _amp("GOOD", "1µV", "1mA")],
                    {"input_offset_voltage": 0.1, "quiescent_current": 1})
    assert _order(res) == ["NONE", "GOOD"]


def test_the_result_says_how_it_scored():
    res = _weighted([A, B])
    meta = res["ranking"]
    assert meta["score"] == "weighted geometric mean of the attribute scores"
    assert "ten times worse scores 0.1" in meta["attributes"][0]["scale"]["method"]
    assert res["ranked"][0]["why_over_next"] == (
        "score 0.316 vs 0.141 over A; largest gains: quiescent_current x7.07")


def _level(field: str, text: str, higher: bool) -> float:
    return scales.level(field, parse_quantity(text), higher=higher)


def test_each_kind_of_value_has_its_own_scale():
    def factor(field, better, worse, higher=True):
        return 10 ** (_level(field, better, higher) - _level(field, worse, higher))

    assert factor("input_offset_voltage", "10µV", "1mV", higher=False) == pytest.approx(100)
    assert factor("cmrr_db", "120 dB", "100 dB") == pytest.approx(10)
    assert factor("tx_power_dbm", "10 dBm", "0 dBm") == pytest.approx(10)
    assert factor("junction_margin", "5 °C", "-5 °C") == pytest.approx(2)
    assert factor("efficiency_pct", "95 %", "90 %") == pytest.approx(2)
    assert factor("input_headroom_high", "-0.1 V", "0.9 V", higher=False) == pytest.approx(10)
    assert factor("input_voltage_max", "-40 V", "-20 V", higher=False) == pytest.approx(2)
    assert scales.stock_level(1000) - scales.stock_level(100) == pytest.approx(.30103, abs=1e-5)


def test_zero_has_no_ratio_and_breaks_nothing():
    parts = [_amp("FREE", price=0.0), _amp("CHEAP", price=0.1), _amp("DEAR", price=1.0)]
    res = _weighted(parts, {"price": 1})
    assert {m: _score(res, m) for m in _order(res)} == {"CHEAP": 1.0, "FREE": 1.0, "DEAR": 0.1}
    res = _weighted([_amp("SOME", stock=10), _amp("NONE", stock=0)], {"stock": 1})
    assert _order(res) == ["SOME", "NONE"]


# -- a ceramic capacitor under its working voltage ------------------------------

def _cap(mpn: str, volts: str = "6.3V", dielectric: str | None = "X5R",
         package: str = "0402 (1005 Metric)", value: str = "10µF", **own) -> dict:
    params = {"Capacitance": value, "Voltage - Rated": volts, "Package / Case": package,
              "Temperature Coefficient": dielectric}
    return _listing(mpn, {k: v for k, v in params.items() if v}, **own)


def _caps(parts: list[dict], op: str = ">=", value=10, *, rail: dict | None = None, **kw) -> dict:
    point = {"supply": {"value": 5, "unit": "V"}} if rail is None else rail
    return triage_parts({
        "part_class": "mlcc", "package_ceiling": "0805",
        "constraints": [{"field": "capacitance", "op": op, "value": value, "unit": "uF"}],
        **({"operating_point": point} if point else {})}, parts, **kw)


CURVE = {"dc_bias_curve": {"unit": "V", "points": [[0, 1.0], [4, 0.5], [6, 0.3]]}}


def _left(uf: float, at: float = 5) -> dict:
    return {"effective_capacitance": {"value": uf, "unit": "uF", "at": {"value": at, "unit": "V"}}}


def test_a_class_two_capacitor_is_not_shown_at_its_working_voltage():
    """10 uF / 6.3 V / X5R / 0402 at 5 V met ">= 10 uF" and ranked first."""
    res = _caps([_cap("SMALL")])
    chk = _entry(res, "SMALL")["evaluation"]["checks"][0]
    assert (res["selection_ok"], chk["status"]) == (False, "marginal")
    assert "X5R loses capacitance under a DC voltage" in chk["note"]
    assert "5 V across it, 79% of its 6.3 V rating" in chk["note"]
    assert any(w.startswith("the capacitance at 5 V is not known for SMALL") for w in
               res["warnings"])
    assert not any("is not compared" in w for w in res["warnings"])


@pytest.mark.parametrize("rail", [
    {"input_voltage": {"value": 5, "unit": "V"}}, {"output_voltage": {"value": 5, "unit": "V"}},
    {"supply": {"min": 4.5, "max": 5, "unit": "V"}}, {"supply": {"value": -5, "unit": "V"}},
    {"input_voltage": {"value": 5, "unit": "V"}, "output_voltage": {"value": 1, "unit": "V"}}])
def test_any_stated_rail_is_the_voltage_across_it(rail):
    (row,) = _caps([_cap("C")], rail=rail)["marginal"]
    assert "the project has 5 V across it" in row["evaluation"]["checks"][0]["note"]


@pytest.mark.parametrize(("nominal", "own", "status", "actual"), [
    ("10µF", CURVE, "fails", "4e-06 F"),                    # between 4 V and 6 V
    ("22µF", _left(10.5), "meets", "1.05e-05 F"),
    ("22µF", _left(10.5, 6), "meets", "1.05e-05 F"),        # it has more at 5 V
    ("10µF", _left(4.2), "fails", "4.2e-06 F"),
    ("10µF", _left(9.5), "marginal", "9.5e-06 F"),          # within the 10 % band
    ("22µF", _left(10.5, 3), "marginal", "2.2e-05 F"),      # says nothing of 5 V
])
def test_the_records_own_figures_decide(nominal, own, status, actual):
    chk = _entry(_caps([_cap("C", value=nominal, **own)]), "C")["evaluation"]["checks"][0]
    assert (chk["status"], chk["actual"]) == (status, actual)


def test_a_part_that_is_shown_ranks_first_and_on_what_is_left():
    parts = [_cap("OPEN", package="0201 (0603 Metric)", value="47µF"),
             _cap("LESS", value="22µF", **_left(11)), _cap("MORE", value="22µF", **_left(15))]
    res = triage_parts({
        "part_class": "mlcc", "priorities": ["capacitance"],
        "operating_point": {"supply": {"value": 5, "unit": "V"}},
        "constraints": [{"field": "capacitance", "op": ">=", "value": 10, "unit": "uF"}]}, parts)
    assert _order(res) == ["MORE", "LESS", "OPEN"]
    assert res["selection_ok"] is True


@pytest.mark.parametrize("dielectric", ["C0G, NP0", "NP0", "U2J"])
def test_a_class_one_capacitor_keeps_its_value(dielectric):
    res = _caps([_cap("C", dielectric=dielectric)])
    assert _status(res) == {"C": "meets"}
    assert not any("capacitance" in w for w in res.get("warnings", []))


def test_which_dielectrics_are_known():
    assert [keeps_capacitance(d) for d in ("X7R", "Y5V", "X6S", "C0G, NP0", "SL", None)] == [
        False, False, False, True, None, None]


def test_an_unknown_dielectric_is_not_shown_either():
    note = _entry(_caps([_cap("C", dielectric=None)]), "C")["evaluation"]["checks"][0]["note"]
    assert note.startswith("no dielectric is given, and most ceramics lose")


def test_only_what_bias_can_break_is_held_to_it():
    assert _status(_caps([_cap("C")], "<=")) == {"C": "meets"}      # it only gets less
    assert _status(_caps([_cap("C")], "==")) == {"C": "marginal"}
    # the nominal part is the one asked for, so a loss does not rule it out
    assert _status(_caps([_cap("C", **_left(4.2))], "==")) == {"C": "marginal"}
    assert _status(_caps([_cap("C", **_left(9))], "range", [8, 12])) == {"C": "meets"}
    assert _status(_caps([_cap("C", value="4.7µF")])) == {"C": "fails"}


def test_without_a_working_voltage_the_check_stands_and_a_warning_says_so():
    res = _caps([_cap("C"), _cap("N", dielectric="NP0")], rail={})
    assert _status(res) == {"C": "meets", "N": "meets"}
    assert [w for w in res["warnings"] if "0 V for C:" in w]


def test_a_rating_below_the_working_voltage_is_named():
    res = _caps([_cap("LOW", "4V"), _cap("HIGH", "10V")])
    assert [w for w in res["warnings"] if "does not cover" in w] == [
        ("LOW does not cover the operating point: voltage_rating is 4 V, the project's supply "
         "is 5 V")]


@pytest.mark.parametrize("bad", [
    {"effective_capacitance": "4uF"}, {"dc_bias_curve": {"unit": "V", "points": [[0, 100]]}}])
def test_a_record_that_cannot_be_read_is_unknown_and_says_why(bad):
    chk = _entry(_caps([_cap("C", **bad)]), "C")["evaluation"]["checks"][0]
    assert chk["status"] == "marginal"
    assert f"C: {next(iter(bad))}" in chk["note"]


def test_an_alternate_is_held_to_the_same_voltage():
    spec = {"part_class": "mlcc", "operating_point": {"supply": {"value": 5, "unit": "V"}},
            "constraints": [{"field": "capacitance", "op": ">=", "value": 10, "unit": "uF"}]}
    out = find_alternates(_cap("OLD"), [_cap("NEW"), _cap("SURE", value="22µF", **_left(12))],
                          part_class="mlcc", requirement=spec)
    assert {a["mpn"]: a["parameters"]["status"] for a in out["alternates"]} == {
        "NEW": "marginal", "SURE": "meets"}


# -- an op-amp's stability, gain, drift and current noise -----------------------

def _row(quantity: str, value: float, unit: str, col: str = "typ", conditions: str = "VS = 5 V",
         **kw) -> dict:
    return {"quantity": quantity, "parameter": quantity, col: value, "unit": unit,
            "conditions": conditions, "page": 5, **kw}


def _table(mpn: str, *rows: dict) -> dict:
    return {"format": EC.EC_FORMAT, "mpn": mpn, "parameters": list(rows)}


def _buffer(parts: list[dict], tables: list | None = None, gain=1, **spec) -> dict:
    point = {} if gain is None else {"operating_point": {"closed_loop_gain": (
        gain if isinstance(gain, dict) else {"value": gain})}}
    return triage_parts({"part_class": "opamp", "priorities": ["gain_bandwidth_hz"], **point,
                         **spec}, parts, electrical_characteristics=tables)


FAST, SAFE = _amp("FAST", gbw="50MHz"), _amp("SAFE", gbw="10MHz")
STABLE = [_table("FAST", _row("min_stable_gain", 5, "V/V", "min")),
          _table("SAFE", _row("min_stable_gain", 1, "", "min"))]


def test_a_decompensated_part_is_no_buffer():
    """It ranked first on bandwidth."""
    res = _buffer([FAST, SAFE], STABLE)
    assert _order(res) == ["SAFE"]
    (chk,) = _entry(res, "FAST")["evaluation"]["violations"]
    assert chk["field"] == "min_stable_gain"
    assert "stable from a gain of 5, the project's noise gain is 1" in chk["note"]


def test_an_unknown_smallest_stable_gain_is_marginal():
    res = _buffer([FAST, SAFE], STABLE[1:])
    assert _status(res) == {"SAFE": "meets", "FAST": "marginal"}
    assert _order(res) == ["SAFE", "FAST"]
    assert "unity-gain stable" in _entry(res, "FAST")["evaluation"]["checks"][-1]["note"]
    # and with no table at all
    assert _status(_buffer([FAST])) == {"FAST": "marginal"}


@pytest.mark.parametrize(("gain", "fast"), [
    (1, "fails"), (5, "meets"), (4.9, "fails"), (-1, "fails"), (-4, "meets"), (-3.9, "fails"),
    ({"min": 1, "max": 100}, "fails"), ({"min": 10, "max": 100, "unit": "V/V"}, "meets"),
    ({"min": -10, "max": -4}, "meets"), ({"min": -10, "max": -1}, "fails")])
def test_the_noise_gain_is_what_counts(gain, fast):
    """An inverting stage of -4 has a noise gain of 5; of a range the lowest counts."""
    assert _status(_buffer([FAST, SAFE], STABLE, gain)) == {"SAFE": "meets", "FAST": fast}


@pytest.mark.parametrize("bad", [
    {"value": 0}, {"value": 0.5}, {"min": -1, "max": 1}, {"min": 1}, {"value": "1"},
    {"value": 20, "unit": "dB"}, {"value": 1, "tolerance_pct": 5}, {"min": 10, "max": 1}, {}])
def test_a_gain_that_means_nothing_is_refused(bad):
    res = _buffer([FAST], gain=bad)
    assert res["ok"] is False
    assert "closed_loop_gain" in res["error"]


def test_a_part_known_to_need_gain_is_named_when_no_gain_is_stated():
    res = _buffer([FAST, SAFE], STABLE, None)
    assert _order(res) == ["FAST", "SAFE"]
    assert "not stable at every gain: FAST (from 5); state operating_point.closed_loop_gain" in \
        res["warnings"]


def test_a_gain_stated_for_another_class_is_named():
    res = triage_parts({"part_class": "ldo", "operating_point": {
        "closed_loop_gain": {"value": 1}}}, [_listing("L", {})])
    assert any("closed_loop_gain is not compared" in w for w in res["warnings"])


FIELDS = {  # field: (column, good, bad, unit, op, limit)
    "open_loop_gain_db": ("min", 120, 80, "dB", ">=", 100),
    "phase_margin": ("typ", 60, 30, "°", ">=", 45),
    "input_offset_drift": ("max", 0.5, 20, "µV/°C", "<=", 1),
    "input_current_noise_density": ("typ", 5, 900, "fA/√Hz", "<=", 10),
    "min_stable_gain": ("min", 1, 10, "V/V", "<=", 1)}


@pytest.mark.parametrize("field", FIELDS)
def test_each_new_quantity_is_a_constraint_and_a_priority(field):
    col, good, bad, unit, op, limit = FIELDS[field]
    tables = [_table(mpn, _row(field, v, unit, col)) for mpn, v in (("GOOD", good), ("BAD", bad))]
    con = {"field": field, "op": op, "value": limit, "unit": unit}
    parts = [_amp("BAD"), _amp("GOOD")]
    res = _buffer(parts, tables, None, constraints=[con])
    assert _status(res) == {"GOOD": "meets", "BAD": "fails"}
    for mode in ("lexicographic", "weighted", "pareto"):
        res = triage_parts({"part_class": "opamp", "priorities": [field]}, parts,
                           electrical_characteristics=tables, ranking=mode)
        assert _order(res)[0] == "GOOD", mode
    # without a table the refusal says that only one gives it, and it is in the vocabulary
    res = _buffer(parts, None, None, constraints=[con])
    assert f"Only a datasheet table gives {field}" in res["error"]
    assert field in res["vocabulary"]["datasheet_fields"]


def test_a_drift_without_its_unit_is_refused():
    """5 for 5 uV/degC would pass every part."""
    res = _buffer([FAST], [], None, constraints=[
        {"field": "input_offset_drift", "op": "<=", "value": 5}])
    assert "has no unit" in res["error"]


@pytest.mark.parametrize(("name", "meant"), [
    ("open_loop_gain", "open_loop_gain_db"), ("offset_drift", "input_offset_drift"),
    ("unity_gain_stable", "min_stable_gain")])
def test_a_near_name_leads_to_the_field(name, meant):
    res = _buffer([FAST], [], None, constraints=[{"field": name, "op": ">=", "value": 1}])
    assert res["did_you_mean"] == {name: meant}
    res = triage_parts({"part_class": "opamp", "priorities": [name]}, [FAST],
                       electrical_characteristics=[])
    assert res["did_you_mean"] == {name: meant}


def test_a_drift_row_with_its_key_still_adds_to_the_offset():
    """#678's remark read rows that had no key."""
    at = "VS = 5 V, TA = 25 °C"
    spec = {"operating_point": {"supply": {"value": 5, "unit": "V"},
                                "ambient": {"min": 25, "max": 85, "unit": "C"}},
            "constraints": [{"field": "input_offset_voltage", "op": "<=", "value": 1,
                             "unit": "mV"}]}
    notes = [_buffer([SAFE], [_table(
        "SAFE", _row("input_offset_voltage", 0.1, "mV", "max", at),
        {**_row("input_offset_drift", 2, "µV/°C", "max", "TA = -40 to 125 °C"),
         "quantity": key, "parameter": "Input offset voltage drift"})], None, **spec)[
            "marginal"][0]["evaluation"]["checks"][0]["note"]
        for key in ("input_offset_drift", None)]
    assert "adds up to 120 µV over 60 °C" in notes[0]
    assert notes[0] == notes[1]


def test_current_noise_is_held_to_its_frequency():
    con = {"field": "input_current_noise_density", "op": "<=", "value": 10, "unit": "fA/√Hz"}
    row = _row("input_current_noise_density", 5, "fA/√Hz", conditions="f = 1 kHz")
    for hertz, status in ((1, "meets"), (10, "marginal")):
        res = _buffer([SAFE], [_table("SAFE", row)], None, constraints=[con], operating_point={
            "frequency": {"value": hertz, "unit": "kHz"}})
        assert _status(res) == {"SAFE": status}


def test_the_extraction_asks_for_them():
    for field in FIELDS:
        assert f"- {field}: " in SYSTEM_PROMPT
        assert field in EC.row_schema()["quantities"]
    assert "open-loop gain in V/mV, is null" in SYSTEM_PROMPT.replace("\n", " ")
