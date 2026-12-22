"""#593 — what stands around a plot, and what the reader refuses: labels and captions that
give a voltage, captions above their plots, whose a legend is, second axes, tick factors,
plots with unusual ticks, and curves that lie on gridlines or cross.

Every plot is drawn here from known data (``_plot_pdf.py``).
"""
from __future__ import annotations

import itertools
import math
import shutil
from pathlib import Path

import pytest
from silkroute.parts.extraction import characteristic_curves as C
from silkroute.parts.extraction.curve_reader.reader import read_plots
from silkroute.parts.extraction.curve_reader.surroundings import conditions_of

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
BOX = (100.0, 500.0, 300.0, 640.0)
COLOURS = (RED, BLUE, GREEN)


def load() -> Axis:
    return Axis(0, 3, {v / 2: f"{v / 2:g}" for v in range(7)})


def known(f):
    return lambda i: f(max(i, .05))


def read(tmp_path: Path, sheet: Sheet):
    return read_plots(write(tmp_path / "plot.pdf", sheet), 1)


def only(tmp_path: Path, sheet: Sheet) -> C.Plot:
    got = read(tmp_path, sheet)
    assert (got.refused, len(got.plots)) == ([], 1)
    return got.plots[0]


def refusal(tmp_path: Path, sheet: Sheet) -> str:
    got = read(tmp_path, sheet)
    assert (got.plots, len(got.refused)) == ([], 1)
    return got.refused[0]["reason"]


def chart(x: Axis | None = None, y: Axis | None = None, box=BOX, **titles) -> tuple[Sheet, Chart]:
    sheet = Sheet()
    return sheet, Chart(sheet, box, x or load(), y or percent(), **titles)


def three_curves(c: Chart) -> None:
    for f, colour in zip((LOW, MID, HIGH), COLOURS, strict=True):
        c.curve(known(f), colour)


def legend_row(s: Sheet, x: float, y: float, texts, *, sample_after: bool = False,
               step: float = 60) -> None:
    """A legend in one line; its samples stand before their texts or after them."""
    for i, (t, colour) in enumerate(zip(texts, COLOURS, strict=False)):
        at = x + step * i
        start = at + 0.6 * 7 * len(t) + 3 if sample_after else at
        s.line([(start, y + 2.4), (start + 15, y + 2.4)], colour, 1.0)
        s.text(at if sample_after else at + 18, y, t)


def vin(plot: C.Plot) -> dict:
    """``{label: its input voltage}``; None where none is given."""
    assert len({s.label for s in plot.series}) == len(plot.series)
    return {s.label: s.measured_at.get("vin", {}).get("max") for s in plot.series}


# --- a voltage in a label or a caption ---------------------------------------

PAGE = "VIN = 12 V, VOUT = 5 V, TA = 25°C (unless otherwise noted)"
V = {"min": 5.0, "max": 5.0, "unit": "V"}


def conditions(label: str | None, caption: str = "", page: str = PAGE, differs=frozenset()) -> dict:
    return conditions_of(label, [caption] if caption else [], page, set(), differs).measured_at


def span(v: float, unit: str = "V") -> dict:
    return {"min": v, "max": v, "unit": unit}


@pytest.mark.parametrize("label", ["8 VIN", "8VIN", "8-V Input", "8-V input", "8V Input", "8 Vin"])
def test_a_label_that_names_its_voltage_after_the_number_is_read(label):
    got = conditions(label)
    assert got["vin"] == span(8.0)
    assert got["vout"] == span(5.0)             # the page's, which nothing contradicts


@pytest.mark.parametrize("caption", ["3.3-V Output Efficiency", "Efficiency, 3.3 VOUT",
                                     "Efficiency at 3.3 V output"])
def test_a_caption_that_names_the_output_before_the_word_is_read(caption):
    assert conditions(None, caption)["vout"] == span(3.3)


@pytest.mark.parametrize("words", [
    "24-V to 3.3-V Conversion Efficiency", "Efficiency, Output 3V3", "Efficiency, 5.0V",
    "6 V to 36 V Input", "5, 12 and 24 VIN", "\u20135-V Output",
    # the English word, in any case
    "Efficiency at 3.3 V in PFM Mode", "Efficiency for 1.8 V in Auto Mode", "3.3 V in PWM",
    "EFFICIENCY AT 3.3 V IN PFM MODE", "3.3-V In-Regulation Efficiency", "5 V out of Dropout"])
