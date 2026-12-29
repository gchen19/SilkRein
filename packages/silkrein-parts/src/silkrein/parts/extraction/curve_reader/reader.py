"""#593 — one page of a datasheet to the curves of its plots.

:func:`read_plots` finds every frame with numbers along two sides, calibrates it,
traces the curves in it and gives each its text and conditions. What cannot be read is
returned in ``refused`` with the reason and where it is: a second y axis, a poor axis
fit, an axis without a unit (but an efficiency up to 1.0 is a fraction), a picture instead
of a drawing, and a caption that promises a curve for which no plot was found.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from silkrein.parts.extraction.characteristic_curves import CurveAxis, Plot, Series
from silkrein.parts.extraction.curve_reader.axes import (
    Axis,
    AxisError,
    Frame,
    calibrate,
    find_frames,
)
from silkrein.parts.extraction.curve_reader.far_side import names_a_loss, right_title
from silkrein.parts.extraction.curve_reader.labels import Matched, match_labels
from silkrein.parts.extraction.curve_reader.outside import around
from silkrein.parts.extraction.curve_reader.page import Box, Page, Point, Text, read_page
from silkrein.parts.extraction.curve_reader.surroundings import (
    FIGURE,
    Caption,
    axis_titles,
    bare_voltages,
    caption_of,
    caption_side,
    conditions_of,
    figure_lines,
    page_line,
    told_apart_by,
)
from silkrein.parts.extraction.curve_reader.text import axis_quantity, title_unit
from silkrein.parts.extraction.curve_reader.trace import Curve, Strokes, distance, strokes_in

__all__ = ["PageReading", "read_plots"]

_PICTURE = 45.0                 # points; a smaller image is a logo


@dataclass
class PageReading:
    """The plots of a page that were read, and each that was not: ``{page, figure,
    title, box, reason}``."""

    plots: list[Plot] = field(default_factory=list)
    refused: list[dict] = field(default_factory=list)


@dataclass(frozen=True)
class _Found:
    frame: Frame
    axes: tuple[Axis, Axis] | None
    error: str | None = None


def _frames(page: Page) -> list[_Found]:
    """The frames that are plots, each calibrated or with the reason why not. One frame
    in another is the plot; what is around it is a table's border."""
    frames = find_frames(page)

    def attempt(f: Frame, others: list[Frame]) -> _Found | None:
        try:
            axes = calibrate(f, page, others)
        except AxisError as e:
            return _Found(f, None, str(e))
        return _Found(f, axes) if axes else None

    first = [r for f in frames if (r := attempt(f, []))]
    plots = [r.frame for r in first]
    # again, now that it is known which other plots the numbers around it may belong to
    found = [r for f in plots if (r := attempt(f, [p for p in plots if p != f]))]
    good = [r.frame for r in found if r.axes]
    return [r for r in found if r.axes or not any(_within(g, r.frame) for g in good)]


def _within(a: Frame, b: Frame) -> bool:
    return a != b and b.holds(a.x0, a.y0, 1) and b.holds(a.x1, a.y1, 1)


# --- points -----------------------------------------------------------------

def _thin(points: tuple[Point, ...], slack: float = 0.03) -> list[Point]:
    """Fewer points for the same line: none moves it by more than ``slack`` points."""
    keep = {0, len(points) - 1}
    todo = [(0, len(points) - 1)]
    while todo:
        a, b = todo.pop()
        far, at = max(((distance((points[a], points[b]), *points[i]), i)
                       for i in range(a + 1, b)), default=(0.0, a))
        if far > slack:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [points[i] for i in sorted(keep)]


def _value(axis: Axis, position: float) -> float:
    return float(f"{axis.value(min(max(position, axis.lo), axis.hi)):.7g}")


def _series_points(c: Curve, x: Axis, y: Axis) -> tuple[list[list[float]], list[list[float]]]:
    """The curve in the axes' units, and its gaps. The points beside a gap are kept."""
    points = list(c.points)
    if c.one_value:                             # steps back of a hair are straightened
        points = [(max(p[0], q), p[1]) for p, q in zip(
            points, itertools.accumulate((p[0] for p in points), max), strict=True)]
    cuts = [i for i, (a, b) in enumerate(itertools.pairwise(points), 1)
            if any(abs(a[0] - lo) < 1e-6 and abs(b[0] - hi) < 1e-6 for lo, hi in c.gaps)]
    out: list[Point] = []
    for a, b in itertools.pairwise([0, *cuts, len(points)]):
        out += _thin(tuple(points[a:b])) if b - a > 1 else points[a:b]
    gaps = [sorted((_value(x, a), _value(x, b))) for a, b in c.gaps if b - a > 1e-6]
    return [[_value(x, p[0]), _value(y, p[1])] for p in out], sorted(gaps)


# --- one plot ---------------------------------------------------------------

def _stored(axis: Axis, title: str, unit: str) -> CurveAxis:
    a, b = sorted((_value(axis, axis.lo), _value(axis, axis.hi)))
    return CurveAxis(title, unit, axis.scale, a, b, axis_quantity(title, unit),
                     axis.residual_pct)


