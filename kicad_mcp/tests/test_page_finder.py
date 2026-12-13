"""Tests for kicad_mcp.extraction.page_finder + slice_for_pinout integration.

All fixture PDFs are built in-memory with pypdf — no external datasheet
files needed. Two flavors:

  * **outline_pdf** — empty pages + a synthetic bookmark tree. Exercises
    the outline-walker tier.
  * **text_pdf** — pages with embedded text via reportlab. Exercises the
    text-marker tier.

reportlab is an optional dep — tests that need text-embedded pages skip
gracefully when it's missing.
"""
from __future__ import annotations

import io
from pathlib import Path

import pytest

pytest.importorskip("pypdf")  # optional dep — skip module cleanly if absent
from pypdf import PdfReader, PdfWriter

from kicad_mcp.extraction import pdf_slicer
from kicad_mcp.extraction.page_finder import (
    PINOUT_OUTLINE_PATTERNS, PINOUT_TEXT_MARKERS,
    find_pinout_pages, find_section_ranges_from_outline,
    find_section_ranges_from_text, merge_overlapping_ranges,
    pinout_page_summary, ranges_to_page_indices,
)


# --- helpers ---------------------------------------------------------------


def _make_outline_pdf(
    total_pages: int, bookmarks: list[tuple[str, int]], out_path: Path,
) -> Path:
    """Author an empty PDF with the given outline structure."""
    w = PdfWriter()
    for _ in range(total_pages):
        w.add_blank_page(width=400, height=400)
    for title, page_idx in bookmarks:
        w.add_outline_item(title, page_idx)
    out_path.write_bytes(b"")
    with out_path.open("wb") as f:
        w.write(f)
    return out_path


def _try_make_text_pdf(
    page_texts: list[str], out_path: Path,
) -> Path | None:
    """Author a PDF where each page contains the corresponding text string.

    Returns the path on success, None if reportlab isn't installed (tests
    that need this skip gracefully).
    """
    try:
        from reportlab.pdfgen import canvas
    except ImportError:
        return None
    c = canvas.Canvas(str(out_path), pagesize=(400, 400))
    for text in page_texts:
        c.setFont("Helvetica", 12)
        for i, line in enumerate(text.split("\n")):
            c.drawString(50, 350 - i * 14, line)
        c.showPage()
    c.save()
    return out_path


# --- range utility tests ---------------------------------------------------


def test_merge_overlapping_ranges_simple():
    assert merge_overlapping_ranges([(0, 5), (3, 8)]) == [(0, 8)]


def test_merge_overlapping_ranges_adjacent_merges():
    """Adjacent ranges (end+1 == next start) should merge — no orphan gaps."""
    assert merge_overlapping_ranges([(0, 4), (5, 9)]) == [(0, 9)]


def test_merge_overlapping_ranges_disjoint_kept():
    assert merge_overlapping_ranges([(0, 2), (5, 8)]) == [(0, 2), (5, 8)]


def test_merge_overlapping_ranges_empty_input():
    assert merge_overlapping_ranges([]) == []


def test_merge_overlapping_ranges_sorts_unsorted_input():
    assert merge_overlapping_ranges([(10, 12), (0, 2), (5, 7)]) == [
        (0, 2), (5, 7), (10, 12),
    ]


def test_ranges_to_page_indices_expands_and_dedupes():
    assert ranges_to_page_indices([(0, 2), (1, 3)]) == [0, 1, 2, 3]


def test_ranges_to_page_indices_empty():
    assert ranges_to_page_indices([]) == []


# --- outline-walker tests -------------------------------------------------


def test_outline_finds_pin_description_section(tmp_path: Path):
    """Classic TI-style outline: "Pin Description" matches and ends at the
    next bookmark (the Electrical Characteristics page)."""
    pdf = _make_outline_pdf(20, bookmarks=[
        ("Introduction", 0),
        ("Pin Description", 5),
        ("Electrical Characteristics", 10),
        ("Mechanical", 15),
    ], out_path=tmp_path / "ti.pdf")
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS)
    # Pin Description starts at page 5 (0-indexed); next bookmark is at 10.
    assert ranges == [(5, 9)]


def test_outline_finds_xilinx_style_package_files_appendix(tmp_path: Path):
    """Xilinx puts the pin table under "Package Files" at the end of the doc."""
    pdf = _make_outline_pdf(60, bookmarks=[
        ("Overview", 0),
        ("Functional Description", 3),
        ("Electrical Characteristics", 20),
        ("Package Files", 45),
    ], out_path=tmp_path / "xilinx.pdf")
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS)
    # Package Files (page 45) is the last bookmark, so it runs to the end (59).
    assert ranges == [(45, 59)]


