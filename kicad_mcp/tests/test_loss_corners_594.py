"""#594 — the corners a part's loss is judged at, and what a figure from elsewhere means.

Offline; the board is a fixed 40 K/W, so that every number can be followed by hand."""
from __future__ import annotations

import itertools
import math
from dataclasses import replace

import pytest
from silkroute.authoring.authoring.part_thermal import BOARD_SOLVER
from silkroute.authoring.authoring.power_synthesis import synthesize_power_tree
from silkroute.parts.footprints.triage_attributes import channel_counts
from silkroute.parts.footprints.triage_board import Board, BoardSolver
from silkroute.parts.footprints.triage_junction import BoardModel, Path, highest_ambient
from silkroute.parts.footprints.triage_loss import Loss, Term

from kicad_mcp.footprints.triage import triage_parts
from tests._compare_parts import listing, merged
from tests.test_junction_temperature_594 import (
    BOARD,
    MARGIN,
    _rail,
    check,
    curve,
    entry,
    flat,
    ldo,
    pad,
    part,
    q,
    row,
    run,
    span,
    spec,
    table,
)


def at(cls: str, point: dict, thermal=None, rows=(), *, cons=(MARGIN,), listed=None,
       solver=None) -> dict:
    """The one part ``A`` of class ``cls`` at exactly ``point`` in a 50 °C ambient."""
    sp = spec(cls, *cons)
    sp["operating_point"] = {"ambient": q(50, "C"), **point}
    more = {"electrical_characteristics": [table("A", *rows)]} if rows else {}
    return run(sp, [part("A", **(listed or {}))], {"A": thermal or pad()}, solver, **more)


def loss(res: dict) -> dict:
    return entry(res, "A")["thermal"]["loss"]


def rail(vin, vout, load) -> dict:
    return {"input_voltage": vin if isinstance(vin, dict) else q(vin, "V"),
            "output_voltage": vout if isinstance(vout, dict) else q(vout, "V"),
            "load_current": load if isinstance(load, dict) else q(load, "A")}


# =============================================================================
# The estimate, by hand
# =============================================================================

def fets(hs: float, ls: float) -> list[dict]:
    return [row("high_side_rds_on", "mohm", "TJ = 125 C", max=hs),
            row("low_side_rds_on", "mohm", "TJ = 125 C", max=ls)]


@pytest.mark.parametrize(("cls", "vin", "vout", "amps", "high_share", "low_share", "swing"), [
    # the inductor carries the input current; the high side is the rectifier
    ("boost", 5, 12, 12 / 5, 5 / 12, 7 / 12, 12),
    # an inverting converter's inductor carries input and output current in turn
    ("buck_boost", 12, -5, 17 / 12, 5 / 17, 12 / 17, 17),
    # four switches: one FET of each kind conducts at any time
    ("buck_boost", 5, 12, 12 / 5, 1, 1, 12),
    ("buck_boost", 12, 5, 1, 1, 1, 12),
    ("power_module", 5, 12, 12 / 5, 1, 1, 12),
    ("buck", 12, 5, 1, 5 / 12, 7 / 12, 12)])
def test_the_estimate_of_every_topology(cls, vin, vout, amps, high_share, low_share, swing):
    got = loss(at(cls, rail(vin, vout, 1), pad(transition_time=q(10, "ns")), fets(40, 60),
                  listed={"Frequency - Switching": "1MHz"}))
    want = {"high-side FET": amps ** 2 * .04 * high_share,
            "low-side FET": amps ** 2 * .06 * low_share,
            "switching loss": swing * amps * 10e-9 * 1e6}
    assert got["method"] == "estimate"
    assert got["terms"] == {k: pytest.approx(v, abs=1e-6) for k, v in want.items()}
    assert got["watts"] == pytest.approx(sum(want.values()), abs=1e-6)


def test_four_switches_are_only_certain_to_lose_the_lesser_of_the_two():
    got = loss(at("buck_boost", rail(12, 5, 2), rows=[
        row("high_side_rds_on", "mohm", "TJ = 25 C", max=40),
        row("low_side_rds_on", "mohm", "TJ = 25 C", max=60)]))
    assert got["low_w"] == pytest.approx(2 * 4 * .04)


