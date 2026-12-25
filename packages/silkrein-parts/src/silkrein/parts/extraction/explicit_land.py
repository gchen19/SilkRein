"""Place exactly the pads an extraction lists (#573).

The parametric generators reduce ``pads[]`` to a pitch, a span and one pad size and
draw an idealised package from them; whatever is irregular was dropped without a
word, and a family without a generator was refused although every pad was known.
:func:`plan_land` turns a complete pad set to the usual pose (pin 1 at the top
left; a rotation, never a mirror) and :func:`build_land` places it with the exposed
pad, holes, keep-outs, body, silk and courtyard around it.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from typing import Any

from silkrein.parts.extraction import families as fam_rules
from silkrein.parts.extraction.body_pose import body_between_rows, row_axis
from silkrein.parts.extraction.exposed_pad import (
    exposed_pad_number,
    is_mount_label,
    sort_lands,
)
from silkrein.parts.extraction.families import is_tab_family, is_tht_family, polar_kind
from silkrein.parts.extraction.models import FootprintExtraction, Pad
from silkrein.parts.extraction.pad_geometry import (
    ROW_TOL_MM,
    Box,
    median_area,
    pad_area,
    pad_box,
    pads_extent,
    rows,
    turn_point,
    two_row_axis,
    winding,
)
from silkrein.parts.footprints.pin1_mark import marked_pad, polarity

#: Courtyard clearance of a ball grid (KLC F5.3); everything else gets 0.25 mm.
BGA_COURTYARD_MM = 1.0
COURTYARD_MM = 0.25
_PIN1 = ("1", "A1")
_POWER_TAB = re.compile(r"^(TO-?(252|263|268)|D\d?-?PAK|DDPAK|SOT-?223|TO-?261|SC-?73)")


@dataclass(frozen=True)
class Land:
    """A complete extraction in the pose it is placed in."""
    extraction: FootprintExtraction
    family: str
    turned: int                          # degrees, counter-clockwise
    body: Box
    marked: str | None                   # the pad with the polarity mark
    notes: tuple[tuple[str, str], ...]   # (issue kind, sentence)


# --- pose -------------------------------------------------------------------


def _pin1(pads: list[Pad]) -> Pad | None:
    return next((p for n in _PIN1 for p in pads if p.number == n), None)


def cathode_number(e: FootprintExtraction, fam: str) -> tuple[str | None, str | None]:
    """The pad of a two-lead part that gets the polarity mark, and what was assumed to
    find it: the cathode of a diode, the + end of a capacitor (:func:`marked_pad`).

    ``(None, None)`` for any other part."""
    numbers = [p.number for p in e.pads]
    if len(numbers) != 2 or numbers[0] == numbers[1]:
        return None, None
    names = _end_names(e)
    # normalizing drops what is in brackets, and the raw name may be a shorter one
    kind = polar_kind(e.package_family) or polar_kind(fam)
    marked = marked_pad(e.package_family, names) or marked_pad(fam, names)
    if marked is not None or kind not in ("diode", "capacitor"):
        return marked, None
    end = "cathode" if kind == "diode" else "+ end"
    first = next((n for n in numbers if n in _PIN1), numbers[0])
    said = [polarity(name, signs=True) or polarity(n, signs=True) for n, name in names.items()]
    why = ("both pins carry the same polarity" if any(said) else
           f"the reading does not say which pin is the {end}")
    return first, (f"{why}; the polarity mark is drawn at pad {first}, as KiCad numbers {kind}s. "
                   f"Check it against the datasheet: a part fitted to a wrong mark is reversed")


def _end_names(e: FootprintExtraction) -> dict[str, str | None]:
    """The pin name of every pad."""
    names = {p.number.strip(): p.name for p in e.pins}
    return {p.number: names.get(p.number.strip()) for p in e.pads}


def _unmarked(e: FootprintExtraction) -> str | None:
    """What to say of a two-pad part that names its ends, in a package that may hold a
    diode or a capacitor: the two are marked at opposite ends, so neither is drawn."""
    labels = [(name or n).strip() for n, name in _end_names(e).items()]
    ends = {polarity(label, signs=True): label for label in labels}
    # a lone "-" or A may mean anything, a lone Cathode does not
    clear = [n for end, n in ends.items() if end and (n == "+" or len(n) > 2)]
    if len(e.pads) != 2 or not ({"A", "K"} <= ends.keys() or clear):
        return None
    return (f"the pins are {' and '.join(labels)}, but no polarity mark is drawn: the package "
            f"{e.package_family!r} does not say whether this is a diode or a capacitor. Add the "
            f"mark the datasheet shows")


def _turned_pads(pads: list[Pad], degrees: int) -> list[Pad]:
    if not degrees:
        return pads
    return [p.model_copy(update={
        "position_mm": list(turn_point(p.position_mm, degrees)),
        "size_mm": list(reversed(p.size_mm)) if degrees % 180 else list(p.size_mm),
    }) for p in pads]


def _corner_ratio(p: Pad, extent: Box) -> tuple[float, float]:
    return (p.position_mm[0] / (max(abs(extent[0]), abs(extent[2])) or 1.0),
            p.position_mm[1] / (max(abs(extent[1]), abs(extent[3])) or 1.0))


def _tab_side(e: FootprintExtraction, fam: str) -> tuple[float, float] | None:
    """The way from the leads to the tab of a DPAK or the slug of a power SON, None for
    a part without either."""
    lands = [(p.number, p.position_mm, pad_area(p)) for p in e.pads if not is_mount_label(p.number)]
    if e.exposed_pad is not None:
        w, h = e.exposed_pad.size_mm
        lands.append((exposed_pad_number(e), e.exposed_pad.position_mm, w * h))
    number, at, area = max(lands, key=lambda land: land[2], default=(None, None, 0.0))
    leads = [p for p in e.pads if p.number != number and not is_mount_label(p.number)]
    if len(leads) < 2 or not any(len(rows(leads, a)) == 1 for a in (0, 1)):
        return None
    larger = 1.05 if is_tab_family(fam) else 3.0 if len(leads) >= 4 else None
    if larger is None or area < larger * max(map(pad_area, leads)):
        return None
    mid = [sum(p.position_mm[i] for p in leads) / len(leads) for i in (0, 1)]
    return at[0] - mid[0], at[1] - mid[1]


def _tab_turn(e: FootprintExtraction, fam: str) -> int | None:
    """Degrees to KiCad's pose of a part with a tab: the leads on the left, the tab on
    the right; a TO-277 has them above and below. None for a part without a tab."""
    way = _tab_side(e, fam)
    if way is None or is_tht_family(fam):
        return None
    axis = 1 if fam.startswith("TO-277") else 0
    for degrees in (0, 90, 180, 270):
        there = turn_point(way, degrees)
        if there[axis] > ROW_TOL_MM and there[axis] > abs(there[1 - axis]):
            return degrees
    return 0


def _pose_wanted(e: FootprintExtraction, fam: str,
                 first: str | None) -> Callable[[list[Pad]], bool] | None:
    """The test a well-posed list of leads passes, or None when they stay as given."""
    lands = sort_lands(e)
    pads = list(lands.leads)
    if lands.mounts and not fam_rules.is_known(fam):
        return None                 # a connector lies as its drawing has it
    if len(pads) == 2 and any(p.number == first for p in pads):
        return lambda ps: next(p for p in ps if p.number == first).position_mm[0] < -ROW_TOL_MM
    if _pin1(pads) is None:
        return None
    if is_tht_family(fam) and any(len(rows(pads, a)) == 1 for a in (0, 1)):
        return lambda ps: (len(rows(ps, 1)) == 1
                           and _pin1(ps).position_mm[0] <= min(p.position_mm[0] for p in ps))
    wanted = None
    if winding(pads) == 1:
        if two_row_axis(pads) is not None:
            wanted = _two_rows_upright if _numbered_along(pads, two_row_axis(pads)) else None
        elif len(pads) == 4 and all(len(rows(pads, a)) == 2 for a in (0, 1)):
            wanted = _pin1_top_left
        # Pin 1 in the middle of a side (PLCC) stays there.
        elif fam_rules.sides(fam) == 4 and min(
                map(abs, _corner_ratio(_pin1(pads), pads_extent(pads)))) >= 0.3:
            wanted = _pin1_left_top
    return wanted


def _pose(e: FootprintExtraction, fam: str, first: str | None) -> tuple[int, str]:
    """Degrees to turn ``e`` counter-clockwise into KiCad's pose, and what that does."""
    turn = _tab_turn(e, fam)
    if turn is not None:
        return turn, "the leads are opposite the tab as KiCad draws them"
    wanted, leads = _pose_wanted(e, fam, first), list(sort_lands(e).leads)
    if wanted is None:
        return 0, ""
    return (next((k for k in (0, 90, 180, 270) if wanted(_turned_pads(leads, k))), 0),
            f"pin {first or 1} is at the top left")


