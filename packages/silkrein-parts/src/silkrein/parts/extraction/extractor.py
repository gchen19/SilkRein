"""Phase 10b extractor — datasheet PDF → structured footprint JSON.

Uses Claude's native PDF understanding (no OCR, no client-side parsing) to
pull land-pattern dimensions + pin classifications from a manufacturer
datasheet. Output shape matches ``groundtruth.schema.json`` so results feed
directly into :mod:`kicad_mcp.corpus.score`.

Design choices worth noting:

* **Model: ``claude-opus-5-6`` at effort ``high`` (see :mod:`.model_config`).**
  Vision-heavy task — mechanical drawings vary wildly in notation. Opus's
  high-resolution vision (up to 2576px long edge) reads land-pattern tables at
  small font sizes that older Opus versions missed. The bench has not been
  re-run on 5.6 yet (last recorded run: 5.5, 5/6 PASS).

* **Adaptive thinking.** Datasheet extraction benefits from multi-step
  reasoning (find the right page → parse the table → cross-check with the
  mechanical drawing). Adaptive thinking lets Claude decide how much to
  think per-page without a fixed budget.

* **Prompt caching on the system prompt.** The system prompt is large (schema
  + instructions + examples) and invariant across parts. Caching it saves
  ~90% of the input-token cost after the first call in a batch.

* **Structured output via Pydantic.** The request asks for the compact
  :class:`.wire.WireExtraction`, not :class:`FootprintExtraction`: that one has
  more optional fields than the API's schema limits allow (#576).

* **The right pages.** :mod:`.datasheet_pages` sends the drawing of the wanted
  order code. Page numbers in the result are the datasheet's own.

* **"Unclassified" over bad guesses.** The scoring rubric rewards a correct
  ``unclassified`` more than a confidently-wrong classification. System
  prompt explicitly instructs Claude to prefer silence when the datasheet
  is ambiguous.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from silkrein.parts.extraction.datasheet_pages import SentPages, load_datasheet_pages
from silkrein.parts.extraction.evidence import check_citations
from silkrein.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)
from silkrein.parts.extraction.model_reply import ask
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.pad_frame import normalize_extraction
from silkrein.parts.extraction.pdf_text import PdfText
from silkrein.parts.extraction.variant import check_variant
from silkrein.parts.extraction.wire import WireExtraction, citations, to_extraction

# --- constants --------------------------------------------------------------


# Shared across the extraction passes — bump it in one place (model_config).
DEFAULT_MODEL = DEFAULT_EXTRACTION_MODEL
# Thinking counts too: 16,000 cut off parts with many pads. Streamed, so no timeout.
DEFAULT_MAX_TOKENS = 32000


# System prompt: the stable, cacheable portion. Order matters for prompt
# caching — put the schema / rubric first (immutable), then any per-batch
# context (which we don't add currently). Any byte change invalidates the
# cache for every part after the modified byte.
SYSTEM_PROMPT = """\
You extract PCB footprint dimensions and pin classifications from manufacturer datasheets.
Your output feeds directly into an automated footprint generator, so accuracy and \
schema-conformance matter more than completeness.

WHICH PACKAGE
A datasheet draws several packages. Use only the drawing of the package the wanted order \
code names in the ordering table, and put the code printed on that drawing in drawing_code \
(TI "D0008A", ADI "RM-8", onsemi "751-07").

WHERE TO LOOK IN THE PDF
1. Prefer the recommended land pattern ("Example Board Layout", "Land Pattern", \
"Recommended Footprint", "Soldering Footprint"). Not the stencil drawing.
2. If no land pattern is printed, leave pads empty and give the mechanical drawing's \
dimensions with min and max: lead_span (toe to toe; the body for QFN/DFN/chip), lead_span_y \
(quad packages, when it differs), terminal_length (foot L), terminal_width (lead b), \
inner_span or pull_back if printed, and lead_form. The lands are then calculated per \
IPC-7351, density B. Set overall_confidence "low".
3. BGA / WLCSP: use ball_grid with the ball_pitch and ball_diameter dimensions; leave pads \
empty.

