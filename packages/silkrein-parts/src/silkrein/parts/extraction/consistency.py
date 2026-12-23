"""Does an extraction agree with itself, and the built footprint with it (#573)?

A misread drawing is usually wrong in one place, and the other fields say so: the
pads step 1.27 mm where ``pitch_mm`` says 0.65, 15 pads carry a 16-pin name, one
number is still in mils. :func:`check_extraction_consistency` compares the fields;
:func:`compare_built_to_extraction` compares the copper in a written ``.kicad_mod``
with ``pads[]``.

An ``error`` means the extraction cannot be right and stops the build, so each is
tuned to raise none on KiCad's stock footprints; what a few real parts also do is
a ``warning``.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from itertools import pairwise
from pathlib import Path
from statistics import median

from silkrein.parts.extraction import families as fam_rules
from silkrein.parts.extraction.explicit_land import body_box
from silkrein.parts.extraction.exposed_pad import (
    cut_lead,
    exposed_pad_number,
    is_exposed_label,
    is_mount_label,
    lands_between,
    sort_lands,
)
from silkrein.parts.extraction.families import (
    family_pin_count,
    is_tab_family,
    is_tht_family,
    says_exposed_pad,
)
from silkrein.parts.extraction.joined_leads import is_joined_package, span_members
from silkrein.parts.extraction.lost_lead import empty_places
from silkrein.parts.extraction.models import FootprintExtraction, Pad
from silkrein.parts.extraction.package_fit import fit_doubts
from silkrein.parts.extraction.pad_geometry import (
    ROW_TOL_MM,
    SAME_POINT_MM,
    ball_hand,
    exchanged,
    median_area,
    out_of_order,
    overlapping_pads,
    pad_area,
    pad_gap,
    pads_extent,
    ring,
    rows,
    runs_round,
    turn_point,
    two_row_axis,
    winding,
)
from silkrein.parts.extraction.pad_set import (
    Prepared,
    classify,
    complete_from_row,
    missing_leads,
    prepare_pads,
)
from silkrein.parts.extraction.stray_leads import is_ball_grid, stray_balls, stray_leads

# Lead pitches packages are made with, mm. 1.25 and 2.5 are here: metric parts have them.
_PITCHES = (0.3, 0.35, 0.4, 0.45, 0.5, 0.55, 0.6, 0.625, 0.635, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9,
            0.95, 1.0, 1.1, 1.2, 1.25, 1.27, 1.3, 1.4, 1.5, 1.6, 1.7, 1.778, 1.8, 1.9, 1.905, 2.0,
            2.2, 2.28, 2.286, 2.29, 2.3, 2.5, 2.54, 3.0, 3.81, 4.57, 5.08, 5.45)
# "DIP-4 (SMD)": an optocoupler with its leads bent out.
_SURFACE_MOUNT = re.compile(r"\bSM[DT]\b|GULL|SURFACE")
#: No exposed pad is narrower than this, mm: the size is in inches.
MIN_EXPOSED_MM = 0.2
#: A built pad may differ from its extraction by this much, mm.
BUILT_TOL_MM = 0.011


@dataclass(frozen=True)
class Issue:
    """One contradiction. ``severity`` is ``"error"`` or ``"warning"``."""
    kind: str
    severity: str
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


def _error(kind: str, detail: str) -> Issue:
    return Issue(kind, "error", detail)


def _warning(kind: str, detail: str) -> Issue:
    return Issue(kind, "warning", detail)


# --- counts -----------------------------------------------------------------


def _is_bga(fam: str) -> bool:
    return fam_rules.family_prefix(fam) in fam_rules.BGA_PREFIXES


def _family_count_issues(e: FootprintExtraction, fam: str, count: int,
                         joined: dict[str, str]) -> list[Issue]:
    """The name against ``count``, the pin count as it was read."""
    named = family_pin_count(e.package_family)
    if count == 1 and (fam in fam_rules.TWOPAD_FAMILIES | fam_rules.SOD_FAMILIES
                       | fam_rules.DO214_FAMILIES):
        return [_error("family_count", f"{e.package_family} has two ends, and only one land was "
                                       f"read")]
    if named is None or named in (count, e.pin_count):
        return []
    leads = sort_lands(e).leads
    numbers = [int(p.number) for p in leads if p.number.isdigit()]
    if is_tab_family(fam) and (
            count in (named + 1, len(numbers))      # TO-252-2 and its tab
            # SOT-223-4: the tab is the fourth. A cut lead leaves a name with an odd count.
            or (named % 2 == 0 and count == named - 1 == _highest(e.pads))):
        return []
    if count == named // 2 + 1 == len(set(numbers)) and is_joined_package(e.package_family):
        return []                       # the drain's leads are one land with the slug
    gone = [str(i) for i in range(1, named + 1) if i not in numbers] if count < named else []
    text = f"the package name {e.package_family!r} says {named} pins, pin_count is {count}"
    if 0 < len(gone) <= 4 and not joined:
        text += f" and pin {', '.join(gone)} has no land: a cut lead, or one that was missed"
    # A cut lead (SOIC-8 without pin 7), a counted exposed pad or tab, a drain that is
    # one land with the slug: all right.
    whole_sides = fam_rules.sides(fam) is None or count % 2 == 0
    counted = named - 1 == count and e.exposed_pad is not None and whole_sides
    cut = named > count and max(numbers, default=0) == named
    slug = [p for p in e.pads if p.number.strip() == str(named // 2 + 1)]
    joint = (count < named and (joined or max(map(pad_area, slug), default=0)
                                >= 3 * min(map(pad_area, leads), default=1e9))
             ) or (e.exposed_pad is not None and (count == named // 2 + 1 or (
                 count == named // 2 and is_joined_package(e.package_family))))
    soft = counted or cut or joint or is_tab_family(fam) or is_tht_family(fam)
    soft = soft or _counts_places(leads, named)
    return [(_warning if soft else _error)("family_count", text)]


def _highest(pads: Sequence[Pad]) -> int:
    return max((int(n) for p in pads if (n := p.number.strip()).isdigit()), default=0)


def _counts_places(leads: Sequence[Pad], named: int) -> bool:
    """Whether the name of a ball grid counts its places, taken or not: Fujitsu's WLP-15
    has 8 balls on 5 by 3 places."""
    balls = [m for p in leads if (m := re.fullmatch(r"([A-Z]+)(\d+)", p.number.strip().upper()))]
    return (len(balls) == len(leads) > 0
            and len({m[1] for m in balls}) * len({m[2] for m in balls}) == named)


def _pin_issues(e: FootprintExtraction, count: int, joined: dict[str, str]) -> list[Issue]:
    """``pins[]`` against ``pads[]``: a lead that only one of them has."""
    if not e.pins or not e.pads:
        return []

    def listed(numbers: list[str]) -> str:
        shown = sorted(set(numbers), key=lambda n: (len(n), n))
        return ", ".join(shown[:8]) + (", ..." if len(shown) > 8 else "")

    pins = {str(n) for p in e.pins for n in span_members(p.number) or [p.number.strip()]}
    pads = {p.number.strip() for p in e.pads if not is_mount_label(p.number)}
    out = []
    if lone := [n for n in pads - pins if n not in joined.values()]:
        out.append(_warning("pad_without_pin", f"pads without an entry in pins[]: {listed(lone)}"))
    cut = cut_lead(e, {int(p.number) for p in sort_lands(e).leads if p.number.isdigit()})
    known = {*pads, *joined, exposed_pad_number(e), str(cut)}
    bare = [p.number for p in e.pins
            if not span_members(p.number) and p.number.strip() not in known
            and p.function not in ("exposed_pad", "nc") and not is_mount_label(p.number)
            and not is_exposed_label(p.number)]
    if bare:
        # The name and the pin table have the lead, pads[] and pin_count do not.
        named = family_pin_count(e.package_family)
        lost = named is not None and count < named and not is_tab_family(e.package_family.strip())
        out.append((_error if lost else _warning)(
            "pin_without_pad", f"pins without a pad in pads[]: {listed(bare)}. Were these leads "
                               f"missed in the land pattern, or are they cut off?"))
    return out


def _lost_lead_issues(prepared: Prepared, issues: list[Issue]) -> list[Issue]:
    """Leads the numbers or the empty places between the pads miss, where nothing else
    says so: the count and the name may have followed the reading that lost them."""
    said = {n for i in issues if i.severity == "error" or i.kind in (
        "family_count", "pin_without_pad") for n in re.findall(r"\d+", i.detail)}
    gone = [str(n) for n in missing_leads(prepared) if str(n) not in said]
    if not gone or any(i.kind == "pad_count" for i in issues):
        return []
    text = (f"no land for lead {', '.join(gone[:8])}{', ...' if len(gone) > 8 else ''}: the other "
            f"leads leave a place for it. Was it missed in the land pattern, or is it cut off?")
    return [_warning("lost_lead", text)]


def _shared_number_issues(prepared: Prepared) -> list[Issue]:
    """An exposed pad under the number of a lead it does not touch: both get its net."""
    e = prepared.extraction
    ep, number = e.exposed_pad, exposed_pad_number(e)
    if ep is None or is_tab_family(e.package_family.strip()) or number in prepared.joined.values():
        return []
    body = Pad(number="", position_mm=ep.position_mm, size_mm=ep.size_mm, shape="rect")
    if not any(p.number == number and pad_gap(p, body) > ROW_TOL_MM for p in sort_lands(e).leads):
        return []
    return [_warning("exposed_pad_number", f"the exposed pad has the number of lead {number}, "
                                           f"which puts both on one net. Check in the datasheet "
                                           f"that they are connected")]


def _count_issues(e: FootprintExtraction, fam: str, status: str, reason: str, *, count: int,
                  joined: dict[str, str]) -> list[Issue]:
    out = [_error("pad_count", reason)] if status == "inconsistent" else []
    out += _family_count_issues(e, fam, count, joined)
    if (says_exposed_pad(e.package_family) and e.exposed_pad is None and e.pads
            and not sort_lands(e).exposed):
        out.append(_error("exposed_pad_missing",
                          f"the package name {e.package_family!r} promises an exposed pad, but "
                          f"none was extracted"))
    return out if status == "representative" else out + _pin_issues(e, count, joined)


def _grid_issues(e: FootprintExtraction) -> list[Issue]:
    from silkrein.parts.extraction.explicit_land import ball_count
    if e.ball_grid is None:
        return []
    try:
        balls = ball_count(e)
    except ValueError as exc:
        return [_error("ball_grid", str(exc))]
    if balls != e.pin_count:
        return [_error("ball_count",
                       f"ball_grid {e.ball_grid.rows} x {e.ball_grid.cols} without "
                       f"{len(e.ball_grid.depopulated_balls)} depopulated balls has {balls} balls, "
                       f"pin_count is {e.pin_count}")]
    return []


# --- pads -------------------------------------------------------------------


def _bad_sizes(e: FootprintExtraction) -> list[Issue]:
    out = []
    bad = [p.number for p in e.pads
           if not all(math.isfinite(v) and v > 0 for v in p.size_mm)
           or not all(map(math.isfinite, p.position_mm))]
    if bad:
        out.append(_error("pad_size", f"pads without a positive size: {', '.join(bad[:8])}"))
    ep = e.exposed_pad
    if ep and not all(math.isfinite(v) and v > 0
                      for v in (*ep.size_mm, 1 + abs(ep.position_mm[0]))):
        out.append(_error("pad_size", "the exposed pad has no positive size"))
    return out


def _drill_issues(e: FootprintExtraction, fam: str) -> list[Issue]:
    out = []
    ringless = [p.number for p in e.pads if p.drill_mm is not None and p.drill_mm >= min(p.size_mm)]
    if ringless:
        p = next(p for p in e.pads if p.number == ringless[0])
        size = f"{p.size_mm[0]:g} x {p.size_mm[1]:g} mm"
        out.append(_error("drill", f"pads {', '.join(ringless[:8])}: drill {p.drill_mm:g} mm "
                                   f"leaves no copper ring in a {size} pad"))
    undrilled = [p.number for p in sort_lands(e).leads if not p.drill_mm]
    if is_tht_family(fam) and undrilled and not _SURFACE_MOUNT.search(e.package_family.upper()):
        out.append(_error("drill", f"{fam} is a through-hole package, but pads "
                                   f"{', '.join(undrilled[:8])} have no drill size"))
    return out


def _is_usb_c_pair(a: str, b: str) -> bool:
    """GND and VBUS of a 16-pin USB-C receptacle: A1 and B12 are one land, as are A4
    and B9, A9 and B4, A12 and B1."""
    a, b = sorted((a.strip().upper(), b.strip().upper()))
    return (a, b) in {("A1", "B12"), ("A4", "B9"), ("A9", "B4"), ("A12", "B1")}


def _overlap_issues(e: FootprintExtraction) -> list[Issue]:
    stacked = [(a.number, b.number) for i, a in enumerate(e.pads) for b in e.pads[i + 1:]
               if a.number != b.number and math.dist(a.position_mm, b.position_mm) <= SAME_POINT_MM
               and not _is_usb_c_pair(a.number, b.number)]
    if stacked:
        pairs = ", ".join(f"{a}/{b}" for a, b in stacked[:5])
        return [_error("same_position", f"{len(stacked)} pairs of pads sit on one point: {pairs}")]
    out = []
    if hits := [h for h in overlapping_pads(e.pads)
                if not _is_usb_c_pair(h[0].number, h[1].number)]:
        a, b, depth = max(hits, key=lambda h: h[2])
        out.append(_error("pad_overlap",
                          f"{len(hits)} pairs of pads overlap, worst {a.number} and {b.number} by "
                          f"{depth:.3g} mm: positions, sizes or pitch are misread"))
    ep, number = e.exposed_pad, exposed_pad_number(e)
    if ep is not None and number is not None:
        land = Pad(number=number, position_mm=ep.position_mm, size_mm=ep.size_mm, shape="rect")
        hit = [p.number for p in e.pads
               if p.number != number and pad_gap(p, land) < -ROW_TOL_MM / 2]
        if hit:
            out.append(_error("exposed_pad_overlap",
                              f"the exposed pad {ep.size_mm[0]:g} x {ep.size_mm[1]:g} mm overlaps "
                              f"pads {', '.join(hit[:8])}"))
    return out


def row_steps(pads: list[Pad]) -> tuple[list[list[float]], int]:
    """Per row and column of pads: the distances between neighbours with
    consecutive numbers; and the length of the longest row. Rows of two count only
    when there is no longer one."""
    found = []
    for axis in (0, 1):
        for row in rows(pads, axis):
            if all(p.number.isdigit() for p in row):
                steps = [math.dist(a.position_mm, b.position_mm) for a, b in pairwise(row)
                         if abs(int(a.number) - int(b.number)) == 1]
                found.append((len(row), steps))
    longest = max((n for n, steps in found if steps), default=0)
    return [steps for n, steps in found if steps and n >= min(3, longest)], longest


def _pitch_issues(e: FootprintExtraction, fam: str) -> list[Issue]:
    pitch, out = e.pitch_mm, []
    if pitch is None:
        return out
    if not 0.2 <= pitch <= 12:
        return [_error("units", f"pitch_mm {pitch:g} is no lead pitch in millimetres "
                                f"(inch or mil value?)")]
    leads = sort_lands(e).leads
    per_row, longest = row_steps(list(leads))
    off = [steps for steps in per_row if not any(abs(s - pitch) <= 0.03 for s in steps)]
    if longest < 3 and (len(leads) == 2 or len(off) < len(per_row) or not fam_rules.sides(fam)):
        off = []            # two pads across the package are no pitch
    if off:
        usual = Counter(round(s, 2) for steps in off for s in steps).most_common(1)[0][0]
        # Some packages do have a second pitch on their other sides.
        sure = longest >= 3 and len(off) == len(per_row)
        out.append((_error if sure else _warning)(
            "pitch", f"pitch_mm is {pitch:g} but the pads{'' if sure else ' of some rows'} "
                     f"step {usual:g} mm"))
    if min(abs(pitch - s) for s in _PITCHES) > 0.012:
        out.append(_warning("odd_pitch", f"pitch {pitch:g} mm is not a usual lead pitch"))
    return out


def _small_exposed_pad(e: FootprintExtraction) -> list[Issue]:
    """An exposed pad left in inches. It carries the part's heat, so it is larger than
    a lead's land: so on every stock footprint that has one."""
    ep, leads = e.exposed_pad, sort_lands(e).leads
    if ep is None or not leads:
        return []
    w, h = ep.size_mm
    if min(w, h) >= MIN_EXPOSED_MM and w * h >= min(map(pad_area, leads)):
        return []
    return [_error("units", f"the exposed pad is {w:g} x {h:g} mm, smaller than a lead's land "
                            f"(inch value?)")]