def _numbered_along(pads: list[Pad], axis: int) -> bool:
    """Pins 1 and 2 share a row; a header is numbered across its rows."""
    second = next((p for p in pads if p.number == "2"), None)
    return second is not None and abs(
        second.position_mm[axis] - _pin1(pads).position_mm[axis]) <= ROW_TOL_MM


def _pin1_top_left(pads: list[Pad]) -> bool:
    return all(v < 0 for v in _pin1(pads).position_mm)


def _two_rows_upright(pads: list[Pad]) -> bool:
    return two_row_axis(pads) == 0 and _pin1_top_left(pads)


def _pin1_left_top(pads: list[Pad]) -> bool:
    """Pin 1 on the left side of a quad, at its upper end."""
    u, v = _corner_ratio(_pin1(pads), pads_extent(pads))
    return u < 0 and v < 0 and abs(u) >= abs(v)


def turn_extraction(e: FootprintExtraction, degrees: int) -> FootprintExtraction:
    """Everything with a position, turned together."""
    if not degrees % 360:
        return e
    swap = degrees % 180 != 0

    def size(values: list[float]) -> list[float]:
        return list(reversed(values)) if swap and len(values) == 2 else list(values)

    ep = e.exposed_pad and e.exposed_pad.model_copy(update={
        "position_mm": list(turn_point(e.exposed_pad.position_mm, degrees)),
        "size_mm": size(e.exposed_pad.size_mm),
        "mask_opening_mm": e.exposed_pad.mask_opening_mm and size(e.exposed_pad.mask_opening_mm)})
    return e.model_copy(update={
        "pads": _turned_pads(e.pads, degrees),
        "exposed_pad": ep,
        "keepouts": [k.model_copy(update={
            "polygon_mm": [list(turn_point(p, degrees)) for p in k.polygon_mm]})
            for k in e.keepouts],
        "mechanical_holes": [h.model_copy(update={
            "position_mm": list(turn_point(h.position_mm, degrees)),
            "drill_mm": size(h.drill_mm),
            "pad_size_mm": h.pad_size_mm and size(h.pad_size_mm)})
            for h in e.mechanical_holes],
    })


