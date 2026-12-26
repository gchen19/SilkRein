"""PDF slicing for cost-controlled extraction.

A full TI / ST / ON Semi datasheet is typically 30-70 pages with the mechanical
drawing on 1-2 of them — usually in section 10 ("Mechanical, Packaging, and
Orderable Information") at the very end. The pin configuration table is
typically in section 4 near the start.

For the Phase 10b extractor, sending the entire PDF costs ~10x the necessary
input tokens because Claude's vision system has to tokenize every page,
including dozens of pages of electrical characteristics graphs that have
nothing to do with the footprint.

This module slices each PDF to (a) the first N pages (pin config + features)
and (b) the last M pages (mechanical drawings + packaging). The defaults
match TI's standard datasheet template; override per-part via the
``front_pages`` / ``back_pages`` kwargs when a datasheet violates the
convention.
"""
from __future__ import annotations

import io
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:       # the ``extract`` extra; the server starts without it
    from collections.abc import Iterable

    from pypdf import PdfReader

DEFAULT_FRONT_PAGES = 5
DEFAULT_BACK_PAGES = 12


def naive_page_indices(total_pages: int, front_pages: int = DEFAULT_FRONT_PAGES,
                       back_pages: int = DEFAULT_BACK_PAGES) -> list[int]:
    """0-indexed pages of the front + back slice; every page of a short document."""
    if total_pages <= front_pages + back_pages:
        return list(range(total_pages))
    return [*range(front_pages), *range(total_pages - back_pages, total_pages)]


def _pages_as_pdf(reader: PdfReader, indices: Iterable[int]) -> bytes:
    """The given pages as a PDF of their own, without their links.

    pypdf re-targets links on write and raises on some (ESP32-S3-WROOM-1, #680),
    and a link to a page that was left out leads nowhere."""
    from pypdf import PdfWriter
    writer = PdfWriter()
    for idx in indices:
        writer.add_page(reader.pages[idx], excluded_keys=["/Annots"])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def slice_datasheet(
    pdf_path: Path | str,
    *,
    front_pages: int = DEFAULT_FRONT_PAGES,
    back_pages: int = DEFAULT_BACK_PAGES,
    out_path: Optional[Path | str] = None,
) -> bytes:
    """Return the bytes of a sliced PDF containing only the relevant pages.

    Keeps the first ``front_pages`` (pin config, features, description) and
    the last ``back_pages`` (mechanical drawings, packaging info). If the
    PDF is shorter than ``front_pages + back_pages``, returns the whole
    document unchanged.

    When ``out_path`` is given, also writes the sliced PDF to disk for
    inspection / caching. The returned ``bytes`` are always the in-memory
    sliced PDF — the disk write is a side effect.
    """
    from pypdf import PdfReader
    pdf_path = Path(pdf_path)
    try:
        reader = PdfReader(str(pdf_path))
        total_pages = len(reader.pages)
    except Exception:
        # Unparseable PDF (test fixtures with synthetic %PDF headers,
        # encrypted files we can't read, etc.). Fall back to the original
        # bytes — the extractor and Claude's vision system can decide what
        # to do with them.
        return pdf_path.read_bytes()

    keep_indices = naive_page_indices(total_pages, front_pages, back_pages)

    sliced_bytes = _pages_as_pdf(reader, keep_indices)

    if out_path is not None:
        Path(out_path).write_bytes(sliced_bytes)

    return sliced_bytes


def slice_to_pages(
    pdf_path: Path | str,
    page_indices: list[int],
    *,
    out_path: Optional[Path | str] = None,
) -> bytes:
    """Slice a PDF to an explicit list of 0-indexed page indices.

    Used by :func:`slice_for_pinout` and any caller that's already located
    the target pages via :mod:`.page_finder`. Indices out of bounds are
    silently dropped; an empty list returns the original PDF bytes
    unchanged (the extractor / Claude can still try to make sense of
    the whole document rather than ship zero pages).
    """
    from pypdf import PdfReader
    pdf_path = Path(pdf_path)
    try:
        reader = PdfReader(str(pdf_path))
    except Exception:
        return pdf_path.read_bytes()

    total_pages = len(reader.pages)
    valid = sorted({i for i in page_indices if 0 <= i < total_pages})
    if not valid:
        return pdf_path.read_bytes()

    sliced_bytes = _pages_as_pdf(reader, valid)

    if out_path is not None:
        Path(out_path).write_bytes(sliced_bytes)

    return sliced_bytes


def slice_for_pinout(
    pdf_path: Path | str,
    *,
    front_pages: int = DEFAULT_FRONT_PAGES,
    back_pages: int = DEFAULT_BACK_PAGES,
    out_path: Optional[Path | str] = None,
) -> bytes:
    """Slice a PDF to the pages most likely to contain a pinout table.

    Three-tier resolution via :func:`page_finder.find_pinout_pages` (PDF
    outline → text-marker search). Falls back to :func:`slice_datasheet`
    (naive front-N + back-M) when both heuristics miss — so we always
    ship *some* pages to the LLM rather than returning nothing.

    Use this in preference to :func:`slice_datasheet` for BGA / large-MCU
    parts where pin tables span 5–15 pages and may live outside the
    naive front/back windows. For TI / ST / ON-Semi small parts where
    the table is in the first 5 pages, the outline tier still hits and
    just returns those pages — no regression.
    """
    from silkrein.parts.extraction.page_finder import find_pinout_pages

    pages = find_pinout_pages(pdf_path)
    if pages is None:
        # Neither heuristic matched — naive front/back slice covers TI's
        # template and small-part datasheets where the pin table is in
        # the first few pages.
        return slice_datasheet(
            pdf_path, front_pages=front_pages, back_pages=back_pages,
            out_path=out_path,
        )
    return slice_to_pages(pdf_path, pages, out_path=out_path)


def slice_summary(pdf_path: Path | str, *,
                  front_pages: int = DEFAULT_FRONT_PAGES,
                  back_pages: int = DEFAULT_BACK_PAGES) -> dict:
    """Inspection helper: report what would be sliced without actually doing it."""
    from pypdf import PdfReader
    pdf_path = Path(pdf_path)
    reader = PdfReader(str(pdf_path))
    total = len(reader.pages)
    original_bytes = pdf_path.stat().st_size
    if total <= front_pages + back_pages:
        kept = total
        kept_ranges = [(1, total)]
    else:
        kept = front_pages + back_pages
        kept_ranges = [
            (1, front_pages),
            (total - back_pages + 1, total),
        ]
    return {
        "total_pages": total,
        "kept_pages": kept,
        "kept_ranges": kept_ranges,
        "original_bytes": original_bytes,
        "estimated_token_reduction": (
            None if total == 0 else round(1 - kept / total, 2)
        ),
    }
