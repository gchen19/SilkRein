"""#576: the drawing of the wanted package reaches the model, and every page
number that comes back is the datasheet's own."""
from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("anthropic")
pytest.importorskip("pypdf")

from pypdf import PdfReader
from silkroute.parts.extraction.datasheet_pages import (
    checkpoint_source_page,
    load_datasheet_pages,
)
from silkroute.parts.extraction.extractor import extract_footprint_dims
from silkroute.parts.extraction.inspect import _describe_checkpoint, inspect_checkpoint
from silkroute.parts.extraction.models import FootprintExtraction, Pin, PinoutExtraction
from silkroute.parts.extraction.page_finder import find_package_pages, find_pinout_pages
from silkroute.parts.extraction.pdf_slicer import slice_datasheet
from silkroute.parts.extraction.pinout_extractor import extract_pinout_table
from silkroute.parts.extraction.variant import resolve_variant

from tests._text_pdf import write_text_pdf

# (drawing code, family, order code, body)
PACKAGES = [("D0008A", "SOIC", "XY358DR", "3.9"), ("DGK0008A", "VSSOP", "XY358DGKR", "3.0"),
            ("DSG0008A", "WSON", "XY358DSGR", "2.0"), ("P0008A", "PDIP", "XY358P", "6.35"),
            ("PS0008A", "SO", "XY358PSR", "5.3"), ("PW0008A", "TSSOP", "XY358PWR", "4.4")]


def _ti_pages() -> list[str]:
    """47 pages: pinout on 3, order table on 26-28, six packages on 32-47."""
    pages = ["XY358 Dual Op Amp\nPackage Information\nXY358  SOIC (8)  VSSOP (8)",
             "Contents\n" + "\n".join(f"{n} Section ........ {n}" for n in range(1, 9))
             + "\nPin Configuration and Functions ...... 3\nPACKAGE OUTLINE ....... 32",
             "5 Pin Configuration and Functions\n1 OUT1 O\n2 IN1- I\n4 GND G\n8 VCC P"]
    pages += [f"Typical characteristics {i}" for i in range(22)]
    rows = "\n".join(f"{order}  ACTIVE  {family}  {code.split('0')[0]}  8  2500  Green"
                     for code, family, order, _ in PACKAGES)
    pages += ["PACKAGE OPTION ADDENDUM\n" + rows] * 3
    pages += ["TAPE AND REEL INFORMATION\nXY358DR  SOIC  D  8  330.0  12.4"] * 3
    for i, (code, family, _order, body) in enumerate(PACKAGES):
        pages.append(f"PACKAGE OUTLINE\n{code}  {family} - 1.75 mm max height\n{body}\n"
                     "SEATING PLANE\nLINEAR DIMENSIONS ARE IN MILLIMETERS")
        pages.append(f"EXAMPLE BOARD LAYOUT\n{code}  {family}\n8X (1.55)\n6X (1.27)")
        if i < 4:
            pages.append(f"EXAMPLE STENCIL DESIGN\n{code}  {family}")
    return pages


@pytest.fixture(scope="module")
def ti(tmp_path_factory):
    pages = _ti_pages()
    assert len(pages) == 47
    return write_text_pdf(tmp_path_factory.mktemp("ti") / "ds.pdf", pages)


def _sent_text(sent) -> str:
    return "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(sent.data)).pages)


# --- which pages -------------------------------------------------------------------


@pytest.mark.parametrize(("part", "drawing"), [
    ("XY358DR", [32, 33]), ("XY358DGKR", [35, 36]), ("XY358DSGR", [38, 39]),
    ("XY358P", [41, 42]), ("XY358PSR", [44, 45]), ("XY358PWR", [46, 47])])
def test_the_drawing_of_the_wanted_package_is_sent(ti, part, drawing):
    sent = load_datasheet_pages(ti, part_number=part)
    assert sent.pages == [1, 3, 4, 26, *drawing]
    assert sent.reasons == []
    assert sent.variant.pins == 8


def test_the_front_and_back_slice_missed_it(ti):
    """What was sent before: pages 1-5 and 36-47, without the SOIC-8 drawing."""
    old = "\n".join(p.extract_text()
                    for p in PdfReader(io.BytesIO(slice_datasheet(ti))).pages)
    assert "D0008A  SOIC" not in old
    assert "D0008A  SOIC" in _sent_text(load_datasheet_pages(ti, part_number="XY358DR"))


