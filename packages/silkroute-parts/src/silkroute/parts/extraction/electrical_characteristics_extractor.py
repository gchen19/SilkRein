"""#462 — datasheet PDF → the electrical-characteristics table.

A fifth LLM pass beside :mod:`.pin_limit_extractor`, with the same never-raise
result shape. It sends one streamed request and never repeats it (:func:`_call`).
It sends only the pages that hold the table (:func:`find_ec_pages`).

The result is written as ``kicad_mcp.electrical_characteristics/1`` JSON
(:mod:`.electrical_characteristics`) keyed by MPN, unreviewed, so a part is
billed once and the file can be read and corrected by hand before
``triage_parts`` trusts it. The model pass has not been benched: no API key
was available when it was written (see the #462 PR).
"""
from __future__ import annotations

import base64
import re
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from silkroute.core.pin_limits import find_cached
from silkroute.parts.datasheets.resolvers import ti_ldo_families
from silkroute.parts.extraction import electrical_characteristics as EC
from silkroute.parts.extraction.model_config import (
    DEFAULT_EXTRACTION_EFFORT,
    DEFAULT_EXTRACTION_MODEL,
)
from silkroute.parts.footprints.triage_conditions import measured_at_problems

__all__ = ["ECExtraction", "datasheet_characteristics", "extract_electrical_characteristics",
           "find_ec_pages", "page_texts", "pick_ec_pages"]

DEFAULT_MODEL = DEFAULT_EXTRACTION_MODEL
DEFAULT_MAX_TOKENS = 32000
MAX_PAGES = 10
FALLBACK_FRONT_PAGES = 10

_HEADING = re.compile(r"electrical\s*characteristics|electrical\s*specifications"
                      r"|dc\s*characteristics|ac\s*characteristics", re.IGNORECASE)
# the column header every vendor prints over the table, a footnote mark allowed:
# "MIN TYP(1) MAX" (OPA2350) was no header, and its ten front pages were sent
_NOTE = r"(?:\s*\(\d+\))?"
_COLUMNS = re.compile(rf"\bmin\.?{_NOTE}\s+typ\.?{_NOTE}\s+max\b|\bmin\s*/\s*typ\s*/\s*max\b"
                      rf"|\btyp\.?{_NOTE}\s+max\.?{_NOTE}\s+unit", re.IGNORECASE)
_REVISION = re.compile(r"revision\s*history|document\s*revision|changes\s*from\s*revision",
                       re.IGNORECASE)
_TOC = re.compile(r"table\s*of\s*contents", re.IGNORECASE)
_LEADER = re.compile(r"\.{6,}|(?:\. ){6,}")


def _quantity_lines() -> str:
    how = {"text": "in text", "": "a plain number"}
    return "\n".join(f"- {k}: {d} ({how.get(kind) or how.get(u) or f'unit {u}'})"
                     for k, (u, kind, d) in EC.QUANTITIES.items())


SYSTEM_PROMPT = f"""\
You extract the electrical-characteristics table of an integrated circuit \
from its datasheet. Your output replaces a distributor's parametrics when a \
part is chosen, so a value you invent is worse than one you omit.

WHERE TO LOOK
- The "Electrical Characteristics" table (also "Electrical Specifications", \
"DC/AC Characteristics"), including every sub-table for another supply \
voltage or temperature range. Ignore Absolute Maximum Ratings and \
typical-performance graphs.
- On the same pages, take the input and output voltage limits and the operating \
temperature from Recommended Operating Conditions, theta_ja from Thermal \
Information, and the ratings of a MOSFET, an inductor or an isolated part from its \
rating table, never from a damage limit of any other part. A row that gives the \
lowest and the highest input voltage is two rows, input_voltage_min and \
input_voltage_max.

ONE ROW PER TABLE ROW (per line of numbers)
- parameter: the row's own words; symbol: its symbol ("GBW", "VOS"), or null.
- min, typ, max: the numbers in those columns, in the row's unit. A missing \
cell is null; never fill one from another column. A "±1.5" max is 1.5 with \
the magnitude meant, and so is a signed current: -10 typ, -35 max is 10 and 35. \
Keep the row's unit as printed ("MHz", "nV/√Hz", "µA", "dB", "mV").
- conditions: the test conditions that apply to the row, in the datasheet's \
words, including the table-wide ones in its header ("VS = 5 V, TA = 25 °C") and \
the temperature range when the row is over temperature. A condition of the \
row's own replaces the header's for the same symbol. A footnote on a column's \
header is a condition of that column: under "TYP(1)" with "(1) VS = 5 V", a row \
that has only a typ was measured at VS = 5 V, whatever the header's range.
- measured_at: those same conditions as numbers, one entry per condition, with \
one of these names: {', '.join(f'{k} ({w})' for k, w in EC.CONDITION_WORDS.items())}. \
min and max are the ends of the range, equal for a single value, null for an open \
end ("VOUT ≥ 1.8 V": min 1.8, max null), in the unit as printed. Leave out a \
condition that is no number ("VIN = VOUT + 0.3 V") or not stated.
- quantity: one of the keys below when the row measures it, else null. A row \
measured over the full temperature range is a separate row with the same key. A \
CMRR or PSRR printed in µV/V is null: only dB converts.
- text: for a key marked "in text", the answer in words, with min, typ, max and \
unit left out; else null.
{_quantity_lines()}
- page: the page number of the PDF you were given, counting from 1.

DO NOT
- Do not read a value from a graph.
- Do not include rows for a part or package other than the one asked for.
- If a cell is unreadable, leave it null and say so in notes.
"""


