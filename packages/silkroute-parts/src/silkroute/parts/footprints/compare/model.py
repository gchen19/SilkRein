"""#597 — a comparison of parts as data, ``kicad_mcp.part_comparison/1``.

The page, the CSV and the selection record are all made from this and from nothing else::

    {"schema": "kicad_mcp.part_comparison/1", "title": "...", "created_at": "...",
     "requirement": {...},                    # the spec, as triage read it
     "ranking": {"mode": "lexicographic", "by": ["price", ...], "weights": null},
     "verdict": {"state": "meets", "best": ["TLV9062"], "headline": "...", "notes": [...]},
     "candidates": [{"mpn": "...", "manufacturer": "...", "status": "meets", "rank": 1,
                     "best": true, "why": [...], "change": [...], "links": {...}}],
     "rows": [{"group": "Required", "label": "Dropout voltage", "asked": "≤ 300 mV",
               "field": "dropout_voltage", "cells": [...]}],      # one per candidate
     "not_stated": ["PSRR", ...], "charts": [...], "not_compared": [...],
     "supply_dates": {"DigiKey": ["2026-12-20"]}, "sources": [...], "warnings": [...],
     "withheld": false}

``withheld`` says that a vendor's data was left out because its terms forbid storing it. The
candidates are in ranked order, those that fail last; it does not depend on the order they
were given in.
"""
from __future__ import annotations

from pathlib import PurePath
from typing import Any
from urllib.parse import urlsplit

from silkroute.core.pin_limits import match_table, normalize_mpn
from silkroute.parts.extraction import electrical_characteristics as EC
from silkroute.parts.extraction.characteristic_curves import CurveTable
from silkroute.parts.footprints.supply_dates import now_utc
from silkroute.parts.footprints.triage_directions import COMPUTED_FIELDS, SIZE_FIELDS
from silkroute.parts.footprints.triage_vocabulary import class_vocabulary

from .cells import field_cell, tables_of
from .charts import build_charts
from .reasons import Case, explain, mpn, open_points
from .supply_cells import (
    area_cell,
    heat_rows,
    height_cell,
    size_cell,
    supply_dates,
    supply_rows,
    undated,
)
from .words import asked as as_asked
from .words import label, listed, sentence, tidy_numbers

SCHEMA = "kicad_mcp.part_comparison/1"
WITHHELD = ("The data of a distributor whose terms forbid storing it is not in this file. The "
            "result of the tool call that wrote it has it.")
_INTERNAL = frozenset({"package_raw", "output_kind"})


# --- the verdict ------------------------------------------------------------

def _verdict(case: Case, result: dict) -> dict:
    j, first, best = case.judged, case.first, case.judged.winners
    notes: list[str] = []
    if not j.entries:
        return {"state": "none", "best": [], "headline": "There is nothing to compare.",
                "notes": []}
    if first is None:
        state, head = "none", "None of these parts fits the requirement."
    elif len(best) > 1:
        state = "several"
        head = (f"There is no single best part: none of {listed(best)} beats another on every "
                f"attribute.")
    elif not j.req.constraints:
        state = "unchecked"
        head = f"{best[0]} ranks first, but no requirement was given, so nothing was checked."
    elif first["evaluation"].status == "meets":
        state, head = "meets", f"{best[0]} is the first choice and meets every requirement."
    else:
        state = "marginal"
        head = (f"{best[0]} ranks first, but nothing here shows that it meets every "
                f"requirement.")
        notes += open_points(first)
    count = result["counts"]
    said = [f"{count[k]} {one if count[k] == 1 else more}" for k, one, more in (
        ("meets", "meets every requirement", "meet every requirement"),
        ("marginal", "is not shown to meet every requirement",
         "are not shown to meet every requirement"),
        ("fails", "fails", "fail"))
        if count[k]]
    if j.req.constraints:
        notes.append(sentence(f"Of {_count(count['candidates'], 'part')}, {listed(said)}"))
    raw = sorted({mpn(e) for e in j.entries for s in e["field_sources"].values()
                  if s.get("source") == "datasheet" and not s.get("reviewed")})
    if raw:
        notes.append(sentence(f"No person has checked the datasheet values of {listed(raw)}"))
    at = result.get("price_basis", {}).get("best_at_quantity") or {}
    notes += [sentence(f"For a build of {int(qty):,} pieces the first choice would be "
                       f"{listed(names, 'or')}") for qty, names in at.items()]
    return {"state": state, "best": list(best), "headline": head, "notes": notes}


