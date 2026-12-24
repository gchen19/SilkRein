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
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Iterable, Optional

from silkrein.parts.extraction.pdf_text import PdfText, looks_like_contents
from silkrein.parts.extraction.variant import Variant
from silkrein.parts.package_family import (
    family_classes,
    find_packages,
    plain,
    same_family,
)

if TYPE_CHECKING:       # the ``extract`` extra; the server starts without it
    from pypdf import PdfReader

# --- target section keyword tables ----------------------------------------


# Outline-title patterns for the pinout / pin-assignment section. Matched
# case-insensitively against ``entry.title``. Order is informational only
# (any match counts as a hit) — the page range comes from the outline's
# own structure, not the keyword.
# #576: headings are as often plural ("Pin descriptions", "Pinouts and pin
# descriptions") as not, and a trailing \b after the singular missed every one.
PINOUT_OUTLINE_PATTERNS: tuple[str, ...] = (
    r"\bpin\s*-?\s*outs?\b",                # "Pinout", "Pin-out", "Pinouts"
    r"\bpins?\s+(and\s+ball\s+)?(descriptions?|definitions?|assignments?|functions?)\b",
    r"\bpins?\s+(configurations?|connections?|names?|list|table)\b",
    r"\bball\s*-?\s*outs?\b",               # "Ballout", "Ball-out"
    r"\bball\s+(assignments?|descriptions?|definitions?|functions?|maps?)\b",
    r"\bsignals?\s+(descriptions?|names?|definitions?)\b",
    r"\bconnection\s+diagrams?\b",          # National, Analog Devices
    r"\bpackage\s+files?\b",                # Xilinx-style appendix
    r"\bterminals?\s+(functions?|configurations?|assignments?|descriptions?)\b",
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
    "Terminal Configuration",
    "Pin Definition",
    "Pin Connection",
    "Connection Diagram",
    "Pin and Ball",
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
    level: int = 0   # 0 = chapter, 1 = its sections, ...


def _flatten_outline(reader: PdfReader) -> list[_OutlineEntry]:
    """Walk the outline tree depth-first, yielding (title, page_index) pairs.

    The tree pypdf returns is a nested list of :class:`Destination` /
    sub-lists; we recurse so deeply-nested chapter > section > subsection
    titles all flatten to one ordered list. Entries whose destination
    doesn't resolve to a page (some PDFs have broken bookmarks) are
    skipped — they'd just be noise.
    """
    from pypdf.generic import Destination
    try:
        outline = reader.outline
    except Exception:
        # pypdf raises on malformed outlines; treat as "no outline".
        return []
    if not outline:
        return []

    entries: list[_OutlineEntry] = []

    def _walk(node, level):
        if isinstance(node, list):
            for child in node:
                _walk(child, level + 1)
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
        entries.append(_OutlineEntry(title=title, page_index=page_idx, level=level))

    _walk(outline, -1)
    return entries


def find_section_ranges_from_outline(
    reader: PdfReader, patterns: Iterable[str], *, whole_sections: bool = False,
) -> list[tuple[int, int]]:
    """Return (start, end) inclusive 0-indexed page ranges from the outline.

    For each outline entry whose title matches any of ``patterns``
    (case-insensitive regex), the range covers from that entry's page up
    to (the next outline entry's page - 1), or to the last page when no
    next entry exists. Overlapping ranges are NOT merged here — callers
    use :func:`merge_overlapping_ranges` if they need a deduped list.

    ``whole_sections`` ends a section at the next entry of the same or a higher
    level, so its own sub-bookmarks do not cut it short (#576: a pin chapter
    with one bookmark per package figure lost its pin table, which comes last).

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
    for at, entry in enumerate(flat):
        if not any(pat.search(entry.title) for pat in compiled):
            continue
        start = entry.page_index
        if whole_sections:
            after = (e.page_index for e in flat[at + 1:]
                     if e.level <= entry.level and e.page_index >= start)
            ranges.append((start, max(start, next(after, total_pages) - 1)))
            continue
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
        if looks_like_contents(text):
            continue            # it names every section and holds none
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
    from pypdf import PdfReader
    pdf_path = Path(pdf_path)
    try:
        reader = PdfReader(str(pdf_path))
    except Exception:
        return None

    outline_ranges = find_section_ranges_from_outline(
        reader, PINOUT_OUTLINE_PATTERNS, whole_sections=True)
    if outline_ranges:
        merged = merge_overlapping_ranges(outline_ranges)
        return _with_continued_tables(reader, ranges_to_page_indices(merged))

    text_ranges = find_section_ranges_from_text(
        reader, PINOUT_TEXT_MARKERS, follow_pages=follow_pages,
    )
    if text_ranges:
        merged = merge_overlapping_ranges(text_ranges)
        return _with_continued_tables(reader, ranges_to_page_indices(merged))

    return None


def _with_continued_tables(reader: PdfReader, pages: list[int]) -> list[int]:
    """``pages`` and the pages a pin table runs on to (#680).

    The next section often starts halfway down the table's last page, so the
    bookmarks end the pin section one page early."""
    out = set(pages)
    for start in pages:
        at = start + 1
        while at not in out and at < len(reader.pages):
            try:
                text = reader.pages[at].extract_text() or ""
            except Exception:       # a malformed page ends the table
                break
            if not _PINS_CONTINUED.search(text):
                break
            out.add(at)
            at += 1
    return sorted(out)


# --- package drawings (#576) ------------------------------------------------

#: Most pages of one kind sent to the footprint pass; a page costs 2-3k tokens.
MAX_DRAWING_PAGES = 12
MAX_UNKNOWN_VARIANT_PAGES = 24
MAX_PINOUT_PAGES = 16

_LAND_HEADING = re.compile(
    r"EXAMPLE BOARD LAYOUT|LAND PATTERN|LANDING PATTERN|SOLDER(ING)? FOOTPRINT|MOUNTING FOOTPRINT"
    r"|(RECOMMENDED|SUGGESTED|TYPICAL)\s+(\w+\s+){0,3}(FOOTPRINT|LAYOUT|LANDS?|PADS?|LAND)\b"
    r"|SOLDER(ING)? PAD (LAYOUT|DIMENSIONS)|REFLOW SOLDERING")
_OUTLINE_HEADING = re.compile(
    r"PACKAGE OUTLINES?|OUTLINE DIMENSIONS|(PACKAGE|PHYSICAL|MECHANICAL|CASE) DIMENSIONS"
    r"|PACKAGE (MECHANICAL|DRAWINGS?)|MECHANICAL (DRAWINGS?|CASE OUTLINE)|\bCASE OUTLINE")
# Also the title of a chapter or a table without a drawing, so not enough alone.
_LOOSE_HEADING = re.compile(
    r"PACKAG(E|ING) (INFORMATION|DESCRIPTIONS?)|MECHANICAL DATA|\bOUTLINE\b")
_DRAWING_WORDS = re.compile(
    r"SEATING PLANE|\bBSC\b|DIMENSION LIMITS|DIMENSIONS? (ARE )?IN\b|MILLIMET(ER|RE)S?\b"
    r"|LINEAR DIMENSIONS|COPLANARITY|GAUGE PLANE")
_ORDER_HEADING = re.compile(
    r"PACKAGE OPTION ADDENDUM|ORDER(ING|ABLE)?\s+(INFORMATION|GUIDE|CODES?|OPTIONS?)")
_NOT_A_DRAWING = re.compile(r"TAPE AND REEL (INFORMATION|BOX)|PACKAGE MATERIALS INFORMATION"
                            r"|EXAMPLE STENCIL DESIGN|PACKAGE OPTION ADDENDUM")
# TI's drawing number, "D0008A": package code, four-digit lead count, revision.
_TI_DRAWING = re.compile(r"(?<![A-Z0-9])([A-Z]{1,3})(\d{4})[A-Z](?![A-Z0-9])")
# pypdf runs it into the word before it: "1 mm max heightRGW0020A" (#680).
_GLUED_DRAWING = re.compile(r"(?<=[a-z])(?=[A-Z]{1,3}\d{4}[A-Z](?![A-Za-z0-9]))")
# "Table 4-1. Pin Functions (continued)"
_PINS_CONTINUED = re.compile(
    r"^.{0,30}\b(pins?|balls?|terminals?|signals?)\b.{0,40}\(\s*cont(inued|['\u2019]?d|\.)?\s*\)",
    re.IGNORECASE | re.MULTILINE)
# "Table 7. STM32F40xxx pin and ball definitions", "Table 6. ... used in the pinout table"
_PIN_TABLE = re.compile(
    r"^\s*table\b.{0,60}\b((pins?|balls?|terminals?|signals?)\b.{0,30}"
    r"\b(definitions?|descriptions?|functions?|assignments?|attributes|list)\b|pin\s?out table)",
    re.IGNORECASE | re.MULTILINE)
_MAX_HEADING_CHARS = 110


@dataclass
class PackagePages:
    """The pages the footprint pass needs, 0-indexed, and why some may be missing."""
    pages: list[int] = field(default_factory=list)
    land_pattern: list[int] = field(default_factory=list)
    outline: list[int] = field(default_factory=list)
    pinout: list[int] = field(default_factory=list)
    ordering: list[int] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def _headings(text: str) -> list[str]:
    return [ln for ln in plain(text).splitlines() if ln.strip() and len(ln) <= _MAX_HEADING_CHARS]


def _drawing_kinds(text: str) -> set[str]:
    """``land`` and / or ``outline`` when the page shows a package drawing."""
    lines = _headings(text)
    if any(_NOT_A_DRAWING.search(ln) for ln in lines):
        return set()
    drawn = bool(_DRAWING_WORDS.search(plain(text)))
    kinds = set()
    if any(_LAND_HEADING.search(ln) for ln in lines):
        kinds.add("land")
    if any(_OUTLINE_HEADING.search(ln) for ln in lines):
        kinds.add("outline")
    if kinds:
        return kinds
    named = [ln for ln in lines if find_packages(ln)]
    if any(_LOOSE_HEADING.search(ln) for ln in (lines if drawn else named)):
        return {"outline"}
    # Microchip titles the page with the package itself
    if drawn and any(p.pins for ln in named for p in find_packages(ln)):
        return {"outline"}
    return set()


def _names_code(text: str, variant: Variant) -> bool:
    """Whether the page carries the variant's own drawing or package code."""
    code = re.escape(variant.code)
    if re.search(r"\d", variant.code):              # ADI RM-8, onsemi 751A, Atmel 32A
        return bool(re.search(rf"(?<![A-Z0-9-]){code}(?![A-Z0-9])", text))
    pins = variant.pins or r"\d+"
    return bool(
        re.search(rf"(?<![A-Z0-9]){code}0*{pins}[A-Z]?(?![A-Z0-9])", text)      # D0008A
        or re.search(rf"(?<![A-Z0-9]){code}\s*\(\s*[RSX]-[A-Z]+-[A-Z]*{pins}\s*\)", text)
        or re.search(rf"\(\s*{code}\s*\)", text))                               # (SN)


def _identity(text: str, variant: Variant) -> int:
    """How sure it is that a drawing page shows ``variant``: 3 by its code, 2 by
    family and lead count, 1 by family alone, 0 when it shows something else."""
    page = plain(_GLUED_DRAWING.sub(" ", text))
    if variant.code and _names_code(page, variant):
        return 3
    drawings = {m.group(1) for m in _TI_DRAWING.finditer(page)}
    if drawings and re.fullmatch(r"[A-Z]{1,3}", variant.code):
        return 0
    found = [p for ln in page.splitlines() for p in find_packages(ln)
             if same_family(p.family, variant.family, variant.pins)]
    if not found:
        return 0
    if variant.pins is None:
        return 1
    if any(p.pins == variant.pins for p in found):
        return 2
    return 1 if all(p.pins is None for p in found) else 0


def _package_on(text: str) -> tuple[frozenset[str], int | None] | None:
    named = Counter((family_classes(p.family), p.pins)
                    for ln in plain(text).splitlines() for p in find_packages(ln))
    return named.most_common(1)[0][0] if named else None


def _drawings_of(texts: list[str], kinds: dict[int, set[str]],
                 variant: Variant) -> dict[int, set[str]]:
    """The drawing pages that show ``variant``, with the page a drawing runs on to."""
    scores = {i: _identity(texts[i], variant) for i in kinds}
    best = max(scores.values(), default=0)
    if best == 0:
        return {}
    keep = {i: kinds[i] for i, score in scores.items() if score >= min(best, 2)}
    if not any("land" in k for k in keep.values()):
        # the land pattern may be on the next page, which need not repeat the name
        for i in sorted(keep):
            follows = i + 1
            if (follows < len(texts) and follows not in keep and texts[follows].strip()
                    and _package_on(texts[follows]) is None
                    and (follows in kinds or _DRAWING_WORDS.search(plain(texts[follows])))):
                keep[follows] = kinds.get(follows, {"outline"})
    return keep


def _most_useful_pinout(pinout: list[int], texts: list[str], variant: Variant | None,
                        cap: int) -> list[int]:
    """At most ``cap`` pinout pages: the pin tables and this package's own pinout
    first, then the rest, and the pinouts of other packages last (#680).

    A microcontroller's pin chapter opens with one pinout for each package, and the
    first pages alone lost half of the table behind them."""
    def rank(page: int) -> tuple[int, int]:
        text = texts[page]
        if _PIN_TABLE.search(text) or _PINS_CONTINUED.search(text):
            return 0, page
        if variant is None or _package_on(text) is None:
            return 1, page
        return (0 if _identity(text, variant) >= 2 else 2), page
    return sorted(sorted(pinout, key=rank)[:cap])


def find_package_pages(
    pdf_path: Path | str, variant: Variant | None = None, *,
    part_number: str | None = None, text: PdfText | None = None,
) -> PackagePages | None:
    """The land pattern and outline of ``variant``, plus pinout and order table.

    Without a variant every package drawing is returned, with a reason when they
    show more than one package. None when no drawing page can be found (a scan, or
    headings this does not know): the caller sends its front + back slice then."""
    text = text or PdfText(pdf_path)
    texts = [text.plain(i) for i in range(text.total)]
    kinds = {i: found for i in range(1 if text.total > 1 else 0, text.total)
             if not looks_like_contents(texts[i]) and (found := _drawing_kinds(texts[i]))}
    if not kinds:
        return None
    out = PackagePages()
    cap = MAX_DRAWING_PAGES
    chosen = _drawings_of(texts, kinds, variant) if variant else {}
    if not chosen:
        cap, chosen = MAX_UNKNOWN_VARIANT_PAGES, kinds
        packages = {p for i in kinds if (p := _package_on(texts[i]))}
        if variant:
            out.reasons.append(
                f"no drawing page names {variant.label()}; sent every package drawing")
        elif part_number and len(packages) > 1:
            out.reasons.append(
                "the datasheet draws several packages and its text does not say "
                f"which one {part_number} is; sent every package drawing")
    if variant and not any("land" in chosen[i] and _identity(texts[i], variant) for i in chosen):
        # #680: TI's older drawings are line art without a text layer, so the
        # wanted one can be on a page that says nothing. Those pages come first.
        silent = [i for i in range(1, text.total) if not texts[i].strip()]
        if silent:
            out.reasons.append(
                f"no land pattern page names {variant.label()}; also sent the {len(silent)} "
                "page(s) without readable text, one of which may show it")
            chosen = {**{i: {"land", "outline"} for i in silent}, **chosen}
    ranked = sorted(chosen, key=lambda i: ("land" not in chosen[i], bool(texts[i].strip()), i))
    if len(ranked) > cap:
        out.reasons.append(f"{len(ranked)} package drawing pages found; sent {cap}")
        ranked = ranked[:cap]
    out.land_pattern = sorted(i for i in ranked if "land" in chosen[i])
    out.outline = sorted(i for i in ranked if "outline" in chosen[i])
    if variant:
        out.ordering = [variant.page - 1]
    else:
        out.ordering = [i for i in range(text.total) if not looks_like_contents(texts[i])
                        and any(_ORDER_HEADING.search(ln) for ln in _headings(texts[i]))][:2]
    pinout = find_pinout_pages(pdf_path, follow_pages=1) or []
    if len(pinout) > MAX_PINOUT_PAGES:
        out.reasons.append(f"the pinout section is {len(pinout)} pages long; the footprint "
                           f"pass was sent {MAX_PINOUT_PAGES} of them, pin tables first")
    out.pinout = _most_useful_pinout(pinout, texts, variant, MAX_PINOUT_PAGES)
    out.pages = sorted({0, *ranked, *out.ordering, *out.pinout})
    return out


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
    from pypdf import PdfReader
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
    from pypdf import PdfReader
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
        ranges = find_section_ranges_from_outline(
            reader, PINOUT_OUTLINE_PATTERNS, whole_sections=True)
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
    "MAX_DRAWING_PAGES",
    "MAX_PINOUT_PAGES",
    "MAX_UNKNOWN_VARIANT_PAGES",
    "APPLICATION_OUTLINE_PATTERNS",
    "APPLICATION_TEXT_MARKERS",
    "PINOUT_OUTLINE_PATTERNS",
    "PINOUT_TEXT_MARKERS",
    "PackagePages",
    "find_application_pages",
    "find_package_pages",
    "find_pinout_pages",
    "find_section_ranges_from_outline",
    "find_section_ranges_from_text",
    "merge_overlapping_ranges",
    "pinout_page_summary",
    "ranges_to_page_indices",
]
