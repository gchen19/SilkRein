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

import base64
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from silkroute.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)
from silkroute.parts.extraction.models import PinoutExtraction

# --- constants --------------------------------------------------------------


# Shared across the extraction passes — bump it in one place (model_config).
DEFAULT_MODEL = DEFAULT_EXTRACTION_MODEL
DEFAULT_MAX_TOKENS = 16000


# System prompt — focused on the pinout table specifically. Separate from
# the footprint extractor's prompt so prompt caching can hit on its full
# content (mixing pinout + mechanical instructions would mean *both*
# extractors invalidate each other's cache).
SYSTEM_PROMPT = """\
You extract pin / ball signal assignments from manufacturer datasheets.
Your output feeds an automated symbol generator, so accuracy and \
schema-conformance matter more than completeness.

WHERE TO LOOK
1. Prefer the "Pin Description" / "Pin Assignment" / "Ball Assignment" / \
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
- Multi-function pins: keep the PRIMARY signal name in ``name``; secondary \
functions go in ``notes`` at the top level, not per-pin.

SIGNAL NAMES
- Match the datasheet's exact spelling, including subscripts and \
underscores: "VCCIO_3", "RESET_n", "GPIO_AD_B0_06". Don't normalize.
- For power rails enumerated by index (VCCIO_1, VCCIO_2, ...) keep each as \
a separate pin — don't collapse them.
- For ground pins labeled identically across many balls ("GND" × 64), \
emit one pin entry per ball — the symbol generator needs all of them.
- Pins explicitly labeled "NC" / "DNC" / "RESERVED": use that as ``name`` \
and set ``function="nc"``.

FUNCTION CLASSIFICATION (rubric-scored asymmetrically)
- CORRECT → +1. confidence="high" when the datasheet's Type column \
labels it explicitly; "low" when inferred from the name (e.g. VCCIO_* → \
power_in by convention).
- "unclassified" WHEN DATASHEET IS SILENT → +1.
- CONFIDENTLY WRONG → -1. If the type column is blank, return \
"unclassified", not a guess.
- Common values: power_in, power_out, ground, digital_io, analog_io, \
clock, reset, enable, nc, unclassified.

OUTPUT REQUIREMENTS
- Report source_pages (1-indexed list) for the pages the table was read \
from. For a multi-page table, list every page.
- pin_count should match the actual pin entries returned.
- Set package_family when the table explicitly states it (e.g. "MAPBGA196").

DO NOT
- Do not invent designators not present in the table.
- Do not skip rows because they look redundant (every GND ball matters).
- Do not normalize signal names — match casing and punctuation exactly.
- Do not include the exposed/thermal pad in the pin list.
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
    sliced_pages: Optional[list[int]] = field(default=None)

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
        }
        if self.extraction is not None:
            out["extraction"] = self.extraction.model_dump()
        return out


# --- extraction entry point -------------------------------------------------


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
    import anthropic

    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return PinoutExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"PDF not found: {pdf_path}",
        )

    if client is None:
        client = anthropic.Anthropic()

    # Pre-slice via the outline / text-marker page-finder.
    sliced_pages: Optional[list[int]] = None
    if slice_pdf:
        from silkroute.parts.extraction.page_finder import find_pinout_pages
        from silkroute.parts.extraction.pdf_slicer import slice_datasheet, slice_to_pages

        pages = find_pinout_pages(pdf_path)
        if pages is not None:
            pdf_bytes = slice_to_pages(pdf_path, pages)
            sliced_pages = [p + 1 for p in pages]  # 1-indexed for report
        else:
            # Neither heuristic matched — fall back to naive slice. We
            # still slice (rather than ship the whole PDF) because for a
            # 200-page datasheet that'd be a 5× cost spike. The naive
            # slice catches small parts (TI template) at no quality loss.
            pdf_bytes = slice_datasheet(pdf_path)
    else:
        pdf_bytes = pdf_path.read_bytes()

    pdf_b64 = base64.standard_b64encode(pdf_bytes).decode("ascii")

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

    started = time.monotonic()
    try:
        response = client.messages.parse(
            model=model,
            max_tokens=max_tokens,
            thinking={"type": "adaptive"},
            output_config={"effort": DEFAULT_EXTRACTION_EFFORT},
            system=[
                {
                    "type": "text",
                    "text": SYSTEM_PROMPT,
                    # System prompt cached separately from the footprint
                    # extractor's — different content, different cache key.
                    "cache_control": {"type": "ephemeral"},
                },
            ],
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "document",
                            "source": {
                                "type": "base64",
                                "media_type": "application/pdf",
                                "data": pdf_b64,
                            },
                        },
                        {"type": "text", "text": user_prompt},
                    ],
                },
            ],
            output_format=PinoutExtraction,
        )
        elapsed = time.monotonic() - started

        parsed: Optional[PinoutExtraction] = response.parsed_output
        if parsed is None:
            return PinoutExtractionResult(
                ok=False, pdf_path=str(pdf_path),
                error=(
                    "parsed_output is None — model refused or returned "
                    "non-schema text. Check response.stop_reason."
                ),
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                cache_read_tokens=response.usage.cache_read_input_tokens or 0,
                cache_creation_tokens=response.usage.cache_creation_input_tokens or 0,
                wall_seconds=elapsed, model=model,
                sliced_pages=sliced_pages,
            )

        return PinoutExtractionResult(
            ok=True, pdf_path=str(pdf_path), extraction=parsed,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cache_read_tokens=response.usage.cache_read_input_tokens or 0,
            cache_creation_tokens=response.usage.cache_creation_input_tokens or 0,
            wall_seconds=elapsed, model=model,
            sliced_pages=sliced_pages,
        )
    except anthropic.BadRequestError as e:
        return PinoutExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"BadRequestError: {e.message}",
            wall_seconds=time.monotonic() - started, model=model,
            sliced_pages=sliced_pages,
        )
    except anthropic.APIError as e:
        # status_code only exists on HTTP-specific subclasses (RateLimitError
        # etc.); base APIError has no such field. Use getattr defensively
        # so a generic APIError doesn't AttributeError our handler.
        status = getattr(e, "status_code", "unknown")
        return PinoutExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"APIError ({status}): {getattr(e, 'message', str(e))}",
            wall_seconds=time.monotonic() - started, model=model,
            sliced_pages=sliced_pages,
        )
    except Exception as e:  # pragma: no cover — defensive
        return PinoutExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"{type(e).__name__}: {e}",
            wall_seconds=time.monotonic() - started, model=model,
            sliced_pages=sliced_pages,
        )


__all__ = [
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_MODEL",
    "PinoutExtractionResult",
    "extract_pinout_table",
]
