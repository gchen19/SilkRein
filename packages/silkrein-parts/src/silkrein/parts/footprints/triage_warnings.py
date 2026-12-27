"""What a ranking compared that may not be comparable (#591)."""
from __future__ import annotations

from collections.abc import Callable

from silkrein.parts.footprints.triage_checks import lifecycle_kind
from silkrein.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    LOSS_FIELDS,
    RULES,
    span_for,
    span_text,
)
from silkrein.parts.footprints.triage_directions import RAIL_FIELDS
from silkrein.parts.footprints.triage_evidence import evidence
from silkrein.parts.footprints.triage_fit import conditions, is_typical
from silkrein.parts.footprints.triage_model import PartRequirement
from silkrein.parts.footprints.triage_ranking import (
    _fmt_axis,
    _priority_component,
    _unknown_axis,
)
from silkrein.parts.footprints.triage_units import Quantity, _same

#: Ranks parts as the triage at hand does; gives the part numbers of the best.
Order = Callable[[list[dict]], list[str]]


def _differing(req: PartRequirement, entries: list[dict], field: str) -> list[str]:
    """One text per condition that decides ``field``, that the spec does not state and
    at which the entries' values differ. For a rejection or a noise that is the
    frequency: 40 dB at 1 MHz is more than 46 dB at 100 kHz."""
    given = {str(e["candidate"].get("mpn") or "?"): g for e in entries
             if (g := conditions(e, field, req.part_class)) is not None}
    out = []
    for rule in RULES:
        if rule.word in req.point() or field not in rule.must_state or (
                field not in LOSS_FIELDS and rule.word != "frequency"):
            continue
        at: dict[str, list[str]] = {}
        for mpn, g in given.items():
            span = span_for(rule, g)
            if span is None and rule.word == "ambient":
                continue                # hardly any listing states one
            text = "not stated" if span is None else span_text(
                span, CONDITION_UNITS[rule.given[0]])
            at.setdefault(text, []).append(mpn)
        if len(at) > 1:
            out.append(f"{rule.word} " + ", ".join(
                f"{text} ({', '.join(mpns)})" for text, mpns in sorted(at.items()))
                + f": state operating_point.{rule.asked[-1]}")
    return out


def no_point_warnings(req: PartRequirement, entries: list[dict],
                      fields: list[str]) -> list[str]:
    """Without an operating point a value passes wherever it was measured. Say so, and name
    the passes that rest on a typical figure (#678)."""
    if req.operating_point is not None or not entries:
        return []
    held = [f for f in fields if any(f in r.must_state for r in RULES)]
    if not held:
        return []
    typical = [
        f"{e['candidate'].get('mpn') or '?'} ({', '.join(names)})" for e in entries
        if (names := list(dict.fromkeys(
            c.field for c in e["evaluation"].checks if c.status == "meets"
            and c.field in held and is_typical(e, c.field, req.part_class))))]
    return [f"no operating_point is given: {', '.join(held)} "
            f"{'was' if len(held) == 1 else 'were'} judged at whatever supply, load and "
            f"temperature the source measured at"
            + (f"; only a typical figure passes for {', '.join(typical)}" if typical else "")]


def unstated_warnings(req: PartRequirement, entries: list[dict]) -> list[str]:
    """Name each condition that the operating point leaves out and that a passing value was
    measured at one point of: an offset at 25 °C, with no ambient stated (#678)."""
    if req.operating_point is None:
        return []
    out = []
    for rule in (r for r in RULES if r.word not in req.point()):
        at: dict[str, list[str]] = {}
        for e in entries:
            for field in dict.fromkeys(c.field for c in e["evaluation"].checks
                                       if c.status == "meets" and c.field in rule.must_state):
                given = conditions(e, field, req.part_class)
                span = None if given is None else span_for(rule, given)
                where = ("half the supply" if given and rule.word == "common mode"
                         and given.mid_supply else
                         span_text(span, CONDITION_UNITS[rule.given[0]])
                         if span and _same(*span) else None)
                if where:
                    at.setdefault(f"{field} at {where}", []).append(
                        str(e["candidate"].get("mpn") or "?"))
        if at:
            out.append(f"operating_point.{rule.asked[-1]} is not stated, so what passes was not "
                       f"held to it: " + "; ".join(
                           f"{what} ({', '.join(mpns)})" for what, mpns in sorted(at.items())))
    return out


