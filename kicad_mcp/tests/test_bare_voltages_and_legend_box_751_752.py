"""#751 — curves labelled only "5V", "12V" and "24V" get the voltage that their plot does not
give. #752 — the side of a legend's box is no gridline, and captions side by side are two."""
from __future__ import annotations

import shutil

import pytest
from silkrein.parts.extraction.curve_reader.reader import read_plots
from silkrein.parts.extraction.curve_reader.surroundings import bare_voltages, conditions_of

from tests._plot_pdf import BLUE, RED, Axis, Chart, Sheet, efficiency, percent, write

needs_poppler = pytest.mark.skipif(
    not all(map(shutil.which, ("pdftocairo", "pdftotext", "pdftoppm"))),
    reason="poppler-utils not on PATH")
CONVERTER = {"efficiency_pct", "iout"}
#: The LMR33630's Figure 9-8, page 27.
LABELS = ["5V", "12V", "24V", "36V"]
TEXTS = ["400 kHz", "DDA Package", "VOUT = 3.3 V", "Figure 9-8. Efficiency"]
HEADER = "Unless otherwise specified the following conditions apply: VIN = 12 V, TA = 25°C."
WORST, BEST = efficiency(8e-6, .5, .4), efficiency(2e-6, .25, .15)


# --- #751 -------------------------------------------------------------------------------

def test_bare_voltages_are_the_input_where_the_plot_gives_the_output():
    volts = bare_voltages(LABELS, TEXTS, CONVERTER)
    assert volts == "vin"
    got = conditions_of("24V", TEXTS, HEADER, CONVERTER, {"V", "vin"}, volts)
    at = {k: v["min"] for k, v in got.measured_at.items()}
    assert at == {"freq": 400e3, "temperature": 25, "vin": 24, "vout": 3.3}
    assert got.text.startswith("24V; 400 kHz")          # the words stay as they are printed


def test_and_the_output_where_it_gives_the_input():
    assert bare_voltages(["1.8 V", "3.3 V", "5 V"], ["VIN = 12 V"], CONVERTER) == "vout"


@pytest.mark.parametrize(("labels", "texts", "shown"), [
    (LABELS, ["Figure 9-8. Efficiency"], CONVERTER),                    # neither
    (LABELS, ["VIN = 12 V, VOUT = 3.3 V"], CONVERTER),                  # both
    (LABELS, ["VOUT = 1.8 V to 5 V"], CONVERTER),                       # a range
    (LABELS, ["VOUT = 3.3 V", "12 V rail"], CONVERTER),                 # one not understood
    ([*LABELS, "PFM"], ["VOUT = 3.3 V"], CONVERTER),
    (["5V", "125°C"], ["VOUT = 3.3 V"], CONVERTER),
    ([], ["VOUT = 3.3 V"], CONVERTER),
    (LABELS, ["VOUT = 3.3 V"], {"efficiency_pct", "vin"}),
    (LABELS, ["VOUT = 3.3 V"], {"iout"})])
def test_else_they_stay_unread(labels, texts, shown):
    assert bare_voltages(labels, texts, shown) is None


# --- drawn ------------------------------------------------------------------------------

def coarse() -> Axis:
    """0.001 A to 1 A with a gridline at each decade only, two of them inside."""
    axis = Axis(1e-3, 1, {1e-3: "0.001", 1e-2: "0.010", 1e-1: "0.100", 1: "1.000"}, log=True)
    axis.minor = list
    return axis


def boxed(sheet: Sheet, box, caption: str, labels=("Vin = 12 V", "Vin = 5 V"), *,
          strokes: bool = False, **kw) -> Chart:
    """A chart with its legend in a box in the lower right corner, as TI draws them."""
    c = Chart(sheet, box, coarse(), percent(), caption=caption, **kw)
    # the frame alone stands at the two ends: with a gridline there too, four lines of one
    # style make the grid, and the box, which has another, was never looked at
    ends = [f"{x:.4f} {box[1]:.4f} m {x:.4f} {box[3]:.4f} l" for x in (box[0], box[2])]
    sheet.ops = [op for op in sheet.ops if not any(end in op for end in ends)]
    c.curve(WORST, RED)
    c.curve(BEST, BLUE)
    x0, y0, x1, _ = box
    left, top = x1 - 73, y0 + 26    # at 0.0753 A, which is no round value
    if strokes:
        for way in ([(left, y0), (left, top)], [(left, top), (x1, top)]):
            sheet.line(way, width=1.0)
    else:
        sheet.ops.append(f"q 0 0 0 RG 1 w {left} {y0} {x1 - left} {top - y0} re S Q")
    c.legend([(labels[0], RED, ()), (labels[1], BLUE, ())], left - x0 + 3, 14)
    return c


@needs_poppler
@pytest.mark.parametrize("strokes", [False, True])
def test_the_side_of_a_legend_box_is_no_gridline(tmp_path, strokes):
    sheet = Sheet()
    boxed(sheet, (90, 500, 285, 633), "Figure 5-17. VOUT = 3.3 V Efficiency", strokes=strokes)
    got = read_plots(write(tmp_path / "a.pdf", sheet), 1)
    assert got.refused == []
    [plot] = got.plots
    assert (plot.x.scale, plot.x.min, plot.x.max) == ("log", 0.001, 1)
    assert {s.label: s.measured_at["vin"]["min"] for s in plot.series if s.label} == {
        "Vin = 12 V": 12, "Vin = 5 V": 5}


@needs_poppler
def test_a_line_at_no_round_value_still_refuses_the_axis(tmp_path):
    sheet = Sheet()
    c = Chart(sheet, (90, 500, 285, 633), coarse(), percent())
    c.curve(WORST, RED)
    sheet.line([(224, 500), (224, 633)], (0.6, 0.6, 0.6), 0.3)
    got = read_plots(write(tmp_path / "a.pdf", sheet), 1)
    assert got.plots == [] and "at no round value" in got.refused[0]["reason"]


@needs_poppler
def test_bare_labels_are_read_from_a_drawn_plot_and_a_warning_says_so(tmp_path):
    sheet = Sheet()
    boxed(sheet, (90, 500, 285, 633), "Figure 9-8. Efficiency, VOUT = 3.3 V", ("12V", "5V"))
    [plot] = read_plots(write(tmp_path / "a.pdf", sheet), 1).plots
    assert {s.label: (s.measured_at["vin"]["min"], s.measured_at["vout"]["min"])
            for s in plot.series} == {"12V": (12, 3.3), "5V": (5, 3.3)}
    assert any("read as VIN" in w for w in plot.warnings)


@needs_poppler
def test_a_caption_that_begins_close_to_the_end_of_another_is_its_own(tmp_path):
    """The TPS562208's Figures 5-15 and 5-16: both captions made one line of text."""
    sheet = Sheet()
    for x, name, volts in ((90, "5-15", "1.5"), (339, "5-16", "1.8")):
        boxed(sheet, (x, 500, x + 195, 633), "")
        sheet.text(x - 32, 462, f"Figure {name}. TPS562208 VOUT = {volts} V Efficiency, L =", 8)
        sheet.text(x + 97, 452, "2.2 uH", 8, centre=True)
    got = {p.figure: p for p in read_plots(write(tmp_path / "a.pdf", sheet), 1).plots}
    assert {k: (p.title, p.series[0].measured_at["vout"]["min"]) for k, p in got.items()} == {
        f"Figure {n}": (f"Figure {n}. TPS562208 VOUT = {v} V Efficiency, L = 2.2 uH", float(v))
        for n, v in (("5-15", "1.5"), ("5-16", "1.8"))}
