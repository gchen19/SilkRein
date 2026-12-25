"""#680: the reading test grades pads, pin names, pin types and package apart, and
the pages the model is sent hold what the hand reading used.

A perfect reading of every live part has to pass and every kind of misreading has to
fail in its own column; otherwise a paid run would measure the scorer.
"""
from __future__ import annotations

import http.client
import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import pytest

pytest.importorskip("pypdf")

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    TextStringObject,
)
from silkrein.parts.corpus.phase_10b import Part
from silkrein.parts.extraction import report as bench_report
from silkrein.parts.extraction.datasheet_pages import load_datasheet_pages
from silkrein.parts.extraction.extractor import ExtractionResult
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.pad_frame import normalize_extraction_dict
from silkrein.parts.extraction.page_finder import MAX_PINOUT_PAGES, find_package_pages
from silkrein.parts.extraction.pdf_text import PdfText, readable_glyphs
from silkrein.parts.extraction.symbol_check import (
    check_built_symbol,
    compare_symbol,
    same_pin_name,
)
from silkrein.parts.extraction.variant import Variant
from silkrein.parts.symbols.symbol_pins import SymbolPin

from scripts import live_parts_corpus as corpus
from tests import _live_parts as live
from tests._text_pdf import write_text_pdf

PARTS = sorted(live.PACKAGES)


def _run(folder: Path, readings: dict[str, FootprintExtraction | None], monkeypatch):
    """The bench over ``readings``, each graded against that live part's truth."""
    parts = []
    for name in readings:
        corpus.prepare(name, folder, fetch=False)
        at = folder / "live" / name
        (at / "datasheet.pdf").write_bytes(b"%PDF-1.4 not read")
        parts.append(Part(slug=name, path=at, meta=json.loads((at / "meta.json").read_text()),
                          groundtruth_path=at / "groundtruth.json",
                          ultralibrarian_dir=at / "ul", datasheet_path=at / "datasheet.pdf"))

    def read(pdf, **_):
        got = readings[Path(pdf).parent.name]
        return ExtractionResult(ok=got is not None, pdf_path=str(pdf), extraction=got,
                                error=None if got else "cut off")

    monkeypatch.setattr(bench_report, "extract_footprint_dims", read)
    return bench_report.run_benchmark(
        corpus=bench_report.Corpus(root=folder, parts=parts, tiers={}), parts=parts)


def _damaged(part: str, **changes) -> FootprintExtraction:
    return live.truth_extraction(part).model_copy(update=changes)


def _pins(part: str, number: str, **changes) -> list:
    return [p.model_copy(update=changes) if p.number == number else p
            for p in live.truth_extraction(part).pins]


# --- the scorer ----------------------------------------------------------------------


@pytest.mark.parametrize("part", PARTS)
def test_a_perfect_reading_passes(part, tmp_path, monkeypatch):
    got = _run(tmp_path, {part: live.perfect_reading(part)}, monkeypatch).part_reports[0]
    assert (got.status, got.hard_failures, got.built_problems, got.symbol.problems) == (
        "PASS", [], [], [])
    assert got.symbol.names_right == got.symbol.types_right == got.symbol.pins > 0
    assert got.built_matches is True
    assert got.package_right is (None if part == "ESP32-S3-WROOM-1" else True)


def test_tps61088_is_graded_by_the_drawing_its_own_datasheet_prints(tmp_path, monkeypatch):
    """Its truth is RHL0020A, from the TPS61088-Q1 datasheet; p.30 of its own prints
    longer pads, so a perfect reading of the file that is sent was a failure."""
    lands = live.own_drawing_lands("TPS61088RHLR")
    leads = [n for n in lands if n.number != "21"]
    assert [(n.number, n.x, n.y, n.w, n.h) for n in (leads[0], leads[1], leads[10])] == [
        ("1", -0.75, -2.225, 0.28, 0.85), ("2", -1.725, -1.75, 0.85, 0.28),
        ("11", 0.75, 2.225, 0.28, 0.85)]
    assert max(n.y + n.h / 2 for n in lands) == pytest.approx(5.3 / 2)
    assert max(n.x + n.w / 2 for n in lands) == pytest.approx(4.3 / 2)
    other = {"TPS61088RHLR": live.truth_extraction("TPS61088RHLR")}
    got = _run(tmp_path, other, monkeypatch).part_reports[0]
    assert got.status == "FAIL" and got.built_matches is False


