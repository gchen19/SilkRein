"""#594 — an efficiency curve as the loss calculation takes it.

This is the interface to whatever supplies the curves (#593's digitised plots, or points
typed in by hand). A curve is a plain dict of points with units and conditions::

    {"quantity": "efficiency_pct",
     "x": "load_current", "x_unit": "mA", "y_unit": "%",
     "points": [[10, 81.0], [100, 90.5], [1000, 88.0]],
     "conditions": {"vin":  {"min": 12, "max": 12, "unit": "V"},
                    "vout": {"min": 3.3, "max": 3.3, "unit": "V"},
                    "temperature": {"min": 25, "max": 25, "unit": "C"}},
     "uncertainty": 0.5,          # optional: +/- this many points of efficiency
     "source": "datasheet fig. 7", "page": 12, "reviewed": false}

``conditions`` has the shape of a table row's ``measured_at``. A curve is used only at an
input and an output voltage it states and between its first and last point: nothing is
extrapolated, and nothing is interpolated between two curves. A curve that does not say
its input or output voltage is refused, as is a point without a unit. Without ``reviewed``
the curve is a person's own and counts as reviewed, as for a datasheet table.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from silkroute.parts.footprints.triage_conditions import (
    Asked,
    Gap,
    Given,
    gaps,
    measured_at_problems,
    read_conditions,
    to_unit,
)
from silkroute.parts.footprints.triage_units import refuse_unknown_keys

_KEYS = ("quantity", "x", "x_unit", "y_unit", "points", "conditions", "uncertainty",
         "source", "page", "reviewed")


@dataclass(frozen=True)
class Curve:
    """Efficiency in percent against the load in amperes, at stated conditions."""

    points: tuple[tuple[float, float], ...]
    given: Given
    uncertainty: float
    label: str
    reviewed: bool

    def at(self, load_a: float) -> float | None:
        """The efficiency at ``load_a``, ``None`` outside the points."""
        for (x0, y0), (x1, y1) in pairwise(self.points):
            if x0 <= load_a <= x1:
                return y0 + (y1 - y0) * (load_a - x0) / (x1 - x0)
        return None

    def loads_within(self, low: float, high: float) -> list[float]:
        return [x for x, _ in self.points if low < x < high]

    def gaps(self, point: dict[str, Asked]) -> dict[str, Gap]:
        """Why the curve is not one at ``point``, by condition."""
        spans = {**self.given.spans, "iout": (self.points[0][0], self.points[-1][0])}
        return gaps("efficiency_pct", Given(spans), point)

    @classmethod
    def from_dict(cls, d: Any, what: str) -> Curve:
        if not isinstance(d, dict):
            msg = f"{what} must be a dict, not {d!r}"
            raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
        refuse_unknown_keys(d, what, _KEYS)
        if (d.get("quantity"), d.get("x")) != ("efficiency_pct", "load_current"):
            msg = f"{what} must give efficiency_pct against load_current"
            raise ValueError(msg)
        if d.get("y_unit") != "%":
            msg = f"{what}.y_unit must be \"%\", got {d.get('y_unit')!r}"
            raise ValueError(msg)
        conditions = d.get("conditions") or {}
        problems = measured_at_problems(conditions)
        if not problems and isinstance(conditions, dict):
            problems = [f"does not state {k}" for k in ("vin", "vout") if k not in conditions]
        if problems:
            msg = f"{what}.conditions: {'; '.join(problems)}"
            raise ValueError(msg)
        page = f" p.{d['page']}" if d.get("page") else ""
        return cls(points=_points(d.get("points"), d.get("x_unit"), what),
                   given=read_conditions(None, conditions),
                   uncertainty=_uncertainty(d.get("uncertainty"), what),
                   label=f"{d.get('source') or 'curve without a source'}{page}",
                   reviewed=d.get("reviewed", True) is True)


def _uncertainty(value: Any, what: str) -> float:
    if value is None:
        return 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 100:
        msg = f"{what}.uncertainty must be points of efficiency from 0 to 100, got {value!r}"
        raise ValueError(msg)
    return float(value)


def _points(raw: Any, unit: Any, what: str) -> tuple[tuple[float, float], ...]:
    if not isinstance(unit, str) or not unit.strip() or to_unit(1.0, unit, "A") is None:
        msg = f"{what}.x_unit must be a unit of current, got {unit!r}"
        raise ValueError(msg)
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        msg = f"{what}.points must be two or more [load, efficiency] pairs"
        raise ValueError(msg)
    out = []
    for p in raw:
        if not isinstance(p, (list, tuple)) or len(p) != 2 or not all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
                for v in p) or p[0] < 0 or not 0 <= p[1] < 100:
            msg = f"{what}.points: {p!r} is not [load >= 0, efficiency from 0 to below 100]"
            raise ValueError(msg)
        out.append((to_unit(p[0], unit, "A"), float(p[1])))
    out.sort()
    if any(a[0] == b[0] for a, b in pairwise(out)):
        msg = f"{what}.points gives two efficiencies for one load"
        raise ValueError(msg)
    return tuple(out)


def curves_from(raw: Any, what: str) -> tuple[Curve, ...]:
    """The curves of one part, in an order the caller's cannot change."""
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        msg = f"{what} must be a list of curves"
        raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
    got = [Curve.from_dict(d, f"{what}[{i}]") for i, d in enumerate(raw)]
    return tuple(sorted(got, key=lambda c: (c.points, c.label, sorted(c.given.spans.items()))))
