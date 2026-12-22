"""#593 — characteristic curves read from vector plots into data.

The plots are drawn here from known data (``_plot_pdf.py``). Three real datasheets were
checked against points read by hand; their numbers are in
``datasets/characteristic_curves_593.json``.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkroute.parts.extraction import characteristic_curves as C
from silkroute.parts.extraction import curves_tool
from silkroute.parts.extraction.curve_reader import page as page_mod
from silkroute.parts.extraction.curve_reader.reader import read_plots
from silkroute.parts.extraction.curve_reader.surroundings import conditions_of
from silkroute.parts.extraction.curve_reader.text import title_unit
from silkroute.parts.footprints.triage_conditions import Asked, gaps

from tests._plot_pdf import (
    BLACK,
    BLUE,
    GREEN,
    GREY,
    RED,
    Axis,
    Chart,
    Sheet,
    decades,
    efficiency,
    percent,
    write,
)

needs_poppler = pytest.mark.skipif(
    not all(map(shutil.which, ("pdftocairo", "pdftotext", "pdftoppm"))),
    reason="poppler-utils not on PATH")

LOW, MID, HIGH = efficiency(1e-6, .12, .05), efficiency(2e-6, .25, .15), efficiency(8e-6, .5, .4)
THREE = {"VIN=2.5V": LOW, "VIN=3.6V": MID, "VIN=5V": HIGH}
SI = ["1µ", "10µ", "100µ", "1m", "10m", "100m", "1"]
BOX = (100.0, 500.0, 300.0, 640.0)


def load_axis(labels: list[str] = SI) -> Axis:
    return decades(-6, 0, labels)


def linear_load() -> Axis:
    return Axis(0, 3, {v / 2: f"{v / 2:g}" for v in range(7)})


def read(tmp_path: Path, sheet: Sheet):
    return read_plots(write(tmp_path / "plot.pdf", sheet), 1)


def only(tmp_path: Path, sheet: Sheet) -> C.Plot:
    got = read(tmp_path, sheet)
    assert (got.refused, len(got.plots)) == ([], 1)
    return got.plots[0]


def worst(plot: C.Plot, series: C.Series, f, n: int = 200) -> float:
    """The largest error, in the y axis's unit, over the stored curve."""
    lo, hi = series.points[0][0], series.points[-1][0]
    xs = Axis(lo, hi, {}, log=plot.x.scale == "log").spread(n)
    read_off = [C.value_at(plot, series, x, plot.x.unit) for x in xs]
    assert all(r.value is not None for r in read_off)
    return max(abs(r.value - f(x)) for r, x in zip(read_off, xs, strict=True))


def worst_known(plot: C.Plot, series: C.Series, f) -> float:
    """The largest error where the series has a value."""
    lo, hi = series.points[0][0], series.points[-1][0]
    got = [(x, C.value_at(plot, series, x, plot.x.unit).value) for x in Axis(lo, hi, {}).spread(99)]
    return max(abs(v - f(x)) for x, v in got if v is not None)


def by_label(plot: C.Plot) -> dict[str | None, C.Series]:
    out = {s.label: s for s in plot.series}
    assert len(out) == len(plot.series)
    return out


# --- known data comes back ----------------------------------------------------

STYLES = {
    "coloured": [(RED, ()), (BLUE, ()), (GREEN, ())],
    "black, told apart by their dashes": [(BLACK, ()), (BLACK, (4, 2)), (BLACK, (1, 1.5))],
}


@needs_poppler
@pytest.mark.parametrize("styles", STYLES.values(), ids=STYLES)
@pytest.mark.parametrize("axis", [load_axis, linear_load], ids=["log", "linear"])
def test_known_curves_come_back_within_half_a_point(tmp_path, styles, axis):
    """Done when: synthetic plots with known data, log axes and dashed curves."""
    sheet = Sheet()
    chart = Chart(sheet, BOX, axis(), percent())
    for f, (colour, dash) in zip(THREE.values(), styles, strict=True):
        chart.curve(lambda x, f=f: f(max(x, 1e-4)), colour, dash)
    chart.legend([(t, *style) for t, style in zip(THREE, styles, strict=True)])
    plot = only(tmp_path, sheet)
    assert plot.legend == {"entries": 3, "curves": 3, "matched": 3, "missing": []}
    assert plot.x.scale == ("log" if axis is load_axis else "linear")
    assert max(plot.x.fit_residual_pct, plot.y.fit_residual_pct) < 0.05
    got = by_label(plot)
    for label, f in THREE.items():
        assert got[label].matched_by == "legend"
        assert worst(plot, got[label], lambda x, f=f: f(max(x, 1e-4))) < 0.5
        volts = float(label[4:-1])
        assert got[label].measured_at == {"vin": {"min": volts, "max": volts, "unit": "V"}}


