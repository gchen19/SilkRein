"""What a ranking compared that may not be comparable (#591)."""
from __future__ import annotations

from silkrein.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkrein.parts.footprints.triage_checks import lifecycle_kind, qualifier_conditions
from silkrein.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    LOSS_FIELDS,
    RULES,
    Asked,
    Given,
    for_class,
    read_conditions,
    span_for,
    span_text,
)
from silkrein.parts.footprints.triage_directions import RAIL_FIELDS
from silkrein.parts.footprints.triage_model import PartRequirement
from silkrein.parts.footprints.triage_units import Quantity, _le

#: The fields that say whether a part works at a condition, by :attr:`Rule.word`.
_WORKS_AT = {"supply": ("supply_voltage_v", "input_voltage_min", "input_voltage_max"),
             "output voltage": ("output_voltage",),
             "load": ("output_current", "drain_current", "drain_current_case",
                      "saturation_current", "rms_current"),
             "gate drive": ("gate_source_voltage_max",),
             "ambient": ("operating_temperature",)}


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


def _covers(field: str, v: Quantity | tuple, asked: Asked) -> bool:
    """Does a part with ``v`` work over all the project states?"""
    low, high = asked.span
    if isinstance(v, tuple):
        return _le(v[0].value, low) and _le(high, v[1].value)
    if field == "output_voltage":       # a fixed part: is its voltage one the project takes?
        return _le(low, v.value) and _le(v.value, high)
    if field in RAIL_FIELDS:
        if v.value * (low + high) < 0:  # a positive regulator on a negative rail
            return False
        low, high = sorted((abs(low), abs(high)))
    return _le(abs(v.value), low) if field == "input_voltage_min" else _le(high, abs(v.value))


def range_warnings(req: PartRequirement, entries: list[dict]) -> list[str]:
    """Name each part that its own figures say does not work at the operating point: an
    LDO for 5.5 V at most, on a stated input of 12 V. No constraint asks for that, so its
    checks pass. And each key of the operating point that no field of the class is
    compared at."""
    point = req.operating_point.asked if req.operating_point else {}
    cmap, out = CLASS_ATTRIBUTE_MAPS[req.part_class], []
    known = {s.field for s in cmap["fields"]} | set(cmap.get("datasheet", ()))
    for rule in (r for r in RULES if r.word in point):
        asked, fields = point[rule.word], _WORKS_AT.get(rule.word, ())
        if not known & (rule.bears_on | set(fields)):
            key = next(k for k in rule.asked if k in req.operating_point.stated)
            out.append(f"operating_point.{key} is not compared: no field of the "
                       f"{req.part_class} class depends on it")
        for e, field in ((e, f) for e in entries for f in fields):
            v = e["fields"].get(field)
            if not isinstance(v, (Quantity, tuple)) or _covers(field, v, asked):
                continue
            unit = v[0].unit if isinstance(v, tuple) else v.unit
            shown = span_text((v[0].value, v[1].value), unit) if isinstance(v, tuple) \
                else v.display()
            out.append(f"{e['candidate'].get('mpn') or '?'} does not cover the operating "
                       f"point: {field} is {shown}{_remark(e, field)}, the project's "
                       f"{rule.word} is {span_text(asked.span, unit)}")
    return out


def _remark(entry: dict, field: str) -> str:
    """What to know of a value: that a fixed voltage is assumed, or that a gate takes more
    on its other side."""
    if field == "output_voltage":
        return " (assumed fixed)" if entry["fields"].get("output_kind") == "assumed fixed" else ""
    src = entry["field_sources"].get(field, {})
    larger = any(r.get("larger_side") for r in src.get("bounds", []))
    return " (its smaller side)" if larger or "smaller side" in src.get("basis", "") else ""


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
