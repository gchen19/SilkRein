"""#580 — several datasheet rows for one quantity: the row order never decides,
bounds are compared in one unit, and spans are not widened."""
from __future__ import annotations

import itertools

import pytest
from silkrein.parts.extraction import electrical_characteristics as EC

from kicad_mcp.footprints.triage import Quantity, triage_parts


def _row(quantity, unit, cond, **bounds):
    return {"quantity": quantity, "parameter": quantity, "unit": unit, "conditions": cond,
            "page": 5, "min": None, "typ": None, "max": None, **bounds}


def _judge(rows, op, value, unit):
    field = rows[0]["quantity"]
    table = {"format": "kicad_mcp.electrical_characteristics/1", "mpn": "EXAMPLE1",
             "reviewed": True, "parameters": list(rows)}
    res = triage_parts({"part_class": "opamp", "constraints": [
        {"field": field, "op": op, "value": value, "unit": unit}]},
        [{"mpn": "EXAMPLE1", "parameters": {}}], electrical_characteristics=[table])
    assert not res["datasheet"]["problems"]
    entry = next(e for k in ("meets", "marginal", "fails") for e in res[k])
    chk = entry["evaluation"]["checks"][0]
    return chk, entry["field_sources"][field]


GBW = [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", typ=12),
       _row("gain_bandwidth_hz", "MHz", "VS = 1.8 V", typ=1.5),
       _row("gain_bandwidth_hz", "kHz", "VS = 3.3 V", typ=6000)]
IQ = [_row("quiescent_current", "nA", "TA = 25 C", max=900),
      _row("quiescent_current", "uA", "TA = -40 to 125 C", max=5)]
SPAN = [_row("supply_voltage_v", "V", "TA = 0 to 70 C", min=1.8, max=5.5),
        _row("supply_voltage_v", "V", "TA = -40 to 125 C", min=2.7, max=5.5)]


@pytest.mark.parametrize(("rows", "op", "value", "unit"), [
    (GBW, ">=", 3, "MHz"), (GBW, "==", 6, "MHz"), (GBW, "<=", 2, "MHz"),
    (IQ, "<=", 1, "uA"), (SPAN, "==", 1.8, "V"), (SPAN, "range", [3.0, 3.6], "V"),
])
def test_row_order_never_changes_the_check(rows, op, value, unit):
    seen = [_judge(p, op, value, unit) for p in itertools.permutations(rows)]
    assert all(s == seen[0] for s in seen)


def test_typical_rows_that_disagree_are_marginal_and_all_named():
    chk, src = _judge(GBW, ">=", 3, "MHz")
    assert (chk["status"], chk["actual"]) == ("marginal", "1.5e+06 Hz")
    assert "rows disagree" in chk["note"]
    for text in ("12 MHz at VS = 5 V p.5 meets", "1.5 MHz at VS = 1.8 V p.5 fails"):
        assert text in chk["note"]
    assert len(src["rows_differ"]) == 3


def test_typical_rows_that_agree_keep_their_verdict():
    assert _judge(GBW, ">=", 20, "MHz")[0]["status"] == "fails"
    low = _judge(GBW, ">=", 1, "MHz")[0]
    assert low["status"] == "meets" and "rows disagree" not in low["note"]
    assert "not a guaranteed min limit" in low["note"]


def test_bounds_are_compared_in_one_unit():
    chk, _ = _judge(IQ, "<=", 1, "uA")
    assert (chk["status"], chk["actual"]) == ("fails", "5e-06 A")
    assert "TA = -40 to 125 C" in chk["note"]


def test_a_narrower_span_row_is_not_widened():
    chk, _ = _judge(SPAN, "==", 1.8, "V")
    assert (chk["status"], chk["actual"]) == ("marginal", "2.7 V ~ 5.5 V")
    assert "TA = 0 to 70 C" in chk["note"] and "TA = -40 to 125 C" in chk["note"]
    assert _judge(SPAN, "==", 3.3, "V")[0]["status"] == "meets"       # inside both
    assert _judge(SPAN, "==", 1.2, "V")[0]["status"] == "fails"       # inside neither