@needs_poppler
@pytest.mark.parametrize("labels", [
    ["1P", "10P", "100P", "1m", "10m", "100m", "1"],
    ["10^-6", "10^-5", "10^-4", "10^-3", "10^-2", "10^-1", "1"],
    ["0.000001", "0.00001", "0.0001", "0.001", "0.01", "0.1", "1"],
], ids=["micro read as P", "raised exponents", "decimals"])
def test_ticks_however_they_are_printed(tmp_path, labels):
    sheet = Sheet()
    Chart(sheet, BOX, load_axis(labels), percent()).curve(LOW, RED)
    plot = only(tmp_path, sheet)
    assert (plot.x.min, plot.x.max) == pytest.approx((1e-6, 1), rel=1e-3)
    assert worst(plot, plot.series[0], LOW) < 0.5
    assert any("micro sign" in w for w in plot.warnings) == ("1P" in labels)


@needs_poppler
def test_a_curve_in_hundreds_of_strokes_is_one_series(tmp_path):
    sheet = Sheet()
    Chart(sheet, BOX, load_axis(), percent()).curve(LOW, pieces=True)
    plot = only(tmp_path, sheet)
    assert len(plot.series) == 1
    assert worst(plot, plot.series[0], LOW) < 0.5


@needs_poppler
@pytest.mark.parametrize("pieces", [False, True])
def test_two_like_curves_that_cross_are_never_swapped(tmp_path, pieces):
    """Every stored series follows one of the two all the way. The two share a point,
    where every stroke of one could go on as the other's."""
    def rising(x: float) -> float:
        return 40 + 15 * x

    def falling(x: float) -> float:
        return 85 - 15 * x

    sheet = Sheet()
    chart = Chart(sheet, BOX, linear_load(), percent())
    for f in (rising, falling):
        chart.curve(f, BLACK, pieces=pieces, n=121)
    plot = only(tmp_path, sheet)
    assert plot.series
    for s in plot.series:
        assert min(worst_known(plot, s, f) for f in (rising, falling)) < 0.5
    if not pieces:
        assert len(plot.series) == 2


@needs_poppler
def test_dashes_drawn_one_by_one_are_one_series_with_its_gaps_unknown(tmp_path):
    sheet = Sheet()
    chart = Chart(sheet, BOX, load_axis(), percent())
    pts = chart.points(LOW, 601)
    for i in range(0, 600, 12):
        sheet.line(pts[i:i + 8], BLACK, 1.0)
    plot = only(tmp_path, sheet)
    (series,) = plot.series
    assert series.look == "#000000 dashed, drawn dash by dash"
    assert worst(plot, series, LOW) < 0.5


@needs_poppler
def test_a_curve_that_leaves_the_frame_has_no_value_out_there(tmp_path):
    """Over 100 % and back, along the frame's edge: cut there, never read as 100 %."""
    def f(x: float) -> float:
        return 60 + 90 * x * (3 - x) / 2.25 * 0.6

    sheet = Sheet()
    Chart(sheet, BOX, linear_load(), percent()).curve(f, RED)
    plot = only(tmp_path, sheet)
    (series,) = plot.series
    ((lo, hi),) = series.gaps
    assert (f(lo), f(hi)) == pytest.approx((100, 100), abs=0.7)
    middle = C.value_at(plot, series, 1.5, "A")
    assert middle.value is None
    assert "not drawn" in middle.why
    assert C.value_at(plot, series, 0.1, "A").value == pytest.approx(f(0.1), abs=0.5)
    assert C.value_at(plot, series, 2.9, "A").value == pytest.approx(f(2.9), abs=0.5)
    assert any("not drawn in one piece" in w for w in plot.warnings)


@needs_poppler
def test_two_plots_on_a_page_keep_their_own_axes_captions_and_conditions(tmp_path):
    sheet = Sheet()
    sheet.text(80, 740, "TA = 25°C, unless otherwise noted")
    right = (370.0, 500.0, 570.0, 640.0)
    for box, x, f, caption in ((BOX, load_axis(), LOW, "Figure 4. Efficiency, VOUT = 1.8 V"),
                               (right, linear_load(), HIGH, "Figure 5. Efficiency, VOUT = 3.3 V")):
        Chart(sheet, box, x, percent(), caption=caption).curve(lambda i, f=f: f(max(i, 0.05)), RED)
    got = read(tmp_path, sheet)
    assert [(p.figure, p.x.scale) for p in got.plots] == [
        ("Figure 4", "log"), ("Figure 5", "linear")]
    for plot, f, vout in zip(got.plots, (LOW, HIGH), (1.8, 3.3), strict=True):
        assert worst(plot, plot.series[0], lambda i, f=f: f(max(i, 0.05))) < 0.5
        at = plot.series[0].measured_at
        assert (at["vout"]["min"], at["temperature"]["min"]) == (vout, 25)