def test_one_kind_of_pin_has_one_type_in_every_key():
    """The datasheets print a switch pin as O, I/O, I and P, and a pin that only takes an
    external part as I/O and O. The key follows one rule and keeps what they print."""
    pins = [(part, p) for part in PARTS for p in live.load_truth(part)["pins"]]
    switch = [p for _, p in pins if p["name"] in ("SW", "PH")]
    assert {p["type"] for p in switch} == {"power_out"}
    assert {p.get("datasheet_type") for p in switch} == {None, "output", "bidirectional", "input"}
    outside = {("DRV8825PWPR", n) for n in ("CP1", "CP2", "VCP", "ISENA", "ISENB")} | {
        ("TAS5731MPHPR", n) for n in ("PLL_FLTM", "PLL_FLTP", "OSC_RES")}
    found = {(part, p["name"]): (p["type"], p["datasheet_type"]) for part, p in pins
             if (part, p["name"]) in outside}
    assert found == {key: ("passive", "bidirectional" if key[0] == "DRV8825PWPR" else "output")
                     for key in outside}


def _in_the_readers_words(part: str, swap: dict[str, str] | None = None) -> FootprintExtraction:
    """The key with ``analog_in`` for an amplifier's inputs, the word that starts the
    op-amp drawing. ``swap`` maps a pin to the pin whose name it is read under."""
    key = live.perfect_reading(part)
    names = {p.number: p.name for p in key.pins}
    return key.model_copy(update={"pins": [p.model_copy(update={
        "name": names[(swap or {}).get(p.number, p.number)],
        "function": "analog_in" if p.function == "digital_in" else p.function})
        for p in key.pins]})


@pytest.mark.parametrize("part", ["LM358DR", "LM393DR"])
def test_an_op_amp_drawn_as_kicad_draws_it_is_right(part):
    """Read right, they scored 2/8 and 0/8 on names: the symbol draws +, -, V+, V-."""
    got = check_built_symbol(_in_the_readers_words(part), live.truth_groundtruth(part))
    assert (got.names_right, got.types_right, got.problems) == (8, 8, [])


@pytest.mark.parametrize("swap", [{"2": "3", "3": "2"}, {"4": "8", "8": "4"},
                                  {"3": "5", "5": "3"}, {"1": "7", "7": "1"}],
                         ids=["polarity", "supplies", "channel", "outputs"])
def test_swapped_op_amp_pins_are_wrong_whatever_they_are_drawn_as(swap):
    got = check_built_symbol(_in_the_readers_words("LM393DR", swap),
                             live.truth_groundtruth("LM393DR"))
    assert got.names_right == 6
    assert {p.split()[1] for p in got.problems} >= set(swap)


@pytest.mark.parametrize(("pin", "drawn"), [("2", "+"), ("3", "-"), ("8", "V-"), ("4", "V+"),
                                            ("1", "+")])
def test_an_op_amp_pin_read_right_and_drawn_wrong_is_found(pin, drawn):
    """The names read are the builder's own word; the drawing is checked apart."""
    reading, right = _in_the_readers_words("LM393DR"), dict(zip(
        "12345678", ("", "-", "+", "V-", "+", "-", "", "V+"), strict=True))
    names = {p.number: p.name for p in reading.pins}
    truth = live.truth_groundtruth("LM393DR")
    pins = [SymbolPin(p["number"], right[p["number"]], p["electrical_type"])
            for p in truth["pins"]]
    assert compare_symbol(pins, reading, truth, names).matches is True
    pins = [p._replace(name=drawn) if p.number == pin else p for p in pins]
    got = compare_symbol(pins, reading, truth, names)
    assert got.names_right == 7 and f"pin {pin} " in got.problems[0]


#: The truths drawn on their page with pin 1 elsewhere than at the top of the left row.
TURNED = {"AO3400A", "MCP73831T-2ACI-MC", "MCP73831T-2ACI-OT", "MMBT3904", "NTD20P06LT4G",
          "STM32F407VET6", "TAS5731MPHPR", "TPS54331DDAR"}