# --- body -------------------------------------------------------------------


def _along_length(pads: list[Pad], axis: int) -> float:
    """How long a body that holds these leads along ``axis`` is about."""
    at = sorted({round(p.position_mm[axis], 2) for p in pads})
    steps = [b - a for a, b in pairwise(at) if b - a > ROW_TOL_MM]
    return at[-1] - at[0] + (min(steps) if steps else 0.0)


def _outside(pads: list[Pad], size: tuple[float, float]) -> float:
    """How far the middles of ``pads`` lie outside a body of ``size`` around the origin,
    in tenths of a millimetre. A radio module has its leads on three sides of one end."""
    return round(10 * sum(max(abs(p.position_mm[axis]) - size[axis] / 2 for p in pads)
                          for axis in (0, 1)
                          if any(abs(p.position_mm[axis]) > size[axis] / 2 for p in pads)))


def body_box(e: FootprintExtraction, fam: str) -> tuple[Box, str | None]:
    """The body around the origin, its two sides assigned to X and Y by the pads.

    ``body_mm`` only says which side is longer. Without it the pads' own extent
    stands in, with a note."""
    b, lands = e.body_mm, sort_lands(e)
    pads = [*lands.leads, *lands.exposed] or list(e.pads)
    leads = list(lands.leads) or e.pads
    slug = e.exposed_pad and Pad(number="", position_mm=e.exposed_pad.position_mm,
                                 size_mm=e.exposed_pad.size_mm, shape="rect")
    pads += [slug] if slug else []
    x0, y0, x1, y1 = pads_extent(pads)
    ex, ey = x1 - x0, y1 - y0
    known = [v for v in ((b.width, b.length) if b else ()) if v and v > 0]
    if not known:
        box = (x0, y0, x1, y1)
        columns = rows(leads, 0)
        if fam_rules.has_leads(fam) and row_axis(leads) == 0 and len(columns) == 2:
            box = (max(pad_box(p)[2] for p in columns[0]), y0,
                   min(pad_box(p)[0] for p in columns[1]), y1)
        return box, ("no body size was extracted; the outline and courtyard are drawn "
                     "from the pads, check them against the package drawing")
    tall, wide = (min(known), max(known)), (max(known), min(known))
    axis = row_axis(leads)
    if axis is not None:
        bx, by = body_between_rows(leads, axis, fam, (tall, wide))
    elif is_tab_family(fam) or (len(pads) > 2 and any(len(rows(pads, a)) == 1 for a in (0, 1))):
        leads = [p for p in leads if pad_area(p) <= 1.5 * median_area(leads)]
        bx, by = wide if _along_length(leads, 0) >= _along_length(leads, 1) else tall
    else:
        bx, by = min((tall, wide), key=lambda s: (
            _outside(leads, s), abs((ex - s[0]) - (ey - s[1]))))
    return (-bx / 2, -by / 2, bx / 2, by / 2), None


