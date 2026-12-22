"""#593 — the strokes inside a plot's frame, put together into curves.

A curve arrives as one path, as hundreds of two-point strokes, as dashes drawn one by
one, or cut where it leaves the frame. Strokes of one style (colour, width, dash) are
chained where an end meets a start; a cut is bridged only between two strokes of one
style that lie one after the other along x, and every bridge is kept as a gap, inside
which the curve has no value. Where three ends meet, nothing is chained: which way a
curve goes on would be a guess.
"""
from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field, replace

from silkroute.parts.extraction.curve_reader.axes import (
    Axis,
    Frame,
    Line,
    _is_paper,
    straight_lines,
)
from silkroute.parts.extraction.curve_reader.page import Box, Path2D, Point

__all__ = ["DASH", "Curve", "Strokes", "distance", "strokes_in", "turn"]

_TOUCH = 0.7                    # points between an end and the start it runs on from
_MARKER = 8.0                   # a closed outline up to this size is a data marker
DASH = 12.0                    # the longest dash that is drawn as a stroke of its own
_MANY = 1500                    # more loose strokes of one style than this is no dashed line


@dataclass(frozen=True)
class Curve:
    """Strokes that make one line. ``points`` run along x; ``gaps`` are the page x ranges
    that are not drawn. ``dash`` is how it is dashed: ``solid``, ``dashed`` with its
    pattern, or ``pieces`` for dashes that are strokes of their own."""

    points: tuple[Point, ...]
    colour: str
    width: float
    dash: tuple[float, ...]
    gaps: tuple[tuple[float, float], ...] = ()
    pieces: bool = False
    origins: frozenset = frozenset()

    @property
    def box(self) -> Box:
        xs, ys = zip(*self.points, strict=True)
        return min(xs), min(ys), max(xs), max(ys)

    @property
    def style(self) -> tuple:
        return self.colour, round(self.width, 1), tuple(round(d, 1) for d in self.dash)

    @property
    def look(self) -> str:
        """``#ff0000 solid`` — for a person to find it in the picture."""
        if self.pieces:
            return f"{self.colour} dashed, drawn dash by dash"
        return f"{self.colour} " + (
            "dashed " + "-".join(f"{d:.1f}" for d in self.dash) if self.dash else "solid")

    @property
    def one_value(self) -> bool:
        """Does it have one height for each x? A step back of up to 0.15 points is rounding."""
        return all(b[0] >= a[0] - 0.15 for a, b in itertools.pairwise(self.points))


@dataclass
class Strokes:
    """What a frame holds: ``curves``, the other lines (leaders, swatches, short
    strokes), filled shapes such as arrow heads, and how much was not read."""

    curves: list[Curve]
    others: list[Curve]
    shapes: list[tuple[Point, ...]] = field(default_factory=list)
    markers: int = 0
    notes: list[str] = field(default_factory=list)


def distance(points: tuple[Point, ...], x: float, y: float) -> float:
    """From a point to a polyline."""
    best = math.inf
    for (ax, ay), (bx, by) in itertools.pairwise(points):
        dx, dy = bx - ax, by - ay
        size = dx * dx + dy * dy
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / size)) if size else 0.0
        best = min(best, math.hypot(x - ax - t * dx, y - ay - t * dy))
    return best


# --- cutting to the frame ---------------------------------------------------

def _cut(a: Point, b: Point, box: Box) -> tuple[Point, Point] | None:
    """The part of a chord inside ``box`` (Liang-Barsky)."""
    lo, hi = 0.0, 1.0
    d = b[0] - a[0], b[1] - a[1]
    for way in (0, 1):
        for sign, room in ((-1, a[way] - box[way]), (1, box[way + 2] - a[way])):
            step = sign * d[way]
            if step == 0:
                if room < 0:
                    return None
            elif step < 0:
                lo = max(lo, room / step)
            else:
                hi = min(hi, room / step)
    if lo > hi:
        return None
    return ((a[0] + lo * d[0], a[1] + lo * d[1]), (a[0] + hi * d[0], a[1] + hi * d[1]))