@pytest.mark.parametrize("part", PARTS)
def test_the_key_lies_as_the_prompt_asks(part):
    """TPS54331DDAR read right scored 17 % on its layout and TAS5731MPHPR 4 %: their
    keys lay as the page draws them, a quarter turn from the pose the reader is told."""
    lands = live.own_drawing_lands(part) if live.own_drawing(part) else None
    as_drawn, key = live.truth_extraction(part, lands), live.perfect_reading(part)
    if part != "TPS61088RHLR":      # its pin 1 is on a short side
        first = next(p for p in key.pads if p.number == "1").position_mm
        assert first[1] < 0
        assert first[0] == pytest.approx(min(p.position_mm[0] for p in key.pads), abs=0.01)
    assert (key.pads != as_drawn.pads) is (part in TURNED)
    assert live.worst_error_mm(
        [live.Land(p.number, *p.position_mm, *p.size_mm) for p in key.pads],
        [live.Land(p.number, *p.position_mm, *p.size_mm) for p in as_drawn.pads]) < 1e-9
    posed = key.model_dump()
    assert normalize_extraction_dict(posed)[0]["pads"] == posed["pads"]


def test_a_turned_key_turns_its_exposed_pad():
    drawn = live.truth_extraction("TPS54331DDAR").exposed_pad.size_mm
    assert live.perfect_reading("TPS54331DDAR").exposed_pad.size_mm == drawn[::-1]


def _moved_pad() -> FootprintExtraction:
    e = live.truth_extraction("LM358DR")
    x, y = e.pads[2].position_mm
    pads = [*e.pads[:2], e.pads[2].model_copy(update={"position_mm": [x, y + 0.3]}), *e.pads[3:]]
    return e.model_copy(update={"pads": pads})


def _mirrored() -> FootprintExtraction:
    e = live.truth_extraction("LM358DR")
    return e.model_copy(update={"pads": [
        p.model_copy(update={"position_mm": [-p.position_mm[0], p.position_mm[1]]})
        for p in e.pads]})


#: what went wrong -> (part, reading, the columns it must spoil)
MISREAD = {
    "one pad 0.3 mm off": ("LM358DR", _moved_pad, {"pads"}),
    "mirrored": ("LM358DR", _mirrored, {"pads"}),
    "two names swapped": ("LM358DR", lambda: _damaged("LM358DR", pins=[
        p.model_copy(update={"name": {"IN1+": "IN2+", "IN2+": "IN1+"}.get(p.name, p.name)})
        for p in live.truth_extraction("LM358DR").pins]), {"names"}),
    "an output read as an input": ("SN74HC595PWR", lambda: _damaged(
        "SN74HC595PWR", pins=_pins("SN74HC595PWR", "9", function="digital_in")), {"types"}),
    "a pin left out": ("LM358DR", lambda: _damaged(
        "LM358DR", pins=live.truth_extraction("LM358DR").pins[:-1]), {"names", "types"}),
    "another package": ("LM358DR", lambda: _damaged("LM358DR", package_family="TSSOP-8"),
                        {"package"}),
    "exposed pad lost": ("TPS54331DDAR", lambda: _damaged("TPS54331DDAR", exposed_pad=None),
                         {"pads"}),
}


@pytest.mark.parametrize("case", MISREAD)
def test_a_misreading_fails_in_its_own_column(case, tmp_path, monkeypatch):
    part, reading, spoiled = MISREAD[case]
    got = _run(tmp_path, {part: reading()}, monkeypatch).part_reports[0]
    assert got.status == "FAIL"
    wrong = {"pads": got.built_matches is not True, "package": got.package_right is not True,
             "names": got.symbol.names_right < got.symbol.pins,
             "types": got.symbol.types_right < got.symbol.pins}
    assert {k for k, v in wrong.items() if v} == spoiled


def test_a_more_exact_word_for_the_same_pin_type_is_right(tmp_path, monkeypatch):
    """``enable`` is what the prompt asks for; both words are an ``input`` in KiCad."""
    reading = _damaged("TPS54331DR", pins=_pins("TPS54331DR", "3", function="enable"))
    assert _run(tmp_path, {"TPS54331DR": reading}, monkeypatch).part_reports[0].status == "PASS"


