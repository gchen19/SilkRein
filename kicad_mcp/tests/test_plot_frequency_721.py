"""#721 — a switching frequency that stands alone in an efficiency plot ("400 kHz") is read,
and a curve at another one than the project's or the part's own is not taken for the part's.

The two captions are those of the LMR33630's Figures 9-8 and 9-12."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.parts.extraction.curve_reader.reader import read_plots
from silkrein.parts.extraction.curve_reader.surroundings import conditions_of, told_apart_by

from tests._plot_pdf import BLUE, RED, Chart, Sheet, decades, efficiency, percent, write
from tests.test_curves_to_loss_594 import held
from tests.test_junction_temperature_594 import (
    MARGIN,
    check,
    entry,
    pad,
    part,
    q,
    row,
    run,
    spec,
    table,
)

SLOW = ["400 kHz", "DDA Package", "VOUT = 3.3 V", "Figure 9-8. Efficiency"]
FAST = ["2.1 MHz", "DDA Package", "VOUT = 3.3 V", "Figure 9-12. Efficiency"]
CONVERTER = {"efficiency_pct", "iout"}
POINT = {"input_voltage": q(12, "V"), "output_voltage": q(3.3, "V"), "load_current": q(2, "A"),
         "ambient": q(50, "C")}


def freq(texts: list[str], labels=("12V",), shown=CONVERTER, page: str | None = None):
    """The frequency read for the first of ``labels``."""
    got = conditions_of(labels[0], texts, page, set(shown), told_apart_by(
        [t for t in labels if t])).measured_at.get("freq")
    assert got is None or (got["min"] == got["max"] and got["unit"] == "Hz")
    return got and got["min"]


# --- reading it -------------------------------------------------------------------

@pytest.mark.parametrize(("texts", "hertz"), [
    (SLOW, 400e3), (FAST, 2.1e6),
    (["Efficiency vs Output Current VOUT = 5 V, 1100 kHz, PFM"], 1.1e6),
    (["VOUT = 5 V", "Figure 9-6. Efficiency with 2.5 MHz"], 2.5e6),
    (["Figure 7. Efficiency vs Output Current, VIN = 5 V, fS = 600 kHz"], 600e3),
    (["VOUT = 5 V", "400 kHz", "Figure 3. Efficiency, 400 kHz"], 400e3)])
def test_a_frequency_alone_in_an_efficiency_plot_is_the_switching_frequency(texts, hertz):
    assert freq(texts) == pytest.approx(hertz)


def test_it_goes_before_the_pages_own():
    assert freq(SLOW, page="fSW = 2.1 MHz, TA = 25°C, unless otherwise noted") == 400e3


@pytest.mark.parametrize("texts", [
    ["400 kHz, 2.1 MHz"], ["400 kHz", "Efficiency at 2.1 MHz"], ["400, 700 kHz"],
    ["400 kHz to 2.1 MHz"], ["400 kHz or 2.1 MHz"], ["400 kHz / 2.1 MHz"], ["1,100 kHz"],
    ["400 kHz", "adjustable from 200 kHz"], ["400 kHz", "20 MHz bandwidth limit"],
    ["up to 2.1 MHz"], ["PWM dimming 20 kHz"], ["120 Hz"]])
def test_one_of_several_or_with_other_words_stays_unread(texts):
    assert freq(["400 kHz"]) == 400e3
    assert freq(texts) is None


@pytest.mark.parametrize("shown", [
    {"freq"}, {"temperature"}, {"iout"}, {"efficiency_pct"}, set()],
    ids=["Bode or noise", "over temperature", "no efficiency", "unknown x axis", "neither known"])
def test_in_any_other_plot_it_is_not_the_switching_frequency(shown):
    assert freq(SLOW) == 400e3
    assert freq(SLOW, shown=shown) is None


def test_what_differs_from_curve_to_curve_is_only_the_labels_to_say():
    assert freq(["VOUT = 3.3 V"], ["2.1 MHz", "400 kHz"]) == 2.1e6
    # the plot's own is for none of them, nor for the curve whose label is not known
    assert freq(["1.4 MHz"], ["2.1 MHz", "400 kHz"]) == 2.1e6
    assert freq(["1.4 MHz"], [None, "400 kHz"]) is None
    assert freq(["1.4 MHz"], ["FPWM", "FPWM, 400 kHz sync"]) is None


@pytest.mark.skipif(not all(map(shutil.which, ("pdftocairo", "pdftotext", "pdftoppm"))),
                    reason="poppler-utils not on PATH")
@pytest.mark.parametrize(("said", "hertz"), [("400 kHz", 400e3), ("2.1 MHz", 2.1e6)])
def test_from_the_drawn_plot(tmp_path: Path, said, hertz):
    sheet = Sheet()
    chart = Chart(sheet, (100., 500., 300., 640.), decades(-3, 0, ["1m", "10m", "100m", "1"]),
                  percent(), caption="")
    for f, colour in ((efficiency(8e-6, .5, .4), RED), (efficiency(2e-6, .25, .15), BLUE)):
        chart.curve(f, colour)
    chart.legend([("VIN = 12 V", RED, ()), ("VIN = 24 V", BLUE, ())])
    for i, text in enumerate((said, "DDA Package", "VOUT = 3.3 V")):
        sheet.text(130 + 60 * i, 468, text)
    sheet.text(200, 450, "Figure 9-8. Efficiency", 8, centre=True)
    [plot] = read_plots(write(tmp_path / "plot.pdf", sheet), 1).plots
    assert [s.measured_at["freq"]["max"] for s in plot.series] == [hertz] * 2
    assert plot.series[0].measured_at["vout"]["max"] == 3.3


# --- what becomes of it -------------------------------------------------------------

def curves(*said: tuple[str, float]) -> list[dict]:
    """One file per plot, each with the conditions its texts give and one level curve."""
    out = []
    for i, (texts, eta) in enumerate(said):
        at = conditions_of("VIN = 12 V", texts, "TA = 50°C, unless otherwise noted",
                           set(CONVERTER), {"vin"}).measured_at
        file = held(eta, measured_at=at)
        plot = file["plots"][0]
        plot |= {"id": f"p{i}", "figure": texts[-1].split(". ")[0]}
        plot["x"] |= {"min": 10, "max": 3000}
        plot["series"][0]["points"] = [[10, eta], [3000, eta]]
        out.append(file)
    return out


def buck(files, point=None, listed=None, rows=()) -> dict:
    more = {"electrical_characteristics": [table("A", *rows)]} if rows else {}
    return run({**spec("buck", MARGIN), "operating_point": {**POINT, **(point or {})}},
               [part("A", **({"Frequency - Switching": listed} if listed else {}))],
               {"A": pad()}, curves=files, **more)


def loss(res: dict) -> dict:
    return entry(res, "A")["thermal"]["loss"]


BOTH = ((SLOW, 91.5), (FAST, 86.0))


@pytest.mark.parametrize(("said", "figure"), [(q(400, "kHz"), "9-8"), (q(2.1, "MHz"), "9-12")])
def test_the_plot_of_the_projects_frequency_is_used(said, figure):
    """At 400 kHz the plot of 2.1 MHz was taken, as the worse of two that say nothing."""
    res = buck(curves(*BOTH), {"frequency": said})
    assert f"Figure {figure} " in loss(res)["notes"][0]
    assert loss(res)["lacks"] == [] and check(res, "A")["status"] == "meets"


def test_the_plot_of_another_frequency_is_not_used():
    got = loss(buck(curves(BOTH[1]), {"frequency": q(400, "kHz")}))
    assert got["method"] == "estimate"
    assert any("Figure 9-12" in x and "frequency: given at" in x for x in got["lacks"])


def test_without_a_projects_frequency_the_parts_own_decides():
    res = buck(curves(*BOTH), listed="400kHz")
    assert "Figure 9-8 " in loss(res)["notes"][0] and loss(res)["lacks"] == []
    # with only the plot of another one the result names the conflict, and passes nothing
    res = buck(curves(BOTH[1]), listed="400kHz")
    assert "Figure 9-12 " in loss(res)["notes"][0]
    assert check(res, "A")["status"] == "marginal"
    assert "the part is listed with 400000 Hz" in check(res, "A")["note"]


def test_a_part_listed_at_another_frequency_than_the_project_and_its_curve_is_named():
    res = buck(curves(*BOTH), {"frequency": q(2.1, "MHz")}, listed="400kHz")
    assert check(res, "A")["status"] == "meets"
    assert any("the part is listed with 400000 Hz" in n for n in loss(res)["notes"])


def test_a_tables_typical_is_the_parts_own_and_one_end_of_a_range_is_not():
    got = [check(buck(curves(BOTH[1]), rows=[row("switching_frequency", "kHz", "", **khz)]),
                 "A")["status"]
           for khz in ({"typ": 400}, {"min": 340, "typ": 400, "max": 460}, {"typ": 2000},
                       {"min": 200, "max": 2200})]
    assert got == ["marginal", "marginal", "meets", "meets"]
