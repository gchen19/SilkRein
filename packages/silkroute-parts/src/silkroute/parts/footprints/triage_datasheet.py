"""#462 — datasheet electrical-characteristics values in ``triage_parts``.

A candidate with a ``kicad_mcp.electrical_characteristics/1`` table
(:mod:`silkroute.parts.extraction.electrical_characteristics`) has its fields
taken from that table instead of from the distributor's parametrics. This
module only chooses each field's VALUE and says where it came from; the
constraint checks and the ranking are the ones triage already runs.

The rules:

* **The operating point first (#590).** Where the spec states one, the rows given
  there are the only ones read, and of several sources the most trusted that has
  such a value: a distributor's 200 mV ``@ 300mA`` goes before a datasheet's 20 mV
  at 10 mA. Where no source has one, the rules below choose, and a pass is
  ``marginal`` with the reason ("given at 5 V, project is 1.8 V").
* **Datasheet over distributor.** A table row whose ``quantity`` is one of the
  candidate class's fields, or a field the spec constrains, replaces the
  distributor's value. The field's source names the table, page, conditions
  and bound, and the distributor value it replaced.
* **Reviewed over unreviewed.** When several tables match a candidate, a
  field is taken from a reviewed table first. An unreviewed table (an LLM
  extraction nobody has read) is still used, as pin-limit tables are, and
  every value from it says ``reviewed: false``. Two tables of one MPN that are
  equally reviewed are read as one table, with a warning.
* **The bound a constraint needs.** ``>=`` reads the row's ``min``, ``<=`` its
  ``max``, ``range`` both (the worse check wins); ``==``, ``enum`` and an
  unconstrained field read ``typ``. Several rows for one quantity (25 °C and
  full temperature range) give the most conservative bound, compared in the
  field's own unit (900 nA against 5 µA), whatever order the table lists them.
* **One constraint, one check.** Two constraints on a field (``>= 15 MHz`` and
  ``<= 50 MHz``) each read the bound they need and are judged on their own; the
  field's ranking value is the one the ranking's constraint reads.
* **A limit does not hide a worse typical.** When the guaranteed limit passes
  and a row without that bound (a typical of 1.5 MHz at 1.8 V) does not, the
  check is ``marginal`` and names both.
* **Rows that disagree decide nothing.** Typical values at several conditions
  (12 MHz at VS = 5 V, 1.5 MHz at 1.8 V), or several operating spans, are each
  judged. When some pass and some fail, and the spec does not say which
  condition applies, the check is ``marginal`` and names every row (#580). The
  value reported is the worst typical, or the overlap of the spans.
* **A ``typ`` is not a limit.** When a ``>=`` / ``<=`` / ``range`` constraint's
  bound is missing, the value used is the typical (or the other bound), and the
  note says that nothing is guaranteed. A pass on a typical counts where the
  distributor's figure for the field is a typical too, which passes as well
  (#590); otherwise (a dropout, listed as a maximum; a CMRR, not listed) and on
  the other bound it is ``marginal``. A ``fails`` stands. A ``range`` with one of
  its two limits missing still fails on the other: a guaranteed 1 MHz minimum is
  below 3..6 MHz whatever the typical.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from silkroute.parts.extraction import electrical_characteristics as EC
from silkroute.parts.footprints.triage_attributes import (
    CLASS_ATTRIBUTE_MAPS,
    field_readings,
)
from silkroute.parts.footprints.triage_checks import (
    _STATUS_ORDER,
    CandidateEvaluation,
    Check,
    _check_constraint,
    _target,
    evaluate_candidate,
    hold_to_point,
    listing_sources,
    point_source,
    settle_fields,
)
from silkroute.parts.footprints.triage_conditions import (
    Asked,
    Gap,
    Given,
    at_point,
    gaps,
    read_conditions,
)
from silkroute.parts.footprints.triage_directions import (
    SETTABLE_FIELDS,
    better_direction,
)
from silkroute.parts.footprints.triage_model import (
    Constraint,
    PartRequirement,
    _ranking_constraint,
)
from silkroute.parts.footprints.triage_units import Quantity, _le, _same

__all__ = ["apply_datasheet_checks", "datasheet_fields", "evaluate_with_tables",
           "load_tables"]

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


def _given(r: dict) -> Given:
    return read_conditions(r.get("conditions"), r.get("measured_at"))


def _rows_for(table: EC.ECTable, quantity: str, point: dict[str, Asked]) -> list[dict]:
    """The table's rows for ``quantity`` that say most about the operating point."""
    return at_point(
        quantity, [r for r in table.parameters if r.get("quantity") == quantity], point,
        lambda r: (_given(r), frozenset(b for b in ("min", "typ", "max")
                                        if r.get(b) is not None)))


