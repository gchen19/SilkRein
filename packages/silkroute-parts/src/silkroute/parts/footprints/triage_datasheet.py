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
  full temperature range) give the most conservative bound, compared in the
  field's own unit (900 nA against 5 µA), whatever order the table lists them.
* **Rows that disagree decide nothing.** Typical values at several conditions
  (12 MHz at VS = 5 V, 1.5 MHz at 1.8 V), or several operating spans, are each
  judged. When some pass and some fail, and the spec does not say which
  condition applies, the check is ``marginal`` and names every row (#580). The
  value reported is the worst typical, or the overlap of the spans.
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
    Check,
    _check_constraint,
)
from silkroute.parts.footprints.triage_directions import (
    SETTABLE_FIELDS,
    better_direction,
)
from silkroute.parts.footprints.triage_model import (
    Constraint,
    PartRequirement,
    _to_canonical,
)
from silkroute.parts.footprints.triage_units import Quantity

__all__ = ["apply_datasheet_checks", "datasheet_fields", "load_tables"]

_LIMIT_OPS = {">=": ("min",), "<=": ("max",), "range": ("min", "max")}
# for each bound, which of two candidate values is the conservative one
_WORSE = {"min": min, "max": max}

#: One bound read from one row: the value in the field's canonical unit, the
#: bound's name and the row.
_Reading = tuple[Quantity, str, dict]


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


def _readings(rows: list[dict], bound: str) -> list[_Reading]:
    """``bound`` of every row that gives it in a unit triage can read, sorted
    so that the table's row order cannot matter."""
    got = [(q, bound, r) for r in rows if r.get(bound) is not None
           and (q := EC.row_quantity(r[bound], r["unit"])) is not None]
    return sorted(got, key=lambda x: (x[0].value, str(x[2].get("conditions") or ""),
                                      str(x[2].get("parameter") or "")))


def _limit(rows: list[dict], bound: str) -> _Reading | None:
    """The most conservative guaranteed ``min`` or ``max`` across ``rows``."""
    got = _readings(rows, bound)
    if not got:
        return None
    worst = _WORSE[bound](x[0].value for x in got)
    return next(x for x in got if x[0].value == worst)


def _worst(got: list[_Reading], con: Constraint | None, field: str) -> _Reading:
    """The least favourable of several readings for ``con`` (or, with no
    constraint, for the field's better direction)."""
    op = con.op if con is not None else {"higher": ">=", "lower": "<="}.get(
        better_direction(field))
    if op == ">=":
        return got[0]
    if op in ("==", "range"):
        ends = con.value if op == "range" else [con.value]
        aim = [q.value for q in (_to_canonical(v, con.unit) for v in ends) if q]
        if aim:
            mid = sum(aim) / len(aim)
            return max(got, key=lambda x: abs(x[0].value - mid))
    return got[-1]


def _spans(rows: list[dict]) -> list[tuple[_Reading, _Reading]]:
    """Every row's operating span, in an order the table's cannot change."""
    got = [(lo[0], hi[0]) for r in rows
           if (lo := _readings([r], "min")) and (hi := _readings([r], "max"))]
    return sorted(got, key=lambda s: (s[0][0].value, s[1][0].value,
                                      str(s[0][2].get("conditions") or "")))


def _choose_span(rows: list[dict]) -> tuple | None:
    """The overlap of the rows' spans: where every row says the part runs."""
    spans = _spans(rows)
    if not spans:
        return None
    lo = max((s[0] for s in spans), key=lambda x: x[0].value)
    hi = min((s[1] for s in spans), key=lambda x: x[0].value)
    if lo[0].value > hi[0].value:           # no overlap: show the narrowest row
        lo, hi = min(spans, key=lambda s: (s[1][0].value - s[0][0].value, s[0][0].value))
    distinct = {(a[0].value, b[0].value) for a, b in spans}
    return (lo[0], hi[0]), [lo, hi], True, spans if len(distinct) > 1 else []


def _choose(rows: list[dict], con: Constraint | None, field: str) -> tuple | None:
    """``(value, readings used, guaranteed, alternatives)``, or ``None`` when no
    row helps. ``alternatives`` holds every reading when they differ and no
    rule makes one of them the limit."""
    if EC.QUANTITIES[field][1] == "interval":
        return _choose_span(rows)
    need = _LIMIT_OPS.get(con.op, ()) if con is not None else ()
    limits = [x for b in need if (x := _limit(rows, b)) is not None]
    if need and len(limits) == len(need):
        return limits[0][0], limits, True, []
    # no limit wanted (``==``, enum, unconstrained), or the limit is missing:
    # the typical, else whichever bound there is — a limit is then unguaranteed
    order = ("typ", "max", "min") if need else ("typ", "min", "max")
    got = next((g for b in order if (g := _readings(rows, b))), None)
    if got is None:
        return None
    pick = _worst(got, con, field)
    differ = len({x[0].value for x in got}) > 1
    return pick[0], [pick], not need, [(x,) for x in got] if differ else []


