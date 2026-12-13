"""SR-2586 — datasheet PDF → per-pin peripheral FUNCTION table.

The fallback source for ``check_pinmux`` when an MCU has no vendor pin file:
a third LLM pass beside :mod:`.extractor` (mechanical) and
:mod:`.pinout_extractor` (pin → primary signal name). The pinout pass keeps
only each pin's PRIMARY name and pushes alternate functions into a free-text
note; a pinmux check needs exactly those alternates, per pin, as a list — so
this pass asks for them and nothing else.

It reuses the pinout pass's client contract (``client.messages.parse`` with a
pydantic ``output_format``) and its never-raise result shape, but NOT its page
selection alone: on ST datasheets ``find_pinout_pages`` returns the pinout
drawings and stops before the pin-definition and alternate-function tables
(STM32L431: pages 55-59 of 208, tables on 60-79). :func:`find_pin_function_pages`
adds the pages that are dense in pad names and peripheral signals. The extracted table is written as
``kicad_mcp.pin_functions/1`` JSON so a second run costs nothing and the file
can be read, corrected by hand, and passed back as ``pin_data``.
"""
from __future__ import annotations

import base64
import itertools
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from silkroute.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)

__all__ = ["PinFunctionExtraction", "PinFunctions", "datasheet_table",
           "extract_pin_functions", "find_pin_function_pages"]

DEFAULT_MAX_TOKENS = 32000

SYSTEM_PROMPT = """\
You extract the pin-multiplexing table of a microcontroller from its \
datasheet. Your output feeds an automated check that a board's nets are on \
pins that can carry them, so a function you invent is worse than one you omit.

WHERE TO LOOK
- The "Pin description" / "Pin definitions" / "Pinout" table and, where the \
datasheet has one, the separate "Alternate function" / "Pin multiplexing" / \
"GPIO functions" table. Merge them: one entry per physical pin.

EACH PIN
- number: the designator in the package asked for ("30", "A1").
- name: the pin's primary name exactly as printed ("PA9", "GPIO4", "PD0").
- functions: EVERY peripheral signal the datasheet says the pin can carry — \
alternate functions and additional/analog functions alike — one string each, \
spelled as peripheral instance + signal joined by an underscore: \
"USART1_TX", "I2C0_SDA", "SPI1_SCK", "ADC1_IN5", "TIM2_CH1". Where the \
datasheet prints "UART0 TX" or "TXD0", normalise to "UART0_TX"; keep the \
instance number the datasheet gives and never add one it does not give.
- A supply, ground, reset-only or oscillator-only pin gets an empty list.

DO NOT
- Do not list plain GPIO as a function.
- Do not copy a function onto a pin because a neighbouring row has it.
- Do not include pins of a package other than the one asked for.
- If a cell is unreadable, leave that function out and say so in notes.

DEVICE FEATURE COUNTS (peripheral_counts)
- If the datasheet has a "device features and peripheral counts" table (one \
column per ordering code), read the column of the part asked for and give, \
for the communication interfaces only, one entry per kind as printed: USART, \
UART, LPUART, I2C, SPI, CAN, FDCAN, SDMMC, SDIO. "Yes" is 1; "No" or "-" is \
0. Split a combined cell: "USART/UART 4/2" is USART 4 and UART 2; \
"SPI / I2S 3/2" is SPI 3. A cell spanning several columns applies to each \
of them. Name the column you read in peripheral_counts_column.
- Leave peripheral_counts empty when there is no such table or you cannot \
tell which column is the part's. Never derive a count from the pin table.
"""


_PAD = re.compile(r"\bP[A-K]\d{1,2}\b|\bP\d\.\d{2}\b|\bGPIO\d+\b|\bGP\d+\b|\bIO\d+\b")
# The instance and the signal are joined by ``_`` (ST: ``USART1_TX``), by a
# space (Raspberry Pi: ``UART0 TX``, ``I2C1 SDA``, ``SPI0 SCK``; SR-2666) or by
# nothing.
_FN = re.compile(r"(?:LP)?US?ART\d*[_ ]?[TR]X|I2C\d*[_ ]?S(?:DA|CL)|SPI\d*[_ ]?(?:SCK|MOSI|MISO)"
                 r"|\bTXD\d?\b|\bSDA\d?\b|TIM\d+_CH\d|ADC\d*_IN\d+", re.IGNORECASE)
