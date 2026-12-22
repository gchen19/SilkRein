"""#590 — triage compares values at the project's operating point.

The op-amp rows are TI's for the TLV9062 (SBOS839, Electrical Characteristics):
CMRR and offset, the quantities it states at more than one condition."""
from __future__ import annotations

import itertools

import pytest
from silkroute.parts.footprints import triage_conditions as TC
from silkroute.parts.footprints.alternates import find_alternates

from kicad_mcp.footprints.triage import PartRequirement, triage_parts

RANKINGS = ("lexicographic", "weighted", "pareto")


def _ti(text):
    """``text`` as TI prints it: its minus signs and ranges are en dashes."""
    return text.replace("-", "\u2013")


def _row(quantity, unit, cond, **bounds):
    return {"quantity": quantity, "parameter": quantity, "unit": unit,
            "conditions": _ti(cond), "page": 13, **bounds}


TLV9062 = [
    _row("cmrr_db", "dB", "VS = 5.5V, (V-) - 0.1V < VCM < (V+) - 1.4V, TA = -40°C to 125°C",
         min=80, typ=103),
    _row("cmrr_db", "dB", "VS = 5.5V, VCM = -0.1V to 5.6V, TA = -40°C to 125°C", min=57, typ=87),
    _row("cmrr_db", "dB", "VS = 1.8V, (V-) - 0.1V < VCM < (V+) - 1.4V, TA = -40°C to 125°C",
         typ=88),
    _row("cmrr_db", "dB", "VS = 1.8V, VCM = -0.1V to 1.9V, TA = -40°C to 125°C", typ=81),
    _row("input_offset_voltage", "mV", "VS = 5V, TA = 25°C", typ=.3, max=1.6),
    _row("input_offset_voltage", "mV", "VS = 5V, TA = -40°C to 125°C", max=2),
    _row("input_noise_density_nv_sqrthz", "nV/√Hz", "VS = 5V, f = 10kHz", typ=10),
    _row("input_noise_density_nv_sqrthz", "nV/√Hz", "VS = 5V, f = 1kHz", typ=16),
    _row("gain_bandwidth_hz", "MHz", "VS = 5V, G = +1", typ=10),
    _row("slew_rate_v_per_us", "V/us", "VS = 5V, G = +1", typ=6.5),
    _row("quiescent_current", "uA", "VS = 5.5V, IO = 0mA, TA = 25°C", typ=538, max=750),
    _row("quiescent_current", "uA", "VS = 5.5V, IO = 0mA, TA = -40°C to 125°C", max=800),
]


def _table(rows, mpn="TLV9062", **extra):
    return {"format": "kicad_mcp.electrical_characteristics/1", "mpn": mpn, "reviewed": True,
            "parameters": list(rows), **extra}


def _v(value, unit, **kw):
    return {"value": value, "unit": unit, **kw}


def _span(low, high, unit):
    return {"min": low, "max": high, "unit": unit}


def _entries(res):
    assert res["ok"], res
    return {e["candidate"]["mpn"]: e for k in ("meets", "marginal", "fails") for e in res[k]}


def _judge(rows, field, op, value, unit, *, point=None, listing=None, part_class="opamp"):
    spec = {"part_class": part_class,
            "constraints": [{"field": field, "op": op, "value": value, "unit": unit}],
            **({"operating_point": point} if point else {})}
    res = triage_parts(spec, [{"mpn": "TLV9062", "parameters": listing or {}}],
                       electrical_characteristics=[_table(rows)])
    [e] = _entries(res).values()
    return e["evaluation"]["checks"][0], e["field_sources"].get(field)


def _every_order(rows, *args, **kw):
    """The one answer for the rows in any order."""
    first, *rest = [_judge(p, *args, **kw) for p in itertools.permutations(rows)]
    assert all(x == first for x in rest)
    return first


# -- the row that covers the operating point ------------------------------------