def test_a_voltage_that_is_not_understood_keeps_the_pages_voltages_out(words):
    """The page says 12 V in and 5 V out: neither may pass for this plot's."""
    got = conditions(None, words)
    assert "vin" not in got
    assert "vout" not in got


def test_in_and_out_apart_from_their_volts_are_read_where_nothing_goes_on_from_them():
    for words in ("5 V in, 3.3 V out", "5 V in to 3.3 V out", "Efficiency (5 V IN; 3.3 V OUT)"):
        got = conditions(None, words)
        assert (got["vin"], got["vout"]) == (span(5.0), span(3.3))
    # written together it is a name, whatever follows
    assert conditions(None, "Efficiency, 5Vin PFM Mode")["vin"] == span(5.0)
    # and a voltage already named has no second name
    got = conditions(None, "Efficiency at VOUT = 3.3 V in PFM Mode")
    assert "vin" not in got
    assert got.get("vout") in (None, span(3.3))


def test_a_range_of_input_voltages_is_not_one_of_them():
    assert "vin" not in conditions(None, "Efficiency, 8 VIN to 60 VIN")


def test_one_curve_with_a_bare_temperature_keeps_the_pages_out_of_all():
    """The page's 25 °C was given to the curves whose own label could not be matched."""
    from silkroute.parts.extraction.curve_reader.surroundings import told_apart_by
    differs = told_apart_by(["-40°C", "125°C"])
    assert "temperature" not in conditions(None, differs=differs)
    assert "temperature" not in conditions("125°C", differs=differs)
    assert conditions(None)["temperature"] == span(25.0, "degC")


# --- captions above their plots ------------------------------------------------

@needs_poppler
@pytest.mark.parametrize("gap", [4, 14, 20, 28])
def test_captions_above_a_column_of_plots_stay_with_their_plots(tmp_path, gap):
    """At more than 12 points the caption of the plot below was taken: every figure
    number and output voltage was one plot off."""
    s = Sheet()
    for figure, top, volts in ((4, 700.0, "1.8"), (5, 480.0, "3.3"), (6, 260.0, "5")):
        c = Chart(s, (100.0, top - 140, 300.0, top), load(), percent(), caption="")
        c.curve(known(MID), RED)
        s.text(200, top + gap, f"Figure {figure}. Efficiency vs load, VOUT = {volts} V", 8,
               centre=True)
    got = read(tmp_path, s)
    assert got.refused == []
    assert {(p.box[1], p.figure, p.series[0].measured_at["vout"]["max"]) for p in got.plots} == {
        (92.0, "Figure 4", 1.8), (312.0, "Figure 5", 3.3), (532.0, "Figure 6", 5.0)}


@needs_poppler
def test_captions_midway_between_plots_are_given_to_none(tmp_path):
    s = Sheet()
    for k, top in enumerate((700.0, 520.0, 340.0)):
        Chart(s, (100.0, top - 120, 300.0, top), load(), percent(), caption="",
              x_title="Load (A)").curve(known(MID), RED)
        s.text(200, top + 18, f"Figure {k + 4}. Efficiency vs load, VOUT = {k + 1} V", 8,
               centre=True)
    s.text(200, 178, "Figure 7. Efficiency vs load, VOUT = 4 V", 8, centre=True)
    got = read(tmp_path, s)
    assert [(p.figure, p.series[0].measured_at) for p in got.plots] == [(None, {})] * 3
    assert all("which belongs to which is not certain" in " ".join(p.warnings) for p in got.plots)


# --- whose a legend is -----------------------------------------------------------

@needs_poppler
def test_labels_at_the_curves_are_not_replaced_by_the_next_plots_legend(tmp_path):
    """The plot below has its legend on top. Its 5 V and 12 V were given to the curves
    above, whose own labels say 2.7 V and 4.2 V."""
    s, c = chart(caption="")
    c.curve(lambda i: 90 - i, RED)
    c.curve(lambda i: 60 - i, BLUE)
    for text, v in (("VIN = 2.7 V", 91), ("VIN = 4.2 V", 61)):
        s.text(*c.at(1, v), text)
    lower = Chart(s, (100.0, 320.0, 300.0, 460.0), load(), percent(), caption="")
    lower.curve(known(MID), RED)
    lower.curve(known(HIGH), BLUE)
    legend_row(s, 110, 466, ["VIN = 5 V", "VIN = 12 V"], step=70)
    got = {p.box[1]: p for p in read(tmp_path, s).plots}
    assert vin(got[152.0]) == {"VIN = 2.7 V": 2.7, "VIN = 4.2 V": 4.2}
    assert vin(got[332.0]) == {"VIN = 5 V": 5.0, "VIN = 12 V": 12.0}


