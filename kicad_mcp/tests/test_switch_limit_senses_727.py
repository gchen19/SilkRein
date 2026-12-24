"""#727 — a switch current limit is on the peak or on the valley current, and a constraint is
held to the kind it asks for."""
from __future__ import annotations

import itertools

import pytest
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.extraction.ec_table_tool import _header_lines, check_numbers
from silkrein.parts.footprints.compare.cells import _from_datasheet

from kicad_mcp.footprints.triage import PartRequirement, triage_parts

FIELD = "switch_current_limit"
FULL = "TJ = -40 to 125 C, VIN = 4.5 V to 28 V"


def limit(name, least, senses=None, conditions=FULL, **more):
    return {"quantity": FIELD, "parameter": name, "min": least, "typ": None, "max": None,
            "unit": "A", "conditions": conditions, "page": 5,
            **({"senses": senses} if senses else {}), **more}


PEAK, VALLEY = limit("High side limit", 2.5, "peak"), limit("Low side limit", 2.0, "valley")
UNSAID = [limit("High side limit", 2.5), limit("Low side limit", 2.0)]


def table(rows, mpn="BUCK1"):
    return {"format": EC.EC_FORMAT, "mpn": mpn, "parameters": list(rows)}


def ask(value=2.4, senses=None, op=">="):
    return {"field": FIELD, "op": op, "value": value, "unit": "A",
            **({"senses": senses} if senses else {})}


def triage(rows, *cons, **spec):
    return triage_parts({"part_class": "buck", "constraints": list(cons), **spec},
                        [{"mpn": "BUCK1", "parameters": {}}],
                        electrical_characteristics=[table(rows)])


def judge(rows, *cons, **spec):
    res = triage(rows, *cons, **spec)
    assert not res["datasheet"]["problems"]
    entry = next(e for k in ("meets", "marginal", "fails") for e in res[k])
    return entry["evaluation"]["checks"], entry["field_sources"][FIELD]


@pytest.mark.parametrize(("senses", "want", "value"), [
    ("peak", "meets", 2.5), ("valley", "fails", 2.0)])
def test_a_part_with_both_is_held_to_the_kind_asked_for(senses, want, value):
    for rows in itertools.permutations([PEAK, VALLEY]):
        (chk,), src = judge(rows, ask(senses=senses))
        assert chk["status"] == want and f"on the {senses} current" in chk["note"]
        assert chk["required"] == f">= 2.4 A ({senses})"
        (read,) = src["bounds"]
        assert (read["value"], read["senses"]) == (value, senses)


def test_both_kinds_can_be_asked_for_at_once():
    checks, src = judge([PEAK, VALLEY], ask(2.4, "peak"), ask(2.0, "valley"))
    assert [c["status"] for c in checks] == ["meets", "meets"]
    assert [b["bounds"][0]["senses"] for b in src["by_constraint"]] == ["peak", "valley"]


@pytest.mark.parametrize("least", [2.0, 3.0])       # would miss, would pass
@pytest.mark.parametrize(("kind", "says"), [
    ("valley", "one on the peak current is asked for, and this one is on the valley"),
    (None, "whether this one is on the peak or the valley is not said")])
def test_a_limit_of_the_other_kind_or_of_none_is_neither_a_pass_nor_a_miss(least, kind, says):
    (chk,), src = judge([limit("Current limit", least, kind)], ask(senses="peak"))
    assert chk["status"] == "marginal" and says in chk["note"]
    assert src["operating_point"]["shown"] is False and says in src["operating_point"]["why"][0]


def test_a_listing_never_says_which_kind_it_gives():
    for amps, plain in (("2A (Switch)", "fails"), ("4A (Switch)", "meets")):
        for senses, want in ((None, plain), ("peak", "marginal")):
            res = triage_parts({"part_class": "boost", "constraints": [ask(senses=senses)]},
                               [{"mpn": "B1", "parameters": {"Current - Output": amps}}])
            assert len(res[want]) == 1


def test_a_limit_of_the_other_kind_does_not_rank_by_its_size():
    """A valley limit of 3 A does not come before a peak limit of 2.5 A by its size."""
    res = triage_parts(
        {"part_class": "buck", "constraints": [ask(2.6, "peak")], "priorities": [FIELD]},
        [{"mpn": m, "parameters": {}} for m in ("LOWSIDE", "HIGHSIDE")],
        electrical_characteristics=[
            table([limit("Low side", 3, "valley")], "LOWSIDE"), table([PEAK], "HIGHSIDE")])
    assert [e["candidate"]["mpn"] for e in res["ranked"]] == ["HIGHSIDE", "LOWSIDE"]


# -- a constraint that asks for no kind ------------------------------------------

