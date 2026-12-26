"""#593 — a part's characteristic curves, as a cached file, and reading a value off one.

**Reading a value.** This is the call other modules use::

    value_at(plot: Plot, series: Series, x: float, unit: str) -> Reading

``x`` is given with its unit (``value_at(plot, series, 120, "mA")``), which must be of
the x axis's kind; a missing or foreign unit is a :class:`CurveError`, never a guess.
The answer is ``Reading(value, unit, why)``. ``value`` is in ``unit``, the y axis's
own, and is ``None`` where the curve does not say, with the reason in ``why``:

* ``x`` lies outside the curve. Nothing is extrapolated. An ``x`` past an end by less
  than :data:`END_SLACK_PCT` percent of the axis reads the end: no better is it known;
* ``x`` lies in a stretch that is not drawn (``gaps``);
* the curve has more than one value there.

Between two stored points the value is interpolated on the axes' own scales: along
the logarithm of a log axis, as the line is drawn.

A reading holds at the series' conditions and nowhere else, and it is typical, never
guaranteed. :func:`given_at` states those conditions, ``x`` among them, in the form that
:func:`..footprints.triage_conditions.gaps` holds against an operating point, and
:meth:`CurveTable.find` picks series by what their axes show::

    for plot, series in table.find(y="efficiency_pct", x="iout"):
        if not gaps("efficiency_pct", given_at(plot, series, 0.3, "A"), point.asked):
            value_at(plot, series, 0.3, "A")

``label`` is the legend's own text. It can hold what is no condition (``VOUT = 3.3V;
PULSE SKIP``), and two series can differ in nothing else: ``series.given().unread``
has it. ``matched_by`` says how the label got to the curve; ``position`` is the
weakest (the text merely stood nearest), and ``label: null`` means nobody knows.

The file, ``kicad_mcp.curves/1``::

    {"format": "kicad_mcp.curves/1", "mpn": "TPS00000", "aliases": [],
     "detail": "from TPS00000.datasheet.pdf, sha256 ...", "notes": [],
     "plots": [
       {"id": "p20-1", "page": 20, "figure": "Figure 20", "title": "Efficiency ...",
        "origin": "vector trace",        # or "read by a person", "read by a model"
        "reviewed": false,               # true once a person has checked this plot
        "x": {"title": "Load Current", "unit": "A", "scale": "log", "min": 1e-07,
              "max": 0.75, "quantity": "iout", "fit_residual_pct": 0.006},
        "y": {"title": "Efficiency", "unit": "%", "scale": "linear", "min": 20,
              "max": 100, "quantity": "efficiency_pct", "fit_residual_pct": 0.007},
        "conditions": "RSET = GND; VOUT = 0.8 V",     # the plot's own words, or null
        "legend": {"entries": 7, "curves": 7, "matched": 7, "missing": []},
        "check_image": "TPS00000.curves/p20-1.png",  # beside this file, or null
        "box": [109.8, 76.9, 268.6, 205.6],          # on the page, in points
        "warnings": [],
        "series": [
          {"label": "VIN=3.6V", "matched_by": "legend", "look": "#286b49 solid",
           "conditions": "VIN=3.6V; RSET = GND; VOUT = 0.8 V",
           "measured_at": {"vin": {"min": 3.6, "max": 3.6, "unit": "V"},
                           "vout": {"min": 0.8, "max": 0.8, "unit": "V"}},
           "points": [[1.1e-07, 21.3], ...],          # in the axes' units, x rising
           "gaps": [], "check_colour": "red"}]}],     # its line in the check image
     "not_read": [{"page": 5, "figure": null, "title": "...", "box": [...],
                   "reason": "a raster picture, ..."}]}

``quantity`` is triage's name for what an axis shows (``efficiency_pct``; ``iout``,
``vin``, ``temperature``, ...), or null. ``fit_residual_pct`` is how far the worst tick
lies from the fitted axis, in percent of it; null for a plot nobody traced.
``measured_at`` has the electrical table's keys and shape
(:mod:`.electrical_characteristics`); the x axis's own quantity is not in it. Unlike
there, a condition it leaves out is not read from the words in ``conditions``.
``legend.missing`` names every label without a curve: a series that is not here.
``not_read`` names every plot of the pages read that is not here, and why. The points
of such a plot can be added by hand, with the ``origin`` that says who read them.

Unlike the other tables, ``reviewed`` has no default. A plot without it is refused.
"""
from __future__ import annotations

