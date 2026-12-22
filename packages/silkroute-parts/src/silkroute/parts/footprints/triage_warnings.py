"""What a ranking compared that may not be comparable (#591)."""
from __future__ import annotations

import math

from silkroute.parts.footprints.triage_checks import qualifier_conditions
from silkroute.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    LOSS_FIELDS,
    RULES,
    Given,
    for_class,
    read_conditions,
    span_for,
    span_text,
)
from silkroute.parts.footprints.triage_directions import RAIL_FIELDS
from silkroute.parts.footprints.triage_model import PartRequirement
from silkroute.parts.footprints.triage_units import Quantity, _le

#: The fields that say whether a part works at a condition, by :attr:`Rule.word`.
_WORKS_AT = {"supply": ("supply_voltage_v", "input_voltage_min", "input_voltage_max"),
             "load": ("output_current",), "ambient": ("operating_temperature",)}


def _conditions(entry: dict, field: str, part_class: str) -> Given | None:
    """Where the entry's value of ``field`` was measured; ``None`` without a value."""
    src = entry["field_sources"].get(field)
    if src is None:
        return None
    if src["source"] == "distributor":
        return qualifier_conditions(part_class, src.get("conditions"))
    if "bounds" not in src:             # in words
        return Given({})
    row = src["bounds"][0]
    return for_class(read_conditions(row["conditions"], row.get("measured_at")), part_class)


def _differing(req: PartRequirement, entries: list[dict], field: str) -> list[str]:
    """One text per condition that decides ``field``, that the spec does not state and
    at which the entries' values differ. For a rejection or a noise that is the
    frequency: 40 dB at 1 MHz is more than 46 dB at 100 kHz."""
    given = {str(e["candidate"].get("mpn") or "?"): g for e in entries
             if (g := _conditions(e, field, req.part_class)) is not None}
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


def range_warnings(req: PartRequirement, entries: list[dict]) -> list[str]:
    """Name each part that its own figures say does not work at the operating point: an
    LDO for 5.5 V at most, on a stated input of 12 V. No constraint asks for that, so its
    checks pass."""
    point = req.operating_point.asked if req.operating_point else {}
    out = []
    for word, fields in _WORKS_AT.items():
        if word not in point:
            continue
        low, high = sorted(abs(v) for v in point[word].span) if word != "ambient" \
            else point[word].span
        for e, field in ((e, f) for e in entries for f in fields):
            v = e["fields"].get(field)
            ends = (v[0].value, v[1].value) if isinstance(v, tuple) else \
                (-math.inf, math.inf) if not isinstance(v, Quantity) else \
                (abs(v.value), math.inf) if field == "input_voltage_min" else \
                (-math.inf, abs(v.value))
            if _le(ends[0], low) and _le(high, ends[1]):
                continue
            unit = v[0].unit if isinstance(v, tuple) else v.unit
            shown = span_text(ends, unit) if isinstance(v, tuple) else v.display()
            out.append(f"{e['candidate'].get('mpn') or '?'} does not cover the operating "
                       f"point: {field} is {shown}, the project's {word} is "
                       f"{span_text((low, high), unit)}")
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