def test_two_named_kinds_that_disagree_are_marginal_and_both_named():
    for rows in itertools.permutations([PEAK, VALLEY]):
        (chk,), src = judge(rows, ask())
        assert (chk["status"], chk["actual"]) == ("marginal", "2 A")
        assert "min 2.5 A on the peak current" in chk["note"]
        assert "min 2 A on the valley current" in chk["note"] and '"senses": "peak"' in chk["note"]
        assert len(src["rows_differ"]) == 2


@pytest.mark.parametrize(("rows", "value", "want"), [
    ([PEAK, VALLEY], 1.9, "meets"), ([PEAK, VALLEY], 3, "fails"),
    (UNSAID, 1.9, "meets"), (UNSAID, 2.4, "fails"), ([VALLEY], 1.9, "meets"),
    ([VALLEY], 2.4, "fails")])
def test_otherwise_the_lowest_row_decides_as_before(rows, value, want):
    (chk,), src = judge(rows, ask(value))
    assert (chk["status"], chk["actual"]) == (want, "2 A")
    assert "rows_differ" not in src
    assert ("does not say whether it is the limit on the peak" in chk["note"]) == (want == "fails")


def test_the_row_at_the_operating_point_does_not_hide_the_other_kind():
    """The valley limit is given over the project's input, the peak limit at 12 V."""
    rows = [limit("High side", 2.5, "peak", "VIN = 12 V"), VALLEY]
    (chk,), _ = judge(rows, ask(senses="peak"), operating_point={
        "input_voltage": {"min": 10, "max": 14, "unit": "V"}})
    assert chk["status"] == "marginal" and chk["actual"] == "2.5 A"
    assert "supply: given at 12 V" in chk["note"] and "is asked for" not in chk["note"]


# -- the row, the constraint and the instructions ----------------------------------

def test_a_row_keeps_what_it_says_and_a_wrong_word_is_refused():
    kept = EC.table_from_dict(table([PEAK])).parameters[0]
    assert kept["senses"] == "peak"
    assert "senses" not in EC.table_from_dict(table(UNSAID)).parameters[0]
    for bad in (limit("x", 2, "average"), {**PEAK, "quantity": "output_current"}):
        (problem,) = EC.validate_table(table([bad]))
        assert ".senses: " in problem


def test_a_constraint_takes_it_for_this_field_alone():
    spec = {"part_class": "buck", "constraints": [ask(senses="valley")]}
    assert PartRequirement.from_dict(spec).to_dict()["constraints"][0]["senses"] == "valley"
    assert "senses" not in PartRequirement.from_dict(
        {**spec, "constraints": [ask()]}).to_dict()["constraints"][0]
    for bad, says in ((ask(senses="average"), "peak, valley"),
                      ({**ask(senses="peak"), "field": "output_current"}, "takes no senses")):
        res = triage([PEAK], bad)
        assert res["ok"] is False and says in res["error"]


def test_the_reader_is_asked_for_it_and_told_when_it_is_missing(monkeypatch):
    assert "senses" in EC.row_schema()["row"] and "- senses: " in X.SYSTEM_PROMPT
    monkeypatch.setattr("silkrein.parts.extraction.ec_table_tool._read_pages", lambda *a: {})
    rows = [{**r, "page": None} for r in EC.table_from_dict(table([PEAK, *UNSAID])).parameters]
    check = check_numbers(rows, "x.pdf")
    assert check["senses_not_stated"] == [1, 2]
    assert any("rows 1, 2 do not say whether the peak or the valley" in line
               for line in _header_lines(check))


def test_an_extraction_that_puts_it_on_another_row_keeps_that_row():
    ex = X.ECExtraction.model_validate({"part_number": "BUCK1", "rows": [
        {"parameter": "Limit", "quantity": FIELD, "min": 2, "unit": "A", "senses": "valley"},
        {"parameter": "Limit 2", "quantity": FIELD, "min": 2, "unit": "A", "senses": "both"},
        {"parameter": "Load", "quantity": "output_current", "max": 2, "unit": "A",
         "senses": "peak"}]})
    got, dropped = X.table_from_extraction({"extraction": ex}, mpn="BUCK1")
    assert dropped == ["Limit 2: senses left out ('both')", "Load: senses left out ('peak')"]
    assert [r.get("senses") for r in got.parameters] == ["valley", None, None]


def test_the_comparison_page_names_the_kind():
    source = triage([PEAK, VALLEY], ask())["marginal"][0]["field_sources"][FIELD]
    cell = {"notes": []}
    _from_datasheet(cell, FIELD, source, {"fields": {}, "candidate": {"mpn": "BUCK1"}}, [])
    assert cell["notes"][0] == "the limit on the valley current"
    assert "(min, peak current)" in cell["notes"][1]
    assert "(min, valley current)" in cell["notes"][1]
