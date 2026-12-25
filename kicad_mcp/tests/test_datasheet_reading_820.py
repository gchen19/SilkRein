"""#820 to #824 — what two agents were wrongly told of datasheet pages, plots and a search.

Offline; the pages are written here in the layout that misled the tools."""
from __future__ import annotations

import shutil

import pytest
from silkrein.parts.extraction import ec_table_tool as T
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.extraction.characteristic_curves import Series
from silkrein.parts.extraction.curve_reader.reader import read_plots
from silkrein.parts.extraction.curve_reader.surroundings import conditions_of
from silkrein.parts.extraction.curve_reader.text import axis_quantity
from silkrein.parts.extraction.pdf_text import PdfText
from silkrein.parts.extraction.pin_limit_extractor import _is_limits_page
from silkrein.parts.footprints.compare.surface import compare_parts
from silkrein.parts.footprints.supply import _candidate_from_lcsc

from kicad_mcp.footprints.triage import triage_parts
from tests._compare_parts import listing
from tests._plot_pdf import BLUE, RED, Axis, Chart, Sheet, percent, write
from tests._text_pdf import write_text_pdf

needs_poppler = pytest.mark.skipif(
    not all(map(shutil.which, ("pdftocairo", "pdftotext", "pdftoppm"))),
    reason="poppler-utils not on PATH")
DOTS = "." * 30
RATINGS = "\n".join([
    f"VDD{DOTS}+6.5V", f"Peak Output Current {DOTS} Internally Limited",
    f"All inputs {DOTS} (VSS - 0.3V) to (VIN+0.3V)", f"Storage Temperature {DOTS}-65°C to +150°C",
    f"Maximum Junction Temperature {DOTS} 150°C", f"Output Current {DOTS} 250 mA"])
TABLE = "ELECTRICAL CHARACTERISTICS\nParameters  Sym  Min  Typ  Max  Units  Conditions\n"
CONTENTS = "\n".join([f"{i} Electrical Characteristics {DOTS} {i + 3}" for i in range(1, 8)])


# --- #820 -------------------------------------------------------------------------------

def test_dotted_ratings_do_not_make_a_contents_page():
    assert X.pick_ec_pages(["front", f"{RATINGS}\n{TABLE}", "more"]) == [1]


@pytest.mark.parametrize("page", [
    CONTENTS, CONTENTS.replace(DOTS + " ", DOTS + "\n"), CONTENTS.replace("\n", " "),
    CONTENTS.replace(DOTS, ". " * 12)])
def test_a_contents_page_is_still_none(page):
    assert X.pick_ec_pages([f"{page}\nMin Typ Max", TABLE]) == [1]


def test_dotted_ratings_are_found_for_the_pin_limits_too():
    page = f"1.1 Absolute Maximum Ratings\n{RATINGS}"
    assert _is_limits_page(page)
    assert not _is_limits_page(f"{page}\n{CONTENTS}")


# --- #821 -------------------------------------------------------------------------------

@pytest.fixture
def joined(tmp_path, monkeypatch):
    """A page whose cells pypdf runs together, on a machine without poppler."""
    pdf = write_text_pdf(tmp_path / "x.pdf", ["Iq  -1.64 uA  IL = 0 mA\nVIN-VOUT -178350 mV"])
    monkeypatch.setattr(PdfText, "_pdftotext", lambda self, index: "")
    return pdf


def _row(parameter: str, typ: float, high: float, unit: str) -> dict:
    return {"quantity": None, "parameter": parameter, "symbol": None, "min": None, "typ": typ,
            "max": high, "unit": unit, "conditions": None, "page": 1}


def test_cells_that_ran_together_are_found(joined):
    good = [_row("Iq", 1.6, 4, "uA"), {**_row("dropout", 178, 350, "mV"), "symbol": "VIN - VOUT"}]
    assert T.check_numbers(good, joined)["not_on_page"] == []


def test_a_wrong_number_is_still_not_on_the_page(joined):
    found = T.check_numbers([_row("Iq", 1.7, 4, "uA"), _row("dropout", 178, 360, "mV")], joined)
    assert {(m["row"], m["value"]) for m in found["not_on_page"]} == {
        (0, 1.7), (0, 4), (1, 178), (1, 360)}