DIMENSIONS
- Add one dimensions entry for every printed value you use: quantity, min / nom / max in \
millimetres ([] where not printed), printed_text exactly as printed in its own unit, and page.
- Convert mils and inches. Round to 3 decimals. Never measure a drawing: no printed value, \
no entry.
- body_width is the SHORTER edge, body_length the LONGER edge of a rectangular body.
- pitch is centre to centre of neighbouring leads. A SOT-23 (3, 5 or 6 leads) has pitch \
0.95; the 1.9 on its drawing is the span over two pitches.

PADS
- x, y is the pad CENTRE in KiCad's frame: origin at the centre of the body, seen from the \
TOP, +X right, +Y DOWN. w is the size along X, h along Y.
- Dual-row packages (DIP, SOIC, SOP, TSSOP, DFN): the two pad rows sit on -X and +X, so \
the body's length runs along Y. Pin 1 is at the top of the -X row (negative X, negative Y); \
numbering runs down the -X row and back up the +X row. Datasheet drawings often put the rows \
horizontally or use a +Y-up frame; convert. A gull-wing or DFN land is longer in X than in Y.
- Quad packages: pin 1 at the top of the -X side, numbering counter-clockwise.
- 3-pin SOT-23 / SC-70: pins 1 and 2 on -X (pin 1 at negative Y), pin 3 on +X.
- List EVERY pad with its own position and size. Packages with unequal rows, missing leads \
or one larger pad are not symmetric; do not fill in a pattern.
- A land that is not a rectangle: if it is a few rectangles joined, give one entry per \
rectangle, all with the same number. Otherwise use shape "custom" with its bounding box and \
describe the outline in notes.
- shape: "roundrect" is the default for SMT; "rect" only if sharp corners are shown; \
"circle" / "oval" for through-hole. drill is the hole, larger than the lead; a slot has two \
sizes, x then y.
- exposed_pad: the thermal land under a QFN / DFN / PowerPAD part, with its COPPER size, position \
(it may be off centre), the number the drawing or pin table gives it, and what the datasheet \
says it connects to. It is never in pads or pin_count. A part with several separate thermal \
lands (a power stage, a dual MOSFET) gets one entry for each, with its own number and net.
- A "solder mask defined" thermal pad has two printed sizes: the copper ("metal covered by \
solder mask", often with a note that it may vary) and a smaller solder mask opening inside it. \
w, h and the exposed_pad_x / exposed_pad_y dimensions are the copper; mask_opening and the \
mask_opening_x / mask_opening_y dimensions are the opening. With one printed size, mask_opening \
is []. The stencil opening is neither.
- The tab of a surface-mount power package (TO-252, TO-263, SOT-223, SOT-89) is soldered: \
report it as exposed_pad with its number and what it connects to. The metal tab of a vertical \
TO-220 / TO-247 is not a land: report no pad and no exposed_pad for it.
- mechanical_holes: mounting holes, pegs and slots that are not pins.
- keepouts: areas the datasheet says to keep free of copper, vias or parts (antenna, \
isolation slot, under an inductor), with the corners it gives.