@needs_poppler
@pytest.mark.parametrize("distance", [175.0, 185.0])
def test_a_legend_between_two_plots_never_labels_the_wrong_one(tmp_path, distance):
    """The upper plot has one curve and no label. It got "VIN = 5V" from the lower
    plot's legend, which has three entries."""
    s, c = chart(caption="")
    c.curve(lambda i: 90 - i, RED)
    lower = Chart(s, (100.0, 500 - distance, 300.0, 640 - distance), load(), percent(), caption="")
    three_curves(lower)
    legend_row(s, 110, 646 - distance, ["VIN = 5V", "VIN = 12V", "VIN = 24V"])
    got = {p.box[1]: p for p in read(tmp_path, s).plots}
    assert vin(got[152.0]) == {None: None}
    assert any("whose it is is not certain" in w for w in got[152.0].warnings)


@needs_poppler
@pytest.mark.parametrize("after", [False, True], ids=["samples before", "samples after"])
@pytest.mark.parametrize("step", [50, 55, 62])
def test_a_legend_in_one_line_is_matched_entry_by_entry(tmp_path, after, step):
    """With the samples right of their texts every curve got the next one's label."""
    texts = ["5VIN", "12VIN", "24VIN"]
    s, c = chart()
    three_curves(c)
    legend_row(s, 110, 520, texts, sample_after=after, step=step)
    plot = only(tmp_path, s)
    looks = {s.label: s.look for s in plot.series}
    whose = {t: f"#{''.join(f'{round(v * 255):02x}' for v in rgb)} solid"
             for t, rgb in zip(texts, COLOURS, strict=True)}
    assert looks == whose or set(looks) == {None}   # never one off; close ones may be left
    assert step == 50 or looks == whose
    if looks == whose:
        assert vin(plot) == {"5VIN": 5.0, "12VIN": 12.0, "24VIN": 24.0}


@needs_poppler
def test_a_sample_at_a_gridlines_height_is_still_a_legend_entry(tmp_path):
    """Black curve, black grid of the same width, and the black sample on a gridline:
    the entry was dropped and nothing said so."""
    s = Sheet()
    c = Chart(s, BOX, load(), percent())
    for v in range(0, 101, 20):
        s.line([c.at(0, v), c.at(3, v)], BLACK, 1.0)
    for v in range(7):
        s.line([c.at(v / 2, 0), c.at(v / 2, 100)], BLACK, 1.0)
    c.curve(known(LOW), BLACK)
    c.curve(known(HIGH), RED)
    c.legend([("VIN = 5 V", BLACK, ()), ("VIN = 12 V", RED, ())], y=28 - 2.4)
    plot = only(tmp_path, s)
    assert plot.legend == {"entries": 2, "curves": 2, "matched": 2, "missing": []}
    assert vin(plot) == {"VIN = 5 V": 5.0, "VIN = 12 V": 12.0}


# --- curves on gridlines, crossing curves -------------------------------------------

@needs_poppler
def test_a_coloured_level_curve_on_a_gridline_is_a_curve(tmp_path):
    s, c = chart(y=Axis(3.2, 3.4, {3.2: "3.20", 3.25: "3.25", 3.3: "3.30", 3.35: "3.35",
                                   3.4: "3.40"}), y_title="Output Voltage (V)")
    c.curve(lambda i: 3.3, RED)
    c.curve(lambda i: 3.31 - .01 * i, BLUE)
    plot = only(tmp_path, s)
    level = next(q for q in plot.series if q.look.startswith("#ff0000"))
    assert [C.value_at(plot, level, x, "A").value for x in (.2, 1.5, 2.8)] == \
        pytest.approx([3.3] * 3, abs=1e-4)


@needs_poppler
def test_a_black_line_on_a_gridline_is_mentioned(tmp_path):
    s, c = chart()
    c.curve(known(MID), RED)
    s.line([c.at(0, 80), c.at(3, 80)], BLACK, 1.0)
    plot = only(tmp_path, s)
    assert len(plot.series) == 1
    assert any("gridline" in w for w in plot.warnings)