def _far(quantity: str, rows: list[dict], point: dict[str, Asked]) -> dict[str, Gap]:
    """Why the rows read are not at the operating point, the worst of them for each
    condition."""
    out: dict[str, Gap] = {}
    for r in rows:
        for word, gap in gaps(quantity, _given(r), point).items():
            if word not in out or gap.level > out[word].level:
                out[word] = gap
    return out


def _order(x: _Reading) -> tuple:
    """Sorts readings on everything a note or source shows of them, so that the
    table's row order cannot matter."""
    q, bound, r = x
    return (q.value, str(r.get("conditions") or ""), str(r.get("parameter") or ""),
            r.get("page") or 0, r["unit"], bound)


def _readings(rows: list[dict], bound: str) -> list[_Reading]:
    """``bound`` of every row that gives it in a unit triage can read, sorted."""
    return sorted(((q, bound, r) for r in rows if r.get(bound) is not None
                   and (q := EC.row_quantity(r[bound], r["unit"])) is not None), key=_order)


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
    aim = None if con is None else _target(con)
    if aim is not None:
        return max(got, key=lambda x: abs(x[0].value - aim))
    return got[-1]


def _spans(rows: list[dict]) -> list[tuple[_Reading, _Reading]]:
    """Every row's operating span, in an order the table's cannot change."""
    got = [(lo[0], hi[0]) for r in rows
           if (lo := _readings([r], "min")) and (hi := _readings([r], "max"))]
    return sorted(got, key=lambda s: (s[0][0].value, _order(s[1]), _order(s[0])))


def _choose_span(rows: list[dict]) -> tuple | None:
    """The overlap of the rows' spans: where every row says the part runs."""
    spans = _spans(rows)
    if not spans:
        return None
    lo = max((s[0] for s in spans), key=lambda x: x[0].value)
    hi = min((s[1] for s in spans), key=lambda x: x[0].value)
    if not _le(lo[0].value, hi[0].value):   # no overlap: show the narrowest row
        lo, hi = min(spans, key=lambda s: (s[1][0].value - s[0][0].value, s[0][0].value))
    differ = not all(_same(a[0].value, spans[0][0][0].value)
                     and _same(b[0].value, spans[0][1][0].value) for a, b in spans)
    return (lo[0], hi[0]), [lo, hi], True, spans if differ else []


def _verdict(con: Constraint, x: _Reading) -> int:
    """How ``con`` judges one reading, as a ``_STATUS_ORDER`` rank."""
    return _STATUS_ORDER[_check_constraint(con, {con.field: x[0]}).status]


def _doubts(rows: list[dict], con: Constraint, limits: list[_Reading]) -> list[tuple]:
    """The rows a passing guaranteed limit would hide: those that lack the bound
    ``con`` needs and do worse on their typical (or their other bound).

    Returned with the limits, as alternatives; empty when there are none, or
    when a limit fails, which settles the check."""
    need = _LIMIT_OPS[con.op]
    passed = max(_verdict(con, x) for x in limits)
    if passed == _STATUS_ORDER["fails"]:
        return []
    others = [b for b in ("typ", "min", "max") if b not in need]
    lacking = [r for r in rows if not all(_readings([r], b) for b in need)]
    seen = [g[0] for r in lacking
            if (g := next((g for b in others if (g := _readings([r], b))), None))]
    worse = sorted((x for x in seen if _verdict(con, x) > passed), key=_order)
    return [(x,) for x in (*limits, *worse)] if worse else []


def _choose(rows: list[dict], con: Constraint | None, field: str) -> tuple | None:
    """``(value, readings used, guaranteed, alternatives)``, or ``None`` when no
    row helps. ``alternatives`` holds every reading when they differ and no
    rule makes one of them the limit."""
    if EC.QUANTITIES[field][1] == "interval":
        return _choose_span(rows)
    need = _LIMIT_OPS.get(con.op, ()) if con is not None else ()
    limits = [x for b in need if (x := _limit(rows, b)) is not None]
    if con is not None and limits:
        # a range has two: one that fails settles it, with the other missing or not
        failed = [x for x in limits if _verdict(con, x) == _STATUS_ORDER["fails"]]
        if failed or len(limits) == len(need):
            return limits[0][0], limits, True, _doubts(rows, con, limits)
    # no limit wanted (``==``, enum, unconstrained), or the limit is missing:
    # the typical, else whichever bound there is — a limit is then unguaranteed
    order = ("typ", "max", "min") if need else ("typ", "min", "max")
    got = next((g for b in order if (g := _readings(rows, b))), None)
    if got is None:
        return None
    pick = _worst(got, con, field)
    differ = not _same(got[0][0].value, got[-1][0].value)
    return pick[0], [pick], not need, [(x,) for x in got] if differ else []


