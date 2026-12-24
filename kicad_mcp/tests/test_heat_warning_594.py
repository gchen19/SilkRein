"""#594 — a triage that chose without a junction temperature says so, once, and only
where heat matters.

Offline; the board is a fixed 40 K/W, so that every number can be followed by hand."""
from __future__ import annotations

import pytest
from silkrein.parts.footprints.triage_loss import LOSS_CLASSES

from kicad_mcp.footprints.triage import triage_parts
from tests.test_compare_parts_597 import html, model
from tests.test_compare_parts_597 import run as compare
from tests.test_junction_temperature_594 import (
    BOARD,
    POINT,
    flat,
    ldo,
    pad,
    part,
    q,
    row,
    span,
    table,
)

BUILD = {"boards": 10}
AMPS = {"field": "output_current", "op": ">=", "value": 500, "unit": "mA"}
LIMIT = {"field": "junction_temperature", "op": "<=", "value": 125, "unit": "C"}


def go(cls="ldo", parts=None, *, point=POINT, cons=(), thermal=None, **kw) -> dict:
    spec = {"part_class": cls, "constraints": list(cons), "build": BUILD, **kw}
    if point is not None:
        spec["operating_point"] = point
    more = {k: spec.pop(k) for k in ("electrical_characteristics", "weights", "ranking")
            if k in spec}
    res = triage_parts(spec, parts or [ldo("A"), ldo("B")], part_thermal=thermal,
                       board_solver=flat(), **more)
    assert res["ok"], res
    return res


def said(res: dict) -> list[str]:
    return [w for w in res.get("warnings", []) if "not marked down" in w]


def silent(res: dict) -> bool:
    """A part is left to choose, and nothing is said of heat."""
    assert res["ranked"]
    return not said(res)


# =============================================================================
# It is said
# =============================================================================

def test_it_is_said_once_with_the_loss_of_the_worst_part_and_what_to_give():
    # (5 - 3.3) V x 0.5 A = 0.85 W, and 5 V x 50 mA more in B
    res = go(parts=[ldo("A"), ldo("B", iq="50mA"), ldo("C")], cons=[AMPS],
             point={k: v for k, v in POINT.items() if k != "ambient"})
    assert res["selection_ok"] is True
    [text] = said(res)
    assert "no junction temperature was looked at" in text
    assert "B loses about 1.1 W at 5 V to 3.3 V and 0.5 A, the most of them" in text
    for what in ("a board", "operating_point.ambient", "a constraint on junction_temperature",
                 "part_thermal"):
        assert what in text


def test_it_names_only_what_is_missing():
    [text] = said(go(board=BOARD))
    give = text.partition("Give ")[2]
    assert "a board" not in give
    assert "ambient" not in give
    assert "junction_temperature" in give
    assert "part_thermal" in give


def test_a_missing_input_voltage_is_named_and_no_loss_is_made_up():
    [text] = said(go(point={"load_current": q(500, "mA")}))
    assert "the loss needs operating_point.input_voltage" in text
    assert " W" not in text


def test_verdicts_and_order_stay_as_they_were(monkeypatch):
    from silkrein.parts.footprints import triage_surface
    parts = [ldo("A", price=2.0), ldo("B", iq="50mA"), ldo("C", iq=None)]
    now = go(parts=parts, cons=[AMPS])
    [text] = said(now)
    monkeypatch.setattr(triage_surface, "heat_warnings", lambda *_: [])
    before = go(parts=parts, cons=[AMPS])
    assert now.pop("warnings") == [*before.pop("warnings", []), text]
    assert now == before
    assert "thermal" not in now


def test_temperatures_on_a_board_that_nothing_limits():
    # 50 °C + 0.85 W x 200 K/W and more
    spec = {"part_class": "ldo", "constraints": [AMPS], "operating_point": POINT,
            "board": BOARD, "build": BUILD}
    res = triage_parts(spec, [ldo("A")], part_thermal={"A": pad()}, board_solver=flat(200))
    assert res["selection_ok"] is True
    [text] = said(res)
    assert "nothing limits them" in text
    assert "A would reach about 220 °C" in text
    assert "part_thermal" not in text


def test_a_loss_limit_is_no_temperature_limit():
    res = go(cons=[{"field": "power_loss", "op": "<=", "value": 1, "unit": "W"}])
    assert len(said(res)) == 1


def ranked(*priorities: str, theta: float, parts=None, **chip) -> dict:
    parts = parts or [ldo("A"), ldo("B", price=3.0)]
    res = triage_parts(
        {"part_class": "ldo", "constraints": [AMPS], "operating_point": POINT, "board": BOARD,
         "build": BUILD, "priorities": list(priorities)}, parts,
        part_thermal={p["mpn"]: pad(**chip) for p in parts}, board_solver=flat(theta))
    assert res["selection_ok"] is True
    return res


@pytest.mark.parametrize(("theta", "text"), [
    (200, "A would reach about 220 °C"),            # 50 °C + 0.85 W x 200 K/W
    (5000, "A, B have no temperature at which loss and cooling balance")])
@pytest.mark.parametrize("priorities", [
    ("price",), ("price", "junction_temperature"), ("junction_temperature",),
    ("junction_margin",)])
def test_a_place_in_the_ranking_limits_no_temperature(priorities, theta, text):
    [warning] = said(ranked(*priorities, theta=theta))
    assert "nothing limits them" in warning
    assert text in warning


def test_ranked_on_a_part_is_too_hot_above_its_own_limit():
    # 50 °C + 0.85 W x 60 K/W = 101 °C
    assert silent(ranked("price", "junction_temperature", theta=60))
    limit = {"junction_max": q(85, "C")}
    [warning] = said(ranked("price", "junction_temperature", theta=60, **limit))
    assert "(its own limit is 85 °C)" in warning


