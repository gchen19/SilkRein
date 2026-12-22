"""#582: one ``output_voltage`` constraint accepts every regulator that can produce
the rail, fixed or adjustable, and says which kind each one is."""
from __future__ import annotations

import pytest
from silkroute.parts.footprints.alternates import find_alternates
from silkroute.parts.footprints.digikey_parametric import build_parameter_filter_requests
from silkroute.parts.footprints.supply import DEFAULT_SUPPLY_ORDER, _merge_candidates
from silkroute.parts.footprints.triage import Constraint, triage_parts

CLASSES = ("buck", "ldo")
MODES = ("lexicographic", "weighted", "pareto")


def _reg(mpn: str, low: str, high: str | None = None, kind: str | None = None, **extra) -> dict:
    params = {"Voltage - Output (Min/Fixed)": low, "Voltage - Output (Max)": high or "-",
              "Output Type": kind or "-"}
    return {"mpn": mpn, "parameters": params, "quantity_available": 100,
            "unit_price": 1.0, "currency": "USD", "product_status": "Active", **extra}


FIX18 = _reg("FIX18", "1.8V", kind="Fixed")
FIX12 = _reg("FIX12", "1.2V", kind="Fixed")
ADJ = _reg("ADJ", "0.6V", "5.5V", "Adjustable")
PARTS = [FIX18, FIX12, ADJ]


def _spec(part_class: str, *cons: tuple, **more) -> dict:
    return {"part_class": part_class, "constraints": [
        {"field": f, "op": op, "value": v, "unit": "V"} for f, op, v in cons], **more}


def _split(res: dict) -> dict:
    return {k: sorted(e["candidate"]["mpn"] for e in res[k])
            for k in ("meets", "marginal", "fails")}


def _entry(res: dict, mpn: str) -> dict:
    return next(e for k in ("meets", "marginal", "fails") for e in res[k]
                if e["candidate"]["mpn"] == mpn)


@pytest.mark.parametrize("part_class", CLASSES)
@pytest.mark.parametrize("typed", [True, False])
def test_one_constraint_accepts_fixed_and_adjustable(part_class, typed):
    parts = PARTS if typed else [
        {**p, "parameters": {**p["parameters"], "Output Type": "-"}} for p in PARTS]
    res = triage_parts(_spec(part_class, ("output_voltage", "==", 1.8)), parts)
    assert _split(res) == {"meets": ["ADJ", "FIX18"], "marginal": [], "fails": ["FIX12"]}
    adj, fixed = _entry(res, "ADJ"), _entry(res, "FIX18")
    assert (adj["output"]["kind"], adj["output"]["voltage"]) == ("adjustable", "0.6 V ~ 5.5 V")
    assert "resistors" in adj["output"]["note"]
    assert (fixed["output"]["kind"], fixed["output"]["voltage"]) == ("fixed", "1.8 V")
    assert ("assumed" in fixed["output"].get("note", "")) == (not typed)
    assert "adjustable, 0.6 V ~ 5.5 V" in adj["evaluation"]["checks"][0]["note"]


@pytest.mark.parametrize("op,value,meets", [
    ("==", 0.6, ["ADJ"]),
    ("range", [1.7, 1.9], ["ADJ", "FIX18"]),
    ("range", [5.0, 6.0], ["ADJ"]),                   # can be set inside the window
    ("==", 12, []),
])
@pytest.mark.parametrize("part_class", CLASSES)
def test_other_rails(part_class, op, value, meets):
    res = triage_parts(_spec(part_class, ("output_voltage", op, value)), PARTS)
    assert _split(res)["meets"] == meets


def test_a_floor_and_a_ceiling_no_longer_leave_a_fixed_part_marginal():
    res = triage_parts(_spec("buck", ("output_voltage", "<=", 1.8),
                             ("output_voltage_max", ">=", 1.8)), PARTS)
    assert _split(res) == {"meets": ["ADJ", "FIX18"], "marginal": [], "fails": ["FIX12"]}


@pytest.mark.parametrize("part_class", CLASSES)
def test_a_one_sided_constraint_warns_about_parts_fixed_elsewhere(part_class):
    res = triage_parts(_spec(part_class, ("output_voltage", "<=", 1.8)), PARTS)
    (warning,) = [w for w in res["warnings"] if "output_voltage" in w]
    assert "FIX12 (1.2 V)" in warning
    assert "FIX18" not in warning
    exact = triage_parts(_spec(part_class, ("output_voltage", "==", 1.8)), PARTS)
    assert "warnings" not in exact


