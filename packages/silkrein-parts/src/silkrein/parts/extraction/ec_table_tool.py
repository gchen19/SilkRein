"""#592 — one part's number → a cached electrical-characteristics table.

The two calls behind the ``extract_electrical_characteristics`` and
``save_electrical_characteristics`` MCP tools. ``triage_parts`` reads tables in
the ``kicad_mcp.electrical_characteristics/1`` format
(:mod:`.electrical_characteristics`); this module is how an agent gets one.

:func:`get_table` finds the datasheet, picks the pages that hold the table and
stops there: it returns those pages' text, what a row may hold, and what the
model pass would cost. From there a table comes about in one of two ways:

* **No key.** The calling agent reads the pages, fills in the rows and hands them
  to :func:`save_filled_table`.
* **Paid.** :func:`get_table` again with ``confirm_spend=True`` and a ``max_usd``
  that covers the worst case runs, once and only if its table can be written,
  :func:`.electrical_characteristics_extractor.extract_electrical_characteristics`.

Both ways the table is validated, its numbers are looked for on the page each row
names (:func:`check_numbers`), and it is written ``reviewed: false``. A table that
is already there is only replaced when ``overwrite`` says so.

How well the model pass did on ten datasheets is in LIMITATIONS.md ("Datasheet
tables an agent can make").
"""
from __future__ import annotations

import hashlib
import re
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, NamedTuple

from silkrein.core.pin_limits import find_cached, normalize_mpn
from silkrein.parts.datasheets.resolvers import splits_a_package, ti_ldo_families
from silkrein.parts.extraction import bench_cost
from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL
from silkrein.parts.extraction.pdf_text import PdfText
from silkrein.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    SENSED,
    header_gaps,
    read_conditions,
    span_text,
)

__all__ = ["check_numbers", "estimate", "get_table", "save_filled_table"]

#: Output of one table with its thinking. A guess (the pin-limit pass uses the same
#: figure): this pass has no recorded run. Only the worst case gates spending.
TYPICAL_OUTPUT_TOKENS = 6000
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?|\.\d+")
_NAME = re.compile(r"[A-Z0-9]+(?:[-./][A-Z0-9]+)*")
_BY_HAND = ("call again with datasheet_url=<a link to the PDF itself>, or download it in a "
            "browser and pass pdf_path=<the file>")


# --- the datasheet ----------------------------------------------------------

def _candidate_urls(mpn: str, manufacturer: str | None,
                    supply: Callable[..., dict]) -> list[tuple[str, str]]:
    """``(url, where it came from)``: the distributors' own links first, then the
    manufacturer's URL patterns. Mouser's data may be shown but not stored, so its
    link is used here and goes into no file."""
    from silkrein.parts.datasheets import resolve
    from silkrein.parts.extraction.generate_part_result import infer_manufacturer

    key = normalize_mpn(mpn)
    offers = [o for o in supply(mpn, sources=["digikey", "mouser"],
                                manufacturer=manufacturer).get("offers", [])
              if normalize_mpn(o.get("mpn")).startswith(key)]
    offers.sort(key=lambda o: normalize_mpn(o.get("mpn")) != key)     # the exact part first
    maker = manufacturer or next(
        (o["manufacturer"] for o in offers if o.get("manufacturer")), None)
    found = [(o["datasheet_url"], f"{o['source']} listing of {o['mpn']}")
             for o in offers if o.get("datasheet_url")]
    maker = maker or infer_manufacturer(mpn)
    found += [(u, f"URL pattern of {maker}") for u in resolve(mpn, maker or "")]
    return list({u: (u, why) for u, why in reversed(found)}.values())[::-1]


def _download(link: str, pdf: Path, fetch: Callable[..., Any]) -> str | None:
    """``link`` at ``pdf``, or why not. A file already there is only replaced by one
    that opens."""
    new = pdf.with_suffix(".new")
    got = fetch(link, new, overwrite=True)
    if not got.ok:
        return got.error
    if not X.page_texts(new):
        new.unlink()
        return "not a readable PDF"
    new.replace(pdf)
    return None