INVENTED = "Supply current     3   uA   TA = 25 C, VIN = 1.25 V\nNoise             25   uV\n"


@pytest.mark.parametrize("poppler", ["", INVENTED])
@pytest.mark.parametrize(("typ", "high", "conditions"), [
    (2, 5, "TA = 25 C"), (1.2, 5, "VIN = 1.25 V, TA = 25 C"), (2, 5, None), (1.2, 5, None)])
def test_an_invented_number_is_not_found_in_another(tmp_path, monkeypatch, poppler, typ, high,
                                                    conditions):
    pdf = write_text_pdf(tmp_path / "x.pdf", [INVENTED])
    monkeypatch.setattr(PdfText, "_pdftotext", lambda self, index: poppler)
    row = {**_row("Supply current", typ, high, "uA"), "conditions": conditions}
    assert [m["value"] for m in T.check_numbers([row], pdf)["not_on_page"]] == [typ, high]


def test_a_short_symbol_is_a_word_of_its_own(tmp_path, monkeypatch):
    """``VO`` stands in every line with a voltage."""
    pdf = write_text_pdf(tmp_path / "x.pdf", ["Input voltage   25  V\nOutput  VO   1.64 V"])
    monkeypatch.setattr(PdfText, "_pdftotext", lambda self, index: "")
    rows = [{**_row("Out", typ, high, "V"), "symbol": "VO"} for typ, high in ((2, 5), (1.6, 4))]
    found = T.check_numbers(rows, pdf)["not_on_page"]
    assert [(m["row"], m["value"]) for m in found] == [(0, 2), (0, 5)]


def test_where_poppler_keeps_cells_apart_none_are_taken_as_joined(tmp_path, monkeypatch):
    pdf = write_text_pdf(tmp_path / "x.pdf", ["Iq  1.64 uA"])
    monkeypatch.setattr(PdfText, "_pdftotext", lambda self, index: "Iq  1.64 uA\n")
    found = T.check_numbers([_row("Iq", 1.6, 4, "uA")], pdf)["not_on_page"]
    assert [m["value"] for m in found] == [1.6, 4]


def test_the_page_text_is_popplers_where_it_is_there(tmp_path, monkeypatch):
    pdf = write_text_pdf(tmp_path / "x.pdf", ["Iq  -1.64 uA"])
    monkeypatch.setattr(PdfText, "_pdftotext", lambda self, index: "Iq   -   1.6    4    uA\n")
    assert T._read_pages(pdf, [1])[1][0] == "Iq   -   1.6    4    uA"
    # one that found no numbers, as in a font without a character map, is not taken
    monkeypatch.setattr(PdfText, "_pdftotext", lambda self, index: "Iq  - ?.? ? uA\n")
    assert "1.64" in T._read_pages(pdf, [1])[1][0]


@needs_poppler
def test_popplers_layout_is_read(tmp_path):
    pdf = write_text_pdf(tmp_path / "x.pdf", ["front", "Iq        1.6       4     uA"])
    assert T._read_pages(pdf, [2])[2][0].split() == ["Iq", "1.6", "4", "uA"]


# --- #822 -------------------------------------------------------------------------------

HEADER = "TA = 25°C unless otherwise stated"


def test_curves_that_nothing_tells_apart_do_not_take_the_headers_temperature():
    got = conditions_of(None, ["ID = 10 A"], HEADER, {"rds_on", "vgs"}, set(), named=False)
    assert set(got.measured_at) == {"iout"}
    given = Series(None, [], got.text, got.measured_at).given()
    assert "temperature" in given.unsure            # and it is said that this is not known
    one = conditions_of(None, ["ID = 10 A"], HEADER, {"rds_on", "vgs"}, set())
    assert one.measured_at["temperature"]["min"] == 25


def _drawn(tmp_path, *colours, x=None, x_title="Load Current (A)"):
    """The curves read from a page headed ``TA = 25°C`` with one plot."""
    sheet = Sheet()
    sheet.text(80, 740, "TA = 25°C, unless otherwise noted")
    chart = Chart(sheet, (100.0, 500.0, 300.0, 640.0),
                  x or Axis(0, 3, {v / 2: f"{v / 2:g}" for v in range(7)}), percent(),
                  x_title=x_title)
    for i, colour in enumerate(colours):
        chart.curve(lambda v, i=i: 60 + 15 * i + v / 100, colour)
    got = read_plots(write(tmp_path / "plot.pdf", sheet), 1)
    assert got.refused == [], got.refused
    return got.plots[0].series


