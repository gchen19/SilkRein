"""#594 — efficiency curves as the loss calculation takes them.

There are two sources. A part's file of digitised plots (``kicad_mcp.curves/1``, #593) is
passed to triage as ``curves``; :func:`usable_curves` takes the efficiency plots against
load out of it. Points typed in by hand go into ``part_thermal[mpn]["efficiency"]`` as plain
dicts with units and conditions::

    {"quantity": "efficiency_pct",
     "x": "load_current", "x_unit": "mA", "y_unit": "%",
     "x_scale": "linear",         # optional; "log" where the points are off a log axis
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

Both kinds are read by :func:`~silkrein.parts.extraction.characteristic_curves.value_at`,
so a gap, a vertical step or a curve that runs back has no value here either.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from itertools import pairwise
from pathlib import Path
from typing import Any, NamedTuple

from silkrein.core.pin_limits import normalize_mpn
from silkrein.parts.extraction.characteristic_curves import (
    CurveAxis,
    CurveError,
    CurveTable,
    Plot,
    Reading,
    Series,
    load_curves,
    load_curves_dir,
    table_from_dict,
    value_at,
)
from silkrein.parts.footprints.triage_conditions import (
    Asked,
    Gap,
    gaps,
    measured_at_problems,
    to_unit,
)
from silkrein.parts.footprints.triage_units import refuse_unknown_keys

_KEYS = ("quantity", "x", "x_unit", "x_scale", "y_unit", "points", "conditions",
         "uncertainty", "source", "page", "reviewed")
#: How far a digitised curve may be off, in points of efficiency, by how it was read: the
#: largest difference #593 found against 65 points read by hand, and for points that a
#: person or a model read off a rendered page a round 1.
_READ_OFF = {"vector trace": 0.7, "read by a person": 1.0, "read by a model": 1.0}


@dataclass(frozen=True)
class Curve:
    """Efficiency in percent against the load, at stated conditions."""

    plot: Plot
    series: Series
    uncertainty: float
    label: str

    @property
    def reviewed(self) -> bool:
        return self.plot.reviewed

    @property
    def loads(self) -> list[float]:
        """The loads of its points, in amperes."""
        return [to_unit(p[0], self.plot.x.unit, "A") for p in self.series.points]

    def read(self, load_a: float) -> Reading:
        """The efficiency at ``load_a``, or why there is none."""
        got = value_at(self.plot, self.series, load_a, "A")
        if got.value is not None and not 0 < got.value < 100:
            return Reading(None, got.unit, f"it reads {got.value:g} % there, which gives no loss")
        return got

    def loads_within(self, low: float, high: float) -> list[float]:
        return [x for x in self.loads if low < x < high]

    def gaps(self, point: dict[str, Asked]) -> dict[str, Gap]:
        """Why the curve is not one at ``point``, by condition."""
        given, (low, *_, high) = self.series.given(), sorted(self.loads)
        load = point.get("load")
        if load is not None and self.read(load.span[1]).value is not None:
            # within the slack that reading a curve at its end has
            low, high = min(low, load.span[0]), max(high, load.span[1])
        given.spans["iout"] = (low, high)
        return gaps("efficiency_pct", given, point)

    def order(self) -> tuple:
        return (self.loads, [p[1] for p in self.series.points], self.label,
                sorted(self.series.given().spans.items()))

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
        points = _points(d.get("points"), d.get("x_unit"), what)
        reviewed = d.get("reviewed", True) is True
        plot = Plot(what, d.get("page"), "", _x_axis(d, points, what),
                    CurveAxis("Efficiency", "%", "linear", 0.0, 100.0, "efficiency_pct"), [],
                    reviewed, "read by a person")
        return cls(plot, Series(None, points, measured_at=conditions),
                   _uncertainty(d.get("uncertainty"), what),
                   _label(d.get("source") or "curve without a source", d.get("page")))


def _label(source: str, page: Any) -> str:
    return f"{source}{f' p.{page}' if page else ''}"


def _x_axis(d: dict, points: list[list[float]], what: str) -> CurveAxis:
    scale, low, high = d.get("x_scale", "linear"), points[0][0], points[-1][0]
    if scale not in ("linear", "log") or (scale == "log" and low <= 0):
        msg = f"{what}.x_scale must be \"linear\", or \"log\" for loads above 0, got {scale!r}"
        raise ValueError(msg)
    return CurveAxis("load", d["x_unit"], scale, low, high, "iout")


def _uncertainty(value: Any, what: str) -> float:
    if value is None:
        return 0.0
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 100:
        msg = f"{what}.uncertainty must be points of efficiency from 0 to 100, got {value!r}"
        raise ValueError(msg)
    return float(value)


def _points(raw: Any, unit: Any, what: str) -> list[list[float]]:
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
        out.append([float(p[0]), float(p[1])])
    out.sort()
    if any(a[0] == b[0] for a, b in pairwise(out)):
        msg = f"{what}.points gives two efficiencies for one load"
        raise ValueError(msg)
    return out


def curves_from(raw: Any, what: str) -> tuple[Curve, ...]:
    """The curves of one part, in an order the caller's cannot change."""
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        msg = f"{what} must be a list of curves"
        raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
    got = [Curve.from_dict(d, f"{what}[{i}]") for i, d in enumerate(raw)]
    return tuple(sorted(got, key=Curve.order))