def _find_pdf(mpn: str, cache_dir: Path, *, url: str | None, pdf_path: str | None,
              manufacturer: str | None, supply: Callable[..., dict],
              fetch: Callable[..., Any]) -> dict:
    """``{pdf, source}`` or ``{error}``; a download is kept beside the tables."""
    if pdf_path:
        pdf = Path(pdf_path).expanduser()
        return ({"pdf": pdf, "source": "pdf_path"} if pdf.is_file()
                else {"error": f"pdf_path: no such file {pdf_path}"})
    pdf = cache_dir / f"{normalize_mpn(mpn)}.datasheet.pdf"
    if pdf.is_file() and not url:
        return {"pdf": pdf, "source": "downloaded earlier"}
    tried = []
    for link, why in [(url, "datasheet_url")] if url else _candidate_urls(
            mpn, manufacturer, supply):
        problem = _download(link, pdf, fetch)
        if problem is None:
            return {"pdf": pdf, "source": f"{link} ({why})"}
        tried.append(f"{link} ({why}): {problem}")
    if not tried:
        tried = [("no distributor listing gave a link, and there is no URL pattern for "
                  f"{manufacturer or 'its manufacturer'}")]
    return {"error": f"no datasheet PDF for {mpn}: {_BY_HAND}", "tried": tried}


def _is_name(token: str, part: str, first: str) -> bool:
    """Is ``token`` the part number ``part``, or its family? A family is what is left
    without the order suffix: ``TLV9062`` of ``TLV9062IDR``, ``LMV358A`` of
    ``LMV358AIDR``, ``LP5907MFX`` (``first``) of ``LP5907MFX-3.3``, ``TPS7A20`` of
    ``TPS7A2033PDBVR``. Not ``STM32`` of ``STM32F407VET6``, and not ``TPS2553D`` of
    ``TPS2553DBVR``, whose D is its package's."""
    if token in (part, first) or token in ti_ldo_families(part):
        return True
    rest = part[len(token):]
    kept, cut = (len(re.findall(r"\d", s)) for s in (token, rest))
    return (part.startswith(token) and not rest[0].isdigit() and kept > 0
            and (kept >= 3 or cut < 3) and not splits_a_package(token, part))


def _wrong_datasheet(mpn: str, texts: Iterable[str]) -> list[str]:
    """A warning when the PDF prints neither ``mpn`` nor its family as a word of its
    own: a listing's link can lead to another part's datasheet."""
    part, first = normalize_mpn(mpn), normalize_mpn(re.split(r"[^\w.]", mpn.strip())[0])
    first = first if re.search(r"[A-Z]", first) and re.search(r"\d", first) else part
    for text in texts:
        words = {w for run in _NAME.findall(text.upper()) for w in (run, *re.split("[-./]", run))}
        if any(len(w) > 3 and _is_name(w, part, first) for w in map(normalize_mpn, words)):
            return []
    return [f"the PDF does not print {mpn}'s name: check that it is the right datasheet"]


# --- pages ------------------------------------------------------------------

def _open(pdf: Path | str) -> Any:
    from pypdf import PdfReader
    return PdfReader(str(pdf))


class _PageText(NamedTuple):
    """Only ``columns`` shows whether a lone number is a MIN, a TYP or a MAX. ``joins``
    says that cells in it may have run together (:meth:`~.pdf_text.PdfText.columns`)."""

    columns: str
    plain: str
    joins: bool


def _read_pages(pdf: Path | str, numbers: Iterable[int]) -> dict[int, _PageText]:
    """``{page from 1: its text}``"""
    pages, out = PdfText(pdf), {}
    for n in numbers:
        text, joins = pages.columns(n - 1)
        lines = "\n".join(ln.rstrip() for ln in text.splitlines())
        out[n] = _PageText(re.sub(r"\n{3,}", "\n\n", lines), pages.plain(n - 1), joins)
    return out