def inside(points: tuple[Point, ...], box: Box) -> list[tuple[Point, ...]]:
    """The parts of a polyline that lie in ``box``."""
    out: list[list[Point]] = []
    for a, b in itertools.pairwise(points):
        part = _cut(a, b, box)
        if part is None or part[0] == part[1]:
            continue
        if out and out[-1][-1] == part[0]:
            out[-1].append(part[1])
        else:
            out.append(list(part))
    return [tuple(p) for p in out]


# --- sorting strokes --------------------------------------------------------

def _grid_styles(lines: list[Line], lo: float, hi: float) -> dict[tuple, int]:
    """How many lines of each style go right across the frame."""
    out: dict[tuple, int] = {}
    for ln in lines:
        if ln.lo <= lo + 1.5 and ln.hi >= hi - 1.5:
            out[ln.style] = out.get(ln.style, 0) + 1
    return out


def _grid_paths(paths: list[Path2D], frame: Frame, x: Axis, y: Axis) -> set[int]:
    """The paths (by :attr:`Path2D.path`) that are the frame, its grid or its ticks. A
    straight line in a style of its own is not among them: it may be a flat curve."""
    level, upright = straight_lines(paths)
    out: set[int] = set()
    for lines, across, along, axis in ((upright, (frame.y0, frame.y1), (frame.x0, frame.x1), x),
                                       (level, (frame.x0, frame.x1), (frame.y0, frame.y1), y)):
        styles = _grid_styles(lines, *across)
        ticked = [axis.position(k.value) for k in axis.ticks]
        for ln in lines:
            edge = min(abs(ln.at - e) for e in along) <= 1.0
            mark = ln.length <= 10 and min(abs(e - end) for e in across
                                           for end in (ln.lo, ln.hi)) <= 1.5
            ruled = min(abs(ln.at - t) for t in ticked) <= 0.8
            full = ln.lo <= across[0] + 1.5 and ln.hi >= across[1] - 1.5
            # part of a gridline that a label's box cuts; a legend sample touches no edge
            cut = not full and min(abs(e - end) for e in across for end in (ln.lo, ln.hi)) <= 1.5
            if edge or mark or (ruled and (full or ln.style in styles)) or (
                    ln.style in styles and (cut or (full and styles[ln.style] >= 3))):
                out |= ln.paths
    return out


def strokes_in(paths: list[Path2D], frame: Frame, x: Axis, y: Axis) -> Strokes:
    """The curves of a calibrated frame and what else is drawn in it."""
    room = (frame.x0 - 0.3, frame.y0 - 0.3, frame.x1 + 0.3, frame.y1 + 0.3)
    near = [p for p in paths if p.box[0] <= room[2] and p.box[2] >= room[0]
            and p.box[1] <= room[3] and p.box[3] >= room[1]]
    grid = _grid_paths(near, frame, x, y)
    found = Strokes([], [])
    pieces: list[Curve] = []
    seen: set[tuple] = set()
    for i, p in enumerate(near):
        small = max(p.box[2] - p.box[0], p.box[3] - p.box[1]) <= _MARKER
        if p.stroke is None or p.closed:
            if small and not _is_paper(p.stroke or p.fill):
                found.shapes.append(p.points)
                found.markers += 1
            continue
        if _is_paper(p.stroke) or (p.path in grid and _is_straight_path(p)) or (
                _is_border(p, frame)):
            continue
        box = p.clip or room
        box = (max(box[0], room[0]), max(box[1], room[1]),
               min(box[2], room[2]), min(box[3], room[3]))
        for part in inside(_without_retrace(p.points), box):
            key = (p.stroke, *(round(c, 2) for pt in part for c in pt))
            if key not in seen:                 # a line drawn twice is one line
                seen.add(key)
                pieces.append(Curve(_along_x(part), p.stroke, p.width, p.dash,
                                    origins=frozenset({i})))
    chains = _chain(pieces, found.notes)
    chains = _dashes(chains, found.notes)
    chains = _bridge(chains, frame)
    for c in chains:
        b = c.box
        big = b[2] - b[0] >= 0.2 * frame.width or b[3] - b[1] >= 0.2 * frame.height
        (found.curves if big else found.others).append(c)
    return found