@needs_poppler
def test_a_plot_takes_the_headers_temperature_only_where_it_must_be_its_own(tmp_path):
    [one] = _drawn(tmp_path, RED)
    assert one.measured_at["temperature"]["min"] == 25
    two = _drawn(tmp_path, RED, BLUE)
    assert len(two) == 2 and not any("temperature" in s.measured_at for s in two)
    over = Axis(-50, 150, {v: str(v) for v in range(-50, 151, 50)})
    [hot] = _drawn(tmp_path, RED, x=over, x_title="Temperature of the Tab (°C)")
    assert "temperature" not in hot.measured_at


@pytest.mark.parametrize(("title", "unit", "quantity"), [
    ("TC - Case Temperature", "°C", "temperature"), ("Junction Temperature", "°C", "temperature"),
    ("VGS - Gate-to-Source Voltage", "V", "vgs"), ("RDS(on) - On-State Resistance", "mΩ", "rds_on"),
    ("VGS(th) - Threshold Voltage", "V", "gate_threshold_voltage"),
    ("Dropout Voltage", "mV", "dropout_voltage"),
    ("Power Supply Rejection Ratio", "dB", "psrr_db"),
    ("VDS - Drain-to-Source Voltage", "V", None), ("Temperature Coefficient", "°C", None),
    ("Thermal Resistance", "Ω", None)])
def test_an_axis_is_named_by_its_title(title, unit, quantity):
    assert axis_quantity(title, unit) == quantity


# --- #823 -------------------------------------------------------------------------------

def _curves(mpn: str, x: tuple, y: tuple) -> dict:
    def axis(title: str, unit: str, quantity: str | None) -> dict:
        return {"title": title, "unit": unit, "scale": "linear", "min": 0, "max": 10,
                "quantity": quantity, "fit_residual_pct": 0.1}
    return {"format": "kicad_mcp.curves/1", "mpn": mpn, "plots": [{
        "id": "p5-1", "page": 5, "figure": "Figure 5", "title": "Figure 5", "x": axis(*x),
        "y": axis(*y), "origin": "vector trace", "reviewed": False, "series": [
            {"label": None, "points": [[1, 1], [9, 5]], "conditions": None, "measured_at": {}}]}]}


def test_curves_of_an_unknown_quantity_are_named(tmp_path):
    spec = {"part_class": "opamp", "constraints": [
        {"field": "supply_voltage_v", "op": "==", "value": 5, "unit": "V"}]}
    res = compare_parts(spec, [listing("LM358B")], out_dir=tmp_path, curves=[_curves(
        "LM358B", ("VDS", "V", None), ("C - Capacitance", "pF", None))])
    assert res["ok"], res
    [page] = tmp_path.rglob("*.html")
    text = page.read_text(encoding="utf-8")
    assert "No curves were given" not in text
    assert "LM358B: C - Capacitance against VDS, Figure 5: the curve file does not name" in text


# --- #824 -------------------------------------------------------------------------------

def test_a_search_in_words_returns_the_number_that_was_found():
    words = "LDO 3.3V 300mA SOT-23-5"
    meta = {"matched_name": "ACME LD33X", "matched_package": "SOT-23-5", "keyword": True}
    full = _candidate_from_lcsc(words, "C1", {
        **meta, "matched_model": "LD33X", "matched_brand": "ACME"})
    assert (full["mpn"], full["manufacturer"]) == ("LD33X", "ACME")
    assert _candidate_from_lcsc(words, "C1", meta)["mpn"] == "ACME LD33X"
    res = triage_parts({"part_class": "ldo", "constraints": []}, [full])
    assert res["best"]["mpn"] == "LD33X"


def test_a_number_that_was_asked_for_stays_as_it_was():
    got = _candidate_from_lcsc("LM358DR", "C7950", {
        "matched_name": "TI LM358DR", "matched_model": "LM358DR", "match_quality": "exact"})
    assert got["mpn"] == "LM358DR"
