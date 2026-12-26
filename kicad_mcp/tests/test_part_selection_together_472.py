"""Where #577-#583 meet: a value two vendors disagree on, an adjustable
regulator, a datasheet table, two constraints on one field and a build, together."""
from __future__ import annotations

import itertools

import pytest
from silkrein.authoring.authoring.design_orchestrator import synthesize_design
from silkrein.authoring.authoring.filter_synth_opamp_select import (
    REFERENCE_OPAMPS,
    opamp_model,
)
from silkrein.parts.footprints.supply import DEFAULT_SUPPLY_ORDER, _merge_candidates
from silkrein.parts.footprints.triage import triage_parts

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
    [_con("output_voltage", "range", [1.71, 1.89], "V")],     # middle: 1.7999999999999998
    [_con("output_voltage", ">=", 1.7, "V"), _con("output_voltage", "<=", 1900, "mV")],
    [_con("output_voltage", "<=", 1.9, "V"), _con("output_voltage", "==", 1.8, "V")]]


@pytest.mark.parametrize("ranking", MODES)
@pytest.mark.parametrize("cons", RAILS)
@pytest.mark.parametrize("build", [{}, {"build": {"boards": 1000}}])
def test_the_rail_ranks_a_fixed_and_an_adjustable_part_alike(ranking, cons, build):
    spec = {"part_class": "buck", "constraints": cons,
            "priorities": ["output_voltage", "price"], **build}
    res = triage_parts(spec, [OFF, FAR, FIX, ADJ], ranking=ranking)
    # In a weighted ranking 1.75 V, inside a range that is asked for, at half the price
    # beats 1.8 V (#713); of a target of 1.8 V it is 2.8 % off and behind, as in turn
    window = ranking == "weighted" and all(c["op"] != "==" for c in cons)
    assert [r["candidate"]["mpn"] for r in res["ranked"]] == (
        ["ADJ", "OFF", "FIX"] if window else ["ADJ", "FIX", "OFF"])
    assert _split(res)["fails"] == ["FAR"]


@pytest.mark.parametrize("ranking", MODES)
@pytest.mark.parametrize("volts,cons", [
    (volts, cons) for volts in (0.9, 1.05, 1.2, 1.8, 2.8, 3.3) for cons in (
        [_con("output_voltage", "==", round(volts * 1000), "mV")],
        *([_con("output_voltage", "range", [round(volts * (1 - t), 4), round(volts * (1 + t), 4)],
                "V")] for t in (0.02, 0.05, 0.1)))])
def test_float_rounding_does_not_outrank_price(ranking, volts, cons):
    """3300 mV is 3.3000000000000003 V, which an adjustable part is set to and a
    fixed 3.3 V part missed by 4e-16: the dear part won on 'better output_voltage'."""
    cheap = _reg("CHEAP", f"{volts}V", kind="Fixed", price=0.1)
    dear = _reg("DEAR", "0.6V", "5.5V", "Adjustable", price=5.0)
    res = triage_parts({"part_class": "ldo", "constraints": cons,
                        "priorities": ["output_voltage", "price"]}, [dear, cheap],
                       ranking=ranking)
    assert res["best"]["mpn"] == "CHEAP" and "output_voltage" not in res["rationale"]


@pytest.mark.parametrize("ranking", MODES)
def test_one_value_in_two_units_is_a_tie_that_price_decides(ranking):
    parts = [_listing("DEAR", {"Current - Quiescent (Iq)": "900nA"}, 5.0),
             _listing("CHEAP", {"Current - Quiescent (Iq)": "0.9uA"}, 0.1)]
    res = triage_parts({"part_class": "ldo", "constraints": [],
                        "priorities": ["quiescent_current", "price"]}, parts, ranking=ranking)
    assert res["best"]["mpn"] == "CHEAP" and "quiescent_current" not in res["rationale"]


@pytest.mark.parametrize("ranking", MODES)
@pytest.mark.parametrize("table", [False, True])
@pytest.mark.parametrize("op,volts,first,output", [
    ("==", 1.8, "X", "adjustable"), (">=", 1.7, "Z", "fixed")])