def test_the_report_counts_each_column_and_names_a_part_without_a_reading(tmp_path, monkeypatch):
    bench = _run(tmp_path, {"LM358DR": MISREAD["two names swapped"][1](),
                            "TPS54331DR": live.truth_extraction("TPS54331DR"),
                            "NE555DR": None}, monkeypatch)
    text = bench_report.render_markdown(bench)
    assert "| `LM358DR` | yes | yes | 6/8 | 8/8 |" in text
    assert "| **Total** | 2/2 | 2/2 | 14/16 | 16/16 |" in text
    assert "no reading came back: NE555DR" in text
    assert "pin 3 is named 'IN2+', not 'IN1+'" in text
    assert json.loads(bench_report.render_json(bench))["parts"][0]["symbol"]["names_right"] == 6


def test_a_ground_truth_without_pin_types_is_not_compared():
    truth = live.truth_extraction("LM358DR")
    assert check_built_symbol(truth, truth.model_dump()).matches is None


@pytest.mark.parametrize(("want", "got", "same"), [
    ("IN1\u2013", "IN1-", True), ("IN1+", "IN1-", False), ("QH'", "QH", False),
    ("QH'", "Q_H\u2019", True), ("RESET", "nRESET", True), ("RESET", "~{RESET}", True),
    ("SENSE", "SENSE/FB", True), ("PH0/OSC_IN", "OSC_IN", False), ("Gate", "GATE", True),
    ("NC", "C", False), ("VIN", "", False), ("", "", True), ("OUT1", "OUT2", False)])
def test_pin_names(want, got, same):
    assert same_pin_name(want, got) is same


# --- the pages -----------------------------------------------------------------------


def _pages(tmp_path, tail: list[str], pins: list[str] | None = None, **kwargs) -> Path:
    front = ["XY1 converter", *(pins or ["5 Pin Configuration and Functions\n1 VIN P"])]
    order = "PACKAGE OPTION ADDENDUM\nXY1DDAR  ACTIVE  SO PowerPAD  DDA  8  2500  Green"
    filler = [f"Typical characteristics {i}" for i in range(22)]
    return write_text_pdf(tmp_path / "x.pdf", [*front, *filler, order, *tail], **kwargs)


SOIC = ["PACKAGE OUTLINE\nSOIC - 1.75 mm max heightD0008A\nSEATING PLANE",
        "EXAMPLE BOARD LAYOUT\nSOIC - 1.75 mm max heightD0008A\n8X (1.55)"]


def test_a_drawing_without_text_is_sent_with_a_reason(tmp_path):
    """TPS54331DDAR: only the other package's drawing was sent, and nothing said so."""
    sent = load_datasheet_pages(_pages(tmp_path, ["", "", *SOIC]), part_number="XY1DDAR")
    assert sent.variant.code == "DDA"
    assert {26, 27} <= set(sent.pages)
    assert any("without readable text" in r for r in sent.reasons)


def test_a_drawing_code_run_into_the_word_before_it_is_read(tmp_path):
    tail = [p.replace("SOIC - 1.75 mm max heightD0008A", "SO - 1.7 mm max heightDDA0008B")
            for p in SOIC]
    sent = load_datasheet_pages(_pages(tmp_path, [*tail, *SOIC]), part_number="XY1DDAR")
    assert {26, 27} <= set(sent.pages) and not {28, 29} & set(sent.pages)
    assert sent.reasons == []


def test_a_pin_table_that_runs_on_past_its_bookmark_is_sent_whole(tmp_path):
    pins = ["5 Pin Configuration and Functions\n1 VIN P", "Pin Functions (continued)\n2 GND G",
            "Table 4-1. Pin Functions (continued)\n3 SW O\n6 Specifications"]
    pdf = _pages(tmp_path, SOIC, pins, outline=[
        ("5 Pin Configuration and Functions", 1), ("6 Specifications", 2)])
    assert {2, 3, 4} <= set(load_datasheet_pages(pdf, part_number="XY1DDAR").pages)


def test_the_front_and_back_fallback_keeps_the_whole_pinout(tmp_path):
    pages = [f"page {i}" for i in range(40)]
    pages[5], pages[6] = "Pin Functions\n1 VIN P", "Pin Functions (continued)\n2 GND G"
    sent = load_datasheet_pages(write_text_pdf(tmp_path / "x.pdf", pages), part_number="XY1DDAR")
    assert {6, 7} <= set(sent.pages)


