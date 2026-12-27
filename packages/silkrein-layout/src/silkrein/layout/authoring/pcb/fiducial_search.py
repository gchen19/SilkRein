"""Where a board that is not a plain rectangle takes its global fiducials (#901).

A rectangle takes them at three of its corners
(:func:`~silkrein.core.authoring.pcb.fiducials.auto_place_global_fiducials`). The
corners of an L-shaped or a slanted outline's bounding box may have no laminate, and
KiCad's DRC says nothing about a footprint out there. So on such a board every site is
tested against the outline as it is drawn, and where a corner fails the test the three
sites are searched for: the triangle with the largest area, which is both far apart and
far from a line.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import replace
from itertools import combinations, pairwise

from silkrein.core.authoring.pcb import fiducials as _fid

from .board_shape import edge_keep, is_shaped

Pt = tuple[float, float]
Rect = tuple[float, float, float, float]

#: The search grid: this fine, or as coarse as it takes to stay under the point count.
_GRID_MM, _GRID_POINTS = 0.5, 4000
#: Grid points kept for the triangle search: the outermost ones, then the most spread out.
_DIRECTIONS, _SPREAD = 32, 28
#: How different two sides must be for the search to prefer the triangle: well over the
#: 1% at which the pattern check calls them equal.
_ASYMMETRY = 0.05
#: On a narrow strip three points off one line sit close together. Two at its ends
#: locate the board better than three that reach less than this much of its length.
_MIN_REACH = 0.5
_REFINE_TO_MM = 0.01
_BOX_SLOP_MM = 1e-6


def place_globals(board, edge_rect: Rect, obstacles: list[Rect], *, edge_margin_mm: float,
                  keepout_radius_mm: float) -> tuple[list, list[str]]:
    """``(sites, warnings)``: up to three global fiducials, none of them off the board.

    ``obstacles`` are what a fiducial must not touch, beside the outline and the cutouts.
    A plain rectangle is not searched: it gets its corners."""
    def corners(blocked: list[Rect]):
        return _fid.auto_place_global_fiducials(
            edge_rect, edge_margin_mm=edge_margin_mm, keepout_radius_mm=keepout_radius_mm,
            obstacles=blocked)

    # on another outline the corners as they are: what is free may be another corner
    sites, warnings = corners([] if (shaped := is_shaped(board)) else obstacles)
    if not shaped and not getattr(board, "cutouts", None):
        return sites, warnings
    on_board = site_test(board, edge_rect, edge_margin_mm, keepout_radius_mm)

    def fits(pt: Pt) -> bool:
        return on_board(pt) and not _fid._rect_blocks(pt, keepout_radius_mm, obstacles)

    if sites and not warnings and all(fits(s.at_mm) for s in sites):
        return sites, warnings
    points = _search(edge_rect, edge_margin_mm, keepout_radius_mm, fits)
    warnings = []
    if len(points) < 3:
        warnings.append(
            f"{len(points) or 'no'} global fiducial{'' if len(points) == 1 else 's'} placed, "
            f"not 3: the board has no room for more that are {edge_margin_mm:g} mm inside its "
            f"edge, clear of its parts, holes and cutouts, and not in one line")
    return [_fid.FiducialSite(at_mm=p) for p in points], warnings


def site_test(board, edge_rect: Rect, edge_mm: float, cutout_mm: float,
              ) -> Callable[[Pt], bool]:
    """``fits(pt)``: is ``pt`` on the board, ``edge_mm`` from its outline and
    ``cutout_mm`` from its cutouts? The fab's distance is from the edge the machine
    clamps; round a cutout a fiducial needs its own clear ring."""
    x0, y0, x1, y1 = edge_rect
    inset = edge_mm - _BOX_SLOP_MM
    in_outline = in_cutouts = None
    if board is not None:
        in_outline = edge_keep(replace(board, cutouts=[]), edge_mm)
        in_cutouts = edge_keep(board, min(cutout_mm, edge_mm))

    def fits(pt: Pt) -> bool:
        x, y = pt
        if not (x0 + inset <= x <= x1 - inset and y0 + inset <= y <= y1 - inset):
            return False
        return board is None or (in_outline(x, y) and in_cutouts(x, y))

    return fits


# --- the search --------------------------------------------------------------------

def _search(rect: Rect, margin: float, radius: float, fits: Callable[[Pt], bool]) -> list[Pt]:
    """Three points of the board, or the two or one there is room for. Deterministic."""
    xs, ys, step = _axes(rect, margin)
    free = [p for y in ys for x in xs if fits(p := (round(x, 4), round(y, 4)))]
    if not free:
        return []
    apart = 2.0 * radius
    few = _spread(free)
    best = max((t for t in combinations(few, 3) if _worth(t, apart) is not None),
               key=lambda t: _worth(t, apart), default=None)
    pair = max(combinations(few, 2), key=lambda p: math.dist(*p), default=None)
    if best is None or _reach(best) < _MIN_REACH * math.dist(*pair):
        return list(pair) if pair and math.dist(*pair) >= apart else few[:1]
    return sorted(_refine(best, step, apart, fits), key=lambda p: (p[1], p[0]))


def _axes(rect: Rect, margin: float) -> tuple[list[float], list[float], float]:
    x0, y0, x1, y1 = rect[0] + margin, rect[1] + margin, rect[2] - margin, rect[3] - margin
    w, h = x1 - x0, y1 - y0
    if w < 0 or h < 0:
        return [], [], _GRID_MM
    step = max(_GRID_MM, math.sqrt(w * h / _GRID_POINTS), (w + h) / _GRID_POINTS)

    def axis(a: float, length: float) -> list[float]:
        n = max(1, math.ceil(length / step))
        return [a + length * i / n for i in range(n + 1)] if length > 0 else [a]

    return axis(x0, w), axis(y0, h), step


def _spread(points: list[Pt]) -> list[Pt]:
    """The outermost of ``points`` in every direction, then those furthest from the ones
    already taken."""
    turns = [2.0 * math.pi * k / _DIRECTIONS for k in range(_DIRECTIONS)]
    out = list(dict.fromkeys(
        max(points, key=lambda p: p[0] * c + p[1] * s)
        for c, s in ((math.cos(a), math.sin(a)) for a in turns)))
    gap = [min(math.dist(p, q) for q in out) for p in points]
    for _ in range(_SPREAD):
        i = max(range(len(points)), key=gap.__getitem__)
        if gap[i] <= 0.0:
            break
        out.append(points[i])
        gap = [min(g, math.dist(p, points[i])) for g, p in zip(gap, points, strict=True)]
    return out


def _worth(points, apart: float) -> tuple[int, float] | None:
    """``(is it asymmetric, its area)``, larger is better; ``None`` for three points on a
    line, too near each other, or alike under a rotation."""
    a, b, c = points
    sides = sorted((math.dist(a, b), math.dist(b, c), math.dist(a, c)))
    if sides[0] < apart:
        return None
    if _fid.pattern_report(list(points))["ambiguous"]:
        return None
    scalene = all(q - p > _ASYMMETRY * q for p, q in pairwise(sides))
    return int(scalene), round(_fid._tri_area(a, b, c), 6)


def _reach(points) -> float:
    return max(math.dist(p, q) for p, q in combinations(points, 2))


def _refine(points, step: float, apart: float, fits: Callable[[Pt], bool]) -> list[Pt]:
    """``points`` moved off the grid, each up to the edge, while that adds area."""
    now, best = list(points), _worth(points, apart)
    while step >= _REFINE_TO_MM:
        moved = False
        for i in range(3):
            x, y = now[i]
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)):
                p = (round(x + dx * step, 4), round(y + dy * step, 4))
                trial = [*now[:i], p, *now[i + 1:]]
                worth = _worth(trial, apart)
                if worth is not None and worth > best and fits(p):
                    now, best, moved = trial, worth, True
        if not moved:
            step /= 2.0
    return now
