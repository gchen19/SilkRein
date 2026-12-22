"""What a ranking compared that may not be comparable (#591)."""
from __future__ import annotations

from silkroute.parts.footprints.triage_checks import qualifier_conditions
from silkroute.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    LOSS_FIELDS,
    RULES,
    Given,
    read_conditions,
    span_for,
    span_text,
)
from silkroute.parts.footprints.triage_model import PartRequirement


def _conditions(entry: dict, field: str, part_class: str) -> Given | None:
    """Where the entry's value of ``field`` was measured; ``None`` without a value."""
    src = entry["field_sources"].get(field)
    if src is None:
        return None
    if src["source"] == "distributor":
        return qualifier_conditions(part_class, src.get("conditions"))
    row = src["bounds"][0]
    return read_conditions(row["conditions"], row.get("measured_at"))


def _differing(req: PartRequirement, entries: list[dict], field: str) -> list[str]:
    """One text per condition that decides ``field``, that the spec does not state and
    at which the entries' values differ."""
    given = {str(e["candidate"].get("mpn") or "?"): g for e in entries
             if (g := _conditions(e, field, req.part_class)) is not None}
    out = []
    for rule in RULES:
        if rule.word in req.point() or field not in rule.must_state:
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


def condition_warnings(req: PartRequirement, entries: list[dict],
                       fields: list[str]) -> list[str]:
    """Name each loss that was compared at different conditions, 9 mOhm at a 10 V gate
    against 12 mOhm at 4.5 V, where the spec does not say which one it wants. And a list
    that mixes N- and P-channel parts, whose voltages compare by size."""
    out = [f"{field} is compared at different conditions: {'; '.join(differ)}"
           for field in fields if field in LOSS_FIELDS
           and (differ := _differing(req, entries, field))]
    kinds = {str(k) for e in entries if (k := e["fields"].get("channel_type"))}
    if req.part_class == "mosfet" and "channel_type" not in fields and len(kinds) > 1:
        out.append(f"the ranking mixes {' and '.join(sorted(kinds))} parts: constrain "
                   f"channel_type")
    return out