def _without_retrace(points: tuple[Point, ...]) -> tuple[Point, ...]:
    """A line whose pen went back over a part already drawn and on again from there, with
    that part once. Only where the way back runs along the line it leaves."""
    if all(b[0] >= a[0] - 0.05 for a, b in itertools.pairwise(points)):
        return points
    out: list[Point] = []
    for p in points:
        again = next((i for i in range(len(out) - 2, -1, -1) if math.dist(out[i], p) <= 0.05), None)
        if again is not None:
            loop, kept = out[again + 1:], out[:again + 1]
            if len(kept) > 1 and all(distance(tuple(kept), *q) <= 1.2 for q in loop):
                out = kept
                continue
        out.append(p)
    return tuple(out)


def _is_border(p: Path2D, frame: Frame) -> bool:
    """A line with corners that only runs along the frame's edges: the frame itself, or a
    piece of it with a tick."""
    def sides(q: Point) -> set[int]:
        return {k for k, e in enumerate(frame.box) if abs(q[k % 2] - e) <= 1.0}

    pairs = list(itertools.pairwise(p.points))
    return len(pairs) > 1 and p.box[3] - p.box[1] > 1 and all(
        sides(a) & sides(b) or math.dist(a, b) <= 5 for a, b in pairs) and any(
        sides(a) & sides(b) and math.dist(a, b) >= 0.5 * min(frame.width, frame.height)
        for a, b in pairs) and all(sides(q) or min(
            math.dist(q, r) for r in p.points if sides(r)) <= 5 for q in p.points
        if any(map(sides, p.points)))


def _is_straight_path(p: Path2D) -> bool:
    b = p.box
    return min(b[2] - b[0], b[3] - b[1]) <= 0.3 or p.closed


def _along_x(points: tuple[Point, ...]) -> tuple[Point, ...]:
    """Turned round so that it runs to larger x (upwards if it is vertical)."""
    a, b = points[0], points[-1]
    return points[::-1] if (a[0], -a[1]) > (b[0], -b[1]) else points


# --- chaining ---------------------------------------------------------------

def _merge(a: Curve, b: Curve, *, gap: bool = False) -> Curve:
    points = a.points + (b.points[1:] if a.points[-1] == b.points[0] else b.points)
    gaps = a.gaps + (((a.points[-1][0], b.points[0][0]),) if gap else ()) + b.gaps
    return replace(a, points=points, gaps=gaps, origins=a.origins | b.origins)


def _by_style(curves: list[Curve]) -> list[list[Curve]]:
    out: dict[tuple, list[Curve]] = {}
    for c in curves:
        out.setdefault(c.style, []).append(c)
    return [out[k] for k in sorted(out)]


def _chain(pieces: list[Curve], notes: list[str]) -> list[Curve]:
    """Strokes of one style joined where exactly one end meets exactly one start."""
    out: list[Curve] = []
    for group in _by_style(pieces):
        group.sort(key=lambda c: (c.points[0], c.points[-1], len(c.points)))
        starts: dict[tuple[int, int], list[int]] = {}
        for i, c in enumerate(group):
            starts.setdefault(_cell(c.points[0]), []).append(i)
        follows: dict[int, int] = {}
        taken: dict[int, int] = {}
        forks = 0
        for i, c in enumerate(group):
            near = [j for j in _near(starts, c.points[-1])
                    if j != i and math.dist(group[j].points[0], c.points[-1]) <= _TOUCH]
            if len(near) == 1 and near[0] not in taken:
                follows[i], taken[near[0]] = near[0], i
            elif near:
                forks += 1
                for j in near:
                    follows.pop(taken.pop(j, -1), None)
        if forks:
            notes.append(f"{forks} places where lines of {group[0].look} meet were left open: "
                         "which one goes on from which is not certain")
        out += [_run(group, i, follows) for i in range(len(group)) if i not in taken]
    return out


def _run(group: list[Curve], i: int, follows: dict[int, int]) -> Curve:
    parts, origins = [group[i].points], set(group[i].origins)
    while i in follows:
        i = follows[i]
        parts.append(group[i].points[1:] if group[i].points[0] == parts[-1][-1]
                     else group[i].points)
        origins |= group[i].origins
    return replace(group[i], points=tuple(itertools.chain(*parts)), origins=frozenset(origins))


def _cell(p: Point) -> tuple[int, int]:
    return round(p[0]), round(p[1])


