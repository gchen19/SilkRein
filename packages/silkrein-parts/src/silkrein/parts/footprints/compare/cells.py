"""#597 — one cell of the comparison: a part's value for a field, and everything that says
how far to trust it.

A cell is a dict: ``text``; ``state`` (``value``, ``unknown`` or ``not published``); ``kind``
(guaranteed, typical or as listed); ``at`` (the conditions); ``from`` (who says it);
``page``; ``reviewed``; ``status`` against the requirement; ``notes``. A datasheet value
also has the ``row`` it stands in: its minimum, typical and maximum.

*Not published* is said only of a part whose datasheet table a person has reviewed and
which has no row for the field. Anything less is *unknown*, with the reason.
"""
from __future__ import annotations

from typing import Any

from silkrein.parts.extraction import electrical_characteristics as EC
from silkrein.parts.footprints.triage_attributes import (
    CLASS_ATTRIBUTE_MAPS,
    field_readings,
)
from silkrein.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    read_conditions,
    span_text,
)
from silkrein.parts.footprints.triage_datasheet import _display, listed_as_typical
from silkrein.parts.footprints.triage_directions import SPAN_FIELDS
from silkrein.parts.footprints.triage_units import Quantity

from .words import NOT_PUBLISHED, UNKNOWN, clauses, label, listed, number, show

NO_CONDITION = "condition not stated"
_BOUND = {"min": "guaranteed minimum", "typ": "typical", "max": "guaranteed maximum"}
#: Parts of a check's note that the cell says already: its value, source and conditions.
_SAID = ("exceeds limit", "below floor", "only ", "datasheet ", "given at ",
         "not given at the operating point", "vendors differ", "candidate is missing")
#: The junction temperature's cell has the band beside the value.
_BAND = "with the board model's band"
_VENDORS = {"digikey": "DigiKey", "lcsc": "LCSC", "jlcpcb": "JLCPCB"}


def vendor(name: Any) -> str:
    text = str(name or "").strip()
    return _VENDORS.get(text.lower(), text) or "a listing that names no vendor"


def own_vendor(candidate: dict) -> str | None:
    """Whose listing a plain record is; a DigiKey record is known by its part number."""
    return candidate.get("source") or ("digikey" if candidate.get("digikey_pn") else None)


def word_cell(state: str, *notes: str, **more: Any) -> dict:
    return {"text": state, "state": state, "notes": [n for n in notes if n], **more}


def tables_of(entry: dict, tables: list[EC.ECTable]) -> list[EC.ECTable]:
    """The datasheet tables that triage reads for a candidate."""
    c = entry["candidate"]
    names = [str(c[k]) for k in ("mpn", "manufacturer_part_number") if c.get(k)]
    return [t for t, _ in EC.match_tables(names, tables)] if names else []


# --- a missing value --------------------------------------------------------

def missing_cell(field: str, entry: dict, tables: list[EC.ECTable]) -> dict:
    own = tables_of(entry, tables)
    if field not in EC.QUANTITIES or not own:
        why = "no source given for this part states it"
        if own:
            why = ("no listing given for this part states it, and a datasheet table has no "
                   "field for it")
        return word_cell(UNKNOWN, why)
    if any(r.get("quantity") == field for t in own for r in t.parameters):
        return word_cell(UNKNOWN, "its datasheet table has a row for it that gives no value "
                                  "triage can read")
    if all(t.reviewed for t in own):
        return word_cell(NOT_PUBLISHED, "its reviewed datasheet table has no row for it")
    return word_cell(UNKNOWN, "its datasheet table has no row for it, and nobody has reviewed "
                              "that table")


# --- a datasheet's value ----------------------------------------------------

def _conditions(row: dict) -> str:
    text = " ".join(str(row.get("conditions") or "").split())
    if text:
        return text
    spans = read_conditions(None, row.get("measured_at")).spans
    return ", ".join(f"{label(k)} {span_text(s, CONDITION_UNITS[k])}"
                     for k, s in sorted(spans.items())) or NO_CONDITION


def _row_text(bound: dict, tables: list[EC.ECTable]) -> str | None:
    """The minimum, typical and maximum of the row a value was taken from."""
    keys = ("parameter", "conditions", "page")
    found = [r for t in tables for r in t.parameters
             if all(r.get(k) == bound.get(k) for k in keys) and r.get("unit") == bound["unit"]
             and r.get(bound["bound"]) == bound["value"]]
    if len(found) != 1:             # e.g. a value whose sign triage has taken off
        return None
    q = {b: EC.row_quantity(found[0][b], found[0]["unit"]) for b in ("min", "typ", "max")
         if found[0].get(b) is not None}
    if len(q) < 2 or None in q.values():
        return None
    return ", ".join(f"{b} {show(v)}" for b, v in q.items())


def _table_kind(src: dict) -> str:
    bounds = [b["bound"] for b in src.get("bounds", ())]
    if not bounds:
        return "as printed"
    if len(bounds) == 2:
        return "guaranteed range" if "typ" not in bounds else "typical and a limit"
    return _BOUND[bounds[0]]