# --- which curve is whose -----------------------------------------------------

@needs_poppler
def test_a_legend_entry_without_a_curve_is_a_missing_series(tmp_path):
    """Done when: a missing series is reported, never silent."""
    sheet = Sheet()
    chart = Chart(sheet, BOX, load_axis(), percent())
    chart.curve(LOW, RED)
    chart.curve(HIGH, GREEN)
    chart.legend([("VIN=2.5V", RED, ()), ("VIN=3.6V", BLUE, ()), ("VIN=5V", GREEN, ())])
    plot = only(tmp_path, sheet)
    assert plot.legend == {"entries": 3, "curves": 2, "matched": 2, "missing": ["VIN=3.6V"]}
    assert any("missing series: 'VIN=3.6V'" in w for w in plot.warnings)
    assert set(by_label(plot)) == {"VIN=2.5V", "VIN=5V"}


@needs_poppler
def test_a_curve_without_a_legend_entry_has_no_label(tmp_path):
    sheet = Sheet()
    chart = Chart(sheet, BOX, load_axis(), percent())
    chart.curve(LOW, RED)
    chart.curve(HIGH, GREEN)
    chart.legend([("VIN=2.5V", RED, ())])
    plot = only(tmp_path, sheet)
    assert plot.legend == {"entries": 1, "curves": 2, "matched": 1, "missing": []}
    assert by_label(plot)[None].look == "#009900 solid"
    assert "vin" not in by_label(plot)[None].measured_at
    assert any("1 of 2 curves have no label: #009900 solid" in w for w in plot.warnings)


@needs_poppler
def test_two_entries_that_look_alike_are_not_told_apart(tmp_path):
    sheet = Sheet()
    chart = Chart(sheet, BOX, load_axis(), percent())
    chart.curve(LOW, BLACK)
    chart.curve(HIGH, BLACK)
    chart.legend([("VIN=2.5V", BLACK, ()), ("VIN=5V", BLACK, ())])
    plot = only(tmp_path, sheet)
    assert plot.legend["missing"] == ["VIN=2.5V", "VIN=5V"]
    assert [s.label for s in plot.series] == [None, None]
    assert any("looks like 'VIN=5V'" in w for w in plot.warnings)


@needs_poppler
def test_a_sample_a_printers_rounding_off_its_curve_still_matches(tmp_path):
    sheet = Sheet()
    chart = Chart(sheet, BOX, load_axis(), percent())
    chart.curve(LOW, (0.300, 0.500, 0.740))
    chart.curve(HIGH, (0.750, 0.300, 0.290))
    chart.legend([("VIN=2.5V", (0.304, 0.496, 0.744), ()), ("VIN=5V", (0.754, 0.304, 0.286), ())])
    got = by_label(only(tmp_path, sheet))
    assert got["VIN=2.5V"].points[0][1] > got["VIN=5V"].points[0][1] - 1
    assert {s.matched_by for s in got.values()} == {"legend"}


@needs_poppler
def test_a_sample_in_the_grids_own_style_is_no_gridline(tmp_path):
    """TPS61022: the first curve is black and as wide as the grid is."""
    sheet = Sheet()
    chart = Chart(sheet, BOX, load_axis(), percent())
    chart.curve(LOW, RED)
    sheet.line(chart.points(HIGH), GREY, 0.3)
    chart.legend([("VIN=2.5V", RED, ())])
    x, y = BOX[0] + 100, BOX[1] + 40
    sheet.line([(x, y + 2.4), (x + 20, y + 2.4)], GREY, 0.3)
    sheet.text(x + 24, y, "VIN=5V")
    plot = only(tmp_path, sheet)
    assert plot.legend == {"entries": 2, "curves": 2, "matched": 2, "missing": []}
    assert worst(plot, by_label(plot)["VIN=5V"], HIGH) < 0.5


@needs_poppler
def test_curves_drawn_with_filled_shapes_are_mentioned(tmp_path):
    sheet = Sheet()
    chart = Chart(sheet, BOX, load_axis(), percent())
    chart.curve(LOW, RED)
    for x, y in chart.points(HIGH, 40):
        sheet.ops.append(f"0 0 0 rg {x:.2f} {y:.2f} 2 1 re f")
    plot = only(tmp_path, sheet)
    assert len(plot.series) == 1
    assert any("40 small filled shapes" in w for w in plot.warnings)