def _page_problem(pages: Any, count: int) -> str | None:
    if (not isinstance(pages, list) or not pages or len(pages) > X.MAX_PAGES
            or any(isinstance(p, bool) or not isinstance(p, int) or not 1 <= p <= count
                   for p in pages)):
        return (f"pages: give 1 to {X.MAX_PAGES} page numbers from 1 to {count}, "
                f"not {pages!r}")
    return None


def _images(pdf: Path, pages: list[int], cache_dir: Path, key: str) -> dict:
    from silkrein.parts.extraction.generate import _render_pdf_page_to_png
    try:
        return {"page_images": [
            str(_render_pdf_page_to_png(pdf, p, cache_dir / f"{key}.page-{p}.png"))
            for p in pages]}
    except (OSError, RuntimeError) as e:
        return {"page_images": [], "page_images_error": str(e)}


# --- checks and cost --------------------------------------------------------

def _numbers(text: str) -> set[float]:
    return {float(m.replace(",", "")) for m in _NUMBER.findall(text)}


def _claims(r: dict) -> list[tuple[str, float]]:
    """``(where, number)`` for every number a row takes from its page, unsigned."""
    ends = [(f"measured_at.{k}", d[b]) for k, d in (r.get("measured_at") or {}).items()
            for b in ("min", "max") if d.get(b) is not None]
    return [*((b, abs(r[b])) for b in ("min", "typ", "max") if r.get(b) is not None),
            *(("conditions", v) for v in sorted(_numbers(r.get("conditions") or ""))),
            *dict.fromkeys((where, abs(v)) for where, v in ends)]


#: ``TA = 25``, ``VR > 2.5``: a condition of the page's line, and no cell of its table.
_STATED = re.compile(r"[=<>≤≥]\s*[-+±\u2013\u2212]?\s*\d[\d.,]*")


def _joined(r: dict, page: _PageText) -> set[float]:
    """The row's own numbers that its page has only run together, as pypdf reads some tables:
    178 and 350 as 178350 (#821). They count on a line with the row's name or symbol alone,
    and not as a number of its conditions, nor as one that the page gives after an equals
    sign: 2 and 5 are not the 25 of ``TA = 25 °C``."""
    if not page.joins:
        return set()
    names = [re.compile(r"(?<!\w)" + r"\s*".join(map(re.escape, "".join(n.split()))) + r"(?!\w)",
                        re.IGNORECASE) for n in (r["parameter"], r.get("symbol")) if n]
    printed = {v for ln in page.columns.splitlines() if any(n.search(ln) for n in names)
               for v in _numbers(_STATED.sub(" ", ln))}
    printed -= {v for where, v in _claims(r) if where not in ("min", "typ", "max")}
    cells = [abs(r[b]) for b in ("min", "typ", "max") if r.get(b) is not None]
    runs = [cells[i:j] for i in range(len(cells)) for j in range(i + 2, len(cells) + 1)]
    return {v for run in runs if _number("".join(f"{v:g}" for v in run)) in printed for v in run}


def _number(text: str) -> float | None:
    return float(text) if _NUMBER.fullmatch(text) else None


def _on_page(where: str, v: float, printed: set[float], joined: set[float]) -> bool:
    """A supply from rail to rail may be printed by its half: ±2.5 V is 5 V."""
    return v in printed or (where == "measured_at.vs" and v / 2 in printed) \
        or (where in ("min", "typ", "max") and v in joined)


def _disagree(rows: list[dict]) -> list[dict]:
    """Where a row's ``measured_at`` is not what its own ``conditions`` say. Triage
    believes ``measured_at``, so a slip there would go unseen."""
    out = []
    for i, r in enumerate(rows):
        said, numbers = (read_conditions(*a).spans for a in (
            (r.get("conditions"),), (None, r.get("measured_at"))))
        out += [{"row": i, "parameter": r["parameter"], "condition": k,
                 "conditions": span_text(said[k], CONDITION_UNITS[k]),
                 "measured_at": span_text(numbers[k], CONDITION_UNITS[k])}
                for k in numbers if k in said and said[k] != numbers[k]]
    return out