def _unit_issues(e: FootprintExtraction, fam: str) -> list[Issue]:
    """One group of numbers in another unit than the rest."""
    x0, y0, x1, y1 = pads_extent(e.pads)
    narrow = min(min(p.size_mm) for p in e.pads)
    if narrow < 0.09:
        return [_error("units", f"the narrowest pad is {narrow:g} mm wide (inch value?)")]
    if ep := e.exposed_pad:                     # the tab of a TO-277 is most of its length
        x0, y0, x1, y1 = pads_extent([*e.pads, Pad(number="", position_mm=ep.position_mm,
                                                   size_mm=ep.size_mm, shape="rect")])
    b, big = e.body_mm, max(x1 - x0, y1 - y0)
    if big > 250:
        return [_error("units", f"the pads span {big:g} mm (mil value?)")]
    sides = [v for v in ((b.width, b.length) if b else ()) if v and v > 0]
    if len(sides) == 2 and len(e.pads) > 1:
        ratio = big / max(sides)
        if not 0.25 <= ratio <= 6:
            return [_error("units", f"the pads span {big:.3g} mm around a {max(sides):g} mm body: "
                                    f"one of the two is in another unit")]
        small = min(x1 - x0, y1 - y0) - min(sides)
        # A body may reach far beyond its balls, or beside one row of leads.
        one_row = any(len(rows(e.pads, a)) == 1 for a in (0, 1))
        if _is_bga(fam) or (is_tht_family(fam) and one_row):
            return []
        # A module's antenna end has no leads, so only its other side says anything.
        short = big - max(sides) < -3.0 and (fam_rules.sides(fam) is not None or small < -3.0)
        if short or big - max(sides) > 5.0 or small > 6.0 or _is_off_its_body(e, fam):
            return [_warning("extent", f"the pads span {x1 - x0:.2f} x {y1 - y0:.2f} mm, the body "
                                       f"is {sides[0]:g} x {sides[1]:g} mm")]
    return []