# A table row keyed by a bare GPIO number: ``22 SPI0 SCK UART1 CTS I2C1 SDA …``.
_ROW = re.compile(r"^\s*(\d{1,3})\s+(.+)$", re.MULTILINE)
MAX_PAGES = 45
# A run of single characters each followed by one space: ``P C 4 U S A R T 3 _ T X``.
_LETTER_SPACED = re.compile(r"(?<!\S)\S(?: \S(?!\S))+")


def _join_letter_spacing(text: str) -> str:
    """``P C 1 0 ------ U S A R T 3 _ T X`` → ``PC10------USART3_TX``.

    SR-2757: pypdf < 7 extracts many ST alternate-function table cells with a
    space after every glyph, so the pads and signals on those pages are
    invisible to :data:`_PAD` / :data:`_FN`; pypdf 7 extracts the same cells
    joined. Which pages qualified — and so how far the run-widening in
    :func:`find_pin_function_pages` reached — depended on the pypdf version.
    Joining runs of single characters gives both versions the joined form."""
    return _LETTER_SPACED.sub(lambda m: m.group(0).replace(" ", ""), text)


def _is_pin_function_page(text: str) -> bool:
    """Two peripheral signals, and five pins: five pads named on the page
    (``PA9``, ``GPIO4``, ``P0.06``), or five table rows that start with a bare
    pin number and carry two signals each — the layout of a table whose
    first column is ``GPIO`` and whose cells are numbers (RP2040, SR-2666).
    Letter-spaced text is read joined (:func:`_join_letter_spacing`)."""
    text = _join_letter_spacing(text)
    if len(set(_FN.findall(text))) < 2:
        return False
    if len(set(_PAD.findall(text))) >= 5:
        return True
    rows = {m.group(1) for m in _ROW.finditer(text) if len(_FN.findall(m.group(2))) >= 2}
    return len(rows) >= 5


def find_pin_function_pages(pdf_path: Path | str) -> list[int] | None:
    """0-indexed pages likely to hold the pin-multiplexing tables, or ``None``.

    A page counts by :func:`_is_pin_function_page`. Table pages whose text layer is
    poor are picked up by widening each run of hits by two pages and bridging
    gaps of up to six; the pinout pass's own pages are included. Capped at
    :data:`MAX_PAGES` (the densest runs first). The pages of the device-feature
    count table (SR-2685, :func:`.feature_counts.is_feature_count_page`, at most
    four) are added and count toward the cap."""
    from pypdf import PdfReader
    from silkroute.parts.extraction.feature_counts import MAX_FEATURE_PAGES, is_feature_count_page
    reader = PdfReader(str(pdf_path))
    n = len(reader.pages)
    hits = []
    feature: list[int] = []
    for i, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception:
            continue
        if _is_pin_function_page(text):
            hits.append(i)
        elif is_feature_count_page(text) and len(feature) < MAX_FEATURE_PAGES:
            feature.append(i)
    pages = _pin_function_pages(pdf_path, n, hits, MAX_PAGES - len(feature))
    if pages is None:
        return None
    return sorted(set(pages) | set(feature))


def _pin_function_pages(pdf_path, n: int, hits: list[int], cap: int) -> list[int] | None:
    from silkroute.parts.extraction.page_finder import find_pinout_pages
    runs: list[list[int]] = []
    for i in hits:
        if runs and i - runs[-1][-1] <= 3:
            runs[-1].append(i)
        else:
            runs.append([i])
    chosen: set[int] = set()
    for run in sorted((r for r in runs if len(r) >= 2), key=len, reverse=True):
        span = set(range(max(0, run[0] - 2), min(n, run[-1] + 3)))
        if len(chosen | span) > cap:
            continue
        chosen |= span
    if chosen:
        for i in find_pinout_pages(pdf_path) or []:
            if len(chosen) < cap:
                chosen.add(i)
        ordered = sorted(chosen)
        for a, b in itertools.pairwise(ordered):
            if 1 < b - a <= 6 and len(chosen) + (b - a - 1) <= cap:
                chosen |= set(range(a + 1, b))
        return sorted(chosen)
    return find_pinout_pages(pdf_path)


class PinFunctions(BaseModel):
    number: str = Field(description="Pin designator in the requested package.")
    name: str = Field(description="Primary pin name as printed, e.g. 'PA9'.")
    functions: list[str] = Field(
        default_factory=list,
        description="Peripheral signals this pin can carry, e.g. 'USART1_TX'.")


class PeripheralCount(BaseModel):
    kind: str = Field(description="Peripheral kind as in the feature table, e.g. 'USART', 'I2C'.")
    count: int = Field(description="How many this part has: 'Yes' is 1, 'No' is 0.")


