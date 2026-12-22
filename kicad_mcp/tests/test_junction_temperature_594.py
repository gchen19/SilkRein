"""#594 — loss and junction temperature per candidate at the operating point.

Offline. Most tests use a board model of a fixed resistance, so that the arithmetic can be
followed; the "done when" ones use the repository's own solver."""
from __future__ import annotations

import itertools
import math

import pytest
from silkroute.authoring.authoring.part_thermal import (
    BOARD_SOLVER,
    resolve_part_thermal,
)
from silkroute.authoring.authoring.power_synthesis import synthesize_power_tree
from silkroute.parts.extraction import electrical_characteristics as EC
from silkroute.parts.footprints.triage_board import Board, BoardSolver
from silkroute.parts.footprints.triage_junction import settle
from silkroute.parts.footprints.triage_loss import LOSS_CLASSES
from silkroute.parts.footprints.triage_ties import TIE_RULE

from kicad_mcp.footprints.triage import triage_parts

BOARD = {"area": {"value": 2500, "unit": "mm2"}, "layers": 4,
         "outer_copper": {"value": 35, "unit": "um"},
         "inner_copper": {"value": 17.5, "unit": "um"},
         "vias": {"count": 9, "drill": {"value": 0.3, "unit": "mm"}}}


def flat(k_w: float = 40.0, band: float = 25.0) -> BoardSolver:
    return BoardSolver(theta=lambda *_: k_w, band_pct=band)


def pad(**kw) -> dict:
    return {"exposed_pad": {"size": [2.0, 2.0], "unit": "mm"},
            "theta_jc_bottom": {"value": 0, "unit": "K/W"},
            "junction_max": {"value": 125, "unit": "C"}, **kw}


def part(mpn: str, package: str = "DFN-8 (3x3)", price: float = 1.0, **params) -> dict:
    return {"mpn": mpn, "quantity_available": 100, "unit_price": price,
            "product_status": "Active",
            "parameters": {"Supplier Device Package": package, **params}}


def ldo(mpn: str, package: str = "DFN-8 (3x3)", iq: str | None = "50uA", **kw) -> dict:
    return part(mpn, package, **{
        "Voltage - Output (Min/Fixed)": "3.3V", "Output Type": "Fixed",
        "Current - Output": "1A", "Voltage - Input (Max)": "20V",
        **({"Current - Quiescent (Iq)": iq} if iq else {})}, **kw)


def q(value, unit) -> dict:
    return {"value": value, "unit": unit}


def span(low, high, unit) -> dict:
    return {"min": low, "max": high, "unit": unit}


POINT = {"input_voltage": q(5, "V"), "output_voltage": q(3.3, "V"),
         "load_current": q(0.5, "A"), "ambient": q(50, "C")}
MARGIN = ("junction_margin", ">=", 0, "K")


def spec(cls="ldo", *cons, point=None, board=BOARD, **kw) -> dict:
    out = {"part_class": cls, "constraints": [
        dict(zip(("field", "op", "value", "unit"), c, strict=True)) for c in cons or [MARGIN]],
        "operating_point": {**POINT, **(point or {})}, **kw}
    return {**out, "board": board} if board else out


def run(sp, parts, thermal=None, solver=None, **kw) -> dict:
    res = triage_parts(sp, parts, part_thermal=thermal or {},
                       board_solver=solver or flat(), **kw)
    assert res["ok"], res
    return res


def entry(res: dict, mpn: str) -> dict:
    return next(e for e in [*res["ranked"], *res["fails"]] if e["candidate"]["mpn"] == mpn)


def check(res: dict, mpn: str, field: str = "junction_margin") -> dict:
    return next(c for c in entry(res, mpn)["evaluation"]["checks"] if c["field"] == field)


def one(sp, p, thermal=None, solver=None, **kw) -> dict:
    """The ``thermal`` block of a single part."""
    return run(sp, [p], {p["mpn"]: thermal or pad()}, solver, **kw)[
        "ranked" if not kw.pop("fails", False) else "fails"][0]["thermal"]


def table(mpn: str, *rows) -> dict:
    return {"format": EC.EC_FORMAT, "mpn": mpn, "parameters": [
        {"parameter": r["quantity"], **r} for r in rows]}


def row(quantity, unit, conditions=None, **bounds) -> dict:
    return {"quantity": quantity, "unit": unit, "conditions": conditions, **bounds}


# =============================================================================
# Done when
# =============================================================================

def _buck_table(mpn: str, hs: float, ls: float, theta_ja: float) -> dict:
    at = "VIN = 5 V, TJ = -40 to 125 C"
    return table(mpn, row("high_side_rds_on", "mohm", at, max=hs),
                 row("low_side_rds_on", "mohm", at, max=ls),
                 row("quiescent_current", "uA", at, max=20),
                 row("theta_ja", "C/W", typ=theta_ja))


def curve(points, vin=5, vout=3.3, **kw) -> dict:
    return {"quantity": "efficiency_pct", "x": "load_current", "x_unit": "A", "y_unit": "%",
            "points": points, "conditions": {
                "vin": span(vin, vin, "V"), "vout": span(vout, vout, "V"),
                "temperature": span(50, 50, "C")}, "source": "fig. 7", **kw}


