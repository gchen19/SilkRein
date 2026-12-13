"""Phase 11a circuit extractor — datasheet PDF -> Typical-Application circuit.

A third LLM pass alongside :func:`extract_footprint_dims` (mechanical
drawing) and :func:`extract_pinout_table` (pin-assignment table). This one
reads the **Typical Application** schematic figure plus the design text
around it and emits a structured :class:`CircuitExtraction`: the parts, the
nets connecting them, recommended component values, and the user-facing I/O
ports.

The output is shaped to line up with the hand-labeled ``ground_truth.json``
oracle in ``tests/datasets/phase_11/`` and — after the Phase 11b
name->number resolver runs — with the Phase 4a ``CircuitSpec`` that
``build_project`` consumes. It is always an "agent draft": typical-
application circuits are manufacturer suggestions, not guarantees, so the
result must be reviewed before fab.

Cost control via :func:`page_finder.find_application_pages` (outline ->
text-marker search, always unioning the front-page thumbnail) -> the LLM
sees only the application figure + its design-procedure pages, not the whole
datasheet. Falls back to :func:`pdf_slicer.slice_datasheet` (naive
front+back) when the page-finder somehow returns nothing.

Mirrors :mod:`.pinout_extractor` 1:1 in call shape, prompt caching, and the
never-raises structured-error contract.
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
from silkroute.parts.extraction.models import CircuitExtraction

# --- constants --------------------------------------------------------------


# Shared across the extraction passes — bump it in one place (model_config).
DEFAULT_MODEL = DEFAULT_EXTRACTION_MODEL
DEFAULT_MAX_TOKENS = 16000


# System prompt — focused on the typical-application circuit specifically.
# Kept separate from the footprint / pinout extractor prompts so prompt
# caching can hit on its full content independently.
SYSTEM_PROMPT = """\
You extract the "Typical Application" circuit from a power-component \
datasheet into a structured netlist. Your output feeds an automated \
schematic generator, so connectivity accuracy and schema-conformance matter \
more than completeness. The result is always an AGENT DRAFT that a human \
reviews before manufacture.

WHERE TO LOOK
1. The "Typical Application" / "Application Circuit" / "Simplified Schematic" \
FIGURE — the drawn schematic with the IC plus its external components. Most \
datasheets put a thumbnail on page 1 and a fuller version in the Application \
Information section.
2. The "Detailed Design Procedure" / "Application Information" TEXT — \
component VALUES (inductor uH, cap uF, divider resistors) often live here, \
not on the figure. Read both.
3. The Pin Functions table — to label each IC pin correctly and to know how \
unused control pins (EN, MODE) should be tied.

PARTS
- The primary IC: ``type`` is its part number (e.g. "TPS61235P"), ``ref`` \
usually "U1".
- Passives / discretes: ``type`` is a generic class — "capacitor", \
"resistor", "inductor", "diode", "led", "thermistor". Use the figure's \
reference designators (C1, R3, L1, D1).
- ``value``: the recommended value when stated ("10uF", "2.2uH", "49.9k"); \
null when neither figure nor text gives one.
- ``value_is_design_dependent``: TRUE for values the user must pick for their \
target — feedback-divider resistors that set Vout, current-program resistors, \
compensation networks. FALSE for fixed parts (bootstrap cap, input cap with a \
stated value).

NETS (the connectivity — this is the most important output)
- One net per electrical node. Each node is (ref, pin).
- Primary IC pins: use the pin NAME exactly as the datasheet labels it in the \
Pin Functions table ("VIN", "SW", "FB", "EN"). If the figure and the table \
disagree on a name, PREFER THE PIN-FUNCTIONS TABLE NAME and note the mismatch.
- 2-terminal passives: pins are "1" and "2".
- Diodes / LEDs: "A" (anode) and "K" (cathode) — get the polarity from the \
figure's diode symbol direction.
- Name nets from the figure's labels (VIN, VOUT, SW, FB, GND). Invent a \
descriptive name (N_COMP, SW1) only for unlabeled internal nodes.
- Tie unused control pins the way the datasheet directs (e.g. "connect EN to \
VIN", "tie MODE to GND") and put those pins on the corresponding net.

TOPOLOGY TRAPS — do not hallucinate parts that aren't there
- A charge-pump / switched-capacitor converter has NO inductor — only flying \
+ reservoir caps. Never add an inductor or Schottky to one.
- A SYNCHRONOUS buck/boost has NO external catch/rectifier diode (the FET is \
internal). Only NON-synchronous parts have an external diode.
- A FIXED-output regulator has NO feedback divider — its FB/sense pin ties \
directly to VOUT. Only ADJUSTABLE parts have an R1/R2 divider.
- Some parts set the output with a single resistor (VSET pin) — that is not a \
divider.

IO PORTS
- List the net names the USER wires: supply input, regulated output(s), \
ground, battery, I2C lines. These may legitimately dangle with one node.

MULTIPLE FIGURES
- If the datasheet shows several distinct application circuits (e.g. a \
voltage inverter AND a doubler), transcribe the ONE indicated by the user's \
application hint, or the headline/first one if no hint, and set \
``application_variant`` accordingly.