# --- the rows ---------------------------------------------------------------

def _required_rows(case: Case, tables: list) -> list[dict]:
    req, out = case.judged.req, []
    for field in dict.fromkeys(c.field for c in req.constraints):
        asked = " and ".join(as_asked(c.required_display(), field) for c in req.constraints
                             if c.field == field)
        out.append({"group": "Required", "field": field, "label": label(field), "asked": asked,
                    "cells": [heat_rows(e)[field] if field in COMPUTED_FIELDS and "thermal" in e
                              else size_cell(field, e) if field in SIZE_FIELDS
                              else field_cell(field, e, req.part_class, tables)
                              for e in case.judged.entries]})
    if req.package_ceiling:
        if not any(r["field"] == "package" for r in out):
            out.append({"group": "Required", "field": "package", "label": "Package",
                        "cells": [field_cell("package", e, req.part_class, tables)
                                  for e in case.judged.entries]})
        row = next(r for r in out if r["field"] == "package")
        row["asked"] = "; ".join(t for t in (
            row.get("asked"), f"no larger than {req.package_ceiling}") if t)
    return out


def _other_rows(case: Case, tables: list, done: set[str]) -> tuple[list[dict], list[str]]:
    """``(rows, labels of the class's fields that no candidate states)``."""
    entries, part_class = case.judged.entries, case.judged.req.part_class
    vocabulary = class_vocabulary(part_class)
    fields = list(dict.fromkeys([
        *vocabulary["fields"], *vocabulary["datasheet_fields"],
        *sorted(f for e in entries for f in e["fields"])]))
    rows, silent = [], []
    for field in fields:
        if field in done or field in _INTERNAL | COMPUTED_FIELDS.keys() | SIZE_FIELDS.keys():
            continue
        cells = [field_cell(field, e, part_class, tables) for e in entries]
        if any(c["state"] == "value" for c in cells):
            group = "Size" if field in ("package", "height") else "Other parameters"
            rows.append({"group": group, "field": field, "label": label(field), "cells": cells})
        else:
            silent.append(label(field))
    return rows, silent


def _by_label(group: str, columns: list[dict[str, dict]], names: dict[str, str] | None = None,
              ) -> list[dict]:
    keys = list(dict.fromkeys(k for c in columns for k in c))
    return [{"group": group, "field": k if names else None, "label": names[k] if names else k,
             "cells": [c[k] for c in columns]} for k in keys if all(k in c for c in columns)]


def _rows(case: Case, tables: list) -> tuple[list[dict], list[str]]:
    entries, req = case.judged.entries, case.judged.req
    rows = _required_rows(case, tables)
    done = {r["field"] for r in rows}
    other, silent = _other_rows(case, tables, done)
    buying = _by_label("Buying", [supply_rows(e, req) for e in entries])
    if req.availability:
        a = req.availability
        for r in buying:
            r["asked"] = {
                "Stock": f"≥ {a.min_stock:,}" if a.min_stock else None,
                "Lifecycle": None if a.lifecycle == "any" else a.lifecycle.replace("_", " "),
                "Minimum order": None if a.max_moq is None else f"≤ {a.max_moq:,}",
            }.get(r["label"], f"≤ {a.max_unit_price:g}" if a.max_unit_price is not None
                  and r["label"].startswith("Price") else None)
    size = [r for r in other if r["group"] == "Size"]
    if "area_mm2" not in done:
        size += [{"group": "Size", "field": None, "label": "Area on the board",
                  "cells": [area_cell(e) for e in entries]}]
    if not done & {"height", "height_mm"}:
        size = [r for r in size if r["field"] != "height"]
        size.append({"group": "Size", "field": "height", "label": "Height",
                     "cells": [height_cell(e, req.part_class, tables) for e in entries]})
        silent = [t for t in silent if t != "Height"]
    heat = [r for r in _by_label("Heat", [heat_rows(e) for e in entries],
                                 {f: label(f) for f in COMPUTED_FIELDS})
            if r["field"] not in done]
    return [*rows, *buying, *heat, *size,
            *(r for r in other if r["group"] != "Size")], silent