def test_outline_case_insensitive_and_substring(tmp_path: Path):
    """A title like "4. Pinout" should still match (case-insensitive, embedded)."""
    pdf = _make_outline_pdf(10, bookmarks=[
        ("1. Introduction", 0),
        ("4. PINOUT", 4),
        ("5. Electrical", 7),
    ], out_path=tmp_path / "x.pdf")
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS)
    assert ranges == [(4, 6)]


def test_outline_no_match_returns_empty(tmp_path: Path):
    """No outline entry matches → empty list (caller falls back to text tier)."""
    pdf = _make_outline_pdf(10, bookmarks=[
        ("Introduction", 0),
        ("Features", 3),
        ("Ordering Information", 8),
    ], out_path=tmp_path / "nomatch.pdf")
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS)
    assert ranges == []


def test_outline_empty_returns_empty(tmp_path: Path):
    """A PDF with no bookmarks returns []."""
    w = PdfWriter()
    for _ in range(5):
        w.add_blank_page(width=400, height=400)
    pdf = tmp_path / "no-outline.pdf"
    with pdf.open("wb") as f:
        w.write(f)
    reader = PdfReader(str(pdf))
    assert find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS) == []


def test_outline_multiple_matches(tmp_path: Path):
    """A datasheet with both a Pinout section AND a separate Ball Assignment
    section gets BOTH ranges returned (caller can merge / pick)."""
    pdf = _make_outline_pdf(30, bookmarks=[
        ("Overview", 0),
        ("Pinout Diagram", 4),
        ("Electrical", 8),
        ("Ball Assignment", 20),
        ("Ordering", 27),
    ], out_path=tmp_path / "two-sections.pdf")
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS)
    assert ranges == [(4, 7), (20, 26)]


def test_outline_handles_subsection_nesting(tmp_path: Path):
    """Bookmarks with parent/child structure should flatten correctly so
    nested 'Pin Description' is found under a parent 'Functional Description'."""
    w = PdfWriter()
    for _ in range(20):
        w.add_blank_page(width=400, height=400)
    parent = w.add_outline_item("Functional Description", 2)
    w.add_outline_item("Pin Description", 5, parent=parent)
    w.add_outline_item("Block Diagram", 8, parent=parent)
    w.add_outline_item("Electrical", 12)
    pdf = tmp_path / "nested.pdf"
    with pdf.open("wb") as f:
        w.write(f)
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS)
    # Pin Description (page 5) — next bookmark in flattened order is Block
    # Diagram at page 8, so range is (5, 7).
    assert ranges == [(5, 7)]


# --- text-search tests ----------------------------------------------------


def test_text_search_finds_marker_phrase(tmp_path: Path):
    pdf = _try_make_text_pdf(
        [
            "Introduction\nThis is the introduction page.",
            "Features\nLow power consumption.",
            "Pin Description\nPin 1: VCC\nPin 2: GND",
            "More pin info continued.",
            "Electrical Characteristics\nVCC = 3.3V",
        ],
        tmp_path / "text.pdf",
    )
    if pdf is None:
        pytest.skip("reportlab not installed")
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_text(
        reader, PINOUT_TEXT_MARKERS, follow_pages=3,
    )
    # Pin Description on page 2; keep 2..2+3 (capped at last page = 4).
    assert ranges == [(2, 4)]


def test_text_search_no_marker_returns_empty(tmp_path: Path):
    pdf = _try_make_text_pdf(
        [
            "Introduction page",
            "Features page",
            "Ordering Information",
        ],
        tmp_path / "text-no-marker.pdf",
    )
    if pdf is None:
        pytest.skip("reportlab not installed")
    reader = PdfReader(str(pdf))
    assert find_section_ranges_from_text(reader, PINOUT_TEXT_MARKERS) == []


def test_text_search_follow_pages_capped_at_last(tmp_path: Path):
    """Marker on the second-to-last page; follow_pages=10 should clamp to last page."""
    pdf = _try_make_text_pdf(
        [
            "Page 1",
            "Page 2",
            "Page 3 with Pin Description marker",
            "Page 4",
        ],
        tmp_path / "clamp.pdf",
    )
    if pdf is None:
        pytest.skip("reportlab not installed")
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_text(
        reader, PINOUT_TEXT_MARKERS, follow_pages=10,
    )
    # Match on page index 2; cap at last page = 3.
    assert ranges == [(2, 3)]


def test_text_search_case_insensitive(tmp_path: Path):
    pdf = _try_make_text_pdf(
        [
            "intro",
            "PIN DESCRIPTION in ALL CAPS",
            "footer",
        ],
        tmp_path / "caps.pdf",
    )
    if pdf is None:
        pytest.skip("reportlab not installed")
    reader = PdfReader(str(pdf))
    ranges = find_section_ranges_from_text(
        reader, PINOUT_TEXT_MARKERS, follow_pages=1,
    )
    assert ranges == [(1, 2)]