def _reading_dict(x: _Reading) -> dict:
    _, bound, r = x
    return {"bound": bound, "value": r[bound], "unit": r["unit"],
            "parameter": r["parameter"], "conditions": r.get("conditions"),
            **({"measured_at": r["measured_at"]} if r.get("measured_at") else {}),
            "page": r.get("page")}


def _pick_dict(chosen: tuple) -> dict:
    """What was read: the bounds, whether they are limits, and the other rows."""
    _, used, guaranteed, alternatives = chosen
    return {"bounds": [_reading_dict(x) for x in used], "guaranteed": guaranteed,
            **({"rows_differ": [[_reading_dict(x) for x in alt] for alt in alternatives]}
               if alternatives else {})}


def _source(table: EC.ECTable, how: str, chosen: tuple, replaced: Any,
            own: list[dict], at: dict) -> dict:
    return {"source": "datasheet", "mpn": table.mpn, "match": how,
            "reviewed": table.reviewed, "origin": table.origin, "file": table.file,
            "replaced": _display(replaced) if replaced is not None else None,
            **_pick_dict(chosen), **at,
            # several constraints on the field: what each one read, in spec order
            **({"by_constraint": own} if len(own) > 1 else {})}


def _display(v: Any) -> str:
    if isinstance(v, Quantity):
        return v.display()
    if isinstance(v, tuple) and len(v) == 2 and all(isinstance(q, Quantity) for q in v):
        return f"{v[0].display()} .. {v[1].display()}"
    return str(v)


def _shown(source: dict) -> bool:
    return source.get("operating_point", {}).get("shown", True)


def datasheet_fields(req: PartRequirement, candidate: dict, fields: dict,
                     tables: list[EC.ECTable],
                     sources: dict | None = None) -> tuple[dict, dict]:
    """``(fields, sources)``: the candidate's fields with datasheet values in
    place of distributor ones, and ``{field: source}`` for every field.

    ``sources`` are the distributor values' (:func:`listing_sources`), else
    ``{"source": "distributor"}`` each. With no matching table both come back
    unchanged. A field with several constraints also lists what each one read
    (``by_constraint``)."""
    if sources is None:
        sources = {f: {"source": "distributor"} for f in fields
                   if f not in ("package_raw", "output_kind")}
    hits = EC.match_tables(_names(candidate), tables)
    if not hits:
        return fields, sources
    wanted = {s.field for s in CLASS_ATTRIBUTE_MAPS[req.part_class]["fields"]}
    wanted |= {c.field for c in req.constraints}
    out, sources = dict(fields), dict(sources)
    # a table's output voltage is a fixed part's; it says nothing of what an
    # adjustable one can be set to (#582), whichever vendor calls it adjustable
    readings = field_readings(req.part_class, candidate)
    settable = {f for f in SETTABLE_FIELDS
                if any(isinstance(x.value, tuple) for x in readings.get(f, []))}
    for quantity in sorted((wanted & set(EC.QUANTITIES)) - settable):
        found = [hit for table, how in hits
                 if (hit := _from_table(req, table, how, quantity, fields.get(quantity)))]
        if quantity in fields:
            found.append((fields[quantity], sources[quantity]))
        if found:       # the most trusted that is given at the operating point, or at all
            out[quantity], sources[quantity] = next(
                (hit for hit in found if _shown(hit[1])), found[0])
    return out, sources


def _from_table(req: PartRequirement, table: EC.ECTable, how: str, quantity: str,
                replaced: Any) -> tuple[Any, dict] | None:
    """``(value, source)`` for one field from one table, if it has a row for it."""
    point = req.point()
    rows = _rows_for(table, quantity, point)
    chosen = _choose(rows, _ranking_constraint(req, quantity), quantity)
    if chosen is None:
        return None
    own = [{"required": c.required_display(),
            **_pick_dict(_choose(rows, c, quantity) or chosen)}
           for c in req.constraints if c.field == quantity]
    at = point_source(quantity, _far(quantity, [r for *_, r in chosen[1]], point), req)
    return chosen[0], _source(table, how, chosen, replaced, own, at)


def _reading_text(r: dict) -> str:
    return (f"{r['bound']} {r['value']:g} {r['unit']}".strip()
            + (f" at {r['conditions']}" if r.get("conditions") else "")
            + (f" p.{r['page']}" if r.get("page") else ""))


def _note(src: dict) -> str:
    b = ", ".join(_reading_text(r) for r in src["bounds"])
    who = "reviewed" if src["reviewed"] else "unreviewed extraction"
    return f"datasheet {src['mpn']} ({b}; {who})"