def dash_by_dash(s: Sheet, c: Chart, f, phase: float) -> None:
    """A dashed curve whose every dash is a stroke of its own: 4 points on, 2 off."""
    pts = c.points(f, 1500)
    run = [0.0, *itertools.accumulate(math.dist(a, b) for a, b in itertools.pairwise(pts))]
    at = -phase
    while at < run[-1]:
        dash = [p for p, r in zip(pts, run, strict=True) if at <= r <= at + 4]
        if len(dash) >= 2:
            s.line([dash[0], dash[-1]], BLACK, 1.0)
        at += 6


@needs_poppler
@pytest.mark.parametrize("phase", [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
@pytest.mark.parametrize("slope", [3.0, 4.0, 8.0])
def test_dashed_curves_that_cross_are_never_swapped(tmp_path, phase, slope):
    """Drawn dash by dash, one curve went on along the other after the crossing: 7 points
    of efficiency under the wrong label. A gap is right, a swap is not."""
    s, c = chart()
    lines = [lambda x: 70 + slope * (x - 1.5), lambda x: 70 - .75 * slope * (x - 1.5)]
    for i, f in enumerate(lines):
        dash_by_dash(s, c, f, phase * (1 + 1.7 * i) % 6)
    plot = read(tmp_path, s).plots[0]
    for q in plot.series:
        xs = [q.points[0][0] + (q.points[-1][0] - q.points[0][0]) * i / 80 for i in range(81)]
        got = [(x, v) for x in xs if (v := C.value_at(plot, q, x, "A").value) is not None
               and abs(x - 1.5) > .3]
        assert any(all(abs(v - f(x)) < 0.5 for x, v in got) for f in lines)


# --- a second axis, a factor, unusual ticks -------------------------------------------

def loss_beside(ticks: list[str], dx: float = 5, title: str = "Power Loss (W)") -> Sheet:
    s, c = chart(caption="Figure 1. Efficiency, VIN = 12 V, VOUT = 5 V")
    c.curve(known(MID), RED)
    c.curve(lambda i: 5 + 20 * i, BLUE)
    for v, t in enumerate(ticks):
        s.text(300 + dx, c.at(0, 20 * v)[1] - 2.3, t)
    if title:
        s.text(345, 570, title, up=True, centre=True)
    return s


@needs_poppler
@pytest.mark.parametrize("how", [
    {"ticks": [f"{v * .5:.1f} W" for v in range(6)]},
    {"ticks": [f"{v * 200}mW" for v in range(6)], "title": ""},
    {"ticks": [f"{v * .5:.1f}" for v in range(6)], "dx": 18},
    {"ticks": [str(20 * v) for v in range(6)], "title": "Power Loss (mW)"},
], ids=["ticks with a unit", "with a unit and no title", "far from the frame", "same numbers"])
def test_a_second_y_axis_is_seen_however_it_is_drawn(tmp_path, how):
    """A power-loss curve in such a plot was read as an efficiency."""
    assert "second y axis" in refusal(tmp_path, loss_beside(**how))


@needs_poppler
def test_the_same_numbers_repeated_on_the_right_are_no_second_axis(tmp_path):
    s, c = chart()
    c.curve(known(MID), RED)
    for v in range(0, 101, 20):
        s.text(305, c.at(0, v)[1] - 2.3, str(v))
    assert len(only(tmp_path, s).series) == 1


@needs_poppler
def test_efficiency_and_loss_in_one_plot_without_a_second_axis_are_refused(tmp_path):
    s, c = chart()
    c.curve(known(MID), RED)
    c.curve(lambda i: 5 + 20 * i, BLUE)
    c.legend([("Efficiency", RED, ()), ("Power Loss", BLUE, ())])
    assert "an efficiency and a loss" in refusal(tmp_path, s)


@needs_poppler
def test_a_second_x_axis_is_refused(tmp_path):
    s, c = chart()
    c.curve(known(MID), RED)
    for i in range(7):
        s.text(c.at(i / 2, 0)[0], 645, str(100 * i), centre=True)
    assert "second x axis" in refusal(tmp_path, s)


@needs_poppler
@pytest.mark.parametrize("factor", ["x10-3", "1e-3", "x10^-3"])
def test_a_factor_at_an_axis_is_refused(tmp_path, factor):
    """``x10-3`` at the end of the current axis: 0.5 was read as 0.5 A and is 0.5 mA."""
    s, c = chart()
    c.curve(known(MID), RED)
    base, _, power = factor.partition("^")
    s.text(303, 490, base, 6)
    if power:
        s.text(303 + 11.2, 493, power, 4.5)
    assert "factor" in refusal(tmp_path, s)


@needs_poppler
@pytest.mark.parametrize(("axis", "ends"), [
    (Axis(0, .5, {v / 10: f"0,{v}00" for v in range(6)}), (0, .5)),
    (Axis(0, .5, {v / 10: f"0,{v}" for v in range(6)}), (0, .5)),
    (decades(-3, 0, ["0,001", "0,010", "0,100", "1,000"]), (1e-3, 1)),
    (Axis(0, 5000, {v * 1000: f"{v},000" if v else "0" for v in range(6)}), (0, 5000)),
    (Axis(0, .5, {v / 10: f"{100 * v} m" if v else "0" for v in range(6)}), (0, .5)),
    (decades(-3, 0, ["1 m", "10 m", "100 m", "1"]), (1e-3, 1)),
], ids=["0,100", "0,1", "log 0,010", "1,000 is a thousand", "100 m", "log 100 m"])
def test_ticks_with_a_comma_or_a_spaced_prefix_keep_their_scale(tmp_path, axis, ends):
    """``0,100`` was read as 100 A and ``100 m`` as 100 A."""
    s, c = chart(x=axis)
    c.curve(known(MID) if ends[1] <= 1 else lambda i: 90 - i / 100, RED)
    plot = only(tmp_path, s)
    assert (plot.x.min, plot.x.max) == pytest.approx(ends, rel=2e-3, abs=2e-3)


@needs_poppler
def test_commas_that_could_be_either_are_not_guessed(tmp_path):
    """1,000 to 5,000 may be one to five or thousands."""
    s, c = chart(x=Axis(1, 5, {v: f"{v},000" for v in range(1, 6)}))
    c.curve(known(MID), RED)
    got = read(tmp_path, s)
    assert got.plots == [] or (got.plots[0].x.min, got.plots[0].x.max) == \
        pytest.approx((1000, 5000), rel=1e-3)


@needs_poppler
def test_percent_signs_on_the_ticks_give_the_axis_its_unit(tmp_path):
    """TPS563201 prints 10% to 100%: ten plots of its were dropped without a word."""
    s, c = chart(y=Axis(0, 100, {v: f"{v}%" for v in range(0, 101, 20)}), y_title="Efficiency")
    c.curve(known(MID), RED)
    plot = only(tmp_path, s)
    assert (plot.y.unit, plot.y.quantity) == ("%", "efficiency_pct")
    assert C.value_at(plot, plot.series[0], 1.0, "A").value == pytest.approx(MID(1.0), abs=.5)


@needs_poppler
def test_the_lowest_y_number_below_the_frame_is_not_the_x_axis(tmp_path):
    """TPS7A02: "84" stands lower than the x axis's numbers do. It alone was taken for
    their row, and the plot was gone, also from the list of what was not read."""
    s = Sheet()
    y = Axis(84, 100, {v: str(v) for v in range(86, 101, 2)})
    c = Chart(s, BOX, load(), y)
    s.text(99.5, 493.0, "84", right=True)
    c.curve(lambda i: 90 + i, RED)
    plot = only(tmp_path, s)
    assert (plot.y.min, plot.y.max) == pytest.approx((84, 100), rel=1e-3)
    assert (plot.x.min, plot.x.max) == pytest.approx((0, 3), abs=1e-2)


@needs_poppler
def test_a_plot_that_is_not_found_is_named(tmp_path):
    """A figure whose caption promises curves is read or said not to be."""
    s, c = chart()
    c.curve(known(MID), RED)
    s.text(200, 250, "Figure 2. Efficiency vs Input Voltage", 8, centre=True)
    got = read(tmp_path, s)
    assert [p.figure for p in got.plots] == ["Figure 1"]
    assert [r["figure"] for r in got.refused] == ["Figure 2"]
    assert "no plot with numbers along two axes" in got.refused[0]["reason"]


# --- axes that are not read ---------------------------------------------------------

@needs_poppler
def test_gridlines_at_no_round_value_refuse_the_axis(tmp_path):
    """A log axis whose labels say a tenth of a decade less than its gridlines show."""
    s, c = chart(x=Axis(1e-3, 1, {1e-3: "0.001", 1e-1: "0.01", 1: "0.1"}, log=True))
    c.curve(known(LOW), RED)
    assert "x axis" in refusal(tmp_path, s)


@needs_poppler
def test_stray_gridlines_refuse_a_log_axis(tmp_path):
    s, c = chart(x=decades(-3, 0, ["1m", "10m", "100m", "1"]))
    for i in range(1, 25):
        x = 100 + 200 * (i + .37) / 26
        s.line([(x, 500), (x, 640)], GREY, 0.3)
    c.curve(known(LOW), RED)
    assert "no round value of a log axis" in refusal(tmp_path, s)


@needs_poppler
def test_powers_glued_together_are_refused(tmp_path):
    """``10-3`` in one size is 10 to 3 or a power; it is not taken for either."""
    s, c = chart(x=decades(-3, 0, ["10-3", "10-2", "10-1", "1"]))
    c.curve(known(LOW), RED)
    assert "x axis" in refusal(tmp_path, s)


@needs_poppler
def test_whole_numbers_beside_a_glued_power_are_powers_too(tmp_path):
    """``10-1 100 101 102``: the last three stand evenly spaced, as 100 to 102 A would."""
    x = decades(-1, 2, ["10-1", "100", "101", "102"])
    x.minor = list
    s, c = chart(x=x)
    c.curve(lambda i: 80 + 5 * math.log10(i), RED)
    assert "may be powers of ten" in refusal(tmp_path, s)


@needs_poppler
def test_two_ticks_with_one_value_refuse_the_axis(tmp_path):
    s, c = chart(x=Axis(0, 3, {0: "0", 1: "1", 2: "1", 3: "3"}))
    c.curve(known(LOW), RED)
    assert "two tick labels give the same value" in refusal(tmp_path, s)


@needs_poppler
def test_ticks_with_p_alone_are_not_taken_for_micro(tmp_path):
    """Nothing but ``P`` prefixes: no other tick says which power of ten it stands for."""
    s, c = chart(x=decades(-6, -4, ["1P", "10P", "100P"]))
    c.curve(lambda i: 50.0 + 1e5 * i, RED)
    assert "x axis" in refusal(tmp_path, s)


@needs_poppler
@pytest.mark.parametrize("name", ["x", "y"])
def test_an_axis_that_runs_backwards_is_refused(tmp_path, name):
    turned = Axis(0, 100, {v: str(100 - v) for v in range(0, 101, 20)})
    s, c = chart(**{name: turned})
    c.curve(lambda i: 50 + .1 * i, RED)
    assert f"{name} axis: it runs backwards" in refusal(tmp_path, s)


# --- what the tracer says of itself ----------------------------------------------------

@needs_poppler
def test_strokes_that_part_are_left_open_and_that_is_said(tmp_path):
    """Three strokes of one style from one point: which goes on from which is not known."""
    s, c = chart()
    middle = c.at(1.5, 60)
    s.line([c.at(0, 60.4), middle], RED, 1.0)
    s.line([middle, c.at(3, 75)], RED, 1.0)
    s.line([middle, c.at(3, 45)], RED, 1.0)
    plot = only(tmp_path, s)
    assert any("were left open" in w for w in plot.warnings)
    for q in plot.series:
        ends = q.points[0], q.points[-1]
        assert not (ends[0][0] < .1 and ends[1][0] > 2.9)


@needs_poppler
@pytest.mark.parametrize(("first", "second"), [
    (((0, 80), (1, 75)), ((2, 70), (3, 65))),
    (((0, 90), (1.4, 40)), ((1.6, 40), (3, 90))),
], ids=["a third of the frame apart", "a sharp turn"])
def test_two_pieces_that_need_not_be_one_curve_stay_two(tmp_path, first, second):
    s, c = chart()
    for a, b in (first, second):
        s.line([c.at(*a), c.at(*b)], RED, 1.0)
    plot = only(tmp_path, s)
    assert len(plot.series) == 2
    assert all(C.value_at(plot, q, 1.5, "A").value is None for q in plot.series)


@needs_poppler
def test_a_pen_that_goes_back_over_its_line_draws_one_curve(tmp_path):
    s, c = chart()
    f = known(MID)
    pts = c.points(f)
    s.line([*pts[:150], *reversed(pts[120:149]), *pts[121:]], RED, 1.0)
    plot = only(tmp_path, s)
    (curve,) = plot.series
    assert not any("runs back" in w for w in plot.warnings)
    assert C.value_at(plot, curve, 1.4, "A").value == pytest.approx(f(1.4), abs=.5)
