"""#680: the reading test grades pads, pin names, pin types and package apart, and
the pages the model is sent hold what the hand reading used.

A perfect reading of every live part has to pass and every kind of misreading has to
fail in its own column; otherwise a paid run would measure the scorer.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pypdf")

from silkrein.parts.corpus.phase_10b import Part
from silkrein.parts.extraction import report as bench_report
from silkrein.parts.extraction.datasheet_pages import load_datasheet_pages
from silkrein.parts.extraction.extractor import ExtractionResult
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.symbol_check import check_built_symbol, same_pin_name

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
    got = _run(tmp_path, {part: live.truth_extraction(part)}, monkeypatch).part_reports[0]
    assert (got.status, got.hard_failures, got.built_problems, got.symbol.problems) == (
        "PASS", [], [], [])
    assert got.symbol.names_right == got.symbol.types_right == got.symbol.pins > 0
    assert got.built_matches is True
    assert got.package_right is (None if part == "ESP32-S3-WROOM-1" else True)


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
