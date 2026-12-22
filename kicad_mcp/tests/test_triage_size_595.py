"""``height_mm`` and ``area_mm2`` as fields that triage can limit and rank (#595)."""
from __future__ import annotations

import itertools

import pytest
from silkroute.parts.footprints.triage import triage_parts

from tests._solutions_595 import inductor, part


def ldo(mpn, package="SOT-23-5", height=None, source="digikey", **own):
    p = {"Voltage - Output (Min/Fixed)": "3.3V", "Output Type": "Fixed",
         "Supplier Device Package": package}
    if height:
        p["Height - Seated (Max)"] = height
    return {**part(mpn, 0.2, source=source, **p), **own}


def judge(candidates, *constraints, priorities=("stock",), part_class="ldo", **more):
    r = triage_parts({"part_class": part_class, "priorities": list(priorities), "constraints": [
        {"field": f, "op": "<=", "value": v, "unit": u} for f, v, u in constraints], **more},
        candidates)
    assert r["ok"], r
    return r


def status(r):
    return {e["candidate"]["mpn"]: how for how in ("meets", "marginal", "fails") for e in r[how]}


def check(r, mpn, field):
    e = next(e for e in r["ranked"] if e["candidate"]["mpn"] == mpn)
    return next(c for c in e["evaluation"]["checks"] if c["field"] == field)


def test_both_sizes_can_be_limited():
    r = judge([ldo("LOW", height='0.039" (1.00mm)'), ldo("TALL", height='0.071" (1.80mm)'),
               ldo("UNKNOWN")], ("height_mm", 1.5, "mm"))
    assert status(r) == {"LOW": "meets", "TALL": "fails", "UNKNOWN": "marginal"}
    r = judge([ldo("SMALL"), ldo("LARGE", "SOIC-8"), ldo("UNKNOWN", "Module")],
              ("area_mm2", 10, "mm2"))
    assert status(r) == {"SMALL": "meets", "LARGE": "fails", "UNKNOWN": "marginal"}


def test_both_sizes_can_be_ranked_and_an_unknown_one_is_last():
    some = [ldo("UNKNOWN", "Module"), ldo("LARGE", "SOIC-8", '0.069" (1.75mm)'),
            ldo("SMALL", height='0.057" (1.45mm)')]
    for order in itertools.permutations(some):
        for field in ("area_mm2", "height_mm"):
            r = judge(list(order), priorities=[field])
            assert [e["candidate"]["mpn"] for e in r["ranked"]] == ["SMALL", "LARGE", "UNKNOWN"]


def test_there_is_no_band_above_a_limit():
    # a part 5 % too high does not fit under the lid
    assert status(judge([ldo("P", height="1.05mm")], ("height_mm", 1, "mm"))) == {"P": "fails"}


def test_a_height_that_is_no_maximum_is_not_shown_to_fit():
    p = ldo("NOMINAL")
    p["parameters"]["Size / Dimension"] = "2.90mm x 1.60mm x 1.00mm"
    r = judge([p], ("height_mm", 1.2, "mm"))
    assert status(r) == {"NOMINAL": "marginal"}
    assert "not said to be a maximum" in check(r, "NOMINAL", "height_mm")["note"]
    assert status(judge([p], ("height_mm", 0.9, "mm"))) == {"NOMINAL": "fails"}


def test_the_tallest_that_a_vendor_gives_counts():
    p = ldo("P", height="1.00mm")
    p["parameter_conflicts"] = [{"parameter": "Height - Seated (Max)", "values": [
        {"source": "digikey", "value": "1.00mm"}, {"source": "lcsc", "value": "1.45mm"}]}]
    for turned in (False, True):
        if turned:
            p["parameter_conflicts"][0]["values"].reverse()
        r = judge([p], ("height_mm", 1.2, "mm"))
        assert status(r) == {"P": "fails"}


def test_the_callers_own_figure_comes_first():
    p = ldo("P", "Module", height_mm=1.1, area_mm2=9.0)
    r = judge([p], ("height_mm", 1.2, "mm"), ("area_mm2", 10, "mm2"))
    assert status(r) == {"P": "meets"}
    assert "the record's own" in check(r, "P", "height_mm")["note"]
    p["height_mm"] = "1.1"
    assert status(judge([p], ("height_mm", 1.2, "mm"))) == {"P": "marginal"}


def test_a_body_without_its_leads_can_fail_an_area_and_not_keep_it():
    p = ldo("P", "Module")
    p["parameters"]["Size / Dimension"] = '0.157" L x 0.157" W (4.00mm x 4.00mm)'
    assert status(judge([p], ("area_mm2", 20, "mm2"))) == {"P": "marginal"}
    assert status(judge([p], ("area_mm2", 15, "mm2"))) == {"P": "fails"}
    coil = inductor("COIL", "10µH", "5 A", "5 A", "1.80mm", 0.1)
    r = judge([coil], ("area_mm2", 20, "mm2"), part_class="inductor")
    assert status(r) == {"COIL": "meets"}


def test_a_usual_body_is_no_size():
    r = judge([ldo("Q", "QFN-16")], ("area_mm2", 100, "mm2"))
    assert status(r) == {"Q": "marginal"}
    assert "a usual body" in check(r, "Q", "area_mm2")["note"]


@pytest.mark.parametrize(("field", "op", "value", "unit"), [
    ("height_mm", ">=", 1, "mm"), ("height_mm", "<=", -1, "mm"), ("height_mm", "<=", 1, "V"),
    ("area_mm2", "<=", 1, "mm"), ("area_mm2", "<=", 1, "cm2"),
])
def test_a_limit_that_makes_no_sense_is_refused(field, op, value, unit):
    r = triage_parts({"part_class": "ldo", "constraints": [
        {"field": field, "op": op, "value": value, "unit": unit}]}, [ldo("P")])
    assert r["ok"] is False
    assert field in r["error"]


def test_the_vocabulary_names_the_two():
    r = triage_parts({"part_class": "ldo", "constraints": [
        {"field": "no_such_field", "op": "<=", "value": 1, "unit": "mm"}]}, [ldo("P")])
    assert {"height_mm", "area_mm2"} <= set(r["vocabulary"]["size_fields"])


def test_a_comparison_of_parts_shows_what_was_asked_of_their_size():
    from silkroute.parts.footprints.compare.surface import compare_parts
    r = compare_parts({"part_class": "ldo", "priorities": ["height_mm"], "constraints": [
        {"field": "height_mm", "op": "<=", "value": 1.2, "unit": "mm"}]},
        [ldo("LOW", height="1.00mm"), ldo("NONE")])
    assert r["ok"], r
    rows = [label for label in r["rows"] if "eight" in label]
    assert len(rows) == 1
    assert r["rows"][rows[0]]["LOW"].startswith("1 mm")
    assert r["rows"][rows[0]]["NONE"].startswith("unknown")


def test_a_comparison_says_what_an_area_is():
    from silkroute.parts.footprints.compare.surface import compare_parts
    body = ldo("BODY", "Module")
    body["parameters"]["Size / Dimension"] = "4.00mm x 4.00mm"
    r = compare_parts({"part_class": "ldo", "priorities": ["area_mm2"], "constraints": [
        {"field": "area_mm2", "op": "<=", "value": 20, "unit": "mm2"}]}, [body, ldo("S")])
    assert "leads may stick out" in r["rows"]["Outline area"]["BODY"]
    assert "with leads" in r["rows"]["Outline area"]["S"]