def test_which_vendor_is_cheaper_does_not_say_if_a_part_is_adjustable(
        ranking, table, op, volts, first, output):
    """One vendor calls X fixed at 1.8 V, the other adjustable. The cheaper one's
    word was taken, and with 'fixed' the table's 0.6 V reference rejected X."""
    z = _reg("Z", "2.5V", kind="Fixed", price=0.95)
    extra = {"electrical_characteristics": _table(
        "X", {"quantity": "output_voltage", "typ": 0.6, "unit": "V"})} if table else {}
    seen = []
    for fixed_at, adjustable_at in ((0.9, 1.0), (1.0, 0.9)):
        x = _merged(_reg("X", "1.8V", kind="Fixed", price=fixed_at),
                    _reg("X", "0.6V", "5.5V", "Adjustable", price=adjustable_at, source="mouser"))
        res = triage_parts({"part_class": "ldo", "priorities": ["output_voltage"],
                            "constraints": [_con("output_voltage", op, volts, "V")]},
                           [x, z], ranking=ranking, **extra)
        (row,) = [e for e in res["meets"] if e["candidate"]["mpn"] == "X"]
        assert "vendors differ" in row["evaluation"]["checks"][0]["note"]
        if ranking == "lexicographic":
            assert res["best"]["mpn"] == first
        seen.append((row["output"]["kind"], row["evaluation"]["checks"][0]["actual"],
                     (res["best"] or {}).get("mpn")))
    assert seen[0] == seen[1] and seen[0][0] == output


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


# -- which offer, and which part ------------------------------------------------

def test_one_piece_is_bought_at_the_offer_that_is_cheapest_once_converted():
    """0.95 EUR is a smaller number than 1.00 USD and a higher price."""
    rows = [_listing("P", {}, 1.0), {**_listing("P", {}, 0.95, source="mouser"),
                                     "currency": "EUR"}]
    other = _listing("Q", {}, 1.1)
    spec = {"part_class": "buck", "constraints": [], "priorities": ["price"],
            "currency": {"base": "USD", "rates": {"EUR": 1.25}},
            "availability": {"min_stock": 1, "max_unit_price": 1.1}}
    for some in (rows, rows[::-1]):
        res = triage_parts(spec, [_merged(*some), other])
        assert res["best"]["mpn"] == "P" and _split(res)["fails"] == []
        assert "1 USD vs 1.1 USD" in res["rationale"]


def test_the_merge_does_not_compare_prices_in_two_currencies():
    euro = {**_listing("P", {}, 0.95, source="mouser"), "currency": "EUR"}
    assert _merged(euro, _listing("P", {}, 1.0))["currency"] == "USD"      # DigiKey first
    # two currencies at one vendor: the row order must not decide
    usd = {**euro, "currency": "USD"}
    assert _merged(euro, usd)["currency"] == _merged(usd, euro)["currency"]


@pytest.mark.parametrize("reel", [{"price": 0.6}, {"price": 0.4, "source": "digikey"}])
@pytest.mark.parametrize("build", [{}, {"build": {"boards": 1}}])
def test_a_minimum_order_cap_is_met_by_any_offer_within_it(reel, build):
    """Two rows at one price were read in the order given, and a cheaper reel at a
    second vendor hid the cut tape."""
    rows = [_listing("P", {}, moq=3000, stock=9000, **{"source": "mouser", **reel}),
            _listing("P", {}, 0.6, source="mouser", stock=900)]
    for some in (rows, rows[::-1]):
        res = triage_parts({"part_class": "buck", "constraints": [], "priorities": ["price"],
                            "availability": {"min_stock": 1, "max_moq": 10}, **build},
                           [_merged(*some)])
        assert _split(res)["meets"] == ["P"]