# --- plan -------------------------------------------------------------------


def _tab_missing(e: FootprintExtraction, fam: str) -> bool:
    if not _POWER_TAB.match(fam) or e.exposed_pad is not None or len(e.pads) < 2:
        return False
    axis = two_row_axis(e.pads)
    if re.match("SOT|TO-?261|SC", fam) and axis is not None and min(
            map(len, rows(e.pads, axis))) > 1:
        return False                     # SOT-223-8 has two rows of leads and no tab
    areas = sorted((p.size_mm[0] * p.size_mm[1] for p in e.pads), reverse=True)
    return areas[0] < 1.5 * areas[1]


def plan_land(e: FootprintExtraction, fam: str) -> Land:
    """Pose, body and marked pad of a complete, prepared extraction.

    Raises ``ValueError`` for a power package whose tab is missing: its largest
    land would be left out without a word."""
    if _tab_missing(e, fam):
        areas = [round(p.size_mm[0] * p.size_mm[1], 3) for p in e.pads]
        msg = (f"{fam} needs its drain tab, but no pad is clearly larger than the leads "
               f"(areas {areas}) and there is no exposed_pad")
        raise ValueError(msg)
    notes = []
    marked, assumed = cathode_number(e, fam)
    if assumed:
        notes.append(("polarity_assumed", assumed))
    elif marked is None and (unmarked := _unmarked(e)):
        notes.append(("polarity_unmarked", unmarked))
    pin1 = _pin1(e.pads)
    turned, so_that = _pose(e, fam, marked or (pin1.number if pin1 else None))
    if turned:
        e = turn_extraction(e, turned)
        notes.append(("turned", (f"the drawing's pads were turned {turned} degrees "
                                f"counter-clockwise so that {so_that}")))
    body, note = body_box(e, fam)
    if note:
        notes.append(("body_missing", note))
    return Land(e, fam, turned, body, marked, tuple(notes))


# --- copper -----------------------------------------------------------------


