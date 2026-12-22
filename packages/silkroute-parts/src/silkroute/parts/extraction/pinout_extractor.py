"""Phase 10b pinout extractor — datasheet PDF → (ball/pin → signal name) map.

A second LLM pass distinct from :func:`extract_footprint_dims`. The
footprint extractor focuses on the mechanical drawing (body size, pad
positions, ball pitch); this one focuses on the pin-assignment / ball-out
table where each row gives ``(designator, signal_name, type, [alt
functions])``. For BGAs and large MCUs those two are often in different
parts of the document and the table can be 5–15 pages long — that's why
they're separate passes.

Cost control via :func:`pdf_slicer.slice_for_pinout` (outline-walker →
text-marker search → naive front+back fallback) — the LLM only sees the
pages that actually contain the pinout table. On the Phase 10b corpus
this reduces input by 90–98% vs. the full PDF.

Output:

    PinoutExtraction(
        part_number=..., package_family=...,
        pins=[Pin(number="A1", name="VCC_IO", function="power_in"), ...]
        source_pages=[45, 46, 47], overall_confidence="high"
    )

Designed to be merged into a :class:`FootprintExtraction` via
``extraction.pins = pinout.pins`` when the caller wants to feed the
symbol-build pipeline.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from silkroute.parts.extraction.extractor import document_message
from silkroute.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)
from silkroute.parts.extraction.model_reply import ask
from silkroute.parts.extraction.models import PinoutExtraction
from silkroute.parts.extraction.page_finder import find_pinout_pages
from silkroute.parts.extraction.pdf_slicer import naive_page_indices, slice_to_pages
from silkroute.parts.extraction.pdf_text import PdfText

# --- constants --------------------------------------------------------------


# Shared across the extraction passes — bump it in one place (model_config).
DEFAULT_MODEL = DEFAULT_EXTRACTION_MODEL
# A 256-ball table is about 15,000 tokens of output on its own.
DEFAULT_MAX_TOKENS = 32000


# System prompt — focused on the pinout table specifically. Separate from
# the footprint extractor's prompt so prompt caching can hit on its full
# content (mixing pinout + mechanical instructions would mean *both*
# extractors invalidate each other's cache).
SYSTEM_PROMPT = """\
You extract pin / ball signal assignments from manufacturer datasheets.
Your output feeds an automated symbol generator, so accuracy and \
schema-conformance matter more than completeness.

WHERE TO LOOK
1. Prefer the "Pin Functions" / "Pin Description" / "Pin Assignment" / "Ball Assignment" / \
"Signal Description" table. This is the multi-row table where each row has \
(designator, signal name, type, [optional alternate functions]).
2. For BGAs, the table can span 5–15 pages — extract EVERY row across all \
pages of the table, not just the first page.
3. If the datasheet only shows a pin-diagram figure (numbered pins on a \
package outline, no table), extract designator → name pairs from the \
labels and set overall_confidence="low".

DESIGNATORS
- BGA / WLCSP: alphanumeric like "A1", "B14", "P16". Match the datasheet's \
exact casing. JEDEC skips letters I, O, Q, X — don't invent them.
- QFP / SOIC / DIP: numeric. Match the datasheet's numbering convention.
- A table with one number column per package: use the wanted package's column, and skip \
rows that have no pin there.
- Multi-function pins: keep the PRIMARY signal name in ``name``; secondary \
functions go in ``notes`` at the top level, not per-pin.

SIGNAL NAMES
- Match the datasheet's exact spelling, including subscripts and \
underscores: "VCCIO_3", "RESET_n", "GPIO_AD_B0_06". Don't normalize.
- For power rails enumerated by index (VCCIO_1, VCCIO_2, ...) keep each as \
a separate pin — don't collapse them.
- For ground pins labeled identically across many balls ("GND" × 64), \
emit one pin entry per ball — the symbol generator needs all of them.
- Pins labeled "NC" / "DNC" / "RESERVED": use that as ``name``.

