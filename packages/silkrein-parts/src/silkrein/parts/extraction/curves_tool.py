"""#593 — one part's number → its characteristic curves in the cache.

The call behind the ``extract_characteristic_curves`` MCP tool. It finds the datasheet
as :mod:`.ec_table_tool` does, reads the plots of the chosen pages with
:mod:`.curve_reader`, draws a check image of each and writes
``<MPN>.curves.json`` (:mod:`.characteristic_curves`), every plot ``reviewed: false``.
No model and no key are used: a plot that is a picture is named, not read.

Pages add up: a second call with other ``pages`` keeps the plots already held. A plot
that is held is only read again with ``overwrite``, so a corrected one stays.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from silkrein.core.pin_limits import find_cached, match_table, near_table, normalize_mpn
from silkrein.parts.extraction import characteristic_curves as C
from silkrein.parts.extraction import ec_table_tool as T
from silkrein.parts.extraction import electrical_characteristics_extractor as X
from silkrein.parts.extraction.curve_reader.check_image import colour_of, write_check_image
from silkrein.parts.extraction.curve_reader.page import PageError
from silkrein.parts.extraction.curve_reader.reader import read_plots

__all__ = ["get_curves", "pick_pages"]

MAX_PAGES = X.MAX_PAGES
#: What an efficiency plot leaves in a page's text: its caption, or its axis title.
_EFFICIENCY = re.compile(r"efficiency\s*(?:\(%\)|[-\u2013,]?\s*%|v(?:ersu)?s\b)"
                         r"|(?:figure|fig\.)\s*[\d.-]+\W{0,4}[^\n]{0,60}efficiency", re.IGNORECASE)


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9.%]+", text.casefold()))


def pick_pages(texts: list[str], caption: str | None) -> list[int]:
    """The pages (from 1) that may hold the plots: those that print ``caption``, else
    those with an efficiency plot."""
    if caption:
        return [i for i, t in enumerate(texts, 1) if _words(caption) in _words(t)]
    return [i for i, t in enumerate(texts, 1) if _EFFICIENCY.search(t)]


def _wanted(caption: str | None, *texts: str | None) -> bool:
    return not caption or _words(caption) in _words(" ".join(t or "" for t in texts))


# --- results ----------------------------------------------------------------

def _plot_line(p: C.Plot) -> dict:
    return {
        "id": p.id, "page": p.page, "figure": p.figure, "title": p.title,
        "reviewed": p.reviewed, "origin": p.origin,
        **{k: {"title": a.title, "unit": a.unit, "scale": a.scale, "quantity": a.quantity,
               "range": [a.min, a.max], "fit_residual_pct": a.fit_residual_pct}
           for k, a in (("x", p.x), ("y", p.y))},
        "legend": p.legend, "check_image": p.check_image, "warnings": p.warnings,
        "series": [{"label": s.label, "matched_by": s.matched_by, "look": s.look,
                    "check_colour": s.check_colour, "points": len(s.points), "gaps": s.gaps,
                    "x_range": [s.points[0][0], s.points[-1][0]],
                    "measured_at": s.measured_at} for s in p.series]}


def _result(table: C.CurveTable, path: Path | str, **more: Any) -> dict:
    return {"ok": True, **more, "curves_path": str(path), "mpn": table.mpn,
            "plots": [_plot_line(p) for p in table.plots], "not_read": table.not_read,
            "next": ("open each check_image: the drawn-over lines must cover the printed ones "
                     "and carry the right labels, then set the plot's reviewed to true in "
                     "curves_path; read values with characteristic_curves.value_at")}


def _held(mpn: str, cache: Path) -> tuple[C.CurveTable | None, str | None, str | None]:
    """``(table, how it matched, why it cannot be used)``."""
    path = find_cached(C.cache_path(cache, mpn), mpn)
    if path is not None:
        try:
            return C.load_curves(path), "exact", None
        except C.CurveError as e:
            return None, None, str(e)
    hit = match_table([mpn], C.load_curves_dir(cache)[0]) if cache.is_dir() else None
    return (hit[0], hit[1], None) if hit else (None, None, None)


# --- the call ---------------------------------------------------------------

def _read(pdf: Path, pages: list[int], caption: str | None) -> tuple[list[C.Plot], list[dict], int]:
    """The plots of ``pages``, those not read, and how many are of another caption."""
    plots: list[C.Plot] = []
    refused: list[dict] = []
    others = 0
    for n in pages:
        try:
            got = read_plots(pdf, n)
        except PageError as e:
            refused.append({"page": n, "figure": None, "title": "", "box": None,
                            "reason": str(e)})
            continue
        for p in got.plots:
            if _wanted(caption, p.figure, p.title, p.y.title, "vs", p.x.title):
                plots.append(p)
            else:
                others += 1
        for r in got.refused:
            if _wanted(caption, r["figure"], r["title"]) or not r["title"]:
                refused.append(r)
            else:
                others += 1
    return plots, refused, others


def _with_image(plot: C.Plot, pdf: Path, cache: Path, key: str) -> C.Plot:
    """The plot with its check image drawn, or with a warning that it has none."""
    series = [replace(s, check_colour=colour_of(i)) for i, s in enumerate(plot.series)]
    plot = replace(plot, series=series)
    name = f"{key}.curves/{plot.id}.png"
    try:
        write_check_image(pdf, plot, cache / name)
    except (PageError, OSError) as e:
        return replace(plot, warnings=[*plot.warnings, f"no check image: {e}"])
    return replace(plot, check_image=name)


def _merged(old: C.CurveTable | None, plots: list[C.Plot], refused: list[dict],
            overwrite: bool) -> tuple[list[C.Plot], list[dict], list[str]]:
    """The plots and the refusals to store, and the ids of the held plots that were kept
    in place of a new reading."""
    if old is None:
        return plots, refused, []
    held = {p.id: p for p in old.plots}
    kept = [] if overwrite else [p.id for p in plots if p.id in held]
    new = {p.id: p for p in plots if p.id not in kept}
    seen = [(p.page, p.box) for p in plots] + [(r["page"], r["box"]) for r in refused]
    read = {(p.page, p.figure) for p in plots if p.figure}
    rest = [r for r in old.not_read if (r.get("page"), r.get("box")) not in seen
            and (r.get("page"), r.get("figure")) not in read]
    order = sorted((held | new).values(), key=lambda p: (p.page or 0, p.id))
    return order, sorted([*rest, *refused], key=lambda r: r.get("page") or 0), kept


class _NoCurvesError(Exception):
    """Why there is nothing to return; ``about`` goes into the result beside it."""

    def __init__(self, message: str, **about: Any) -> None:
        super().__init__(message)
        self.about = about


def _open(part_number: str, cache: Path, pages: list[int] | None,
          **how: Any) -> tuple[Path, str, list[str]]:
    """The datasheet, where it is from, and its pages' text."""
    source = T._find_pdf(part_number, cache, **how)
    if "error" in source:
        raise _NoCurvesError(source.pop("error"), **source)
    texts = X.page_texts(source["pdf"]) or []
    problem = (f"{source['source']}: not a readable PDF" if not texts
               else None if pages is None else T._page_problem(pages, len(texts)))
    problem = problem or T.cannot_write(cache)
    if problem:
        raise _NoCurvesError(problem)
    return source["pdf"], source["source"], texts


