"""#597 — why each part is not the first choice, and which value would change that.

Nothing here judges a part. The order comes from triage, and "would rank ahead" is found
by giving one candidate one other value and letting triage order them again, so the three
ranking modes, their ties and their missing-value rules all count as they do there.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from silkroute.parts.footprints.triage_checks import (
    CandidateEvaluation,
    Check,
    _check_constraint,
)
from silkroute.parts.footprints.triage_directions import (
    COMPUTED_FIELDS,
    JUNCTION_FIELDS,
    better_direction,
)
from silkroute.parts.footprints.triage_model import (
    PartRequirement,
    _ranking_constraint,
    _to_canonical,
)
from silkroute.parts.footprints.triage_ranking import (
    _rank_key,
    _unknown_axis,
    _why_over_next,
    given_elsewhere,
)
from silkroute.parts.footprints.triage_surface import Judged

from .words import asked, clauses, label, listed, low, sentence, show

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


def _with_value_of(entry: dict, other: dict, axis: str) -> dict:
    """``entry`` with ``other``'s value on one ranking axis."""
    out = {**entry, "candidate": {**entry["candidate"]}, "fields": {**entry["fields"]},
           "field_sources": {**entry["field_sources"]}}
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
        lost = sorted(((top["attributes"][a]["score"] - x["score"], a)
                       for a, x in row["attributes"].items()), key=lambda t: (-t[0], t[1]))
        on = [low(a) + (" (unknown)" if row["attributes"][a]["missing"] else "")
              for d, a in lost if d > 0][:3]
        return sentence(f"Scores {row['score']:.3f} against {top['score']:.3f} for {name}"
                        + (f"; behind on {listed(on)}" if on else ""))
    return sentence(f"{listed(row['dominated_by'])} "
                    f"{'is' if len(row['dominated_by']) == 1 else 'are each'} at least as good "
                    f"on every attribute and better on one")


def _verb(why: str) -> str:
    """Triage says "cheaper than B (...)"; a sentence wants "is cheaper than B (...)"."""
    head = why.split(" ", 1)[0]
    if head in ("meets", "ties", "dominates", "every"):
        return why if head != "every" else f"has figures that all pass: {why}"
    if " is unknown for " in why or " is not given " in why:
        return f"is ahead because {why}"
    return f"has {why}" if why.startswith(("better", "more", "smaller")) else f"is {why}"


# --- what would change it ---------------------------------------------------

def _value_text(axis: str, entry: dict) -> str:
    if axis == "package":
        return str(entry["fields"].get("package_raw") or entry["fields"].get("package"))
    if axis == "stock":
        return f"{entry['candidate'].get('quantity_available'):,}"
    if axis == "price":
        c = entry["candidate"]
        return f"{c['unit_price']:.4g} {c.get('currency') or 'USD'}"
    if axis == "lifecycle":
        return str(entry["candidate"].get("product_status"))
    return show(entry["fields"].get(axis), axis)


def _wanted(axis: str, req: PartRequirement) -> str:
    """Which way is better on an axis, as a word before a value."""
    if axis in ("package", "price"):
        return {"package": "smaller than", "price": "below"}[axis]
    if axis == "stock":
        return "above"
    con = _ranking_constraint(req, axis)
    way = better_direction(axis) if con is None else {">=": "higher", "<=": "lower"}.get(con.op)
    return {"higher": "above", "lower": "below"}.get(way, "closer to what you asked for than")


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
    name, best = low(axis), _value_text(axis, first)
    if axis == "lifecycle":
        return [sentence(f"It would rank ahead if its lifecycle were {best}")] \
            if case.leads(_with_value_of(entry, first, axis), entry) else \
            [sentence(f"With the lifecycle {best} the two would be level")]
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
    elif given_elsewhere(axis, entry) and not given_elsewhere(axis, first):
        text = (f"Its {name}, {_value_text(axis, entry)}, is not given at your operating point: "
                f"{wanted} there would put it ahead")
    else:
        text = (f"It would rank ahead with its {name} at {wanted}; it has "
                f"{_value_text(axis, entry)}").replace(" at below ", " below ").replace(
                    " at above ", " above ")
    return [sentence(text)]


def _change_scored(case: Case, entry: dict) -> list[str]:
    """Weighted and Pareto: which single value of the leader's would be enough."""
    row, first = case.rows[id(entry)], case.first
    enough = [f"{low(a)} ({_value_text(a, first)})" for a in row["attributes"]
              if not case.rows[id(first)]["attributes"][a]["missing"]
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
    return {"why": why, "change": change(case, entry)}


__all__ = ["Case", "Order", "explain", "mpn", "open_points"]