import itertools
import json
import math
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from silkrein.core.pin_limits import normalize_mpn, write_cached
from silkrein.parts.extraction.electrical_characteristics import QUANTITIES
from silkrein.parts.footprints.triage_conditions import (
    CONDITION_UNITS,
    Given,
    measured_at_problems,
    read_conditions,
)
from silkrein.parts.footprints.triage_units import _resolve_unit

__all__ = [
    "CURVES_FORMAT", "END_SLACK_PCT", "FILE_SUFFIX", "CurveAxis", "CurveError", "CurveTable",
    "Plot", "Reading", "Series", "cache_path", "curves_json", "given_at", "load_curves",
    "load_curves_dir", "save_curves",
    "table_from_dict", "validate_curves", "value_at",
]

CURVES_FORMAT = "kicad_mcp.curves/1"
FILE_SUFFIX = ".curves.json"
ORIGINS = ("vector trace", "read by a person", "read by a model")
MATCHES = ("legend", "leader", "position", "by hand")
#: How far past its end, in percent of the x axis, a curve may still be read.
END_SLACK_PCT = 0.3


class CurveError(ValueError):
    """A curves file, or a question to it, that cannot be used. ``problems`` has every
    reason found."""

    def __init__(self, message: str, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.problems = problems or [message]


@dataclass(frozen=True)
class CurveAxis:
    title: str
    unit: str
    scale: str                          # "linear" or "log"
    min: float
    max: float
    quantity: str | None = None
    fit_residual_pct: float | None = None

    def along(self, value: float) -> float:
        """Where a value is along the axis, in the axis's own scale."""
        if self.scale == "linear":
            return value
        return math.log10(value) if value > 0 else -math.inf


@dataclass(frozen=True)
class Series:
    label: str | None
    points: list[list[float]]
    conditions: str | None = None
    measured_at: dict = field(default_factory=dict)
    gaps: list[list[float]] = field(default_factory=list)
    matched_by: str | None = None
    look: str | None = None
    check_colour: str | None = None

    def given(self) -> Given:
        """The conditions of every value of this series, for ``triage_conditions``.

        Only ``measured_at`` counts. What the words give and it leaves out was left out
        for a reason (the plot contradicts its page), so that is reported as unsure."""
        said = read_conditions(self.conditions)
        stated = read_conditions(None, self.measured_at)
        header = self._header_ranges()
        # a file saved before #722 has the header's range as the curve's
        spans = {k: v for k, v in stated.spans.items() if header.get(k) != v}
        return Given(spans, said.unread, unsure=frozenset(
            (said.spans.keys() | said.unsure) - spans.keys()),
            header=frozenset(header.keys() - spans.keys()))

    def _header_ranges(self) -> dict[str, tuple[float, float]]:
        """The ranges that only the page's header gives ("TJ = -40°C to 150°C")."""
        own, _, page = (self.conditions or "").partition("page: ")
        if not page:
            return {}
        mine = read_conditions(own).spans
        return {k: (low, high) for k, (low, high) in read_conditions(page).spans.items()
                if low != high and k not in mine}


@dataclass(frozen=True)
class Plot:
    id: str
    page: int | None
    title: str
    x: CurveAxis
    y: CurveAxis
    series: list[Series]
    reviewed: bool
    origin: str
    figure: str | None = None
    conditions: str | None = None
    legend: dict = field(default_factory=dict)
    check_image: str | None = None
    box: list[float] | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class CurveTable:
    mpn: str
    plots: list[Plot]
    aliases: list[str] = field(default_factory=list)
    detail: str = ""
    notes: list[str] = field(default_factory=list)
    not_read: list[dict] = field(default_factory=list)
    file: str | None = None

    def find(self, *, y: str, x: str) -> list[tuple[Plot, Series]]:
        """The series whose axes show the quantities ``y`` against ``x``."""
        return [(p, s) for p in self.plots
                if p.y.quantity == y and p.x.quantity == x for s in p.series]


# --- reading a value --------------------------------------------------------

@dataclass(frozen=True)
class Reading:
    """A value off a curve in ``unit``, or ``None`` and ``why`` it is not known."""

    value: float | None
    unit: str
    why: str | None = None


def _in_axis_unit(axis: CurveAxis, x: float, unit: str) -> float:
    """``x`` in the axis's unit."""
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        msg = f"x must be a number, not {x!r}"
        raise CurveError(msg)
    if not isinstance(unit, str) or not unit.strip():
        msg = f"x needs a unit: this axis is in {axis.unit}"
        raise CurveError(msg)
    if unit == axis.unit:
        return float(x)
    asked, own = _resolve_unit(unit), _resolve_unit(axis.unit)
    if asked is None or own is None or asked[0] != own[0]:
        msg = f"x is in {unit!r}, which does not convert to this axis's {axis.unit!r}"
        raise CurveError(msg)
    return float(f"{x * asked[1] / own[1]:.12g}")


def _between(plot: Plot, a: list[float], b: list[float], x: float) -> float:
    """The value at ``x`` on the straight line from ``a`` to ``b`` as it is drawn."""
    ax, bx, at = (plot.x.along(v) for v in (a[0], b[0], x))
    part = (at - ax) / (bx - ax) if bx > ax else 0.0
    ya, yb = plot.y.along(a[1]), plot.y.along(b[1])
    y = ya + part * (yb - ya)
    return 10.0 ** y if plot.y.scale == "log" else y


def value_at(plot: Plot, series: Series, x: float, unit: str) -> Reading:
    """The value of ``series`` at ``x``; see the head of this module."""
    x = _in_axis_unit(plot.x, x, unit)
    points, own = series.points, plot.x.unit

    def unknown(why: str) -> Reading:
        return Reading(None, plot.y.unit, why)

    if any(b[0] < a[0] for a, b in itertools.pairwise(points)):
        return unknown("the curve runs back along x, so it has no one value for each x")
    lo, hi = points[0][0], points[-1][0]
    slack = END_SLACK_PCT / 100 * abs(plot.x.along(plot.x.max) - plot.x.along(plot.x.min))
    at = plot.x.along(x)
    if at < plot.x.along(lo) - slack or at > plot.x.along(hi) + slack:
        return unknown(f"{x:g} {own} is outside the curve, which runs from {lo:g} to {hi:g} {own}")
    x = min(max(x, lo), hi)
    for a, b in series.gaps:
        if a < x < b:
            return unknown(f"the curve is not drawn from {a:g} to {b:g} {own}")
    here = [p[1] for p in points if p[0] == x]
    if here:
        height = abs(plot.y.along(plot.y.max) - plot.y.along(plot.y.min))
        ys = [plot.y.along(y) for y in here]
        if max(ys) - min(ys) > 0.01 * height:
            return unknown(f"the curve goes straight up or down at {x:g} {own}, from "
                           f"{here[0]:g} to {here[-1]:g} {plot.y.unit}")
        return Reading(here[0], plot.y.unit)
    i = next(i for i, p in enumerate(points) if p[0] > x)
    return Reading(float(f"{_between(plot, points[i - 1], points[i], x):.10g}"), plot.y.unit)


def given_at(plot: Plot, series: Series, x: float, unit: str) -> Given:
    """The conditions of the value at ``x``: the series' own, and ``x`` itself where the
    axis shows a condition (a load current, an input voltage)."""
    x = _in_axis_unit(plot.x, x, unit)
    if plot.x.quantity is None:
        return series.given()
    at = {plot.x.quantity: {"min": x, "max": x, "unit": plot.x.unit}}
    return replace(series, measured_at=series.measured_at | at).given()


# --- the file ---------------------------------------------------------------

#: The unit of each quantity that an axis may name: a condition or a table's value.
_SHOWN = {q: u for q, (u, _, _) in QUANTITIES.items()} | dict(CONDITION_UNITS)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _axis(raw: Any, where: str, problems: list[str]) -> CurveAxis | None:
    if not isinstance(raw, dict):
        problems.append(f"{where}: an axis is an object, not {raw!r}")
        return None
    bad = len(problems)
    unit, scale, q = raw.get("unit"), raw.get("scale"), raw.get("quantity")
    if not isinstance(unit, str) or not unit.strip():
        problems.append(f"{where}.unit: an axis needs its unit")
    if scale not in ("linear", "log"):
        problems.append(f"{where}.scale: linear or log, not {scale!r}")
    ends = raw.get("min"), raw.get("max")
    if not all(_is_number(v) for v in ends) or ends[0] >= ends[1]:
        problems.append(f"{where}: min and max must be numbers, min the smaller")
    elif scale == "log" and ends[0] <= 0:
        problems.append(f"{where}: a log axis starts above 0")
    if q is not None and q not in _SHOWN:
        problems.append(f"{where}.quantity: {q!r} is not one triage reads")
    elif q is not None and isinstance(unit, str):
        want, got = _SHOWN[q], _resolve_unit(unit)
        if got is None or got[0] != want:
            problems.append(f"{where}.unit: {unit!r} does not convert to {want} for {q}")
    residual = raw.get("fit_residual_pct")
    if residual is not None and (not _is_number(residual) or residual < 0):
        problems.append(f"{where}.fit_residual_pct: a number from 0, or null")
    if len(problems) > bad:
        return None
    return CurveAxis(str(raw.get("title") or ""), unit, scale, float(ends[0]), float(ends[1]),
                     q, residual)


def _pairs(raw: Any) -> bool:
    return isinstance(raw, list) and all(
        isinstance(p, (list, tuple)) and len(p) == 2 and all(_is_number(v) for v in p) for p in raw)


def _off_axis(axis: CurveAxis, value: float) -> bool:
    room = 0.01 * (axis.along(axis.max) - axis.along(axis.min))
    return not axis.along(axis.min) - room <= axis.along(value) <= axis.along(axis.max) + room


def _series(raw: Any, where: str, x: CurveAxis | None, y: CurveAxis | None,
            problems: list[str]) -> Series | None:
    if not isinstance(raw, dict):
        problems.append(f"{where}: a series is an object, not {raw!r}")
        return None
    bad = len(problems)
    points, gaps = raw.get("points"), raw.get("gaps") or []
    if not _pairs(points) or len(points) < 2:
        problems.append(f"{where}.points: at least two pairs of numbers")
    elif x and y and any(_off_axis(x, p[0]) or _off_axis(y, p[1]) for p in points):
        problems.append(f"{where}.points: a point lies outside the axes")
    if not _pairs(gaps) or any(a > b for a, b in gaps):
        problems.append(f"{where}.gaps: pairs of numbers, the smaller first")
    label, way = raw.get("label"), raw.get("matched_by")
    if label is not None and (not isinstance(label, str) or not label.strip()):
        problems.append(f"{where}.label: the curve's text, or null")
    if way is not None and way not in MATCHES:
        problems.append(f"{where}.matched_by: one of {', '.join(MATCHES)}, or null")
    if "label" not in raw:
        problems.append(f"{where}: no label; null says that it is not known")
    at = raw.get("measured_at") or {}
    problems += [f"{where}.measured_at: {p}" for p in measured_at_problems(at)]
    if len(problems) > bad:
        return None
    return Series(label, [[float(a), float(b)] for a, b in points],
                  str(raw["conditions"]) if raw.get("conditions") else None, at,
                  [[float(a), float(b)] for a, b in gaps], way,
                  *(str(raw[k]) if raw.get(k) else None for k in ("look", "check_colour")))


def _plot(raw: Any, where: str, problems: list[str]) -> Plot | None:
    if not isinstance(raw, dict):
        problems.append(f"{where}: a plot is an object, not {raw!r}")
        return None
    bad = len(problems)
    name = str(raw.get("id") or "").strip()
    if not name:
        problems.append(f"{where}: a plot needs an id")
    where = f"{where} ({name})" if name else where
    page, origin = raw.get("page"), raw.get("origin")
    if page is not None and (isinstance(page, bool) or not isinstance(page, int) or page < 1):
        problems.append(f"{where}.page: a page is a number from 1, not {page!r}")
    if not isinstance(raw.get("reviewed"), bool):
        problems.append(f"{where}.reviewed: true or false must be stated")
    if origin not in ORIGINS:
        problems.append(f"{where}.origin: one of {', '.join(ORIGINS)}, not {origin!r}")
    x = _axis(raw.get("x"), f"{where}.x", problems)
    y = _axis(raw.get("y"), f"{where}.y", problems)
    if origin == "vector trace" and any(a and a.fit_residual_pct is None for a in (x, y)):
        problems.append(f"{where}: a traced plot states the fit_residual_pct of both axes")
    rows = raw.get("series")
    if not isinstance(rows, list) or not rows:
        problems.append(f"{where}.series: at least one series")
        rows = []
    series = [_series(r, f"{where}.series[{i}]", x, y, problems) for i, r in enumerate(rows)]
    legend = raw.get("legend") or {}
    if not isinstance(legend, dict) or not isinstance(legend.get("missing", []), list):
        problems.append(f"{where}.legend: an object whose missing is a list")
    if len(problems) > bad:
        return None
    return Plot(name, page, str(raw.get("title") or ""), x, y, series, raw["reviewed"], origin,
                raw.get("figure"), raw.get("conditions"), legend, raw.get("check_image"),
                raw.get("box"), [str(w) for w in raw.get("warnings") or []])


def table_from_dict(data: Any, *, file: str | None = None) -> CurveTable:
    """Check a parsed file and return its table; :class:`CurveError` has every problem."""
    name = Path(file).name if file else "curves"
    if not isinstance(data, dict) or data.get("format") != CURVES_FORMAT:
        msg = f'{name}: expected "format": "{CURVES_FORMAT}" with "mpn" and "plots"'
        raise CurveError(msg)
    problems: list[str] = []
    mpn = str(data.get("mpn") or "").strip()
    if not normalize_mpn(mpn):
        problems.append("the table names no mpn")
    raw = data.get("plots")
    if not isinstance(raw, list) or not raw:
        problems.append("the table has no plots")
        raw = []
    plots = [_plot(p, f"plots[{i}]", problems) for i, p in enumerate(raw)]
    ids = [p.id for p in plots if p]
    problems += [f"two plots have the id {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    not_read = data.get("not_read") or []
    if not isinstance(not_read, list) or any(
            not isinstance(r, dict) or not r.get("reason") for r in not_read):
        problems.append("not_read: a list of objects, each with its reason")
    if problems:
        problems = [f"{name}: {p}" for p in problems]
        raise CurveError("; ".join(problems), problems)
    return CurveTable(mpn, plots, [str(a) for a in data.get("aliases") or []],
                      str(data.get("detail") or ""), [str(n) for n in data.get("notes") or []],
                      not_read, file)


def validate_curves(data: Any) -> list[str]:
    """Every problem with a ``kicad_mcp.curves/1`` dict, or ``[]``."""
    try:
        table_from_dict(data)
    except CurveError as e:
        return e.problems
    return []


def curves_dict(table: CurveTable) -> dict:
    return {"format": CURVES_FORMAT, "mpn": table.mpn, "aliases": table.aliases,
            "detail": table.detail, "notes": table.notes,
            "plots": [asdict(p) for p in table.plots], "not_read": table.not_read}


def curves_json(table: CurveTable) -> str:
    """The cached form. A point takes one line, so that a person can correct it."""
    data = curves_dict(table)
    held: list[str] = []
    for plot in data["plots"]:
        for s in plot["series"]:
            held.append("[" + ", ".join(json.dumps(p) for p in s["points"]) + "]")
            s["points"] = f"@points {len(held) - 1}@"
    text = json.dumps(data, indent=1, ensure_ascii=False)
    for i, points in enumerate(held):
        text = text.replace(f'"@points {i}@"', points, 1)
    return text + "\n"


def cache_path(cache_dir: Path | str, mpn: str) -> Path:
    """Where ``mpn``'s curves live under ``cache_dir``."""
    key = normalize_mpn(mpn)
    if not key:
        msg = f"cannot name a cache file for MPN {mpn!r}"
        raise CurveError(msg)
    return Path(cache_dir) / f"{key}{FILE_SUFFIX}"


def save_curves(table: CurveTable, cache_dir: Path | str) -> Path:
    """Check ``table`` and write it to its cache file; returns the path."""
    text = curves_json(table)
    table_from_dict(json.loads(text))
    return write_cached(cache_path(cache_dir, table.mpn), table.mpn, text)


def load_curves(path: Path | str) -> CurveTable:
    """Read and check one file; :class:`CurveError` names every problem."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        msg = f"{Path(path).name} is not readable JSON: {e}"
        raise CurveError(msg) from e
    return table_from_dict(data, file=str(path))


def load_curves_dir(directory: Path | str) -> tuple[dict[str, CurveTable], list[str]]:
    """Every usable table in a directory by its normalised MPN, for
    :func:`silkrein.core.pin_limits.match_table`, and one line per file that is not."""
    tables: dict[str, CurveTable] = {}
    problems: list[str] = []
    for f in sorted(Path(directory).glob(f"*{FILE_SUFFIX}")):
        try:
            table = load_curves(f)
        except CurveError as e:
            problems += e.problems
            continue
        tables[normalize_mpn(table.mpn)] = table
    return tables, problems
