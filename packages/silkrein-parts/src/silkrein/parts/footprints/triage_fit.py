"""#814 #815 #816 — does a part work where the project runs it, by its own figures?

A spec's constraints say what a part must reach. That it takes the project's supply, holds
the output from the lowest input, or is on at the project's gate voltage, they seldom say,
and a part that does not was ``meets`` and the best. So each part is held to the
``operating_point`` as well, and what does not cover it becomes a check of its own
(:attr:`~.triage_checks.Check.fit`), ``marginal``: the part is not shown to do the job, but
is not ruled out, since the operating point does not say how the part is wired. A MOSFET's
supply may not be what it blocks, and a dropout listed for more load is less at the project's.

What is merely unknown (no dropout listed, and little room for one) is named in ``warnings``.
"""
from __future__ import annotations

import re
from typing import NamedTuple

from silkrein.parts.footprints.triage_attributes import CLASS_ATTRIBUTE_MAPS
from silkrein.parts.footprints.triage_checks import Check, _target, qualifier_conditions
from silkrein.parts.footprints.triage_conditions import (
    RULES,
    Asked,
    Gap,
    Given,
    for_class,
    gaps,
    read_conditions,
    span_text,
)
from silkrein.parts.footprints.triage_datasheet import listed_as_typical
from silkrein.parts.footprints.triage_directions import RAIL_FIELDS
from silkrein.parts.footprints.triage_model import PartRequirement
from silkrein.parts.footprints.triage_units import Quantity, _le, tidy

#: The fields that say whether a part works at a condition, by :attr:`Rule.word`.
_WORKS_AT = {"supply": ("supply_voltage_v", "input_voltage_min", "input_voltage_max",
                        "voltage_rating",       # a capacitor's, on that rail (#713)
                        "drain_source_voltage"),
             "output voltage": ("output_voltage", "voltage_rating"),
             "load": ("output_current", "drain_current", "drain_current_case",
                      "saturation_current", "rms_current"),
             "gate drive": ("gate_source_voltage_max",),
             "ambient": ("operating_temperature",)}
#: Ratings without a polarity: a ceramic capacitor's, and a P-channel FET's -30 V.
_SIZES = ("voltage_rating", "drain_source_voltage")
_DROP, _RDS = "dropout_voltage", "rds_on"
#: Where no dropout is known, how much room is enough to say nothing: more than an old
#: regulator with an NPN pass transistor needs.
_ROOMY_V = 2.0
#: How much larger than listed a dropout may be, where it does not say for what load, and
#: where it is a typical one. They decide only whether a warning is given.
_UNSAID_LOAD, _TYPICAL = 3.0, 1.5
_DRIVE_KEY = re.compile(r"drive voltage", re.IGNORECASE)
_VOLTS = re.compile(r"(\d+(?:\.\d+)?)\s*V\b")


class Misfit(NamedTuple):
    """One thing by which a part does not cover the operating point."""

    check: Check
    text: str       # for ``warnings``


def conditions(entry: dict, field: str, part_class: str) -> Given | None:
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


def is_typical(entry: dict, field: str, part_class: str) -> bool:
    """Is the value of ``field`` a typical one, by its column or by the listing's custom?"""
    src = entry["field_sources"].get(field, {})
    if src.get("source") == "datasheet":
        return not src.get("guaranteed", True)
    return field in listed_as_typical(part_class)


def _name(entry: dict) -> str:
    return str(entry["candidate"].get("mpn") or "?")


# =============================================================================
# Its ratings
# =============================================================================

def _covers(field: str, v: Quantity | tuple, asked: Asked) -> bool:
    """Does a part with ``v`` work over all the project states?"""
    low, high = asked.span
    if isinstance(v, tuple):
        return _le(v[0].value, low) and _le(high, v[1].value)
    if field == "output_voltage":       # a fixed part: is its voltage one the project takes?
        return _le(low, v.value) and _le(v.value, high)
    if field in _SIZES:
        low, high = 0.0, max(abs(low), abs(high))
    if field in RAIL_FIELDS:
        if v.value * (low + high) < 0:  # a positive regulator on a negative rail
            return False
        low, high = sorted((abs(low), abs(high)))
    return _le(abs(v.value), low) if field == "input_voltage_min" else _le(high, abs(v.value))