def _is_off_its_body(e: FootprintExtraction, fam: str) -> bool:
    """Whether the middles of leads on three or four sides lie well outside the body,
    whichever of its sides is taken as X. Two rows may be the gull wings of a package
    no rule knows."""
    leads = sort_lands(e).leads
    if (fam_rules.has_leads(fam) or is_tab_family(fam) or is_tht_family(fam)
            or any(p.drill_mm for p in leads) or any(len(rows(leads, a)) <= 2 for a in (0, 1))):
        return False
    _x0, _y0, x1, y1 = body_box(e, fam)[0]
    return any(abs(p.position_mm[0]) > x1 + 1.0 or abs(p.position_mm[1]) > y1 + 1.0
               for p in leads)


def _centre_issues(e: FootprintExtraction, fam: str) -> list[Issue]:
    """Pads are measured from the body centre, so a regular package's field is
    centred. (Power packages are not.)"""
    leads = list(sort_lands(e).leads)
    if (fam_rules.sides(fam) is None or len(leads) < 4
            or any(len(rows(leads, a)) == 1 for a in (0, 1))):     # its other side is the slug
        return []
    x0, y0, x1, y1 = pads_extent(leads)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    off = max(abs(cx), abs(cy))
    if off <= 0.05:
        return _stray_exposed_pad(e, leads)
    text = f"the pads are centred at ({cx:.2f}, {cy:.2f}) mm, not at the body centre"
    if off > 0.3 and _leaves_places_out(e, fam, leads, (cx, cy)):
        return [_warning("off_centre", f"{text}, as where a package has no leads at one end of "
                                       f"its rows. Check that end in the drawing")]
    return [(_error if off > 0.3 else _warning)("off_centre", text)]