def test_unknown_variant_sends_every_drawing_and_says_so(ti):
    sent = load_datasheet_pages(ti, part_number="XY358")
    drawings = [p for p in range(32, 48) if p not in (34, 37, 40, 43)]
    assert set(drawings) <= set(sent.pages)
    assert sent.variant is None
    assert "which one XY358 is" in sent.reasons[0]


def test_a_short_datasheet_of_several_packages_says_so_too(tmp_path):
    """Sent whole, it was silent about which of its drawings is the part's."""
    pages = [p for p in _ti_pages() if not p.startswith("Typical")][:16]
    pdf = write_text_pdf(tmp_path / "x.pdf", pages)
    sent = load_datasheet_pages(pdf, part_number="XY358")
    assert sent.pages == [*range(1, 17)] and sent.variant is None
    assert ["which one XY358 is" in r for r in sent.reasons] == [True]
    assert load_datasheet_pages(pdf, part_number="XY358DR").reasons == []
    assert load_datasheet_pages(pdf).reasons == []


def test_variant_without_its_own_drawing_sends_every_drawing(tmp_path):
    pages = _ti_pages()
    pages[25] += "\nXY358NSR  ACTIVE  SOP  NS  14  2000  Green"
    sent = load_datasheet_pages(write_text_pdf(tmp_path / "x.pdf", pages),
                                part_number="XY358NSR")
    assert "no drawing page names SOP-14 (NS)" in sent.reasons[0]
    assert {32, 47} <= set(sent.pages)


def test_no_drawing_heading_falls_back_with_a_reason(tmp_path):
    pdf = write_text_pdf(tmp_path / "x.pdf", [f"page {i}" for i in range(40)])
    sent = load_datasheet_pages(pdf, part_number="LM358DR")
    assert sent.pages == [1, 2, 3, 4, 5, *range(29, 41)]
    assert "no package drawing heading" in sent.reasons[0]


def test_scan_falls_back_with_a_reason(tmp_path):
    sent = load_datasheet_pages(write_text_pdf(tmp_path / "x.pdf", [""] * 30))
    assert "no text layer" in sent.reasons[0]


def test_short_datasheet_is_sent_whole(tmp_path):
    pdf = write_text_pdf(tmp_path / "x.pdf", ["PACKAGE OUTLINE SOIC-8"] * 17)
    sent = load_datasheet_pages(pdf)
    assert sent.data == pdf.read_bytes()
    assert sent.pages == list(range(1, 18))
    assert sent.reasons == []


def test_file_that_cannot_be_read_is_sent_as_it_is(tmp_path):
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    sent = load_datasheet_pages(pdf)
    assert (sent.data, sent.pages, sent.original(7)) == (b"%PDF-1.4 fake", None, 7)


FILLER = [f"text {i}" for i in range(20)]


@pytest.mark.parametrize(("part", "tail", "land", "outline"), [
    # ST: the footprint is named only by its figure title
    ("STM32G031K8U6", [
        "Ordering information scheme\nK = 32 pins\nT = LQFP\nU = UFQFPN",
        "Figure 40. LQFP32 - 32-pin outline\nSEATING PLANE",
        "Figure 41. LQFP32 recommended footprint\n9.70",
        "Figure 43. UFQFPN32 - 32-pin, 5x5 mm outline\nSEATING PLANE",
        "Table 71. UFQFPN32 mechanical data\nmillimeters",
        "Figure 44. UFQFPN32 recommended footprint\n5.30"], [26], [24, 25]),
    # Analog Devices: the drawing carries the package option
    ("AD8606ARMZ", [
        ("ORDERING GUIDE\nAD8606ARMZ  -40C to +125C  8-Lead MSOP  RM-8\n"
        "AD8606ARZ  -40C to +125C  8-Lead SOIC_N  R-8"),
        "OUTLINE DIMENSIONS\n8-Lead Standard Small Outline Package [SOIC_N]\n(R-8)",
        "OUTLINE DIMENSIONS\n8-Lead Mini Small Outline Package [MSOP]\n(RM-8)"], [], [23]),
    # Microchip: no heading at all, the title is the package
    ("MCP6002-E/SN", [
        "Package: SN = Plastic SOIC (150 mil Body), 8-lead\n         MS = Plastic MSOP, 8-lead",
        "8-Lead Plastic Micro Small Outline Package (MS) [MSOP]\nDimension Limits MIN NOM MAX",
        "8-Lead Plastic Small Outline (SN) - Narrow, 3.90 mm Body [SOIC]\nDimension Limits MIN",
        ("8-Lead Plastic Small Outline (SN) - Narrow, 3.90 mm Body [SOIC]\n"
        "RECOMMENDED LAND PATTERN")], [24], [23]),
    # onsemi: the outline sheet, and the footprint on the page after it, unnamed
    ("LM324DR2G", [
        "ORDERING INFORMATION\nLM324DR2G  SOIC-14 (Pb-Free)  2500 / Tape & Reel",
        "PACKAGE DIMENSIONS\nTSSOP-14\nCASE 948G", "MARKING",
        "PACKAGE DIMENSIONS\nSOIC-14 NB\nCASE 751A-03",
        "SOLDERING FOOTPRINT\nDIMENSIONS: MILLIMETERS"], [25], [24]),
])
def test_vendor_styles(tmp_path, part, tail, land, outline):
    pdf = write_text_pdf(tmp_path / "x.pdf", ["front", *FILLER[:-1], *tail])
    variant = resolve_variant(pdf, part)
    found = find_package_pages(pdf, variant)
    assert [p + 1 for p in found.land_pattern] == land
    assert [p + 1 for p in found.outline] == outline
    assert variant.page - 1 in found.pages