def _in_percent(page: Page, r: _Found) -> tuple[_Found, list[str]]:
    """An axis "Efficiency" without a unit whose numbers end at 1.0 shows a fraction, as no
    converter is drawn for less than 1 %. It is turned into percent; any other is left."""
    x, y = r.axes
    title, values = axis_titles(page, r.frame, x, y)[1], [k.value for k in y.ticks]
    if (axis_quantity(title, "%") != "efficiency_pct" or any(k.unit for k in y.ticks)
            or y.scale != "linear" or min(values) < 0 or max(values) != 1):
        return r, []
    ticks = tuple(replace(k, value=100 * k.value, unit="%") for k in y.ticks)
    return replace(r, axes=(x, replace(
        y, slope=100 * y.slope, offset=100 * y.offset, ticks=ticks))), [
        f"y axis: {title!r} without a unit, up to 1.0, was read as a fraction and is in %"]


def _titled(page: Page, r: _Found) -> tuple[
        Text | None, tuple[str, str], tuple[str, str], list[str]]:
    """The x title's line, both axes' titles and units, and which unit was mended."""
    line, y_title = axis_titles(page, r.frame, *r.axes)
    out, mended = [], []
    for name, title, axis in (("x", line.text if line else "", r.axes[0]),
                              ("y", y_title, r.axes[1])):
        got = title_unit(title)
        percent = any(k.unit == "%" for k in axis.ticks)
        if percent and title and got is None:
            got = title, "%"                    # "Efficiency" beside 80%, 90%, 100%
        elif percent and got and got[1] != "%":
            msg = f"{name} axis: its title {title!r} and its tick labels in % disagree"
            raise AxisError(msg)
        if got is None:
            msg = (f"{name} axis: its title {title!r} gives no unit" if title
                   else f"{name} axis: no title with a unit was found")
            raise AxisError(msg)
        out.append(got)
        if got[1] not in title and not percent:
            mended.append(f"{name} axis: the unit in {title!r} was read as {got[1]}")
    return line, out[0], out[1], mended


def _legend_of(m: Matched) -> dict:
    return {"entries": m.entries, "curves": len(m.curves),
            "matched": sum(label is not None for label in m.labels), "missing": m.missing}


def _warnings(m: Matched, found: Strokes, axes: tuple[Axis, Axis]) -> list[str]:
    out = [*axes[0].notes, *axes[1].notes, *found.notes, *m.problems]
    bare = [c.look for c, label in zip(m.curves, m.labels, strict=True) if label is None]
    if bare and (m.entries or len(m.curves) > 1):
        out.append(f"{len(bare)} of {len(m.curves)} curves have no label: {', '.join(bare)}")
    if m.missing:
        out.append(f"missing series: {', '.join(map(repr, m.missing))} "
                   "(named in the plot, not matched to a curve)")
    for c, label in zip(m.curves, m.labels, strict=True):
        name = repr(label) if label else c.look
        if not c.one_value:
            out.append(f"{name} runs back along x: it has no one value for each x")
        if c.gaps:
            out.append(f"{name} is not drawn in one piece: {len(c.gaps)} gaps are kept as unknown")
    by_place = [label for label, way in zip(m.labels, m.ways, strict=True) if way == "position"]
    if by_place:
        out.append(f"{', '.join(map(repr, by_place))} matched only by standing nearest to their "
                   "curves: check them in the image")
    return out


def _read_one(page: Page, r: _Found, caption_for, frames: list[Frame], name: str,
              *, unsure: bool) -> Plot:
    """One calibrated frame as a plot; :class:`AxisError` when it holds no more."""
    x, y = r.axes
    if x.slope < 0 or y.slope > 0:
        msg = f"{'x' if x.slope < 0 else 'y'} axis: it runs backwards, which is not read"
        raise AxisError(msg)
    r, fraction = _in_percent(page, r)
    x, y = r.axes
    line, x_title, y_title, mended = _titled(page, r)
    far = right_title(r.frame, page.words, [f for f in frames if f != r.frame],
                      axis_titles(page, r.frame, x, y)[1])
    if far:
        msg = f"it has a second y axis, titled {far!r} on the right, which is not read"
        raise AxisError(msg)
    found = strokes_in(page.paths, r.frame, x, y)
    if not found.curves:
        msg = "no curve is drawn as a line in it (filled outlines, or a picture)"
        raise AxisError(msg)
    words = [w for w in page.words if r.frame.holds(w.cx, w.cy)]
    beside = around(page, r.frame, frames)
    m = match_labels(found, beside.strokes, words, r.frame, beside.words)
    if beside.shared and not m.entries:
        m.problems.append("a legend stands between this plot and another, and whose it is is "
                          "not certain: it is not read")
    cap: Caption = caption_for(line)
    ax, ay = _stored(x, *x_title), _stored(y, *y_title)
    texts = [*m.notes_text, *cap.notes, *([cap.title] if cap.title else [])]
    _check_one_quantity(ay, [*filter(None, m.labels), *m.missing, *texts])
    top = page_line(page, r.frame)
    shown = {q for q in (ax.quantity, ay.quantity) if q}
    if any(a.unit.lstrip("°º ") == "C" for a in (ax, ay)):      # whichever temperature it is
        shown.add("temperature")
    labels = [*filter(None, m.labels), *m.missing]
    volts = bare_voltages(labels, texts, shown)
    differs = told_apart_by(labels) | ({volts} if volts else set())
    warnings = fraction + mended + _warnings(m, found, r.axes)
    if volts:
        warnings.append(f"the labels {', '.join(labels)} do not say which voltage they are: "
                        f"read as {volts.upper()}, as the plot gives the other one")
    series = []
    for c, label, way in zip(m.curves, m.labels, m.ways, strict=True):
        points, gaps = _series_points(c, x, y)
        given = conditions_of(label, texts, top, shown, differs, volts,
                              named=bool(labels) or len(m.curves) == 1)
        warnings += [w for w in given.warnings if w not in warnings]
        series.append(Series(label, points, given.text, given.measured_at, gaps, way, c.look))
    if not cap.title:
        warnings.append("the page's captions stand between its plots, and which belongs to which "
                        "is not certain: no caption is taken" if unsure else
                        "no caption was found")
    order = [e for e in m.labels if e]
    series.sort(key=lambda s: (s.label is None, order.index(s.label) if s.label else 0, s.look))
    return Plot(name, page.number, cap.title, ax, ay, series, False, "vector trace",
                f"Figure {cap.figure}" if cap.figure else None,
                "; ".join([*m.notes_text, *cap.notes]) or None, _legend_of(m), None,
                [round(v, 1) for v in r.frame.box], warnings)