def test_a_lower_loss_beats_a_lower_datasheet_theta_ja():
    """HOT has the better θJA in its datasheet and loses four times as much."""
    sp = spec("buck", MARGIN, priorities=["junction_margin", "price"],
              point={"load_current": q(3, "A")})
    parts = [part("HOT", price=.5), part("COOL")]
    thermal = {"HOT": pad(efficiency=[curve([[1, 80], [3, 75]])]),
               "COOL": pad(efficiency=[curve([[1, 95], [3, 92]])])}
    tables = [_buck_table("HOT", 60, 40, 30), _buck_table("COOL", 12, 8, 65)]
    for order in itertools.permutations(parts):
        res = run(sp, list(order), thermal, BOARD_SOLVER, electrical_characteristics=tables)
        cool, hot = entry(res, "COOL")["thermal"], entry(res, "HOT")["thermal"]
        assert cool["junction_c"]["nominal"] < hot["junction_c"]["nominal"] - 30
        assert cool["reference_only"]["theta_ja"] == "65 °C/W"
        assert "not this board's" in cool["reference_only"]["note"]
        assert res["ranked"][0]["candidate"]["mpn"] == "COOL"


def test_two_parts_within_the_band_are_a_tie_and_the_next_priority_decides():
    sp = spec("ldo", MARGIN, priorities=["junction_margin", "price"])
    thermal = {"DEAR": pad(theta_jc_bottom=q(2, "K/W")), "CHEAP": pad(theta_jc_bottom=q(8, "K/W"))}
    res = run(sp, [ldo("DEAR", price=2), ldo("CHEAP", price=1)], thermal, BOARD_SOLVER)
    a, b = (entry(res, m)["thermal"]["junction_c"]["nominal"] for m in ("DEAR", "CHEAP"))
    assert a < b                                    # DEAR reads cooler, but by less than the band
    assert res["thermal"]["ties"] == {"junction_margin": [["DEAR", "CHEAP"]]}
    assert res["thermal"]["model"]["band_pct"] == 25.0
    first = res["ranked"][0]
    assert first["candidate"]["mpn"] == "CHEAP"
    assert "cheaper" in first["why_over_next"] and "tie with DEAR" in first["why_over_next"]


def _tree(load: float, **kw) -> dict:
    parts = [{"ref": "U1", "supply_spec": {"rails": [
        {"name": "VDD", "v_nom": 3.3, "i_active_a": load}]}}]
    res = synthesize_power_tree(parts, {"name": "+5V", "v_nom": 5.0}, headroom=0,
                                board=BOARD, **kw)
    [stage] = res["regulators"]
    assert stage["kind"] == "ldo"
    return stage


def test_a_power_tree_requirement_goes_through_and_a_small_hot_package_fails():
    from kicad_mcp import server
    req = _tree(0.8)["requirement"]
    # within the ceiling that the stage's own package pick used to be, unlike BIG
    small, big = ldo("SMALL", "DFN-4 (1x1)", price=.5), ldo("BIG", "DFN-10 (5x5)")
    for p in (small, big):
        p["quantity_available"] = 1000
        p["parameters"]["Voltage Dropout (Max)"] = "0.3V"
    data = {"SMALL": {"exposed_pad": {"size": [.5, .5], "unit": "mm"},
                      "theta_jc_bottom": q(45, "K/W"), "junction_max": q(150, "C")},
            "BIG": {"exposed_pad": {"size": [3.5, 3.5], "unit": "mm"},
                    "theta_jc_bottom": q(2, "K/W"), "junction_max": q(150, "C")}}
    res = server.triage_parts(req, [small, big], part_thermal=data)
    assert res["ok"], res
    assert [e["candidate"]["mpn"] for e in res["fails"]] == ["SMALL"]
    bad = check(res, "SMALL", "junction_temperature")
    assert bad["status"] == "fails" and "°C, from 1" in bad["note"]
    assert check(res, "BIG")["status"] == check(res, "BIG", "junction_temperature")["status"] \
        == "meets"
    # with nothing known of its pad the small one does not pass either
    blind = server.triage_parts(req, [small], part_thermal={})
    assert check(blind, "SMALL", "junction_temperature")["status"] == "marginal"


# =============================================================================
# The power tree's requirement
# =============================================================================

def _rail(v, i, **kw) -> list[dict]:
    return [{"ref": "U1", "supply_spec": {"rails": [
        {"name": "V", "v_nom": v, "i_active_a": i, **kw}]}}]


@pytest.mark.parametrize(("parts", "source"), [
    (_rail(3.3, .1), 5), (_rail(1.8, 1.2), 12), (_rail(12, .2), 5), (_rail(5, .5), 5.1),
    (_rail(5, .1, role="analog"), 12), (_rail(2.5, .001, role="reference"), 5),
    (_rail(-5, .05), 12), (_rail(-5, .05, role="analog"), 12)])
def test_every_stage_kind_is_understood_with_and_without_tables(parts, source):
    d = synthesize_power_tree(parts, {"name": "VIN", "v_nom": source}, verify=False)
    assert d["regulators"]
    for stage in d["regulators"]:
        req = stage["requirement"]
        assert triage_parts(req, [part("X")])["ok"]
        wider = {**req, "constraints": req["constraints"] + stage["datasheet_constraints"]}
        assert triage_parts(wider, [part("X")], electrical_characteristics=[])["ok"]


def test_the_stage_ceiling_is_gone_and_the_callers_own_stays():
    assert _tree(.1)["requirement"]["package_ceiling"] is None
    assert _tree(.1, package_ceiling="SOT-223")["requirement"]["package_ceiling"] == "SOT-223"


