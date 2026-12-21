"""#462 — datasheet electrical-characteristics values in ``triage_parts``.

A candidate with a ``kicad_mcp.electrical_characteristics/1`` table
(:mod:`silkroute.parts.extraction.electrical_characteristics`) has its fields
taken from that table instead of from the distributor's parametrics. This
module only chooses each field's VALUE and says where it came from; the
constraint checks and the ranking are the ones triage already runs.

The rules:

* **Datasheet over distributor.** A table row whose ``quantity`` is one of the
  candidate class's fields, or a field the spec constrains, replaces the
  distributor's value. The field's source names the table, page, conditions
  and bound, and the distributor value it replaced.
* **Reviewed over unreviewed.** When several tables match a candidate, a
  field is taken from a reviewed table first. An unreviewed table (an LLM
  extraction nobody has read) is still used, as pin-limit tables are, and
  every value from it says ``reviewed: false``.
* **The bound a constraint needs.** ``>=`` reads the row's ``min``, ``<=`` its
  ``max``, ``range`` both (the worse check wins); ``==``, ``enum`` and an
  unconstrained field read ``typ``. Several rows for one quantity (25 °C and
  full temperature range) give the most conservative bound.
* **A ``typ`` is not a limit.** When a ``>=`` / ``<=`` / ``range`` constraint's
  bound is missing, the value used is the typical (or the other bound), and a
  ``meets`` it earns is reported ``marginal`` — "the datasheet guarantees no
  limit". A ``fails`` stands.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from silkroute.parts.extraction import electrical_characteristics as EC
from silkroute.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkroute.parts.footprints.triage_checks import (
    _STATUS_ORDER,
    CandidateEvaluation,
    _check_constraint,
)
from silkroute.parts.footprints.triage_model import Constraint, PartRequirement
from silkroute.parts.footprints.triage_units import Quantity

__all__ = ["apply_datasheet_checks", "datasheet_fields", "load_tables"]

_LIMIT_OPS = {">=": ("min",), "<=": ("max",), "range": ("min", "max")}
# for each bound, which of two candidate values is the conservative one
_WORSE = {"min": min, "max": max}


def load_tables(source: Any) -> tuple[list[EC.ECTable], list[str]]:
    """``source`` is a directory or file path, an :class:`ECTable`, a parsed
    dict, or a list of those. Returns the usable tables and one line per
    problem (never raises)."""
    items = source if isinstance(source, (list, tuple)) else [source]
    tables: list[EC.ECTable] = []
    problems: list[str] = []
    for item in items:
        if isinstance(item, EC.ECTable):
            tables.append(item)
        elif isinstance(item, dict):
            try:
                tables.append(EC.table_from_dict(item))
            except EC.ECError as e:
                problems.extend(e.args[1])
        elif isinstance(item, (str, Path)):
            t, p = EC.load_ec_dir(item)
            tables.extend(t)
            problems.extend(p)
        else:
            problems.append(f"not a table, file or directory: {type(item).__name__}")
    return tables, problems


def _names(candidate: dict) -> list[str]:
    return [str(candidate[k]) for k in ("mpn", "manufacturer_part_number")
            if candidate.get(k)]


def _rows_for(table: EC.ECTable, quantity: str) -> list[dict]:
    return [r for r in table.parameters if r.get("quantity") == quantity]


def _pick(rows: list[dict], bounds: tuple[str, ...]) -> dict[str, tuple[float, dict]]:
    """For each wanted bound, the most conservative value across ``rows`` and
    the row it came from. ``typ`` takes the first row that gives one."""
    out: dict[str, tuple[float, dict]] = {}
    for b in bounds:
        have = [(r[b], r) for r in rows if r.get(b) is not None]
        if not have:
            continue
        if b == "typ":
            out[b] = have[0]
        else:
            best = _WORSE[b](v for v, _ in have)
            out[b] = next(h for h in have if h[0] == best)
    return out


def _choose(rows: list[dict], con: Constraint | None, kind: str):
    """``(value, bounds_used, guaranteed)`` or ``None`` when no row helps.
    ``bounds_used`` maps a bound name to its ``(number, row)``."""
    if kind == "interval":
        got = _pick(rows, ("min", "max"))
        if len(got) < 2:
            return None
        return (got["min"][0], got["max"][0]), got, True
    need = _LIMIT_OPS.get(con.op, ()) if con is not None else ()
    got = _pick(rows, need) if need else {}
    if need and len(got) == len(need):
        return got[need[0]][0], got, True
    # no limit wanted (``==``, enum, unconstrained), or the limit is missing:
    # the typical, else whichever bound there is — a limit is then unguaranteed
    order = ("typ", "max", "min") if need else ("typ", "min", "max")
    got = _pick(rows, order)
    b = next((b for b in order if b in got), None)
    return None if b is None else (got[b][0], {b: got[b]}, not need)


def _quantity(v: float, unit: str) -> Quantity | None:
    return EC.row_quantity(v, unit)


def _source(table: EC.ECTable, how: str, used: dict, guaranteed: bool,
            replaced: Any) -> dict:
    rows = []
    for b, (v, r) in used.items():
        rows.append({"bound": b, "value": v, "unit": r["unit"], "parameter": r["parameter"],
                     "conditions": r.get("conditions"), "page": r.get("page")})
    return {"source": "datasheet", "mpn": table.mpn, "match": how,
            "reviewed": table.reviewed, "origin": table.origin, "file": table.file,
            "bounds": rows, "guaranteed": guaranteed,
            "replaced": _display(replaced) if replaced is not None else None}


def _display(v: Any) -> str:
    if isinstance(v, Quantity):
        return v.display()
    if isinstance(v, tuple) and len(v) == 2 and all(isinstance(q, Quantity) for q in v):
        return f"{v[0].display()} .. {v[1].display()}"
    return str(v)


def datasheet_fields(req: PartRequirement, candidate: dict, fields: dict,
                     tables: list[EC.ECTable]) -> tuple[dict, dict]:
    """``(fields, sources)``: the candidate's fields with datasheet values in
    place of distributor ones, and ``{field: source}`` for every field.

    A distributor field's source is ``{"source": "distributor"}``. With no
    matching table both come back unchanged apart from the sources."""
    sources: dict[str, dict] = {f: {"source": "distributor"} for f in fields
                                if f != "package_raw"}
    hits = EC.match_tables(_names(candidate), tables)
    if not hits:
        return fields, sources
    wanted = {s.field for s in CLASS_ATTRIBUTE_MAPS[req.part_class]["fields"]}
    wanted |= {c.field for c in req.constraints}
    constraints = {c.field: c for c in req.constraints}
    out = dict(fields)
    for quantity in sorted(wanted & set(EC.QUANTITIES)):
        _, kind, _ = EC.QUANTITIES[quantity]
        for table, how in hits:
            rows = _rows_for(table, quantity)
            chosen = _choose(rows, constraints.get(quantity), kind) if rows else None
            if chosen is None:
                continue
            value, used, guaranteed = chosen
            unit = next(iter(used.values()))[1]["unit"]
            if kind == "interval":
                lo, hi = _quantity(value[0], unit), _quantity(value[1], unit)
                q: Any = (lo, hi) if lo and hi else None
            else:
                q = _quantity(value, unit)
            if q is None:
                continue
            sources[quantity] = _source(table, how, used, guaranteed, fields.get(quantity))
            out[quantity] = q
            break
    return out, sources


def _note(src: dict) -> str:
    b = ", ".join(f"{r['bound']} {r['value']:g} {r['unit']}".strip()
                  + (f" p.{r['page']}" if r.get("page") else "") for r in src["bounds"])
    who = "reviewed" if src["reviewed"] else "unreviewed extraction"
    return f"datasheet {src['mpn']} ({b}; {who})"


def apply_datasheet_checks(req: PartRequirement, evaluation: CandidateEvaluation,
                           fields: dict, sources: dict) -> CandidateEvaluation:
    """Re-judge each check whose field came from a datasheet: a ``range``
    check at both bounds, a ``meets`` on an unguaranteed value demoted to
    ``marginal``, and each such check's note naming its source. Recomputes
    the candidate's status; returns the same evaluation object."""
    constraints = {c.field: c for c in req.constraints}
    for chk in evaluation.checks:
        src = sources.get(chk.field)
        con = constraints.get(chk.field)
        if not src or src.get("source") != "datasheet" or con is None:
            continue
        bounds = {r["bound"]: r for r in src["bounds"]}
        if con.op == "range" and {"min", "max"} <= bounds.keys() \
                and EC.QUANTITIES[chk.field][1] == "value":
            ends = [_check_constraint(con, {chk.field: _quantity(r["value"], r["unit"])})
                    for r in (bounds["min"], bounds["max"])]
            worst = max(ends, key=lambda c: _STATUS_ORDER[c.status])
            chk.status, chk.note = worst.status, worst.note
            chk.actual = f"{ends[0].actual} .. {ends[1].actual}"
        notes = [chk.note] if chk.note else []
        if not src["guaranteed"] and chk.status == "meets":
            chk.status = "marginal"
            notes.append(f"the datasheet gives only a {'/'.join(bounds)} value here, "
                         f"not a guaranteed {'/'.join(_LIMIT_OPS[con.op])} limit")
        notes.append(_note(src))
        chk.note = "; ".join(notes)
    worst = max((_STATUS_ORDER[c.status] for c in evaluation.checks), default=0)
    evaluation.status = {0: "meets", 1: "marginal", 2: "fails"}[worst]
    return evaluation