FUNCTION CLASSIFICATION (rubric-scored asymmetrically)
- CORRECT → +1. confidence="high" when the datasheet's Type column \
labels it explicitly; "low" when inferred from the name (e.g. VCCIO_* → \
power_in by convention).
- "unclassified" WHEN DATASHEET IS SILENT → +1.
- CONFIDENTLY WRONG → -1. If the type column is blank, return \
"unclassified", not a guess.
- Use exactly these values: power_in, power_out, ground, digital_in, digital_out, \
digital_io, open_drain, open_emitter, tri_state, analog_in, analog_out, analog_io, passive, \
clock_in, clock_out, reset_in, reset_out, enable, exposed_pad, reserved, nc, unclassified.
- Read the Type column for the direction: I = in, O = out, I/O = digital_io (truly both \
ways), OD or open collector = open_drain, 3-state = tri_state, P = power_in unless the pin \
supplies something (a regulator's output is power_out), G = ground.
- nc is only a pin the datasheet calls not connected inside. RESERVED, RSVD, "do not \
connect" and "must be tied to ..." pins are reserved; put what the datasheet says to do with \
each (leave open, tie to GND) in the top-level notes.
- passive: a pin that only takes an external part (bootstrap, compensation, timing capacitor).

OUTPUT REQUIREMENTS
- Report source_pages (1-indexed list) for the pages the table was read \
from. For a multi-page table, list every page.
- pin_count should match the actual pin entries returned.
- Set package_family when the table explicitly states it (e.g. "MAPBGA196").

DO NOT
- Do not invent designators not present in the table.
- Do not skip rows because they look redundant (every GND ball matters).
- Do not normalize signal names — match casing and punctuation exactly.
- Do not leave out the exposed / thermal pad when the table has a row for it: list it with \
the number or label the table gives, its name, and function exposed_pad. Do not add one the \
table does not have, and do not count it in pin_count.
"""


# --- result type ------------------------------------------------------------


@dataclass
class PinoutExtractionResult:
    """Result of one pinout-extraction attempt — parallel to ExtractionResult."""
    ok: bool
    pdf_path: str
    extraction: Optional[PinoutExtraction] = None
    error: Optional[str] = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    wall_seconds: float = 0.0
    model: str = DEFAULT_MODEL
    # The pinout pages found (1-indexed); None when nothing was found or no slice asked.
    sliced_pages: Optional[list[int]] = field(default=None)
    # Every datasheet page the model saw; None when the file could not be read here.
    pages_sent: list[int] | None = None
    review_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        out: dict[str, Any] = {
            "ok": self.ok,
            "pdf_path": self.pdf_path,
            "error": self.error,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_creation_tokens": self.cache_creation_tokens,
            "wall_seconds": round(self.wall_seconds, 2),
            "model": self.model,
            "sliced_pages": self.sliced_pages,
            "pages_sent": self.pages_sent,
            "review_reasons": self.review_reasons,
        }
        if self.extraction is not None:
            out["extraction"] = self.extraction.model_dump()
        return out


# --- extraction entry point -------------------------------------------------


def _pages_to_send(pdf_path: Path, slice_pdf: bool
                   ) -> tuple[bytes, list[int] | None, list[int] | None, list[str]]:
    """``(bytes, pages sent, pinout pages found, review reasons)``, 1-indexed."""
    total = PdfText(pdf_path).total
    if total == 0:
        return pdf_path.read_bytes(), None, None, []
    if not slice_pdf:
        return pdf_path.read_bytes(), list(range(1, total + 1)), None, []
    pages = find_pinout_pages(pdf_path)
    if pages is not None:
        found = [p + 1 for p in pages]
        return slice_to_pages(pdf_path, pages), found, found, []
    # Neither heuristic matched. Still sliced: a 200-page datasheet would be a
    # 5x cost spike, and small parts have the table in the first few pages.
    keep = naive_page_indices(total)
    reasons = [] if len(keep) == total else [
        (f"no pinout heading found; the pin table was read from the first and last "
        f"{len(keep)} of {total} pages")]
    return slice_to_pages(pdf_path, keep), [p + 1 for p in keep], None, reasons


def _with_original_pages(parsed: PinoutExtraction, sent: list[int] | None
                         ) -> tuple[PinoutExtraction, list[str]]:
    """``source_pages`` as datasheet pages: the model counted the pages it was sent."""
    if sent is None or not parsed.source_pages:
        return parsed, []
    pages = [sent[p - 1] for p in parsed.source_pages if 1 <= p <= len(sent)]
    lost = len(parsed.source_pages) - len(pages)
    reasons = [(f"{lost} of the pin table's page numbers are not pages of the "
               f"{len(sent)}-page excerpt")] if lost else []
    return parsed.model_copy(update={"source_pages": pages or None}), reasons


def extract_pinout_table(
    pdf_path: Path | str,
    *,
    client: Any = None,
    model: str = DEFAULT_MODEL,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    part_number_hint: Optional[str] = None,
    package_hint: Optional[str] = None,
    slice_pdf: bool = True,
) -> PinoutExtractionResult:
    """Extract a pin/ball → signal-name mapping from a datasheet PDF.

    Sends the (sliced) PDF to Claude via the document content block,
    caches the system prompt, and validates the response against
    :class:`PinoutExtraction`.

    Parameters
    ----------
    pdf_path
        Path to the datasheet PDF. The file must exist; doesn't need to
        be in the corpus.
    client
        Optional pre-configured ``anthropic.Anthropic`` instance. When
        ``None``, constructs one lazily — requires ``ANTHROPIC_API_KEY``
        set.
    part_number_hint
        Disambiguator when the PDF covers a family ("STM32L412Cx vs Rx").
    package_hint
        Disambiguator when the PDF describes multiple packages
        ("UFBGA64 vs UFQFPN48"). The LM extractor uses this to focus on
        the right pinout table.
    slice_pdf
        When True (default), pre-slices via
        :func:`pdf_slicer.slice_for_pinout` so only the pinout pages
        reach the LM. Set False to send the full PDF — useful when the
        slicer's heuristics miss and you want to override.

    Returns
    -------
    :class:`PinoutExtractionResult`
        Carries the parsed :class:`PinoutExtraction` plus API-call
        metrics. Never raises on normal-failure paths — schema
        violations / network errors / refusals all come back as
        ``ok=False`` with a structured ``error`` field.
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return PinoutExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"PDF not found: {pdf_path}",
        )

    try:
        pdf_bytes, pages_sent, sliced_pages, reasons = _pages_to_send(pdf_path, slice_pdf)
    except Exception as e:      # pypdf raises many types on a broken page
        return PinoutExtractionResult(
            ok=False, pdf_path=str(pdf_path), model=model,
            error=f"the PDF could not be cut to its pages: {type(e).__name__}: {e}")
    base: dict[str, Any] = {"pdf_path": str(pdf_path), "model": model,
                            "sliced_pages": sliced_pages, "pages_sent": pages_sent}

    user_prompt = "Extract the full pin/ball signal-assignment table from this datasheet."
    hints: list[str] = []
    if part_number_hint:
        hints.append(f"Part: {part_number_hint}")
    if package_hint:
        hints.append(f"Package: {package_hint}")
    if hints:
        user_prompt += (
            "\n\nFocus on the pinout for: " + "; ".join(hints) + ". "
            "If the PDF covers multiple variants, extract only this one."
        )

    if pages_sent and pages_sent != list(range(1, len(pages_sent) + 1)):
        user_prompt += (
            f"\n\nThe attached PDF is an excerpt of {len(pages_sent)} pages. Give source_pages "
            "as positions in this file (its first page is 1).")

    reply = ask(
        client,
        model=model,
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        output_config={"effort": DEFAULT_EXTRACTION_EFFORT},
        # Cached separately from the footprint extractor's: other content,
        # other cache key.
        system=[{"type": "text", "text": SYSTEM_PROMPT,
                 "cache_control": {"type": "ephemeral"}}],
        messages=document_message(pdf_bytes, user_prompt),
        output_format=PinoutExtraction,
    )
    base.update(reply.usage, wall_seconds=reply.wall_seconds)
    if reply.error is not None:
        return PinoutExtractionResult(ok=False, error=reply.error,
                                      review_reasons=reasons, **base)
    parsed, lost = _with_original_pages(reply.parsed, pages_sent)
    return PinoutExtractionResult(ok=True, extraction=parsed,
                                  review_reasons=reasons + lost, **base)


__all__ = [
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_MODEL",
    "PinoutExtractionResult",
    "extract_pinout_table",
]