def _leaves_places_out(e: FootprintExtraction, fam: str, leads: list[Pad],
                       centre: tuple[float, float]) -> bool:
    """Whether two rows are off the middle as places left out at one end put them: along
    the rows only, by whole half pitches, and still beside the body. High-side switches
    and gate drivers are built like that."""
    axis = two_row_axis(leads)
    steps = Counter(round(s, 3) for row in row_steps(leads)[0] for s in row)
    pitch = e.pitch_mm or max(steps, key=lambda s: steps[s], default=None)
    if axis is None or not pitch or abs(centre[axis]) > ROW_TOL_MM or not (
            e.body_mm and e.body_mm.width and e.body_mm.length):
        return False
    halves = 2 * abs(centre[1 - axis]) / pitch
    body, field = body_box(e, fam)[0], pads_extent(leads)
    return (abs(halves - round(halves)) * pitch / 2 <= ROW_TOL_MM
            and body[1 - axis] <= field[1 - axis] and field[3 - axis] <= body[3 - axis])


def _stray_exposed_pad(e: FootprintExtraction, leads: list[Pad]) -> list[Issue]:
    ep = e.exposed_pad
    if ep is None:
        return []
    x0, y0, x1, y1 = pads_extent(leads)
    (x, y), (w, h) = ep.position_mm, ep.size_mm
    # One longer than the lead rows is common; one that is also off centre is misplaced.
    beyond = [max(lo - (at - size / 2), at + size / 2 - hi) > 0.3
              and abs(at - (lo + hi) / 2) > 0.3
              for lo, hi, at, size in ((x0, x1, x, w), (y0, y1, y, h))]
    if not any(beyond):
        return []
    return [_warning("exposed_pad_outside", f"the exposed pad at ({x:.2f}, {y:.2f}) mm, {w:g} x "
                                            f"{h:g} mm, reaches out from between the leads")]