PIN CLASSIFICATION (wrong answers cost more than "unclassified")
- Use exactly these function values: power_in, power_out, ground, digital_in, digital_out, \
digital_io, open_drain, open_emitter, tri_state, analog_in, analog_out, analog_io, passive, \
clock_in, clock_out, reset_in, reset_out, enable, exposed_pad, reserved, nc, unclassified. \
Not "digital_input" or "digital_output".
- Read the Type column for the direction: I = in, O = out, I/O = digital_io (truly both \
ways), OD or open collector = open_drain, 3-state = tri_state, P = power_in unless the pin \
supplies something (a regulator's output is power_out), G = ground.
- nc is only a pin the datasheet calls not connected inside. A RESERVED or "do not connect" \
pin is reserved; put what the datasheet says to do with it (leave open, tie to GND) in notes.
- passive: a pin that only takes an external part (bootstrap, compensation, timing capacitor).
- Discrete semiconductor terminals (BJT emitter/base/collector, MOSFET gate/drain/source, \
diode anode/cathode) are analog_io with confidence "high" when the pinout drawing names them.
- If the pin table has a row for the exposed pad, list it in pins with function exposed_pad.
- "unclassified" when the datasheet is silent. confidence "high" when it states the type, \
"low" when you infer it from the name.
- name is '' when the datasheet shows only numbers. Do not invent pin names.

CONFIDENCE
- overall_confidence is "high" for an explicit land pattern, "low" when inferred from the \
package drawing.
- source_page is the page of the land pattern, or of the package drawing without one.
- notes: anything unusual a person should check before ordering boards; '' if nothing.
"""


# --- extraction API ---------------------------------------------------------


@dataclass
class ExtractionResult:
    """Result of one extraction attempt.

    Separates the extracted data from the API-call metrics so reports can
    surface token usage, wall time, and failure modes independently.

    ``pages_sent`` are the 1-indexed pages of the datasheet the model saw, or
    None when the file could not be read here. ``variant`` is the package the
    order table names for the part. ``citations`` give every dimension with its
    printed text, page and whether that text was found there. ``review_reasons``
    is what a person should look at; empty when nothing is suspicious.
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
    pages_sent: list[int] | None = None
    variant: dict | None = None
    review_reasons: list[str] = field(default_factory=list)
    citations: list[dict] = field(default_factory=list)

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
            "pages_sent": self.pages_sent,
            "variant": self.variant,
            "review_reasons": self.review_reasons,
            "citations": self.citations,
        }
        if self.extraction is not None:
            out["extraction"] = self.extraction.model_dump()
        return out


def load_datasheet_bytes(
    pdf_path: Path | str, *, slice_pdf: bool = True,
    front_pages: int = 5, back_pages: int = 12, part_number: str | None = None,
) -> bytes:
    """The PDF bytes the footprint pass sends (:func:`.datasheet_pages.load_datasheet_pages`).
    The land-pattern check pass (:mod:`.land_pattern_check`) sends the same
    bytes, so both passes look at the same pages."""
    return load_datasheet_pages(
        pdf_path, slice_pdf=slice_pdf, front_pages=front_pages, back_pages=back_pages,
        part_number=part_number).data


def document_message(pdf_bytes: bytes, text: str) -> list[dict]:
    """The user turn: the PDF, then the instruction."""
    return [{"role": "user", "content": [
        {"type": "document", "source": {
            "type": "base64", "media_type": "application/pdf",
            "data": base64.standard_b64encode(pdf_bytes).decode("ascii")}},
        {"type": "text", "text": text},
    ]}]


def _user_prompt(part_number_hint: str | None, sent: SentPages) -> str:
    text = ("Extract the footprint dimensions and pin classifications for this "
            "datasheet's recommended land pattern.")
    if part_number_hint:
        text += (f"\n\nThe part we want is: {part_number_hint}. "
                 "If the PDF covers multiple variants, extract for this one.")
    if sent.variant is not None:
        text += f" Its order table says the package is {sent.variant.label()}."
    return text + sent.note()


def _original_pages(extraction: FootprintExtraction, sent: SentPages
                    ) -> tuple[FootprintExtraction, list[str]]:
    """The extraction with excerpt pages turned into datasheet pages."""
    reasons = []
    page = sent.original(extraction.source_page)
    if page is None and extraction.source_page is not None:
        reasons.append(f"the model named page {extraction.source_page} of a "
                       f"{len(sent.pages or [])}-page excerpt; the source page is unknown")
    keepouts = [k.model_copy(update={"source_page": sent.original(k.source_page)})
                for k in extraction.keepouts]
    return extraction.model_copy(update={"source_page": page, "keepouts": keepouts}), reasons