def test_a_diode_rectifier_is_no_fet():
    for cls, name in (("boost", "high-side FET"), ("buck", "low-side FET")):
        vout = 12 if cls == "boost" else 3.3
        got = loss(at(cls, rail(5, vout, 1), rows=fets(40, 60),
                      listed={"Synchronous Rectifier": "No"}))
        assert name not in got["terms"] and any("rectifier diode" in x for x in got["lacks"])


def test_a_boost_without_its_low_side_fet_has_no_loss_to_give():
    main, rectifier = fets(40, 60)[::-1]
    assert loss(at("boost", rail(5, 12, 1), rows=[rectifier]))["watts"] is None
    assert loss(at("boost", rail(5, 12, 1), rows=[main]))["watts"] is not None


# =============================================================================
# The ends of the ranges
# =============================================================================

BOOST = [curve([[.1, 90], [2, 91]], vout=12), curve([[.1, 90], [2, 85]], vout=24)]


def test_a_boost_with_an_output_range_is_judged_at_its_highest_voltage():
    """24 W at 87.6 % loses three times what 12 W at 90.5 % does."""
    asked = rail(5, span(12, 24, "V"), 1)
    res = at("boost", asked, pad(efficiency=BOOST))
    top = loss(at("boost", rail(5, 24, 1), pad(efficiency=BOOST)))
    assert loss(res)["watts"] == top["watts"] == pytest.approx(
        24 * (100 / (90 - 5 * .9 / 1.9) - 1), rel=1e-4)
    assert loss(res)["output_v"] == 24
    assert check(res, "A")["status"] == "marginal"
    assert check(at("boost", rail(5, 12, 1), pad(efficiency=BOOST)), "A")["status"] == "meets"


@pytest.mark.parametrize(("cls", "vin", "ends", "given"), [
    ("boost", 5, (12, 24), 12), ("boost", 5, (12, 24), 24),
    ("buck", 12, (1.2, 5), 1.2), ("buck", 12, (1.2, 5), 5),
    ("buck_boost", 12, (-15, -5), -5), ("buck_boost", 12, (-15, -5), -15)])
def test_a_curve_for_one_end_of_the_output_range_does_not_pass(cls, vin, ends, given):
    res = at(cls, rail(vin, span(*ends, "V"), 1),
             pad(efficiency=[curve([[.1, 98], [2, 98]], vin=vin, vout=given)]))
    assert check(res, "A")["status"] == "marginal"
    other = next(v for v in ends if v != given)
    assert f"project is {other:g} V" in check(res, "A")["note"]


def test_an_output_the_part_cannot_make_at_one_end_is_said():
    res = at("boost", rail(5, span(4, 12, "V"), 1), pad(efficiency=[
        curve([[.1, 98], [2, 98]], vout=12)]))
    assert check(res, "A")["status"] == "marginal"
    assert "cannot make 4 V from 5 V" in check(res, "A")["note"]


def test_a_fixed_part_makes_its_own_voltage_within_the_range():
    fixed = {"Voltage - Output (Min/Fixed)": "3.3V", "Output Type": "Fixed"}
    thermal = pad(efficiency=[curve([[1, 95], [5, 94]])])
    asked = rail(5, span(3.2, 3.4, "V"), 2)
    assert loss(at("buck", asked, thermal, listed=fixed))["output_v"] == 3.3
    assert check(at("buck", asked, thermal, listed=fixed), "A")["status"] == "meets"
    # one that nobody calls fixed may be an adjustable one's reference voltage
    assert check(at("buck", asked, thermal, listed={
        "Voltage - Output (Min/Fixed)": "3.3V"}), "A")["status"] == "marginal"


def test_a_linear_part_is_judged_where_it_drops_most():
    res = at("ldo", rail(5, span(1.8, 3.3, "V"), .2), listed={
        "Current - Quiescent (Iq)": "1uA"})
    assert loss(res)["terms"]["pass element (VIN - VOUT) x I"] == pytest.approx(3.2 * .2)


def test_the_hot_end_of_the_ambient_counts():
    point = {**rail(5, 3.3, .5), "ambient": span(-20, 60, "C")}
    t = entry(at("ldo", point, listed={"Current - Quiescent (Iq)": "1uA"}), "A")["thermal"]
    assert t["junction_c"]["nominal"] == pytest.approx(60 + 40 * 1.7 * .5, abs=.1)