def test_a_negative_ldo_is_asked_for_with_negative_limits():
    d = synthesize_power_tree(_rail(-5, .05, role="analog"), {"name": "VIN", "v_nom": 12},
                              verify=False)
    pre, post = (r["requirement"] for r in d["regulators"])
    assert (pre["part_class"], post["part_class"]) == ("buck_boost", "ldo")
    limit = next(c for c in post["constraints"] if c["field"] == "input_voltage_max")
    assert limit["op"] == "<=" and limit["value"] < -5
    neg = part("N", **{"Voltage - Output (Min/Fixed)": "-5V", "Output Type": "Fixed",
                       "Voltage - Input (Max)": "-20V", "Current - Output": "200mA",
                       "Current - Quiescent (Iq)": "50uA"})
    res = run({**post, "board": BOARD}, [neg], {"N": pad()})
    assert check(res, "N", "input_voltage_max")["status"] == "meets"
    loss = entry(res, "N")["thermal"]["loss"]
    low = min(post["operating_point"]["input_voltage"].values(), key=lambda v: (
        v if isinstance(v, float) else 0))
    assert loss["watts"] == pytest.approx((-5 - low) * post["operating_point"][
        "load_current"]["value"] + -low * 50e-6, rel=1e-3)


def test_without_a_board_nothing_meets_the_requirement():
    d = synthesize_power_tree(_rail(3.3, .1), {"name": "VIN", "v_nom": 5}, verify=False)
    res = run(d["regulators"][0]["requirement"], [ldo("A")], {"A": pad()})
    chk = check(res, "A", "junction_temperature")
    assert chk["status"] == "marginal" and "needs the spec's board" in chk["note"]


def test_a_faulty_board_is_refused_by_the_power_tree():
    with pytest.raises(ValueError, match="board needs"):
        synthesize_power_tree(_rail(3.3, .1), {"name": "VIN", "v_nom": 5}, board={"layers": 2})


def test_noise_is_named_as_not_asked_for():
    d = synthesize_power_tree(_rail(3.3, .01, role="analog"), {"name": "VIN", "v_nom": 5},
                              verify=False)
    [left] = d["regulators"][0]["not_in_requirement"]
    assert "µVrms" in left["want"]


# =============================================================================
# LDO
# =============================================================================

def test_an_ldo_is_judged_at_the_highest_input_and_reported_at_light_load():
    t = one(spec(point={"input_voltage": span(4.5, 6, "V"),
                        "load_current": span(1, 500, "mA")}), ldo("A", iq="1mA"))
    assert (t["loss"]["input_v"], t["loss"]["load_a"]) == (6, .5)
    assert t["loss"]["watts"] == pytest.approx(2.7 * .5 + 6e-3)
    light = t["light_load_loss"]
    assert (light["input_v"], light["load_a"]) == (6, .001)
    assert light["watts"] == pytest.approx(2.7e-3 + 6e-3)


def test_a_tolerance_on_the_input_counts_at_its_upper_end():
    t = one(spec(point={"input_voltage": {"value": 5, "tolerance_pct": 10, "unit": "V"}}),
            ldo("A"))
    assert t["loss"]["watts"] == pytest.approx(2.2 * .5 + 5.5 * 50e-6)


def test_with_one_load_stated_the_light_load_is_none():
    t = one(spec(), ldo("A"))
    assert t["light_load_loss"]["load_a"] == 0
    assert t["light_load_loss"]["watts"] == pytest.approx(5 * 50e-6)


def test_a_missing_supply_current_is_no_zero():
    res = run(spec("ldo", MARGIN, ("power_loss", "<=", 5, "W")), [ldo("A", iq=None)],
              {"A": pad()})
    for field in ("junction_margin", "power_loss"):
        assert check(res, "A", field)["status"] == "marginal"
        assert "quiescent_current is not given" in check(res, "A", field)["note"]


def test_a_typical_supply_current_counts_double_when_small_and_bars_a_pass_when_not():
    small = one(spec(), ldo("A", iq="100uA"))["loss"]
    assert small["high_w"] == pytest.approx(small["watts"] + 5e-4)
    res = run(spec(point={"load_current": q(1, "mA")}), [ldo("A", iq="5mA")], {"A": pad()})
    assert check(res, "A")["status"] == "marginal"
    assert "only a typical value" in check(res, "A")["note"]


def test_a_linear_regulator_that_would_have_to_step_up_fails():
    res = run(spec(point={"input_voltage": q(3, "V")}), [ldo("A")], {"A": pad()})
    assert check(res, "A")["status"] == "fails" and "cannot make 3.3 V from 3 V" in \
        check(res, "A")["note"]


@pytest.mark.parametrize(("drop", "words"), [
    ("input_voltage", "operating_point.input_voltage"),
    ("load_current", "operating_point.load_current"), ("ambient", "operating_point.ambient")])
def test_a_point_that_is_not_stated_is_asked_for(drop, words):
    sp = spec()
    del sp["operating_point"][drop]
    res = run(sp, [ldo("A")], {"A": pad()})
    assert check(res, "A")["status"] == "marginal" and words in check(res, "A")["note"]


def test_the_load_may_come_from_the_output_current_and_says_so():
    sp = spec("ldo", MARGIN, ("output_current", ">=", 300, "mA"))
    del sp["operating_point"]["load_current"]
    t = one(sp, ldo("A"))
    assert t["loss"]["load_a"] == .3 and "output_current" in t["notes"][0]


def test_a_shunt_reference_has_no_loss_here():
    ref = part("R", **{"Voltage - Output (Min/Fixed)": "3.3V", "Output Type": "Fixed",
                       "Reference Type": "Shunt", "Current - Supply": "60uA"})
    res = run(spec("voltage_reference"), [ref], {"R": pad()})
    assert entry(res, "R")["thermal"]["loss"]["watts"] is None
    assert "series resistor" in check(res, "R")["note"]


# =============================================================================
# Switchers
# =============================================================================

THREE = {"load_current": q(3, "A")}


def _buck(thermal, *, point=THREE, params=None, cls="buck", tables=None, con=MARGIN):
    kw = {"electrical_characteristics": tables} if tables else {}
    return run(spec(cls, con, point=point), [part("A", **(params or {}))], {"A": thermal}, **kw)