def _usable_text(text: str) -> bool:
    return not (_TOC.search(text) or _REVISION.search(text)
                or len(_LEADER.findall(text)) >= 5)


def pick_ec_pages(texts: list[str], limit: int = MAX_PAGES) -> list[int]:
    """0-indexed pages to send, from each page's extracted text.

    A page with a table heading AND a ``MIN TYP MAX`` column header starts a
    run, and the run goes on while the following pages carry the column
    header (the table spans pages). A contents or revision-history page is
    never picked. No heading anywhere: every column-header page. Neither: the
    first :data:`FALLBACK_FRONT_PAGES`. At most ``limit``: :func:`left_out_pages`
    says what that cuts."""
    cols = [bool(_COLUMNS.search(t)) and _usable_text(t) for t in texts]
    starts = [i for i, t in enumerate(texts) if cols[i] and _HEADING.search(t)]
    chosen: list[int] = []
    for s in starts:
        i = s
        while i < len(texts) and (i == s or cols[i]) and len(chosen) < limit:
            if i not in chosen:
                chosen.append(i)
            i += 1
    if not chosen:
        chosen = [i for i, c in enumerate(cols) if c][:limit]
    if not chosen:
        chosen = list(range(min(len(texts), FALLBACK_FRONT_PAGES)))
    return sorted(chosen)


def left_out_pages(texts: list[str]) -> list[int]:
    """The table pages past :data:`MAX_PAGES`, which :func:`pick_ec_pages` leaves out."""
    return sorted(set(pick_ec_pages(texts, len(texts))) - set(pick_ec_pages(texts)))


def page_texts(pdf_path: Path | str) -> list[str] | None:
    """Each page's text, or ``None`` for an unreadable PDF."""
    from pypdf import PdfReader
    try:
        return list(iter_page_texts(PdfReader(str(pdf_path))))
    except Exception:
        return None


def iter_page_texts(reader: Any) -> Iterator[str]:
    """Each page's text, read only as far as it is asked for."""
    from silkroute.parts.extraction.pin_function_extractor import _join_letter_spacing
    return (_page_text(page, _join_letter_spacing) for page in reader.pages)


def find_ec_pages(pdf_path: Path | str) -> list[int] | None:
    """:func:`pick_ec_pages` on a PDF, or ``None`` for an unreadable one."""
    texts = page_texts(pdf_path)
    return None if texts is None else pick_ec_pages(texts)


def _page_text(page: Any, join: Callable[[str], str]) -> str:
    """One page's text, ``""`` when pypdf cannot read it."""
    try:
        return join(page.extract_text() or "")
    except Exception:
        return ""


class ECCondition(BaseModel):
    """One test condition as numbers (#590)."""
    name: str = Field(description="One of the listed condition names.")
    min: float | None = None
    max: float | None = None
    unit: str = Field(description="The unit as printed.")


class ECRow(BaseModel):
    quantity: str | None = Field(default=None, description="A listed quantity key, or null.")
    parameter: str = Field(description="The row's own words.")
    symbol: str | None = None
    min: float | None = None
    typ: float | None = None
    max: float | None = None
    unit: str = Field(default="", description="The row's unit as printed.")
    conditions: str | None = Field(default=None, description="Test conditions of the row.")
    measured_at: list[ECCondition] = Field(
        default_factory=list, description="The same conditions as numbers.")
    text: str | None = Field(default=None, description="The answer of a key in text.")
    page: int | None = Field(default=None, description="1-indexed page of the PDF sent.")