def _extracted(part_number: str, cache: Path, old: C.CurveTable | None, *,
               pages: list[int] | None, caption: str | None, overwrite: bool, **how: Any) -> dict:
    """Read the plots, add them to ``old`` and write the file."""
    pdf, source, texts = _open(part_number, cache, pages, **how)
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    if old and sha not in old.detail:
        if not overwrite:
            msg = (f"the curves held for {part_number} are of another PDF ({old.detail}): pass "
                   "overwrite=True to replace them all")
            raise _NoCurvesError(msg)
        old = None
    found = sorted(set(pages)) if pages else pick_pages(texts, caption)
    chosen, left = found[:MAX_PAGES], found[MAX_PAGES:]
    wrong = T._wrong_datasheet(part_number, texts)
    near = near_table([part_number], C.load_curves_dir(cache)[0]) if cache.is_dir() else None
    warnings = [*wrong, *([f"the curves held for {near.table.mpn} are not used: {near.why()}"]
                          if near else [])]
    if left:
        warnings.append(f"pages {', '.join(map(str, left))} were not read (at most {MAX_PAGES} "
                        "at once): pass them in pages")
    about = {"part_number": part_number, "pdf_path": str(pdf), "pdf_source": source,
             "pdf_pages": len(texts), "pages": chosen, "warnings": warnings}
    if not chosen:
        what = f"the text {caption!r}" if caption else "an efficiency plot"
        msg = f"no page's text shows {what}: pass pages=[...]"
        raise _NoCurvesError(msg, **about)
    plots, refused, others = _read(pdf, chosen, caption)
    if others:
        warnings.append(f"{others} plots on these pages do not match {caption!r} and are left out")
    if not plots:
        msg = "no plot could be read on these pages; not_read says why for each found"
        raise _NoCurvesError(msg, **about, not_read=refused)
    order, not_read, kept = _merged(old, plots, refused, overwrite)
    if kept:
        warnings.append(f"plots {', '.join(kept)} are already held and were not replaced: pass "
                        "overwrite=True to read them again")
    fresh = {p.id for p in plots} - set(kept)
    key = normalize_mpn(part_number)
    order = [_with_image(p, pdf, cache, key) if p.id in fresh else p for p in order]
    path = C.save_curves(C.CurveTable(
        part_number, order, old.aliases if old else [], f"from {pdf.name}, sha256 {sha}",
        old.notes if old else wrong, not_read), cache)
    return _result(C.load_curves(path), path, status="extracted", **about)


def get_curves(part_number: str, cache_dir: Path | str, *, datasheet_url: str | None = None,
               pdf_path: str | None = None, manufacturer: str | None = None,
               pages: list[int] | None = None, caption: str | None = None,
               overwrite: bool = False, supply: Callable[..., dict] | None = None,
               fetch: Callable[..., Any] | None = None) -> dict:
    """The curves held for ``part_number``, else (or with ``pages``, ``caption`` or
    ``overwrite``) those read from its datasheet and added to what is held."""
    from silkrein.parts.datasheets import fetch as _fetch
    from silkrein.parts.footprints.supply import resolve_supply

    cache = Path(cache_dir).expanduser()
    key = normalize_mpn(part_number)
    if not key:
        return {"ok": False, "error": f"{part_number!r} is not a part number"}
    old, match, broken = _held(part_number, cache)
    if broken and not overwrite:
        return {"ok": False, "error": (f"the curves held for {part_number} cannot be used: "
                                       f"{broken}. Correct them, or pass overwrite=True")}
    if old and not (pages or caption or overwrite):
        return _result(old, old.file or "", status="cached", match=match)
    if old and normalize_mpn(old.mpn) != key:       # another part's file is only read
        old = None
    try:
        return _extracted(part_number, cache, old, pages=pages, caption=caption,
                          overwrite=overwrite, url=datasheet_url, pdf_path=pdf_path,
                          manufacturer=manufacturer, supply=supply or resolve_supply,
                          fetch=fetch or _fetch)
    except _NoCurvesError as e:
        return {"ok": False, **e.about, "error": str(e)}