def test_a_page_with_a_link_the_pdf_library_cannot_carry_over_is_sent(tmp_path):
    """ESP32-S3-WROOM-1: pypdf raised on a link to a named place on a page whose size
    is an indirect object, and no page of the datasheet was sent."""
    pdf = _pages(tmp_path, SOIC)
    writer = PdfWriter(clone_from=str(pdf))
    writer.add_named_destination("drawing", 26)
    for page in writer.pages:
        page[NameObject("/MediaBox")] = writer._add_object(ArrayObject(page["/MediaBox"]))
    writer.pages[1][NameObject("/Annots")] = ArrayObject([DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Link"),
        NameObject("/Rect"): ArrayObject(map(NumberObject, (30, 700, 90, 720))),
        NameObject("/Dest"): TextStringObject("drawing")})])
    writer.write(pdf)
    sent = load_datasheet_pages(pdf, part_number="XY1DDAR")
    kept = PdfReader(BytesIO(sent.data)).pages
    assert len(kept) == len(sent.pages) >= 3
    assert "Pin Configuration" in kept[1].extract_text() and "/Annots" not in kept[1]


def _glyph_numbers(text: str, shift: int = 29) -> str:
    return "\n".join("".join(f"/g{ord(c) - shift}" for c in ln) for ln in text.split("\n"))


DFN = ("8-Lead Plastic Dual Flat, No Lead Package (DDA) - 2x3x0.9 mm Body [DFN]\nNotes:\n"
       "Dimension Limits MIN NOM MAX\nPitch e 0.50 BSC")


def test_a_drawing_whose_text_is_glyph_numbers_is_found(tmp_path):
    """MCP73831T-2ACI/MC: the outline's title read ``/g27/g16/g47...`` and the page
    after it only said "For the most current package drawings", so neither was sent."""
    land = "Note: For the most current package drawings, see the web site"
    pdf = _pages(tmp_path, [_glyph_numbers(DFN), land, *SOIC])
    sent = load_datasheet_pages(pdf, part_number="XY1DDAR")
    assert {26, 27} <= set(sent.pages) and not {28, 29} & set(sent.pages)


def test_glyph_numbers_are_only_read_where_they_make_words():
    assert readable_glyphs(_glyph_numbers(DFN)) == DFN
    for other in (_glyph_numbers(DFN, shift=20), "R1 /g51/g52 10k", DFN):
        assert readable_glyphs(other) == other


def test_a_long_pin_chapter_is_cut_to_the_pin_table_and_the_parts_own_pinout(tmp_path):
    """STM32F407VET6: a pinout for each of six packages used up the pages, and half
    of the pin table was not sent."""
    packages = ["LQFP64", "LQFP100", "LQFP144", "LQFP176", "LQFP208", "LQFP48"]
    pins = [f"4 Pinouts and pin description\nFigure {i}. {p} pinout"
            for i, p in enumerate(packages)]
    pins += [f"Table 7. XY1 pin and ball definitions{' (continued)' if i else ''}\n{i} PA{i} I/O"
             for i in range(13)]
    pins += [f"Table 9. Alternate function mapping\nPA{i} TIM2" for i in range(9)]
    order = "Ordering information\nXY1V  ACTIVE  LQFP  PZ  100  90  Green"
    drawing = ["PACKAGE OUTLINE\nLQFP100 PZ0100A\nSEATING PLANE",
               "RECOMMENDED FOOTPRINT\nLQFP100 PZ0100A"]
    pages = ["XY1 microcontroller", *pins, order, *drawing, "Revision history"]
    pdf = write_text_pdf(tmp_path / "x.pdf", pages, outline=[
        ("4 Pinouts and pin description", 1), ("5 Ordering information", 1 + len(pins))])
    text = PdfText(pdf)
    found = find_package_pages(pdf, Variant("LQFP", "PZ", 100, 1 + len(pins), order), text=text)
    own, table = 2, range(7, 20)
    assert {own, *table} <= set(found.pinout) and len(found.pinout) == MAX_PINOUT_PAGES
    assert not {1, 3, 4, 5, 6} & set(found.pinout)
    assert any("pin tables first" in r for r in found.reasons)


# --- the corpus -----------------------------------------------------------------------


@pytest.mark.parametrize("part", PARTS)
def test_every_part_has_its_recorded_datasheet(part):
    source = corpus.source_of(part)
    assert source.url.startswith("https://")
    number = live.load_truth(part)["datasheet"].get("doc_number")
    assert part in source.parts or source.document.startswith(number)