def test_a_curve_that_ends_below_the_full_load_leaves_it_open():
    good = curve([[.5, 98], [1, 98]])
    res = at("buck", rail(5, 3.3, span(.5, 2, "A")), pad(efficiency=[good]), [
        *fets(1, 1), row("quiescent_current", "uA", "VIN = 5 V, TJ = 125 C", max=20)])
    assert loss(res)["method"] == "curve"
    assert check(res, "A")["status"] == "marginal"
    assert "no curve covers 5 V to 3.3 V and 2 A" in check(res, "A")["note"]


# =============================================================================
# The switching frequency
# =============================================================================

def curve_at(freq: dict | None, eta=95) -> dict:
    c = curve([[1, eta], [5, eta]])
    return {**c, "conditions": {**c["conditions"], **({"freq": freq} if freq else {})}}


FAST = {**rail(5, 3.3, 3), "frequency": q(2, "MHz")}


def test_a_curve_at_another_switching_frequency_is_not_this_converters():
    slow = curve_at(span(500, 500, "kHz"))
    res = at("buck", FAST, pad(efficiency=[slow]))
    assert loss(res)["watts"] is None and check(res, "A")["status"] == "marginal"
    assert "frequency: given at 500000 Hz" in check(res, "A")["note"]
    assert not any("frequency is not compared" in w for w in res.get("warnings", []))
    here = at("buck", FAST, pad(efficiency=[curve_at(span(2, 2, "MHz")), slow]))
    assert check(here, "A")["status"] == "meets"


def test_a_curve_that_does_not_say_its_frequency_never_passes_for_one():
    silent = curve_at(None)
    res = at("buck", FAST, pad(efficiency=[silent]))
    assert loss(res)["watts"] == pytest.approx(9.9 * (1 / .95 - 1), abs=1e-6)
    assert check(res, "A")["status"] == "marginal"
    assert "frequency: not stated, project is" in check(res, "A")["note"]
    # one that says it is at the project's comes first, though it reads better
    told = curve_at(span(2, 2, "MHz"), eta=96)
    for order in itertools.permutations([silent, told]):
        got = at("buck", FAST, pad(efficiency=list(order)))
        assert loss(got)["watts"] == pytest.approx(9.9 * (1 / .96 - 1), abs=1e-6)
        assert check(got, "A")["status"] == "meets"


def test_a_project_without_a_frequency_is_told_the_curves():
    res = at("buck", rail(5, 3.3, 3), pad(efficiency=[curve_at(span(500, 500, "kHz"))]))
    assert check(res, "A")["status"] == "meets"
    assert any("measured at 500000 Hz: state operating_point.frequency" in n
               for n in loss(res)["notes"])


@pytest.mark.parametrize(("said", "method", "status"), [
    (", fSW = 2 MHz", "efficiency", "meets"), (", fSW = 500 kHz", "estimate", "marginal"),
    ("", "efficiency", "marginal")])
def test_a_tables_efficiency_is_held_to_the_frequency_too(said, method, status):
    res = at("buck", FAST, rows=[row(
        "efficiency_pct", "%", f"VIN = 5 V, VOUT = 3.3 V, IOUT = 3 A, TA = 50 C{said}", min=95)])
    assert (loss(res)["method"], check(res, "A")["status"]) == (method, status)
    wanted = at("buck", FAST, cons=[("efficiency_pct", ">=", 90, "%")], rows=[row(
        "efficiency_pct", "%", f"VIN = 5 V, VOUT = 3.3 V, IOUT = 3 A, TA = 50 C{said}", min=95)])
    assert check(wanted, "A", "efficiency_pct")["status"] == ("meets" if "2 M" in said
                                                              else "marginal")


def test_the_projects_frequency_makes_the_switching_loss():
    listed = {"Frequency - Switching": "500kHz"}
    got = loss(at("buck", FAST, pad(transition_time=q(10, "ns")), fets(10, 10), listed=listed))
    assert got["terms"]["switching loss"] == pytest.approx(5 * 3 * 10e-9 * 2e6)
    # the part may stay at its own 500 kHz: only that is certain
    rest = got["watts"] - got["terms"]["switching loss"]
    assert got["low_w"] <= rest + 5 * 3 * 10e-9 * .5e6 + 1e-9


# =============================================================================
# A figure from another condition
# =============================================================================

GATE = {"load_current": q(8.5, "A"), "gate_voltage": q(10, "V")}
DRIFT = {"on_resistance_drift": q(.4, "%/K")}


