"""#597 — the candidates' curves on common axes.

Curves are drawn together only where that says something: the same quantity against the same
quantity, in one unit, at the same stated conditions. A curve with a condition nobody could
read, without one that decides the quantity (an efficiency without its input voltage), or
with one more than another, is not laid over it. Every part that is not in a
chart is named beside it with the reason, and curves that are in none are listed.

A chart holds at most :data:`MAX_LINES` curves. ``slot`` is a part's colour, the same in all
charts, and ``nth`` numbers a part's curves within one. Values in ``read`` are taken off the
stored curves by ``value_at`` at the places ``x_at``; null where a curve has none.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from silkrein.core.pin_limits import match_table, near_table
from silkrein.parts.extraction.characteristic_curves import (
    CurveTable,
    Plot,
    Series,
    value_at,
)
from silkrein.parts.footprints.triage_board import PartThermal
from silkrein.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    RULES,
    Asked,
    gaps,
    span_for,
)
from silkrein.parts.footprints.triage_curves import curve_name
from silkrein.parts.footprints.triage_units import _resolve_unit

from .scales import scale_for
from .words import NOT_PUBLISHED, UNKNOWN, label, listed, low, number

MAX_LINES = 8
MAX_CHARTS = 8
#: How many places along x a chart's readout has.
_PLACES = 60
#: Conditions this close are the same: 3.3 V and 3.30 V.
_DIGITS = 4


@dataclass(frozen=True)
class _Line:
    mpn: str
    plot: Plot
    series: Series
    name: str               # what the part's file calls it

    @property
    def pair(self) -> tuple[str, str]:
        return self.plot.y.quantity, self.plot.x.quantity

    def spans(self) -> dict[str, tuple[float, float]]:
        given = self.series.given()
        return {k: s for k, s in given.spans.items() if k != self.plot.x.quantity}

    def unsure(self) -> list[str]:
        given = self.series.given()
        return sorted(k for k in given.unsure if k != self.plot.x.quantity)

    def key(self) -> tuple:
        return tuple(sorted((k, *(float(f"{v:.{_DIGITS}g}") for v in s))
                            for k, s in self.spans().items()))

    def silent(self) -> list[str]:
        """What decides the quantity and the curve does not state. The ambient is left out,
        as triage leaves it out of such a comparison: hardly any curve gives it."""
        given = self.series.given()
        return [r.word for r in RULES if self.plot.y.quantity in r.must_state
                and r.word != "ambient" and self.plot.x.quantity not in r.given
                and span_for(r, given) is None]

    def comparable(self) -> bool:
        """Do the curve's own words say enough to lay another part's over it? Two efficiency
        curves that both leave out their switching frequency, as most do, share a chart that
        says so."""
        gone = {w for w in self.silent()
                if (self.plot.y.quantity, w) != ("efficiency_pct", "frequency")}
        return bool(self.spans()) and not gone

    def at(self) -> str:
        said = ", ".join(f"{low(k)} {_span(s, CONDITION_UNITS[k])}"
                         for k, s in sorted(self.spans().items())) or "no condition stated"
        gone = [*self.silent(), *(["temperature"] if "temperature" not in self.spans()
                                  and self.plot.x.quantity != "temperature" else [])]
        return f"{said}; {listed(gone)} not stated" if self.spans() and gone else said


def _span(span: tuple[float, float], unit: str) -> str:
    low_end, high_end = span
    if math.isinf(low_end) or math.isinf(high_end):
        return f"at most {number(high_end, unit)}" if math.isinf(low_end) \
            else f"at least {number(low_end, unit)}"
    return number(low_end, unit) if low_end == high_end else \
        f"{number(low_end, unit)} to {number(high_end, unit)}"


def _lines(names: list[str], tables: dict[str, CurveTable], chips: dict) -> list[_Line]:
    out = []
    for name in names:
        hit = match_table([name], tables)
        for p in hit[0].plots if hit else ():
            out += [_Line(name, p, s, curve_name(p, s)) for s in p.series
                    if p.x.quantity and p.y.quantity]
        chip: PartThermal | None = chips.get(name)
        out += [_Line(name, c.plot, c.series, c.label) for c in (chip.curves if chip else ())]
    return out


def _unknown(names: list[str], tables: dict[str, CurveTable]) -> set[str]:
    """The plots with an axis for which the file has no quantity, as for a capacitance or an
    avalanche current: two parts' axes may have one title and mean two things, so they are
    not laid over each other, but they are named (#823)."""
    return {f"{name}: {p.y.title or 'an axis without a title'} against "
            f"{p.x.title or 'an axis without a title'}, {p.figure or p.id}: the "
            f"curve file does not name what an axis shows"
            for name in names if (hit := match_table([name], tables))
            for p in hit[0].plots if not (p.x.quantity and p.y.quantity)}


def _labelled(line: _Line) -> bool:
    """Is it known which curve of its plot this is?"""
    return line.series.label is not None or not (
        len(line.plot.series) > 1 or line.plot.legend.get("missing"))


def _factor(own: str, want: str) -> float:
    """From one axis unit to another. Both are of the quantity's kind: a curve file with an
    axis in a foreign unit is refused when it is read."""
    return 1.0 if own == want else _resolve_unit(own)[1] / _resolve_unit(want)[1]


def _joined(points: list[list[float]], unit: str, own: str) -> list[list[float]]:
    factor = _factor(own, unit)
    return [[float(f"{p[0] * factor:.6g}"), p[1]] for p in points]


def _series(line: _Line, x_unit: str, y_unit: str, nth: int, slot: int) -> dict:
    s, p = line.series, line.plot
    y = _factor(p.y.unit, y_unit)
    return {"mpn": line.mpn, "name": line.name, "slot": slot, "nth": nth,
            "reviewed": p.reviewed, "origin": p.origin, "page": p.page, "words": s.conditions,
            "points": [[a, float(f"{b * y:.6g}")]
                       for a, b in _joined(s.points, x_unit, p.x.unit)],
            "gaps": _joined(s.gaps, x_unit, p.x.unit)}


def _read(line: _Line, places: list[float], x_unit: str, y_unit: str) -> list[float | None]:
    factor = _factor(line.plot.y.unit, y_unit)
    got = (value_at(line.plot, line.series, x, x_unit).value for x in places)
    return [None if v is None else float(f"{v * factor:.4g}") for v in got]


def _absent(name: str, group: list[_Line], every: list[_Line], tables: dict[str, CurveTable],
            ) -> dict:
    """What to say in a chart of a part that has no curve in it."""
    pair = group[0].pair
    mine = [x for x in every if x.mpn == name and x.pair == pair]
    if mine:
        at = list(dict.fromkeys(
            "a curve whose label is not known" if not _labelled(x) else
            f"conditions that could not be read ({listed([low(k) for k in x.unsure()])})"
            if x.unsure() else x.at() for x in mine))
        more = f" and {len(at) - 3} more" if len(at) > 3 else ""
        return {"mpn": name, "word": "not comparable",
                "why": f"its curves are for other conditions: {'; '.join(at[:3])}{more}"}
    hit = match_table([name], tables)
    if hit is None:
        near = near_table([name], tables)
        return {"mpn": name, "word": UNKNOWN, "why": "no curves were given for it" if near is None
                else f"the curves given for {near.table.mpn} are not confirmed to be this part's"}
    if hit[0].not_read or not all(p.reviewed for p in hit[0].plots):
        return {"mpn": name, "word": UNKNOWN,
                "why": "none among its plots that could be read, and nobody has reviewed them all"}
    return {"mpn": name, "word": NOT_PUBLISHED, "why": "its reviewed curves have none"}


def _reference(quantity: str, unit: str, point: dict[str, Asked]) -> dict | None:
    """Where the project runs the part along the x axis."""
    rule = next((r for r in RULES if quantity in r.given and r.word in point), None)
    if rule is None:
        return None
    asked = point[rule.word]
    at = asked.nominal if asked.nominal is not None else asked.span[1]
    back = _factor(unit, CONDITION_UNITS[quantity])
    word = "the highest " if asked.span[0] != asked.span[1] and asked.nominal is None else ""
    return {"x": float(f"{at / back:.6g}"),
            "label": f"your {word}{low(quantity)}, "
                     f"{number(at, CONDITION_UNITS[quantity])}"}


def _chart(group: list[_Line], names: list[str], every: list[_Line],
           tables: dict[str, CurveTable], point: dict[str, Asked], slots: dict[str, int]) -> dict:
    x_unit, y_unit = group[0].plot.x.unit, group[0].plot.y.unit
    seen: dict[str, int] = {}
    series, lines, crowded = [], [], []
    for line in group:
        if len(series) == MAX_LINES or line.mpn not in slots:
            crowded.append(f"{line.mpn}: {line.name}")
            continue
        nth = seen[line.mpn] = seen.get(line.mpn, -1) + 1
        series.append(_series(line, x_unit, y_unit, nth, slots[line.mpn]))
        lines.append(line)
    present = {x.mpn for x in group}        # one left out for room is named as such
    y, x = group[0].pair
    here = _reference(x, x_unit, point)
    logs = [all(a.scale == "log" for a in axes)
            for axes in zip(*((g.plot.x, g.plot.y) for g in group), strict=True)]
    along = [p[0] for s in series for p in s["points"]]
    axis = scale_for(along, log=logs[0])
    if here and not axis.low <= here["x"] <= axis.high:
        here["outside"] = True
    places = sorted({float(f"{axis.at(i / _PLACES):.4g}") for i in range(_PLACES + 1)}
                    | set(axis.ticks) | ({here["x"]} if here and "outside" not in here else set()))
    for s, line in zip(series, lines, strict=True):
        s["read"] = _read(line, places, x_unit, y_unit)
    return {
        "title": f"{label(y)} against {low(x)}", "at": group[0].at(),
        "x": {"label": label(x), "unit": x_unit, "scale": "log" if logs[0] else "linear"},
        "y": {"label": label(y), "unit": y_unit, "scale": "log" if logs[1] else "linear"},
        "x_at": places, "series": series, "not_drawn": crowded, "reference": here,
        "absent": [_absent(n, group, every, tables) for n in names if n not in present]}


def _here(line: _Line, point: dict[str, Asked]) -> bool:
    """Is a curve one at the project's conditions, whatever it has along x?"""
    asked = {r.word: point[r.word] for r in RULES
             if r.word in point and line.plot.x.quantity not in r.given}
    return bool(asked) and not gaps(line.plot.y.quantity, line.series.given(), asked)


def build_charts(names: list[str], tables: dict[str, CurveTable], chips: dict,
                 point: dict[str, Asked]) -> dict:
    """``{"charts", "not_compared"}`` for the parts ``names``, in column order."""
    every = _lines(names, tables, chips)
    groups: dict[tuple, list[_Line]] = {}
    alone: list[_Line] = []
    for line in every:
        if _labelled(line) and not line.unsure():
            alone_in = "" if line.comparable() else line.mpn
            groups.setdefault((line.pair, line.key(), alone_in), []).append(line)
        else:
            alone.append(line)

    def rank(key: tuple) -> tuple:
        group = groups[key]
        return (-len({x.mpn for x in group}), not _here(group[0], point), -len(group), key)

    shared = {k[0] for k, g in groups.items() if len({x.mpn for x in g}) > 1}
    # one part's own curve is worth a chart at the project's conditions, or where no two
    # parts can be compared at all
    single_done: set[tuple] = set()
    drawn = []
    for key in sorted(groups, key=rank):
        group = groups[key]
        parts = {x.mpn for x in group}
        wanted = len(parts) > 1 or (key[0] not in single_done and (
            _here(group[0], point) or key[0] not in shared))
        if wanted and len(drawn) < MAX_CHARTS:
            drawn.append(key)
            single_done.add(key[0])
        else:
            alone += group
    shown = {x.mpn for k in drawn for x in groups[k]}
    slots = {n: i for i, n in enumerate([n for n in names if n in shown][:MAX_LINES], 1)}
    charts = [_chart(sorted(groups[k], key=lambda x: (names.index(x.mpn), x.name)), names, every,
                     tables, point, slots) for k in drawn]
    rest = {f"{x.mpn}: {label(x.pair[0])} against {low(x.pair[1])}, {x.name}, "
            f"{x.at() if _labelled(x) else 'its label is not known'}" for x in alone}
    return {"charts": charts, "not_compared": sorted(rest | _unknown(names, tables))}


__all__ = ["MAX_CHARTS", "MAX_LINES", "build_charts"]