CONFIDENCE
- Per-net ``confidence``: "high" when the figure clearly draws it, "low" when \
inferred from text or a hard-to-read region.
- Prefer a correct "low"-confidence flag over a confident wrong connection.
"""


# --- result type ------------------------------------------------------------


@dataclass
class CircuitExtractionResult:
    """Result of one circuit-extraction attempt — parallel to PinoutExtractionResult."""
    ok: bool
    pdf_path: str
    extraction: Optional[CircuitExtraction] = None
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
            out["spec"] = self.extraction.to_spec_dict()
        return out


# --- extraction entry point -------------------------------------------------


def extract_circuit(
    pdf_path: Path | str,
    part_number: Optional[str] = None,
    *,
    client: Any = None,
    model: str = DEFAULT_MODEL,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    application_hint: Optional[str] = None,
    package_hint: Optional[str] = None,
    slice_pdf: bool = True,
) -> CircuitExtractionResult:
    """Extract the Typical-Application circuit from a datasheet PDF.

    Sends the (sliced) PDF to Claude via the document content block, caches
    the system prompt, and validates the response against
    :class:`CircuitExtraction`.

    Parameters
    ----------
    pdf_path
        Path to the datasheet PDF. Must exist; need not be in the corpus.
    part_number
        Optional part number, passed to the model to disambiguate family
        datasheets (e.g. select the BQ24074 variant out of BQ2407x).
    client
        Optional pre-configured ``anthropic.Anthropic``. When ``None``,
        constructed lazily — requires ``ANTHROPIC_API_KEY``.
    application_hint
        Which application circuit to transcribe when the datasheet shows
        several (e.g. "voltage inverter" for the LM2662). Lands in the
        user prompt verbatim and sets ``application_variant`` on output.
    package_hint
        Disambiguator when one PDF covers multiple packages with different
        pinouts (e.g. TPS62840 SON-8 vs WCSP-6).
    slice_pdf
        When True (default), pre-slices via
        :func:`page_finder.find_application_pages` so only the application
        + design-procedure pages reach the model. Set False to send the
        full PDF.

    Returns
    -------
    :class:`CircuitExtractionResult`
        Carries the parsed :class:`CircuitExtraction` plus API-call metrics.
        Never raises on normal-failure paths — schema violations / network
        errors / refusals all come back as ``ok=False`` with a structured
        ``error``.
    """
    import anthropic

    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return CircuitExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"PDF not found: {pdf_path}",
        )

    if client is None:
        client = anthropic.Anthropic()

    # Pre-slice via the application page-finder (outline -> text -> front page).
    sliced_pages: Optional[list[int]] = None
    if slice_pdf:
        from silkroute.parts.extraction.page_finder import find_application_pages
        from silkroute.parts.extraction.pdf_slicer import slice_datasheet, slice_to_pages

        pages = find_application_pages(pdf_path)
        if pages is not None:
            pdf_bytes = slice_to_pages(pdf_path, pages)
            sliced_pages = [p + 1 for p in pages]  # 1-indexed for report
        else:
            # Page-finder found nothing (unreadable outline + no markers +
            # front-page union disabled upstream). Naive slice rather than
            # ship the whole document.
            pdf_bytes = slice_datasheet(pdf_path)
    else:
        pdf_bytes = pdf_path.read_bytes()

    pdf_b64 = base64.standard_b64encode(pdf_bytes).decode("ascii")

    user_prompt = (
        "Extract the Typical-Application circuit from this datasheet into the "
        "structured netlist."
    )
    hints: list[str] = []
    if part_number:
        hints.append(f"Part: {part_number}")
    if package_hint:
        hints.append(f"Package: {package_hint}")
    if application_hint:
        hints.append(f"Application circuit: {application_hint}")
    if hints:
        user_prompt += (
            "\n\nFocus on: " + "; ".join(hints) + ". "
            "If the PDF covers multiple variants or multiple application "
            "figures, extract only the one indicated."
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
                    # Cached separately from the footprint / pinout prompts —
                    # different content, different cache key.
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
            output_format=CircuitExtraction,
        )
        elapsed = time.monotonic() - started

        parsed: Optional[CircuitExtraction] = response.parsed_output
        if parsed is None:
            return CircuitExtractionResult(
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

        # Backfill application_variant from the hint when the model left it
        # blank but the caller asked for a specific circuit.
        if parsed.application_variant is None and application_hint:
            parsed.application_variant = application_hint

        return CircuitExtractionResult(
            ok=True, pdf_path=str(pdf_path), extraction=parsed,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            cache_read_tokens=response.usage.cache_read_input_tokens or 0,
            cache_creation_tokens=response.usage.cache_creation_input_tokens or 0,
            wall_seconds=elapsed, model=model,
            sliced_pages=sliced_pages,
        )
    except anthropic.BadRequestError as e:
        return CircuitExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"BadRequestError: {e.message}",
            wall_seconds=time.monotonic() - started, model=model,
            sliced_pages=sliced_pages,
        )
    except anthropic.APIError as e:
        status = getattr(e, "status_code", "unknown")
        return CircuitExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"APIError ({status}): {getattr(e, 'message', str(e))}",
            wall_seconds=time.monotonic() - started, model=model,
            sliced_pages=sliced_pages,
        )
    except Exception as e:  # pragma: no cover — defensive
        return CircuitExtractionResult(
            ok=False, pdf_path=str(pdf_path),
            error=f"{type(e).__name__}: {e}",
            wall_seconds=time.monotonic() - started, model=model,
            sliced_pages=sliced_pages,
        )


__all__ = [
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_MODEL",
    "CircuitExtractionResult",
    "extract_circuit",
]