def rds(conditions: str, value: float) -> dict:
    return row("rds_on", "mohm", conditions, max=value)


def test_a_resistance_at_less_gate_drive_rejects_nobody():
    """28 mΩ at 4.5 V is more than the part has at 10 V, by nobody knows how much."""
    res = at("mosfet", GATE, pad(**DRIFT), [rds("VGS = 4.5 V, TJ = 25 C", 28)])
    assert check(res, "A")["status"] == "marginal" and loss(res)["low_w"] == 0
    assert "may be more than the part's: gate drive: given at 4.5 V" in check(res, "A")["note"]
    # it is an upper limit all the same
    cool = at("mosfet", {**GATE, "load_current": q(1, "A")}, pad(**DRIFT),
              [rds("VGS = 4.5 V, TJ = 25 C", 28)])
    assert check(cool, "A")["status"] == "meets"


def test_a_resistance_at_another_input_rejects_nobody_and_passes_nobody():
    rows = [row("on_resistance", "mohm", "VIN = 1.2 V, TJ = 25 C", max=95),
            row("quiescent_current", "uA", "VIN = 5 V, TJ = 125 C", max=1)]
    res = at("load_switch", {"input_voltage": q(5, "V"), "load_current": q(5, "A")}, rows=rows)
    assert check(res, "A")["status"] == "marginal" and loss(res)["low_w"] < 1e-3
    assert "supply: given at 1.2 V, project is 5 V" in check(res, "A")["note"]
    little = at("load_switch", {"input_voltage": q(5, "V"), "load_current": q(.1, "A")}, rows=rows)
    assert check(little, "A")["status"] == "marginal"


def test_a_resistance_with_more_gate_drive_than_here_is_certain_to_be_reached():
    res = at("mosfet", {**GATE, "gate_voltage": q(4.5, "V")}, pad(**DRIFT),
             [rds("VGS = 10 V, TJ = 25 C", 28)])
    assert check(res, "A")["status"] == "fails"


def test_a_hot_resistance_is_less_in_a_cool_part_but_not_nothing():
    rows = [rds("VGS = 10 V, TJ = 150 C", 100)]
    # 2.5 W at 150 °C; at 45 K/W, less the board's 25 %, that alone would be 134 °C of 125
    near = at("mosfet", {**GATE, "load_current": q(5, "A")}, rows=rows, solver=flat(45))
    assert check(near, "A")["status"] == "marginal"
    # no FET falls below 1 / 2.5 of it at 25 °C
    assert check(at("mosfet", GATE, rows=rows), "A")["status"] == "fails"


def test_a_supply_current_of_a_hot_part_says_nothing_of_a_cool_one():
    point = {"supply": q(30, "V"), "load_current": q(0, "A")}
    rows = lambda text: [row("quiescent_current", "mA", f"VS = 30 V, {text}", max=60)]  # noqa: E731
    asked = [("power_loss", "<=", 1, "W")]
    hot = at("opamp", point, rows=rows("TJ = 125 C"), cons=asked, solver=flat(5))
    assert check(hot, "A", "power_loss")["status"] == "marginal"
    whole = at("opamp", point, rows=rows("TJ = -40 to 125 C"), cons=asked, solver=flat(5))
    assert check(whole, "A", "power_loss")["status"] == "fails"


@pytest.mark.parametrize("other", ["VGS = 4.5 V", "VGS = 4.5 V, TJ = 25 C",
                                   "VGS = 4.5 V, TJ = 150 C"])
def test_the_row_at_the_projects_gate_drive_is_read_whatever_their_temperatures(other):
    here = rds("VGS = 10 V, TJ = 25 C", 18)
    for rows in itertools.permutations([here, rds(other, 28)]):
        res = at("mosfet", GATE, pad(**DRIFT), rows)
        assert loss(res)["terms"]["on-resistance"] == pytest.approx(1.8064, abs=1e-3)
        assert check(res, "A")["status"] == "marginal"
        assert check(res, "A")["actual"] == "2.7 K"
    # of two at this gate drive the larger counts
    hot = rds("VGS = 10 V, TJ = 125 C", 26)
    res = at("mosfet", {**GATE, "load_current": q(6, "A")}, pad(**DRIFT), [here, hot])
    assert loss(res)["terms"]["on-resistance"] == pytest.approx(36 * .026)


