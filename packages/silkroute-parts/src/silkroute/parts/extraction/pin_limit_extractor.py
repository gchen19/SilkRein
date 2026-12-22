"""SR-3177 — datasheet PDF → per-pin voltage limits (Absolute Maximum Ratings
and Recommended Operating Conditions).

A fourth LLM pass beside :mod:`.extractor`, :mod:`.pinout_extractor` and
:mod:`.pin_function_extractor`, with the same client contract
(``client.messages.parse`` with a pydantic ``output_format``, streamed when
the client can stream) and the same never-raise result shape. It sends only
the pages that hold the two tables plus the pin-configuration page the model
needs to expand a row like "EN, PG, SDA, SCL" or "All other pins" into pins.

The result is written as ``kicad_mcp.pin_limits/1`` JSON
(:mod:`kicad_mcp.pin_limits`) keyed by MPN, so a part is billed once and the
file can be read and corrected by hand. :mod:`.pin_limits_run` is the CLI,
with ``--dry-run`` (an estimate; nothing is called) and ``--max-usd``.
"""
from __future__ import annotations

import base64
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from silkroute.core import pin_limits as PL
from silkroute.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)

__all__ = ["PinLimitExtraction", "datasheet_limits", "extract_pin_limits",
           "find_pin_limit_pages"]

DEFAULT_MODEL = DEFAULT_EXTRACTION_MODEL
DEFAULT_MAX_TOKENS = 32000
MAX_PAGES = 12
# no table heading found: the tables sit near the front of every vendor's layout
FALLBACK_FRONT_PAGES = 8

SYSTEM_PROMPT = """\
You extract the voltage limits of each pin of an integrated circuit from its \
datasheet. Your output feeds an automated check that flags a pin whose net \
voltage exceeds what the datasheet allows, so a limit you invent is worse \
than one you omit.

WHERE TO LOOK
- The "Absolute Maximum Ratings" table (also "Absolute Maximum", "Maximum \
Ratings", "Limiting values") and the "Recommended Operating Conditions" table \
(also "Operating Ratings", "Operating Conditions"). Ignore electrical \
characteristics, thresholds (VIH/VIL), currents, temperatures and ESD rows.
- The pin configuration / pin functions table, only to know which pins a row \
names.

ONE ROW PER TABLE ROW THAT LIMITS A PIN VOLTAGE
- table: "absolute_maximum" or "recommended_operating".
- parameter: the row's own words, e.g. "Input voltage range: EN, PG".
- pins: every pin the row applies to, by its name as the pin table prints it \
("VIN", "EN/UVLO", "PA9"), with its number in the package asked for when the \
pin table gives one. Expand a group ("SDA, SCL", "SW1, SW2") to its pins. \
Expand "All other pins", "I/O pins" or "Any pin" to the pins it covers using \
the pin table, and say in notes that you did. If you cannot tell which pins a \
row covers, leave the row out and say so in notes.
- min and max, in volts. A limit stated against a supply of the same part \
("VDD + 0.3 V", "VIN + 0.3", "VCC + 0.5 V") is volts = the offset (0.3) and \
relative_to = that supply's pin name ("VDD"). When the datasheet also caps it \
("VDD + 0.3 V, 4.0 V max", "VIN + 0.3 V or 6 V, whichever is lower"), put \
the cap in cap_volts. A limit stated plainly ("-0.3 V", "6 V") has no \
relative_to. A missing min or max is null.
- measured_from: the pin the voltage is measured from. Normally "GND". When \
the row is between two pins ("BOOT to SW", "VIN to VOUT"), give the second \
pin ("SW"); a differential rating is still a row, never a ground limit.
- page: the page number printed on or in the PDF page the row is on, \
counting the pages of the PDF you were given from 1.

DO NOT
- Do not copy a limit onto a pin because a neighbouring row has it.
- Do not convert a current, power or temperature into a voltage.
- Do not include pins of a package other than the one asked for.
- If a cell is unreadable, leave that bound null and say so in notes.
"""

_ABS = re.compile(r"absolute\s*maximum\s*ratings?|maximum\s*ratings|limiting\s*values",
                  re.IGNORECASE)
_REC = re.compile(r"recommended\s*operating\s*(?:conditions?|ratings?)|operating\s*ratings"
                  r"|general\s*operating\s*conditions", re.IGNORECASE)
# a revision-history page names the tables it changed; it holds none of them
_REVISION = re.compile(r"revision\s*history|document\s*revision|changes\s*from\s*revision",
                       re.IGNORECASE)
_LEADER = re.compile(r"\.{6,}|(?:\. ){6,}")
_TOC = re.compile(r"table\s*of\s*contents", re.IGNORECASE)


def _is_limits_page(text: str) -> bool:
    """A page that carries one of the two tables, not a contents or
    revision-history page that merely names them."""
    if not (_ABS.search(text) or _REC.search(text)):
        return False
    return not (_TOC.search(text) or _REVISION.search(text)
                or len(_LEADER.findall(text)) >= 5)