def _shape(p: Pad) -> tuple[str, str | None]:
    """The drawn shape for a pad, and a note when its outline is not kept."""
    from silkrein.parts.footprints.writer import Pad as Drawn
    if p.drill_mm and p.number in _PIN1:
        return Drawn.SHAPE_RECT, None
    shape = p.shape.strip().lower()
    known = {"rect": Drawn.SHAPE_RECT, "roundrect": Drawn.SHAPE_ROUNDRECT,
             "oval": Drawn.SHAPE_OVAL}
    if shape == "circle":
        return (Drawn.SHAPE_CIRCLE if p.size_mm[0] == p.size_mm[1] else Drawn.SHAPE_OVAL), None
    if shape in known:
        return known[shape], None
    return Drawn.SHAPE_RECT, (f"pad {p.number} is {p.shape!r} in the datasheet; it was placed as "
                              f"a {p.size_mm[0]:g} x {p.size_mm[1]:g} mm rectangle")


def _wants_windows(p: Pad, pads: list[Pad], extent: Box) -> bool:
    """A large land among ``pads``: a power tab, or an interior pad under the body."""
    if p.drill_mm or p.size_mm[0] * p.size_mm[1] < 3 * median_area(pads):
        return False
    x0, y0, x1, y1 = pad_box(p)
    interior = (x0 > extent[0] and y0 > extent[1] and x1 < extent[2] and y1 < extent[3])
    return min(p.size_mm) >= (1.5 if interior else 3.0)


def _add_pads(fp: Any, land: Land) -> list[tuple[str, str]]:
    from silkrein.parts.footprints.exposed_pad_paste import add_exposed_pad
    from silkrein.parts.footprints.writer import Pad as Drawn
    e = land.extraction
    notes: list[tuple[str, str]] = []
    extent = pads_extent(e.pads)
    signals = {p.number: p.name for p in e.pins if p.name} if _is_bga(land.family) else {}
    for p in e.pads:
        if _wants_windows(p, e.pads, extent):
            add_exposed_pad(fp, p.number, *p.position_mm, *p.size_mm)
            continue
        shape, note = _shape(p)
        if note:
            notes.append(("shape_simplified", note))
        pad = Drawn(
            number=p.number, type=Drawn.TYPE_THT if p.drill_mm else Drawn.TYPE_SMT, shape=shape,
            at=list(p.position_mm), size=list(p.size_mm),
            layers=Drawn.LAYERS_THT if p.drill_mm else Drawn.LAYERS_SMT,
            drill=p.drill_mm or None)
        if p.number in signals:
            pad.pinfunction = signals[p.number]
        fp.append(pad)
    ep = e.exposed_pad
    number = exposed_pad_number(e)
    if ep is not None and number is None:
        notes.append(("exposed_pad_ignored",
                      (f"exposed_pad was left out: the tab of a {land.family} has no land "
                      f"(a mounting hole belongs in mechanical_holes)")))
    elif ep is not None:
        note = add_exposed_pad(fp, number, *ep.position_mm, *ep.size_mm,
                               mask_opening_mm=ep.mask_opening_mm,
                               thermal_vias=bool(ep.thermal_via_recommended))
        if note:
            notes.append(("thermal_vias", note))
    return notes


def _is_bga(fam: str) -> bool:
    return fam_rules.family_prefix(fam) in fam_rules.BGA_PREFIXES


def add_board_features(fp: Any, e: FootprintExtraction) -> list[tuple[str, str]]:
    """Mechanical holes and keep-outs, for every way a footprint is built."""
    from silkrein.parts.footprints.board_features import (
        Hole,
        KeepoutArea,
        add_holes,
        add_keepouts,
    )
    from silkrein.parts.footprints.klc_marks import _drawn_pads
    holes = [Hole(*h.position_mm, (h.drill_mm[0], h.drill_mm[-1]), h.plated,
                  tuple(h.pad_size_mm) if h.pad_size_mm else None, h.number)
             for h in e.mechanical_holes]
    areas = [KeepoutArea(k.name, tuple((p[0], p[1]) for p in k.polygon_mm), tuple(k.layers),
                         k.no_tracks, k.no_vias, k.no_pads, k.no_copperpour, k.no_footprints,
                         k.max_height_mm) for k in e.keepouts]
    notes = [("mechanical_hole", n) for n in add_holes(fp, holes)]
    return notes + [("keepout", n)
                    for n in add_keepouts(fp, areas, _drawn_pads(fp, numbered_only=False))]


