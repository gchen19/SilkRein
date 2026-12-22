"""One lead that stands off its row or off the pitch (#573).

A single misread coordinate changes no count, no name and no pitch: the other leads
still step as they should. So each lead is held against its neighbours by number, and
where it fits neither, against the lead opposite. A ball's name says its row and column,
so a grid is held against all of its balls.
"""
from __future__ import annotations

import math
import re
import string
from collections import Counter
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from statistics import median

from silkroute.parts.extraction.models import Pad
from silkroute.parts.extraction.pad_geometry import ROW_TOL_MM, Point
from silkroute.parts.footprints.parse import parse_kicad_mod

#: A lead may stand this far from its place, mm: the rounding of a drawing.
STRAY_MM = ROW_TOL_MM + 1e-6
_JEDEC_ROWS = "ABCDEFGHJKLMNPRTUVWY"
_BALL = re.compile(r"(\d?)([A-Z]{1,2})(\d{1,3})")


def _places(leads: Sequence[Pad]) -> dict[int, Point]:
    """``{number: place}`` of the leads with one land each."""
    count = Counter(p.number.strip() for p in leads)
    return {int(n): (p.position_mm[0], p.position_mm[1]) for p in leads
            if (n := p.number.strip()).isdigit() and count[n] == 1}


def _straight(a: Point, b: Point) -> float | None:
    """The distance between two places in one row or column, else None."""
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return max(dx, dy) if min(dx, dy) <= STRAY_MM else None


def _pitches(at: dict[int, Point], pitch: float | None) -> list[float]:
    """The pitch as it was read, and every step that two pairs of neighbours have: some
    packages have a second one on their other sides."""
    steps = Counter(round(s, 2) for n in at if n + 1 in at
                    and (s := _straight(at[n], at[n + 1])))
    return [*([pitch] if pitch else []), *(s for s, times in steps.items() if times > 1)]


def _loose(at: dict[int, Point], pitches: list[float]) -> set[int]:
    """The leads that stand a pitch from neither neighbour, or not between two that are
    two pitches apart."""
    def fits(a: int, b: int) -> bool:
        s = _straight(at[a], at[b])
        return s is not None and any(abs(s - p * k) <= STRAY_MM for p in pitches
                                     for k in {1, b - a})

    held: set[int] = set()
    for a, b in pairwise(sorted(at)):
        if fits(a, b):
            held |= {a, b}
    out = set(at) - held
    for n in out.copy():
        if n - 1 in at and n + 1 in at and fits(n - 1, n + 1):
            out.discard(n)
            out.add(-n)             # sure: its place is between them
    return out


def _opposed(at: dict[int, Point], centre: Point) -> set[int]:
    """The leads with another at their place turned or mirrored about ``centre``: a
    package may have single leads on two of its sides."""
    cx, cy = centre
    return {n for n, (x, y) in at.items() if any(
        m != n and min(math.dist(p, (cx + fx * (x - cx), cy + fy * (y - cy)))
                       for fx, fy in ((-1, -1), (1, -1), (-1, 1))) <= STRAY_MM
        for m, p in at.items())}


def stray_leads(leads: Sequence[Pad], pitch: float | None) -> list[str]:
    """The numbers of leads that stand off their row or off the pitch."""
    at = _places(leads)
    if len(at) < 4 or not (loose := _loose(at, _pitches(at, pitch))):
        return []
    xs, ys = zip(*at.values(), strict=True)
    # One lead out of place moves the middle of them all, but not the body's.
    centres = ((0.0, 0.0), ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2),
               (median(xs), median(ys)))
    opposed = max((_opposed(at, c) for c in centres), key=len)
    return [str(abs(n)) for n in sorted(loose, key=abs) if n < 0 or n not in opposed]


def is_ball_grid(pads: Sequence[Pad]) -> bool:
    """Whether the pads have the names of balls, B3 or AA12."""
    return len(pads) >= 4 and sum(
        _BALL.fullmatch(p.number.strip().upper()) is not None for p in pads) >= 0.8 * len(pads)


def _grids(pads: Sequence[Pad], letters: str) -> list[dict[tuple[int, int], Pad]]:
    """The balls by row and column, the rows counted in ``letters``. Balls named 1A3 are
    a second grid between those of the first."""
    out: dict[str, dict[tuple[int, int], Pad]] = {}
    for p in pads:
        m = _BALL.fullmatch(p.number.strip().upper())
        if m is None:
            continue
        if not set(m[2]) <= set(letters):
            return []
        row = 0
        for letter in m[2]:
            row = row * len(letters) + letters.index(letter) + 1
        out.setdefault(m[1], {})[row, int(m[3])] = p
    return list(out.values())


def _step(v: dict[tuple[int, int], float], way: int) -> float | None:
    """The usual step from one column (``way`` 1) or row (0) to the next."""
    order = sorted(v, key=lambda k: (k[1 - way], k[way]))
    steps = [(v[b] - v[a]) / (b[way] - a[way]) for a, b in pairwise(order)
             if a[1 - way] == b[1 - way]]
    return median(steps) if steps else None


def _off_grid(at: dict[tuple[int, int], Pad]) -> list[str]:
    """The balls off the grid that most of them stand on. Its origin and its steps are
    medians, so a few balls out of place do not move it."""
    off: set[tuple[int, int]] = set()
    for axis in (0, 1):
        v = {k: p.position_mm[axis] for k, p in at.items()}
        dc, dr = _step(v, 1), _step(v, 0)
        if dc is None or dr is None:
            return []
        rest = {(r, c): x - c * dc - r * dr for (r, c), x in v.items()}
        origin = median(rest.values())
        off |= {k for k, x in rest.items() if abs(x - origin) > STRAY_MM}
    return [p.number for k, p in at.items() if k in off]


def stray_balls(pads: Sequence[Pad]) -> list[str]:
    """The names of balls that stand off the grid their names say. JEDEC leaves out some
    row letters; a few makers do not."""
    found = [[n for grid in grids if len(grid) > 3 for n in _off_grid(grid)]
             for letters in (_JEDEC_ROWS, string.ascii_uppercase)
             if (grids := _grids(pads, letters))]
    return min(found, key=len, default=[])


def stand_so_in(reference: Path | str, detail: str) -> bool:
    """Whether the leads that ``detail``, the text of a ``stray_lead`` issue, names stand
    off in the footprint ``reference`` too: then the package is made like that."""
    named = re.search(r"(?:lead|ball)s? (.+?) stand", detail)
    pads = [Pad(number=p.number, position_mm=list(p.position_mm), size_mm=list(p.size_mm),
                shape="rect")
            for p in parse_kicad_mod(reference).pads if p.number]
    there = stray_balls(pads) if is_ball_grid(pads) else stray_leads(pads, None)
    return named is not None and set(named[1].split(", ")) - {"..."} <= set(there)


__all__ = ["STRAY_MM", "is_ball_grid", "stand_so_in", "stray_balls", "stray_leads"]