def test_a_fet_that_switches_has_a_loss_nobody_gives():
    rows = [rds("VGS = 10 V, TJ = 150 C", 5)]
    assert check(at("mosfet", GATE, rows=rows), "A")["status"] == "meets"
    res = at("mosfet", {**GATE, "frequency": q(500, "kHz")}, rows=rows)
    assert check(res, "A")["status"] == "marginal"
    assert "switching loss, which the stated frequency brings" in check(res, "A")["note"]


# =============================================================================
# More than one channel
# =============================================================================

LDO = {"Current - Quiescent (Iq)": "1uA"}


@pytest.mark.parametrize(("cls", "point", "listed", "rows"), [
    ("ldo", rail(5, 3.3, .1), {**LDO, "Number of Regulators": "2"}, ()),
    ("buck", rail(5, 3.3, 1), {"Number of Outputs": "2"}, ()),
    ("mosfet", GATE, {"FET Type": "2 N-Channel (Dual)"}, [rds("VGS = 10 V, TJ = 150 C", 5)]),
    ("mosfet", GATE, {"FET Type": "N and P-Channel"}, [rds("VGS = 10 V, TJ = 150 C", 5)]),
    ("load_switch", {"input_voltage": q(5, "V"), "load_current": q(1, "A")},
     {"Number of Outputs": "2"},
     [row("on_resistance", "mohm", "VIN = 5 V, TJ = 125 C", max=20),
      row("quiescent_current", "uA", "VIN = 5 V, TJ = 125 C", max=1)]),
    ("opamp", {"supply": q(30, "V"), "load_current": q(5, "mA")}, {"Number of Circuits": "4"},
     [{**row("quiescent_current", "mA", "VS = 30 V, TA = -40 to 150 C", max=1),
       "parameter": "Quiescent current per amplifier"}])])
def test_the_load_of_one_channel_is_not_the_loss_of_all(cls, point, listed, rows):
    thermal = pad(efficiency=[curve([[.5, 98], [2, 98]])]) if cls == "buck" else pad()
    many = at(cls, point, thermal, rows, listed=listed)
    assert check(many, "A")["status"] == "marginal"
    assert "channels in one package: the load is taken as one channel's" in check(
        many, "A")["note"]
    single = {k: v.replace("2 N", "N").replace("N and P", "N").replace("(Dual)", "")
              if k == "FET Type" else "1" if k.startswith("Number") else v
              for k, v in listed.items()}
    assert check(at(cls, point, thermal, rows, listed=single), "A")["status"] == "meets"


def test_several_channels_without_a_load_leave_nothing_open():
    rows = [{**row("quiescent_current", "mA", "VS = 30 V, TA = -40 to 150 C", max=1),
             "parameter": "Quiescent current per amplifier"}]
    res = at("opamp", {"supply": q(30, "V"), "load_current": q(0, "A")}, rows=rows,
             listed={"Number of Circuits": "4"})
    assert loss(res)["watts"] == pytest.approx(30 * 4e-3)
    assert check(res, "A")["status"] == "meets"


@pytest.mark.parametrize(("text", "n"), [
    ("N-Channel", [1]), ("2 N-Channel (Dual)", [2]), ("N and P-Channel Complementary", [2]),
    ("2 N and 2 P-Channel (H-Bridge)", [4]), ("6 N-Channel (3-Phase Bridge)", [6]),
    ("N-Channel (Half Bridge)", [2]), ("Dual N-Channel", [2]), ("-", [])])
def test_the_fets_in_a_package_are_counted(text, n):
    assert channel_counts(part("Q", **{"FET Type": text})) == n


# =============================================================================
# Regulators in a power tree
# =============================================================================

def requirement(load=.5, source=None, **kw) -> dict:
    d = synthesize_power_tree(_rail(1.8, load), {"name": "VIN", "v_nom": 12, **(source or {})},
                              verify=False, board=BOARD, **kw)
    return d["regulators"][0]


def test_a_power_trees_input_keeps_its_nominal_voltage():
    """A curve at 12 V stands for a rail of 12 V +/- 5 %."""
    stage = requirement(1.2)
    asked = stage["requirement"]["operating_point"]
    assert asked["input_voltage"] == {"value": 12, "tolerance_pct": 5, "unit": "V"}
    assert not stage["not_in_requirement"]
    got = triage_parts(stage["requirement"], [part("A")], board_solver=BOARD_SOLVER,
                       part_thermal={"A": pad(efficiency=[
                           curve([[.1, 90], [5, 92]], vin=12, vout=1.8)])})
    assert loss(got)["method"] == "curve"
    assert check(got, "A")["status"] == "meets"