@pytest.mark.parametrize("part_class", CLASSES)
def test_a_window_does_not_warn(part_class):
    res = triage_parts(_spec(part_class, ("output_voltage", ">=", 1.7),
                             ("output_voltage", "<=", 1.9)), PARTS)
    assert _split(res) == {"meets": ["ADJ", "FIX18"], "marginal": [], "fails": ["FIX12"]}
    assert "warnings" not in res


@pytest.mark.parametrize("value,status", [(0.6, "meets"), (1.8, "marginal"), (0.4, "fails")])
def test_an_adjustable_part_without_a_maximum_is_not_passed(value, status):
    res = triage_parts(_spec("ldo", ("output_voltage", "==", value)),
                       [_reg("A", "0.6V", kind="Adjustable")])
    chk = _entry(res, "A")["evaluation"]["checks"][0]
    assert chk["status"] == status
    assert "maximum not published" in chk["actual"]


def test_a_negative_rail():
    res = triage_parts(_spec("ldo", ("output_voltage", "==", -5)),
                       [_reg("NEG", "-1.2V", "-37V", "Adjustable")])
    assert _split(res)["meets"] == ["NEG"]


@pytest.mark.parametrize("ranking", MODES)
def test_an_adjustable_part_ranks_level_with_a_fixed_one_at_the_rail(ranking):
    near = _reg("NEAR", "1.75V", kind="Fixed")
    res = triage_parts(_spec("buck", ("output_voltage", "==", 1.8),
                             priorities=["output_voltage", "price"]),
                       [near, {**FIX18, "unit_price": 2.0}, ADJ], ranking=ranking)
    assert [r["candidate"]["mpn"] for r in res["ranked"]] == ["ADJ", "FIX18", "NEAR"]


def test_vendors_that_differ_on_the_kind_are_judged_on_the_worse():
    merged = _merge_candidates([{**ADJ, "mpn": "X", "source": "digikey"},
                                {**FIX12, "mpn": "X", "source": "mouser"}], DEFAULT_SUPPLY_ORDER)
    res = triage_parts(_spec("buck", ("output_voltage", "==", 1.8)), merged)
    (row,) = res["fails"]
    assert row["output"] == {"kind": "fixed", "voltage": "1.2 V"}
    assert "vendors differ" in row["evaluation"]["checks"][0]["note"]


def test_a_datasheet_fixed_voltage_does_not_replace_an_adjustable_range():
    table = {"format": "kicad_mcp.electrical_characteristics/1", "mpn": "ADJ",
             "part_class": "ldo", "origin": "test", "reviewed": True, "parameters": [
                 {"parameter": "VOUT", "quantity": "output_voltage", "typ": 0.6, "unit": "V",
                  "page": 5}]}
    res = triage_parts(_spec("ldo", ("output_voltage", "==", 1.8)), [ADJ],
                       electrical_characteristics=table)
    assert res["datasheet"]["tables"] == 1, res["datasheet"]
    assert _split(res)["meets"] == ["ADJ"]


def test_the_digikey_filter_keeps_references_below_the_rail():
    options = [{"parameter_id": 1, "name": "Voltage - Output (Min/Fixed)", "values": [
        {"id": t, "text": t} for t in ("0.6V", "1.8V", "3.3V")]}]
    requests, pushed, _ = build_parameter_filter_requests(
        "buck", [Constraint("output_voltage", "==", 1.8, "V")], options)
    assert pushed == ["output_voltage"]
    assert [v["Id"] for v in requests[0]["FilterValues"]] == ["0.6V", "1.8V"]


# -- alternates: the board's divider was chosen for the original --------------

NEG = _reg("NEG", "-1.2V", "-37V", "Adjustable")


@pytest.mark.parametrize("original,candidate,status", [
    (FIX18, _reg("C", "1.8V", kind="Fixed"), "meets"),
    (FIX18, ADJ, "fails"),
    (ADJ, FIX18, "fails"),
    (ADJ, _reg("C", "0.6V", "6V", "Adjustable"), "meets"),
    (ADJ, _reg("C", "0.8V", "6V", "Adjustable"), "fails"),     # another reference
    (ADJ, _reg("C", "0.6V", "3.6V", "Adjustable"), "fails"),
    (ADJ, _reg("C", "0.6V", kind="Adjustable"), "unknown"),
    # a negative rail: the reference is the end nearest zero
    (NEG, {**NEG, "mpn": "C"}, "meets"), (NEG, _reg("C", "-1.2V", "-40V", "Adjustable"), "meets"),
    (NEG, _reg("C", "-1.2V", "-27V", "Adjustable"), "fails"),
    (NEG, _reg("C", "-2.5V", "-37V", "Adjustable"), "fails"),
])
def test_an_alternate_must_give_the_same_output_on_the_same_board(original, candidate, status):
    (row,) = find_alternates(original, [candidate], part_class="buck",
                             key_parameters=["output_voltage"])["alternates"]
    assert row["parameters"]["status"] == status


