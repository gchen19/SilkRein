"""Phase 10b extractor — datasheet PDF → structured footprint JSON.

Uses Claude's native PDF understanding (no OCR, no client-side parsing) to
pull land-pattern dimensions + pin classifications from a manufacturer
datasheet. Output shape matches ``groundtruth.schema.json`` so results feed
directly into :mod:`kicad_mcp.corpus.score`.

Design choices worth noting:

* **Model: ``claude-opus-5-5`` at effort ``high`` (see :mod:`.model_config`).**
  Vision-heavy task — mechanical drawings vary wildly in notation. Opus's
  high-resolution vision (up to 2576px long edge) reads land-pattern tables at
  small font sizes that older Opus versions missed. The bench has not been
  re-run on 5.5 yet (last recorded run: 4.7, 3/6 PASS).

* **Adaptive thinking.** Datasheet extraction benefits from multi-step
  reasoning (find the right page → parse the table → cross-check with the
  mechanical drawing). Adaptive thinking lets Claude decide how much to
  think per-page without a fixed budget.

* **Prompt caching on the system prompt.** The system prompt is large (schema
  + instructions + examples) and invariant across parts. Caching it saves
  ~90% of the input-token cost after the first call in a batch.

* **Structured output via Pydantic.** ``client.messages.parse()`` validates
  the response against :class:`FootprintExtraction` and raises on schema
  violations — we never have to hand-parse JSON strings.

* **"Unclassified" over bad guesses.** The scoring rubric rewards a correct
  ``unclassified`` more than a confidently-wrong classification. System
  prompt explicitly instructs Claude to prefer silence when the datasheet
  is ambiguous.
"""
from __future__ import annotations

import base64
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from silkroute.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.extraction.pad_frame import normalize_extraction

# --- constants --------------------------------------------------------------


# Shared across the extraction passes — bump it in one place (model_config).
DEFAULT_MODEL = DEFAULT_EXTRACTION_MODEL
DEFAULT_MAX_TOKENS = 16000


