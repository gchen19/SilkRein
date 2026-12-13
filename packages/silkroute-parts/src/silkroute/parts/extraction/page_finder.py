"""Locate the pages of a datasheet that contain a target section.

Used by the cost-controlled extractor to feed only relevant pages to the
LLM. The naive front-N + back-M slice in :mod:`.pdf_slicer` works for TI's
template (mechanical drawings always at the back, pin config always at the
front) but breaks down on BGA datasheets where pin-assignment tables run
5–15 pages and often live in a "Package Files" appendix neither slice
catches.

Two heuristics here, in priority order:

  1. **PDF outline (bookmarks)** — walk the document outline tree, match
     entries against section-name patterns, and use the next entry as the
     page-range terminator. Free, deterministic, works whenever the
     publisher emitted bookmarks (TI / ADI / NXP usually do).
  2. **Per-page text search** — extract each page's text via pypdf, grep
     for marker phrases, keep matched page + next N pages. Free,
     deterministic, handles the no-bookmarks case.

Both return ``None`` when nothing matches — callers should chain into the
naive slice as a final fallback. See :func:`slice_for_pinout` in
:mod:`.pdf_slicer` for the wiring.

Pattern lists are deliberately permissive and case-insensitive — the
publisher's exact wording isn't standardized ("Pin Configuration",
"Ball Assignment", "Pinout Table", "Signal Description" all appear).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from pypdf import PdfReader
from pypdf.generic import Destination

# --- target section keyword tables ----------------------------------------


# Outline-title patterns for the pinout / pin-assignment section. Matched
# case-insensitively against ``entry.title``. Order is informational only
# (any match counts as a hit) — the page range comes from the outline's
# own structure, not the keyword.
PINOUT_OUTLINE_PATTERNS: tuple[str, ...] = (
    r"\bpin\s*-?\s*out\b",                  # "Pinout", "Pin-out"
    r"\bpin\s+description\b",
    r"\bpin\s+assignment\b",
    r"\bpin\s+configuration\b",
    r"\bpin\s+function\b",
    r"\bball\s*-?\s*out\b",                  # "Ballout", "Ball-out"
    r"\bball\s+assignment\b",
    r"\bball\s+description\b",
    r"\bsignal\s+description\b",
    r"\bsignal\s+name\b",
    r"\bpackage\s+files?\b",                # Xilinx-style appendix
    r"\bterminal\s+function\b",             # TI-style for some MCUs
)


# Text-search markers — phrases that appear in the body text of a page
# whose primary content is the pinout table. More restrictive than the
# outline list because per-page text matches generate noise (a line in
# "Features" that mentions "pin configuration" shouldn't trigger).
PINOUT_TEXT_MARKERS: tuple[str, ...] = (
    "Pin Description",
    "Pin Assignment",
    "Pin Configuration",
    "Pin Function",
    "Pinout Diagram",
    "Ball Out",
    "Ball Assignment",
    "Ball Description",
    "Signal Description",
    "Signal Name",
    "Terminal Function",
)


# How many pages after a text-search marker to keep. Pin-assignment tables
# routinely span multiple pages without re-printing the header on every
# continuation page — 10 covers most BGAs without ballooning token cost.
DEFAULT_TEXT_FOLLOW_PAGES = 10


# --- Typical-Application section (Phase 11a) -------------------------------


# Outline-title patterns for the "Typical Application" circuit + the design
# text around it. The component VALUES often live in a "Detailed Design
# Procedure" / "Application Information" section a few pages past the figure
# (e.g. TPS54331, MT3608), so we match those too — the outline's
# next-bookmark terminator keeps the range bounded.
APPLICATION_OUTLINE_PATTERNS: tuple[str, ...] = (
    r"\btypical\s+application\b",
    r"\bapplication\s+circuit\b",
    r"\bapplication\s+information\b",
    r"\bapplication\s+and\s+implementation\b",
    r"\bdetailed\s+design\s+procedure\b",
    r"\bdesign\s+procedure\b",
    r"\bdesign\s+example\b",
    r"\bsimplified\s+schematic\b",
)


# Text-search markers for the application figure / section. The first page
# of most TI/ST datasheets carries a "Typical Application" or "Simplified
# Schematic" thumbnail, which is exactly the figure we want.
APPLICATION_TEXT_MARKERS: tuple[str, ...] = (
    "Typical Application",
    "Application Circuit",
    "Application Information",
    "Application and Implementation",
    "Detailed Design Procedure",
    "Design Procedure",
    "Design Example",
    "Simplified Schematic",
    "Basic Application",
)


# Application figures + their value tables are compact (1–3 pages of figure,
# a few more of design text) — a smaller follow window than the pinout
# tables keeps token cost down while still catching the values section.
DEFAULT_APPLICATION_FOLLOW_PAGES = 4


# --- outline walker --------------------------------------------------------


@dataclass(frozen=True)
class _OutlineEntry:
    """One node in the (flattened) outline tree."""
    title: str
    page_index: int  # 0-indexed


def _flatten_outline(reader: PdfReader) -> list[_OutlineEntry]:
    """Walk the outline tree depth-first, yielding (title, page_index) pairs.

    The tree pypdf returns is a nested list of :class:`Destination` /
    sub-lists; we recurse so deeply-nested chapter > section > subsection
    titles all flatten to one ordered list. Entries whose destination
    doesn't resolve to a page (some PDFs have broken bookmarks) are
    skipped — they'd just be noise.
    """
    try:
        outline = reader.outline
    except Exception:
        # pypdf raises on malformed outlines; treat as "no outline".
        return []
    if not outline:
        return []

    entries: list[_OutlineEntry] = []

    def _walk(node):
        if isinstance(node, list):
            for child in node:
                _walk(child)
            return
        if not isinstance(node, Destination):
            return
        title = str(getattr(node, "title", "") or "")
        try:
            page_idx = reader.get_destination_page_number(node)
        except Exception:
            return
        if page_idx is None or page_idx < 0:
            return
        entries.append(_OutlineEntry(title=title, page_index=page_idx))

    _walk(outline)
    return entries


def find_section_ranges_from_outline(
    reader: PdfReader, patterns: Iterable[str],
) -> list[tuple[int, int]]:
    """Return (start, end) inclusive 0-indexed page ranges from the outline.

    For each outline entry whose title matches any of ``patterns``
    (case-insensitive regex), the range covers from that entry's page up
    to (the next outline entry's page - 1), or to the last page when no
    next entry exists. Overlapping ranges are NOT merged here — callers
    use :func:`merge_overlapping_ranges` if they need a deduped list.

    Returns ``[]`` when the outline is empty or no entries match.
    """
    flat = _flatten_outline(reader)
    if not flat:
        return []
    total_pages = len(reader.pages)
    # Build a sorted list of all outline start-pages so we know where the
    # next section begins. Use a set-then-sort to dedupe entries that
    # share a start page (some publishers have multiple bookmarks landing
    # on the same first page of a chapter).
    starts_sorted = sorted({e.page_index for e in flat})
    compiled = [re.compile(p, re.IGNORECASE) for p in patterns]

    ranges: list[tuple[int, int]] = []
    for entry in flat:
        if not any(pat.search(entry.title) for pat in compiled):
            continue
        start = entry.page_index
        # End = (the next outline start strictly after `start`) - 1, or
        # the last page if `start` is past every other entry.
        next_starts = [s for s in starts_sorted if s > start]
        end = (next_starts[0] - 1) if next_starts else (total_pages - 1)
        if end < start:
            end = start  # degenerate (zero-page section); keep at least one
        ranges.append((start, end))
    return ranges


# --- text-search heuristic -------------------------------------------------


def find_section_ranges_from_text(
    reader: PdfReader, markers: Iterable[str],
    *, follow_pages: int = DEFAULT_TEXT_FOLLOW_PAGES,
) -> list[tuple[int, int]]:
    """Return (start, end) ranges from per-page text marker search.

    For each page whose extracted text contains any ``marker`` substring
    (case-insensitive), the range covers that page through min(page +
    ``follow_pages``, last-page). Used when the outline heuristic returns
    nothing — text extraction is slower (~50–500 ms per datasheet) and
    can false-positive on incidental marker mentions in narrative text,
    so we don't use it preferentially.

    Returns ``[]`` when no markers match.
    """
    total_pages = len(reader.pages)
    markers_lower = [m.lower() for m in markers if m]
    if not markers_lower:
        return []

    ranges: list[tuple[int, int]] = []
    for i, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception:
            # Malformed page stream — skip silently.
            continue
        text_lower = text.lower()
        if not any(m in text_lower for m in markers_lower):
            continue
        end = min(i + follow_pages, total_pages - 1)
        ranges.append((i, end))
    return ranges


# --- range utilities -------------------------------------------------------


def merge_overlapping_ranges(
    ranges: Iterable[tuple[int, int]],
) -> list[tuple[int, int]]:
    """Merge overlapping/adjacent (start, end) inclusive ranges.

    Two ranges are merged when they overlap OR are adjacent (the second
    starts at or before ``first.end + 1``). Used to dedupe outline + text
    results before slicing — we don't want to include the same page
    twice via two different bookmarks.
    """
    sorted_ranges = sorted(ranges)
    if not sorted_ranges:
        return []
    merged = [sorted_ranges[0]]
    for start, end in sorted_ranges[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end + 1:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def ranges_to_page_indices(ranges: Iterable[tuple[int, int]]) -> list[int]:
    """Expand (start, end) inclusive ranges into a sorted unique page-index list."""
    out: set[int] = set()
    for start, end in ranges:
        for i in range(start, end + 1):
            out.add(i)
    return sorted(out)


# --- public composite API -------------------------------------------------


def find_pinout_pages(
    pdf_path: Path | str,
    *,
    follow_pages: int = DEFAULT_TEXT_FOLLOW_PAGES,
) -> Optional[list[int]]:
    """Return 0-indexed page numbers most likely to contain the pinout table.

    Three-tier resolution (cheapest first):

      1. Outline-based section-range matching. When the PDF has bookmarks
         and any title matches one of :data:`PINOUT_OUTLINE_PATTERNS`,
         return that section's pages via the next-bookmark terminator.
      2. Per-page text-marker search against
         :data:`PINOUT_TEXT_MARKERS`. Keeps each matched page + next
         ``follow_pages``.

    Returns ``None`` when both heuristics find nothing — callers should
    fall back to :func:`pdf_slicer.slice_datasheet` (naive front + back
    slice).

    Unparseable PDFs (encrypted, malformed) also yield ``None`` so the
    caller's fallback path still runs and we ship something to the
    extractor.
    """
    pdf_path = Path(pdf_path)
    try:
        reader = PdfReader(str(pdf_path))
    except Exception:
        return None

    outline_ranges = find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS)
    if outline_ranges:
        merged = merge_overlapping_ranges(outline_ranges)
        return ranges_to_page_indices(merged)

    text_ranges = find_section_ranges_from_text(
        reader, PINOUT_TEXT_MARKERS, follow_pages=follow_pages,
    )
    if text_ranges:
        merged = merge_overlapping_ranges(text_ranges)
        return ranges_to_page_indices(merged)

    return None


def find_application_pages(
    pdf_path: Path | str,
    *,
    follow_pages: int = DEFAULT_APPLICATION_FOLLOW_PAGES,
    include_front_page: bool = True,
) -> Optional[list[int]]:
    """Return 0-indexed pages likely to hold the Typical-Application circuit.

    Same three-tier idea as :func:`find_pinout_pages` but tuned for Phase
    11a: match :data:`APPLICATION_OUTLINE_PATTERNS` /
    :data:`APPLICATION_TEXT_MARKERS`, which also catch the "Detailed Design
    Procedure" / "Application Information" sections where component VALUES
    typically live (the figure itself is often value-light).

    ``include_front_page`` (default True) always unions page 0 into the
    result: nearly every TI/ST power datasheet prints a "Typical
    Application" / "Simplified Schematic" thumbnail on the first page, and
    it's the single most reliable source of the circuit topology.

    Returns ``None`` only when nothing matches AND ``include_front_page`` is
    False — callers fall back to :func:`pdf_slicer.slice_datasheet`. With
    the default front-page union, a readable PDF always yields at least
    ``[0]``.
    """
    pdf_path = Path(pdf_path)
    try:
        reader = PdfReader(str(pdf_path))
    except Exception:
        return None

    ranges: list[tuple[int, int]] = find_section_ranges_from_outline(
        reader, APPLICATION_OUTLINE_PATTERNS,
    )
    if not ranges:
        ranges = find_section_ranges_from_text(
            reader, APPLICATION_TEXT_MARKERS, follow_pages=follow_pages,
        )

    if include_front_page:
        # Front page is page index 0; give it a 1-page range so it merges
        # cleanly with any adjacent matched range.
        ranges = list(ranges) + [(0, 0)]

    if not ranges:
        return None
    merged = merge_overlapping_ranges(ranges)
    return ranges_to_page_indices(merged)


def pinout_page_summary(pdf_path: Path | str) -> dict:
    """Inspection helper — tells you which tier matched and what range it picked.

    Useful when debugging "why did the slicer pick those pages?". Returns
    keys: ``total_pages``, ``tier`` (``"outline" | "text" | "none"``),
    ``ranges`` (list of [start, end] pairs, 1-indexed for readability),
    ``page_count``, ``matched_titles`` (outline tier only),
    ``matched_pages`` (text tier only, with the first 80 chars of each
    match's text for sanity-checking).
    """
    pdf_path = Path(pdf_path)
    try:
        reader = PdfReader(str(pdf_path))
    except Exception as exc:
        return {"error": f"could not read {pdf_path}: {exc}"}
    total = len(reader.pages)

    # Tier 1: outline
    flat = _flatten_outline(reader)
    compiled = [re.compile(p, re.IGNORECASE) for p in PINOUT_OUTLINE_PATTERNS]
    matched_titles = [
        e.title for e in flat
        if any(pat.search(e.title) for pat in compiled)
    ]
    if matched_titles:
        ranges = find_section_ranges_from_outline(reader, PINOUT_OUTLINE_PATTERNS)
        merged = merge_overlapping_ranges(ranges)
        return {
            "total_pages": total,
            "tier": "outline",
            "ranges": [[s + 1, e + 1] for s, e in merged],  # 1-indexed display
            "page_count": sum(e - s + 1 for s, e in merged),
            "matched_titles": matched_titles,
        }

    # Tier 2: text
    text_ranges = find_section_ranges_from_text(reader, PINOUT_TEXT_MARKERS)
    if text_ranges:
        merged = merge_overlapping_ranges(text_ranges)
        matched_pages = []
        markers_lower = [m.lower() for m in PINOUT_TEXT_MARKERS]
        for s, _e in text_ranges:
            try:
                text = reader.pages[s].extract_text() or ""
                # Show the first marker hit's context.
                low = text.lower()
                for m in markers_lower:
                    if m in low:
                        idx = low.index(m)
                        snippet = text[max(0, idx - 20):idx + 60].replace("\n", " ")
                        matched_pages.append({"page": s + 1, "snippet": snippet})
                        break
            except Exception:
                matched_pages.append({"page": s + 1, "snippet": "(extract failed)"})
        return {
            "total_pages": total,
            "tier": "text",
            "ranges": [[s + 1, e + 1] for s, e in merged],
            "page_count": sum(e - s + 1 for s, e in merged),
            "matched_pages": matched_pages,
        }

    return {
        "total_pages": total,
        "tier": "none",
        "ranges": [],
        "page_count": 0,
    }


__all__ = [
    "DEFAULT_APPLICATION_FOLLOW_PAGES",
    "DEFAULT_TEXT_FOLLOW_PAGES",
    "APPLICATION_OUTLINE_PATTERNS",
    "APPLICATION_TEXT_MARKERS",
    "PINOUT_OUTLINE_PATTERNS",
    "PINOUT_TEXT_MARKERS",
    "find_application_pages",
    "find_pinout_pages",
    "find_section_ranges_from_outline",
    "find_section_ranges_from_text",
    "merge_overlapping_ranges",
    "pinout_page_summary",
    "ranges_to_page_indices",
]
