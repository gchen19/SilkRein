"""Where #577-#583 meet: a value two vendors disagree on, an adjustable
regulator, a datasheet table, two constraints on one field and a build, together."""
from __future__ import annotations

import itertools

import pytest
from silkroute.authoring.authoring.design_orchestrator import synthesize_design
from silkroute.authoring.authoring.filter_synth_opamp_select import (
    REFERENCE_OPAMPS,
    opamp_model,
)
from silkroute.parts.footprints.supply import DEFAULT_SUPPLY_ORDER, _merge_candidates
from silkroute.parts.footprints.triage import triage_parts

MODES = ("lexicographic", "weighted", "pareto")
VOUT, VMAX, KIND = ("Voltage - Output (Min/Fixed)", "Voltage - Output (Max)", "Output Type")


def _listing(mpn: str, params: dict, price: float = 1.0, *, source: str = "digikey",
             breaks: list | None = None, moq: int = 1, stock: int = 100_000) -> dict:
    return {"mpn": mpn, "source": source, "unit_price": price, "currency": "USD",
            "quantity_available": stock, "product_status": "Active", "parameters": params,
            "minimum_order_quantity": moq,
            "price_breaks": breaks or [{"qty": moq, "unit_price": price}]}


def _merged(*rows: dict) -> dict:
    (cand,) = _merge_candidates(list(rows), DEFAULT_SUPPLY_ORDER)
    return cand


def _con(field: str, op: str, value, unit: str) -> dict:
    return {"field": field, "op": op, "value": value, "unit": unit}


def _split(res: dict) -> dict:
    return {k: sorted(e["candidate"]["mpn"] for e in res[k])
            for k in ("meets", "marginal", "fails")}


def _amps(mpn: str, *by_vendor: str, **kw) -> dict:
    return _merged(*(_listing(mpn, {"Current - Output": amps}, source=source, **kw)
                     for source, amps in zip(("digikey", "mouser"), by_vendor, strict=False)))


# -- vendors that disagree, and two constraints on the field --------------------

FLOOR, CAP = _con("output_current", ">=", 2, "A"), _con("output_current", "<=", 4, "A")


@pytest.mark.parametrize("cons", list(itertools.permutations([FLOOR, CAP])))
@pytest.mark.parametrize("values,statuses", [
    (("3A", "1A"), {">=": "fails", "<=": "meets"}),
    (("3A", "6A"), {">=": "meets", "<=": "fails"}),
    (("1A", "6A"), {">=": "fails", "<=": "fails"}),
    (("2.5A", "3A"), {">=": "meets", "<=": "meets"})])
def test_each_constraint_judges_the_vendor_value_that_is_worst_for_it(cons, values, statuses):
    res = triage_parts({"part_class": "buck", "constraints": list(cons)}, [_amps("P", *values)])
    (row,) = res["meets"] + res["marginal"] + res["fails"]
    checks = row["evaluation"]["checks"]
    assert [c["op"] for c in checks] == [c["op"] for c in cons]
    assert {c["op"]: c["status"] for c in checks} == statuses
    assert all("vendors differ: digikey" in c["note"] for c in checks)


@pytest.mark.parametrize("ranking", MODES)
@pytest.mark.parametrize("cons", list(itertools.permutations([FLOOR, CAP])))
def test_the_ranking_takes_the_worst_value_for_the_constraint_it_ranks_by(ranking, cons):
    """More current is better, so the floor ranks: DIFF counts as its 2.5 A, however
    the spec lists the two."""
    parts = [_amps("DIFF", "2.5A", "3.8A"), _amps("SURE", "3A")]
    res = triage_parts({"part_class": "buck", "constraints": list(cons),
                        "priorities": ["output_current"]}, parts, ranking=ranking)
    assert [r["candidate"]["mpn"] for r in res["ranked"]] == ["SURE", "DIFF"]


