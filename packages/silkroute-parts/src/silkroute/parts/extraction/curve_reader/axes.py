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
from collections.abc import Callable
from dataclasses import dataclass

from silkroute.parts.extraction.curve_reader.page import Box, Page, Path2D, Text
from silkroute.parts.extraction.curve_reader.text import (
    Tick,
    is_glued_number,
    is_number,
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
    return (f"tick labels {', '.join(k.text for k in micro)} read as µ (a symbol font's micro "
            "sign); the axis fits only so",)


def _nearest_row(ticks: list[Tick], distance: Callable[[Tick], float],
                 across: Callable[[Tick], float], slack: float) -> list[Tick]:
    """The labels in the row (or column) closest to the axis."""
    if not ticks:
        return []
    first = min(ticks, key=lambda k: (distance(k), k.text))
    return [k for k in ticks if abs(across(k) - across(first)) <= slack]


def _labels(frame: Frame, ticks: list[Tick]) -> dict[str, list[Tick]]:
    """The tick labels on each side of the frame."""
    def beside(k: Tick) -> bool:
        return frame.y0 - 4 <= k.y <= frame.y1 + 4

    def under(k: Tick) -> bool:
        return frame.x0 - 5 <= k.x <= frame.x1 + 9

    return {
        "left": [k for k in ticks if beside(k) and -1 <= frame.x0 - k.box[2] <= _REACH],
        "right": [k for k in ticks if beside(k) and -1 <= k.box[0] - frame.x1 <= _REACH],
        "bottom": _nearest_row(
            [k for k in ticks if under(k) and -2 <= k.box[1] - frame.y1 <= _REACH],
            lambda k: k.y, lambda k: k.y, 1.5),
        "top": _nearest_row(
            [k for k in ticks if under(k) and -2 <= frame.y0 - k.box[3] <= _REACH],
            lambda k: -k.y, lambda k: k.y, 1.5)}


def _crossing(lines: list[Line], lo: float, hi: float, a: float,
              b: float) -> tuple[list[float], list[float]]:
    """The positions between ``lo`` and ``hi`` of lines that cross the frame from ``a``
    to ``b``, or that touch one of its sides: a gridline, whole or cut by a label's box,
    or a tick mark. The second list has only those in a style that three of them share,
    if any do: a line in a style of its own may be a level curve."""
    found = [ln for ln in lines if lo - 0.6 <= ln.at <= hi + 0.6 and ln.length >= 1
            and ln.hi >= a - 6 and ln.lo <= b + 6
            and (min(abs(ln.lo - a), abs(ln.hi - a), abs(ln.lo - b), abs(ln.hi - b)) <= 1.5)]
    styles = [ln.style for ln in found]
    grid = [ln.at for ln in found if styles.count(ln.style) >= 3]
    return [ln.at for ln in found], grid or [ln.at for ln in found]


def _alone(ticks: list[Tick], words: list[Text]) -> list[Tick]:
    """The numbers with no other word beside them. "4.7 µH, 53 mΩ" is a caption."""
    out = []
    for k in ticks:
        room = k.box[3] - k.box[1]
        if not any(w.upright and w.y0 < k.y < w.y1 and not is_number(w.text)
                   and (0 <= w.x0 - k.box[2] <= room or 0 <= k.box[0] - w.x1 <= room)
                   for w in words):
            out.append(k)
    return out


def _same_axis(ticks: list[Tick], axis: Axis, *, upright: bool) -> bool:
    """Do the labels of the far side repeat this axis?"""
    slack = 0.02 * (axis.hi - axis.lo)
    return all((k.value > 0 or axis.scale == "linear")
               and abs(axis.position(k.value) - (k.y if upright else k.x)) <= slack for k in ticks)


def _named(name: str, make: Callable[[], Axis]) -> Axis:
    try:
        return make()
    except AxisError as e:
        msg = f"{name} axis: {e}"
        raise AxisError(msg) from None


def calibrate(frame: Frame, page: Page, others: list[Frame]) -> tuple[Axis, Axis] | None:
    """Both axes of ``frame``; ``None`` when it has no numbers along its left and lower
    side and so is no plot; :class:`AxisError` when it is one that cannot be read.
    ``others`` are the frames that are plots too: labels nearer to one of them are its."""
    ticks = ticks_of(page.words)
    side = _labels(frame, ticks)
    if len(side["left"]) < 2 or len(side["bottom"]) < 2:
        return None
    glued = [k.text for s in ("left", "bottom") for k in side[s] if is_glued_number(k.text)]
    if glued:
        msg = f"tick labels {', '.join(glued)} are not read"
        raise AxisError(msg)
    level, upright = straight_lines(page.paths)
    x = _named("x", lambda: fit_axis(
        side["bottom"], _crossing(upright, frame.x0, frame.x1, frame.y0, frame.y1),
        (frame.x0, frame.x1), upright=False))
    y = _named("y", lambda: fit_axis(
        side["left"], _crossing(level, frame.y0, frame.y1, frame.x0, frame.x1),
        (frame.y0, frame.y1), upright=True))
    right = [k for k in _alone(side["right"], page.words)
             if not any(abs(o.x0 - k.box[2]) < k.box[0] - frame.x1 for o in others)]
    if len(right) >= 2 and not _same_axis(right, y, upright=True):
        msg = ("it has a second y axis (" + ", ".join(k.text for k in right)
               + " on the right), and which curve belongs to which axis is not read")
        raise AxisError(msg)
    top = [k for k in _alone(side["top"], page.words)
           if not any(abs(k.box[1] - o.y1) < frame.y0 - k.box[3] for o in others)]
    if len(top) >= 2 and not _same_axis(top, x, upright=False):
        msg = ("it has a second x axis (" + ", ".join(k.text for k in top)
               + " on top), and which curve belongs to which axis is not read")
        raise AxisError(msg)
    return x, y