# --- original page numbers ------------------------------------------------------------


class _Client:
    def __init__(self, reply):
        self.reply, self.prompt = reply, ""
        self.messages = self

    def parse(self, **kwargs):
        self.prompt = kwargs["messages"][0]["content"][1]["text"]
        return SimpleNamespace(
            parsed_output=self.reply, stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0))


def _extraction(page, **changes):
    return FootprintExtraction(**{"part_number": "XY358", "package_family": "SOIC-8",
                                  "pin_count": 8, "source_page": page, **changes})


def test_source_page_is_the_datasheets_page(ti):
    client = _Client(_extraction(6, keepouts=[
        {"name": "k", "polygon_mm": [[0, 0], [1, 0], [1, 1]], "source_page": 5}]))
    res = extract_footprint_dims(ti, client=client, part_number_hint="XY358DR")
    assert res.pages_sent == [1, 3, 4, 26, 32, 33]
    assert res.extraction.source_page == 33
    assert res.extraction.keepouts[0].source_page == 32
    assert res.variant["family"] == "SOIC"
    assert "excerpt of 6 pages" in client.prompt
    assert "SOIC-8 (D)" in client.prompt


def test_page_outside_the_excerpt_is_a_reason(ti):
    """The model read the number printed on the page instead of counting."""
    res = extract_footprint_dims(ti, client=_Client(_extraction(33)), part_number_hint="XY358DR")
    assert res.extraction.source_page is None
    assert "the source page is unknown" in res.review_reasons[0]


def test_a_base_number_beside_one_of_its_packages_is_a_reason(tmp_path):
    """The number stood on the VSSOP's row, so only that drawing was sent, nothing
    was said, and the part was confirmed."""
    pages = _ti_pages()
    pages[0] = ("XY358 Dual Op Amp\nPART NUMBER  PACKAGE  PACKAGE SIZE\n"
                "       D (SOIC, 8)     4.9 mm x 6 mm\n"
                "XY358  DGK (VSSOP, 8)  3 mm x 4.9 mm\n"
                "       P (PDIP, 8)     9.81 mm x 9.43 mm")
    pdf = write_text_pdf(tmp_path / "x.pdf", pages)
    client = _Client(_extraction(6, package_family="VSSOP-8"))
    res = extract_footprint_dims(pdf, client=client, part_number_hint="XY358")
    assert res.ok and res.variant is None
    assert "which one XY358 is" in res.review_reasons[0]
    assert "order table says" not in client.prompt


def test_extraction_of_another_package_is_a_reason(ti):
    reply = _extraction(6, package_family="TSSOP-14", pin_count=14)
    res = extract_footprint_dims(ti, client=_Client(reply), part_number_hint="XY358DR")
    assert res.ok
    assert [r.split(":")[0] for r in res.review_reasons] == ["package", "pin count"]


def test_full_pdf_keeps_its_page_numbers(ti):
    client = _Client(_extraction(33))
    res = extract_footprint_dims(ti, client=client, part_number_hint="XY358DR", slice_pdf=False)
    assert res.extraction.source_page == 33
    assert "excerpt" not in client.prompt