# --- find_pinout_pages composite tests ------------------------------------


def test_find_pinout_pages_prefers_outline_over_text(tmp_path: Path):
    """When BOTH heuristics could fire, outline wins (cheaper + more precise)."""
    pdf = _try_make_text_pdf(
        [
            "Intro page with Pin Description mentioned in features list",
            "Page 2",
            "Page 3",
            "Page 4",
            "Page 5 — actual pin description starts here",
            "Page 6",
        ],
        tmp_path / "both.pdf",
    )
    if pdf is None:
        pytest.skip("reportlab not installed")
    # Add an outline pointing at page 4 (0-indexed) for "Pin Description".
    reader = PdfReader(str(pdf))
    w = PdfWriter()
    for p in reader.pages:
        w.add_page(p)
    w.add_outline_item("Pin Description", 4)
    w.add_outline_item("End", 5)
    out = tmp_path / "both-with-outline.pdf"
    with out.open("wb") as f:
        w.write(f)

    pages = find_pinout_pages(out)
    # Outline tier wins → pages 4..(5-1) = [4]. Text tier would have
    # matched page 0 with follow-pages stretching far further.
    assert pages == [4]


def test_find_pinout_pages_falls_through_to_text(tmp_path: Path):
    """No outline match → text-search tier is consulted."""
    pdf = _try_make_text_pdf(
        [
            "Intro",
            "Pin Configuration on this page",
            "Continued",
        ],
        tmp_path / "fallthrough.pdf",
    )
    if pdf is None:
        pytest.skip("reportlab not installed")
    pages = find_pinout_pages(pdf)
    assert pages is not None
    assert 1 in pages


def test_find_pinout_pages_returns_none_when_nothing_matches(tmp_path: Path):
    """No outline + no text-marker → None (caller falls back to naive slice)."""
    w = PdfWriter()
    for _ in range(5):
        w.add_blank_page(width=400, height=400)
    pdf = tmp_path / "empty.pdf"
    with pdf.open("wb") as f:
        w.write(f)
    # Blank pages have no extractable text → text tier returns nothing too.
    assert find_pinout_pages(pdf) is None


def test_find_pinout_pages_handles_unparseable_pdf(tmp_path: Path):
    pdf = tmp_path / "garbage.pdf"
    pdf.write_bytes(b"this is not a pdf")
    assert find_pinout_pages(pdf) is None


def test_pinout_page_summary_reports_outline_tier(tmp_path: Path):
    pdf = _make_outline_pdf(20, bookmarks=[
        ("Intro", 0),
        ("Pin Description", 5),
        ("End", 10),
    ], out_path=tmp_path / "summary.pdf")
    summary = pinout_page_summary(pdf)
    assert summary["tier"] == "outline"
    assert summary["ranges"] == [[6, 10]]  # 1-indexed display
    assert summary["page_count"] == 5
    assert "Pin Description" in summary["matched_titles"]


# --- slice_for_pinout integration -----------------------------------------


def test_slice_for_pinout_uses_outline_pages(tmp_path: Path):
    """When the outline finds the pinout section, the sliced PDF should
    only contain those pages — not the naive front+back default."""
    pdf = _make_outline_pdf(30, bookmarks=[
        ("Intro", 0),
        ("Pin Description", 5),
        ("End", 8),
    ], out_path=tmp_path / "for-slice.pdf")
    sliced_bytes = pdf_slicer.slice_for_pinout(pdf)
    sliced = PdfReader(io.BytesIO(sliced_bytes))
    # Pin Description range = pages 5..7 (3 pages).
    assert len(sliced.pages) == 3


def test_slice_for_pinout_falls_back_to_naive_when_nothing_matches(tmp_path: Path):
    """No outline, no text markers → degrade to naive front+back slice."""
    w = PdfWriter()
    for _ in range(25):
        w.add_blank_page(width=400, height=400)
    pdf = tmp_path / "naive-fallback.pdf"
    with pdf.open("wb") as f:
        w.write(f)
    sliced_bytes = pdf_slicer.slice_for_pinout(
        pdf, front_pages=3, back_pages=5,
    )
    sliced = PdfReader(io.BytesIO(sliced_bytes))
    # 3 front + 5 back = 8 pages.
    assert len(sliced.pages) == 8


def test_slice_for_pinout_writes_out_path(tmp_path: Path):
    pdf = _make_outline_pdf(15, bookmarks=[
        ("Pin Description", 3),
        ("End", 7),
    ], out_path=tmp_path / "src.pdf")
    out = tmp_path / "out.pdf"
    pdf_slicer.slice_for_pinout(pdf, out_path=out)
    assert out.is_file()
    sliced = PdfReader(str(out))
    assert len(sliced.pages) == 4  # pages 3..6 inclusive