def _not_stated(rows: list[dict]) -> dict[str, list[int]]:
    """``{condition: rows}`` that lack it (:func:`header_gaps`)."""
    out: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        for word in header_gaps(r["quantity"], read_conditions(
                r.get("conditions"), r.get("measured_at"))):
            out.setdefault(word, []).append(i)
    return out


def _unlabelled(rows: list[dict]) -> list[dict]:
    """Rows without a ``quantity`` that have the name and the symbol of a row with one, and
    a unit that suits it: the noise at 1 kHz beside the noise at 10 kHz. Triage does not
    read them."""
    def name(r: dict) -> tuple[str, str]:
        return " ".join(r["parameter"].casefold().split()), (r.get("symbol") or "").casefold()

    known: dict[tuple[str, str], set[str]] = {}
    for r in rows:
        if r["quantity"] in EC.QUANTITIES:
            known.setdefault(name(r), set()).add(r["quantity"])
    return [{"row": i, "parameter": r["parameter"], "quantity": q}
            for i, r in enumerate(rows) if r["quantity"] is None
            for q in sorted(known.get(name(r), ()))
            if not EC.validate_table({"format": EC.EC_FORMAT, "mpn": "X",
                                      "parameters": [{**r, "quantity": q}]})]


def check_numbers(rows: list[dict], pdf: Path | str) -> dict:
    """Is each row's min / typ / max, and each number in its conditions (the text's and
    ``measured_at``'s), printed on the page the row names? The sign is not compared.
    ``conditions_disagree`` lists where the two tell different things, and
    ``conditions_not_stated`` the rows without a supply or ambient (:func:`header_gaps`),
    ``quantity_left_out`` the rows without the key of their like (:func:`_unlabelled`), and
    ``senses_not_stated`` the switch current limits that do not say which current they limit.

    This finds a number that is not on the page. Without poppler it takes a row's cells that
    ran together on their line for printed (:func:`_joined`). It does not find a printed number
    put in the wrong row, column or unit, or with the wrong sign."""
    texts = _read_pages(pdf, sorted({r["page"] for r in rows if r.get("page")}))
    printed = {n: _numbers(t.columns) | _numbers(t.plain) for n, t in texts.items()}
    wanted = [(i, r, where, v) for i, r in enumerate(rows) if r.get("page")
              for where, v in _claims(r)]
    return {"checked": len(wanted),
            "not_on_page": [{"row": i, "parameter": r["parameter"], "page": r["page"],
                             "where": where, "value": v}
                            for i, r, where, v in wanted
                            if not _on_page(where, v, printed[r["page"]],
                                            _joined(r, texts[r["page"]]))],
            "conditions_disagree": _disagree(rows), "conditions_not_stated": _not_stated(rows),
            "quantity_left_out": _unlabelled(rows),
            "senses_not_stated": [i for i, r in enumerate(rows)
                                  if r["quantity"] == SENSED and not r.get("senses")],
            "rows_without_page": [i for i, r in enumerate(rows) if not r.get("page")]}


def _check_lines(check: dict) -> list[str]:
    """What :func:`check_numbers` found, as lines for a reader of the table."""
    lines = [(f"{m['parameter']}: {m['where']} {m['value']:g} is not in the text of page "
              f"{m['page']}") for m in check["not_on_page"]]
    lines += [(f"{m['parameter']}: measured_at gives {m['condition']} as {m['measured_at']}, "
               f"its conditions as {m['conditions']}") for m in check["conditions_disagree"]]
    lines += [(f"{m['parameter']} (row {m['row']}): has no quantity, and a row of the same name "
               f"is {m['quantity']}, so triage does not see this one")
              for m in check["quantity_left_out"]]
    if check["rows_without_page"]:
        lines.append(f"{len(check['rows_without_page'])} rows name no page, so their numbers "
                     "were not looked up")
    return lines


