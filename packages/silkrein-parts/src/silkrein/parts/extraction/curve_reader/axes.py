"""#593 — find a plot's frame and turn points on the page into values.

A frame is a horizontal and a vertical line that meet at the lower left corner and
have numbers along them. An axis is calibrated on its GRIDLINES (or tick marks), not
on where its labels stand: a label is centred on its line by eye, a line is drawn
where the value is. On a log axis the lines of 9 and 10 can be a point apart, so
which line belongs to which label is decided for all labels at once, by the one shift
from labels to lines that also puts every other gridline on a round value
(:func:`_snap`). An axis that does not fit is refused with the reason, never patched.
"""
from __future__ import annotations

import itertools
import math
import re
from collections.abc import Callable
from dataclasses import dataclass

from silkrein.parts.extraction.curve_reader.far_side import second_x_axis, second_y_axis
from silkrein.parts.extraction.curve_reader.page import Box, Page, Path2D, Text
from silkrein.parts.extraction.curve_reader.text import (
    Tick,
    is_glued_number,
    one_notation,
    ticks_of,
)

__all__ = ["Axis", "AxisError", "Frame", "Line", "calibrate", "find_frames", "straight_lines"]

#: The largest distance of a tick's line from the fitted axis, in percent of the axis.
MAX_RESIDUAL_PCT = 0.5
MIN_SIDE = 40.0                 # points; anything smaller is no plot
_REACH = 14.0                   # how far tick labels stand from their axis
_LOG_ROUND = tuple(math.log10(v) for v in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 7, 8, 9, 10))
_SUBDIVISIONS = (1, 2, 4, 5, 10)


class AxisError(ValueError):
    """Why an axis is refused."""


@dataclass(frozen=True)
class Line:
    """A straight stroke along x or y: where it is, and from where to where it goes."""

    at: float
    lo: float
    hi: float
    style: tuple
    paths: frozenset[int]             # the drawn paths it is part of

    @property
    def length(self) -> float:
        return self.hi - self.lo


@dataclass(frozen=True)
class Axis:
    """``value = slope * position + offset`` on a linear axis; on a log one that is the
    value's log10. ``residual_pct`` is the largest distance of a tick's own line from
    the fit, in percent of the axis."""

    scale: str
    slope: float
    offset: float
    lo: float
    hi: float
    residual_pct: float
    ticks: tuple[Tick, ...]
    notes: tuple[str, ...] = ()

    def value(self, position: float) -> float:
        v = self.slope * position + self.offset
        return 10.0 ** v if self.scale == "log" else v

    def position(self, value: float) -> float:
        return ((math.log10(value) if self.scale == "log" else value) - self.offset) / self.slope


@dataclass(frozen=True)
class Frame:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def box(self) -> Box:
        return self.x0, self.y0, self.x1, self.y1

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    def holds(self, x: float, y: float, by: float = 0.0) -> bool:
        return self.x0 - by <= x <= self.x1 + by and self.y0 - by <= y <= self.y1 + by


# --- lines and frames -------------------------------------------------------

def style_of(p: Path2D) -> tuple:
    return p.stroke, round(p.width, 1), tuple(round(d, 1) for d in p.dash)


def _is_paper(colour: str | None) -> bool:
    return colour is None or colour in ("#ffffff", "#fff", "white")