def test_a_build_judges_and_buys_what_the_vendors_disagree_on():
    """The restated price and stock leave the disagreement in place, in a build and
    in the one-off ranking's check of what a build would pick."""
    reel = [{"qty": 1, "unit_price": 0.9}, {"qty": 1000, "unit_price": 0.2}]
    doubt = _merged(_listing("DOUBT", {"Current - Output": "3A"}, 0.9, breaks=reel),
                    _listing("DOUBT", {"Current - Output": "500mA"}, 1.2, source="mouser"))
    sure = _listing("SURE", {"Current - Output": "3A"}, 0.8)
    spec = {"part_class": "buck", "constraints": [FLOOR], "priorities": ["price"]}
    res = triage_parts({**spec, "build": {"boards": 5000}}, [doubt, sure])
    assert _split(res) == {"meets": ["SURE"], "marginal": [], "fails": ["DOUBT"]}
    assert res["fails"][0]["purchase"]["unit_price"] == 0.2
    one_off = triage_parts(spec, [doubt, sure])
    assert one_off["best"]["mpn"] == "SURE" and "warnings" not in one_off


# -- an adjustable part's output voltage ----------------------------------------

def _reg(mpn: str, low: str, high: str = "-", kind: str = "-", **kw) -> dict:
    return _listing(mpn, {VOUT: low, VMAX: high, KIND: kind}, **kw)


ADJ = _reg("ADJ", "0.6V", "5.5V", "Adjustable")
FIX = _reg("FIX", "1.8V", kind="Fixed", price=2.0)
OFF = _reg("OFF", "1.75V", kind="Fixed")
FAR = _reg("FAR", "3.3V", kind="Fixed")
RAILS = [
    [_con("output_voltage", "==", 1800, "mV")], [_con("output_voltage", "range", [1.7, 1.9], "V")],
    [_con("output_voltage", ">=", 1.7, "V"), _con("output_voltage", "<=", 1900, "mV")],
    [_con("output_voltage", "<=", 1.9, "V"), _con("output_voltage", "==", 1.8, "V")]]


@pytest.mark.parametrize("ranking", MODES)
@pytest.mark.parametrize("cons", RAILS)
@pytest.mark.parametrize("build", [{}, {"build": {"boards": 1000}}])
def test_the_rail_ranks_a_fixed_and_an_adjustable_part_alike(ranking, cons, build):
    spec = {"part_class": "buck", "constraints": cons,
            "priorities": ["output_voltage", "price"], **build}
    res = triage_parts(spec, [OFF, FAR, FIX, ADJ], ranking=ranking)
    assert [r["candidate"]["mpn"] for r in res["ranked"]] == ["ADJ", "FIX", "OFF"]
    assert _split(res)["fails"] == ["FAR"]


def test_a_one_sided_limit_in_another_unit_does_not_warn_of_rounding():
    three = _reg("X", "3.3V", kind="Fixed")
    res = triage_parts({"part_class": "ldo", "constraints": [
        _con("output_voltage", "<=", 3300, "mV")]}, [three])
    assert _split(res)["meets"] == ["X"] and "warnings" not in res


def _table(mpn: str, *rows: dict) -> dict:
    return {"format": "kicad_mcp.electrical_characteristics/1", "mpn": mpn,
            "part_class": "ldo", "origin": "test", "reviewed": True, "parameters": [
                {"parameter": r["quantity"], "page": 1, **r} for r in rows]}


@pytest.mark.parametrize("ranking", MODES)
def test_datasheet_rows_and_the_rail_are_read_together(ranking):
    """A table's rows judge the current, not what an adjustable part can be set to;
    a fixed part's output is read from its own limits, for each constraint."""
    cons = [_con("output_voltage", ">=", 1.7, "V"), _con("output_voltage", "<=", 1.9, "V"),
            _con("quiescent_current", "<=", 10, "uA")]
    tables = [
        _table("ADJ", {"quantity": "output_voltage", "typ": 0.6, "unit": "V"},
               {"quantity": "quiescent_current", "typ": 2, "max": 5, "unit": "uA"}),
        _table("FIX", {"quantity": "output_voltage", "min": 1.6, "typ": 1.8, "max": 1.85,
                       "unit": "V"},
               {"quantity": "quiescent_current", "typ": 2, "max": 5, "unit": "uA"})]
    res = triage_parts({"part_class": "ldo", "constraints": cons,
                        "priorities": ["output_voltage"]}, [FIX, ADJ], ranking=ranking,
                       electrical_characteristics=tables)
    assert _split(res)["meets"] == ["ADJ"]
    fix = next(e for k in ("marginal", "fails") for e in res[k])
    assert [c["status"] for c in fix["evaluation"]["checks"]] == ["marginal", "meets", "meets"]
    adj = res["meets"][0]
    assert adj["field_sources"]["output_voltage"] == {"source": "distributor"}
    assert adj["field_sources"]["quiescent_current"]["source"] == "datasheet"