def _header_lines(check: dict) -> list[str]:
    """For the caller, who can still add it; the table's reader sees the row itself."""
    lines = [(f"rows {', '.join(map(str, rows))} do not say at which {word} they were "
              "measured: if the table's header does, add it to each")
             for word, rows in check["conditions_not_stated"].items()]
    if unsaid := check["senses_not_stated"]:
        lines.append(f"rows {', '.join(map(str, unsaid))} do not say whether the peak or the "
                     "valley current is limited: if the datasheet does, add senses to each")
    return lines


def estimate(n_pages: int, model: str) -> dict:
    """What the model pass on ``n_pages`` would cost; calls nothing. ``usd_worst``
    is a full ``max_tokens`` of output on an estimated input."""
    tokens = bench_cost.SYSTEM_PROMPT_TOKENS + n_pages * bench_cost.TOKENS_PER_PAGE
    typical, worst = (bench_cost.usd(model, tokens, out)
                      for out in (TYPICAL_OUTPUT_TOKENS, X.DEFAULT_MAX_TOKENS))
    return {"model": model, "pages": n_pages, "input_tokens": tokens,
            "usd_typical": None if typical is None else round(typical, 3),
            "usd_worst": None if worst is None else round(worst, 3)}


def _why_not_spend(cost: dict, confirm: bool, max_usd: float | None) -> str | None:
    if not confirm or max_usd is None:
        return "the model pass needs confirm_spend=True and max_usd"
    if cost["usd_worst"] is None:
        return f"no price on file for {cost['model']}, so max_usd cannot be held"
    if not max_usd >= cost["usd_worst"]:            # so that a NaN is refused
        return f"max_usd {max_usd:g} is below the worst case, {cost['usd_worst']:g}"
    return bench_cost.auth_problem()


def cannot_write(directory: Path) -> str | None:
    """Why no table can be written to ``directory``, which is made if it is missing. To
    ask before a paid call: its answer would be lost."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=directory) as f:
            f.write(b"x")
    except OSError as e:
        return f"nothing can be written to {directory}: {type(e).__name__}: {e.strerror or e}"
    return None


# --- the two calls ----------------------------------------------------------

def _table_result(table: EC.ECTable, path: Path | str, **more: Any) -> dict:
    return {"ok": True, **more, "table_path": str(path), "reviewed": table.reviewed,
            "rows": len(table.parameters),
            "quantities": sorted({r["quantity"] for r in table.parameters}
                                 & EC.QUANTITIES.keys()),
            "next": ("triage_parts(..., electrical_characteristics_dir=<the same directory>), "
                     "with an operating_point in its spec: each value is then judged where "
                     "the project runs the part")}


def _held(mpn: str, cache_dir: Path) -> dict | None:
    """The table ``triage_parts`` would already use for ``mpn``, or why the file
    with its name cannot be read."""
    path = find_cached(EC.cache_path(cache_dir, mpn), mpn)
    if path is not None:
        try:
            return _table_result(EC.load_ec_json(path), path, status="cached", match="exact")
        except EC.ECError as e:
            return {"ok": False, "error": (f"the table held for {mpn} cannot be used: {e}. "
                                           "Correct it, or pass overwrite=True")}
    hits = EC.match_tables([mpn], EC.load_ec_dir(cache_dir)[0]) if cache_dir.is_dir() else []
    return (_table_result(hits[0][0], hits[0][0].file, status="cached", match=hits[0][1],
                          table_mpn=hits[0][0].mpn) if hits else None)


def _near_held(mpn: str, cache_dir: Path) -> list[str]:
    """That a table held under a shorter number is not taken for ``mpn``'s, and why."""
    near = EC.near([mpn], EC.load_ec_dir(cache_dir)[0]) if cache_dir.is_dir() else None
    return [f"the table held for {near.table.mpn} is not used: {near.why()}"] if near else []


