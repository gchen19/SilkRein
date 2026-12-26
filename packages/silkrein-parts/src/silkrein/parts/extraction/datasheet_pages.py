"""Which datasheet pages a pass is sent, and their original page numbers (#576).

The model reads an excerpt, so the page it names is a page of the excerpt. Every
pass that slices a datasheet keeps the list of original pages it sent and turns
those numbers back with :meth:`SentPages.original`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkrein.parts.extraction.page_finder import (
    MAX_PINOUT_PAGES,
    find_package_pages,
    find_pinout_pages,
)
from silkrein.parts.extraction.pdf_slicer import (
    DEFAULT_FRONT_PAGES,
    naive_page_indices,
    slice_to_pages,
)
from silkrein.parts.extraction.pdf_text import PdfText
from silkrein.parts.extraction.variant import Variant, resolve_variant


@dataclass(frozen=True)
class SentPages:
    """The bytes sent and where each of their pages came from.

    ``pages`` holds the 1-indexed original page of each page sent, or None when
    the file could not be read here and was sent whole."""
    data: bytes
    pages: list[int] | None
    total: int = 0
    variant: Variant | None = None
    reasons: list[str] = field(default_factory=list)

    def original(self, page: int | None) -> int | None:
        """The original page for page ``page`` of what was sent; None if there is none."""
        if page is None or self.pages is None:
            return page
        return self.pages[page - 1] if 1 <= page <= len(self.pages) else None

    def note(self) -> str:
        """What the prompt says about the attached file."""
        if self.pages is None or len(self.pages) == self.total:
            return ""
        return (f"\n\nThe attached PDF is an excerpt of {len(self.pages)} pages. Report page "
                "numbers as positions in this file (its first page is 1), not the numbers "
                "printed on the pages.")


def load_datasheet_pages(
    pdf_path: Path | str, *, slice_pdf: bool = True, front_pages: int = 5,
    back_pages: int = 12, part_number: str | None = None,
) -> SentPages:
    """The pages the footprint pass and its check pass read.

    A document short enough for the front + back slice is sent whole. A longer one
    is cut to the package drawings of ``part_number``, its order table and pinout;
    when those cannot be found, to the front + back slice, with a reason."""
    pdf_path = Path(pdf_path)
    text = PdfText(pdf_path)
    if text.total == 0:
        return SentPages(pdf_path.read_bytes(), None)
    variant = resolve_variant(pdf_path, part_number, text=text)
    everything = list(range(1, text.total + 1))
    if not slice_pdf or text.total <= front_pages + back_pages:
        # the drawings are all there, and which one is the part's can still be unknown
        whole = (find_package_pages(pdf_path, None, part_number=part_number, text=text)
                 if part_number and variant is None else None)
        unsure = [r for r in (whole.reasons if whole else []) if f"which one {part_number} is" in r]
        return SentPages(pdf_path.read_bytes(), everything, text.total, variant, unsure)
    found = find_package_pages(pdf_path, variant, part_number=part_number, text=text)
    if found is not None:
        keep, reasons = found.pages, found.reasons
    else:
        pinout = find_pinout_pages(pdf_path, follow_pages=1) or []
        keep = sorted({*naive_page_indices(text.total, front_pages, back_pages),
                       *pinout[:MAX_PINOUT_PAGES]})
        why = "has no text layer" if not text.has_text() else "has no package drawing heading"
        reasons = [(f"the datasheet {why}, so the first {front_pages} and last {back_pages} "
                   f"of its {text.total} pages were sent, with the pinout if it was found; "
                   "the drawing may be on another page")]
    return SentPages(slice_to_pages(pdf_path, keep), [i + 1 for i in keep], text.total,
                     variant, list(reasons))


def checkpoint_source_page(payload: dict[str, Any], pdf_path: Path | str | None
                           ) -> int | None:
    """The datasheet page a saved extraction's dimensions came from.

    A checkpoint written before #576 has no ``pages_sent``: its ``source_page``
    counts the pages of the front + back slice, which only equals the datasheet's
    own number for the first five. It is converted when the PDF is at hand and can
    be read, and is None when not."""
    page = (payload.get("extraction") or {}).get("source_page")
    if page is None or payload.get("pages_sent"):
        return page
    if page <= DEFAULT_FRONT_PAGES:
        return page
    try:
        total = PdfText(pdf_path).total if pdf_path else 0
    except ImportError:         # a saved extraction is usable without the extract extra
        return None
    keep = naive_page_indices(total)
    return keep[page - 1] + 1 if page <= len(keep) else None


__all__ = ["SentPages", "checkpoint_source_page", "load_datasheet_pages"]