@pytest.mark.parametrize("source", [{"v_min": 11, "v_max": 12.5}, {"v_min": 6, "v_max": 18}])
def test_a_power_trees_uneven_or_wide_input_is_a_range(source):
    stage = requirement(1.2, source)
    asked = stage["requirement"]["operating_point"]["input_voltage"]
    assert asked == {"min": source["v_min"], "max": source["v_max"], "unit": "V"}
    assert any("nominal input of 12 V" in x["want"] for x in stage["not_in_requirement"])


def test_a_power_trees_requirement_asks_at_the_policys_ambient_and_for_a_margin():
    req = requirement(ambient_c=70)["requirement"]
    assert req["operating_point"]["ambient"] == q(70, "C")
    assert {"field": "junction_margin", "op": ">=", "value": 0, "unit": "K"} in req["constraints"]


# =============================================================================
# The board's own solver
# =============================================================================

def test_inner_copper_filled_vias_and_the_ambient_reach_the_solver():
    def theta(ambient=50, **change) -> float:
        return BOARD_SOLVER.theta(Board.from_dict({**BOARD, **change}), (2, 2), 1.0, ambient)

    assert theta(inner_copper=q(35, "um")) < theta()
    assert theta(vias={"count": 9, "drill": q(.3, "mm"), "filled": True}) < theta()
    assert theta(80) < theta(50) < theta(0)


def test_the_margin_of_a_series_reference_that_nobody_calls_one_is_open():
    kw = {"Voltage - Output (Min/Fixed)": "2.5V", "Output Type": "Fixed",
          "Current - Supply": "1uA"}
    point = rail(5, 2.5, .01)
    said = at("voltage_reference", point, listed={**kw, "Reference Type": "Series"})
    unsaid = at("voltage_reference", point, listed=kw)
    assert check(said, "A")["status"] == "meets"
    assert "series or shunt is not said" in check(unsaid, "A")["note"]


def test_of_two_vendors_junction_ratings_the_lower_one_is_the_limit():
    thermal = pad()
    del thermal["junction_max"]
    sold = [listing("A", source=vendor, **{"Operating Temperature": f"-40°C ~ {top}°C (TJ)"})
            for vendor, top in (("digikey", 150), ("lcsc", 125))]
    for order in itertools.permutations(sold):
        t = run(spec("buck"), [merged(*order)], {"A": thermal})["ranked"][0]["thermal"]
        assert t["junction_limit_c"] == 125


def test_a_loss_limit_with_a_tolerance_fails_past_the_tolerance():
    con = {"field": "power_loss", "op": "<=", "value": .8, "unit": "W", "tolerance": .1}
    sp = {**spec("ldo"), "constraints": [con]}
    res = run(sp, [ldo("A", iq="1uA")], {"A": pad()})        # 0.85 W
    assert check(res, "A", "power_loss")["status"] == "marginal"
    res = run({**sp, "constraints": [{**con, "tolerance": .01}]}, [ldo("A", iq="1uA")],
              {"A": pad()})
    assert check(res, "A", "power_loss")["status"] == "fails"


def test_a_high_supply_current_counts_at_the_input_voltage_not_the_output():
    rows = [row("quiescent_current", "mA", "VIN = 5 V, TJ = -40 to 150 C", max=20)]
    got = loss(at("ldo", rail(5, 3.3, .1), rows=rows))
    assert got["terms"]["supply current"] == pytest.approx(5 * .02)


# =============================================================================
# Figures that say nothing, units and the model of the board
# =============================================================================

def test_an_efficiency_as_uncertain_as_it_is_large_is_not_used():
    got = loss(at("buck", rail(5, 3.3, 1), rows=fets(40, 60), thermal=pad(
        efficiency=[curve([[.1, 3], [2, 3]], uncertainty=5)])))
    assert got["method"] == "estimate"
    assert any("as uncertain as it is large" in x for x in got["lacks"])