def _required(field: str, v: Quantity | tuple, asked: Asked, unit: str) -> tuple[str, str]:
    """``(op, what the rating must be)``."""
    if isinstance(v, tuple) or field == "output_voltage":
        word = "within" if field == "output_voltage" and not isinstance(v, tuple) else "covering"
        return word, f"{word} {span_text(asked.span, unit)}"
    low, high = asked.span
    if field == "input_voltage_min":
        end = low if low >= 0 else high
        return "<=", f"<= {span_text((end, end), unit)}"
    end = high if abs(high) >= abs(low) else low
    if field not in RAIL_FIELDS:
        end = abs(end)
    return ">=", f">= {span_text((end, end), unit)}"


def _remark(entry: dict, field: str) -> str:
    """What to know of a value: that a fixed voltage is assumed, or that a gate takes more
    on its other side."""
    if field == "output_voltage":
        return " (assumed fixed)" if entry["fields"].get("output_kind") == "assumed fixed" else ""
    src = entry["field_sources"].get(field, {})
    larger = any(r.get("larger_side") for r in src.get("bounds", []))
    return " (its smaller side)" if larger or "smaller side" in src.get("basis", "") else ""


def _ratings(req: PartRequirement, entry: dict) -> list[Misfit]:
    """An LDO for 5.5 V at most, on a stated input of 12 V."""
    point, out = req.operating_point.asked if req.operating_point else {}, []
    for word, fields in _WORKS_AT.items():
        for field in fields if word in point else ():
            v, asked = entry["fields"].get(field), point[word]
            if not isinstance(v, (Quantity, tuple)) or _covers(field, v, asked):
                continue
            unit = v[0].unit if isinstance(v, tuple) else v.unit
            shown = span_text((v[0].value, v[1].value), unit) if isinstance(v, tuple) \
                else v.display()
            project = f"the project's {word} is {span_text(asked.span, unit)}"
            op, required = _required(field, v, asked, unit)
            out.append(Misfit(
                Check(field, op, required, shown, "marginal", project, fit=True),
                f"{field} is {shown}{_remark(entry, field)}, {project}"))
    return out


# =============================================================================
# An amplifier's inputs (#675)
# =============================================================================

def _input_ends(req: PartRequirement, entry: dict) -> tuple[Quantity | None, Quantity | None]:
    low, high = (v if isinstance(v := entry["fields"].get(f"input_headroom_{end}"), Quantity)
                 else None for end in ("low", "high"))
    return low, high


def _reads_inputs(req: PartRequirement) -> bool:
    return "common mode" in req.point() and "input_headroom_low" in CLASS_ATTRIBUTE_MAPS[
        req.part_class].get("datasheet", ())


def _inputs(req: PartRequirement, entry: dict) -> list[Misfit]:
    """An amplifier whose inputs do not take the project's common mode. The low end counts
    from the negative rail, as the project's common mode does; the high end needs the
    supply."""
    if not _reads_inputs(req):
        return []
    point, out = req.point(), []
    (bottom, top), supply = point["common mode"].span, point.get("supply")
    low, high = _input_ends(req, entry)
    project = f"the project's common mode is {span_text((bottom, top), 'V')}"
    if low is not None and not _le(low.value, bottom):
        out.append(Misfit(
            Check("input_headroom_low", "<=", f"<= {span_text((bottom, bottom), 'V')}",
                  low.display(), "marginal", project, fit=True),
            f"its inputs start {low.display()} above the negative rail, {project}"))
    if high is not None and supply is not None:
        reach, room = tidy(supply.span[0] - high.value), tidy(supply.span[0] - top)
        if not _le(top, reach):
            up_to = f"its inputs go up to {span_text((reach, reach), 'V')} at the lowest supply"
            out.append(Misfit(
                Check("input_headroom_high", "<=", f"<= {span_text((room, room), 'V')}",
                      high.display(), "marginal", f"{up_to}, {project}", fit=True),
                f"{up_to}, {project}"))
    return out


def _unknown_inputs(req: PartRequirement, entries: list[dict]) -> list[str]:
    """The amplifiers whose saved table does not say what their inputs take."""
    if not _reads_inputs(req):
        return []
    supply, silent = req.point().get("supply"), []
    for e in entries:
        low, high = _input_ends(req, e)
        lacks = [end for end, v in (("low", low), ("high", high if supply else None))
                 if v is None]
        # of a part without a table hardly anything is known, and other notes say that
        if lacks and any(s.get("source") == "datasheet" for s in e["field_sources"].values()):
            silent.append(f"{_name(e)} ({' and '.join(lacks)} end)")
    need = "" if supply else ", and state operating_point.supply for the high end"
    return [(f"whether the inputs take the common mode is not known for "
             f"{', '.join(silent)}: save input_headroom_low and input_headroom_high with "
             f"the other rows of the datasheet{need}")] if silent else []