def test_a_curve_at_this_input_output_and_load_gives_the_loss():
    t = entry(_buck(pad(efficiency=[curve([[1, 95], [5, 85]])])), "A")["thermal"]["loss"]
    assert t["method"] == "curve"                   # 90 % at 3 A, between the points
    assert t["watts"] == pytest.approx(9.9 * (1 / .9 - 1))


@pytest.mark.parametrize(("bad", "why"), [
    (curve([[1, 95], [2, 90]]), "load: given at 1 A to 2 A, project is 3 A"),
    (curve([[1, 95], [5, 90]], vin=12), "supply: given at 12 V, project is 5 V"),
    (curve([[1, 95], [5, 90]], vout=1.8), "output voltage: given at 1.8 V")])
def test_a_curve_from_elsewhere_is_not_used(bad, why):
    res = _buck(pad(efficiency=[bad]))
    assert entry(res, "A")["thermal"]["loss"]["method"] == "estimate"
    assert why in check(res, "A")["note"]
    assert check(res, "A")["status"] == "marginal"


def test_a_curve_at_another_ambient_is_marginal_and_says_so():
    cold = curve([[1, 95], [5, 94]])
    cold["conditions"]["temperature"] = span(25, 25, "C")
    chk = check(_buck(pad(efficiency=[cold])), "A")
    assert chk["status"] == "marginal" and "given at 25 °C, project is 50 °C" in chk["note"]


def test_an_efficiency_printed_for_another_ambient_is_marginal_too():
    for at, words in (("TA = 25 C", "up to 25 °C"), ("", "without an ambient")):
        tab = table("A", row("efficiency_pct", "%", f"VIN = 5 V, VOUT = 3.3 V, IOUT = 3 A, {at}",
                             min=95))
        chk = check(_buck(pad(), tables=[tab]), "A")
        assert chk["status"] == "marginal" and words in chk["note"]


def test_an_input_range_needs_a_curve_at_both_ends():
    point = {**THREE, "input_voltage": span(4.5, 5, "V")}
    low, high = curve([[1, 95], [5, 94]], vin=4.5), curve([[1, 95], [5, 92]])
    one_end = _buck(pad(efficiency=[high]), point=point)
    assert check(one_end, "A")["status"] == "marginal"
    both = _buck(pad(efficiency=[high, low]), point=point)
    assert check(both, "A")["status"] == "meets"
    # the 5 V curve is worse
    assert entry(both, "A")["thermal"]["loss"]["input_v"] == 5


def test_of_two_curves_that_apply_the_worse_one_counts_in_any_order():
    good, bad = curve([[1, 95], [5, 95]]), curve([[1, 95], [5, 80]], source="fig. 8")
    got = [entry(_buck(pad(efficiency=c)), "A")["thermal"]["loss"]
           for c in ([good, bad], [bad, good])]
    assert got[0] == got[1] and "fig. 8" in got[0]["notes"][0]


def test_the_worst_load_may_lie_inside_the_range():
    t = entry(_buck(pad(efficiency=[curve([[1, 95], [2, 60], [3, 95]])]),
                    point={"load_current": span(1, 3, "A")}), "A")["thermal"]["loss"]
    assert t["load_a"] == 2


def test_the_inductors_share_is_not_the_parts():
    """0.5 W at 3 A; 30 mohm of DCR loses 0.27 W of it."""
    eta = 100 * 9.9 / 10.4
    curves = [curve([[1, eta], [5, eta]])]
    whole = entry(_buck(pad(efficiency=curves)), "A")["thermal"]["loss"]
    assert whole["watts"] == pytest.approx(.5) and whole["low_w"] == 0
    assert "inductor's" in " ".join(whole["notes"])
    own = entry(_buck(pad(efficiency=curves, inductor_dcr=q(30, "mohm"))), "A")["thermal"]["loss"]
    assert own["watts"] == own["low_w"] == pytest.approx(.23)


def test_a_total_with_the_inductor_in_it_does_not_reject_the_part():
    curves = [curve([[1, 70], [5, 70]])]            # 4.2 W in all: 220 °C at 40 K/W
    chk = check(_buck(pad(efficiency=curves)), "A")
    assert chk["status"] == "marginal"
    assert check(_buck(pad(efficiency=curves), cls="power_module"), "A")["status"] == "fails"


def test_a_controllers_efficiency_is_mostly_its_fets():
    res = _buck(pad(efficiency=[curve([[1, 95], [5, 95]])]), params={"FET - Integrated": "No"})
    t = entry(res, "A")["thermal"]
    assert t["loss"]["watts"] is None and t["junction_c"]["nominal"] is None
    assert "external FETs'" in " ".join(t["loss"]["notes"])


FETS = table("A", row("high_side_rds_on", "mohm", "VIN = 5 V, TJ = 125 C", max=60),
             row("low_side_rds_on", "mohm", "VIN = 5 V, TJ = 125 C", max=40),
             row("quiescent_current", "uA", "VIN = 5 V, TJ = 125 C", max=20))


def test_an_estimate_says_what_it_lacks_and_never_passes():
    res = _buck(pad(junction_max=q(500, "C")), tables=[FETS])
    loss = entry(res, "A")["thermal"]["loss"]
    assert loss["method"] == "estimate" and loss["high_w"] is None
    assert loss["watts"] == pytest.approx(9 * (.66 * .06 + .34 * .04) + 5 * 20e-6)
    text = " ".join(loss["lacks"])
    assert "switching loss" in text and "gate drive" in text and "ripple" in text
    assert check(res, "A")["status"] == "marginal"
    lossy = _buck(pad(), tables=[FETS], con=("power_loss", "<=", .1, "W"))
    assert check(lossy, "A", "power_loss")["status"] == "fails"     # more than that for certain