def _near(cells: dict[tuple[int, int], list[int]], p: Point) -> list[int]:
    cx, cy = _cell(p)
    return [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in cells.get((cx + dx, cy + dy), ())]


def _heading(points: tuple[Point, ...], *, at_end: bool) -> Point:
    """The unit direction over the last (or first) few points of a line."""
    pts = points if at_end else points[::-1]
    end = pts[-1]
    back = next((p for p in reversed(pts) if math.dist(p, end) >= 1.5), pts[0])
    size = math.dist(back, end) or 1.0
    way = ((end[0] - back[0]) / size, (end[1] - back[1]) / size)
    return way if at_end else (-way[0], -way[1])


def turn(a: Curve, b: Curve) -> float:
    """The larger angle, in degrees, by which the line would turn into and out of the
    gap between two pieces."""
    p, q = a.points[-1], b.points[0]
    size = math.dist(p, q)
    if size < 0.2:
        return 0.0
    way = ((q[0] - p[0]) / size, (q[1] - p[1]) / size)
    return max(math.degrees(math.acos(max(-1.0, min(1.0, h[0] * way[0] + h[1] * way[1]))))
               for h in (_heading(a.points, at_end=True), _heading(b.points, at_end=False)))


def _dashes(chains: list[Curve], notes: list[str]) -> list[Curve]:
    """Dashes drawn one by one, strung together. Each goes on in the one next dash that
    lies ahead of it; two that would do leave the line cut there."""
    out: list[Curve] = []
    for group in _by_style(chains):
        short = [c for c in group if math.dist(c.points[0], c.points[-1]) <= DASH]
        if not 4 <= len(short) <= _MANY or any(c.dash for c in group):
            out += group
            continue
        short.sort(key=lambda c: c.points[0])
        out += [c for c in group if c not in short]
        follows: dict[int, int] = {}
        taken: set[int] = set()
        for i, c in enumerate(short):
            ahead = sorted((math.dist(c.points[-1], d.points[0]), j)
                           for j, d in enumerate(short) if j != i
                           and d.points[0][0] - c.points[-1][0] >= -0.05
                           and math.dist(c.points[-1], d.points[0]) <= DASH
                           and turn(c, d) <= 35)
            if not ahead:
                continue
            if len(ahead) > 1 and ahead[1][0] < 1.6 * ahead[0][0]:
                notes.append(f"dashes of {c.look} run too close together to be told apart")
            elif ahead[0][1] not in taken:
                follows[i] = ahead[0][1]
                taken.add(ahead[0][1])
        for i in range(len(short)):
            if i not in taken:
                run = _run(short, i, follows)
                out.append(replace(run, pieces=i in follows))
    notes[:] = list(dict.fromkeys(notes))
    return out


def _bridge(chains: list[Curve], frame: Frame) -> list[Curve]:
    """Pieces of one line that a label, a clip or the frame's edge cut apart.

    Two pieces belong together when one ends before the other begins and they come from
    one stroke, or when the gap is short and both point across it; and only while no
    third piece of their style would fit as well."""
    return [c for group in _by_style(chains) for c in _bridged(group, frame)]


def _bridged(group: list[Curve], frame: Frame) -> list[Curve]:
    left = sorted(group, key=lambda c: c.points[0])
    while len(left) <= 60:
        pairs = [(i, j) for i, a in enumerate(left) for j, b in enumerate(left)
                 if i != j and _fits_across(a, b, frame)]
        sure = next(((i, j) for i, j in pairs if sum(p[0] == i for p in pairs) == 1
                     == sum(p[1] == j for p in pairs)), None)
        if sure is None:
            break
        joined = _merge(left[sure[0]], left[sure[1]], gap=True)
        left = sorted([c for k, c in enumerate(left) if k not in sure] + [joined],
                      key=lambda c: c.points[0])
    return left


def _fits_across(a: Curve, b: Curve, frame: Frame) -> bool:
    gap = b.points[0][0] - a.points[-1][0]
    if gap < -0.05 or max(p[0] for p in a.points) > min(p[0] for p in b.points) + 0.05:
        return False
    if a.origins & b.origins:
        return True
    return gap <= 0.15 * frame.width and turn(a, b) <= 20