@needs_poppler
def test_texts_at_the_curves_are_matched_by_a_leader_before_what_stands_nearest(tmp_path):
    """The text of the lower curve stands nearer to the upper one, and a line leads from
    it to its own."""
    sheet = Sheet()
    chart = Chart(sheet, BOX, linear_load(), percent())
    upper, lower = (lambda x: 90.0 - x), (lambda x: 40.0 - x)
    chart.curve(upper)
    chart.curve(lower)
    x, y = chart.at(0.6, 78)
    sheet.text(x, y, "VIN=5V")
    sheet.line([(x + 12, y - 2), chart.at(0.95, 39.05)], BLACK, 0.4)
    x, y = chart.at(2.2, 92)
    sheet.text(x, y, "VIN=3V")
    plot = only(tmp_path, sheet)
    got = by_label(plot)
    assert {k: s.matched_by for k, s in got.items()} == {"VIN=5V": "leader", "VIN=3V": "position"}
    assert C.value_at(plot, got["VIN=5V"], 2, "A").value == pytest.approx(38, abs=0.3)
    assert C.value_at(plot, got["VIN=3V"], 2, "A").value == pytest.approx(88, abs=0.3)
    assert any("'VIN=3V' matched only by standing nearest" in w for w in plot.warnings)


@needs_poppler
def test_texts_between_curves_are_matched_to_none(tmp_path):
    sheet = Sheet()
    chart = Chart(sheet, BOX, linear_load(), percent())
    chart.curve(lambda x: 70.0)
    chart.curve(lambda x: 50.0 + x)
    for x, text in ((0.5, "VIN=3V"), (1.8, "VIN=5V")):
        at = chart.at(x, 60)
        sheet.text(at[0], at[1] - 2.3, text)
    plot = only(tmp_path, sheet)
    assert [s.label for s in plot.series] == [None, None]
    assert plot.legend["missing"] == ["VIN=3V", "VIN=5V"]


# --- what is refused, by name -------------------------------------------------

def _second_axis(chart: Chart) -> None:
    for v in range(6):
        chart.s.text(chart.box[2] + 5, chart.at(chart.x.lo, 20 * v)[1] - 2.3, f"{v * 0.3:.1f}")



@needs_poppler
def test_a_second_y_axis_is_refused(tmp_path):
    sheet = Sheet()
    chart = Chart(sheet, BOX, load_axis(), percent())
    chart.curve(LOW, RED)
    _second_axis(chart)
    got = read(tmp_path, sheet)
    assert got.plots == []
    (refused,) = got.refused
    assert "second y axis" in refused["reason"]
    assert refused["figure"] == "Figure 1"


@needs_poppler
def test_a_poor_axis_fit_is_refused(tmp_path):
    """The labels say 0, 20, 41, 60, 80, 100 at even steps."""
    sheet = Sheet()
    y = Axis(0, 100, {0: "0", 20: "20", 40: "41", 60: "60", 80: "80", 100: "100"})
    Chart(sheet, BOX, load_axis(), y).curve(LOW, RED)
    got = read(tmp_path, sheet)
    assert got.plots == []
    assert "y axis: the fit is poor" in got.refused[0]["reason"]


@needs_poppler
@pytest.mark.parametrize(("x_title", "y_title", "says"), [
    ("Load Current", "Efficiency (%)", "x axis: its title 'Load Current' gives no unit"),
    ("Load Current (A)", "", "y axis: no title with a unit"),
])
def test_an_axis_without_a_unit_is_refused(tmp_path, x_title, y_title, says):
    sheet = Sheet()
    Chart(sheet, BOX, load_axis(), percent(), x_title, y_title).curve(LOW, RED)
    got = read(tmp_path, sheet)
    assert got.plots == []
    assert says in got.refused[0]["reason"]


@needs_poppler
def test_a_raster_plot_is_refused_by_name_and_its_neighbour_read(tmp_path):
    sheet = Sheet()
    Chart(sheet, BOX, load_axis(), percent()).curve(LOW, RED)
    sheet.picture(370, 500, 570, 640)
    sheet.text(470, 462, "Figure 2. Load Transient", 8, centre=True)
    got = read(tmp_path, sheet)
    assert [p.figure for p in got.plots] == ["Figure 1"]
    (refused,) = got.refused
    assert (refused["figure"], refused["title"]) == ("Figure 2", "Figure 2. Load Transient")
    assert "raster picture" in refused["reason"]