def test_the_overlap_is_counted_where_its_time_is_known():
    params = {"Frequency - Switching": "1MHz"}
    plain = entry(_buck(pad(), tables=[FETS], params=params), "A")["thermal"]["loss"]
    timed = entry(_buck(pad(transition_time=q(10, "ns")), tables=[FETS], params=params),
                  "A")["thermal"]["loss"]
    assert timed["terms"]["switching loss"] == pytest.approx(5 * 3 * 10e-9 * 1e6)
    assert "switching loss" not in plain["terms"]


def test_a_part_with_a_curve_ranks_before_an_estimate_that_reads_cooler():
    sp = spec("buck", MARGIN, point=THREE, priorities=["junction_margin"])
    res = run(sp, [part("EST"), part("CURVE")], {
        "EST": pad(), "CURVE": pad(efficiency=[curve([[1, 95], [5, 93]])])},
        electrical_characteristics=[{**FETS, "mpn": "EST"}])
    assert [e["candidate"]["mpn"] for e in res["ranked"]] == ["CURVE", "EST"]


@pytest.mark.parametrize(("cls", "vin", "vout"), [("buck", 3, 5), ("boost", 12, 5),
                                                  ("buck", 12, -5)])
def test_a_topology_that_cannot_do_it_fails(cls, vin, vout):
    res = _buck(pad(), cls=cls, point={"input_voltage": q(vin, "V"),
                                       "output_voltage": q(vout, "V")})
    assert check(res, "A")["status"] == "fails" and "cannot make" in check(res, "A")["note"]


def test_an_efficiency_from_a_table_needs_the_same_point():
    here = "VIN = 5 V, VOUT = 3.3 V, IOUT = 3 A, TA = 50 C"
    for at, method in ((here, "efficiency"), (here.replace("3 A", "1 A"), "estimate"),
                       ("", "estimate")):
        res = _buck(pad(), tables=[table("A", row("efficiency_pct", "%", at, typ=90))])
        assert entry(res, "A")["thermal"]["loss"]["method"] == method


# =============================================================================
# FETs, load switches and amplifiers
# =============================================================================

FET_POINT = {"load_current": q(5, "A"), "gate_voltage": q(4.5, "V"), "ambient": q(50, "C")}


def _fet(rds_rows, thermal=None, point=FET_POINT, solver=None):
    sp = spec("mosfet", MARGIN)
    sp["operating_point"] = point
    return run(sp, [part("Q")], {"Q": thermal or pad()}, solver,
               electrical_characteristics=[table("Q", *rds_rows)])


def test_a_fets_resistance_is_read_at_the_gate_drive_and_grows_with_temperature():
    rows = [row("rds_on", "mohm", "VGS = 10 V, TJ = 25 C", max=10),
            row("rds_on", "mohm", "VGS = 4.5 V, TJ = 25 C", max=20)]
    t = entry(_fet(rows, pad(on_resistance_drift=q(.4, "%/K"))), "Q")["thermal"]
    # T = 50 + 40 * 0.5 * (1 + 0.004 (T - 25))  →  T = (50 + 20 * 0.9) / (1 - 0.08)
    assert t["junction_c"]["nominal"] == pytest.approx(68 / .92, abs=.1)
    assert t["loss"]["watts"] == pytest.approx(.5 * (1 + .004 * (68 / .92 - 25)), rel=1e-3)
    assert t["loss"]["high_w"] is not None


def test_an_assumed_drift_or_another_gate_drive_never_passes_silently():
    cold = _fet([row("rds_on", "mohm", "VGS = 4.5 V, TJ = 25 C", max=20)])
    assert check(cold, "Q")["status"] == "marginal" and "is assumed" in check(cold, "Q")["note"]
    hot = _fet([row("rds_on", "mohm", "VGS = 4.5 V, TJ = 150 C", max=30)])
    assert check(hot, "Q")["status"] == "meets"
    other = _fet([row("rds_on", "mohm", "VGS = 10 V, TJ = 150 C", max=10)])
    assert check(other, "Q")["status"] == "marginal"
    assert "gate drive: given at 10 V, project is 4.5 V" in check(other, "Q")["note"]
    none = _fet([row("rds_on", "mohm", "VGS = 10 V", max=10)],
                point={k: v for k, v in FET_POINT.items() if k != "gate_voltage"})
    assert "state operating_point.gate_voltage" in check(none, "Q")["note"]


def test_runaway_is_a_failure_and_no_number():
    """25 W at 25 °C growing by 1 %/K against 40 K/W."""
    rows = [row("rds_on", "mohm", "VGS = 4.5 V, TJ = 25 C", max=100)]
    res = _fet(rows, pad(on_resistance_drift=q(4, "%/K")))
    chk, t = check(res, "Q"), entry(res, "Q")["thermal"]
    assert chk["status"] == "fails" and "thermal runaway" in chk["note"] and chk["actual"] is None
    assert t["runaway"] and t["loss"] is None and t["margin_k"] is None
    assert t["junction_c"]["nominal"] is None


def test_a_total_that_may_not_be_the_parts_is_no_runaway():
    """60 % at 30 A is 66 W with the inductor's share in it: 2,600 K at 40 K/W."""
    res = _buck(pad(efficiency=[curve([[1, 60], [40, 60]])]), point={"load_current": q(30, "A")})
    chk = check(res, "A")
    assert chk["status"] == "marginal" and "may not be this part's" in chk["note"]
    assert entry(res, "A")["thermal"]["runaway"] is False