def test_a_datasheet_value_settles_what_the_vendors_disagree_on():
    cand = _amps("P", "3A", "500mA")
    spec = {"part_class": "ldo", "constraints": [_con("output_current", ">=", 2, "A")]}
    assert _split(triage_parts(spec, [cand]))["fails"] == ["P"]
    res = triage_parts(spec, [cand], electrical_characteristics=_table(
        "P", {"quantity": "output_current", "min": 3, "unit": "A"}))
    (chk,) = res["meets"][0]["evaluation"]["checks"]
    assert "vendors differ" not in chk["note"] and "datasheet" in chk["note"]


# -- an op-amp two vendors describe differently ---------------------------------

SPAN_MIN, SPAN_MAX = "Voltage - Supply Span (Min)", "Voltage - Supply Span (Max)"


def _opamp(**second) -> dict:
    """AD8628 at DigiKey, merged with a Mouser listing that says ``second``."""
    part = next(p for p in REFERENCE_OPAMPS if p["mpn"] == "AD8628")
    return _merged(_listing("AD8628", dict(part["parameters"])),
                   _listing("AD8628", {**part["parameters"], **second}, source="mouser"))


@pytest.mark.parametrize("second,key,want", [
    ({}, "supply_min_v", 2.7), ({SPAN_MIN: "4.5 V"}, "supply_min_v", 4.5),
    ({SPAN_MIN: "1.8 V"}, "supply_min_v", 2.7), ({SPAN_MAX: "3 V"}, "supply_max_v", 3.0),
    ({"Slew Rate": "0.1V/us"}, "slew_v_per_us", 0.1),
    ({"Output Type": "Push-Pull"}, "rail_to_rail_output", False)])
def test_the_filter_check_uses_the_least_favourable_op_amp_figure(second, key, want):
    assert opamp_model(_opamp(**second), {"vcc": 3.3, "vee": 0.0})[key] == pytest.approx(want)


@pytest.mark.parametrize("second,picked", [({}, True), ({SPAN_MIN: "4.5 V"}, False)])
def test_a_design_does_not_pick_an_op_amp_one_vendor_rules_out(second, picked):
    req = {"bode_mask": {"kind": "lowpass", "cutoff_hz": 1e3, "stopband_hz": 10e3,
                         "stopband_atten_db": 40},
           "gain_db": 6, "signal": {"v_peak": 0.7, "f_max_hz": 1e3},
           "constraints": {"supplies_v": [3.3]}}
    cand = _opamp(**second)
    # one vendor leaves the maximum out, so triage alone has no span to judge
    cand["parameters"].pop(SPAN_MAX)
    res = synthesize_design(req, part_selection="triage", part_candidates={"opamp": [cand]})
    assert res["part_selection"]["selections"][0]["selected"] is picked


# -- the verdict of a triage (#589) ---------------------------------------------

@pytest.mark.parametrize("values,verdict", [(("3A", "2.5A"), True), (("3A", "1.9A"), False),
                                            (("3A", "500mA"), False)])
def test_the_verdict_counts_the_worst_vendor_value(values, verdict):
    res = triage_parts({"part_class": "buck", "constraints": [FLOOR]}, [_amps("P", *values)])
    assert res["ok"] is True and res["selection_ok"] is verdict


def test_the_verdict_is_that_of_the_build():
    """A part that meets the spec one piece at a time but cannot fill the build."""
    spec = {"part_class": "buck", "constraints": [FLOOR]}
    few = [_amps("P", "3A", stock=50)]
    assert triage_parts(spec, few)["selection_ok"] is True
    assert triage_parts({**spec, "build": {"boards": 100}}, few)["selection_ok"] is False


@pytest.mark.parametrize("ranking", MODES)
def test_the_verdict_on_a_rail_an_adjustable_part_is_set_to(ranking):
    spec = {"part_class": "buck", "constraints": RAILS[0]}
    assert triage_parts(spec, [ADJ], ranking=ranking)["selection_ok"] is True
    assert triage_parts(spec, [OFF, FAR], ranking=ranking)["selection_ok"] is False