def _row_value(row: list[dict]) -> Any:
    """The value of one row's readings: a quantity, or a span from two."""
    qs = [EC.row_quantity(r["value"], r["unit"]) for r in row]
    return qs[0] if len(qs) == 1 else tuple(qs)


def _judge_rows(chk: Check, con: Constraint, rows_differ: list[list[dict]]) -> str | None:
    """Judge each differing row on its own. One verdict: it stands. Several:
    ``marginal``, and the returned note says which row gives which."""
    verdicts = [(_check_constraint(con, {con.field: _row_value(row)}),
                 ", ".join(_reading_text(r) for r in row)) for row in rows_differ]
    if len({one.status for one, _ in verdicts}) == 1:
        # the overlap of spans can miss where every single row passes, or back
        chk.status, chk.note = verdicts[0][0].status, chk.note or verdicts[0][0].note
        return None
    chk.status, chk.note = "marginal", ""
    return ("the datasheet's rows disagree and the spec does not say which applies: "
            + "; ".join(f"{text} {one.status}" for one, text in verdicts))


def _listed_as_typical(part_class: str) -> set[str]:
    """The fields whose distributor figure is itself a typical, by its name: a
    ``Gain Bandwidth Product``, not a ``Voltage Dropout (Max)``."""
    return {s.field for s in CLASS_ATTRIBUTE_MAPS[part_class]["fields"]
            if not any(p.endswith(("(Max)", "(Min)")) for p in s.attributes)}


def _judge(chk: Check, con: Constraint, src: dict, req: PartRequirement) -> None:
    """Set ``chk`` to the verdict of ``con`` on what ``src`` says it read, held to the
    operating point."""
    bounds = src["bounds"]
    interval = EC.QUANTITIES[con.field][1] == "interval"
    ends = [_check_constraint(con, {con.field: _row_value(row)})
            for row in ([bounds] if interval else [[r] for r in bounds])]
    worst = max(ends, key=lambda c: _STATUS_ORDER[c.status])
    chk.status, chk.note = worst.status, worst.note
    chk.actual = " .. ".join(str(c.actual) for c in ends)
    disagree = _judge_rows(chk, con, src["rows_differ"]) if src.get("rows_differ") else None
    notes = [n for n in (chk.note, disagree) if n]
    if not src["guaranteed"] and chk.status == "meets":
        # a typical passes where a distributor's would (#590); the bound on the other
        # side ("never above 9 MHz", for >= 5) shows nothing
        if con.field not in _listed_as_typical(req.part_class) or any(
                r["bound"] != "typ" for r in bounds):
            chk.status = "marginal"
        notes.append(f"the datasheet gives only a {'/'.join(r['bound'] for r in bounds)} "
                     f"value here, not a guaranteed {'/'.join(_LIMIT_OPS[con.op])} limit")
    chk.note = "; ".join([*notes, _note(src)])
    hold_to_point(chk, _far(con.field, bounds, req.point()))


def apply_datasheet_checks(req: PartRequirement, evaluation: CandidateEvaluation,
                           fields: dict, sources: dict) -> CandidateEvaluation:
    """Re-judge each constraint whose field came from a datasheet on the bound
    it needs: a ``range`` at both, rows that disagree row by row, a pass on a value
    not given at the operating point demoted to ``marginal``, each note naming its
    source and conditions. Recomputes the candidate's status; returns the same
    evaluation object."""
    nth: dict[str, int] = {}
    # evaluate_candidate puts one check per constraint first, in spec order
    for con, chk in zip(req.constraints, evaluation.checks, strict=False):
        src = sources.get(con.field)
        if not src or src.get("source") != "datasheet":
            continue
        i = nth[con.field] = nth.get(con.field, -1) + 1
        _judge(chk, con, {**src, **src["by_constraint"][i], "rows_differ":
                          src["by_constraint"][i].get("rows_differ")}
               if "by_constraint" in src else src, req)
    evaluation.rejudge()
    return evaluation


def evaluate_with_tables(req: PartRequirement, candidate: dict, tables: list[EC.ECTable],
                         ) -> tuple[dict, dict, CandidateEvaluation]:
    """``(fields, sources, evaluation)``: one candidate judged on its datasheet
    tables' values and the distributor's."""
    fields, readings = settle_fields(req, candidate)
    fields, sources = datasheet_fields(req, candidate, fields, tables,
                                       listing_sources(req, fields, readings))
    listed = {f: found for f, found in readings.items()
              if sources[f]["source"] == "distributor"}
    return fields, sources, apply_datasheet_checks(
        req, evaluate_candidate(req, candidate, fields, listed), fields, sources)