def _beside_the_tab(leads: list[Pad], tab: list[float]) -> list[Pad]:
    """The leads of a SOT-89-5, a row on either side of the tab; else none."""
    for axis in (0, 1):
        sides = [[p for p in leads if way * (p.position_mm[axis] - tab[axis]) > 0.5]
                 for way in (-1, 1)]
        if all(len(row) > 1 and max(p.position_mm[axis] for p in row)
               - min(p.position_mm[axis] for p in row) <= 0.5 for row in sides):
            return [*sides[0], *sides[1]]
    return []


def _tab_hand(e: FootprintExtraction) -> int:
    """-1 for a mirrored power package, else 1 or 0. Leads in one row have no
    winding; with the tab to their right, pin 1 is the upper one."""
    lands = [(p.position_mm, p.size_mm[0] * p.size_mm[1], p.number) for p in e.pads]
    if e.exposed_pad:
        size = e.exposed_pad.size_mm
        lands.append((e.exposed_pad.position_mm, size[0] * size[1], ""))
    tab = max(lands, key=lambda land: land[1])
    leads = sorted((int(n), at) for at, area, n in lands if n.isdigit() and area < tab[1])
    if len(leads) < 2:
        return 0
    if both := _beside_the_tab([p for p in e.pads if p.position_mm != tab[0]], tab[0]):
        return winding(both)
    (_, first), (_, last) = leads[0], leads[-1]
    mid = [(a + b) / 2 for a, b in zip(first, last, strict=True)]
    turn = ((tab[0][0] - mid[0]) * (last[1] - first[1])
            - (tab[0][1] - mid[1]) * (last[0] - first[0]))
    hand = (turn > 0.01) - (turn < -0.01)
    # The two anodes of a TO-277 are numbered the other way round.
    return -hand if e.package_family.strip().upper().startswith("TO-277") else hand


def _is_unnamed_package(e: FootprintExtraction, leads: list[Pad]) -> bool:
    """Whether a part whose family no rule knows is an IC package by its pads: soldered
    flat, no mounting lands, like sides with every place taken, and pins 1 and 2 side by
    side. Pins of connectors, relays and transformers may be numbered in any way."""
    if len(leads) < 6 or len(leads) % 2 or any(p.drill_mm for p in leads) or sort_lands(e).mounts:
        return False
    first = {p.number: p for p in leads if p.number in ("1", "2")}
    if len(first) < 2 or empty_places(leads) != set() or lands_between(leads, leads):
        return False
    beside = min(leads, key=lambda p: (p is first["1"],
                                       math.dist(p.position_mm, first["1"].position_mm)))
    along = [abs(a - b) for a, b in zip(beside.position_mm, first["1"].position_mm, strict=True)]
    return beside is first["2"] and min(along) <= ROW_TOL_MM   # not staggered, as a socket's


def _edge(leads: list[Pad]) -> list[Pad]:
    """The leads on the outline: a module may have more between them."""
    inner = {id(p) for p in lands_between(leads, leads)}
    return [p for p in leads if id(p) not in inner]


def _near_edge(leads: list[Pad]) -> list[Pad]:
    """The leads on the outline or within half a pitch of it, where one that was moved in
    is, and the others are when one was moved out."""
    if len(leads) < 2:
        return leads
    at = [p.position_mm for p in leads]
    near = 0.6 * median(min(math.dist(a, b) for b in at if b is not a) for a in at)
    sides = [(min(v), max(v)) for v in zip(*at, strict=True)]
    return [p for p in leads if any(v < low + near or v > high - near for v, (low, high)
                                    in zip(p.position_mm, sides, strict=True))]