class ECExtraction(BaseModel):
    """The rows of one part's electrical-characteristics table."""
    part_number: str = Field(description="Part number as on the datasheet.")
    rows: list[ECRow] = Field(default_factory=list)
    overall_confidence: str = Field(
        default="high", description="'high' for clean tables, 'low' when cells were inferred.")
    notes: str | None = Field(default=None, description="Ambiguities, unreadable cells.")


def _call(client: Any, **kw: Any) -> Any:
    """One streamed request. Not with the SDK's ``output_format``: it parses the text
    before the usage arrives, so an answer cut off at ``max_tokens`` would raise and
    leave a billed call without its cost. And without the SDK's retries: a request that
    timed out may have been billed, and two more of it would cost three times the cap."""
    if hasattr(client, "with_options"):
        client = client.with_options(max_retries=0)
    with client.messages.stream(**kw) as s:
        return s.get_final_message()


def _parsed(response: Any) -> ECExtraction | None:
    text = "".join(b.text for b in response.content if b.type == "text")
    try:
        return ECExtraction.model_validate_json(text)
    except ValidationError:
        return None


def request_params(pdf_bytes: bytes, *, model: str, max_tokens: int,
                   part_number_hint: str | None = None) -> dict:
    """The keyword arguments of one request."""
    from anthropic import transform_schema
    prompt = "Extract the electrical-characteristics table from this datasheet."
    if part_number_hint:
        prompt += f"\n\nExtract only this variant: Part: {part_number_hint}."
    return {
        "model": model, "max_tokens": max_tokens,
        "thinking": {"type": "adaptive"}, "output_config": {
            "effort": DEFAULT_EXTRACTION_EFFORT,
            "format": {"type": "json_schema", "schema": transform_schema(ECExtraction)}},
        "system": [{"type": "text", "text": SYSTEM_PROMPT,
                    "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": [
            {"type": "document", "source": {
                "type": "base64", "media_type": "application/pdf",
                "data": base64.standard_b64encode(pdf_bytes).decode("ascii")}},
            {"type": "text", "text": prompt}]}],
    }


def extract_electrical_characteristics(
        pdf_path: Path | str, *, client: Any = None, model: str = DEFAULT_MODEL,
        max_tokens: int = DEFAULT_MAX_TOKENS, part_number_hint: str | None = None,
        pages: list[int] | None = None) -> dict:
    """Run the extraction on ``pages`` (0-indexed; default
    :func:`find_ec_pages`). Returns ``{ok, extraction | error, usage…}`` and
    never raises on an ordinary failure (no PDF, no SDK or key, refusal,
    truncation, a response that does not parse, API error). ``usage_unknown`` marks a
    call that failed after it was sent: it may have been billed."""
    pdf_path = Path(pdf_path)
    if not pdf_path.is_file():
        return {"ok": False, "error": f"PDF not found: {pdf_path}"}
    try:
        from silkroute.parts.extraction.pdf_slicer import slice_datasheet, slice_to_pages
        pages = find_ec_pages(pdf_path) if pages is None else pages
        pdf_bytes = (slice_to_pages(pdf_path, pages) if pages is not None
                     else slice_datasheet(pdf_path))
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        request = request_params(pdf_bytes, model=model, max_tokens=max_tokens,
                                 part_number_hint=part_number_hint)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    started = time.monotonic()
    try:
        response = _call(client, **request)
    except Exception as e:
        # An error status is an answer that bills nothing; a stream cut short has 200.
        return {"ok": False, "error": f"{type(e).__name__}: {getattr(e, 'message', e)}",
                "usage_unknown": getattr(e, "status_code", 200) < 400,
                "wall_seconds": round(time.monotonic() - started, 2), "model": model}
    usage = getattr(response, "usage", None)
    stop = getattr(response, "stop_reason", None)
    out = {"ok": False, "model": model,
           "usage_unknown": stop is None,       # the stream ended before its last count
           "wall_seconds": round(time.monotonic() - started, 2),
           "input_tokens": getattr(usage, "input_tokens", 0) or 0,
           "output_tokens": getattr(usage, "output_tokens", 0) or 0,
           "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
           "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0) or 0,
           "sliced_pages": [p + 1 for p in pages] if pages is not None else None}
    parsed = _parsed(response)
    if stop == "refusal" or parsed is None:
        return {**out, "error": ("no usable structured output: the model refused, was "
                                 f"cut off or answered off-schema (stop_reason {stop or '?'})")}
    if not parsed.rows:
        return {**out, "error": "the extraction gives no row; these pages hold no table "
                                "the model could read"}
    return {**out, "ok": True, "extraction": parsed}


def _original_page(page: int | None, sliced: list[int] | None) -> int | None:
    if page is None or not sliced:
        return page
    return sliced[page - 1] if 1 <= page <= len(sliced) else None