# --- #593's files -----------------------------------------------------------

def load_curve_tables(source: Any) -> tuple[dict[str, CurveTable], list[str]]:
    """``({normalised MPN: table}, problems)`` from a directory or a file of digitised
    curves, a :class:`CurveTable`, a parsed file, or a list of those."""
    tables: dict[str, CurveTable] = {}
    problems: list[str] = []
    for item in source if isinstance(source, (list, tuple)) else [source]:
        try:
            if isinstance(item, (str, Path)) and Path(item).is_dir():
                more, bad = load_curves_dir(item)
                problems += bad
            else:
                table = (item if isinstance(item, CurveTable) else load_curves(item)
                         if isinstance(item, (str, Path)) else table_from_dict(item))
                more = {normalize_mpn(table.mpn): table}
        except CurveError as e:
            problems += e.problems
            continue
        for key, table in more.items():     # two files of one part are read as one
            held = tables.get(key)
            tables[key] = table if held is None else replace(
                held, plots=[*held.plots, *table.plots],
                not_read=[*held.not_read, *table.not_read])
    return tables, problems


def _refusal(plot: Plot, series: Series) -> str | None:
    """Why an efficiency curve of a file cannot give a loss."""
    if series.label is None and (len(plot.series) > 1 or plot.legend.get("missing")):
        return "nobody knows which of the plot's labels is this curve's"
    given = series.given().spans
    lacks = [word for key, word in (("vin", "input"), ("vout", "output")) if key not in given]
    return f"it states no {' and no '.join(lacks)} voltage" if lacks else None


#: A maker's part number in a figure's title: ``TPS62933F``, ``TPS6293x``.
_PART_IN_TITLE = re.compile(r"\b([A-Z]{2,5})(\d{3,}[A-Za-z0-9]*|\d{2,}x+)\b")


def _of_a_sibling(plot: Plot, table: CurveTable) -> str | None:
    """The other part a figure's title says it shows, when it names one with our part's
    letters (``TPS62932`` for a ``TPS62933``) and not ours. A datasheet of a family has
    one figure per member; without a name in its title a figure is taken for ours."""
    own = [normalize_mpn(n) for n in (table.mpn, *table.aliases)]
    named = []
    for letters, rest in _PART_IN_TITLE.findall(plot.title or ""):
        if not any(re.match(rf"{letters}\d", n) for n in own):
            continue
        if any(re.match(letters + "".join("[A-Z0-9]" if c == "x" else c.upper() for c in rest), n)
               for n in own):
            return None
        named.append(letters + rest)
    return f"its title says it is the {' and the '.join(named)}'s" if named else None


def _figure(plot: Plot) -> str:
    return _label(plot.figure or plot.title or f"plot {plot.id}", plot.page)


def curve_name(plot: Plot, series: Series) -> str:
    """How a warning or a note calls one curve of a file."""
    said = f" ({series.label})" if series.label else ""
    weak = ", its label only the nearest text" if series.matched_by == "position" else ""
    return f"{_figure(plot)}{said}{weak}"


class Refused(NamedTuple):
    """A curve of a file, its figure, and why no loss can come from it."""

    name: str
    figure: str
    why: str


def usable_curves(table: CurveTable) -> tuple[list[Curve], list[Refused]]:
    """``(curves, why not the others)``: a part's efficiency against load, as far as its
    file says at which input and output."""
    out, refused = [], []
    for plot, series in table.find(y="efficiency_pct", x="iout"):
        name = curve_name(plot, series)
        if why := _of_a_sibling(plot, table) or _refusal(plot, series):
            refused.append(Refused(name, _figure(plot), why))
        else:
            out.append(Curve(plot, series, _READ_OFF[plot.origin], name))
    refused += [Refused(_figure(plot), _figure(plot), "nobody knows what its x axis "
                        f"{plot.x.title!r} is") for plot in table.plots
                if plot.y.quantity == "efficiency_pct" and plot.x.quantity is None]
    return sorted(out, key=Curve.order), refused