def _plus_sign(x: float, y: float) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """A + left of a bracket's upper corner, as KiCad draws it on an electrolytic: a can
    has its stripe at the other end."""
    x, y, arm = round(x - 0.5, 3), round(y + 0.3, 3), 0.25
    return [((x - arm, y), (x + arm, y)), ((x, y - arm), (x, y + arm))]


def build_land(land: Land, *, name: str, description: str, tags: str) -> tuple[Any, list]:
    """The footprint of ``land`` and what was simplified on the way."""
    from silkrein.parts.footprints.klc_marks import courtyard_box, decorate_footprint
    from silkrein.parts.footprints.library import with_mount_attr
    from silkrein.parts.footprints.silk_art import cathode_bracket, draw_silk
    from silkrein.parts.footprints.writer import Footprint, Text, rect_lines

    fp = Footprint(name)
    fp.description = description + (f", turned {land.turned} deg from the datasheet drawing"
                                    if land.turned else "")
    fp.tags = tags
    notes = _add_pads(fp, land) + add_board_features(fp, land.extraction)

    clearance = BGA_COURTYARD_MM if _is_bga(land.family) else COURTYARD_MM
    x0, y0, x1, y1 = courtyard_box(fp, land.body, clearance)
    fp.append(Text(kind="reference", content="REF**", at=[0, y0 - 0.5], layer="F.SilkS"))
    fp.append(Text(kind="value", content=name, at=[0, y1 + 0.5], layer="F.Fab"))
    fp.extend(rect_lines(start=[x0, y0], end=[x1, y1], layer="F.CrtYd", width=0.05))

    kw: dict[str, Any] = {"silk_outline": True}
    if land.marked is not None:
        pads = {p.number: p for p in land.extraction.pads}
        marked = pads.pop(land.marked, None)
        if marked is not None and marked.position_mm[0] < 0:
            bracket = cathode_bracket(land.body, pad_box(marked), pad_box(*pads.values()))
            draw_silk(fp, bracket)
            if polar_kind(land.extraction.package_family) == "capacitor":
                draw_silk(fp, _plus_sign(*bracket[0][0]))
            kw = {"cathode_xy": tuple(marked.position_mm)}
    decorate_footprint(fp, land.body, **kw)
    return with_mount_attr(fp), notes


# --- ball grids -------------------------------------------------------------


def grid_labels(first: str, last: str) -> list[str]:
    from silkrein.parts.footprints.generators import _jedec_bga_rows, _jedec_row_index
    a, b = _jedec_row_index(first), _jedec_row_index(last)
    if a < 0 or b < a:
        msg = f"row range {first}-{last} is no JEDEC row range (I, O, Q, S, X, Z are skipped)"
        raise ValueError(msg)
    return _jedec_bga_rows(b + 1)[a:]


def ball_axes(e: FootprintExtraction) -> tuple[list[str], list[int]]:
    """Row letters and column numbers of ``ball_grid``. Raises ``ValueError``."""
    grid = e.ball_grid
    first, _, last = grid.rows.strip().upper().partition("-")
    letters = grid_labels(first.strip(), last.strip()) if last else grid_labels("A", first)
    m = re.fullmatch(r"\s*(?:(\d+)\s*-\s*)?(\d+)\s*", grid.cols)
    if m is None or int(m.group(2)) < int(m.group(1) or 1):
        msg = f"BGA col range {grid.cols!r} not in expected form '1-N'"
        raise ValueError(msg)
    return letters, list(range(int(m.group(1) or 1), int(m.group(2)) + 1))


def ball_count(e: FootprintExtraction) -> int:
    letters, cols = ball_axes(e)
    gone = {b.strip().upper() for b in e.ball_grid.depopulated_balls}
    return sum(f"{r}{c}" not in gone for r in letters for c in cols)


__all__ = [
    "Land", "add_board_features", "ball_axes", "ball_count", "body_box", "build_land",
    "cathode_number", "plan_land", "turn_extraction",
]