def test_spans_with_no_overlap_never_meet():
    rows = [_row("supply_voltage_v", "V", "single supply", min=4.5, max=36),
            _row("supply_voltage_v", "V", "dual supply, per rail", min=2.25, max=4)]
    for perm in itertools.permutations(rows):
        assert _judge(perm, "==", 12, "V")[0]["status"] == "marginal"


def test_an_unconstrained_quantity_reports_the_worse_row_for_ranking():
    table = {"format": "kicad_mcp.electrical_characteristics/1", "mpn": "EXAMPLE1",
             "reviewed": True, "parameters": GBW}
    res = triage_parts({"part_class": "opamp", "priorities": ["gain_bandwidth_hz"]},
                       [{"mpn": "EXAMPLE1", "parameters": {}},
                        {"mpn": "STEADY", "parameters": {"Gain Bandwidth Product": "2MHz"}}],
                       electrical_characteristics=[table])
    assert res["best"]["mpn"] == "STEADY"            # 2 MHz beats 1.5 MHz at 1.8 V


def test_every_datasheet_note_names_its_condition():
    chk, _ = _judge([_row("cmrr_db", "dB", "VS = 5.5 V", min=80)], ">=", 70, "dB")
    assert chk["status"] == "meets" and "min 80 dB at VS = 5.5 V p.5" in chk["note"]


# -- several constraints on one field, and rows without the bound ---------------

def _judge_all(rows, *cons):
    """``({"op value": check}, overall status)`` for several constraints on one field."""
    field = rows[0]["quantity"]
    table = {"format": "kicad_mcp.electrical_characteristics/1", "mpn": "EXAMPLE1",
             "reviewed": True, "parameters": list(rows)}
    res = triage_parts({"part_class": "opamp", "constraints": [
        {"field": field, "op": op, "value": v, "unit": u} for op, v, u in cons]},
        [{"mpn": "EXAMPLE1", "parameters": {}}], electrical_characteristics=[table])
    ev = next(e for k in ("meets", "marginal", "fails") for e in res[k])
    return ({f"{c[0]} {c[1]}": chk for c, chk in
             zip(cons, ev["evaluation"]["checks"], strict=True)},
            ev["evaluation"]["status"], ev["field_sources"][field])