@needs_poppler
def test_the_order_curves_are_drawn_in_changes_nothing(tmp_path):
    readings = []
    for order in (list(THREE), list(THREE)[::-1]):
        sheet = Sheet()
        chart = Chart(sheet, BOX, load_axis(), percent())
        style = dict(zip(THREE, STYLES["coloured"], strict=True))
        for t in order:
            chart.curve(THREE[t], *style[t])
        chart.legend([(t, *style[t]) for t in THREE])
        readings.append(only(tmp_path, sheet))
    assert readings[0] == readings[1]


# --- conditions ---------------------------------------------------------------

def at(**spans: tuple[float, float]) -> dict:
    return {k: {"min": a, "max": b} for k, (a, b) in spans.items()}


def spans(got) -> dict:
    return {k: (v["min"], v["max"]) for k, v in got.measured_at.items()}


def test_the_nearer_text_wins_and_the_page_fills_in_the_rest():
    got = conditions_of("VIN = 5V", ["Efficiency, VOUT = 3.3 V"],
                        "VIN = 12 V, TA = 25°C, unless otherwise noted", {"iout"}, {"vin"})
    assert spans(got) == {"vin": (5, 5), "vout": (3.3, 3.3), "temperature": (25, 25)}


def test_the_page_does_not_answer_for_what_the_plot_says_in_words_not_read():
    """MCP16301: the caption's '12V VOUT' is not read, and the page's header says 3.3 V."""
    got = conditions_of("VIN = 24V", ["12V VOUT Efficiency vs. IOUT"],
                        "Unless otherwise indicated, VOUT = 3.3V, TA = +25°C", {"iout"}, {"vin"})
    assert spans(got) == {"vin": (24, 24), "temperature": (25, 25)}


def test_label_and_plot_that_disagree_leave_the_condition_out():
    got = conditions_of("VOUT = 1.8V", ["VOUT = 3.3 V"], None, set(), {"vout"})
    assert got.measured_at == {} or "vout" not in got.measured_at
    assert any("vout differently" in w for w in got.warnings)


def test_a_curve_without_its_label_gets_no_value_of_what_tells_curves_apart():
    got = conditions_of(None, ["VOUT = 3.3 V"], "VOUT = 5 V, TA = 25°C, unless otherwise noted",
                        set(), {"vout"})
    assert spans(got) == {"temperature": (25, 25)}


def test_units_in_a_symbol_font_are_mended_and_others_left():
    assert title_unit("Quiescent Current (PA)") == ("Quiescent Current", "µA")
    assert title_unit("Junction Temperature (qC)") == ("Junction Temperature", "°C")
    assert title_unit("Rdson - On Resistance - mW") == ("Rdson - On Resistance", "mΩ")
    assert title_unit("Power Loss (mW)") == ("Power Loss", "mW")
    assert title_unit("Load Current") is None


# --- a value off a stored curve -------------------------------------------------

def stored(points, *, x_scale="linear", y_scale="linear", gaps=(), quantity="iout", x_unit="A",
           **series) -> tuple[C.Plot, C.Series]:
    xs, ys = zip(*points, strict=True)
    s = C.Series("VIN = 5V", [list(p) for p in points], gaps=[list(g) for g in gaps], **series)
    return C.Plot("p1-1", 1, "", C.CurveAxis("I", x_unit, x_scale, min(xs), max(xs), quantity),
                  C.CurveAxis("E", "%", y_scale, min(ys), max(ys) + 1, "efficiency_pct"), [s],
                  False, "vector trace"), s


def test_values_between_points_lie_on_the_line_as_drawn():
    assert C.value_at(*stored([(0, 50), (2, 90)]), 1, "A").value == pytest.approx(70)
    # on a log x axis the middle of 0.01 and 1 is 0.1
    assert C.value_at(*stored([(.01, 50), (1, 90)], x_scale="log"), .1, "A").value == (
        pytest.approx(70))
    assert C.value_at(*stored([(0, 1), (2, 100)], y_scale="log"), 1, "A").value == (
        pytest.approx(10))


def test_nothing_is_extrapolated():
    plot, s = stored([(1, 50), (2, 90)])
    for x in (0.9, 2.1, 0):
        got = C.value_at(plot, s, x, "A")
        assert got.value is None
        assert "outside the curve, which runs from 1 to 2 A" in got.why
    assert C.value_at(plot, s, 2, "A") == C.Reading(90, "%")


def test_only_a_hair_past_its_end_a_curve_is_still_read():
    """0.3 % of the axis, the error of the reading itself; 1 % is outside."""
    plot, s = stored([(1, 50), (2, 90)])
    assert C.value_at(plot, s, 2.002, "A").value == 90
    assert C.value_at(plot, s, 0.998, "A").value == 50
    assert C.value_at(plot, s, 2.01, "A").value is None
    assert C.value_at(plot, s, 0.99, "A").value is None