def _write(table: EC.ECTable, cache_dir: Path, check: dict) -> Path:
    """Save ``table`` with what the number check found in its notes. A table held
    under the name of before #581 goes: two tables of one MPN are read as one."""
    table.notes += _check_lines(check)
    old = find_cached(EC.cache_path(cache_dir, table.mpn), table.mpn)
    path = EC.save_ec(table, cache_dir)
    if old is not None and old != path:
        old.unlink()
    return path


def get_table(part_number: str, cache_dir: Path | str, *, datasheet_url: str | None = None,
              pdf_path: str | None = None, manufacturer: str | None = None,
              pages: list[int] | None = None, page_images: bool = False,
              confirm_spend: bool = False, max_usd: float | None = None,
              overwrite: bool = False, model: str = DEFAULT_EXTRACTION_MODEL,
              supply: Callable[..., dict] | None = None,
              fetch: Callable[..., Any] | None = None,
              extractor: Callable[..., dict] | None = None) -> dict:
    """The table held for ``part_number``, else its datasheet's pages, the row
    schema and the cost of the model pass (``status: needs_table``), else (told to
    spend) the extracted table. ``supply``, ``fetch`` and ``extractor`` replace the
    distributor lookup, the download and the model call."""
    from silkrein.parts.datasheets import fetch as _fetch
    from silkrein.parts.footprints.supply import resolve_supply

    cache = Path(cache_dir).expanduser()
    key = normalize_mpn(part_number)
    if not key:
        return {"ok": False, "error": f"{part_number!r} is not a part number"}
    held = None if overwrite else _held(part_number, cache)
    if held is not None:
        return held
    source = _find_pdf(part_number, cache, url=datasheet_url, pdf_path=pdf_path,
                       manufacturer=manufacturer, supply=supply or resolve_supply,
                       fetch=fetch or _fetch)
    if "error" in source:
        return {"ok": False, **source}
    pdf = source["pdf"]
    texts = X.page_texts(pdf) or []
    problem = (f"{source['source']}: not a readable PDF; {_BY_HAND}" if not texts
               else None if pages is None else _page_problem(pages, len(texts)))
    if problem:
        return {"ok": False, "error": problem}
    chosen = sorted(set(pages)) if pages else [p + 1 for p in X.pick_ec_pages(texts)]
    cost = estimate(len(chosen), model)
    warnings = [*_wrong_datasheet(part_number, texts), *_near_held(part_number, cache)]
    left = [] if pages else [p + 1 for p in X.left_out_pages(texts)]
    if left:
        warnings.append(f"table pages {', '.join(map(str, left))} were left out (at most "
                        f"{X.MAX_PAGES} at once): pass pages=[...] for the part's own table")
    unspent = _why_not_spend(cost, confirm_spend, max_usd) or cannot_write(cache)
    found = {"part_number": part_number, "pdf_path": str(pdf), "pdf_source": source["source"],
             "pdf_pages": len(texts), "pages": chosen, "estimate": cost, "warnings": warnings}
    if unspent is None:
        return {**found, **_paid(part_number, pdf, cache, chosen, model,
                                 extractor or X.extract_electrical_characteristics,
                                 warnings, cost["usd_worst"])}
    return {"ok": True, "status": "needs_table", "table_path": None, **found,
            "not_spent": unspent,
            "page_text": [{"page": n, "text": t.columns}
                          for n, t in _read_pages(pdf, chosen).items()],
            **(_images(pdf, chosen, cache, key) if page_images else {}),
            "row_schema": EC.row_schema(), "instructions": X.SYSTEM_PROMPT,
            "next": ("fill in one row per table row and call save_electrical_characteristics "
                     "with this pdf_path; if these are not the table's pages, call this "
                     "again with pages=[...]")}