# =============================================================================
# A linear regulator's dropout (#814)
# =============================================================================

def _output_volts(req: PartRequirement, fields: dict) -> float | None:
    """The highest output the part has to hold: a fixed part's own, else the project's."""
    own, asked = fields.get("output_voltage"), req.point().get("output voltage")
    fixed = isinstance(own, Quantity)
    if fixed and (asked is None or fields.get("output_kind") != "assumed fixed"):
        return abs(own.value)
    if asked is not None:
        return max(map(abs, asked.span))
    aims = [_target(c) for c in req.constraints if c.field == "output_voltage"]
    return next((abs(v) for v in aims if v is not None), None)


def _room(req: PartRequirement, entry: dict) -> float | None:
    """How far the lowest input is above the output, in V; ``None`` where that is not known
    or the part has no such thing."""
    fields, supply = entry["fields"], req.point().get("supply")
    known = CLASS_ATTRIBUTE_MAPS[req.part_class]
    if supply is None or _DROP not in {*(s.field for s in known["fields"]),
                                       *known.get("datasheet", ())} \
            or "shunt" in str(fields.get("reference_type") or "").lower():
        return None
    volts = _output_volts(req, fields)
    return None if volts is None else tidy(min(map(abs, supply.span)) - volts)


def _load_gap(req: PartRequirement, entry: dict) -> tuple[Given, Gap | None]:
    given = conditions(entry, _DROP, req.part_class) or Given({})
    return given, gaps(_DROP, given, req.point()).get("load")


def _dropout(req: PartRequirement, entry: dict) -> list[Misfit]:
    """A regulator that drops 1.3 V, with 0.2 V between the lowest input and the output."""
    room, drop = _room(req, entry), entry["fields"].get(_DROP)
    known = isinstance(drop, Quantity)
    if room is None or (room > 0 and (not known or _le(drop.value, room))):
        return []
    shown = drop.display() if known else "not listed"
    gap = _load_gap(req, entry)[1] if known else None
    if room > 0:
        size = span_text((room, room), "V")
        where, required = f"the lowest input is {size} above the output", f"<= {size}"
    else:
        where = "the lowest input is not above the output"
        required = "with an input above the output"
    note = "; ".join([where, *([gap.text] if gap else [])])
    return [Misfit(Check(_DROP, "<=", required, shown, "marginal", note, fit=True),
                   f"{_DROP} is {shown}, and {note}")]


def _tight(req: PartRequirement, entry: dict) -> str | None:
    """Why it is not known whether the room is enough for the dropout, if it is not."""
    room, drop = _room(req, entry), entry["fields"].get(_DROP)
    if room is None or room <= 0:
        return None
    left = f"with {span_text((room, room), 'V')} from the lowest input to the output"
    if not isinstance(drop, Quantity):
        return f"none is listed, {left}" if room < _ROOMY_V else None
    given, gap = _load_gap(req, entry)
    most, why = drop.value, []
    if gap and gap.level:
        at, load = given.spans.get("iout"), req.point()["load"].span[1]
        most *= load / at[1] if at and at[1] > 0 else _UNSAID_LOAD
        why.append(gap.text)
    if is_typical(entry, _DROP, req.part_class):
        most *= _TYPICAL
        why.append("it is a typical value")
    return None if not why or _le(most, room) or not _le(drop.value, room) else \
        f"{drop.display()}, {left}; {'; '.join(why)}"


# =============================================================================
# A MOSFET's on-resistance at the project's gate drive (#815)
# =============================================================================

def _driven_from(candidate: dict) -> float | None:
    """The least gate voltage the listing says an on-resistance is specified at:
    ``Drive Voltage (Max Rds On, Min Rds On): 2.5V, 4.5V``."""
    texts = [str(v) for k, v in (candidate.get("parameters") or {}).items()
             if _DRIVE_KEY.search(str(k))]
    return min((float(v) for t in texts for v in _VOLTS.findall(t)), default=None)


def _drive_gap(req: PartRequirement, entry: dict) -> tuple[Asked, Gap | None] | None:
    """The gap of the on-resistance at the project's gate voltage. ``None`` where nothing is
    to be said: no such class or voltage, or a constraint on it, which says it itself."""
    drive = req.point().get("gate drive")
    if req.part_class != "mosfet" or drive is None or any(
            c.field == _RDS for c in req.constraints):
        return None
    given = conditions(entry, _RDS, req.part_class)
    return drive, None if given is None else gaps(_RDS, given, req.point()).get("gate drive")