# System prompt: the stable, cacheable portion. Order matters for prompt
# caching — put the schema / rubric first (immutable), then any per-batch
# context (which we don't add currently). Any byte change invalidates the
# cache for every part after the modified byte.
SYSTEM_PROMPT = """\
You extract PCB footprint dimensions and pin classifications from manufacturer datasheets.
Your output feeds directly into an automated footprint generator, so accuracy and \
schema-conformance matter more than completeness.

WHERE TO LOOK IN THE PDF
1. Prefer the "Recommended Land Pattern" or "PCB Footprint" figure/table — dimensions \
there are tuned for the solder paste stencil and reflow profile.
2. If no land-pattern is printed, leave pads[] empty and fill package_drawing from the \
mechanical drawing with min and max: lead_span_mm (L, toe to toe; the body for QFN/DFN/chip), \
terminal_length_mm (T), terminal_width_mm (W). The footprint is then calculated per IPC-7351 \
density B. Mark overall_confidence="low".
3. For BGA / WLCSP parts, find the ball matrix diagram (row letters × column numbers) \
and the ball-pitch table. Use ball_grid instead of enumerating pads[].

DIMENSIONS
- All values in millimeters. Convert if the datasheet prints mils / inches.
- body_mm.width is the SHORTER edge, body_mm.length is the LONGER edge for rectangular packages.
- pitch_mm is pin-to-pin center distance (NOT pad-to-pad edge).
- Round to 3 decimal places.
- If a dimension is given as a range (min-typ-max), report the typical (nominal) value.

PAD GEOMETRY
- pads[].position_mm is the pad CENTER relative to the package origin, in KiCad's frame:
  origin at the geometric center of the body, viewed from the TOP, +X right, +Y DOWN.
- Dual-row packages (DIP, SOIC, SOP, TSSOP, DFN): the two pad rows sit on -X and +X, so \
the body's length runs along Y. Pin 1 is at the top of the -X row (negative X, negative Y); \
numbering runs down the -X row and back up the +X row. Datasheet drawings often put the rows \
horizontally or use a +Y-up frame; convert. size_mm is (X, Y), so a gull-wing or DFN land is \
longer in X than in Y.
- 3-pin SOT-23 / SC-70: KiCad's library footprint has pins 1 and 2 on -X (pin 1 at negative \
Y) and pin 3 on +X, so each land is longer in X than in Y. Convert from the datasheet drawing.
- shape: "roundrect" is the default for modern SMT; "rect" only if datasheet explicitly \
shows sharp corners; "circle" for through-hole solder joints; "oval" for rectangular \
with semicircle ends.
- For QFN/DFN with an exposed pad, record the exposed_pad separately — do NOT include \
it in pads[] or in pin_count.

PIN CLASSIFICATION (rubric-scored asymmetrically)
- CORRECT CLASSIFICATION → +1. Include confidence: "high" when the datasheet labels \
the pin explicitly (VCC, GND, SDA, etc.); "low" when inferred from context.
- "unclassified" WHEN DATASHEET IS SILENT → +1. Safer than guessing.
- CONFIDENTLY WRONG → -1. Never guess "digital_io" on a pin the datasheet doesn't \
actually call digital.
- Use exactly these function values: power_in, power_out, ground, digital_io, analog_io, \
clock, reset, enable, nc, unclassified. A logic input or output is digital_io, not \
"digital_input" or "digital_output".
- Discrete semiconductor terminals (BJT emitter/base/collector, MOSFET gate/drain/source, \
diode anode/cathode) are analog_io. A datasheet that names them E/B/C, G/D/S or A/K has \
labeled them, so they are not "unclassified"; confidence is "high" when the pinout drawing \
names them.

CONFIDENCE
- overall_confidence: "high" when the datasheet has a recommended land-pattern table \
with explicit pad dimensions; "low" when you inferred from mechanical drawings.
- Report source_page (1-indexed) for the page you pulled dimensions from.
- Use notes: to flag unusual cases — e.g. "datasheet specifies only JEDEC body size; \
pad width inferred from IPC-7351 density B."

DO NOT
- Do not guess dimensions from a rendered-to-scale drawing without a printed value.
- Do not invent pin names. If the datasheet only shows numbers, leave name=null.
- Do not classify every pin as digital_io by default.
- Do not include the exposed pad in pin_count.
"""


# --- extraction API ---------------------------------------------------------


@dataclass
class ExtractionResult:
    """Result of one extraction attempt.

    Separates the extracted data from the API-call metrics so reports can
    surface token usage, wall time, and failure modes independently.
    """
    ok: bool
    pdf_path: str
    extraction: Optional[FootprintExtraction] = None
    error: Optional[str] = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    wall_seconds: float = 0.0
    model: str = DEFAULT_MODEL

    def to_dict(self) -> dict:
        """Serialize for report generation / JSON output."""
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
        }
        if self.extraction is not None:
            out["extraction"] = self.extraction.model_dump()
        return out


def load_datasheet_bytes(
    pdf_path: Path | str, *, slice_pdf: bool = True,
    front_pages: int = 5, back_pages: int = 12,
) -> bytes:
    """The PDF bytes the footprint pass sends: the front + back slice, or the
    whole file when ``slice_pdf`` is False. The land-pattern check pass
    (:mod:`.land_pattern_check`) sends the same bytes, so both passes look at
    the same pages."""
    if slice_pdf:
        from silkroute.parts.extraction.pdf_slicer import slice_datasheet
        return slice_datasheet(
            pdf_path, front_pages=front_pages, back_pages=back_pages,
        )
    return Path(pdf_path).read_bytes()