class PinFunctionExtraction(BaseModel):
    """The pin-multiplexing table of one MCU package."""
    part_number: str = Field(description="Part number as on the datasheet.")
    package: str | None = Field(default=None, description="Package the pin numbers are for.")
    pins: list[PinFunctions] = Field(default_factory=list)
    source_pages: list[int] | None = Field(
        default=None, description="1-indexed PDF pages the tables were read from.")
    overall_confidence: str = Field(
        default="high", description="'high' for clean tables, 'low' when cells were inferred.")
    notes: str | None = Field(default=None, description="Ambiguities, unreadable cells.")
    # SR-2685: the device-feature table's counts for the part's column
    peripheral_counts: list[PeripheralCount] = Field(
        default_factory=list,
        description="Communication-interface counts from the device feature table.")
    peripheral_counts_column: str | None = Field(
        default=None, description="The feature-table column the counts were read from.")


def _call(client: Any, **kw: Any) -> Any:
    """One structured-output request, STREAMED when the client can stream.

    SR-2617: with ``max_tokens=32000`` the SDK refuses a non-streaming request
    outright ("Streaming is required for operations that may take longer than
    10 minutes") before anything is sent, so every live run of this pass
    failed in 0 s and only the stubbed client (``parse`` alone) ever passed.
    ``messages.stream(..., output_format=…)`` returns the same
    ``ParsedMessage`` from ``get_final_message()``."""
    stream = getattr(getattr(client, "messages", None), "stream", None)
    if stream is None:
        return client.messages.parse(**kw)
    with stream(**kw) as s:
        return s.get_final_message()


def extract_pin_functions(pdf_path: Path | str, *, client: Any = None,
                          model: str = DEFAULT_EXTRACTION_MODEL,
                          max_tokens: int = DEFAULT_MAX_TOKENS,
                          part_number_hint: str | None = None,
                          package_hint: str | None = None) -> dict:
    """Run the extraction. Returns ``{ok, extraction | error, usage…}`` and
    never raises on an ordinary failure (no PDF, no key, refusal, API error).
    ``client`` is an ``anthropic.Anthropic``; built lazily from
    ``ANTHROPIC_API_KEY`` when omitted."""
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return {"ok": False, "error": f"PDF not found: {pdf_path}"}
    try:
        from silkroute.parts.extraction.pdf_slicer import slice_datasheet, slice_to_pages
        pages = find_pin_function_pages(pdf_path)
        pdf_bytes = (slice_to_pages(pdf_path, pages) if pages is not None
                     else slice_datasheet(pdf_path))
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    prompt = "Extract the pin-multiplexing table from this datasheet."
    hints = [h for h in (part_number_hint and f"Part: {part_number_hint}",
                         package_hint and f"Package: {package_hint}") if h]
    if hints:
        prompt += ("\n\nExtract only this variant: " + "; ".join(hints) + ".")
    started = time.monotonic()
    try:
        response = _call(
            client, model=model, max_tokens=max_tokens,
            thinking={"type": "adaptive"},
            output_config={"effort": DEFAULT_EXTRACTION_EFFORT},
            system=[{"type": "text", "text": SYSTEM_PROMPT,
                     "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": [
                {"type": "document", "source": {
                    "type": "base64", "media_type": "application/pdf",
                    "data": base64.standard_b64encode(pdf_bytes).decode("ascii")}},
                {"type": "text", "text": prompt}]}],
            output_format=PinFunctionExtraction)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {getattr(e, 'message', e)}",
                "wall_seconds": round(time.monotonic() - started, 2), "model": model}
    usage = getattr(response, "usage", None)
    out = {"ok": False, "model": model,
           "wall_seconds": round(time.monotonic() - started, 2),
           "input_tokens": getattr(usage, "input_tokens", 0),
           "output_tokens": getattr(usage, "output_tokens", 0),
           "sliced_pages": [p + 1 for p in pages] if pages is not None else None}
    parsed = getattr(response, "parsed_output", None)
    if parsed is None:
        return {**out, "error": ("parsed_output is None — the model refused or was "
                                 f"cut off (stop_reason {getattr(response, 'stop_reason', '?')})")}
    if not any(p.functions for p in parsed.pins):
        return {**out, "error": ("the extraction lists no function on any pin — this "
                                 "PDF has no pin-multiplexing table the model could read")}
    return {**out, "ok": True, "extraction": parsed}