def _reading_dict(x: _Reading) -> dict:
    _, bound, r = x
    return {"bound": bound, "value": r[bound], "unit": r["unit"],
            "parameter": r["parameter"], "conditions": r.get("conditions"),
            "page": r.get("page")}


def _source(table: EC.ECTable, how: str, chosen: tuple, replaced: Any) -> dict:
    _, used, guaranteed, alternatives = chosen
    return {"source": "datasheet", "mpn": table.mpn, "match": how,
            "reviewed": table.reviewed, "origin": table.origin, "file": table.file,
            "bounds": [_reading_dict(x) for x in used], "guaranteed": guaranteed,
            "replaced": _display(replaced) if replaced is not None else None,
            **({"rows_differ": [[_reading_dict(x) for x in alt] for alt in alternatives]}
               if alternatives else {})}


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
                                if f not in ("package_raw", "output_kind")}
    hits = EC.match_tables(_names(candidate), tables)
    if not hits:
        return fields, sources
    wanted = {s.field for s in CLASS_ATTRIBUTE_MAPS[req.part_class]["fields"]}
    wanted |= {c.field for c in req.constraints}
    constraints = {c.field: c for c in req.constraints}
    out = dict(fields)
    # a table's output voltage is a fixed part's; it says nothing of what an
    # adjustable one can be set to (#582)
    settable = {f for f in SETTABLE_FIELDS if isinstance(fields.get(f), tuple)}
    for quantity in sorted((wanted & set(EC.QUANTITIES)) - settable):
        for table, how in hits:
            chosen = _choose(_rows_for(table, quantity), constraints.get(quantity),
                             quantity)
            if chosen is None:
                continue
            sources[quantity] = _source(table, how, chosen, fields.get(quantity))
            out[quantity] = chosen[0]
            break
    return out, sources


def _reading_text(r: dict) -> str:
    return (f"{r['bound']} {r['value']:g} {r['unit']}".strip()
            + (f" at {r['conditions']}" if r.get("conditions") else "")
            + (f" p.{r['page']}" if r.get("page") else ""))


def _note(src: dict) -> str:
    b = ", ".join(_reading_text(r) for r in src["bounds"])
    who = "reviewed" if src["reviewed"] else "unreviewed extraction"
    return f"datasheet {src['mpn']} ({b}; {who})"


def _judge_rows(chk: Check, con: Constraint, rows_differ: list[list[dict]]) -> str | None:
    """Judge each differing row on its own. One verdict: it stands. Several:
    ``marginal``, and the returned note says which row gives which."""
    verdicts = []
    for row in rows_differ:
        qs = [EC.row_quantity(r["value"], r["unit"]) for r in row]
        one = _check_constraint(con, {chk.field: qs[0] if len(qs) == 1 else tuple(qs)})
        verdicts.append((one, ", ".join(_reading_text(r) for r in row)))
    if len({one.status for one, _ in verdicts}) == 1:
        # the overlap of spans can miss where every single row passes, or back
        chk.status, chk.note = verdicts[0][0].status, chk.note or verdicts[0][0].note
        return None
    chk.status, chk.note = "marginal", ""
    return ("the datasheet's rows disagree and the spec does not say which applies: "
            + "; ".join(f"{text} {one.status}" for one, text in verdicts))


def apply_datasheet_checks(req: PartRequirement, evaluation: CandidateEvaluation,
                           fields: dict, sources: dict) -> CandidateEvaluation:
    """Re-judge each check whose field came from a datasheet: a ``range``
    check at both bounds, rows that disagree row by row, a ``meets`` on an
    unguaranteed value demoted to ``marginal``, and each such check's note
    naming its source and conditions. Recomputes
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
            ends = [_check_constraint(con, {chk.field: EC.row_quantity(r["value"], r["unit"])})
                    for r in (bounds["min"], bounds["max"])]
            worst = max(ends, key=lambda c: _STATUS_ORDER[c.status])
            chk.status, chk.note = worst.status, worst.note
            chk.actual = f"{ends[0].actual} .. {ends[1].actual}"
        disagree = _judge_rows(chk, con, src["rows_differ"]) \
            if "rows_differ" in src else None
        notes = [n for n in (chk.note, disagree) if n]
        if not src["guaranteed"] and chk.status == "meets":
            chk.status = "marginal"
            notes.append(f"the datasheet gives only a {'/'.join(bounds)} value here, "
                         f"not a guaranteed {'/'.join(_LIMIT_OPS[con.op])} limit")
        notes.append(_note(src))
        chk.note = "; ".join(notes)
    evaluation.rejudge()
    return evaluation
