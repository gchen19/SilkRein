"""#593 -> #594: an efficiency curve read off a datasheet's plot gives a converter's loss
and junction temperature."""
from __future__ import annotations

import itertools
import json
import shutil

import pytest
from silkroute.parts.extraction import characteristic_curves as C
from silkroute.parts.extraction import curves_tool
from silkroute.parts.extraction.curve_reader.text import axis_quantity
from silkroute.server import server

from tests._plot_pdf import (
    BLUE,
    RED,
    Chart,
    Sheet,
    decades,
    efficiency,
    percent,
    write,
)
from tests.test_junction_temperature_594 import entry, pad, part, q, run, span, spec

POINT = {"input_voltage": q(5, "V"), "output_voltage": q(1.8, "V"), "load_current": q(.5, "A")}


def held(eta: float = 90.0, *, mpn: str = "A", vin=5, vout=1.8, label: str | None = "VIN = 5V",
         scale: str = "linear", **series) -> dict:
    """A curves file with one level efficiency curve from 10 mA to 1 A."""
    at = {k: span(v, v, "V") for k, v in (("vin", vin), ("vout", vout)) if v is not None}
    return {"format": C.CURVES_FORMAT, "mpn": mpn, "plots": [{
        "id": "p7-1", "page": 7, "figure": "Figure 5", "origin": "read by a person",
        "reviewed": True,
        "x": {"title": "Load", "unit": "mA", "scale": scale, "min": 10, "max": 1000,
              "quantity": "iout"},
        "y": {"title": "Efficiency", "unit": "%", "scale": "linear", "min": 0, "max": 100,
              "quantity": "efficiency_pct"},
        "series": [{"label": label, "points": [[10, eta], [1000, eta]], "measured_at": at,
                    **series}]}]}


def buck(curves, *, thermal=None, cls="buck", ask=()) -> dict:
    return run(spec(cls, *ask, point=POINT), [part("A")], {"A": thermal or pad()}, curves=curves)


def loss(curves, **kw) -> dict:
    return entry(buck(curves, **kw), "A")["thermal"]["loss"]


def test_a_stored_curve_gives_the_loss():
    at = {"vin": span(5, 5, "V"), "vout": span(1.8, 1.8, "V"), "temperature": span(50, 50, "C")}
    got = loss(held(90, measured_at=at))
    assert got["method"] == "curve"
    # 0.9 W out; read by a person, so a point worse than what it reads
    assert got["watts"] == pytest.approx(.9 * (1 / .9 - 1), abs=1e-6)
    assert got["high_w"] == pytest.approx(.9 * (1 / .89 - 1), abs=1e-6)
    assert "Figure 5 p.7 (VIN = 5V)" in got["notes"][0]


@pytest.mark.parametrize(("curve", "why"), [
    (held(vin=12), "supply: given at 12 V, project is 5 V"),
    (held(vout=3.3), "output voltage: given at 3.3 V"),
    (held(vin=None), "states no input voltage"),
    (held(vin=None, vout=None), "states no input and no output voltage"),
    (held(gaps=[[100, 900]]), "not drawn from 100 to 900 mA")])
def test_a_stored_curve_from_elsewhere_gives_none_and_says_why(curve, why):
    res = buck(curve)
    got = entry(res, "A")["thermal"]["loss"]
    assert got["method"] == "estimate" and got["high_w"] is None
    assert why in json.dumps([got, res["thermal"], res.get("warnings")], ensure_ascii=False)


def test_a_curve_nobody_can_name_is_not_used():
    assert loss(held(label=None))["method"] == "curve"      # the only one of its plot
    file = held(label=None)
    file["plots"][0]["legend"] = {"missing": ["VIN = 5V", "VIN = 3.3V"]}
    res = buck(file)
    assert entry(res, "A")["thermal"]["loss"]["method"] == "estimate"
    [why] = res["thermal"]["curves"]["A"]["not_used"]
    assert "nobody knows which" in why
    assert any("A: " in w and "nobody knows which" in w for w in res["warnings"])


@pytest.mark.parametrize(("mpn", "title", "other"), [
    ("TPS62933", "Figure 8-18. TPS62933 Efficiency, VOUT = 3.3 V", None),
    ("TPS62933DRLR", "Figure 8-18. TPS62933 Efficiency", None),
    ("TPS62933", "TPS6293x Efficiency", None),
    ("TPS62933", "Efficiency of the TPS62932 and the TPS62933", None),
    ("TPS62933", "Efficiency with L = IHLP5050 at 500 kHz", None),
    ("TPS62933", "Efficiency, VOUT = 5 V", None),
    ("TPS62933", "Figure 8-21. TPS62932 Efficiency, VOUT = 5 V", "TPS62932"),
    ("TPS62933DRLR", "Figure 8-22. TPS62933F Efficiency", "TPS62933F")])
def test_a_figure_of_another_member_of_the_family_is_not_ours(mpn, title, other):
    """#598: one datasheet for TPS62932, TPS62933, TPS62933F and O has a figure for each."""
    file = held(mpn=mpn)
    file["plots"][0]["title"] = title
    res = run(spec("buck", point=POINT), [part(mpn)], {mpn: pad()}, curves=file)
    assert entry(res, mpn)["thermal"]["loss"]["method"] == ("estimate" if other else "curve")
    if other:
        assert any(f"its title says it is the {other}'s" in w for w in res["warnings"])


def test_an_efficiency_plot_over_an_axis_nobody_knows_is_named():
    """#598: it was left out without a word."""
    file = held()
    file["plots"][0]["x"] |= {"title": "I in the coil", "quantity": None}
    res = buck(file)
    assert entry(res, "A")["thermal"]["loss"]["method"] == "estimate"
    assert any("nobody knows what its x axis 'I in the coil' is" in w for w in res["warnings"])
    file["plots"][0]["x"] |= {"title": "Input voltage", "unit": "V", "quantity": "vin"}
    assert "x axis" not in json.dumps(buck(file).get("warnings"))    # another kind of curve