def datasheet_table(pdf_path: Path | str, *, part: str | None = None,
                    cache_dir: Path | None = None,
                    extractor: Callable[..., dict] | None = None):
    """``(PinFunctionTable, None)`` or ``(None, reason)`` for one datasheet.

    A cached table under ``cache_dir`` is reused without a model call; a fresh
    extraction is written there when ``cache_dir`` is given. ``extractor``
    replaces :func:`extract_pin_functions` (tests)."""
    from silkroute.parts.firmware import pin_functions as PF
    pdf_path = Path(pdf_path)
    cached = None
    if cache_dir is not None:
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", pdf_path.stem)
        cached = Path(cache_dir) / f"{stem}.pin_functions.json"
        if cached.is_file():
            try:
                return _drop_absent(PF.load_table_json(cached)), None
            except PF.PinFunctionError as e:
                return None, f"cached table unusable: {e}"
    res = (extractor or extract_pin_functions)(pdf_path, part_number_hint=part)
    if not res.get("ok"):
        return None, res.get("error") or "extraction failed"
    ex: PinFunctionExtraction = res["extraction"]
    pages = ex.source_pages or res.get("sliced_pages")
    from silkroute.parts.extraction.feature_counts import counts_from_rows
    counts, count_notes = counts_from_rows(ex.peripheral_counts)
    if counts:
        count_notes.append(f"device feature counts read from column "
                           f"{ex.peripheral_counts_column!r}: {counts} [feature counts]")
    table = PF.PinFunctionTable(
        kind="datasheet_extraction", origin="datasheet extraction (LLM)",
        detail=(f"extracted from {pdf_path.name}"
                + (f" pages {pages}" if pages else "")
                + f" by {res.get('model') or 'model ?'}; confidence "
                  f"{ex.overall_confidence}; part as printed {ex.part_number!r}"
                + (f", package {ex.package}" if ex.package else "")),
        entries=[{"number": p.number, "name": p.name, "functions": list(p.functions)}
                 for p in ex.pins],
        file=str(pdf_path), part=ex.part_number,
        notes=([ex.notes] if ex.notes else []) + count_notes,
        confirmed=False, peripheral_counts=counts)
    table = _drop_absent(table)
    if cached is not None:
        cached.parent.mkdir(parents=True, exist_ok=True)
        cached.write_text(PF.table_json(table), encoding="utf-8")
        table.notes.append(f"table cached at {cached}")
    return table, None


def _drop_absent(table):
    """SR-2668: remove an UNREVIEWED extraction's functions of peripheral
    instances the package does not have (the AF table is die-level), and
    record each drop in ``dropped_instances`` and ``notes``. SR-2685: the
    device-feature counts the extraction read (``peripheral_counts``) go to
    the drop too, and :func:`.feature_counts.check_counts` records per kind
    whether they confirm it — a kind with more fully-bonded instances than
    its count is ``ambiguous`` (nothing dropped, nothing named). A reviewed
    table is the person's and is left exactly as written; a second pass over
    an already-filtered table drops nothing."""
    from silkroute.parts.extraction.feature_counts import check_counts, counts_from_rows
    from silkroute.parts.extraction.package_instances import drop_absent_instances
    from silkroute.parts.firmware import pin_functions as PF
    if table.kind != "datasheet_extraction" or table.confirmed:
        return table
    # a hand-edited cache may name a kind the drop cannot reason about
    counts, _ = counts_from_rows({"kind": k, "count": v}
                                 for k, v in (table.peripheral_counts or {}).items())
    entries, dropped = drop_absent_instances(table.entries, counts=counts or None)
    findings = check_counts(entries, counts) if counts else []
    if not dropped and findings == table.count_findings:
        return table
    notes = list(table.notes) + [
        f"dropped {d['instance']} ({len(d['functions'])} function(s): "
        f"{', '.join(d['functions'])}) — {d['reason']} [instance drop]" for d in dropped]
    notes += [n for f in findings if f["verdict"] in ("ambiguous", "short")
              and (n := f"{f['kind']} {f['verdict']}: {f['reason']} [feature counts]") not in notes]
    return PF.PinFunctionTable(
        kind=table.kind, origin=table.origin, detail=table.detail, entries=entries,
        file=table.file, part=table.part, any_pin=table.any_pin,
        by_number=table.by_number, notes=notes, confirmed=table.confirmed,
        dropped_instances=list(table.dropped_instances) + dropped,
        peripheral_counts=counts, count_findings=findings)