def _packaged(part: dict, package: str) -> dict:
    return {**part, "parameters": {**part["parameters"], "Supplier Device Package": package,
                                   "Current - Output": "3A"}}


RAIL = ("output_voltage", "==", 1.8)
NEED_2A = {"part_class": "buck", "constraints": [
    {"field": "output_current", "op": ">=", "value": 2, "unit": "A"}]}


@pytest.mark.parametrize("requirement", [NEED_2A, _spec("buck", RAIL)])
@pytest.mark.parametrize("original,candidate", [
    (FIX18, ADJ), (ADJ, FIX18), (ADJ, _reg("C", "0.8V", "6V", "Adjustable"))])
@pytest.mark.parametrize("package,cls,status", [
    ("SOT-23-5", "no", "fails"),
    ("8-SOIC", "functional", "meets"),          # the layout changes anyway
    ("", "unknown", "unknown"),
])
def test_another_feedback_network_only_matters_on_the_same_footprint(
        requirement, original, candidate, package, cls, status):
    (row,) = find_alternates(_packaged(original, "SOT-23-5"), [_packaged(candidate, package)],
                             requirement=requirement)["alternates"]
    assert (row["class"], row["parameters"]["status"]) == (cls, status)
    assert ("feedback network" in row["parameters"].get("note", "")) == (cls == "functional")


@pytest.mark.parametrize("package", ["SOT-23-5", "8-SOIC"])
@pytest.mark.parametrize("high,at_rail", [("5V", "meets"), ("3.6V", "meets"),
                                          ("1.5V", "fails"), (None, "marginal")])
def test_a_requirement_not_the_original_says_how_high_an_adjustable_part_must_go(
        package, high, at_rail):
    cand = _packaged(_reg("C", "0.6V", high, "Adjustable"), package)
    for requirement, status in ((NEED_2A, "meets"), (_spec("buck", RAIL), at_rail)):
        (row,) = find_alternates(_packaged(ADJ, "SOT-23-5"), [cand],
                                 requirement=requirement)["alternates"]
        assert row["parameters"]["status"] == status
        assert "note" not in row["parameters"]


@pytest.mark.parametrize("low,high,status", [
    ("-1.2V", "-40V", "meets"), ("-1.2V", "-27V", "meets"), ("-2.5V", "-37V", "fails")])
def test_the_reference_of_a_negative_part_is_compared_under_a_requirement(low, high, status):
    (row,) = find_alternates(
        _packaged(NEG, "TO-263"), [_packaged(_reg("C", low, high, "Adjustable"), "TO-263")],
        requirement=_spec("ldo", ("output_voltage", "==", -5)))["alternates"]
    assert row["parameters"]["status"] == status


@pytest.mark.parametrize("fixed,adjustable", [("digikey", "mouser"), ("mouser", "digikey")])
def test_no_vendor_is_said_to_state_a_maximum_it_did_not(fixed, adjustable):
    other = _reg("X", "0.8V", "5V", "Adjustable")
    cand, = _merge_candidates([{**_reg("X", "3.3V", kind="Fixed"), "source": fixed},
                               {**other, "source": adjustable}], DEFAULT_SUPPLY_ORDER)
    (row,) = triage_parts(_spec("ldo", ("output_voltage", "==", 1.8)), [cand])["fails"]
    note = row["evaluation"]["checks"][0]["note"]
    assert f"{fixed} 3.3V Fixed" in note
    assert f"{adjustable} 0.8V ~ 5V Adjustable" in note
    # a maximum taken from the other vendor is credited to both
    cand, = _merge_candidates([{**_reg("X", "0.6V", kind="Adjustable"), "source": fixed},
                               {**other, "source": adjustable}], DEFAULT_SUPPLY_ORDER)
    (row,) = triage_parts(_spec("ldo", ("output_voltage", "==", 0.7)), [cand])["fails"]
    assert (f"{fixed} and {adjustable} 0.6V ~ 5V Adjustable"
            in row["evaluation"]["checks"][0]["note"])


def test_a_part_only_assumed_to_be_fixed_is_undecided():
    cand = _packaged(_reg("C", "0.6V"), "SOT-23-5")
    (row,) = find_alternates(_packaged(ADJ, "SOT-23-5"), [cand],
                             requirement=NEED_2A)["alternates"]
    assert row["parameters"]["status"] == "unknown"