def _check_one_quantity(y: CurveAxis, texts: list[str]) -> None:
    """An efficiency axis cannot show a loss in watts: beside one there is another axis,
    seen or not, and a curve of the loss would be read as an efficiency."""
    loss = next((t for t in texts if names_a_loss(t)), None)
    if y.quantity == "efficiency_pct" and loss is not None:
        msg = (f"it shows an efficiency and a loss ({loss[:80]!r}), which needs a second y axis: "
               "which curve is which is not read")
        raise AxisError(msg)


# --- the page ---------------------------------------------------------------

_SHOWS_CURVES = re.compile(r"\befficiency\b|\bv(?:ersu)?s\b\.?", re.IGNORECASE)


def _without_plot(page: Page, side: str, done: set[str]) -> list[dict]:
    """The figures whose caption promises curves and for which no plot was found."""
    out = []
    for t in figure_lines(page):
        figure = f"Figure {FIGURE.match(t.text)[1]}"
        contents = re.search(r"\.{4}|(?:\. ){3}", t.text)
        if figure in done or contents or not _SHOWS_CURVES.search(t.text):
            continue
        why = ("which caption belongs to which plot is not certain on this page"
               if side == "unsure" else "no plot with numbers along two axes was found for this "
               "caption")
        out.append({"page": page.number, "figure": figure, "title": t.text,
                    "box": [round(v, 1) for v in t.box], "reason": why})
    return out


def _covered(image: Box, frame: Frame) -> float:
    """The part of a frame that an image lies over."""
    w = min(image[2], frame.x1) - max(image[0], frame.x0)
    h = min(image[3], frame.y1) - max(image[1], frame.y0)
    return max(w, 0) * max(h, 0) / (frame.width * frame.height)


def read_plots(pdf: Path | str, number: int) -> PageReading:
    """The plots of page ``number`` (from 1). :class:`.page.PageError` when poppler
    cannot give the page."""
    page = read_page(pdf, number)
    found = _frames(page)
    pictures = [Frame(*b) for b in page.images
                if b[2] - b[0] >= _PICTURE and b[3] - b[1] >= _PICTURE]
    frames = [r.frame for r in found]
    alone = [p for p in pictures if not any(_covered(p.box, f) > 0.3 for f in frames)]
    everything = frames + alone
    side = caption_side(page, everything)
    out = PageReading()

    def refuse(frame: Frame, reason: str) -> None:
        cap = caption_of(page, frame, everything, side, None)
        out.refused.append({
            "page": number, "figure": f"Figure {cap.figure}" if cap.figure else None,
            "title": cap.title, "box": [round(v, 1) for v in frame.box], "reason": reason})

    for i, r in enumerate(found, 1):
        if r.axes is None:
            refuse(r.frame, r.error or "")
            continue
        try:
            plot = _read_one(page, r, lambda line, f=r.frame: caption_of(
                page, f, everything, side, line), frames, f"p{number}-{i}",
                unsure=side == "unsure")
        except AxisError as e:
            over = any(_covered(p.box, r.frame) > 0.3 for p in pictures)
            refuse(r.frame, "its curves are a raster picture, which is not read" if over
                   and "no curve" in str(e) else str(e))
            continue
        out.plots.append(plot)
    for p in alone:
        refuse(p, "a raster picture, which is not read: a person or a model has to")
    done = {str(f) for f in (*(p.figure for p in out.plots),
                             *(r["figure"] for r in out.refused))}
    out.refused += _without_plot(page, side, done)
    return out
