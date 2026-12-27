"""Fiducial placement + pattern geometry (SR-760, epic SR-758).

Fiducials are the optical registration targets a pick-and-place line uses to
locate the board under its camera. Without them the machine has nothing to
align to and the assembly house either adds them for you (badly, on their own
panel) or refuses the job. Every board this repo emitted before SR-760 had zero.

This module is the **pure geometry** half: where the dots go and whether a set
of them is unambiguous. It owns no file format — ``pcb_writer`` emits the
footprints, ``board_spec`` validates a written board. Keeping it geometry-only
is what lets the same asymmetry math grade an auto-placed board and a
hand-authored one.

Three things matter and they are all about *orientation*:

* **Count.** Three globals is the floor. Two fix translation + rotation but
  cannot resolve scale/skew; one fixes nothing.
* **Non-degeneracy.** Three collinear dots leave rotation about their own axis
  undetermined — the camera sees the same line whichever way the board sits.
* **Asymmetry.** An *equilateral* triangle maps onto itself under a 120°
  rotation, so a board loaded a third-turn round looks correct to the vision
  system and every part goes on rotated. This is the failure the issue means by
  "symmetric placement (rotation ambiguity)", and it is the one that silently
  scraps a whole reel.

An *isosceles* triangle is a weaker case: it is invariant under a **mirror**,
not a rotation, and a board cannot be flipped in-plane on the line. We report
it at warning tier rather than error — it only bites a two-sided workflow that
can present the board either face up.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

# Two DIFFERENT tolerances, and conflating them is a bug worth naming.
#
# ``_SIDE_EQ_TOL`` is the CHECK: how near two side lengths must be before a
# vision system could genuinely confuse them. Placement cameras locate a dot to
# a few tens of microns, so "symmetric" means symmetric — 1%, not "roughly".
# A loose value here is actively wrong: on a 3-of-4-corner pattern the long leg
# of a plain rectangular board sits within 5% of the hypotenuse (74 mm vs
# 77.8 mm on an 80x30 board), so a 5% tolerance reports every ordinary wide
# board as mirror-ambiguous.
_SIDE_EQ_TOL = 0.01
# ``_PLACER_ASYM_MARGIN`` is the GENERATOR: how much clear separation the
# auto-placer builds in, so its own output is never near the check's edge.
_PLACER_ASYM_MARGIN = 0.10
# How far along its edge the third dot slides when the corners would otherwise
# form an isosceles right triangle. 0.35 of the leg puts ~5% between the two
# shortest sides — five times the check's tolerance.
_PLACER_SLIDE_FRAC = 0.35
# Height onto the longest side, as a fraction of that side. Below the error
# floor the triangle carries no usable rotation information; between the two
# it resolves rotation but poorly (a long thin strip of a board).
_COLLINEAR_ERROR_RATIO = 0.02
_COLLINEAR_WARN_RATIO = 0.10

# A part needs at least this many pads before its pad spacing is read as a
# fine "pitch". Without it every chip passive qualifies: an 0201's two pads sit
# ~0.66 mm apart centre-to-centre, which is numerically below a 0.5 mm
# threshold but is not what "fine-pitch part needing a local fiducial" means.
_FINE_PITCH_MIN_PADS = 8


@dataclass(frozen=True)
class FiducialSite:
    """One placed fiducial. ``kind`` is ``"global"`` or ``"local"``.

    ``owner`` names the fine-pitch part a local fiducial serves (``None`` for
    globals) so a report can say *which* part is covered.
    """
    at_mm: tuple[float, float]
    kind: str = "global"
    owner: str | None = None


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _tri_area(a, b, c) -> float:
    return abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2.0


def pattern_report(points: list[tuple[float, float]]) -> dict:
    """Grade a global-fiducial pattern for orientation ambiguity.

    Returns ``{count, shape, degenerate, ambiguous, mirror_ambiguous,
    sides_mm, height_ratio}``. ``shape`` is one of ``scalene`` /``isosceles``/
    ``equilateral``/``collinear``/``insufficient``.

    ``ambiguous`` is the hard verdict (a rotation maps the pattern onto
    itself, or it is degenerate); ``mirror_ambiguous`` is the soft one.

    With more than three points the three that are **furthest apart** are
    graded: those are the ones a vision system picks as its reference triple,
    and adding a fourth dot must not launder an ambiguous outer triangle.
    """
    n = len(points)
    if n < 3:
        return {
            "count": n, "shape": "insufficient", "degenerate": True,
            "ambiguous": True, "mirror_ambiguous": False,
            "sides_mm": [], "height_ratio": 0.0,
        }

    # Widest triple = the one maximising perimeter.
    best: tuple[float, tuple] | None = None
    for i in range(n):
        for j in range(i + 1, n):
            for k in range(j + 1, n):
                tri = (points[i], points[j], points[k])
                per = (_dist(tri[0], tri[1]) + _dist(tri[1], tri[2])
                       + _dist(tri[0], tri[2]))
                if best is None or per > best[0]:
                    best = (per, tri)
    assert best is not None
    a, b, c = best[1]

    sides = sorted([_dist(a, b), _dist(b, c), _dist(a, c)])
    longest = sides[-1]
    if longest <= 0.0:
        return {
            "count": n, "shape": "collinear", "degenerate": True,
            "ambiguous": True, "mirror_ambiguous": False,
            "sides_mm": [round(s, 4) for s in sides], "height_ratio": 0.0,
        }

    # Height onto the longest side — the flatness measure.
    height_ratio = (2.0 * _tri_area(a, b, c) / longest) / longest

    def _eq(x: float, y: float) -> bool:
        return abs(x - y) <= _SIDE_EQ_TOL * max(x, y, 1e-9)

    eq_pairs = sum(
        1 for (x, y) in ((sides[0], sides[1]), (sides[1], sides[2]),
                         (sides[0], sides[2])) if _eq(x, y)
    )
    if height_ratio < _COLLINEAR_ERROR_RATIO:
        shape = "collinear"
    elif eq_pairs >= 2:
        # >=2 rather than 3: tolerance chains, so d0≈d1 and d1≈d2 without
        # d0≈d2 is still near-equilateral and still rotationally ambiguous.
        shape = "equilateral"
    elif eq_pairs >= 1:
        shape = "isosceles"
    else:
        shape = "scalene"

    return {
        "count": n,
        "shape": shape,
        "degenerate": shape == "collinear",
        # Equilateral is invariant under a 120° rotation; collinear carries no
        # rotation information at all. Both are hard failures.
        "ambiguous": shape in ("collinear", "equilateral"),
        # Isosceles is mirror-invariant only — soft.
        "mirror_ambiguous": shape == "isosceles",
        "sides_mm": [round(s, 4) for s in sides],
        "height_ratio": round(height_ratio, 4),
        "weak_triangle": (shape != "collinear"
                          and height_ratio < _COLLINEAR_WARN_RATIO),
    }


def _rect_blocks(pt: tuple[float, float], radius: float,
                 obstacles: Iterable[tuple[float, float, float, float]]) -> bool:
    """True when a disc of ``radius`` at ``pt`` touches any obstacle AABB."""
    x, y = pt
    for (x0, y0, x1, y1) in obstacles:
        # Closest point on the rect to the centre.
        cx = min(max(x, x0), x1)
        cy = min(max(y, y0), y1)
        if math.hypot(x - cx, y - cy) < radius:
            return True
    return False


def auto_place_global_fiducials(
    edge_rect: tuple[float, float, float, float],
    *,
    edge_margin_mm: float,
    keepout_radius_mm: float,
    obstacles: list[tuple[float, float, float, float]] | None = None,
) -> tuple[list[FiducialSite], list[str]]:
    """Three global fiducials inside ``edge_rect``, asymmetric by construction.

    ``edge_rect`` is the **board edge** AABB (margin already applied by the
    caller — see the ``eff_margin`` arithmetic in ``pcb_writer``). Dots land
    ``edge_margin_mm`` in from the edge at three of the four corners; omitting
    one corner is what makes the pattern unambiguous under rotation.

    A square-ish board would make those three an isosceles right triangle
    (mirror-ambiguous), so the third dot is slid along its edge until the
    triangle is scalene. Returns ``(sites, warnings)``; a corner that cannot be
    cleared of ``obstacles`` is kept and **named in a warning** rather than
    dropped — a missing fiducial must never be silent.
    """
    x0, y0, x1, y1 = edge_rect
    m = edge_margin_mm
    w, h = (x1 - x0), (y1 - y0)
    warnings: list[str] = []

    if w <= 2 * m or h <= 2 * m:
        warnings.append(
            f"board {w:.2f} x {h:.2f} mm is too small for a {m:g} mm fiducial "
            f"edge margin — no global fiducials placed")
        return [], warnings

    leg_x, leg_y = w - 2 * m, h - 2 * m
    # Top-left, top-right, bottom-right (bottom-left deliberately empty).
    tl = (x0 + m, y0 + m)
    tr = (x1 - m, y0 + m)
    br = (x1 - m, y1 - m)

    # Square-ish ⇒ isosceles right triangle. Slide the third dot inboard along
    # the bottom edge so the three side lengths are mutually distinct. Judged
    # at the generator's wider margin, not the check's tolerance, so the result
    # lands comfortably clear of the "symmetric" verdict rather than on its edge.
    if abs(leg_x - leg_y) <= _PLACER_ASYM_MARGIN * max(leg_x, leg_y):
        br = (x1 - m - _PLACER_SLIDE_FRAC * leg_x, y1 - m)

    sites = [tl, tr, br]
    obstacles = obstacles or []
    placed: list[FiducialSite] = []
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    for idx, pt in enumerate(sites):
        final = pt
        if _rect_blocks(pt, keepout_radius_mm, obstacles):
            # Walk toward the board centre; the corner region is the only place
            # a global fiducial belongs, so the search is short and bounded.
            step = 0.5
            ux, uy = cx - pt[0], cy - pt[1]
            norm = math.hypot(ux, uy) or 1.0
            ux, uy = ux / norm, uy / norm
            cleared = False
            for n_step in range(1, 21):
                cand = (pt[0] + ux * step * n_step, pt[1] + uy * step * n_step)
                if not _rect_blocks(cand, keepout_radius_mm, obstacles):
                    final, cleared = cand, True
                    break
            if not cleared:
                warnings.append(
                    f"global fiducial {idx + 1} at "
                    f"({pt[0]:.2f}, {pt[1]:.2f}) mm could not be cleared of "
                    f"copper/courtyard within 10 mm — placed anyway, review it")
        placed.append(FiducialSite(
            at_mm=(round(final[0], 4), round(final[1], 4)), kind="global"))
    return placed, warnings


def min_pad_pitch(pad_centers: list[tuple[float, float]]) -> float | None:
    """Smallest centre-to-centre distance among a footprint's pads, in mm.

    A conservative proxy for pitch: on a QFN/QFP the closest pair is always two
    neighbours on the same side, which is the pitch. It can only *understate*
    pitch (a corner pair on perpendicular sides could be nearer), which makes
    fine-pitch detection eager rather than blind — the safe direction for a
    check whose miss means an unplaceable board.
    """
    n = len(pad_centers)
    if n < 2:
        return None
    best = math.inf
    for i in range(n):
        for j in range(i + 1, n):
            d = _dist(pad_centers[i], pad_centers[j])
            best = min(best, d)
    return best if best < math.inf else None


def is_fine_pitch(pad_centers: list[tuple[float, float]],
                  threshold_mm: float) -> bool:
    """Whether a part is fine-pitch enough to want a local fiducial.

    Requires both a pitch at or below ``threshold_mm`` **and** at least
    :data:`_FINE_PITCH_MIN_PADS` pads, so chip passives — whose two pads are
    close together but which no line needs help placing — never qualify.
    """
    if len(pad_centers) < _FINE_PITCH_MIN_PADS:
        return False
    pitch = min_pad_pitch(pad_centers)
    return pitch is not None and pitch <= threshold_mm + 1e-9


def place_local_fiducial(
    courtyard_rect: tuple[float, float, float, float],
    *,
    edge_rect: tuple[float, float, float, float],
    gap_mm: float,
    keepout_radius_mm: float,
    obstacles: list[tuple[float, float, float, float]] | None = None,
    fits: Callable[[tuple[float, float]], bool] | None = None,
) -> tuple[float, float] | None:
    """A local fiducial just outside a fine-pitch part's courtyard.

    Tries the four diagonal corners in turn, ``gap_mm`` clear of the courtyard,
    and returns the first that is inside the board and clear of ``obstacles``.
    ``fits`` is the board's own test, for an outline that is not its bounding box.
    ``None`` when every corner is blocked — the caller reports that rather than
    forcing a dot into copper.
    """
    x0, y0, x1, y1 = courtyard_rect
    bx0, by0, bx1, by1 = edge_rect
    obstacles = obstacles or []
    for cand in ((x0 - gap_mm, y0 - gap_mm), (x1 + gap_mm, y0 - gap_mm),
                 (x1 + gap_mm, y1 + gap_mm), (x0 - gap_mm, y1 + gap_mm)):
        if not (bx0 + keepout_radius_mm <= cand[0] <= bx1 - keepout_radius_mm
                and by0 + keepout_radius_mm <= cand[1] <= by1 - keepout_radius_mm):
            continue
        if _rect_blocks(cand, keepout_radius_mm, obstacles):
            continue
        if fits is not None and not fits(cand):
            continue
        return (round(cand[0], 4), round(cand[1], 4))
    return None


def nearest_distance(pt: tuple[float, float],
                     others: Iterable[tuple[float, float]]) -> float | None:
    """Distance from ``pt`` to the nearest of ``others`` (``None`` if empty)."""
    ds = [_dist(pt, o) for o in others]
    return min(ds) if ds else None