def _measured_at(row: ECRow) -> tuple[dict, list[str]]:
    """The row's conditions as the file keeps them, and a line for each one left out:
    unknown, given twice with other numbers, or without a usable number."""
    left: list[str] = []
    seen: dict[str, list[dict]] = {}
    for c in row.measured_at:
        d = c.model_dump(exclude={"name"})
        if problems := measured_at_problems({c.name: d}):
            left += [f"{row.parameter}: condition left out ({p})" for p in problems]
        elif d not in seen.setdefault(c.name, []):
            seen[c.name].append(d)
    left += [f"{row.parameter}: condition left out ({k}: given twice)"
             for k, ds in seen.items() if len(ds) > 1]
    out = {k: ds[0] for k, ds in seen.items() if len(ds) == 1}
    return out, left


def _aliases(printed: str, mpn: str) -> list[str]:
    """The part number a datasheet prints, as another name of ``mpn``'s table: only one
    that says more than ``mpn``. A family's name, ``TPS7A20`` for a TPS7A2033, would give
    this part's output voltage to every other part of the family."""
    name, part = EC.normalize_mpn(printed), EC.normalize_mpn(mpn)
    more = name.startswith(part) and name != part and name not in ti_ldo_families(part)
    return [printed] if more and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", printed) else []


def table_from_extraction(res: dict, *, mpn: str,
                          pdf_name: str = "") -> tuple[EC.ECTable, list[str]]:
    """An extraction → an unreviewed :class:`ECTable`, and one line per row
    dropped because it does not validate (an unknown quantity is kept as a
    plain row; a row with no number, bad order or a wrong unit is dropped)."""
    ex: ECExtraction = res["extraction"]
    sliced = res.get("sliced_pages")
    kept: list[dict] = []
    dropped: list[str] = []
    for r in ex.rows:
        measured_at, left = _measured_at(r)
        dropped += left
        row = {**r.model_dump(), "measured_at": measured_at or None,
               "page": _original_page(r.page, sliced)}
        if row["quantity"] not in (None, *EC.QUANTITIES):
            row["quantity"] = None
        problems = EC.validate_table({"format": EC.EC_FORMAT, "mpn": mpn, "parameters": [row]})
        if problems and row["quantity"] is not None:
            problems = EC.validate_table({"format": EC.EC_FORMAT, "mpn": mpn,
                                          "parameters": [{**row, "quantity": None}]})
            if not problems:
                dropped.append(f"{r.parameter}: kept without its quantity ({r.unit!r})")
                row["quantity"] = None
        if problems:
            dropped.append(f"{r.parameter}: dropped ({'; '.join(problems)})")
            continue
        kept.append(row)
    printed = ex.part_number.strip()
    table = EC.table_from_dict({
        "format": EC.EC_FORMAT, "mpn": mpn, "aliases": _aliases(printed, mpn), "reviewed": False,
        "origin": "datasheet extraction (LLM)",
        "detail": (f"extracted from {pdf_name or 'a datasheet'}"
                   + (f" pages {sliced}" if sliced else "")
                   + f" by {res.get('model') or 'model ?'}; confidence "
                     f"{ex.overall_confidence}; part as printed {printed!r}"),
        "notes": [n for n in [ex.notes, *dropped] if n], "parameters": kept})
    return table, dropped


def datasheet_characteristics(pdf_path: Path | str, *, mpn: str,
                              cache_dir: Path | str | None = None,
                              extractor: Callable[..., dict] | None = None):
    """``(ECTable, None)`` or ``(None, reason)`` for one part.

    A table cached under ``cache_dir`` for ``mpn`` is returned without a
    model call (a hand-corrected one included); a fresh extraction is written
    there. ``extractor`` replaces :func:`extract_electrical_characteristics`."""
    cached = EC.cache_path(cache_dir, mpn) if cache_dir is not None else None
    held = find_cached(cached, mpn) if cached is not None else None
    if held is not None:
        try:
            return EC.load_ec_json(held), None
        except EC.ECError as e:
            return None, f"cached table unusable: {e}"
    res = (extractor or extract_electrical_characteristics)(Path(pdf_path),
                                                            part_number_hint=mpn)
    if not res.get("ok"):
        return None, res.get("error") or "extraction failed"
    try:
        table, _ = table_from_extraction(res, mpn=mpn, pdf_name=Path(pdf_path).name)
    except (EC.ECError, TypeError, ValueError) as e:
        return None, f"extraction did not convert: {type(e).__name__}: {e}"
    if cached is not None:
        table.file = str(EC.save_ec(table, cached.parent))
    return table, None