@pytest.mark.parametrize("title", ["I-Load", "ILOAD", "I_OUT", "Load Current", "IO"])
def test_the_names_of_a_load_axis(title):
    assert axis_quantity(title, "A") == "iout"


def test_a_log_axis_is_read_as_drawn():
    file = held(scale="log")
    file["plots"][0]["series"][0]["points"] = [[10, 80], [1000, 90]]
    at_100ma = spec("buck", point={**POINT, "load_current": q(100, "mA")})
    got = entry(run(at_100ma, [part("A")], {"A": pad()}, curves=file), "A")["thermal"]["loss"]
    assert got["watts"] == pytest.approx(.18 * (1 / .85 - 1), abs=1e-6)


def test_a_curve_that_reads_no_loss_at_all_gives_none():
    got = loss(held(100))
    assert got["method"] == "estimate"
    assert any("which gives no loss" in x for x in got["lacks"])


def test_an_unreviewed_curve_is_said_to_be_one():
    file = held(90)
    assert "warnings" not in buck(file)
    file["plots"][0]["reviewed"] = False
    assert "not reviewed" in loss(file)["notes"][0]
    [warning] = buck(file)["warnings"]
    assert warning.startswith("A: ") and "not reviewed: Figure 5 p.7 (VIN = 5V)" in warning


def test_hand_points_and_a_file_are_one_kind_of_curve_in_any_order():
    hand = {"quantity": "efficiency_pct", "x": "load_current", "x_unit": "mA", "y_unit": "%",
            "points": [[10, 80], [1000, 80]], "source": "own measurement",
            "conditions": {"vin": span(5, 5, "V"), "vout": span(1.8, 1.8, "V")}}
    both = loss(held(90), thermal=pad(efficiency=[hand]))
    assert both["watts"] == pytest.approx(.9 * (1 / .8 - 1), abs=1e-6)        # the worse one counts
    two = [loss(list(files)) for files in itertools.permutations([held(90), held(85)])]
    assert two[0] == two[1]
    assert two[0]["watts"] == pytest.approx(.9 * (1 / .85 - 1), abs=1e-6)


def test_curves_of_another_part_or_class_change_nothing():
    assert loss(held(90, mpn="B"))["method"] == "estimate"
    point = {"input_voltage": q(5, "V")}
    params = {"Voltage - Output (Min/Fixed)": "1.8V", "Output Type": "Fixed"}
    ldos = [run(spec("ldo", point=point), [part("A", **params)], {"A": pad()}, **kw)["ranked"]
            for kw in ({}, {"curves": held(90)})]
    assert ldos[0] == ldos[1]


def test_a_faulty_curves_file_is_named_not_skipped_in_silence(tmp_path):
    bad = held()
    bad["plots"][0]["x"]["unit"] = ""
    (tmp_path / "A.curves.json").write_text(json.dumps(bad))
    res = buck(str(tmp_path))
    assert entry(res, "A")["thermal"]["loss"]["method"] == "estimate"
    assert any("x.unit" in w for w in res["warnings"])


@pytest.mark.skipif(not all(map(shutil.which, ("pdftocairo", "pdftotext", "pdftoppm"))),
                    reason="poppler-utils not on PATH")
def test_from_the_plot_in_the_pdf_to_the_junction_temperature(tmp_path):
    """The whole way through both MCP-side functions: a drawn plot with a known curve, the
    curve file, the loss at 0.5 A, and the temperature on the project's board."""
    at_5v, at_3v3 = efficiency(8e-6, .5, .4), efficiency(2e-6, .25, .15)
    sheet = Sheet()
    chart = Chart(sheet, (100., 500., 300., 640.),
                  decades(-6, 0, ["1µ", "10µ", "100µ", "1m", "10m", "100m", "1"]), percent(),
                  caption="Figure 1. Efficiency vs Load Current, VOUT = 1.8 V")
    for f, colour in ((at_5v, RED), (at_3v3, BLUE)):
        chart.curve(f, colour)
    chart.legend([("VIN=5V", RED, ()), ("VIN=3.3V", BLUE, ())])
    pdf = write(tmp_path / "ds.pdf", sheet)
    made = curves_tool.get_curves("BUCK1", tmp_path / "curves", pdf_path=str(pdf),
                                  supply=None, fetch=None)
    assert made["ok"], made

    ask = {"part_class": "buck", "operating_point": {**POINT, "ambient": q(50, "C")},
           "constraints": [{"field": "junction_temperature", "op": "<=", "value": 125,
                            "unit": "C"}],
           "board": spec()["board"]}
    say = {"BUCK1": pad()}
    got = {vin: server.triage_parts(
        {**ask, "operating_point": {**ask["operating_point"], "input_voltage": q(vin, "V")}},
        [part("BUCK1")], part_thermal=say, curves_dir=str(tmp_path / "curves"))
        for vin in (5, 3.3)}
    for vin, f in ((5, at_5v), (3.3, at_3v3)):
        heat = entry(got[vin], "BUCK1")["thermal"]
        assert heat["loss"]["method"] == "curve", got[vin]["warnings"]
        assert heat["loss"]["watts"] == pytest.approx(.9 * (100 / f(.5) - 1), rel=.02)
        assert 50 < heat["junction_c"]["nominal"] < 125
    without = entry(server.triage_parts(ask, [part("BUCK1")], part_thermal=say), "BUCK1")
    assert without["thermal"]["loss"]["method"] == "estimate"