def test_settling_finds_the_balance_or_says_there_is_none():
    assert settle(lambda t: 1 + .01 * t, lambda _p: 50.0, 0) == pytest.approx(100, abs=.01)
    assert settle(lambda t: 1 + .02 * t, lambda _p: 50.0, 0) is None
    assert settle(lambda _t: math.inf, lambda _p: 50.0, 0) is None


def test_a_load_switch_adds_its_supply_current():
    sw = part("S", **{"Voltage - Load": "1.6V ~ 5.5V"})
    rows = table("S", row("on_resistance", "mohm", "VIN = 5 V, TJ = 125 C", max=30),
                 row("quiescent_current", "mA", "VIN = 5 V, TJ = 125 C", max=1))
    t = run(spec("load_switch", point={"load_current": q(2, "A")}), [sw], {"S": pad()},
            electrical_characteristics=[rows])["ranked"][0]["thermal"]
    assert t["loss"]["watts"] == pytest.approx(4 * .03 + 5e-3)


def _opamp(channels: str, supply_params: dict, load=None):
    sp = spec("opamp")
    sp["operating_point"] = {"supply": q(30, "V"), "ambient": q(50, "C"),
                             **({"load_current": load} if load else {})}
    return run(sp, [part("O", **{"Number of Circuits": channels, **supply_params})],
               {"O": pad()})


def test_an_amplifiers_loss_counts_every_channel():
    quad = {"Current - Supply": "2mA (x4 Channels)"}
    t = entry(_opamp("4", quad, q(0, "A")), "O")["thermal"]["loss"]
    assert t["watts"] == pytest.approx(30 * 8e-3)


def test_an_amplifiers_unmarked_supply_current_is_not_taken_on_trust():
    res = _opamp("4", {"Current - Supply": "2mA"}, q(0, "A"))
    assert check(res, "O")["status"] == "marginal"
    assert "which the listing does not say" in check(res, "O")["note"]


def test_an_amplifiers_load_is_asked_for_and_bounds_its_output_stage():
    chk = check(_opamp("1", {"Current - Supply": "2mA"}), "O")
    assert chk["status"] == "marginal" and "load_current, 0 if there is none" in chk["note"]
    loss = entry(_opamp("1", {"Current - Supply": "2mA"}, q(10, "mA")), "O")["thermal"]["loss"]
    assert loss["watts"] == pytest.approx(.36) and loss["low_w"] == pytest.approx(.06)


# =============================================================================
# The heat path: what is unknown stays unknown
# =============================================================================

@pytest.mark.parametrize(("thermal", "why"), [
    ({}, "size of its exposed pad is not given"),
    ({"exposed_pad": "none"}, "no exposed pad"),
    ({"exposed_pad": {"size": [2, 2], "unit": "mm"}}, "junction-to-case (bottom)"),
    ({"exposed_pad": {"size": [9, 9], "unit": "mm"}, "theta_jc_bottom": q(1, "K/W")},
     "larger than the DFN-8")])
def test_a_path_that_is_not_known_gives_no_temperature_and_no_pass(thermal, why):
    res = run(spec("ldo", ("junction_temperature", "<=", 1000, "C")), [ldo("A")],
              {"A": thermal})
    chk, t = check(res, "A", "junction_temperature"), entry(res, "A")["thermal"]
    assert chk["status"] == "marginal" and why in chk["note"] and chk["actual"] is None
    assert t["junction_c"]["nominal"] is None and t["theta_junction_to_air_k_w"] is None
    assert t["highest_ambient_c"] is None


def test_a_certain_failure_is_not_hidden_by_an_unknown_path():
    """Nothing is known of the pad, and 0.75 x 40 K/W x 8.35 W is too much for any."""
    hot = spec("ldo", ("junction_temperature", "<=", 125, "C"),
               point={"input_voltage": q(20, "V")})
    res = run(hot, [ldo("A"), ldo("B", "Module")])
    assert check(res, "A", "junction_temperature")["status"] == "fails"
    # of a package without a known size not even that can be said
    assert check(res, "B", "junction_temperature")["status"] == "marginal"
    assert "size of its package is not known" in check(res, "B", "junction_temperature")["note"]


def test_a_part_above_the_melting_point_of_solder_fails_without_a_published_limit():
    res = run(spec(point={"input_voltage": q(20, "V")}), [ldo("A")])
    assert check(res, "A")["status"] == "fails" and "solder melts" in check(res, "A")["note"]


def test_without_a_junction_limit_the_margin_is_unknown():
    thermal = pad()
    del thermal["junction_max"]
    ambient_only = {"Operating Temperature": "-40°C ~ 85°C"}
    res = run(spec("buck", point=THREE), [part("A", **ambient_only)],
              {"A": {**thermal, "efficiency": [curve([[1, 95], [5, 95]])]}})
    assert check(res, "A")["status"] == "marginal"
    assert "no junction limit is published" in check(res, "A")["note"]
    assert entry(res, "A")["thermal"]["margin_k"] is None
    tj = run(spec("buck", point=THREE), [part("A", **{
        "Operating Temperature": "-40°C ~ 125°C (TJ)"})],
        {"A": {**thermal, "efficiency": [curve([[1, 95], [5, 95]])]}})
    assert entry(tj, "A")["thermal"]["junction_limit_c"] == 125


def test_a_table_gives_a_limit_only_for_a_junction():
    thermal = {k: v for k, v in pad().items() if k != "junction_max"}
    for name, limit in (("Operating junction temperature", 150.0),
                        ("Operating ambient temperature", None)):
        rows = [{**row("operating_temperature", "C", min=-40, max=150), "parameter": name}]
        t = run(spec(), [ldo("A")], {"A": thermal},
                electrical_characteristics=[table("A", *rows)])["ranked"][0]["thermal"]
        assert t["junction_limit_c"] == limit