def _finish(parsed: WireExtraction | FootprintExtraction, sent: SentPages, pdf_path: Path
            ) -> tuple[FootprintExtraction, list[dict], list[str]]:
    """The extraction in KiCad's frame with original pages, its citations, and
    every reason to review it."""
    reasons, cited, drawing_code = list(sent.reasons), [], ""
    if isinstance(parsed, WireExtraction):
        extraction, dropped = to_extraction(parsed)
        drawing_code = parsed.drawing_code
        reasons += dropped
        cited = [{**c, "page": sent.original(c["page"])} for c in citations(parsed.geometry)]
        cited, unproven = check_citations(cited, PdfText(pdf_path), sent.pages)
        reasons += unproven
    else:
        extraction = parsed
    extraction, lost = _original_pages(extraction, sent)
    reasons += lost + check_variant(extraction, sent.variant, drawing_code=drawing_code)
    # SR-3184: a dual-row package in the wrong frame (rows on +/-Y, or
    # +Y up) is put in the KiCad frame the generator and bench use.
    return normalize_extraction(extraction), cited, reasons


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
    response against :class:`.wire.WireExtraction`.

    ``client`` lets the caller inject a pre-configured ``anthropic.Anthropic``
    instance (e.g. with a non-default API key or base URL). When ``None``,
    constructs one lazily and relies on ``ANTHROPIC_API_KEY``.

    Never raises: a missing SDK, a cut-off reply or an API error comes back as
    ``ok=False`` with its reason and the tokens it used (:mod:`.model_reply`).

    ``part_number_hint`` is the order code. It selects the package when the
    datasheet covers several: "LM358DR" sends the SOIC-8 drawing and not the
    DIP-8 one, and an extraction of another package gets a review reason.

    ``slice_pdf`` (default True): send the pages with that package's drawing, the
    order table and the pinout. When they cannot be found, the first
    ``front_pages`` and the last ``back_pages`` are sent and ``review_reasons``
    says so; a datasheet no longer than that is sent whole. Set False to always
    send the full PDF.
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return ExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"PDF not found: {pdf_path}",
        )

    try:
        sent = load_datasheet_pages(
            pdf_path, slice_pdf=slice_pdf, front_pages=front_pages,
            back_pages=back_pages, part_number=part_number_hint)
    except Exception as e:      # pypdf raises many types on a broken page
        return ExtractionResult(
            ok=False, pdf_path=str(pdf_path), model=model,
            error=f"the PDF could not be cut to its pages: {type(e).__name__}: {e}")
    base: dict[str, Any] = {
        "pdf_path": str(pdf_path), "model": model, "pages_sent": sent.pages,
        "variant": sent.variant.to_dict() if sent.variant else None}

    reply = ask(
        client,
        model=model,
        max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        output_config={"effort": DEFAULT_EXTRACTION_EFFORT},
        # The system prompt is large and the same for every part: cached, it
        # costs a tenth on the next call.
        system=[{"type": "text", "text": SYSTEM_PROMPT,
                 "cache_control": {"type": "ephemeral"}}],
        messages=document_message(sent.data, _user_prompt(part_number_hint, sent)),
        output_format=WireExtraction,
    )
    base.update(reply.usage, wall_seconds=reply.wall_seconds)
    error = reply.error
    if error is None and not isinstance(reply.parsed, (WireExtraction, FootprintExtraction)):
        error = f"the reply is a {type(reply.parsed).__name__}, not a WireExtraction"
    if error is None:
        try:
            extraction, cited, reasons = _finish(reply.parsed, sent, pdf_path)
            return ExtractionResult(ok=True, extraction=extraction, citations=cited,
                                    review_reasons=reasons, **base)
        except Exception as e:      # the tokens are spent: the result says so
            error = f"the reply could not be used: {type(e).__name__}: {e}"
    return ExtractionResult(ok=False, error=error, review_reasons=list(sent.reasons), **base)
