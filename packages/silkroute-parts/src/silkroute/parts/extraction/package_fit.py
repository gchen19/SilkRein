"""Do the lands suit the body and the kind of package they are for (#573)?

A misreading that moves every lead alike leaves the pads consistent among themselves: the
rows of the narrow body around the wide one, a ball pitch twice as large, every number one
place further on. The body and the usual form of the package still show it. Each limit was
set on KiCad's stock footprints so that no more than one or two of them pass it.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from itertools import pairwise
from statistics import median

from silkroute.parts.extraction import families as fam_rules
from silkroute.parts.extraction.explicit_land import ball_axes
from silkroute.parts.extraction.exposed_pad import sort_lands
from silkroute.parts.extraction.lost_lead import empty_places
from silkroute.parts.extraction.models import FootprintExtraction, Pad
from silkroute.parts.extraction.pad_geometry import ROW_TOL_MM, rows, two_row_axis
from silkroute.parts.extraction.stray_leads import is_ball_grid

# How far a gull-wing land has to reach out from under the body, and how far from it any
# land may begin, mm. A land of a leadless package lies under its edge.
_MIN_REACH_MM = 0.3
_MAX_GAP_MM = {True: 2.0, False: 0.6}
# Their leads end under the body, or the lands are moved out for creepage.
_J_LEADS = re.compile(r"SO-?J|[JP]LCC|LCC|CLEARANCE")
_BALL_GRID = re.compile(r"BGA|CSP|WLP")
_SINGLE_ROW = re.compile(r"^(SIP|ZIP|TO-?(92|126|218|220F?|247|251|262|264|3P))")


def _numbers(leads: Sequence[Pad]) -> dict[int, Pad]:
    return {int(p.number): p for p in leads if p.number.strip().isdigit()}


def _row_gap(leads: list[Pad], axis: int, side: float) -> tuple[float, float]:
    """How far the lands of the outer rows on ``axis`` reach out of a body ``side`` wide,
    and how far from it they begin. Negative: under the body."""
    found = rows(leads, axis)
    ends = [(abs(p.position_mm[axis]), p.size_mm[axis] / 2)
            for row in (found[0], found[-1]) for p in row]
    return (max(at + half for at, half in ends) - side / 2,
            min(at - half for at, half in ends) - side / 2)


def rows_off_the_body(e: FootprintExtraction, fam: str,
                      box: tuple[float, float, float, float]) -> str | None:
    """What is wrong when the leads of the body ``box`` cannot stand on their lands."""
    sides, leads = fam_rules.sides(fam), list(sort_lands(e).leads)
    known = e.body_mm and e.body_mm.width and e.body_mm.length
    if (not sides or not known or len(leads) < 4 or any(p.drill_mm for p in leads)
            or _J_LEADS.search(fam) or is_ball_grid(leads)):
        return None
    across = two_row_axis(leads)
    body = (box[2] - box[0], box[3] - box[1])
    gull = fam_rules.has_leads(fam)
    for axis in (0, 1) if across is None else (across,):
        if across is None and len(rows(leads, axis)) < 3:
            return None
        reach, gap = _row_gap(leads, axis, body[axis])
        if gull and reach < _MIN_REACH_MM:
            narrow = min(body) if across is not None else body[axis]
            if _row_gap(leads, axis, narrow)[0] < _MIN_REACH_MM:
                return (f"the lands end {'under' if reach < 0 else 'at'} the edge of the "
                        f"{narrow:g} mm wide body, where no lead reaches them")
        elif gap > _MAX_GAP_MM[gull]:
            ends = [(p.position_mm[1 - axis], p.size_mm[1 - axis] / 2) for p in leads]
            row = max(at + half for at, half in ends) - min(at - half for at, half in ends)
            if (row <= min(body) + ROW_TOL_MM       # a TSOP-I has its rows at the short sides
                    and _row_gap(leads, axis, max(body))[1] <= _MAX_GAP_MM[gull]):
                continue
            return (f"the lands begin {gap:.2g} mm away from the {body[axis]:g} mm wide body, "
                    f"further than its leads reach")
    return None


def balls_off_the_body(e: FootprintExtraction) -> str | None:
    """What is wrong when a ball grid is larger than its package."""
    body = sorted((e.body_mm.width or 0, e.body_mm.length or 0)) if e.body_mm else [0]
    if not all(body):
        return None
    grid, leads = e.ball_grid, list(sort_lands(e).leads)
    if grid is not None and grid.pitch_mm:
        try:
            field = sorted((len(axis) - 1) * grid.pitch_mm for axis in ball_axes(e))
        except ValueError:              # said by the count of the balls
            return None
    elif is_ball_grid(leads):
        field = sorted(max(v) - min(v) for v in zip(*(p.position_mm for p in leads), strict=True))
    else:
        return None
    if all(f <= b for f, b in zip(field, body, strict=True)):
        return None
    return (f"the balls take {field[0]:.4g} x {field[1]:.4g} mm between their centres and the "
            f"body is {body[0]:g} x {body[1]:g} mm")


def _row_of_both(leads: list[Pad], a: Pad, b: Pad) -> list[float]:
    """Where the leads of the row that ``a`` and ``b`` share lie along it; empty when they
    are in two rows."""
    for axis in (0, 1):
        if abs(a.position_mm[axis] - b.position_mm[axis]) <= ROW_TOL_MM:
            row = [p.position_mm[1 - axis] for p in leads
                   if abs(p.position_mm[axis] - a.position_mm[axis]) <= ROW_TOL_MM]
            if len(row) >= 3:
                return row
    return []


def first_lead_inside(e: FootprintExtraction, fam: str) -> str | None:
    """What is wrong when pin 1 is not at the end of its row. Every number moved on by one
    still runs round the package in order."""
    leads = list(sort_lands(e).leads)
    at = _numbers(leads)
    if (not fam_rules.sides(fam) or _J_LEADS.search(fam) or len(at) < 6 or len(at) != len(leads)
            or not {1, 2} <= at.keys() or empty_places(leads)):
        return None
    if row := _row_of_both(leads, at[1], at[2]):
        ends = (min(row), max(row))
        axis = 0 if abs(at[1].position_mm[0] - at[2].position_mm[0]) <= ROW_TOL_MM else 1
        if min(abs(at[1].position_mm[1 - axis] - v) for v in ends) <= ROW_TOL_MM:
            return None
    elif (3 not in at or not _row_of_both(leads, at[2], at[3])
            or not _row_of_both(leads, at[1], at[max(at)])):
        return None         # a DHVQFN has only its first and last lead on the short side
    return ("pin 1 is not at the end of its row, as it is in this kind of package: were the "
            "numbers read one place further on?")


def single_row_order(e: FootprintExtraction, fam: str) -> str | None:
    """What is wrong when the leads of a package with one row do not count along it."""
    leads = list(sort_lands(e).leads)
    line = _SINGLE_ROW.match(fam) and next(
        (r[0] for a in (0, 1) if len(r := rows(leads, a)) == 1), None)
    if not line or len(line) < 3 or len(_numbers(leads)) != len(leads):
        return None
    order = [int(p.number) for p in line]
    if order in (sorted(order), sorted(order, reverse=True)):
        return None
    return (f"the leads of the row are numbered {', '.join(map(str, order[:12]))}: compare "
            f"the order with the drawing")


def gap_in_a_row(e: FootprintExtraction, fam: str) -> str | None:
    """What is wrong when a row has an empty place and the numbers run on over it: a lead
    was lost and the others were counted again."""
    leads = list(sort_lands(e).leads)
    at = _numbers(leads)
    if (not fam_rules.sides(fam) or (_BALL_GRID.search(fam) and is_ball_grid(leads))
            or fam_rules.family_pin_count(e.package_family) is not None
            or len(at) != len(leads) or len(at) < 6):
        return None
    steps = [(a, abs(p[0] - q[0]) + abs(p[1] - q[1])) for a, b in pairwise(sorted(at))
             if b == a + 1 for p, q in [(at[a].position_mm, at[b].position_mm)]
             if min(abs(p[0] - q[0]), abs(p[1] - q[1])) <= ROW_TOL_MM]
    if len(steps) < 4:
        return None
    pitch = median(s for _, s in steps)
    # A row's step to the row opposite is no gap: both ends of it are ends of rows.
    wide = [a for a, s in steps if round(s / pitch) in (2, 3)
            and abs(s / pitch - round(s / pitch)) * pitch <= ROW_TOL_MM
            and not _is_row_end(at, a)]
    if not wide:
        return None
    return (f"the row has an empty place between leads {wide[0]} and {wide[0] + 1}, and the "
            f"numbers run on over it: a lead that was missed, or one that the package leaves out")


def _is_row_end(at: dict[int, Pad], number: int) -> bool:
    """Whether the step from ``number`` to the next one leads to another row."""
    a, b = at[number].position_mm, at[number + 1].position_mm
    axis = 0 if abs(a[0] - b[0]) < abs(a[1] - b[1]) else 1      # the one they share
    return sum(abs(p.position_mm[axis] - a[axis]) <= ROW_TOL_MM for p in at.values()) < 3


def fit_doubts(e: FootprintExtraction, fam: str, box: tuple[float, float, float, float],
               ) -> list[tuple[str, str]]:
    """``(kind, what is wrong)`` for each of the above."""
    found = (("rows_off_body", rows_off_the_body(e, fam, box)),
             ("balls_off_body", balls_off_the_body(e)),
             ("first_lead", first_lead_inside(e, fam)),
             ("row_order", single_row_order(e, fam)),
             ("row_gap", gap_in_a_row(e, fam)))
    return [(kind, text) for kind, text in found if text]


__all__ = ["fit_doubts"]