def find_pin_limit_pages(pdf_path: Path | str) -> list[int] | None:
    """0-indexed pages to send, or ``None`` for an unreadable PDF.

    Each page holding a table heading (:func:`_is_limits_page`) and the page
    after it (tables spill), plus the first three pin-configuration pages
    :func:`.page_finder.find_pinout_pages` names, capped at :data:`MAX_PAGES`
    with the table pages first. No heading found: the first
    :data:`FALLBACK_FRONT_PAGES` pages."""
    from pypdf import PdfReader
    from silkroute.parts.extraction.page_finder import find_pinout_pages
    from silkroute.parts.extraction.pin_function_extractor import _join_letter_spacing
    try:
        reader = PdfReader(str(pdf_path))
        n = len(reader.pages)
    except Exception:
        return None
    hits: list[int] = []
    for i, page in enumerate(reader.pages):
        try:
            text = _join_letter_spacing(page.extract_text() or "")
        except Exception:
            continue
        if _is_limits_page(text):
            hits.append(i)
    if not hits:
        return list(range(min(n, FALLBACK_FRONT_PAGES)))
    chosen: list[int] = []
    for i in [p for h in hits for p in (h, h + 1)]:
        if i < n and i not in chosen and len(chosen) < MAX_PAGES:
            chosen.append(i)
    try:
        pinout = (find_pinout_pages(pdf_path, follow_pages=1) or [])[:3]
    except Exception:
        pinout = []
    for i in pinout:
        if i not in chosen and len(chosen) < MAX_PAGES:
            chosen.append(i)
    return sorted(chosen)


class VoltageBound(BaseModel):
    volts: float | None = Field(
        default=None, description="Volts; the offset when relative_to is set.")
    relative_to: str | None = Field(
        default=None, description="Supply pin a relative limit is stated against, e.g. 'VDD'.")
    cap_volts: float | None = Field(
        default=None,
        description="Absolute cap on a relative limit, e.g. 4.0 in 'VDD+0.3 V, 4.0 V max'.")


class PinRef(BaseModel):
    name: str = Field(description="Pin name as the pin table prints it.")
    number: str | None = Field(default=None, description="Pin designator in the package.")


class LimitRow(BaseModel):
    table: Literal["absolute_maximum", "recommended_operating"]
    parameter: str = Field(description="The row's own words.")
    pins: list[PinRef] = Field(default_factory=list)
    min: VoltageBound | None = None
    max: VoltageBound | None = None
    measured_from: str = Field(
        default="GND", description="'GND', or the other pin of a pin-to-pin row.")
    page: int | None = Field(default=None, description="1-indexed page of the PDF sent.")


class PinLimitExtraction(BaseModel):
    """The pin-voltage rows of one part's two limit tables."""
    part_number: str = Field(description="Part number as on the datasheet.")
    package: str | None = Field(default=None, description="Package the pin numbers are for.")
    rows: list[LimitRow] = Field(default_factory=list)
    overall_confidence: str = Field(
        default="high", description="'high' for clean tables, 'low' when cells were inferred.")
    notes: str | None = Field(
        default=None, description="Ambiguities, expansions, unreadable cells.")


def _call(client: Any, **kw: Any) -> Any:
    """One structured-output request, streamed when the client can stream
    (a 32k ``max_tokens`` request is refused unstreamed; SR-2617). Without the SDK's
    retries: a request that timed out may have been billed, and the cap counts one."""
    if hasattr(client, "with_options"):
        client = client.with_options(max_retries=0)
    stream = getattr(getattr(client, "messages", None), "stream", None)
    if stream is None:
        return client.messages.parse(**kw)
    with stream(**kw) as s:
        return s.get_final_message()


def _prompt(part_number_hint: str | None, package_hint: str | None) -> str:
    prompt = ("Extract the pin-voltage rows of the Absolute Maximum Ratings and "
              "Recommended Operating Conditions tables from this datasheet.")
    hints = [h for h in (part_number_hint and f"Part: {part_number_hint}",
                         package_hint and f"Package: {package_hint}") if h]
    if hints:
        prompt += "\n\nExtract only this variant: " + "; ".join(hints) + "."
    return prompt


def request_params(pdf_bytes: bytes, *, model: str, max_tokens: int,
                   part_number_hint: str | None = None,
                   package_hint: str | None = None) -> dict:
    """The keyword arguments of one request, without ``output_format``."""
    return {
        "model": model, "max_tokens": max_tokens,
        "thinking": {"type": "adaptive"}, "output_config": {"effort": DEFAULT_EXTRACTION_EFFORT},
        "system": [{"type": "text", "text": SYSTEM_PROMPT,
                    "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": [
            {"type": "document", "source": {
                "type": "base64", "media_type": "application/pdf",
                "data": base64.standard_b64encode(pdf_bytes).decode("ascii")}},
            {"type": "text", "text": _prompt(part_number_hint, package_hint)}]}],
    }