# --- the candidates ---------------------------------------------------------

def _link(url: Any) -> str | None:
    """An ``http(s)`` address, or nothing."""
    text = str(url or "").strip()
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    ok = parts.scheme in ("http", "https") and parts.hostname and not parts.username
    return text if ok and not any(c.isspace() or ord(c) < 32 for c in text) else None


def _candidate(case: Case, entry: dict, rank: int | None) -> dict:
    c, best = entry["listing"], mpn(entry) in case.judged.winners and rank is not None
    links = {k: u for k, u in (("datasheet", _link(c.get("datasheet_url"))),
                               ("product page", _link(c.get("product_url")))) if u}
    words = {"why": [], "change": []} if best else explain(case, entry)
    if best and len(case.judged.winners) > 1:
        words["why"] = open_points(entry)
    return {"mpn": mpn(entry), "manufacturer": c.get("manufacturer"),
            "status": entry["evaluation"].status, "rank": rank, "best": best,
            "meets": [f"{label(k.field)}: {tidy_numbers(k.actual or '')} against "
                      f"{as_asked(k.required, k.field)}"
                      for k in entry["evaluation"].checks if k.status == "meets"], **words,
            "links": links}


def _count(n: int, thing: str) -> str:
    return f"{n} {thing}{'' if n == 1 else 's'}"


def _sources(entries: list[dict], tables: list[EC.ECTable], curves: dict[str, CurveTable],
             ) -> list[str]:
    """Which datasheet tables and curves were read, and whether a person checked them."""
    out = []
    for e in entries:
        out += [f"{mpn(e)}: datasheet table of {t.mpn}, "
                f"{'reviewed' if t.reviewed else 'not reviewed by a person'}"
                + (f" ({PurePath(t.file).name})" if t.file else "")
                for t in tables_of(e, tables)]
        hit = match_table([mpn(e)], curves)
        if hit:
            n = sum(p.reviewed for p in hit[0].plots)
            out.append(f"{mpn(e)}: {_count(len(hit[0].plots), 'plot')} read from the datasheet of "
                       f"{hit[0].mpn}, {'all' if n == len(hit[0].plots) else n or 'none'} "
                       f"reviewed by a person")
    return list(dict.fromkeys(out))


def _ordered(case: Case) -> list[tuple[dict, int | None]]:
    """Every entry with its rank: the ranked ones, then those that fail by how much."""
    j = case.judged
    failed = sorted((e for e in j.entries if e["evaluation"].status == "fails"),
                    key=lambda e: (len(e["evaluation"].violations), normalize_mpn(mpn(e)), mpn(e)))
    return [*((e, i) for i, e in enumerate(j.survivors, 1)), *((e, None) for e in failed)]


def build_model(case: Case, result: dict, *, tables: list[EC.ECTable],
                curves: dict[str, CurveTable], chips: dict, title: str, withheld: bool,
                weights: dict | None, problems: list[str]) -> dict:
    """The comparison of one triage result."""
    ordered = _ordered(case)
    case.judged = case.judged._replace(entries=[e for e, _ in ordered])
    entries, req = case.judged.entries, case.judged.req
    rows, silent = _rows(case, tables)
    names = [mpn(e) for e in entries]
    parts = {n: chips[normalize_mpn(n)][1] for n in names if normalize_mpn(n) in chips}
    drawn = build_charts(names, curves, parts, req.point())
    warnings = [*case.judged.warnings, *problems, *undated(entries)]
    return {
        "schema": SCHEMA, "title": title, "created_at": now_utc(),
        "requirement": result["spec"], "part_class": req.part_class,
        "ranking": {"mode": case.mode, "by": list(case.judged.priorities),
                    "weights": weights or None},
        "verdict": _verdict(case, result),
        "candidates": [_candidate(case, e, rank) for e, rank in ordered],
        "rows": rows, "not_stated": silent, **drawn,
        "supply_dates": supply_dates(entries), "sources": _sources(entries, tables, curves),
        "warnings": list(dict.fromkeys(tidy_numbers(w) for w in warnings)),
        "withheld": withheld}


__all__ = ["SCHEMA", "WITHHELD", "build_model"]