def condition_warnings(req: PartRequirement, entries: list[dict],
                       fields: list[str]) -> list[str]:
    """Name each field that was compared at different conditions, 9 mOhm at a 10 V gate
    against 12 mOhm at 4.5 V, where the spec does not say which one it wants. And a list
    that mixes N- and P-channel parts, or positive and negative regulators, whose
    voltages compare by size."""
    out = [f"{field} is compared at different conditions: {'; '.join(differ)}"
           for field in fields
           if (differ := _differing(req, entries, field))]
    kinds = {str(k) for e in entries if (k := e["fields"].get("channel_type"))}
    if req.part_class == "mosfet" and "channel_type" not in fields and len(kinds) > 1:
        out.append(f"the ranking mixes {' and '.join(sorted(kinds))} parts: constrain "
                   f"channel_type")
    for field in RAIL_FIELDS.intersection(fields):
        below = [str(e["candidate"].get("mpn") or "?") for e in entries
                 if isinstance(v := e["fields"].get(field), Quantity) and v.value < 0]
        if below and len(below) < sum(field in e["fields"] for e in entries):
            out.append(f"{field} is negative for {', '.join(below)} and positive for the "
                       f"others: the ranking mixes regulators for negative and positive rails")
    return out


def _set_aside(req: PartRequirement, best: dict, other: dict, axis: str) -> bool:
    """Does ``other`` have the better figure on ``axis``, one that ranks back only because it
    is given at another condition, which nobody can say flatters it?"""
    if evidence(axis, best) or evidence(axis, other) != 1 or _unknown_axis(axis, req, best) \
            or _unknown_axis(axis, req, other):
        return False
    ours, theirs = (_priority_component(axis, req, e["candidate"], e["fields"])
                    for e in (best, other))
    return theirs < ours


def _counted(entry: dict, axes: list[str]) -> dict:
    """``entry`` as if its figures on ``axes`` were given at the operating point."""
    sources = entry["field_sources"]
    return {**entry, "field_sources": {**sources, **{
        a: {**sources[a], "operating_point": {"shown": True}} for a in axes}}}


def _what_held_back(other: dict, axes: list[str], survivors: list[dict], order: Order) -> list[str]:
    """Which of ``axes``, on each of which ``other`` has a better figure that was set aside,
    keep it from the first place: the ranking is made again with the figure counted. Where
    no single one does, but all of them together do, it is all of them."""
    def first(counted: list[str]) -> bool:
        again = _counted(other, counted)
        return str(other["candidate"].get("mpn") or "") in order(
            [again if e is other else e for e in survivors])
    alone = [a for a in axes if first([a])]
    return alone or (axes if len(axes) > 1 and first(axes) else [])


def set_aside_warnings(req: PartRequirement, survivors: list[dict], winners: list[str],
                       axes: list[str], order: Order) -> list[str]:
    """Name each part that has a better figure than a best one and comes after it because
    that figure is not given at the operating point (#927). ``order`` ranks a list of parts
    as this triage does and gives the best ones' part numbers. A part that would come after
    with the figure counted too is not named: it lost on something else."""
    top = [e for e in survivors if str(e["candidate"].get("mpn") or "") in winners]
    out = []
    for other in survivors:
        if other in top:
            continue
        better = {id(best): [a for a in axes if _set_aside(req, best, other, a)] for best in top
                  if best["evaluation"].tier == other["evaluation"].tier}
        asked = [a for a in axes if any(a in found for found in better.values())]
        held = _what_held_back(other, asked, survivors, order) if asked else []
        out += [f"{a}: {other['candidate'].get('mpn') or '?'} has the better figure, "
                f"{_fmt_axis(a, other)} against {_fmt_axis(a, best)}, and comes after "
                f"{best['candidate'].get('mpn') or '?'} because it is not given at the "
                f"operating point: look it up there before you decide"
                for best in top for a in held if a in better.get(id(best), ())]
    return out


#: In every :func:`supply_warnings` text, for a caller that rules such parts out itself.
NO_FLOOR = "The spec has no availability, so nothing was ruled out for that"


def _supply_faults(candidate: dict) -> list[str]:
    """Why a listing says the part cannot be bought or designed in, if it does."""
    status, stock = candidate.get("product_status"), candidate.get("quantity_available")
    faults = [f"its lifecycle is {status}"] if lifecycle_kind(status) in ("gone", "nrnd") else []
    if stock is not None and int(stock) <= 0:
        faults.append("none is in stock")
    return faults


def supply_warnings(req: PartRequirement, entries: list[dict],
                    winners: list[str]) -> list[str]:
    """Name a best part that is going away or out of stock, where the spec has no
    ``availability`` and so no check looked. ``entries`` is in rank order."""
    if req.availability is not None:
        return []
    faulty = {}
    for e in entries:
        mpn = str(e["candidate"].get("mpn") or "?")
        if mpn in winners and mpn not in faulty and (why := _supply_faults(e["candidate"])):
            faulty[mpn] = " and ".join(why)
    if not faulty:
        return []
    sound = next((str(e["candidate"].get("mpn") or "?") for e in entries
                  if lifecycle_kind(e["candidate"].get("product_status")) == "active"
                  and int(e["candidate"].get("quantity_available") or 0) > 0), None)
    return ["; ".join(f"{mpn} ranks first, but {why}" for mpn, why in faulty.items())
            + f". {NO_FLOOR}: give availability {{min_stock, lifecycle}}"
            + (f". The first part listed as active and in stock is {sound}" if sound
               else ". No ranked part is listed as active and in stock")]