def test_a_rebuilt_file_of_the_same_revision_counts_and_another_revision_does_not(tmp_path):
    source = corpus.source_of("LM358DR")
    same, newer, redrawn = (
        write_text_pdf(tmp_path / f"{i}.pdf", [document, f"D0008A {drawing}"])
        for i, (document, drawing) in enumerate([
            ("SLOS068AB OCTOBER 2024", "4214825/C 02/2019"),
            ("SLOS068AC MAY 2026", "4214825/C 02/2019"),
            ("SLOS068AB OCTOBER 2024", "4214825/D 01/2026")]))
    assert corpus.rejection(same, "LM358DR", source) is None
    assert "SLOS068AB" in corpus.rejection(newer, "LM358DR", source)
    assert "4214825/C" in corpus.rejection(redrawn, "LM358DR", source)
    # nothing printed to tell its revisions apart: only the recorded file counts
    assert corpus.rejection(same, "AO3400A", corpus.source_of("AO3400A"))


def test_a_wrong_datasheet_is_set_aside_and_its_part_left_out(tmp_path):
    folder = tmp_path / "live" / "LM358DR"
    folder.mkdir(parents=True)
    write_text_pdf(folder / "datasheet.pdf", ["some other part"])
    got = corpus.prepare("LM358DR", tmp_path, fetch=False)
    assert not got.ready and not (folder / "datasheet.pdf").exists()
    assert (folder / "datasheet.rejected.pdf").is_file()


def test_a_part_whose_datasheet_prints_no_land_pattern_is_left_out(tmp_path):
    """A reader cannot find AO3400A's lands: AOS prints them in another document."""
    got = corpus.prepare("AO3400A", tmp_path, fetch=False)
    assert not got.ready and "no land pattern" in got.note


def test_one_broken_datasheet_does_not_stop_the_others(tmp_path, monkeypatch, capsys):
    def prepare(part, out, *, fetch):
        if part == "LM358DR":
            raise TypeError("len")
        return corpus.Prepared(part, True, "the recorded file")

    class Here:                 # the pool's processes would not see the patch
        def __init__(self, _): pass
        def __enter__(self): return self
        def __exit__(self, *_): pass
        map = staticmethod(map)

    monkeypatch.setattr(corpus, "prepare", prepare)
    monkeypatch.setattr(corpus, "ProcessPoolExecutor", Here)
    assert corpus.main(["--out", str(tmp_path), "--part", "LM358DR", "--part", "NE555DR"]) == 0
    assert "could not be prepared (TypeError: len)" in capsys.readouterr().out
    # a part left out is not read, and not paid for, with a file from an earlier run
    assert json.loads((tmp_path / "corpus.json").read_text())["parts"] == [
        {"path": "live/NE555DR"}]


def test_a_download_cut_short_is_reported(tmp_path, monkeypatch):
    def cut(*_, **__):
        raise http.client.IncompleteRead(b"%PDF")

    monkeypatch.setattr(corpus.urllib.request, "urlopen", cut)
    assert "not downloaded" in corpus.download("https://example.com/x.pdf", tmp_path / "x.pdf")


def test_the_script_runs_by_itself():
    """In a plain ``pip install -e kicad_mcp`` nothing else puts ``silkrein`` on the path."""
    script = Path(corpus.__file__)
    run = subprocess.run([sys.executable, str(script), "--help"], cwd=script.parents[1],
                         capture_output=True, text=True, timeout=60, check=False)
    assert run.returncode == 0, run.stderr


def test_vendor_files_stay_out_of_the_repository(tmp_path):
    assert corpus.outside_the_repository(tmp_path)
    with pytest.raises(SystemExit):
        corpus.main(["--out", str(corpus.REPO / "x"), "--no-fetch"])


def test_pages_the_hand_reading_used_are_compared():
    assert corpus.missing_pages("TPS54331DDAR", [1, 3, 31, 38, 39]) == {
        "land pattern": [37], "outline": [35, 36]}
    assert corpus.missing_pages("TPS54331DDAR", [3, 35, 36, 37]) == {}
    # the drawing in its own datasheet, not the page of the TPS61088-Q1 one
    assert corpus.missing_pages("TPS61088RHLR", [3, 28, 30]) == {}
    assert corpus.missing_pages("TPS61088RHLR", [3, 32, 33]) == {
        "land pattern": [30], "outline": [28]}
