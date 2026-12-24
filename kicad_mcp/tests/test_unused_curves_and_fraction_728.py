"""#728 — one warning for each part and reason for the curves that are not used, and an
"Efficiency" axis up to 1.0 read as the fraction it is."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.parts.extraction.characteristic_curves import value_at
from silkrein.parts.extraction.curve_reader.reader import read_plots

from tests._plot_pdf import BLUE, RED, Axis, Chart, Sheet, decades, efficiency, percent, write
from tests.test_curves_to_loss_594 import POINT, held
from tests.test_junction_temperature_594 import pad, part, run, spec

needs_poppler = pytest.mark.skipif(
    not all(map(shutil.which, ("pdftocairo", "pdftotext", "pdftoppm"))),
    reason="poppler-utils not on PATH")


# --- the warnings ---------------------------------------------------------------------

def figures(mpn: str, *plots: dict) -> dict:
    """A curves file with several figures of four curves each."""
    file = held(mpn=mpn)
    [first] = file["plots"]
    file["plots"] = [{**first, "id": f"p{i}", "figure": f"Figure 9-{i}", **more, "series": [
        {**first["series"][0], "label": f"{v}V", "measured_at": more.get("at", {})}
        for v in (8, 12, 24, 36)]} for i, more in enumerate(plots, 7)]
    for p in file["plots"]:
        p.pop("at", None)
    return file


def test_curves_that_are_not_used_take_one_warning_for_each_part_and_reason():
    vout = {"vout": {"min": 1.8, "max": 1.8, "unit": "V"}}
    files = [figures("A1", {"at": vout}, {"at": vout}, {}), figures("B2", {"at": vout})]
    res = run(spec("buck", point=POINT), [part("A1"), part("B2")],
              {"A1": pad(), "B2": pad()}, curves=files)
    lines = [w.split(" efficiency curves not used (of each: ") for w in res["warnings"]
             if "curve" in w]
    assert lines == [
        ["A1: 8", "it states no input voltage): Figure 9-7 p.7; Figure 9-8 p.7"],
        ["A1: 4", "it states no input and no output voltage): Figure 9-9 p.7"],
        ["B2: 4", "it states no input voltage): Figure 9-7 p.7"]]
    # each curve keeps its line in the result
    each = res["thermal"]["curves"]["A1"]["not_used"]
    assert len(each) == 12
    assert each[1] == "Figure 9-7 p.7 (12V): it states no input voltage"


# --- the axis ---------------------------------------------------------------------------

AT_12V, AT_5V = efficiency(8e-6, .5, .4), efficiency(2e-6, .25, .15)


def tenths(low: int, high: int, by: float = .1) -> Axis:
    return Axis(low * by, high * by, {v * by: f"{v * by:.1f}" for v in range(low, high + 1)})


def drawn(tmp_path: Path, y: Axis, title: str = "Efficiency", factor: float = .01):
    s = Sheet()
    c = Chart(s, (100., 500., 300., 640.), decades(-3, 0, ["0.001", "0.010", "0.100", "1.000"]),
              y, y_title=title, caption="Figure 5-12. VOUT = 3.3 V Efficiency")
    for f, colour in ((AT_12V, RED), (AT_5V, BLUE)):
        c.curve(lambda i, f=f: min(max(factor * f(i), y.lo), y.hi), colour)
    c.legend([("Vin = 12 V", RED, ()), ("Vin = 5 V", BLUE, ())])
    return read_plots(write(tmp_path / "plot.pdf", s), 1)


@needs_poppler
@pytest.mark.parametrize("low", [0, 1, 5])
def test_an_efficiency_up_to_one_is_a_fraction(tmp_path, low):
    got = drawn(tmp_path, tenths(low, 10))
    assert got.refused == []
    [plot] = got.plots
    assert (plot.y.unit, plot.y.quantity) == ("%", "efficiency_pct")
    assert (plot.y.min, plot.y.max) == pytest.approx((10 * low, 100), abs=.01)
    real = {"Vin = 12 V": AT_12V, "Vin = 5 V": AT_5V}
    assert {s.label for s in plot.series} == set(real)
    for series in plot.series:
        f = real[series.label]
        assert value_at(plot, series, .5, "A").value == pytest.approx(f(.5), abs=.5)
    assert any("read as a fraction" in w for w in plot.warnings)


@needs_poppler
@pytest.mark.parametrize(("axis", "title", "factor"), [
    (percent(), "Efficiency", 1), (tenths(0, 10, 1.), "Efficiency", .1),
    (tenths(0, 5, .2), "Gain", .01), (tenths(0, 6, .2), "Efficiency", .01),
    (tenths(0, 9), "Efficiency", .01)],
    ids=["0 to 100", "0 to 10", "no efficiency", "0 to 1.2", "0 to 0.9"])
def test_an_axis_that_could_be_either_is_still_refused(tmp_path, axis, title, factor):
    assert drawn(tmp_path, tenths(0, 10)).plots             # the same plot with 1.0 is read
    got = drawn(tmp_path, axis, title, factor)
    assert got.plots == []
    assert "gives no unit" in got.refused[0]["reason"]


@needs_poppler
def test_captions_of_two_lines_stay_under_their_plots(tmp_path):
    """The TPS562201's page: under two plots that are not read stand captions of two lines,
    then these. The second line counted as something between a caption and the plot below
    it, so each plot got the caption above: 1.5 V for the plot of 3.3 V."""
    s = Sheet()
    for volts, y0 in (("1.5", 420.), ("3.3", 224.)):
        c = Chart(s, (100., y0, 300., y0 + 133), decades(-3, 0, ["1m", "10m", "100m", "1"]),
                  tenths(1, 10), y_title="Efficiency", caption="")
        c.curve(lambda i: max(.01 * AT_12V(i), .1), RED)
        s.text(200, y0 - 33, f"Figure 5-1{volts[0]}. VOUT = {volts} V Efficiency, L =", 11,
               centre=True)
        s.text(200, y0 - 45, "2.2 µH", 11, centre=True)
    s.text(200, 583, "Figure 5-8. Switching Frequency vs", 11, centre=True)
    s.text(200, 571, "Output Current", 11, centre=True)
    got = read_plots(write(tmp_path / "plot.pdf", s), 1)
    assert {p.box[1]: p.series[0].measured_at["vout"]["max"] for p in got.plots} == {
        792. - 420 - 133: 1.5, 792. - 224 - 133: 3.3}