def _on_resistance(req: PartRequirement, entry: dict) -> list[Misfit]:
    """A MOSFET whose on-resistance is given from 4.5 V on, driven with 3.3 V, or for no gate
    voltage at all (#835). Its threshold says when it starts to conduct, not that it is on."""
    drive, gap = _drive_gap(req, entry) or (None, None)
    value, least = entry["fields"].get(_RDS), _driven_from(entry["candidate"])
    if drive is None or (least is not None and _le(least, drive.span[0])) or (
            value is not None and (gap is None or not gap.level)):
        return []
    at = span_text((drive.span[0],) * 2, "V")
    listed = "" if least is None else f"; the listing gives one from {least:g} V on"
    shown = "not listed" if value is None else value.display()
    why = f"project is {span_text(drive.span, 'V')}" if value is None else gap.text
    return [Misfit(
        Check(_RDS, "at", f"given at a gate voltage of {at} or less", shown, "marginal",
              why + listed, fit=True),
        f"{_RDS} is {shown}, {why}{listed}")]


def _drive_unknown(req: PartRequirement, entry: dict) -> str | None:
    """Why the on-resistance at the project's gate voltage is not known, for a part whose
    listing says that there is one."""
    found, least = _drive_gap(req, entry), _driven_from(entry["candidate"])
    if found is None or least is None or not _le(least, found[0].span[0]):
        return None                     # nothing to say, or :func:`_on_resistance` says it
    gap = found[1]
    if entry["fields"].get(_RDS) is None:
        return f"none is listed, though the listing has one at {least:g} V"
    return None if gap is None or not gap.level else \
        f"{gap.text}, though the listing has one at {least:g} V"


# =============================================================================
# The checks and the warnings
# =============================================================================

def hold_to_fit(req: PartRequirement, entry: dict) -> None:
    """Add a ``marginal`` check for each thing by which the part does not cover the
    operating point, unless a constraint on the same field has found it already."""
    entry["misfits"] = found = [m for look in (_ratings, _inputs, _dropout, _on_resistance)
                                for m in look(req, entry)]
    evaluation = entry["evaluation"]
    said = {c.field for c in evaluation.checks
            if c.status == "fails" or (c.status == "marginal" and not c.elsewhere)}
    evaluation.checks.extend(m.check for m in found if m.check.field not in said)
    evaluation.rejudge()


def _not_compared(req: PartRequirement, entries: list[dict]) -> list[str]:
    """Each key of the operating point that nothing of the class is compared at."""
    point = req.operating_point.asked if req.operating_point else {}
    cmap, out = CLASS_ATTRIBUTE_MAPS[req.part_class], []
    known = {s.field for s in cmap["fields"]} | set(cmap.get("datasheet", ()))
    for rule in (r for r in RULES if r.word in point):
        if known & (rule.bears_on | set(_WORKS_AT.get(rule.word, ()))):
            continue
        key = next(k for k in rule.asked if k in req.operating_point.stated)
        if rule.word == "frequency" and req.part_class == "mosfet":
            if not any("thermal" in e for e in entries):
                out.append(f"operating_point.{key} counts only in what a MOSFET loses by "
                           f"switching, and nothing in the spec asks for its power_loss or "
                           f"junction_temperature")
            continue
        out.append(f"operating_point.{key} is not compared: no field of the "
                   f"{req.part_class} class depends on it")
    return out


def fit_warnings(req: PartRequirement, entries: list[dict]) -> list[str]:
    """Name each part that its own figures say does not work at the operating point, those
    of which that is not known, and the keys nothing was compared at."""
    out = [*_not_compared(req, entries),
           *(f"{_name(e)} does not cover the operating point: {m.text}"
             for e in entries for m in e["misfits"]),
           *_unknown_inputs(req, entries)]
    for what, look in (("whether the dropout voltage leaves enough room", _tight),
                       ("the on-resistance at the project's gate voltage", _drive_unknown)):
        unknown = [f"{_name(e)} ({why})" for e in entries if (why := look(req, e))]
        if unknown:
            out.append(f"{what} is not known for {', '.join(unknown)}")
    return out


__all__ = ["Misfit", "conditions", "fit_warnings", "hold_to_fit", "is_typical"]
