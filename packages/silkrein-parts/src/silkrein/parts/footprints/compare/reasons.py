"""#597 — why each part is not the first choice, and which value would change that.

Nothing here judges a part. The order comes from triage, and "would rank ahead" is found
by giving one candidate one other value and letting triage order them again, so the three
ranking modes, their ties and their missing-value rules all count as they do there.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from silkrein.parts.footprints.triage_checks import (
    CandidateEvaluation,
    Check,
    _check_constraint,
)
from silkrein.parts.footprints.triage_directions import (
    COMPUTED_FIELDS,
    JUNCTION_FIELDS,
    better_direction,
)
from silkrein.parts.footprints.triage_evidence import evidence, flattered_by
from silkrein.parts.footprints.triage_model import (
    PartRequirement,
    _ranking_constraint,
    _to_canonical,
)
from silkrein.parts.footprints.triage_ranking import (
    _rank_key,
    _unknown_axis,
    _why_over_next,
)
from silkrein.parts.footprints.triage_surface import Judged

from .words import UNKNOWN, asked, clauses, digits, label, listed, low, sentence, show

#: ``(survivors) -> (ordered survivors, best MPNs, ...)``, as triage orders them.
Order = Callable[[list[dict]], tuple]


def mpn(entry: dict) -> str:
    return str(entry["candidate"].get("mpn") or "?")


@dataclass
class Case:
    """One triage result, and the means to order its parts again."""

    judged: Judged
    order: Order
    mode: str
    rows: dict[int, dict]           # the ranked row of each survivor, by id(entry)

    @property
    def first(self) -> dict | None:
        return self.judged.survivors[0] if self.judged.survivors else None

    def leads(self, changed: dict, original: dict) -> bool:
        """Is ``changed`` among the best when it takes the place of ``original``?"""
        rest = [e for e in self.judged.survivors if e is not original]
        return mpn(changed) in self.order([*rest, changed])[1]


# --- a candidate with another value ----------------------------------------

_SPECIAL = {"stock": ("quantity_available",), "price": ("unit_price", "currency"),
            "lifecycle": ("product_status",)}


def _judged_as(entry: dict, other: dict, axis: str) -> CandidateEvaluation:
    """``entry``'s checks with ``other``'s verdict on one field: with its value a part also
    has what triage said of that value. Both were held to the same list of checks, but for
    those that the operating point adds to a part that does not cover it (#816)."""
    mine, theirs = entry["evaluation"].checks, other["evaluation"].checks
    checks = [b if b.field == axis else a for a, b in zip(
        (c for c in mine if not c.fit), (c for c in theirs if not c.fit), strict=True)]
    checks += [*(c for c in mine if c.fit and c.field != axis),
               *(c for c in theirs if c.fit and c.field == axis)]
    out = CandidateEvaluation("meets", checks)
    out.rejudge()
    return out


def _with_value_of(entry: dict, other: dict, axis: str) -> dict:
    """``entry`` with ``other``'s value on one ranking axis, and judged with it."""
    out = {**entry, "candidate": {**entry["candidate"]}, "fields": {**entry["fields"]},
           "field_sources": {**entry["field_sources"]},
           "evaluation": _judged_as(entry, other, axis)}
    if axis in _SPECIAL:
        out["candidate"].update({k: other["candidate"].get(k) for k in _SPECIAL[axis]})
        return out
    for key in ("package", "package_raw") if axis == "package" else (axis,):
        out["fields"][key] = other["fields"].get(key)
    if axis in other["field_sources"]:
        out["field_sources"][axis] = other["field_sources"][axis]
    if axis in JUNCTION_FIELDS and "thermal" in out:
        out["thermal"] = {**out["thermal"], "half_band_k": other["thermal"]["half_band_k"]}
    return out


def _at_its_limits(entry: dict, req: PartRequirement) -> dict | None:
    """``entry`` as it would be if every check it misses were just met, or ``None`` where
    that cannot be said (a package, a text)."""
    out = {**entry, "candidate": {**entry["candidate"]}, "fields": {**entry["fields"]},
           "field_sources": {**entry["field_sources"]}}
    checks = entry["evaluation"].checks
    limits = list(zip(req.constraints, checks, strict=False))
    if any(c.status != "meets" for c in checks[len(limits):]):
        return None                 # a package or a listing's figure: no limit to stand at
    for con, chk in limits:
        if chk.status == "meets":
            continue
        limit = _to_canonical(con.value, con.unit) if con.op in ("<=", ">=", "==") else None
        if limit is None or isinstance(con.value, (str, bool)) or con.field in COMPUTED_FIELDS:
            return None
        if _check_constraint(con, out["fields"]).status != "meets":
            out["fields"][con.field] = limit
        out["field_sources"][con.field] = {"source": "assumed"}
    out["evaluation"] = CandidateEvaluation("meets", [replace(c, status="meets") for c in checks])
    return out


# --- why --------------------------------------------------------------------

_DOUBLED = ("exceeds limit", "below floor", "only ", "must order at least", "unit price ",
            "candidate is missing")


def _check_text(chk: Check, *, fails: bool) -> str:
    has = "no value is known" if chk.actual is None else f"it has {chk.actual}"
    notes = "; ".join(t for t in clauses(chk.note)
                      if t != chk.actual and not t.startswith(_DOUBLED))
    note = f" ({notes})" if notes else ""
    name, limit = label(chk.field), asked(chk.required, chk.field)
    return sentence(f"{name} must be {limit}; {has}{note}" if fails
                    else f"{name}, {limit}, is not shown: {has}{note}")


def open_points(entry: dict) -> list[str]:
    """What keeps a part that does not fail from being shown to meet the spec."""
    return [_check_text(c, fails=False) for c in entry["evaluation"].marginal_reasons]


def _behind(case: Case, entry: dict) -> str:
    """Why ``entry`` ranks after the first part."""
    first, row = case.first, case.rows[id(entry)]
    name = mpn(first)
    if case.mode == "lexicographic" or entry["evaluation"].tier != first["evaluation"].tier:
        why = _why_over_next(first, entry, case.judged.priorities, case.judged.req)
        return sentence(f"{name} {_verb(why)}")
    if case.mode == "weighted":
        top = case.rows[id(first)]
        lost = sorted(((top["attributes"][a]["score"] / x["score"], a)
                       for a, x in row["attributes"].items()), key=lambda t: (-t[0], t[1]))
        on = [low(a) + (" (unknown)" if row["attributes"][a]["missing"] else "")
              for d, a in lost if d > 1][:3]
        return sentence(f"Scores {row['score']:.3g} against {top['score']:.3g} for {name}"
                        + (f"; behind on {listed(on)}" if on else ""))
    return _dominated(case, row)


def _dominated(case: Case, row: dict) -> str:
    """Pareto: which parts are no worse, and on what. An attribute that counts as missing was
    not compared, and a value that was set aside is no better or worse than theirs (#927).
    What no part states is left out."""
    who = (f"{listed(row['dominated_by'])} "
           f"{'is' if len(row['dominated_by']) == 1 else 'are each'} at least as good on every "
           f"attribute")
    left = {a: x for a, x in row["attributes"].items() if x["missing"]
            and not all(r["attributes"][a]["missing"] for r in case.rows.values())}
    if not left:
        return sentence(f"{who} and better on one")
    out = [f"{low(a)} ({x['value']}, {x['note']})" if "note" in x else f"{low(a)} (unknown)"
           for a, x in left.items()]
    return sentence(f"{who} that was compared. Not compared: its {listed(out)}")


def _verb(why: str) -> str:
    """Triage says "cheaper than B (...)"; a sentence wants "is cheaper than B (...)"."""
    head = why.split(" ", 1)[0]
    if head in ("meets", "ties", "dominates", "every"):
        return why if head != "every" else f"has figures that all pass: {why}"
    if any(w in why for w in (" is unknown for ", " is not given ", " is less certain for ")):
        return f"is ahead because {why}"
    return f"has {why}" if why.startswith(("better", "more", "smaller")) else f"is {why}"


# --- what would change it ---------------------------------------------------

def _way(axis: str, req: PartRequirement) -> str | None:
    """Which way is better on an axis: "higher", "lower" or neither."""
    if axis in ("package", "price", "stock"):
        return "higher" if axis == "stock" else "lower"
    con = _ranking_constraint(req, axis)
    return better_direction(axis) if con is None else {">=": "higher", "<=": "lower"}.get(con.op)


def _value_text(axis: str, entry: dict, req: PartRequirement) -> str:
    """An entry's value. What has to be left out of a long number goes to the better side:
    where the value is one that would be enough, the one that is written is too."""
    c, way = entry["candidate"], _way(axis, req)
    if axis == "package":
        value = entry["fields"].get("package_raw") or entry["fields"].get("package")
    elif axis == "stock":
        have = c.get("quantity_available")
        value = None if have is None else f"{have:,}"
    elif axis == "price":
        value = None if c.get("unit_price") is None else \
            f"{digits(c['unit_price'], 6, way)} {c.get('currency') or 'USD'}"
    elif axis == "lifecycle":
        value = c.get("product_status")
    else:
        value = entry["fields"].get(axis)
        value = None if value is None else show(value, axis, way)
    return UNKNOWN if value in (None, "") else str(value)


def _wanted(axis: str, req: PartRequirement) -> str:
    """Which way is better on an axis, as a word before a value."""
    if axis == "package":
        return "smaller than"
    return {"higher": "above", "lower": "below"}.get(
        _way(axis, req), "closer to what you asked for than")


def _deciding_axis(case: Case, entry: dict) -> str | None:
    pri, req = case.judged.priorities, case.judged.req
    ours, theirs = (_rank_key(e, pri, req) for e in (case.first, entry))
    return next((pri[i - 1] for i in range(1, len(pri) + 1) if ours[i] != theirs[i]), None)


def _change_lexicographic(case: Case, entry: dict) -> list[str]:
    first, req = case.first, case.judged.req
    axis = _deciding_axis(case, entry)
    if axis is None:
        return [sentence(f"Nothing in the ranking separates it from {mpn(first)}: the order is "
                         f"that of the part numbers, and any better value decides")]
    name, best = low(axis), _value_text(axis, first, req)
    if axis == "lifecycle":
        text = f"It would rank ahead if its lifecycle were {best}" \
            if case.leads(_with_value_of(entry, first, axis), entry) else \
            f"With the lifecycle {best} the two would be level"
        return [sentence(f"Its lifecycle is unknown. {text}" if _unknown_axis(axis, req, entry)
                         else text)]
    way = _wanted(axis, req)
    equal = case.leads(_with_value_of(entry, first, axis), entry)
    if axis in JUNCTION_FIELDS:
        return [sentence(f"It would rank ahead with a {name} better than {best} by more than the "
                         f"board model's band"
                         + ("; within the band the two tie, and it is ahead on what comes next"
                            if equal else ""))]
    wanted = f"{best} or better" if equal else f"{way} {best}"
    if _unknown_axis(axis, req, entry):
        text = f"Its {name} is unknown: {wanted} would put it ahead"
    elif evidence(axis, entry) > evidence(axis, first) > 0:
        text = (f"Its {name}, {_value_text(axis, entry, req)}, cannot be held against {best}: "
                f"{flattered_by(axis, entry)}; {wanted}, as well shown, would put it ahead")
    elif evidence(axis, entry) and not evidence(axis, first):
        text = (f"Its {name}, {_value_text(axis, entry, req)}, is not given at your operating "
                f"point: {wanted} there would put it ahead")
    else:
        text = (f"It would rank ahead with its {name} at {wanted}; it has "
                f"{_value_text(axis, entry, req)}").replace(" at below ", " below ").replace(
                    " at above ", " above ")
    return [sentence(text)]


def _change_scored(case: Case, entry: dict) -> list[str]:
    """Weighted and Pareto: which single value of the leader's would be enough."""
    first, req = case.first, case.judged.req
    # a requirement it is not shown to meet may hold it back though nothing ranks on it
    axes = dict.fromkeys([*case.rows[id(entry)]["attributes"],
                          *(c.field for c in entry["evaluation"].marginal_reasons
                            if c.field in _SPECIAL or c.field in first["fields"])])
    known = case.rows[id(first)]["attributes"]
    enough = [f"{low(a)} ({text})" for a in axes
              if not (a in known and known[a]["missing"])
              and (text := _value_text(a, first, req)) != UNKNOWN
              and case.leads(_with_value_of(entry, first, a), entry)]
    if not enough:
        return [sentence(f"No single value of {mpn(first)}'s would put it ahead")]
    return [sentence(f"It would be {'a best part' if case.mode == 'pareto' else 'first'} with "
                     f"{mpn(first)}'s {listed(enough, 'or')}")]


def _change_unmet(case: Case, entry: dict) -> list[str]:
    checks = entry["evaluation"].violations or entry["evaluation"].marginal_reasons
    names = listed([f"{low(c.field)} {asked(c.required, c.field)}" for c in checks])
    fails = bool(entry["evaluation"].violations)
    head = f"It takes a value that shows {names}"
    if fails:
        that = "that" if len(checks) == 1 else "those"
        head = f"It is in only with {names}, or if you no longer ask for {that}"
    also = entry["evaluation"].marginal_reasons if fails else []
    if also:
        head += f"; {listed([low(c.field) for c in also])} would still have to be shown"
    out = [sentence(head)]
    met = _at_its_limits(entry, case.judged.req)
    if met is not None and case.first is not None:
        leads = case.leads(met, entry)
        out.append(sentence(f"If it only just met what it misses, it would "
                            f"{'rank ahead of' if leads else 'still rank after'} "
                            f"{mpn(case.first)}"))
    return out


def explain(case: Case, entry: dict) -> dict:
    """``{"why": [...], "change": [...]}`` for a part that is not (one of) the best."""
    ev, first = entry["evaluation"], case.first
    if ev.violations:
        return {"why": [_check_text(c, fails=True) for c in ev.violations],
                "change": _change_unmet(case, entry)}
    why = [_behind(case, entry), *open_points(entry)]
    if ev.tier != first["evaluation"].tier:
        return {"why": why, "change": _change_unmet(case, entry)}
    change = _change_lexicographic if case.mode == "lexicographic" else _change_scored
    return {"why": why, "change": [
        *change(case, entry), *(_change_unmet(case, entry) if ev.marginal_reasons else [])]}


__all__ = ["Case", "Order", "explain", "mpn", "open_points"]