@pytest.mark.parametrize(("limit", "status"), [(94, "meets"), (90, "marginal"), (80, "marginal"),
                                               (75, "fails")])
def test_a_limit_inside_the_band_is_marginal(limit, status):
    """0.85 W x 40 K/W is 34 K above 50 °C: 84 °C, from 75.5 to 92.5."""
    res = run(spec("ldo", ("junction_temperature", "<=", limit, "C")), [ldo("A", iq="1nA")],
              {"A": pad()})
    assert check(res, "A", "junction_temperature")["status"] == status


def test_the_highest_ambient_leaves_the_junction_at_its_limit():
    t = one(spec(), ldo("A", iq="1nA"))
    assert t["margin_k"] == pytest.approx(41, abs=.1)
    assert t["highest_ambient_c"]["nominal"] == pytest.approx(125 - 34, abs=.1)
    assert t["highest_ambient_c"]["worst"] == pytest.approx(125 - 42.5, abs=.1)


def test_without_a_solver_the_temperature_is_unknown_and_says_so():
    res = triage_parts(spec(), [ldo("A")], part_thermal={"A": pad()})
    assert check(res, "A")["status"] == "marginal"
    assert "no board solver" in check(res, "A")["note"]


# =============================================================================
# Ties
# =============================================================================

def test_ties_are_not_transitive_and_the_groups_do_not_depend_on_the_order():
    sp = spec("ldo", MARGIN, priorities=["junction_margin", "price"])
    # 34, 42.5 and 51 K above the ambient: neighbours tie, the ends do not
    parts = [ldo("A", iq="1nA", price=3), ldo("B", iq="1nA", price=2), ldo("C", iq="1nA", price=1)]
    thermal = {"A": pad(), "B": pad(theta_jc_bottom=q(11, "K/W")),
               "C": pad(theta_jc_bottom=q(20, "K/W"))}
    seen = set()
    for order in itertools.permutations(parts):
        res = run(sp, list(order), thermal)
        assert res["thermal"]["ties"]["junction_margin"] == [["A", "B"], ["B", "C"]]
        assert res["thermal"]["tie_rule"] == TIE_RULE
        seen.add(tuple(e["candidate"]["mpn"] for e in res["ranked"]))
    assert seen == {("B", "A", "C")}            # C is cheapest, but not in A's group


@pytest.mark.parametrize("ranking", ["weighted", "pareto"])
def test_a_tie_scores_the_same_in_the_other_rankings(ranking):
    sp = spec("ldo", MARGIN, priorities=["junction_margin", "price"])
    res = run(sp, [ldo("A", price=2), ldo("B", price=1)],
              {"A": pad(), "B": pad(theta_jc_bottom=q(3, "K/W"))}, ranking=ranking)
    scores = [r["attributes"]["junction_margin"]["score"] for r in res["ranked"]]
    assert scores == [1.0, 1.0] and res["ranked"][0]["candidate"]["mpn"] == "B"
    assert "a tie with A" in res["ranked"][0]["why_over_next"]


# =============================================================================
# Input that is refused, and results that stay as they were
# =============================================================================

@pytest.mark.parametrize(("change", "words"), [
    ({"area": 2500}, "board.area"), ({"area": q(2500, None)}, "no unit"),
    ({"area": q(2500, "mm")}, "does not convert"), ({"layers": 1}, "board.layers"),
    ({"inner_copper": None}, "board needs inner_copper"), ({"vias": None}, "board needs vias"),
    ({"vias": {"count": 4}}, "board.vias.drill"), ({"ambient": q(50, "C")}, "operating_point"),
    ({"colour": "green"}, "unknown key"), ({"plane_coverage_pct": 140}, "plane_coverage_pct")])
def test_a_faulty_board_is_refused(change, words):
    res = triage_parts(spec(board={**BOARD, **change}), [ldo("A")])
    assert not res["ok"] and words in res["error"]


def test_a_board_goes_there_and_back_and_names_what_it_assumes():
    ounce = {**BOARD, "outer_copper": q(1, "oz"), "area": q(25, "cm2")}
    b = Board.from_dict(ounce)
    assert b.to_dict() == ounce
    assert b.area_mm2 == 2500 and b.outer_copper_mm == pytest.approx(.0348)
    assert any("1.6 mm" in a for a in b.assumed) and "still air on both faces" in b.assumed


@pytest.mark.parametrize(("con", "words"), [
    (("junction_margin", ">=", 10, None), "without a unit"),
    (("junction_margin", "<=", 10, "K"), "takes only '>='"),
    (("junction_temperature", ">=", 10, "C"), "takes only '<='"),
    (("power_loss", "<=", 1, "V"), "is no number in W"),
    (("power_loss", "<=", 1, None), "without a unit")])
def test_a_constraint_needs_its_unit_and_its_direction(con, words):
    res = triage_parts(spec("ldo", con), [ldo("A")])
    assert not res["ok"] and words in res["error"]


@pytest.mark.parametrize(("thermal", "words"), [
    ({"theta_ja": q(50, "K/W")}, "unknown key"), ({"theta_jc_bottom": 5}, "theta_jc_bottom"),
    ({"exposed_pad": [2, 2]}, "exposed_pad"),
    ({"exposed_pad": {"size": [2, 2]}}, "no unit"),
    ({"efficiency": [curve([[1, 95]])]}, "two or more"),
    ({"efficiency": [curve([[1, 95], [1, 90]])]}, "two efficiencies"),
    ({"efficiency": [{**curve([[1, 95], [2, 90]]), "x_unit": None}]}, "x_unit"),
    ({"efficiency": [{**curve([[1, 95], [2, 90]]), "y_unit": ""}]}, "y_unit"),
    ({"efficiency": [{**curve([[1, 95], [2, 90]]), "conditions": {}}]}, "does not state vin")])