def test_a_winding_that_would_lose_more_than_everything_takes_nothing_off():
    got = loss(at("buck", rail(5, 3.3, 1), pad(
        efficiency=[curve([[.1, 95], [2, 95]])], inductor_dcr=q(500, "mohm"))))
    assert got["watts"] == pytest.approx(3.3 * (100 / 95 - 1), rel=1e-4)
    assert got["low_w"] == 0
    assert any("nothing is taken off" in n for n in got["notes"])


def test_an_op_amps_output_current_rating_is_no_load():
    res = run(spec("opamp", MARGIN, ("output_current", ">=", 30, "mA"), point={}) | {
        "operating_point": {"supply": q(5, "V"), "ambient": q(50, "C")}},
        [part("A", **{"Current - Supply": "1mA", "Current - Output / Channel": "50mA"})],
        {"A": pad()})
    assert loss(res)["load_a"] == 0


def test_nothing_of_a_four_switch_loss_measured_elsewhere_is_certain():
    got = loss(at("buck_boost", rail(12, 5, 2), rows=[
        row("high_side_rds_on", "mohm", "VIN = 3 V, TJ = 25 C", max=40),
        row("low_side_rds_on", "mohm", "VIN = 3 V, TJ = 25 C", max=60)]))
    assert got["watts"] > 0 and got["low_w"] == 0


def test_a_load_below_the_first_one_of_a_curve_is_not_the_worst():
    res = at("buck", rail(5, 3.3, span(.01, 1, "A")), pad(
        efficiency=[curve([[.1, 90], [1, 95]])]))
    assert loss(res)["method"] == "curve"
    assert check(res, "A")["status"] == "meets"


def test_parts_are_grouped_only_with_those_that_meet_as_much():
    """OPEN is coolest and ties with NEAR, but is not shown to meet: it does not part NEAR
    from FAR, which tie with each other."""
    sp = spec("ldo", MARGIN, ("dropout_voltage", "<=", 300, "mV"),
              priorities=["junction_margin", "price"])
    parts = [ldo("OPEN", price=9), ldo("NEAR", price=2), ldo("FAR", price=1)]
    for p in parts[1:]:
        p["parameters"]["Voltage Dropout (Max)"] = "0.2V"
    res = run(sp, parts, {n: pad(theta_jc_bottom=q(k, "K/W"))
                          for n, k in (("OPEN", 0), ("NEAR", 8), ("FAR", 16))})
    ties = [sorted(t) for t in res["thermal"]["ties"]["junction_margin"]]
    assert ["NEAR", "OPEN"] in ties and ["FAR", "NEAR"] in ties and ["FAR", "OPEN"] not in ties
    assert [e["candidate"]["mpn"] for e in res["ranked"]] == ["FAR", "NEAR", "OPEN"]


@pytest.mark.parametrize(("size", "unit", "mm"), [(100, "mil", 2.54), (2, "mm", 2)])
def test_a_pad_and_a_board_in_inches_are_converted(size, unit, mm):
    seen = []
    solver = replace(flat(), theta=lambda board, pad_mm, *_: seen.append((board, pad_mm)) or 40)
    sp = spec("ldo", board={**BOARD, "area": q(4, "in2")})
    run(sp, [ldo("A")], {"A": pad(exposed_pad={"size": [size, size], "unit": unit})}, solver)
    board, pad_mm = seen[0]
    assert pad_mm == pytest.approx((mm, mm))
    assert board.area_mm2 == pytest.approx(4 * 25.4 ** 2)


def test_between_two_solved_powers_the_resistance_lies_on_a_line():
    solver = BoardSolver(theta=lambda b, p, watts, t: 50 - 5 * math.log2(watts), band_pct=0)
    model = BoardModel(None, solver, 25)
    for watts in (1, 1.5, 2, 3.7):
        assert model.theta((2, 2), watts) == pytest.approx(
            50 - 5 * math.log2(watts), abs=.5)
    assert model.theta((2, 2), 3) < model.theta((2, 2), 2.1)


def test_the_highest_ambient_is_one_at_which_the_part_settles():
    """A loss that rises steeply near the limit: at the ambient that would put the junction
    just at the limit it runs away, and a cooler junction allows a higher ambient."""
    steep = Loss("estimate", 5, 1, (Term("x", 1, 1, 1, at_c=25, drift=.04),))
    path = Path(lambda _: 40.0, None, 0.0)
    got = highest_ambient(steep, path, 125)["nominal"]
    at_the_limit = 125 - 40 * steep.at(125)[1]
    assert got > at_the_limit + 1