def straight_lines(paths: list[Path2D]) -> tuple[list[Line], list[Line]]:
    """The horizontal and the vertical strokes: of a line, a box, or a filled bar so
    thin that it stands for a line. Only of paths that have no other direction."""
    flat: tuple[list[Line], list[Line]] = ([], [])
    for p in paths:
        x0, y0, x1, y1 = p.box
        if p.stroke is None:
            thin = min(x1 - x0, y1 - y0) <= 1.2 < 4 < max(x1 - x0, y1 - y0)
            if thin and not _is_paper(p.fill):
                way = int(x1 - x0 < y1 - y0)
                at, lo, hi = ((x0 + x1) / 2, y0, y1) if way else ((y0 + y1) / 2, x0, x1)
                flat[way].append(Line(at, lo, hi, (p.fill, round(min(x1 - x0, y1 - y0), 1), ()),
                                      frozenset({p.path})))
            continue
        if _is_paper(p.stroke):
            continue
        edges = [(a, b) for a, b in itertools.pairwise(p.points) if a != b]
        ways = [int(abs(a[0] - b[0]) <= 0.15) if min(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 0.15
                else -1 for a, b in edges]
        if -1 in ways or (len(ways) > 2 and len(set(ways)) == 1
                          and min(x1 - x0, y1 - y0) > 0.3):
            continue                            # the second: a nearly level curve
        for (a, b), way in zip(edges, ways, strict=True):
            lo, hi = sorted((a[1 - (1 - way)], b[1 - (1 - way)]) if way else (a[0], b[0]))
            flat[way].append(Line((a[1 - way] + b[1 - way]) / 2, lo, hi, style_of(p),
                                  frozenset({p.path})))
    return _joined(flat[0]), _joined(flat[1])


def _joined(lines: list[Line]) -> list[Line]:
    """Lines drawn in several touching pieces as one."""
    rows: list[list[Line]] = []
    for ln in sorted(lines, key=lambda n: (n.style, n.at, n.lo, n.hi)):
        if rows and rows[-1][0].style == ln.style and ln.at - rows[-1][0].at <= 0.15:
            rows[-1].append(ln)
        else:
            rows.append([ln])
    out: list[Line] = []
    for row in rows:
        row.sort(key=lambda n: (n.lo, n.hi))
        merged = [row[0]]
        for ln in row[1:]:
            last = merged[-1]
            if ln.lo <= last.hi + 0.3:
                merged[-1] = Line(last.at, last.lo, max(last.hi, ln.hi), last.style,
                                  last.paths | ln.paths)
            else:
                merged.append(ln)
        out += merged
    return out


def find_frames(page: Page) -> list[Frame]:
    """Every pair of lines that meet at a lower left corner. Tables and boxes are among
    them; only :func:`calibrate` tells which are plots."""
    level, upright = straight_lines(page.paths)
    found: list[Frame] = []
    for v in upright:
        if v.length < MIN_SIDE:
            continue
        for h in level:
            if h.length >= MIN_SIDE and abs(h.lo - v.at) <= 1 and abs(h.at - v.hi) <= 1:
                found.append(Frame(v.at, v.lo, h.hi, h.at))
    found.sort(key=lambda f: (-f.width * f.height, f.box))
    out: list[Frame] = []
    for f in found:
        if not any(max(abs(a - b) for a, b in zip(f.box, g.box, strict=True)) <= 2 for g in out):
            out.append(f)
    return sorted(out, key=lambda f: (f.y0, f.x0))


# --- calibration ------------------------------------------------------------

def _line_fit(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Least squares ``t = slope * p + offset``."""
    n = len(points)
    mp, mt = (sum(c) / n for c in zip(*points, strict=True))
    spread = sum((p - mp) ** 2 for p, _ in points)
    slope = sum((p - mp) * (t - mt) for p, t in points) / spread if spread else 0.0
    return slope, mt - slope * mp


def _miss(points: list[tuple[float, float]], fit: tuple[float, float]) -> float:
    """The largest distance in points of a label from where the fit puts its value."""
    return max(abs(p - (t - fit[1]) / fit[0]) for p, t in points) if fit[0] else math.inf


def _round_value(t: float, scale: str, step: tuple[float, float], slack: float) -> bool:
    """Is ``t`` where a gridline belongs: 1 to 9 times a power of ten on a log axis, an
    even part of the labels' own ``step`` (first label, distance) on a linear one?"""
    if scale == "log":
        return min(abs(t % 1 - r) for r in _LOG_ROUND) <= slack
    first, size = step
    return any(abs(q - round(q)) * size / n <= slack for n in _SUBDIVISIONS
               for q in [(t - first) / size * n])


def _snap(points: list[tuple[float, float]], lines: list[float], scale: str,
          fit: tuple[float, float]) -> dict[int, float]:
    """``{label: the position of its own line}``.

    Every shift that brings one label onto one line is tried on all of them. The best
    brings the most labels onto lines, then leaves the most gridlines on round values,
    then is the smallest."""
    slope, offset = fit
    at = [(t - offset) / slope for _, t in points]
    ts = sorted(t for _, t in points)
    step = (ts[0], min((b - a for a, b in itertools.pairwise(ts) if b > a), default=1.0))
    best: tuple[tuple, dict[int, float]] = ((-1,), {})
    shifts = {round(ln - a, 3) for a in at for ln in lines if abs(ln - a) <= 3}
    for shift in sorted(shifts, key=lambda s: (abs(s), s)):
        mine = {i: near for i, a in enumerate(at)
                if abs((near := min(lines, key=lambda ln: abs(ln - a - shift))) - a - shift) <= 0.6}
        rounds = sum(_round_value(slope * (ln - shift) + offset, scale, step, 0.5 * abs(slope))
                     for ln in lines)
        score = (len(mine), rounds, -abs(shift))
        if score > best[0]:
            best = (score, mine)
    return best[1]


def _nearest(points: list[tuple[float, float]], lines: list[float]) -> dict[int, float]:
    """Each label's nearest line, for labels set by hand a point or two off their lines.
    Nothing unless every label has a line of its own well within half its distance to
    the next label; that the lines then make one axis is checked by the caller's fit."""
    at = sorted(p for p, _ in points)
    room = 0.25 * min(b - a for a, b in itertools.pairwise(at))
    mine = {i: min(lines, key=lambda ln: abs(ln - p)) for i, (p, _) in enumerate(points)}
    good = all(abs(mine[i] - p) <= min(room, 4.0) for i, (p, _) in enumerate(points))
    return mine if good and len(set(mine.values())) == len(points) else {}


def _strays(lines: list[float], scale: str,
            points: list[tuple[float, float]], fit: tuple[float, float]) -> int:
    """How many gridlines are at no round value. A drawing office may
    set the lines between the labels a point off."""
    ts = sorted(t for _, t in points)
    step = (ts[0], min(b - a for a, b in itertools.pairwise(ts)))
    return sum(not _round_value(fit[0] * ln + fit[1], scale, step,
                              max(0.8 * abs(fit[0]), 0.015 if scale == "log" else 0.0))
               for ln in lines)


def _scale_fits(ticks: list[Tick], along: Callable[[Tick], float]) -> list[tuple]:
    """``(miss, scale, points, fit)`` for linear and log, the better one first."""
    out = []
    for scale in ("linear", "log"):
        if scale == "log" and min(k.value for k in ticks) <= 0:
            continue
        points = [(along(k), math.log10(k.value) if scale == "log" else k.value) for k in ticks]
        fit = _line_fit(points)
        out.append((_miss(points, fit), scale, points, fit))
    return sorted(out, key=lambda f: f[0])


def _even(values: list[float]) -> bool:
    steps = [b - a for a, b in itertools.pairwise(sorted(values))]
    return max(steps) - min(steps) <= 1e-6 * max(abs(v) for v in values)


def _choose_scale(ticks: list[Tick], along: Callable[[Tick], float], height: float) -> tuple:
    if len(ticks) < 3:
        msg = f"only {len(ticks)} tick labels are read; three tell a linear axis from a log one"
        raise AxisError(msg)
    if len({k.value for k in ticks}) < len(ticks):
        msg = "two tick labels give the same value: " + ", ".join(k.text for k in ticks)
        raise AxisError(msg)
    fits = _scale_fits(ticks, along)
    if fits[0][0] > max(2.0, 0.5 * height):
        msg = ("the tick labels fit neither a linear nor a log axis: "
               + ", ".join(k.text for k in ticks))
        raise AxisError(msg)
    if len(fits) > 1 and fits[1][0] < max(2.0, 3 * fits[0][0]):
        # labels in even steps that stand evenly spaced: 0.80, 0.81, 0.82
        if _even([k.value for k in ticks]) and fits[1][0] <= max(2.0, 0.5 * height):
            return next(f for f in fits if f[1] == "linear")
        msg = ("the tick labels fit a linear and a log axis alike: "
               + ", ".join(k.text for k in ticks))
        raise AxisError(msg)
    return fits[0]


def fit_axis(ticks: list[Tick], drawn: tuple[list[float], list[float]],
             ends: tuple[float, float], *, upright: bool) -> Axis:
    """The axis through ``ticks``, on the positions of the lines ``drawn`` across it (all,
    and those that are its grid: :func:`_crossing`). ``ends`` are the frame's.
    :class:`AxisError` says why there is none."""
    lines, grid = drawn
    ticks = sorted(ticks, key=lambda k: k.y if upright else k.x)

    def along(k: Tick) -> float:
        return k.y if upright else k.x

    height = max((k.box[3] - k.box[1] for k in ticks), default=0.0)
    _, scale, points, fit = _choose_scale(ticks, along, height)
    lines = sorted({round(ln, 3) for ln in (*lines, *ends)})
    snapped = _snap(points, lines, scale, fit)
    if len(snapped) < len(points):
        snapped = _nearest(points, lines) or snapped
    length = ends[1] - ends[0]
    held = sorted(snapped.values())
    if len(set(held)) < 2 or held[-1] - held[0] < 0.5 * length:
        msg = "its tick labels do not line up with gridlines or tick marks"
        raise AxisError(msg)
    final = _line_fit([(ln, points[i][1]) for i, ln in snapped.items()])
    residual = _miss([(ln, points[i][1]) for i, ln in snapped.items()], final)
    pct = 100 * residual / length
    if pct > MAX_RESIDUAL_PCT:
        msg = (f"the fit is poor: a tick's line is {pct:.2f} % of the axis away from it "
               f"(limit {MAX_RESIDUAL_PCT:g} %)")
        raise AxisError(msg)
    inner = [ln for ln in sorted({round(g, 3) for g in grid})
             if min(abs(ln - e) for e in ends) > 0.6]
    strays = _strays(inner, scale, points, final)
    if strays > 0.2 * len(inner):
        msg = (f"{strays} of its {len(inner)} gridlines are at no round value of a {scale} "
               "axis, so a tick label or the scale is misread")
        raise AxisError(msg)
    lost = [ticks[i].text for i in range(len(ticks)) if i not in snapped]
    if len(lost) > 0.34 * len(ticks) and len(inner) > 0:
        msg = f"no gridline or tick mark for the labels {', '.join(lost)}"
        raise AxisError(msg)
    return Axis(scale, final[0], final[1], *ends, round(pct, 4), tuple(ticks),
                _tick_notes(ticks))


def _tick_notes(ticks: list[Tick]) -> tuple[str, ...]:
    """A misread micro sign is only taken as one when labels without it hold the axis to
    a scale of its own."""
    micro = [k for k in ticks if k.misread_micro]
    if not micro:
        return ()
    if len(ticks) - len([k for k in micro if k.value]) < 2:
        msg = (f"its tick labels {', '.join(k.text for k in micro)} end in P, which may be a "
               "misread micro sign, and too few others are there to check it against")
        raise AxisError(msg)
    said = (f"tick labels {', '.join(k.text for k in micro)} read as µ (a symbol font's micro "
            "sign); the axis fits only so")
    return (said,)


def _fullest_row(ticks: list[Tick]) -> list[Tick]:
    """The row with the most labels, of two alike the first. A label of the y axis can
    stand a hair nearer to the frame than the x axis's own."""
    rows = [[k for k in ticks if abs(k.y - first.y) <= 1.5] for first in ticks]
    return max(rows, key=len, default=[])


def _labels(frame: Frame, ticks: list[Tick]) -> dict[str, list[Tick]]:
    """The tick labels on the left of the frame, under it and on top."""
    def under(k: Tick) -> bool:
        return frame.x0 - 5 <= k.x <= frame.x1 + 9

    left = [k for k in ticks if frame.y0 - 4 <= k.y <= frame.y1 + 4
            and -1 <= frame.x0 - k.box[2] <= _REACH]
    return {
        "left": one_notation(left),
        "bottom": one_notation(_fullest_row(sorted(
            (k for k in ticks if under(k) and k not in left
             and -2 <= k.box[1] - frame.y1 <= _REACH), key=lambda k: k.y))),
        "top": one_notation(_fullest_row(sorted(
            (k for k in ticks if under(k) and -2 <= frame.y0 - k.box[3] <= _REACH),
            key=lambda k: -k.y)))}


def _side_of_box(ln: Line, across: list[Line], a: float, b: float) -> bool:
    """Is ``ln`` the side of a box that stands at the frame's edge, as a legend's does? It
    ends inside the frame, at a corner with a line of its own style. A gridline that is cut
    by a box ends at the side of that box and not at its corner (#752)."""
    inside = [e for e in (ln.lo, ln.hi) if a + 1.5 < e < b - 1.5]
    return any(o.style == ln.style and o.length > 4 and abs(o.at - e) <= 0.7
               and min(abs(o.lo - ln.at), abs(o.hi - ln.at)) <= 0.7
               for e in inside for o in across)


def _crossing(lines: list[Line], lo: float, hi: float, a: float, b: float,
              across: list[Line]) -> tuple[list[float], list[float]]:
    """The positions between ``lo`` and ``hi`` of lines that cross the frame from ``a``
    to ``b``, or that touch one of its sides: a gridline, whole or cut by a label's box,
    or a tick mark. The second list has only those in a style that three of them share,
    if any do: a line in a style of its own may be a level curve. ``across`` are the lines
    of the other direction, by which the sides of a box are known: they are left out."""
    found = [ln for ln in lines if lo - 0.6 <= ln.at <= hi + 0.6 and ln.length >= 1
            and ln.hi >= a - 6 and ln.lo <= b + 6
            and (min(abs(ln.lo - a), abs(ln.hi - a), abs(ln.lo - b), abs(ln.hi - b)) <= 1.5)
            and not _side_of_box(ln, across, a, b)]
    styles = [ln.style for ln in found]
    grid = [ln.at for ln in found if styles.count(ln.style) >= 3]
    return [ln.at for ln in found], grid or [ln.at for ln in found]


def _named(name: str, make: Callable[[], Axis]) -> Axis:
    try:
        return make()
    except AxisError as e:
        msg = f"{name} axis: {e}"
        raise AxisError(msg) from None


def _holds_curves(frame: Frame, paths: list[Path2D]) -> bool:
    """Is something other than ruled lines drawn across the frame? A table has none."""
    across = 0.0
    for p in paths:
        if p.stroke is None or p.closed or _is_paper(p.stroke) or not all(
                frame.holds(x, y, 1) for x, y in p.points):
            continue
        steps = [(abs(b[0] - a[0]), abs(b[1] - a[1])) for a, b in itertools.pairwise(p.points)]
        sloping = sum(dx for dx, dy in steps if min(dx, dy) > 0.01)
        if sloping >= 0.1 * sum(dx for dx, _ in steps):
            across += sum(dx for dx, _ in steps)
    return across >= 0.4 * frame.width


def _too_few(frame: Frame, side: dict[str, list[Tick]], paths: list[Path2D]) -> None:
    """A frame with numbers along one axis and curves in it is a plot that is not read;
    without them it is no plot."""
    counts = {"y": len(side["left"]), "x": len(side["bottom"])}
    if max(counts.values()) >= 3 and _holds_curves(frame, paths):
        name = min(counts, key=counts.get)
        found = side["left" if name == "y" else "bottom"]
        msg = (f"{name} axis: fewer than two numbers are read along it"
               + "".join(f" ({k.text})" for k in found))
        raise AxisError(msg)


_FACTOR = re.compile(r"[\u00d7xX*·]\s?10.{0,3}|1[eE][+\-\u2212\u2013]?\d+")


def _factor(frame: Frame, words: list[Text], ticks: list[Tick]) -> str | None:
    """A power of ten at the end of an axis (``×10`` with a raised -3, ``1e-3``), by which
    every tick label is to be multiplied."""
    used = {k.box for k in ticks}
    ends = ((frame.x1 - 30, frame.y1, frame.x1 + 40, frame.y1 + 26),
            (frame.x0 - 30, frame.y0 - 22, frame.x0 + 40, frame.y0 + 2))
    return next((w.text for w in words if w.box not in used and _FACTOR.fullmatch(w.text)
                 and any(a <= w.cx <= c and b <= w.cy <= d for a, b, c, d in ends)), None)


def _check_labels(frame: Frame, page: Page, side: dict[str, list[Tick]]) -> None:
    """:class:`AxisError` for tick labels whose scale is not known for certain."""
    ticks = side["left"] + side["bottom"]
    # "10-1" among them: then "101" beside it is a power as well, and no hundred and one
    glued = [w.text for w in page.words if is_glued_number(w.text) and (
        (frame.x0 - 9 <= w.cx <= frame.x1 + 9 and any(abs(w.cy - k.y) <= 1.5
                                                      for k in side["bottom"]))
        or (frame.y0 - 4 <= w.cy <= frame.y1 + 4 and any(abs(w.x1 - k.box[2]) <= 3
                                                         for k in side["left"])))]
    if glued:
        msg = f"tick labels {', '.join(glued)} are not read: they may be powers of ten"
        raise AxisError(msg)
    odd = [k.text for k in ticks if k.unit not in ("", "%")]
    if odd:
        msg = f"tick labels with a unit of their own are not read: {', '.join(odd)}"
        raise AxisError(msg)
    factor = _factor(frame, page.words, ticks)
    if factor:
        msg = f"the factor {factor!r} at the end of an axis is not read"
        raise AxisError(msg)


def calibrate(frame: Frame, page: Page, others: list[Frame]) -> tuple[Axis, Axis] | None:
    """Both axes of ``frame``; ``None`` when it has no numbers along its left and lower
    side and so is no plot; :class:`AxisError` when it is one that cannot be read.
    ``others`` are the frames that are plots too: labels nearer to one of them are its."""
    side = _labels(frame, ticks_of(page.words))
    if len(side["left"]) < 2 or len(side["bottom"]) < 2:
        return _too_few(frame, side, page.paths)
    _check_labels(frame, page, side)
    level, upright = straight_lines(page.paths)
    x = _named("x", lambda: fit_axis(
        side["bottom"], _crossing(upright, frame.x0, frame.x1, frame.y0, frame.y1, level),
        (frame.x0, frame.x1), upright=False))
    y = _named("y", lambda: fit_axis(
        side["left"], _crossing(level, frame.y0, frame.y1, frame.x0, frame.x1, upright),
        (frame.y0, frame.y1), upright=True))
    for why in (second_y_axis(frame, page.words, others, y),
                second_x_axis(frame, page.words, others, side["top"], x)):
        if why:
            raise AxisError(why)
    return x, y