def test_page_of_an_old_checkpoint(ti):
    old = {"extraction": {"source_page": 6}}
    assert checkpoint_source_page(old, ti) == 36          # 5 front pages, then 36-47
    assert checkpoint_source_page(old, None) is None
    assert checkpoint_source_page({"extraction": {"source_page": 3}}, None) == 3
    assert checkpoint_source_page({**old, "pages_sent": [1]}, ti) == 6


def test_pinout_pages_are_the_datasheets_pages(tmp_path):
    pages = ["front", *FILLER, "Pin Functions\n1 VCC P", "2 GND G", *FILLER]
    pdf = write_text_pdf(tmp_path / "x.pdf", pages, [
        ("Features", 0), ("Pin functions", 21), ("Specifications", 23)])
    client = _Client(PinoutExtraction(part_number="X", source_pages=[1, 2, 9],
                                      pins=[Pin(number="1", function="power_in")]))
    res = extract_pinout_table(pdf, client=client)
    assert res.pages_sent == res.sliced_pages == [22, 23]
    assert res.extraction.source_pages == [22, 23]
    assert "1 of the pin table's page numbers" in res.review_reasons[0]
    assert "excerpt of 2 pages" in client.prompt


def test_pinout_fallback_says_so(tmp_path):
    pdf = write_text_pdf(tmp_path / "x.pdf", FILLER * 2)
    reply = PinoutExtraction(part_number="X", source_pages=[6])
    res = extract_pinout_table(pdf, client=_Client(reply))
    assert res.sliced_pages is None
    assert res.extraction.source_pages == [29]
    assert "no pinout heading" in res.review_reasons[0]


# --- the pinout section ----------------------------------------------------------------


@pytest.mark.parametrize("title", [
    "Pin descriptions", "Pinouts and pin descriptions", "Pin definitions", "Pin assignments",
    "Pin configurations", "Pins and ball functions" , "Pin and ball descriptions",
    "Terminal Configuration and Functions", "Connection Diagrams", "Signal descriptions",
    "Pin Connections"])
def test_heading_is_found_as_vendors_write_it(tmp_path, title):
    pdf = write_text_pdf(tmp_path / "x.pdf", FILLER, [
        ("Features", 0), (f"4 {title}", 8), ("Electrical characteristics", 10)])
    assert find_pinout_pages(pdf) == [8, 9]


def test_sub_bookmarks_do_not_cut_the_section_short(tmp_path):
    """ST: one bookmark per package figure, then the pin table, which is last."""
    pdf = write_text_pdf(tmp_path / "x.pdf", FILLER, [
        ("Description", 0),
        ("Pinouts and pin description", 5, [("LQFP32 pinout", 5), ("UFQFPN32", 6),
                                            ("Alternate functions", 11)]),
        ("Memory mapping", 13)])
    assert find_pinout_pages(pdf) == list(range(5, 13))


def test_contents_page_is_not_the_pinout(tmp_path):
    contents = "\n".join(["Pin Configuration ........ 9"] + ["Section ........ 1"] * 6)
    pdf = write_text_pdf(tmp_path / "x.pdf", ["front", contents, *FILLER,
                                              "Pin Configuration\n1 VCC"])
    assert find_pinout_pages(pdf, follow_pages=1) == [22]


# --- the inspect view --------------------------------------------------------------------


def test_describe_shows_the_datasheet_page(tmp_path):
    """An old checkpoint counts the excerpt's pages; a new one the datasheet's."""
    part = tmp_path / "tier1" / "XY358"
    part.mkdir(parents=True)
    write_text_pdf(part / "datasheet.pdf", _ti_pages())
    (part / "meta.json").write_text(json.dumps({"part_number": "XY358"}))
    checkpoints = tmp_path / "extraction_checkpoints"
    checkpoints.mkdir()
    file = checkpoints / "XY358.extraction.json"
    old = {"extraction": {"part_number": "XY358", "source_page": 6}}

    file.write_text(json.dumps(old))
    summary = _describe_checkpoint(tmp_path, "XY358")["extraction_summary"]
    assert summary["source_page"] == 36
    assert inspect_checkpoint("XY358", corpus_root=tmp_path)["source_page_is_original"] is False

    file.write_text(json.dumps({**old, "pages_sent": [1, 6], "review_reasons": ["look"],
                                "variant": {"family": "SOIC"}}))
    summary = _describe_checkpoint(tmp_path, "XY358")["extraction_summary"]
    assert (summary["source_page"], summary["review_reasons"]) == (6, ["look"])
    assert summary["variant"] == {"family": "SOIC"}
    assert inspect_checkpoint("XY358", corpus_root=tmp_path)["source_page_is_original"] is True