def extract_pin_limits(pdf_path: Path | str, *, client: Any = None,
                       model: str = DEFAULT_MODEL,
                       max_tokens: int = DEFAULT_MAX_TOKENS,
                       part_number_hint: str | None = None,
                       package_hint: str | None = None) -> dict:
    """Run the extraction. Returns ``{ok, extraction | error, usage…}`` and
    never raises on an ordinary failure (no PDF, no SDK or key, refusal,
    truncation, a response that does not parse, API error). ``client`` is an
    ``anthropic.Anthropic``; built lazily when omitted."""
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return {"ok": False, "error": f"PDF not found: {pdf_path}"}
    try:
        from silkroute.parts.extraction.pdf_slicer import slice_datasheet, slice_to_pages
        pages = find_pin_limit_pages(pdf_path)
        pdf_bytes = (slice_to_pages(pdf_path, pages) if pages is not None
                     else slice_datasheet(pdf_path))
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    started = time.monotonic()
    try:
        response = _call(client, **request_params(
            pdf_bytes, model=model, max_tokens=max_tokens,
            part_number_hint=part_number_hint, package_hint=package_hint),
            output_format=PinLimitExtraction)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {getattr(e, 'message', e)}",
                "wall_seconds": round(time.monotonic() - started, 2), "model": model}
    usage = getattr(response, "usage", None)
    out = {"ok": False, "model": model,
           "wall_seconds": round(time.monotonic() - started, 2),
           "input_tokens": getattr(usage, "input_tokens", 0) or 0,
           "output_tokens": getattr(usage, "output_tokens", 0) or 0,
           "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
           "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
           "sliced_pages": [p + 1 for p in pages] if pages is not None else None}
    stop = getattr(response, "stop_reason", None)
    parsed = getattr(response, "parsed_output", None)
    if stop == "refusal" or not isinstance(parsed, PinLimitExtraction):
        return {**out, "error": ("no usable structured output: the model refused, was "
                                 f"cut off or answered off-schema (stop_reason {stop or '?'})")}
    if not any(r.pins and (r.min or r.max) for r in parsed.rows):
        return {**out, "error": ("the extraction gives no voltage limit for any pin; "
                                 "these pages hold no limit table the model could read")}
    return {**out, "ok": True, "extraction": parsed}


def _original_page(page: int | None, sliced: list[int] | None) -> int | None:
    """A 1-indexed page of the sliced PDF → the original PDF's page number."""
    if page is None or not sliced:
        return page
    return sliced[page - 1] if 1 <= page <= len(sliced) else None


def datasheet_limits(pdf_path: Path | str, *, mpn: str, cache_dir: Path | str | None = None,
                     package: str | None = None,
                     extractor: Callable[..., dict] | None = None):
    """``(PinLimitTable, None)`` or ``(None, reason)`` for one part.

    A table cached under ``cache_dir`` for ``mpn`` is returned without a
    model call (a hand-corrected one included); a fresh extraction is written
    there. ``extractor`` replaces :func:`extract_pin_limits` (tests, the CLI's
    usage recorder). Page numbers in the table are the original PDF's."""
    cached = PL.cache_path(cache_dir, mpn) if cache_dir is not None else None
    held = PL.find_cached(cached, mpn) if cached is not None else None
    if held is not None:
        try:
            return PL.load_limits_json(held), None
        except PL.PinLimitError as e:
            return None, f"cached table unusable: {e}"
    res = (extractor or extract_pin_limits)(Path(pdf_path), part_number_hint=mpn,
                                            package_hint=package)
    if not res.get("ok"):
        return None, res.get("error") or "extraction failed"
    try:
        table = _table(res, Path(pdf_path), mpn)
    except (PL.PinLimitError, TypeError, ValueError) as e:
        return None, f"extraction did not convert: {type(e).__name__}: {e}"
    if not table.pins:
        return None, "the extraction names no pin with a ground-referenced or pin-to-pin limit"
    if cached is not None:
        table.file = str(PL.save_limits(table, cached.parent))
    return table, None


def _table(res: dict, pdf_path: Path, mpn: str) -> PL.PinLimitTable:
    ex: PinLimitExtraction = res["extraction"]
    sliced = res.get("sliced_pages")
    rows = [{**r.model_dump(), "page": _original_page(r.page, sliced)} for r in ex.rows]
    printed = ex.part_number.strip()
    aliases = ([printed] if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", printed)
               and PL.normalize_mpn(printed) != PL.normalize_mpn(mpn) else [])
    return PL.table_from_rows(
        rows, mpn=mpn, aliases=aliases,
        detail=(f"extracted from {pdf_path.name}"
                + (f" pages {sliced}" if sliced else "")
                + f" by {res.get('model') or 'model ?'}; confidence "
                  f"{ex.overall_confidence}; part as printed {printed!r}"
                + (f", package {ex.package}" if ex.package else "")),
        notes=[ex.notes] if ex.notes else [])