def test_a_gap_and_a_step_have_no_value():
    plot, s = stored([(0, 50), (1, 60), (2, 80), (2, 40), (3, 45)], gaps=[(1, 2)])
    assert "not drawn from 1 to 2 A" in C.value_at(plot, s, 1.5, "A").why
    assert C.value_at(plot, s, 1, "A").value == 60
    assert "straight up or down" in C.value_at(plot, s, 2, "A").why


def test_a_curve_that_runs_back_has_no_value():
    plot, s = stored([(0, 50), (2, 60), (1, 80)])
    assert C.value_at(plot, s, 0.5, "A").value is None


def test_x_needs_a_unit_of_the_axis_kind():
    plot, s = stored([(0, 50), (2, 90)])
    assert C.value_at(plot, s, 1000, "mA").value == pytest.approx(70)
    for unit in ("", None, "V", "furlong"):
        with pytest.raises(C.CurveError):
            C.value_at(plot, s, 1, unit)
    with pytest.raises(C.CurveError):
        C.value_at(plot, s, float("nan"), "A")


def test_a_reading_is_held_against_an_operating_point_at_its_conditions():
    plot, s = stored([(0, 50), (2, 90)], measured_at={"vin": {"min": 5, "max": 5, "unit": "V"}})
    given = C.given_at(plot, s, 500, "mA")
    assert (given.spans["iout"], given.spans["vin"]) == ((0.5, 0.5), (5, 5))
    here, elsewhere = ({"supply": Asked((v, v)), "load": Asked((0.5, 0.5))} for v in (5, 12))
    assert gaps("efficiency_pct", given, here) == {}
    assert list(gaps("efficiency_pct", given, elsewhere)) == ["supply"]


def test_what_measured_at_leaves_out_is_not_read_from_the_words():
    plot, s = stored([(0, 50), (2, 90)], conditions="VOUT = 1.8 V; PULSE SKIP")
    given = C.given_at(plot, s, 1, "A")
    assert "vout" not in given.spans
    assert "vout" in given.unsure
    assert "PULSE SKIP" in " ".join(given.unread)


# --- the format ---------------------------------------------------------------

def table(**plot) -> dict:
    axis = {"title": "I", "unit": "A", "scale": "log", "min": 0.001, "max": 1,
            "quantity": "iout", "fit_residual_pct": 0.01}
    return {"format": C.CURVES_FORMAT, "mpn": "EX1", "plots": [{
        "id": "p1-1", "page": 1, "origin": "vector trace", "reviewed": False, "x": axis,
        "y": axis | {"title": "Eff", "unit": "%", "scale": "linear", "min": 0, "max": 100,
                     "quantity": "efficiency_pct"},
        "series": [{"label": "VIN = 5V", "points": [[0.01, 50], [0.1, 80]]}]} | plot]}


def test_a_good_file_round_trips(tmp_path):
    held = C.table_from_dict(table())
    path = C.save_curves(held, tmp_path)
    assert path.name == "EX1.curves.json"
    again = C.load_curves(path)
    assert again.plots == held.plots
    assert "[[0.01, 50.0], [0.1, 80.0]]" in path.read_text()
    tables, problems = C.load_curves_dir(tmp_path)
    assert (list(tables), problems) == (["EX1"], [])
    assert [s.label for _, s in again.find(y="efficiency_pct", x="iout")] == ["VIN = 5V"]


AXIS = table()["plots"][0]["x"]


@pytest.mark.parametrize(("change", "says"), [
    ({"reviewed": None}, "reviewed: true or false must be stated"),
    ({"origin": "guess"}, "origin"),
    ({"page": 0}, "page"),
    ({"x": AXIS | {"unit": ""}}, "x.unit: an axis needs its unit"),
    ({"x": AXIS | {"unit": "V"}}, "does not convert to A for iout"),
    ({"x": AXIS | {"min": 0}}, "a log axis starts above 0"),
    ({"x": AXIS | {"fit_residual_pct": None}}, "states the fit_residual_pct"),
    ({"series": []}, "at least one series"),
    ({"series": [{"label": None, "points": [[0.01, 50]]}]}, "at least two pairs"),
    ({"series": [{"label": None, "points": [[0.01, 50], [0.1, 180]]}]}, "outside the axes"),
    ({"series": [{"label": None, "points": [[0.01, 50], [3, 80]]}]}, "outside the axes"),
    ({"series": [{"label": "a", "points": [[0.01, 50], [0.1, 80]], "matched_by": "colour"}]},
     "matched_by"),
    ({"series": [{"label": "a", "points": [[0.01, 50], [0.1, 80]], "gaps": [[0.05, 0.02]]}]},
     "gaps"),
    ({"series": [{"label": "a", "points": [[0.01, 50], [0.1, 80]], "gaps": [0.02, 0.05]}]},
     "gaps"),
    ({"series": [{"points": [[0.01, 50], [0.1, 80]]}]}, "no label"),
    ({"series": [{"label": "a", "points": [[0.01, 50], [0.1, 80]],
                  "measured_at": {"vin": 5}}]}, "measured_at"),
])
def test_a_bad_plot_is_named(change, says):
    assert any(says in p for p in C.validate_curves(table(**change)))