def test_a_faulty_part_thermal_is_refused(thermal, words):
    res = triage_parts(spec(), [ldo("A")], part_thermal={"A": thermal}, board_solver=flat())
    assert not res["ok"] and words in res["error"]


def test_a_key_that_is_no_candidate_is_named():
    res = run(spec(), [ldo("A")], {"A": pad(), "TYPO": pad()})
    assert any("part_thermal names TYPO" in w for w in res["warnings"])


def test_a_class_without_a_loss_model_refuses_the_fields():
    assert "mlcc" not in LOSS_CLASSES
    res = triage_parts({"part_class": "mlcc", "constraints": [
        {"field": "power_loss", "op": "<=", "value": 1, "unit": "W"}]}, [part("C")])
    assert not res["ok"] and "power_loss" in res["error"]


def test_a_spec_that_asks_nothing_of_heat_gets_nothing():
    res = triage_parts({"part_class": "ldo", "constraints": [
        {"field": "output_current", "op": ">=", "value": .5, "unit": "A"}]}, [ldo("A")],
        board_solver=flat())
    assert "thermal" not in res and "thermal" not in res["ranked"][0]


def test_every_part_is_solved_once_for_all_build_quantities():
    calls = []

    def theta(_board, *a):
        calls.append(a)
        return 40.0
    run(spec(), [ldo("A"), ldo("B")], {"A": pad(), "B": pad(theta_jc_bottom=q(1, "K/W"))},
        BoardSolver(theta, 25.0))
    assert len(calls) == len(set(calls))


def test_an_alternate_is_not_judged_on_the_boards_temperature():
    res = run(spec(), [ldo("A"), ldo("B")], {"A": pad()}, alternates_for=ldo("A"))
    assert res["alternates"]["ok"]
    assert res["alternates"]["not_compared"] == ["junction_margin >= 0 degC"]


# =============================================================================
# The files behind part_thermal, and the solver
# =============================================================================

def _footprint(path, ep: bool):
    pads = "".join(f'(pad "{i}" smd rect (at {x} {y}) (size 0.3 0.8) (layers "F.Cu"))'
                   for i, (x, y) in enumerate(((-1, 1.5), (0, 1.5), (1, 1.5), (-1, -1.5),
                                               (0, -1.5), (1, -1.5)), start=1))
    if ep:
        pads += '(pad "7" smd rect (at 0 0) (size 2.4 1.6) (layers "F.Cu"))'
    path.write_text(f'(footprint "X" (layer "F.Cu") {pads})', encoding="utf-8")
    return str(path)


def test_a_footprint_gives_the_pad(tmp_path):
    got = resolve_part_thermal({"A": {"footprint": _footprint(tmp_path / "a.kicad_mod", True)},
                                "B": {"footprint": _footprint(tmp_path / "b.kicad_mod", False)}})
    assert got["A"]["exposed_pad"] == {"size": [2.4, 1.6], "unit": "mm"}
    assert got["B"]["exposed_pad"] == "none"


def test_a_datasheet_gives_theta_jc_bottom_and_never_theta_ja(monkeypatch):
    from silkroute.authoring.authoring import part_thermal as PT
    from silkroute.parts.datasheets.thermal_table import ThermalData, parse_thermal_text
    text = ("  THERMAL METRIC                                       DRV (WSON)   UNIT\n"
            "                                                       6 PINS\n"
            "  RθJA       Junction-to-ambient thermal resistance     65.0       °C/W\n")
    more = "  RθJC(bot)  Junction-to-case (bottom) thermal resistance  7.5    °C/W\n"
    for body, want in ((text, None), (text + more, {"value": 7.5, "unit": "K/W"})):
        data = ThermalData(entries=parse_thermal_text(body), not_given=[], source="x", part="A")
        monkeypatch.setattr(PT, "extract_thermal_data", lambda *_a, _d=data, **_k: _d)
        got = resolve_part_thermal({"A": {"datasheet_pdf": "x.pdf"}})["A"]
        assert got["theta_jc_bottom"] == want and got["notes"]


def test_a_package_without_a_datasheet_is_not_ignored():
    with pytest.raises(ValueError, match="datasheet_pdf"):
        resolve_part_thermal({"A": {"package": "DRV"}})


def test_a_file_that_is_not_there_is_an_error_of_the_tool():
    from kicad_mcp import server
    res = server.triage_parts(spec(), [ldo("A")], part_thermal={
        "A": {"footprint": "/nonexistent/x.kicad_mod"}})
    assert not res["ok"] and "part_thermal['A']" in res["error"]


def test_the_boards_solver_is_the_repositorys_and_reads_the_whole_board():
    b = Board.from_dict(BOARD)
    from silkroute.analysis.analysis.thermal import MODEL_NOTE
    assert BOARD_SOLVER.band_pct == MODEL_NOTE["band_pct"]
    base = BOARD_SOLVER.theta(b, (2, 2), 1.0, 50)
    for change in ({"area": q(1000, "mm2")}, {"vias": {"count": 0}}, {"layers": 2},
                   {"outer_copper": q(18, "um")}, {"plane_coverage_pct": 40}):
        assert BOARD_SOLVER.theta(Board.from_dict({**BOARD, **change}), (2, 2), 1.0, 50) > base
    assert BOARD_SOLVER.theta(b, (2, 2), 1.0, 0) > base         # cooler air sheds less heat