def test_the_stock_floor_is_met_by_any_offer_that_reaches_it():
    part = _merged(_listing("P", {}, 0.5, stock=50),
                   _listing("P", {}, 0.6, source="mouser", stock=5000))
    spec = {"part_class": "buck", "constraints": [], "priorities": ["price"],
            "availability": {"min_stock": 700, "max_unit_price": 0.55}}
    (row,) = triage_parts(spec, [part])["fails"]
    checks = {c["field"]: (c["status"], c["actual"]) for c in row["evaluation"]["checks"]}
    assert checks["stock"] == ("meets", "5000")
    assert checks["price"] == ("fails", "0.6")          # that offer's own price


def test_without_rates_no_offer_in_another_currency_stands_in():
    """0.50 EUR would be ranked against the dollar prices as 0.50."""
    euro = {**_listing("P", {}, 0.5, source="mouser"), "currency": "EUR"}
    spec = {"part_class": "buck", "constraints": [], "priorities": ["price"],
            "availability": {"min_stock": 700}}
    res = triage_parts(spec, [_merged(_listing("P", {}, 0.7, stock=50), euro),
                              _listing("Q", {}, 0.6)])
    assert _split(res)["fails"] == ["P"] and res["best"]["mpn"] == "Q"


@pytest.mark.parametrize("volts,verdict", [(1.2, ["REG1117-1.2"]), (12, ["REG1117-12"])])
def test_part_numbers_that_differ_in_the_decimal_point_are_two_parts(volts, verdict):
    parts = _merge_candidates([_reg("REG1117-1.2", "1.2V", kind="Fixed", stock=100),
                               _reg("REG1117-12", "12V", kind="Fixed", stock=5000),
                               _reg("reg1117 1.2", "1.2V", kind="Fixed", source="mouser")],
                              DEFAULT_SUPPLY_ORDER)
    spec = {"part_class": "ldo", "constraints": [_con("output_voltage", "==", volts, "V")]}
    assert _split(triage_parts(spec, parts))["meets"] == verdict
    offers = {o["mpn"] for p in parts if p["mpn"] == "REG1117-1.2" for o in p["vendor_offers"]}
    assert offers == {"REG1117-1.2", "reg1117 1.2"}


def test_a_datasheet_table_is_not_read_for_the_part_with_another_decimal_point():
    table = _table("SMBJ5.0A", {"quantity": "output_current", "min": 3, "unit": "A"})
    spec = {"part_class": "ldo", "constraints": [_con("output_current", ">=", 2, "A")]}
    res = triage_parts(spec, [_listing("SMBJ5.0A", {}), _listing("SMBJ50A", {})],
                       electrical_characteristics=table)
    assert _split(res) == {"meets": ["SMBJ5.0A"], "marginal": ["SMBJ50A"], "fails": []}


# -- behaviours that nothing else would miss ------------------------------------

@pytest.mark.parametrize("cons", list(itertools.permutations([
    _con("gain_bandwidth_hz", ">=", 15, "MHz"), _con("gain_bandwidth_hz", "<=", 50, "MHz")])))
def test_datasheet_rows_are_chosen_by_the_constraint_that_ranks(cons):
    """P is 40 MHz at 5 V and 20 MHz at 1.8 V: ranked as its 20, below Q's 25."""
    def row(typ, conditions=None):
        return {"quantity": "gain_bandwidth_hz", "typ": typ, "unit": "MHz",
                "conditions": conditions}
    res = triage_parts({"part_class": "opamp", "constraints": list(cons),
                        "priorities": ["gain_bandwidth_hz"]},
                       [_listing("P", {}), _listing("Q", {})], electrical_characteristics=[
                           _table("P", row(40, "VS = 5 V"), row(20, "VS = 1.8 V")),
                           _table("Q", row(25))])
    assert [r["candidate"]["mpn"] for r in res["ranked"]] == ["Q", "P"]


def test_a_spec_of_availability_alone_still_has_a_verdict():
    spec = {"part_class": "buck", "constraints": [], "availability": {"min_stock": 1000}}
    res = triage_parts(spec, [_listing("P", {}, stock=5)])
    assert _split(res)["fails"] == ["P"] and res["selection_ok"] is False