def _bound(x: dict) -> str:
    return x["bound"] + (f", {x['senses']} current" if x.get("senses") else "")


def _from_datasheet(cell: dict, field: str, src: dict, entry: dict,
                    tables: list[EC.ECTable]) -> None:
    rows = src.get("bounds") or src.get("rows") or [{}]
    pages = sorted({r["page"] for r in rows if r.get("page")})
    cell.update(kind=_table_kind(src), at="; ".join(dict.fromkeys(map(_conditions, rows))),
                page=pages[0] if len(pages) == 1 else None, reviewed=bool(src.get("reviewed")))
    cell["from"] = "datasheet" + (f", p. {listed([str(p) for p in pages])}" if pages
                                  else ", page not stated")
    if src.get("match") not in (None, "exact"):
        cell["notes"].append(f"from the table of {src['mpn']}")
    if src.get("replaced") and src["replaced"] != _display(entry["fields"].get(field)):
        cell["notes"].append(f"a listing says {src['replaced']}")
    if len(rows) == 1 and src.get("bounds") and (
            text := _row_text(rows[0], tables_of(entry, tables))):
        cell["row"] = text
    if senses := src.get("bounds", [{}])[0].get("senses"):
        cell["notes"].append(f"the limit on the {senses} current")
    if src.get("rows_differ"):
        cell["notes"].append("its datasheet gives several values for this: " + "; ".join(
            dict.fromkeys(" and ".join(
                f"{number(x['value'], x['unit'])} ({_bound(x)}) at {_conditions(x)}"
                for x in alt) for alt in src["rows_differ"][:4])))


# --- a listing's value ------------------------------------------------------

def _listed_kind(field: str, part_class: str, candidate: dict, value: Any) -> str:
    if not isinstance(value, (Quantity, tuple)) or field in SPAN_FIELDS:
        return "as listed"
    if isinstance(value, Quantity) and not value.unit:
        return "as listed"             # a count
    if field in listed_as_typical(part_class):
        return "typical, as listed"
    params = candidate.get("parameters") or {}
    names = [a for s in CLASS_ATTRIBUTE_MAPS[part_class]["fields"] if s.field == field
             for a in s.attributes if a in params]
    for mark, word in (("(Max)", "maximum"), ("(Min)", "minimum")):
        if names and mark in names[0]:
            return f"{word}, as listed"
    return "as listed; typical or limit not said"


def _from_listing(cell: dict, field: str, src: dict, entry: dict, part_class: str) -> None:
    value, candidate = entry["fields"][field], entry["candidate"]
    found = field_readings(part_class, candidate).get(field, [])
    own = next((x for x in found if x.value is value or x.value == value), None)
    name = own.source if own and own.source else own_vendor(candidate)
    cell.update({"kind": _listed_kind(field, part_class, candidate, value),
                 "at": src.get("conditions") or NO_CONDITION, "from": f"{vendor(name)} listing",
                 "page": None, "reviewed": None})
    if field == "package":
        cell.pop("at")
    if differ := src.get("vendors_differ"):
        cell["notes"].append("vendors differ: " + ", ".join(
            f"{vendor(r['source'])} {r['value']}" for r in differ))


# --- the cell ---------------------------------------------------------------

def judge_cell(cell: dict, field: str, entry: dict) -> dict:
    """Add the verdict of every constraint on ``field``."""
    checks = [c for c in entry["evaluation"].checks if c.field == field]
    if checks:
        worst = max(checks, key=lambda c: ("meets", "marginal", "fails").index(c.status))
        cell["status"] = worst.status
        cell["notes"] += [t for c in checks if c.status != "meets" for t in clauses(c.note)
                          if t not in cell["notes"] and not t.startswith(_SAID)
                          and not (_BAND in t and _BAND in str(cell.get("at")))]
    return cell


def field_cell(field: str, entry: dict, part_class: str, tables: list[EC.ECTable]) -> dict:
    """The cell of a field that listings and datasheets state."""
    value, src = entry["fields"].get(field), entry["field_sources"].get(field)
    if value is None or src is None or src["source"] == "computed":
        return judge_cell(missing_cell(field, entry, tables), field, entry)
    cell = {"text": show(value, field), "state": "value", "notes": []}
    if isinstance(value, Quantity):
        cell.update(number=value.value, unit=value.unit)
    if field == "package":
        cell["text"] = str(entry["fields"].get("package_raw") or value)
    if src["source"] == "datasheet":
        _from_datasheet(cell, field, src, entry, tables)
    else:
        _from_listing(cell, field, src, entry, part_class)
    if basis := src.get("basis") or next(
            (b["basis"] for b in src.get("bounds", ()) if b.get("basis")), None):
        cell["notes"].append(basis)
    at = src.get("operating_point", {})
    if not at.get("shown", True):
        cell["elsewhere"] = True
        cell["notes"].append("not given at your operating point: "
                             + "; ".join(at.get("why", ())))
    return judge_cell(cell, field, entry)


__all__ = ["NO_CONDITION", "field_cell", "judge_cell", "missing_cell", "own_vendor",
           "tables_of", "vendor", "word_cell"]