def extract_footprint_dims(
    pdf_path: Path | str,
    *,
    client: Any = None,
    model: str = DEFAULT_MODEL,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    part_number_hint: Optional[str] = None,
    slice_pdf: bool = True,
    front_pages: int = 5,
    back_pages: int = 12,
) -> ExtractionResult:
    """Extract footprint dimensions + pin classifications from a datasheet PDF.

    Sends the PDF to Claude via the document content block, caches the
    system prompt for reuse across multiple extractions, and validates the
    response against :class:`FootprintExtraction`.

    ``client`` lets the caller inject a pre-configured ``anthropic.Anthropic``
    instance (e.g. with a non-default API key or base URL). When ``None``,
    constructs one lazily and relies on ``ANTHROPIC_API_KEY``.

    ``part_number_hint`` anchors the extraction when the datasheet covers a
    family with multiple variants — e.g. "Extract the footprint for
    LM358DR (SOIC-8 variant)" steers Claude away from the LM358N DIP-8 page.

    ``slice_pdf`` (default True): pre-slices the PDF to the first
    ``front_pages`` (pin config + features) and the last ``back_pages``
    (mechanical drawings + packaging). Cuts vision-token cost ~70-90% for
    typical 30-70 page TI/ST/ON datasheets. Set False to send the full PDF
    — useful when a non-standard datasheet puts the mechanical drawing
    mid-document.
    """
    import anthropic

    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return ExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"PDF not found: {pdf_path}",
        )

    # Lazy client construction — avoids requiring ANTHROPIC_API_KEY to import
    # this module.
    if client is None:
        client = anthropic.Anthropic()

    # Slice the PDF to just the relevant pages (front matter + back matter)
    # unless explicitly disabled. The slicer falls through to the original
    # PDF when the document is too short to need slicing.
    pdf_bytes = load_datasheet_bytes(
        pdf_path, slice_pdf=slice_pdf,
        front_pages=front_pages, back_pages=back_pages,
    )
    pdf_b64 = base64.standard_b64encode(pdf_bytes).decode("ascii")

    user_prompt = (
        "Extract the footprint dimensions and pin classifications for this "
        "datasheet's recommended land pattern."
    )
    if part_number_hint:
        user_prompt += (
            f"\n\nThe part we want is: {part_number_hint}. "
            "If the PDF covers multiple variants, extract for this one."
        )

    started = time.monotonic()
    try:
        # messages.parse() validates against the Pydantic schema and raises
        # on schema violations — we never have to hand-parse JSON.
        response = client.messages.parse(
            model=model,
            max_tokens=max_tokens,
            thinking={"type": "adaptive"},
            output_config={"effort": DEFAULT_EXTRACTION_EFFORT},
            system=[
                {
                    "type": "text",
                    "text": SYSTEM_PROMPT,
                    # Cache the system prompt — it's large and invariant
                    # across extractions. 90% cheaper on subsequent calls
                    # in the same 5-minute window.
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
            output_format=FootprintExtraction,
        )
        elapsed = time.monotonic() - started

        parsed: Optional[FootprintExtraction] = response.parsed_output
        if parsed is not None:
            # SR-3184: a dual-row package in the wrong frame (rows on +/-Y, or
            # +Y up) is put in the KiCad frame the generator and bench use.
            parsed = normalize_extraction(parsed)
        if parsed is None:
            return ExtractionResult(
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
            )

        return ExtractionResult(
            ok=True, pdf_path=str(pdf_path), extraction=parsed,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cache_read_tokens=response.usage.cache_read_input_tokens or 0,
            cache_creation_tokens=response.usage.cache_creation_input_tokens or 0,
            wall_seconds=elapsed, model=model,
        )
    except anthropic.BadRequestError as e:
        return ExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"BadRequestError: {e.message}",
            wall_seconds=time.monotonic() - started, model=model,
        )
    except anthropic.APIError as e:
        # status_code only exists on HTTP-specific subclasses (RateLimitError
        # etc.); base APIError has no such field. Use getattr defensively
        # so a generic APIError doesn't AttributeError our handler.
        status = getattr(e, "status_code", "unknown")
        return ExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"APIError ({status}): {getattr(e, 'message', str(e))}",
            wall_seconds=time.monotonic() - started, model=model,
        )
    except Exception as e:  # pragma: no cover — defensive
        return ExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"{type(e).__name__}: {e}",
            wall_seconds=time.monotonic() - started, model=model,
        )