def test_two_plots_with_one_id_are_refused():
    twice = table()
    twice["plots"] *= 2
    assert any("the id" in p and "p1-1" in p for p in C.validate_curves(twice))


def test_the_validator_takes_the_good_plot_and_no_other_format():
    assert C.validate_curves(table()) == []
    assert C.validate_curves({"format": "kicad_mcp.electrical_characteristics/1"})
    assert C.validate_curves(table() | {"mpn": "", "plots": []}) == [
        "curves: the table names no mpn", "curves: the table has no plots"]


def test_a_plot_read_by_a_person_needs_no_fit():
    axis = {k: v for k, v in AXIS.items() if k != "fit_residual_pct"}
    assert C.validate_curves(table(origin="read by a person", x=axis)) == []


# --- the tool -----------------------------------------------------------------

@pytest.fixture
def datasheet(tmp_path) -> Path:
    """Page 1 text, page 2 two plots, one of them with two y axes, page 3 another plot."""
    front, two, other = Sheet(), Sheet(), Sheet()
    front.text(80, 700, "EX1234 step-down converter")
    Chart(two, BOX, load_axis(), percent()).curve(LOW, RED)
    chart = Chart(two, (370.0, 500.0, 540.0, 640.0), load_axis(), percent(),
                  caption="Figure 2. Efficiency and Loss")
    chart.curve(LOW, RED)
    _second_axis(chart)
    volts = Axis(0, 5, {v: str(v) for v in range(6)})
    Chart(other, BOX, linear_load(), volts, y_title="Output Voltage (V)",
          caption="Figure 3. Output Voltage vs Load").curve(lambda x: 3.3 - 0.01 * x, BLUE)
    return write(tmp_path / "ds.pdf", front, two, other)


def no_net(*a, **k):
    msg = "no lookup was asked for"
    raise AssertionError(msg)


def get(datasheet: Path, cache: Path, **k) -> dict:
    return curves_tool.get_curves("EX1234", cache, pdf_path=str(datasheet), supply=no_net,
                                  fetch=no_net, **k)


@needs_poppler
def test_the_tool_finds_the_efficiency_page_and_names_what_it_did_not_read(datasheet, tmp_path):
    cache = tmp_path / "cache"
    got = get(datasheet, cache)
    assert (got["ok"], got["status"], got["pages"]) == (True, "extracted", [2])
    (plot,) = got["plots"]
    assert (plot["figure"], plot["reviewed"], plot["page"]) == ("Figure 1", False, 2)
    (refused,) = got["not_read"]
    assert refused["figure"] == "Figure 2"
    assert "second y axis" in refused["reason"]
    held = C.load_curves(got["curves_path"])
    assert held.not_read == got["not_read"]
    assert worst(held.plots[0], held.plots[0].series[0], LOW) < 0.5
    image = cache / plot["check_image"]
    assert image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    # nothing beside the file and its images, and the second call reads the file
    assert {p.name for p in cache.iterdir()} == {"EX1234.curves.json", "EX1234.curves"}
    assert get(datasheet, cache)["status"] == "cached"


@needs_poppler
def test_other_pages_add_to_the_file_and_a_corrected_plot_stays(datasheet, tmp_path):
    cache = tmp_path / "cache"
    path = Path(get(datasheet, cache)["curves_path"])
    data = json.loads(path.read_text())
    data["plots"][0] |= {"reviewed": True, "title": "corrected"}
    path.write_text(json.dumps(data))
    got = get(datasheet, cache, pages=[2, 3])
    assert [(p["figure"], p["reviewed"]) for p in got["plots"]] == [
        ("Figure 1", True), ("Figure 3", False)]
    assert got["plots"][0]["title"] == "corrected"
    assert any("p2-" in w and "not replaced" in w for w in got["warnings"])
    assert len(got["not_read"]) == 1
    again = get(datasheet, cache, pages=[2], overwrite=True)
    assert [(p["figure"], p["reviewed"]) for p in again["plots"]] == [
        ("Figure 1", False), ("Figure 3", False)]


