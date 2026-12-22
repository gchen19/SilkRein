"""#580 — several datasheet rows for one quantity: the row order never decides,
bounds are compared in one unit, and spans are not widened."""
from __future__ import annotations

import itertools

import pytest

from kicad_mcp.footprints.triage import triage_parts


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
    assert low["status"] == "marginal" and "rows disagree" not in low["note"]   # typ only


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