ONE = [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", min=1, typ=12, max=20)]


@pytest.mark.parametrize(("rows", "cons", "want"), [
    (SPAN, [("==", 0.9, "V"), ("==", 5, "V")], ["fails", "meets"]),
    (SPAN, [("==", 1.8, "V"), ("==", 5, "V")], ["marginal", "meets"]),
    (GBW, [(">=", 20, "MHz"), ("<=", 50, "MHz")], ["fails", "meets"]),
    # each reads the bound it needs: the min against 15, the max against 50
    (ONE, [(">=", 15, "MHz"), ("<=", 50, "MHz")], ["fails", "meets"]),
])
def test_each_constraint_on_a_field_gets_its_own_verdict(rows, cons, want):
    alone = [_judge(rows, *c)[0] for c in cons]
    assert [c["status"] for c in alone] == want
    for order in (1, -1):
        got, status, src = _judge_all(rows, *cons[::order])
        assert list(got.values()) == alone[::order]
        assert status == max(want, key=["meets", "marginal", "fails"].index)
        assert [b["required"].split()[0] for b in src["by_constraint"]] == [
            c[0] for c in cons[::order]]


@pytest.mark.parametrize(("rows", "op", "value", "unit"), [
    ([_row("gain_bandwidth_hz", "MHz", "VS = 5 V", min=10, typ=12),
      _row("gain_bandwidth_hz", "MHz", "VS = 1.8 V", typ=1.5)], ">=", 3, "MHz"),
    ([_row("quiescent_current", "nA", "TA = 25 C", max=900),
      _row("quiescent_current", "uA", "TA = 125 C", typ=5)], "<=", 1, "uA"),
    ([_row("gain_bandwidth_hz", "MHz", "VS = 5 V", min=10, max=20),
      _row("gain_bandwidth_hz", "MHz", "VS = 1.8 V", typ=1.5)], "range", [5, 50], "MHz"),
])
def test_a_limit_does_not_hide_a_row_whose_typical_misses(rows, op, value, unit):
    for perm in itertools.permutations(rows):
        chk, src = _judge(perm, op, value, unit)
        assert chk["status"] == "marginal"
        for r in rows:
            assert r["conditions"] in chk["note"]
        assert len(src["rows_differ"]) > 1
    # the limit alone, or beside a typical that passes, is a clean pass
    assert _judge(rows[:1], op, value, unit)[0]["status"] == "meets"
    fine = {**rows[1], "typ": rows[0]["max"] or rows[0]["typ"], "unit": rows[0]["unit"]}
    chk, src = _judge([rows[0], fine], op, value, unit)
    assert chk["status"] == "meets" and "rows_differ" not in src


def test_a_failing_limit_is_not_softened_by_a_good_typical():
    rows = [_row("quiescent_current", "uA", "TA = 125 C", max=5),
            _row("quiescent_current", "nA", "TA = 25 C", typ=500)]
    assert _judge(rows, "<=", 1, "uA")[0]["status"] == "fails"


@pytest.mark.parametrize(("bounds", "status", "read"), [
    ({"min": 1, "typ": 4}, "fails", "min 1 MHz"),      # guaranteed only down to 1
    ({"typ": 4, "max": 9}, "fails", "max 9 MHz"),
    ({"min": 7}, "fails", "min 7 MHz"),                # never as low as 6
    ({"min": 3.5, "typ": 4}, "meets", "typ 4 MHz"),    # no max: as a typical (#590)
    ({"min": 3.5, "typ": 7}, "fails", "typ 7 MHz"),
])
def test_a_range_fails_on_the_one_limit_there_is(bounds, status, read):
    rows = [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", **bounds)]
    chk, _ = _judge(rows, "range", [3, 6], "MHz")
    assert chk["status"] == status and read in chk["note"]
    # the same window as two constraints
    assert _judge_all(rows, (">=", 3, "MHz"), ("<=", 6, "MHz"))[1] == status


def test_a_value_tiny_in_its_own_unit_is_read():
    rows = [_row("quiescent_current", "nA", "TA = 25 C", max=900),
            _row("quiescent_current", "A", "TA = 125 C", max=0.00005)]
    chk, _ = _judge(rows, "<=", 1, "uA")
    assert (chk["status"], chk["actual"]) == ("fails", "5e-05 A")
    assert EC.row_quantity(0.00005, "V") == Quantity(0.00005, "V")
    assert EC.row_quantity(2e12, "Hz") == Quantity(2e12, "Hz")
    assert EC.row_quantity(1, "furlongs") is None


def test_a_span_in_mv_covers_the_same_range_in_volts():
    rows = [_row("supply_voltage_v", "mV", None, min=2300, max=5000)]
    assert _judge(rows, "range", [2.3, 5], "V")[0]["status"] == "meets"
    rows.append(_row("supply_voltage_v", "V", None, min=2.3, max=5))
    assert "rows_differ" not in _judge(rows, "range", [2.3, 5], "V")[1]


@pytest.mark.parametrize(("quantity", "unit", "op", "value", "bounds"), [
    ("quiescent_current", "nA", "<=", 1000, {"max": 900}),
    ("quiescent_current", "nA", "==", 900, {"typ": 900}),
    ("supply_voltage_v", "V", "==", 3.3, {"min": 1.8, "max": 5.5}),
])
def test_tied_rows_cite_the_same_page_in_any_order(quantity, unit, op, value, bounds):
    rows = [{**_row(quantity, unit, "TA = 25 C", **bounds), "page": p} for p in (9, 5, 12)]
    seen = [_judge(p, op, value, unit) for p in itertools.permutations(rows)]
    assert all(s == seen[0] for s in seen)


# -- which row is shown, and what the note and the source say -------------------

@pytest.mark.parametrize(("op", "value", "actual"), [
    # typicals of 12, 6 and 1.5 MHz: the one furthest from what was asked
    ("==", 6, "1.2e+07 Hz"), ("==", 10, "1.5e+06 Hz"), ("<=", 2, "1.2e+07 Hz"),
    ("range", [5, 13], "1.5e+06 Hz"), ("range", [1, 5], "1.2e+07 Hz"),
])
def test_the_value_shown_is_the_least_favourable_typical(op, value, actual):
    for perm in itertools.permutations(GBW):
        assert _judge(perm, op, value, "MHz")[0]["actual"] == actual


def test_a_requirement_in_an_unreadable_unit_is_marginal():
    assert _judge(GBW, "==", 6, "furlong")[0]["status"] == "marginal"


def test_an_unconstrained_loss_reports_its_highest_row():
    table = {"format": "kicad_mcp.electrical_characteristics/1", "mpn": "EXAMPLE1",
             "reviewed": True, "parameters": [
                 _row("quiescent_current", "uA", "TA = 25 C", typ=1),
                 _row("quiescent_current", "uA", "TA = 125 C", typ=5)]}
    res = triage_parts({"part_class": "opamp"}, [{"mpn": "EXAMPLE1", "parameters": {}}],
                       electrical_characteristics=[table])
    [bound] = res["ranked"][0]["field_sources"]["quiescent_current"]["bounds"]
    assert (bound["value"], bound["conditions"]) == (5, "TA = 125 C")


@pytest.mark.parametrize(("spans", "at", "status", "actual"), [
    ([(1.8, 5), (2.7, 5.5)], 3.3, "meets", "2.7 V ~ 5 V"),               # the overlap
    ([(1.8, 5.5), (1.8, 3.6)], 5, "marginal", "1.8 V ~ 3.6 V"),           # only the tops differ
    ([(2, 20), (24, 36)], 30, "marginal", "24 V ~ 36 V"),                 # none: the narrowest
])
def test_the_span_shown_for_several_rows(spans, at, status, actual):
    rows = [_row("supply_voltage_v", "V", f"case {i}", min=lo, max=hi)
            for i, (lo, hi) in enumerate(spans)]
    for perm in itertools.permutations(rows):
        chk, _ = _judge(perm, "==", at, "V")
        assert (chk["status"], chk["actual"]) == (status, actual)


@pytest.mark.parametrize("key", ["conditions", "parameter"])
@pytest.mark.parametrize(("quantity", "unit", "op", "value", "bounds"), [
    ("quiescent_current", "nA", "<=", 1000, {"max": 900}),
    ("supply_voltage_v", "V", "==", 3.3, {"min": 1.8, "max": 5.5}),
])
def test_tied_rows_are_told_apart_by_what_they_say(key, quantity, unit, op, value, bounds):
    rows = [{**_row(quantity, unit, "TA = 25 C", **bounds), key: text} for text in "bac"]
    seen = [_judge(p, op, value, unit) for p in itertools.permutations(rows)]
    assert all(s == seen[0] for s in seen)
    assert seen[0][1]["bounds"][0][key] == "a"


@pytest.mark.parametrize(("limit", "other", "op", "value"), [
    ({"min": 10}, {"max": 1.5}, ">=", 3),             # at 1.8 V it never reaches 3
    ({"max": 10}, {"min": 60}, "<=", 50),
    ({"min": 5, "max": 20}, {"min": 6, "typ": 60}, "range", [5, 50]),
])
def test_a_limit_does_not_hide_a_row_whose_other_figure_misses(limit, other, op, value):
    rows = [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", **limit),
            _row("gain_bandwidth_hz", "MHz", "VS = 1.8 V", **other)]
    for perm in itertools.permutations(rows):
        chk, _ = _judge(perm, op, value, "MHz")
        assert chk["status"] == "marginal" and "rows disagree" in chk["note"]


def test_several_worse_rows_are_named_in_one_order():
    rows = [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", min=10),
            _row("gain_bandwidth_hz", "MHz", "VS = 1.8 V", typ=1.5),
            _row("gain_bandwidth_hz", "MHz", "VS = 2.5 V", typ=2)]
    seen = [_judge(p, ">=", 3, "MHz") for p in itertools.permutations(rows)]
    assert len(seen[0][1]["rows_differ"]) == 3 and all(s == seen[0] for s in seen)


@pytest.mark.parametrize("bounds", [{"min": 1, "max": 5}, {"min": 4, "max": 9}])
def test_a_range_fails_when_either_of_its_two_limits_does(bounds):
    rows = [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", **bounds)]
    assert _judge(rows, "range", [3, 6], "MHz")[0]["status"] == "fails"


def test_the_note_and_source_say_only_what_the_table_has():
    row = {**_row("cmrr_db", "dB", None, min=80), "page": None}
    chk, src = _judge([row], ">=", 70, "dB")
    assert chk["note"] == "datasheet EXAMPLE1 (min 80 dB; reviewed)"
    assert src["replaced"] is None                    # the distributor gave no value
    assert "by_constraint" not in src and "rows_differ" not in src
    chk, _ = _judge([row], ">=", 90, "dB")
    assert chk["note"] == ("below floor (80 dB < 90 dB); "
                           "datasheet EXAMPLE1 (min 80 dB; reviewed)")


def test_typical_rows_that_say_the_same_do_not_differ():
    rows = [_row("gain_bandwidth_hz", "MHz", c, typ=5) for c in ("VS = 5 V", "VS = 3 V")]
    assert "rows_differ" not in _judge(rows, ">=", 3, "MHz")[1]


# -- two tables of one MPN --------------------------------------------------------

def _table(mpn, typ, reviewed=True, **extra):
    return {"format": "kicad_mcp.electrical_characteristics/1", "mpn": mpn, "reviewed": reviewed,
            "parameters": [_row("gain_bandwidth_hz", "MHz", "VS = 5 V", typ=typ)], **extra}


def _with_tables(tables):
    return triage_parts({"part_class": "opamp", "constraints": [
        {"field": "gain_bandwidth_hz", "op": ">=", "value": 5, "unit": "MHz"}]},
        [{"mpn": "A-1", "parameters": {}}], electrical_characteristics=tables)


def _about_tables(res):
    """The warnings, but for the one that no operating point is given (#678)."""
    return [w for w in res.get("warnings", []) if not w.startswith("no operating_point")]


def test_two_tables_of_one_mpn_are_read_as_one_and_named():
    """The last table in the list won, unsaid: marginal one way, fails the other."""
    tables = [_table("A-1", 1, origin="one"), _table("a1", 10, origin="two")]
    seen = [_with_tables(p) for p in (tables, tables[::-1])]
    assert seen[0]["marginal"] == seen[1]["marginal"] and len(seen[0]["marginal"]) == 1
    chk = seen[0]["marginal"][0]["evaluation"]["checks"][0]
    assert "rows disagree" in chk["note"]
    for res in seen:
        assert _about_tables(res) == ["2 datasheet tables for A-1 were read as one: one, two"]


def test_the_same_table_twice_is_one_and_a_reviewed_one_still_goes_first():
    assert _about_tables(_with_tables([_table("A-1", 10)] * 2)) == []
    tables = [_table("A-1", 1, reviewed=False), _table("A-1", 10)]
    for p in (tables, tables[::-1]):
        res = _with_tables(p)
        [e] = res["meets"]
        assert _about_tables(res) == [] and e["field_sources"]["gain_bandwidth_hz"]["reviewed"]


def test_a_tables_own_mpn_goes_before_anothers_alias():
    tables = [_table("B-2", 1, aliases=["A-1"]), _table("A-1", 10)]
    for p in (tables, tables[::-1]):
        [e] = _with_tables(p)["meets"]
        assert e["field_sources"]["gain_bandwidth_hz"]["mpn"] == "A-1"