def _paid(mpn: str, pdf: Path, cache: Path, pages: list[int], model: str,
          extractor: Callable[..., dict], warnings: list[str], worst: float) -> dict:
    """The billed call; its measured cost is in the result even when it fails, or
    ``usd: null`` when the call broke off before it told its usage."""
    from silkrein.parts.extraction.pin_limits_run import measured_usd
    seen: dict = {}

    def recording(path: Path, **kw: Any) -> dict:
        seen.update(extractor(path, pages=[p - 1 for p in pages], model=model, **kw))
        return seen

    table, error = X.datasheet_characteristics(pdf, mpn=mpn, extractor=recording)
    usd = measured_usd(seen, model)
    if seen.get("usage_unknown"):
        usd, error = None, (f"{error}. What this call cost is not known: up to ${worst:g} "
                            "may have been billed")
    if table is None:
        return {"ok": False, "status": "extraction_failed", "error": error, "usd": usd}
    table.notes += warnings
    check = check_numbers(table.parameters, pdf)
    try:
        path = _write(table, cache, check)
    except OSError as e:                # paid for: the caller can still save the rows
        return {"ok": False, "status": "not_written", "usd": usd, "number_check": check,
                "error": f"the table was extracted and could not be written: {e}",
                "parameters": table.parameters, "notes": table.notes}
    return _table_result(table, path, status="extracted", usd=usd, number_check=check,
                         notes=table.notes)


def save_filled_table(part_number: str, parameters: list, cache_dir: Path | str, *,
                      pdf_path: str, aliases: list | None = None,
                      overwrite: bool = False) -> dict:
    """Validate rows the calling agent read from ``pdf_path``, look their numbers up
    on the pages they name, and write them as an unreviewed table. Nothing is
    written when a row does not validate, or over a held table unless
    ``overwrite``."""
    cache, pdf = Path(cache_dir).expanduser(), Path(pdf_path).expanduser()
    try:
        reader, digest = _open(pdf), hashlib.sha256(pdf.read_bytes()).hexdigest()
        count = len(reader.pages)
    except Exception as e:              # pypdf raises many kinds on a bad file
        return {"ok": False, "error": f"pdf_path is not a readable PDF: {type(e).__name__}: {e}"}
    try:
        held = find_cached(EC.cache_path(cache, part_number), part_number)
        table = EC.table_from_dict({
            "format": EC.EC_FORMAT, "mpn": part_number, "aliases": aliases or [],
            "reviewed": False, "origin": "read from the datasheet by the calling agent",
            "detail": f"from {pdf.name}, sha256 {digest}", "parameters": parameters})
    except EC.ECError as e:
        return {"ok": False, "error": "nothing was written: the table does not validate",
                "problems": list(e.args[1])}
    beyond = [f"{r['parameter']}: page {r['page']}, but the PDF has {count} pages"
              for r in table.parameters if (r["page"] or 0) > count]
    if beyond:
        return {"ok": False, "error": "nothing was written: no such page", "problems": beyond}
    if held is not None and not overwrite:
        return {"ok": False, "table_path": str(held), "error": (
            f"nothing was written: {_state(held)} table for {part_number} is held already; "
            "overwrite=True replaces it")}
    wrong = _wrong_datasheet(part_number, X.iter_page_texts(reader))
    table.notes += wrong
    check = check_numbers(table.parameters, pdf)
    try:
        path = _write(table, cache, check)
    except OSError as e:
        return {"ok": False, "error": f"the table could not be written: {e}"}
    return _table_result(table, path, status="saved", number_check=check, warnings=[
                             *wrong, *table.skipped, *_check_lines(check), *_header_lines(check)])


def _state(path: Path) -> str:
    """``"a reviewed"`` / ``"an unreviewed"`` / ``"an unreadable"``."""
    try:
        return "a reviewed" if EC.load_ec_json(path).reviewed else "an unreviewed"
    except EC.ECError:
        return "an unreadable"