def test_ranking_on_a_temperature_nobody_can_compute_is_no_look_at_it():
    assert "a board" in said(go(priorities=["junction_temperature"]))[0]


def test_a_converter_is_an_estimate_and_a_mosfet_conducts():
    buck = part("K", **{"Function": "Step-Down", "Output Configuration": "Positive",
                        "Synchronous Rectifier": "Yes"})
    rows = [row("high_side_rds_on", typ=0.1, unit="ohm"),
            row("low_side_rds_on", typ=0.05, unit="ohm")]
    point = {"input_voltage": q(12, "V"), "output_voltage": q(3.3, "V"),
             "load_current": q(3, "A")}
    [text] = said(go("buck", [buck], point=point, electrical_characteristics=[
        table("K", *rows)]))
    # 9 A² x (0.1 x 0.275 + 0.05 x 0.725) ohm
    assert "K loses about 0.57 W at 12 V to 3.3 V and 3 A, estimated from RDS(on)" in text
    assert "RDS(on) without its switching loss." in text
    [bare] = said(go("buck", [buck], point=point))      # nothing known: no figure
    assert " W" not in bare
    fet = part("Q", **{"FET Type": "N-Channel", "Rds On (Max) @ Id, Vgs": "100mOhm @ 3A, 10V"})
    [text] = said(go("mosfet", [fet], point={
        "load_current": q(3, "A"), "gate_voltage": q(10, "V")}))
    assert "Q loses about 0.9 W at 3 A in conduction alone" in text


FET = part("Q", **{"FET Type": "N-Channel", "Rds On (Max) @ Id, Vgs": "100mOhm @ 3A, 10V"})


def switched(fet=FET, amps=0.01, **point) -> dict:
    return go("mosfet", [fet], point={"load_current": q(amps, "A"), "gate_voltage": q(10, "V"),
                                      "frequency": q(1, "kHz"), **point})


def test_a_small_mosfet_that_switches_loses_at_most_what_it_switches():
    rated = {**FET, "parameters": {**FET["parameters"], "Drain to Source Voltage (Vdss)": "5V"}}
    assert silent(switched(rated))                          # 5 V x 10 mA
    assert silent(switched(input_voltage=q(9, "V")))        # 9 V x 10 mA
    for res in (switched(input_voltage=q(12, "V")), switched()):
        [text] = said(res)
        assert "the switching loss is not known" in text
        assert "below 0.1 W" in text
        assert "loses about" not in text
    [text] = said(switched(amps=3))
    assert "Q loses about 0.9 W at 3 A in conduction alone" in text


def test_an_op_amp_that_does_get_hot():
    amp = part("U", **{"Current - Supply": "10mA"})
    [text] = said(go("opamp", [amp], point={"supply": q(30, "V")}))
    assert "U loses about 0.3 W" in text


def test_the_comparison_page_shows_it(tmp_path):
    spec = {"part_class": "ldo", "constraints": [AMPS], "build": BUILD,
            "operating_point": POINT}
    res = compare(tmp_path, spec, [ldo("A"), ldo("B", iq="50mA")])
    [text] = said(res)
    assert "B loses about 1.1 W" in text
    assert said(model(res)) == [text]
    assert html(res).count("not marked down") >= 1


# =============================================================================
# It is not said
# =============================================================================

def test_not_where_a_temperature_is_judged_or_ranked_on():
    # without a board the check itself says what is missing
    res = go(cons=[LIMIT])
    assert res["selection_ok"] is False
    assert silent(res)
    assert silent(go(cons=[LIMIT], board=BOARD, thermal={"A": pad(), "B": pad()}))
    assert silent(go(cons=[{"field": "junction_margin", "op": ">=", "value": 0,
                              "unit": "K"}]))
    assert silent(go(board=BOARD, thermal={"A": pad()}, priorities=["junction_margin"]))
    assert silent(go(board=BOARD, thermal={"A": pad()}, ranking="weighted",
                       weights={"junction_temperature": 1, "price": 1}))


def test_not_without_an_operating_point_or_a_load():
    assert silent(go(point=None, cons=[AMPS]))
    assert silent(go(point={"input_voltage": q(5, "V")}))
    assert said(go(point={"input_voltage": q(5, "V")}, cons=[AMPS]))


@pytest.mark.parametrize(("cls", "p", "point"), [
    ("ldo", ldo("A"), {**POINT, "load_current": q(50, "mA")}),      # 85 mW
    ("opamp", part("A", **{"Current - Supply": "10uA"}), {"supply": q(1.8, "V")}),
    ("opamp", part("A"), {"supply": q(1.8, "V")}),
    ("buck", part("A"), {**POINT, "load_current": q(20, "mA")}),    # delivers 66 mW
    ("mosfet", part("A", **{"Rds On (Max) @ Id, Vgs": "10mOhm @ 3A, 10V"}),
     {"load_current": q(3, "A"), "gate_voltage": q(10, "V")}),      # 90 mW
])
def test_not_where_there_is_hardly_any_heat(cls, p, point):
    assert silent(go(cls, [p], point=point))


def test_the_loads_whole_range_counts():
    assert said(go(point={**POINT, "load_current": span(1, 500, "mA")}))


def test_not_for_a_class_without_a_loss_model():
    assert "mlcc" not in LOSS_CLASSES
    assert silent(go("mlcc", [part("A")], point={"supply": q(5, "V")}))


def test_not_where_no_part_is_left_or_none_can_do_it():
    assert not said(go(cons=[{**AMPS, "value": 9, "unit": "A"}]))
    assert not said(go(point={**POINT, "input_voltage": q(2, "V")}))