AT_1V8, AT_5V = ({"supply": _v(v, "V")} for v in (1.8, 5.5))
GBW = [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", typ=12),
       _row("gain_bandwidth_hz", "MHz", "VS = 1.8 V", typ=1.5)]


@pytest.mark.parametrize(("point", "value", "status", "cond"), [
    (AT_1V8, "1.5e+06 Hz", "fails", "VS = 1.8 V"), ({"supply": _v(5, "V")}, "1.2e+07 Hz",
                                                    "meets", "VS = 5 V")])
def test_the_row_for_the_projects_supply_is_read_in_any_order(point, value, status, cond):
    chk, src = _every_order(GBW, "gain_bandwidth_hz", ">=", 3, "MHz", point=point)
    assert (chk["actual"], chk["status"]) == (value, status)
    assert f"at {cond} p.13" in chk["note"] and "disagree" not in chk["note"]
    assert src["operating_point"] == {"shown": True}
    assert [b["conditions"] for b in src["bounds"]] == [cond]


def test_the_tlv9062_cmrr_is_read_at_the_projects_supply_and_input_range():
    cmrr = TLV9062[:4]
    inputs = {"input_common_mode": _span(0, 1.8, "V")}
    chk, src = _every_order(cmrr, "cmrr_db", ">=", 80, "dB", point={**AT_1V8, **inputs})
    assert chk["actual"] == "81 dB" and src["operating_point"]["shown"]
    assert _ti("VCM = -0.1V to 1.9V") in chk["note"]
    # no distributor lists a typical CMRR for it to stand level with
    assert chk["status"] == "marginal" and "not a guaranteed min limit" in chk["note"]
    # at 5.5 V the guaranteed 57 dB of the full input range, not the 80 dB of a part of it
    chk, _ = _every_order(cmrr, "cmrr_db", ">=", 80, "dB",
                          point={**AT_5V, "input_common_mode": _span(0, 5.5, "V")})
    assert (chk["actual"], chk["status"]) == ("57 dB", "fails")


def test_a_value_given_only_elsewhere_is_marginal_and_says_so():
    chk, src = _judge(TLV9062, "gain_bandwidth_hz", ">=", 5, "MHz", point=AT_1V8)
    assert chk["status"] == "marginal"
    assert "given at 5 V, project is 1.8 V" in chk["note"]
    assert src["operating_point"] == {
        "shown": False, "why": ["supply: given at 5 V, project is 1.8 V"]}
    # nor does a miss turn into anything better
    assert _judge(TLV9062, "gain_bandwidth_hz", ">=", 50, "MHz",
                  point=AT_1V8)[0]["status"] == "fails"


@pytest.mark.parametrize(("cond", "status"), [
    ("VS = 1.8 V to 5.5 V", "meets"),               # the row says so itself
    ("VS = 2.7 V", "marginal"), ("VS = 5 V", "marginal"),   # neither lower nor higher
    ("G = +1", "marginal"),
])
def test_a_supply_is_covered_by_a_range_and_by_nothing_near(cond, status):
    rows = [_row("gain_bandwidth_hz", "MHz", cond, typ=10)]
    chk, _ = _judge(rows, "gain_bandwidth_hz", ">=", 5, "MHz", point={"supply": _v(3.3, "V")})
    assert chk["status"] == status
    if cond == "G = +1":
        assert "supply: not stated, project is 3.3 V" in chk["note"]