@needs_poppler
def test_pages_over_the_limit_are_named(datasheet, tmp_path, monkeypatch):
    monkeypatch.setattr(curves_tool, "MAX_PAGES", 1)
    got = get(datasheet, tmp_path / "cache", pages=[2, 3])
    assert got["pages"] == [2]
    assert any("pages 3 were not read" in w for w in got["warnings"])


@needs_poppler
def test_new_plots_never_go_into_another_parts_file(datasheet, tmp_path):
    """EX1234Q's file answers for EX1234, which it names; what is read of EX1234's own
    datasheet has a file of its own."""
    cache = tmp_path / "cache"
    path = Path(get(datasheet, cache)["curves_path"])
    other = json.loads(path.read_text()) | {"mpn": "EX1234Q", "aliases": ["EX1234"]}
    path.unlink()
    held = cache / "EX1234Q.curves.json"
    held.write_text(json.dumps(other))
    assert get(datasheet, cache)["curves_path"] == str(held)
    before = held.read_bytes()
    got = get(datasheet, cache, pages=[3])
    assert Path(got["curves_path"]).name == "EX1234.curves.json"
    assert [p["figure"] for p in got["plots"]] == ["Figure 3"]
    assert held.read_bytes() == before


@needs_poppler
def test_a_figure_read_the_second_time_leaves_the_list_of_those_not_read(datasheet, tmp_path):
    cache = tmp_path / "cache"
    path = Path(get(datasheet, cache)["curves_path"])
    data = json.loads(path.read_text())
    data["not_read"].append({"page": 2, "figure": "Figure 1", "title": "", "box": None,
                             "reason": "an earlier version did not find it"})
    path.write_text(json.dumps(data))
    got = get(datasheet, cache, pages=[2], overwrite=True)
    assert [r["figure"] for r in got["not_read"]] == ["Figure 2"]


@needs_poppler
def test_a_plot_is_found_by_its_caption(datasheet, tmp_path):
    got = get(datasheet, tmp_path / "cache", caption="output voltage vs load")
    assert (got["pages"], [p["figure"] for p in got["plots"]]) == ([3], ["Figure 3"])
    assert get(datasheet, tmp_path / "c2", caption="thermal derating") == {
        "ok": False, "part_number": "EX1234", "pdf_path": str(datasheet),
        "pdf_source": "pdf_path", "pdf_pages": 3, "pages": [], "warnings": [],
        "error": "no page's text shows the text 'thermal derating': pass pages=[...]"}


@needs_poppler
def test_curves_of_another_pdf_are_not_mixed(datasheet, tmp_path):
    cache = tmp_path / "cache"
    get(datasheet, cache)
    sheet = Sheet()
    sheet.text(80, 700, "EX1234")
    Chart(sheet, BOX, load_axis(), percent()).curve(HIGH, RED)
    other = write(tmp_path / "rev_b.pdf", sheet)
    got = get(other, cache, pages=[1])
    assert not got["ok"]
    assert "another PDF" in got["error"]
    got = get(other, cache, pages=[1], overwrite=True)
    assert [p["page"] for p in got["plots"]] == [1]


@needs_poppler
def test_pages_without_a_readable_plot_write_nothing(datasheet, tmp_path):
    got = get(datasheet, tmp_path / "cache", pages=[1])
    assert not got["ok"]
    assert "no plot could be read" in got["error"]
    assert list((tmp_path / "cache").iterdir()) == []


def test_without_poppler_the_tool_says_so(datasheet, tmp_path, monkeypatch):
    monkeypatch.setattr(page_mod.shutil, "which", lambda tool: None)
    got = get(datasheet, tmp_path / "cache", pages=[2])
    assert not got["ok"]
    assert "needs poppler-utils" in got["not_read"][0]["reason"]


# --- three real datasheets ----------------------------------------------------

def test_the_record_of_hand_read_points_holds_up():
    """The PDFs are not in the repository: the record says what was read, by whom first,
    and how far apart the two are."""
    record = json.loads((Path(__file__).parent / "datasets" / "characteristic_curves_593.json")
                        .read_text(encoding="utf-8"))
    plots = record["plots"]
    assert len({p["manufacturer"] for p in plots}) >= 2
    assert len(plots) >= 3
    errors = []
    for p in plots:
        assert all(p[k] for k in ("mpn", "pdf_url", "pdf_sha256", "page", "figure"))
        errors += [abs(e - h) for s in p["series"].values() for _, h, e in s]
    assert record["points"] == len(errors)
    assert record["largest_error"] == pytest.approx(max(errors), abs=0.006)
    assert record["mean_error"] == pytest.approx(sum(errors) / len(errors), abs=0.006)
    assert sum(e > 0.5 for e in errors) == record["points_over_half"]