def _runs_round(e: FootprintExtraction, leads: list[Pad]) -> int:
    """The way the numbers of a module or another part no rule knows run round it, 0 when
    they do not, or when it is a connector by its holes or its mounting lands."""
    edge = _edge(leads)                 # the land in the middle may have vias
    return 0 if any(p.drill_mm for p in edge) or sort_lands(e).mounts else runs_round(edge)


def _is_reversed(e: FootprintExtraction) -> bool:
    """SOT-143R: the name says that the pins run the other way round."""
    name = e.package_family.upper()
    return re.search(r"SOT-?\d+R(?![A-Z0-9])|CLOCKWISE|REVERSE", name) is not None


def _row_order_issues(leads: list[Pad]) -> list[Issue]:
    """Leads in one row, as those of a DPAK, count along it."""
    for axis in (0, 1):
        if len(leads) > 2 and len(rows(leads, axis)) == 1:
            order = [int(p.number) for p in rows(leads, axis)[0] if p.number.isdigit()]
            wrong = [f"{a}/{b}" for a, b in pairwise(order) if (b > a) != (order[-1] > order[0])]
            if wrong:
                return [_error("pin_order", f"the leads of the row are not numbered in order: "
                                            f"{', '.join(wrong[:6])}")]
    return []


def _strays(e: FootprintExtraction, fam: str) -> list[str]:
    """The leads or balls that stand off the row, the pitch or the grid of the others. A
    part no rule knows may have a lead or two of its own way, and is not asked about more."""
    lands = sort_lands(e)
    leads = list(lands.leads)
    if is_ball_grid(leads):
        found = stray_balls(leads)      # more are another way of naming, and no misreading
        return found if len(found) <= max(2, len(leads) // 4) else []
    usual = median_area(leads) if leads else 0      # a slug is no lead, whatever its number
    leads = [p for p in leads if pad_area(p) < 3 * usual]
    if fam_rules.sides(fam) or is_tab_family(fam):
        return stray_leads(leads, e.pitch_mm)
    # Lead 1 of a SOT-143 is wider and stands apart, and the four of a TO-50 make a cross.
    if len(leads) <= 4 or any(p.drill_mm for p in _edge(leads)):
        return []
    if fam_rules.is_known(fam):
        return stray_leads(leads, e.pitch_mm)
    if lands.mounts:
        return []
    found = stray_leads(_near_edge(leads), e.pitch_mm)
    return found if len(found) <= 2 else []


def _stray_issues(strays: list[str]) -> list[Issue]:
    if not strays:
        return []
    one = len(strays) == 1
    ball = not strays[0].isdigit()
    names = f"{', '.join(strays[:8])}{', ...' if len(strays) > 8 else ''}"
    return [_warning(
        "stray_lead", f"{'ball' if ball else 'lead'}{'' if one else 's'} {names} "
                      f"stand{'s' if one else ''} off the "
                      f"{'grid' if ball else 'row or the pitch'} of the others: compare "
                      f"{'its' if one else 'their'} position with the land pattern")]


def _order_issues(e: FootprintExtraction, fam: str, strays: list[str]) -> list[Issue]:
    """:func:`_misnumbered`, unless one lead that stands off its row is all that breaks the
    order: two numbers that are exchanged are always two leads."""
    found = _misnumbered(e, fam)
    if found and len(strays) == 1 and not _misnumbered(
            e.model_copy(update={"pads": [p for p in e.pads if p.number != strays[0]]}), fam):
        return []
    return found


def _misnumbered(e: FootprintExtraction, fam: str) -> list[Issue]:
    """Numbers that do not run round the package: 1 to 4 down one side of an SOIC-8 and
    5 to 8 down the other puts half of the pins on wrong nets, and has no winding."""
    leads = list(sort_lands(e).leads)
    if is_tab_family(fam) and (found := _row_order_issues(leads)):
        return found
    known = fam_rules.is_known(fam)
    if not known and not _is_unnamed_package(e, leads):
        pair = exchanged(_edge(leads)) if _runs_round(e, leads) else None
        return [_warning("pin_order", f"the pin numbers run round the part but for "
                                      f"{pair[0]} and {pair[1]}, which look exchanged")
                ] if pair else []
    order = ring(leads)
    wrong = out_of_order(order) if order else []
    if not wrong or (is_tht_family(fam) and fam_rules.is_coded(fam)):
        return []
    prefix = fam_rules.family_prefix(fam)
    sure = fam_rules.sides(fam) is not None and prefix not in ("LGA", "LCC")
    return [(_error if sure else _warning)(
        "pin_order", f"the pin numbers do not run round the package in order, as those of a "
                     f"{prefix if known else 'package'} do: pins {', '.join(wrong[:12])} are "
                     f"out of place")]


def _handedness_issues(e: FootprintExtraction, fam: str) -> list[Issue]:
    leads = list(sort_lands(e).leads)
    if ball_hand(leads) == -1:
        return [_warning("mirrored_balls",
                         "the ball names are a mirror image: from A1 the numbers must go right "
                         "where the letters go down, seen from the top. This is the ball side of "
                         "the drawing, or a grid named the other way round; compare the position "
                         "of A1 and A2 with the datasheet's top view")]
    # A staggered TO-220 zigzags, which has no direction.
    if (_is_bga(fam) or is_ball_grid(leads) or _is_reversed(e)
            or (is_tht_family(fam) and fam_rules.is_coded(fam))):
        return []
    if fam_rules.is_known(fam) or _is_unnamed_package(e, leads):
        hand = _tab_hand(e) if is_tab_family(fam) else winding(leads)
    else:
        hand = _runs_round(e, leads)
    if hand != -1:
        return []
    return [_warning("clockwise", "the pins run clockwise seen from the top; most packages run "
                                  "counter-clockwise, so check that the drawing is no bottom view")]


def _fit_issues(e: FootprintExtraction, fam: str) -> list[Issue]:
    box = body_box(e, fam)[0] if e.pads else (0.0, 0.0, 0.0, 0.0)
    return [_warning(kind, text) for kind, text in fit_doubts(e, fam, box)]


def _four_side_issues(e: FootprintExtraction, fam: str) -> list[Issue]:
    """A DFN or SON with a lead inside each of its four sides: it has two rows, so one of
    name and pads is misread. (One stock DFN, a 1 x 1 mm DFN-6, is really built so.)"""
    leads = sort_lands(e).leads
    if fam_rules.family_prefix(fam) not in fam_rules.DUAL_NO_LEAD_PREFIXES or len(leads) < 4:
        return []
    ends = [(min(v), max(v)) for v in zip(*(p.position_mm for p in leads), strict=True)]

    def has_lead(axis: int, at: float) -> bool:
        low, high = ends[1 - axis]
        return any(abs(p.position_mm[axis] - at) <= ROW_TOL_MM
                   and low + ROW_TOL_MM < p.position_mm[1 - axis] < high - ROW_TOL_MM
                   for p in leads)

    if not all(has_lead(axis, at) for axis in (0, 1) for at in ends[axis]):
        return []
    return [_warning("four_sides", f"the pads of this {e.package_family} sit on four sides, where "
                                   f"such a package has two rows: check name and pads")]


def _notes(prepared) -> list[Issue]:
    return [_warning(kind, text) for kind, text in prepared.notes]


def check_extraction_consistency(e: FootprintExtraction) -> list[Issue]:
    """Every contradiction inside ``e``; errors first."""
    fam = fam_rules.normalize_family(e.package_family)
    bad = _bad_sizes(e)
    if bad:
        return bad
    count, sides = e.pin_count, fam_rules.sides(fam)
    prepared = prepare_pads(e)
    e = prepared.extraction
    pads = classify(e, sides=sides)
    issues = _notes(prepared)
    if _is_bga(fam) and pads.status != "complete" and e.ball_grid is not None:
        pads = classify(e.model_copy(update={"pads": []}), sides=None)
    issues += _count_issues(e, fam, pads.status, pads.reason, count=count, joined=prepared.joined)
    if pads.status == "complete":
        issues += _lost_lead_issues(prepared, issues) + _shared_number_issues(prepared)
    if pads.status == "empty" or not e.pads:
        return _ranked(issues + _grid_issues(e) + _fit_issues(e, fam))
    issues += _drill_issues(e, fam) + (_small_exposed_pad(e) or _unit_issues(e, fam))
    issues += _pitch_issues(e, fam)
    issues += _overlap_issues(_continued(e, sides) if pads.status == "representative" else e)
    if pads.status == "complete":
        strays = _strays(e, fam)
        issues += _stray_issues(strays) + _centre_issues(e, fam)
        issues += _order_issues(e, fam, strays) + _handedness_issues(e, fam)
        issues += _fit_issues(e, fam) + _four_side_issues(e, fam)
    return _ranked(issues)


def _continued(e: FootprintExtraction, sides: int | None) -> FootprintExtraction:
    """``e`` with the sides that were not listed: they can collide as well."""
    try:
        return complete_from_row(e, sides=sides)
    except ValueError:                  # the builder reports it
        return e


def _ranked(issues: list[Issue]) -> list[Issue]:
    return sorted(issues, key=lambda i: i.severity != "error")


# --- built copper -----------------------------------------------------------

Site = tuple[float, float, float, float, float, float]      # x, y, w, h, drill x, drill y


def _expected(e: FootprintExtraction) -> tuple[dict[str, list[Site]], str | None, list[Issue]]:
    """What must be in the file, by pad number; the exposed pad's number; notes."""
    fam = fam_rules.normalize_family(e.package_family)
    prepared = prepare_pads(e)
    e, notes = prepared.extraction, _notes(prepared)
    sides = fam_rules.sides(fam)
    if classify(e, sides=sides).status == "representative":
        e = complete_from_row(e, sides=sides)
    out: dict[str, list[Site]] = defaultdict(list)
    for p in e.pads:
        drill = p.drill_mm or 0.0
        out[p.number.strip()].append((*p.position_mm, *p.size_mm, drill, drill))
    if not e.pads and e.ball_grid is not None:
        for number, x, y in _ball_sites(e):
            out[number].append((x, y, 0.0, 0.0, 0.0, 0.0))     # the grid gives no land size
    number = exposed_pad_number(e)
    if number is not None and e.exposed_pad is not None:
        out[number].append((*e.exposed_pad.position_mm, *e.exposed_pad.size_mm, 0.0, 0.0))
    for h in e.mechanical_holes:
        if h.plated:
            size = h.pad_size_mm or (0.0, 0.0)
            out[h.number].append((*h.position_mm, size[0], size[-1],
                                  h.drill_mm[0], h.drill_mm[-1]))
    return out, number, notes


def _ball_sites(e: FootprintExtraction) -> list[tuple[str, float, float]]:
    from silkrein.parts.extraction.explicit_land import ball_axes
    letters, cols = ball_axes(e)
    gone = {b.strip().upper() for b in e.ball_grid.depopulated_balls}
    p = e.ball_grid.pitch_mm
    return [(f"{r}{c}", (j - (len(cols) - 1) / 2) * p, (i - (len(letters) - 1) / 2) * p)
            for i, r in enumerate(letters) for j, c in enumerate(cols) if f"{r}{c}" not in gone]


def _built(mod_path: Path | str, ep_number: str | None) -> dict[str, list[Site]]:
    """The numbered front copper of a footprint file. Thermal vias and the back
    land carry the exposed pad's number and are part of it."""
    from silkrein.parts.footprints.parse import parse_kicad_mod
    out: dict[str, list[Site]] = defaultdict(list)
    for p in parse_kicad_mod(mod_path).pads:
        copper = {x for x in p.layers if x.endswith(".Cu")}
        if not copper or p.pad_type == "np_thru_hole":
            continue
        if p.number == ep_number and (p.drill_mm or "F.Cu" not in copper):
            continue
        drill = p.drill_slot_mm or (p.drill_mm or 0.0, p.drill_mm or 0.0)
        upright = round(p.rotation_deg) % 180 == 0
        out[p.number].append((*p.position_mm, *(p.size_mm if upright else p.size_mm[::-1]),
                              *(drill if upright else drill[::-1])))
    return out


def _turned_site(s: Site, degrees: int, *, mirror: bool) -> Site:
    x, y = turn_point((-s[0] if mirror else s[0], s[1]), degrees)
    if degrees % 180:
        return x, y, s[3], s[2], s[5], s[4]
    return (x, y, *s[2:])


def _same(a: Site, b: Site) -> bool:
    """``a`` is expected; a zero size means "not given"."""
    near = all(abs(p - q) <= BUILT_TOL_MM for p, q in zip(a[:2], b[:2], strict=True))
    size = all(p == 0.0 or abs(p - q) <= BUILT_TOL_MM for p, q in zip(a[2:4], b[2:4], strict=True))
    drill = all(abs(p - q) <= BUILT_TOL_MM for p, q in zip(a[4:], b[4:], strict=True))
    return near and size and drill


def _differences(want: dict[str, list[Site]], built: dict[str, list[Site]], degrees: int,
                 *, mirror: bool) -> list[str]:
    out = []
    for number in sorted(want.keys() | built.keys(), key=lambda n: (len(n), n)):
        left = list(built.get(number, ()))
        for site in want.get(number, ()):
            turned = _turned_site(site, degrees, mirror=mirror)
            hit = next((s for s in left if _same(turned, s)), None)
            if hit is not None:
                left.remove(hit)
            elif left:
                got = left.pop(0)
                out.append(f"pad {number}: extracted {_site_text(turned)}, built {_site_text(got)}")
            else:
                out.append(f"pad {number} at ({turned[0]:g}, {turned[1]:g}) is missing")
        out += [f"pad {number} at ({s[0]:g}, {s[1]:g}) was not extracted" for s in left]
    return out


def _site_text(s: Site) -> str:
    text = f"({s[0]:.3f}, {s[1]:.3f}) {s[2]:.3f} x {s[3]:.3f}"
    drill = f"{s[4]:g}" + (f" x {s[5]:g}" if s[4] != s[5] else "")
    return text + (f" drill {drill}" if s[4] else "")


def compare_built_to_extraction(mod_path: Path | str, e: FootprintExtraction) -> list[Issue]:
    """How the copper in ``mod_path`` differs from ``e``: position, size, number and
    drill of every pad.

    A turn by a multiple of 90 degrees is allowed; a mirror image is an error. A
    repair made on purpose (touching pads narrowed) is compared as repaired and
    listed as a warning."""
    want, ep_number, notes = _expected(e)
    built = _built(mod_path, ep_number)
    if not want:
        return [_warning("nothing_to_compare", "the extraction lists no pads to compare with")]
    diffs = min((_differences(want, built, k, mirror=False) for k in (0, 90, 180, 270)), key=len)
    if not diffs:
        return notes
    if any(not _differences(want, built, k, mirror=True) for k in (0, 90, 180, 270)):
        return [_error("mirrored", "the built footprint is the mirror image of the extracted pads"),
                *notes]
    shown = "; ".join(diffs[:4]) + (f" (and {len(diffs) - 4} more)" if len(diffs) > 4 else "")
    return [_error("copper_differs", f"the built copper is not the extracted one: {shown}"), *notes]


__all__ = ["Issue", "check_extraction_consistency", "compare_built_to_extraction", "row_steps"]