def test_a_tolerance_is_one_value_and_a_range_is_all_of_it():
    rows = [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", typ=10)]
    for point, status in ((_v(5, "V", tolerance_pct=5), "meets"),
                          (_v(5.2, "V", tolerance_pct=5), "meets"),
                          (_v(5.2, "V"), "marginal"), (_span(4.75, 5.25, "V"), "marginal")):
        assert _judge(rows, "gain_bandwidth_hz", ">=", 5, "MHz",
                      point={"supply": point})[0]["status"] == status


def test_the_structure_of_a_row_is_read_before_its_text():
    rows = [{**_row("gain_bandwidth_hz", "MHz", "low-voltage supply", typ=2),
             "measured_at": {"vs": {"min": 1800, "max": 1800, "unit": "mV"}}}, GBW[0]]
    chk, src = _every_order(rows, "gain_bandwidth_hz", ">=", 1, "MHz", point=AT_1V8)
    assert (chk["actual"], chk["status"]) == ("2e+06 Hz", "meets")
    assert src["bounds"][0]["measured_at"]["vs"]["max"] == 1800


def test_a_noise_figure_is_read_at_the_projects_frequency():
    noise = TLV9062[6:8]
    for khz, nv in ((1, 16), (10, 10)):
        chk, _ = _every_order(noise, "input_noise_density_nv_sqrthz", "<=", 20, "nV/√Hz",
                              point={"supply": _v(5, "V"), "frequency": _v(khz, "kHz")})
        assert (chk["actual"], chk["status"]) == (f"{nv / 1e9:g} V/sqrtHz", "meets")


def test_the_tps7a20_dropout_is_read_for_the_projects_output_voltage():
    # TI SBVS338, dropout at 300 mA by output voltage band
    bands = [("0.8 V ≤ VOUT < 1.0 V", 690), ("1.0 V ≤ VOUT < 1.2 V", 490),
             ("1.2 V ≤ VOUT < 1.5 V", 355), ("1.5 V ≤ VOUT < 2.5 V", 200),
             ("2.5 V ≤ VOUT < 5.5 V", 140)]
    rows = [_row("dropout_voltage", "mV", f"IOUT = 300 mA, {band}", max=mv) for band, mv in bands]
    for volts, limit in ((1.8, "0.2 V"), (3.3, "0.14 V"), (0.9, "0.69 V")):
        chk, _ = _every_order(rows, "dropout_voltage", "<=", 700, "mV", part_class="ldo", point={
            "output_voltage": _v(volts, "V"), "load_current": _v(300, "mA")})
        assert (chk["actual"], chk["status"]) == (limit, "meets")


@pytest.mark.parametrize("structured", [False, True])
def test_bands_that_meet_at_the_projects_value_are_told_apart(structured):
    """2.5 V is in "2.5 V ≤ VOUT" and not in "VOUT < 2.5 V", whose 200 mV was read. A
    structure cannot say "below", so its row's text decides for it too."""
    def rows(*bands):
        return [_row("dropout_voltage", "mV", f"IOUT = 300 mA, {low} V {a} VOUT {b} {high} V",
                     max=limit, **({"measured_at": {"vout": _span(low, high, "V")}}
                                   if structured else {}))
                for low, a, b, high, limit in bands]
    for bands, limit in (
            ([(1.5, "≤", "<", 2.5, 200), (2.5, "≤", "<", 5.5, 140)], "0.14 V"),
            ([(1.5, "<", "≤", 2.5, 200), (2.5, "<", "≤", 5.5, 140)], "0.2 V"),
            ([(1.5, "≤", "≤", 2.5, 200), (2.5, "≤", "≤", 5.5, 140)], "0.2 V")):
        for tolerance in ({}, {"tolerance_pct": 2}):
            chk, _ = _every_order(rows(*bands), "dropout_voltage", "<=", 700, "mV",
                                  part_class="ldo", point={
                "output_voltage": _v(2.5, "V", **tolerance), "load_current": _v(300, "mA")})
            assert chk["actual"] == limit


# -- temperature: decided only by a stated ambient (#462) -------------------------

def test_without_an_ambient_the_temperature_rows_are_judged_as_before():
    offset = TLV9062[4:6]
    before = _every_order(offset, "input_offset_voltage", "<=", 1.8, "mV")[0]
    assert (before["actual"], before["status"]) == ("0.002 V", "fails")
    chk, _ = _every_order(offset, "input_offset_voltage", "<=", 1.8, "mV",
                          point={"supply": _v(5, "V")})
    assert (chk["actual"], chk["status"]) == ("0.002 V", "fails")


def test_a_stated_ambient_picks_the_temperature_row():
    offset = TLV9062[4:6]
    for ambient, limit, status in ((_v(25, "C"), "0.0016 V", "meets"),
                                   (_span(-20, 70, "°C"), "0.002 V", "fails")):
        chk, _ = _every_order(offset, "input_offset_voltage", "<=", 1.8, "mV",
                              point={"supply": _v(5, "V"), "ambient": ambient})
        assert (chk["actual"], chk["status"]) == (limit, status)
    chk, _ = _judge(offset[:1], "input_offset_voltage", "<=", 1.8, "mV",
                    point={"supply": _v(5, "V"), "ambient": _span(-20, 70, "C")})
    assert chk["status"] == "marginal"
    assert "ambient: given at 25 °C, project is -20 °C to 70 °C" in chk["note"]


# -- distributor values and their "@" ---------------------------------------------

def _ldo(mpn, dropout, **extra):
    return {"mpn": mpn, "unit_price": 1.0, "parameters": {
        "Voltage Dropout (Max)": dropout, "Current - Output": "500mA"}, **extra}


NEEDS = {"part_class": "ldo", "constraints": [
    {"field": "output_current", "op": ">=", "value": 300, "unit": "mA"},
    {"field": "dropout_voltage", "op": "<=", "value": 300, "unit": "mV"}],
    "priorities": ["dropout_voltage"]}


@pytest.mark.parametrize("ranking", RANKINGS)
@pytest.mark.parametrize("constrained", [True, False])
def test_a_dropout_at_less_load_does_not_beat_one_at_the_load(ranking, constrained):
    spec = NEEDS if constrained else {**NEEDS, "constraints": NEEDS["constraints"][:1]}
    parts = [_ldo("LIGHT", "0.05V @ 10mA"), _ldo("LOADED", "0.2V @ 300mA")]
    for order in (parts, parts[::-1]):
        res = triage_parts(spec, order, ranking=ranking)
        assert [e["candidate"]["mpn"] for e in res["ranked"]] == ["LOADED", "LIGHT"]
        assert res["best"]["mpn"] == "LOADED"
        light = _entries(res)["LIGHT"]
        assert light["field_sources"]["dropout_voltage"]["conditions"] == "10mA"
        assert not light["field_sources"]["dropout_voltage"]["operating_point"]["shown"]
        if constrained:
            [chk] = light["evaluation"]["marginal_reasons"]
            assert "load: given at 0.01 A, project is 0.3 A" in chk["note"]


@pytest.mark.parametrize("ranking", RANKINGS)
def test_a_part_with_no_figure_goes_after_one_given_elsewhere(ranking):
    spec = {**NEEDS, "constraints": NEEDS["constraints"][:1]}
    none = {"mpn": "A-NONE", "unit_price": 1.0, "parameters": {"Current - Output": "500mA"}}
    parts = [none, _ldo("LIGHT", "0.05V @ 10mA")]
    res = triage_parts(spec, parts, ranking=ranking)
    assert res["best"]["mpn"] == "LIGHT"
    res = triage_parts(spec, [*parts, _ldo("LOADED", "0.2V @ 300mA")],
                       ranking=ranking)
    assert res["best"]["mpn"] == "LOADED"
    if ranking == "lexicographic":
        assert [e["candidate"]["mpn"] for e in res["ranked"]] == ["LOADED", "LIGHT", "A-NONE"]
        assert "not given at the operating point for LIGHT" in res["ranked"][0]["why_over_next"]


@pytest.mark.parametrize("ranking", RANKINGS)
def test_a_part_short_at_the_load_goes_before_one_shown_only_at_less(ranking):
    # 5 % over at the load, against a figure that is known to grow with it
    close = {**NEEDS["constraints"][1], "tolerance": 0.1}
    parts = [_ldo("LIGHT", "0.05V @ 10mA"), _ldo("LOADED", "0.315V @ 300mA")]
    res = triage_parts({**NEEDS, "constraints": [NEEDS["constraints"][0], close]}, parts,
                       ranking=ranking)
    assert res["best"]["mpn"] == "LOADED" and not res["selection_ok"]


@pytest.mark.parametrize(("raw", "status", "note"), [
    ("0.2V @ 300mA", "meets", "given at 300mA"), ("0.2V @ 500mA", "meets", "more than"),
    ("0.4V @ 300mA", "fails", "given at 300mA"),
    ("0.4V @ 500mA", "marginal", "more than the project's 0.3 A"),   # less at 300 mA
    ("0.2V", "meets", ""), ("0.2V @ light load", "meets", "given at light load")])
def test_a_dropout_is_a_limit_for_less_current_and_for_no_more(raw, status, note):
    [e] = _entries(triage_parts(NEEDS, [_ldo("X1", raw)])).values()
    chk = e["evaluation"]["checks"][1]
    assert chk["status"] == status and note in chk["note"]


def test_no_known_condition_is_said_when_the_project_states_a_load():
    spec = {**NEEDS, "operating_point": {"load_current": _v(300, "mA")}}
    [e] = _entries(triage_parts(spec, [_ldo("X1", "0.2V")])).values()
    chk = e["evaluation"]["checks"][1]
    assert (chk["status"], chk["note"]) == ("marginal", "load: not stated, project is 0.3 A")


def test_vendors_that_measured_at_different_loads_are_both_kept():
    vendors = [("digikey", "0.05V @ 10mA"), ("mouser", "0.2V @ 300mA"), ("lcsc", "0.2V")]
    seen = []
    for order in itertools.permutations(vendors):
        cand = _ldo("X1", order[0][1], parameter_conflicts=[
            {"parameter": "Voltage Dropout (Max)",
             "values": [{"source": s, "value": v} for s, v in order]}])
        [e] = _entries(triage_parts(NEEDS, [cand])).values()
        chk = e["evaluation"]["checks"][1]
        seen.append((chk["status"], chk["actual"], e["field_sources"]["dropout_voltage"]
                     ["operating_point"]["shown"]
                     if "operating_point" in e["field_sources"]["dropout_voltage"] else True))
    assert set(seen) == {("meets", "0.2 V", True)}


def test_the_condition_is_shown_when_nothing_is_compared():
    spec = {"part_class": "opamp", "constraints": [
        {"field": "input_noise_density_nv_sqrthz", "op": "<=", "value": 20, "unit": "nV/√Hz"}]}
    [e] = _entries(triage_parts(spec, [
        {"mpn": "X1", "parameters": {"Noise Density": "10 nV/√Hz @ 10kHz"}}])).values()
    assert e["evaluation"]["checks"][0]["note"] == "given at 10kHz"
    assert e["field_sources"]["input_noise_density_nv_sqrthz"] == {
        "source": "distributor", "conditions": "10kHz"}


# -- typicals, and the source that is read ----------------------------------------

@pytest.mark.parametrize("ranking", RANKINGS)
@pytest.mark.parametrize("point", [None, AT_1V8, {"supply": _v(5, "V")}])
def test_a_researched_part_does_not_lose_to_an_unresearched_twin(ranking, point):
    listing = {"Gain Bandwidth Product": "9MHz"}
    spec = {"part_class": "opamp", "priorities": ["gain_bandwidth_hz"], "constraints": [
        {"field": "gain_bandwidth_hz", "op": ">=", "value": 5, "unit": "MHz"}],
        **({"operating_point": point} if point else {})}
    res = triage_parts(spec, [{"mpn": "OTHER1", "parameters": listing},
                              {"mpn": "TLV9062", "parameters": listing}],
                       ranking=ranking, electrical_characteristics=[_table(TLV9062)])
    assert res["best"]["mpn"] == "TLV9062"


def test_a_typical_does_not_replace_a_limit_the_distributor_gives():
    rows = [_row("dropout_voltage", "mV", "IOUT = 300 mA", typ=100)]
    chk, _ = _judge(rows, "dropout_voltage", "<=", 200, "mV", part_class="ldo")
    assert chk["status"] == "marginal" and "not a guaranteed max limit" in chk["note"]


def test_a_value_at_the_operating_point_goes_before_a_more_trusted_one_elsewhere():
    elsewhere = [_row("dropout_voltage", "mV", "IOUT = 10 mA", max=20)]
    point = {"load_current": _v(300, "mA")}
    listing = {"Voltage Dropout (Max)": "0.2V @ 300mA"}
    chk, src = _judge(elsewhere, "dropout_voltage", "<=", 300, "mV", point=point,
                      listing=listing, part_class="ldo")
    assert (chk["status"], chk["actual"], src["source"]) == ("meets", "0.2 V", "distributor")
    # and from the unreviewed table when only that one has it
    unread = _table([_row("dropout_voltage", "mV", "IOUT = 300 mA", max=250)], reviewed=False)
    for tables in itertools.permutations([_table(elsewhere), unread]):
        res = triage_parts({**NEEDS, "operating_point": point},
                           [{"mpn": "TLV9062", "parameters": {"Current - Output": "500mA"}}],
                           electrical_characteristics=list(tables))
        [e] = _entries(res).values()
        assert e["evaluation"]["checks"][1]["actual"] == "0.25 V"
        assert e["field_sources"]["dropout_voltage"]["reviewed"] is False


# -- the spec ---------------------------------------------------------------------

@pytest.mark.parametrize(("path", "message"), [
    ((), "spec has unknown key(s) typo"),
    (("constraints", 0), "constraint 'gain_bandwidth_hz' has unknown key(s) typo"),
    (("availability",), "availability has unknown key(s) typo"),
    (("build",), "build has unknown key(s) typo"),
    (("currency",), "currency has unknown key(s) typo"),
    (("operating_point",), "operating_point has unknown key(s) typo"),
    (("operating_point", "supply"), "operating_point.supply has unknown key(s) typo"),
])
def test_an_unknown_key_is_an_error_at_every_level(path, message):
    spec = {"part_class": "opamp", "constraints": [
        {"field": "gain_bandwidth_hz", "op": ">=", "value": 5, "unit": "MHz"}],
        "availability": {"min_stock": 1}, "build": {"boards": 10},
        "currency": {"base": "USD"}, "operating_point": {"supply": _v(5, "V")}}
    assert triage_parts(spec, [])["ok"]
    at = spec
    for key in path:
        at = at[key]
    at["typo"] = 1
    res = triage_parts(spec, [])
    assert not res["ok"] and message in res["error"]


@pytest.mark.parametrize(("point", "message"), [
    ("5 V", "must be a dict"), ({"supply": 5}, "must be"), ({"supply": {"value": 5}}, "unit"),
    ({"supply": _v("5", "V")}, "must be"), ({"supply": _v(5, "A")}, "does not convert"),
    ({"supply": _span(5, 3, "V")}, "above max"), ({"supply": {"min": 3, "unit": "V"}}, "must be"),
    ({"supply": {**_span(3, 5, "V"), "value": 4}}, "must be"),
    ({"supply": {**_span(3, 5, "V"), "tolerance_pct": 5}}, "must be"),
    ({"supply": _v(5, "V", tolerance_pct=-5)}, "must be"),
    ({"supply": _v(5, "V"), "input_voltage": _v(5, "V")}, "not both"),
])
def test_an_operating_point_that_cannot_be_used_is_an_error(point, message):
    res = triage_parts({"part_class": "opamp", "operating_point": point}, [])
    assert not res["ok"] and "operating_point" in res["error"] and message in res["error"]


def test_the_operating_point_survives_a_round_trip_and_is_left_out_when_absent():
    point = {"supply": _v(5, "V", tolerance_pct=5), "ambient": _span(-20, 70, "C")}
    spec = {"part_class": "opamp", "operating_point": point}
    again = PartRequirement.from_dict(spec).to_dict()
    assert again["operating_point"] == point
    assert PartRequirement.from_dict(again).to_dict() == again
    for none in ({}, None):
        assert "operating_point" not in PartRequirement.from_dict(
            {"part_class": "opamp", "operating_point": none}).to_dict()


def test_every_rule_names_quantities_and_conditions_that_exist():
    from silkroute.parts.extraction.electrical_characteristics import QUANTITIES

    for rule in TC.RULES:
        assert rule.bears_on <= set(QUANTITIES), rule.word
        assert rule.must_state <= rule.bears_on and rule.more_covers <= rule.bears_on
        assert set(rule.given) <= set(TC.CONDITION_UNITS)


# -- the callers --------------------------------------------------------------------

def test_a_build_and_its_quantities_keep_the_operating_point():
    parts = [_ldo("LIGHT", "0.05V @ 10mA", quantity_available=99999),
             _ldo("LOADED", "0.2V @ 300mA", quantity_available=99999)]
    spec = {**NEEDS, "constraints": NEEDS["constraints"][:1],
            "operating_point": {"load_current": _v(300, "mA")}}
    assert "best_at_quantity" not in triage_parts(spec, parts)["price_basis"]
    assert triage_parts({**spec, "build": {"boards": 10}}, parts)["best"]["mpn"] == "LOADED"


def test_find_alternates_compares_at_the_conditions():
    def status(orig, cand, requirement=None):
        res = find_alternates(_ldo("ORIG", orig), [_ldo("ALT", cand)], part_class="ldo",
                              requirement=requirement)
        assert res["ok"], res
        row = res["alternates"][0]["parameters"]
        return next(c for c in row["checks"] if c["field"] == "dropout_voltage")

    assert status("0.2V @ 300mA", "0.05V @ 10mA")["status"] == "unknown"
    assert "original given at 300mA, candidate at 10mA" in status(
        "0.2V @ 300mA", "0.05V @ 10mA")["note"]
    assert status("0.2V @ 300mA", "0.15V @ 500mA")["status"] == "meets"
    assert status("0.05V @ 10mA", "0.2V @ 300mA")["status"] == "unknown"
    assert status("0.2V @ 300mA", "0.3V @ 300mA")["status"] == "fails"
    # with a spec, at the spec's operating point
    spec = {**NEEDS, "constraints": NEEDS["constraints"][1:],
            "operating_point": {"load_current": _v(300, "mA")}}
    assert status("0.2V @ 300mA", "0.05V @ 10mA", spec)["status"] == "marginal"
    assert status("0.2V @ 300mA", "0.2V @ 300mA", spec)["status"] == "meets"


def test_the_filters_op_amp_profile_states_the_supply():
    from kicad_mcp.authoring.filter_synthesis import synthesize_filter

    req = {"kind": "lowpass", "cutoff_hz": 1e3, "order": 2, "topology": "sallen_key",
           "signal": {"v_peak": 0.5, "f_max_hz": 1e3}}
    split = synthesize_filter({**req, "supply": {"vcc": 2.5, "vee": -2.5}})
    point = split["opamp_profile"]["requirement"]["operating_point"]
    assert point["supply"] == {"value": 5.0, "unit": "V"}
    # from the negative rail, as a datasheet's VCM range on a single supply is
    assert 0 <= point["input_common_mode"]["min"] < point["input_common_mode"]["max"] <= 5
    assert PartRequirement.from_dict(split["opamp_profile"]["requirement"])
