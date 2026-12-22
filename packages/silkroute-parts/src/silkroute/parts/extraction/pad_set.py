"""What an extraction's ``pads[]`` holds, before any copper is drawn (#573).

The footprint builder used to reduce ``pads[]`` to a few scalars and redraw an
idealised package. :func:`classify` says whether the list can be placed as it
stands (``complete``), is one representative side to be continued by symmetry
(``representative``), or contradicts its own pin count (``inconsistent``).
:func:`prepare_pads` applies the few repairs that have one possible reading, each
with a note, and :func:`complete_from_row` continues a representative side.

Everything is in the extraction's frame: mm, top view, +Y down.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from itertools import combinations, pairwise

from silkroute.parts.extraction.exposed_pad import (
    Lands,
    cut_lead,
    exposed_labels,
    exposed_numbers,
    exposed_pad_number,
    is_mount_label,
    land_number,
    own_number,
    sort_lands,
)
from silkroute.parts.extraction.families import (
    family_pin_count,
    is_tab_family,
    is_tht_family,
    says_exposed_pad,
)
from silkroute.parts.extraction.joined_leads import joined_leads
from silkroute.parts.extraction.lost_lead import empty_places
from silkroute.parts.extraction.models import ExposedPad, FootprintExtraction, Pad
from silkroute.parts.extraction.pad_geometry import (
    OVERLAP_TOL_MM,
    ROW_TOL_MM,
    SAME_POINT_MM,
    Box,
    overlapping_pads,
    pad_box,
    pad_gap,
    pads_extent,
    rows,
    turn_point,
    two_row_axis,
    union_box,
    winding,
)

#: Gap a narrowed through-hole pad keeps to its neighbour (KiCad's default rule).
NARROWED_GAP_MM = 0.2
#: Below this gap neighbouring through-hole pads are narrowed: no fab holds it.
MIN_THT_GAP_MM = 0.1

# --- repairs with one possible reading --------------------------------------


@dataclass(frozen=True)
class Prepared:
    """An extraction ready to place, and what was changed to get there."""
    extraction: FootprintExtraction
    notes: tuple[tuple[str, str], ...] = ()      # (issue kind, sentence)
    joined: dict[str, str] = field(default_factory=dict)    # see joined_leads


def fold_exposed_pad(e: FootprintExtraction) -> tuple[FootprintExtraction, str | None]:
    """The exposed pad out of ``pads[]`` and into ``exposed_pad``.

    Some answers list it as pad N+1, as the datasheet numbers it, with or without
    filling ``exposed_pad`` too. Either way it is one land. Several pieces of one
    exposed pad, and a second exposed pad, stay in the list."""
    ep, exposed = e.exposed_pad, sort_lands(e).exposed
    if ep is not None:
        same = [p for p in exposed if math.dist(p.position_mm, ep.position_mm) <= SAME_POINT_MM]
        if len(same) != 1 or len(e.pads) < 2:
            return e, None
        found = same[0]
        new_ep = ep
        if land_number(found.number) is not None and land_number(ep.number) is None:
            new_ep = ep.model_copy(update={"number": found.number})
        note = f"pad {found.number} repeats the exposed pad; one land is placed"
    else:
        # The tab of a DPAK is a land like the others, whatever its number.
        if len(exposed) != 1 or len(e.pads) < 4 or is_tab_family(e.package_family.strip()):
            return e, None
        found = exposed[0]
        new_ep = ExposedPad(size_mm=list(found.size_mm), position_mm=list(found.position_mm),
                            number=found.number)
        note = f"pad {found.number} in the middle of the package is taken as the exposed pad"
    rest = [p for p in e.pads if p is not found]
    return e.model_copy(update={"pads": rest, "exposed_pad": new_ep}), note


def _drop_repeats(pads: list[Pad]) -> tuple[list[Pad], str | None]:
    """The same pad listed twice is one pad."""
    seen: dict[tuple, Pad] = {}
    for p in pads:
        seen.setdefault((p.number, *(round(v, 3) for v in (*p.position_mm, *p.size_mm))), p)
    if len(seen) == len(pads):
        return pads, None
    return list(seen.values()), (f"{len(pads) - len(seen)} pads were listed twice; "
                                 f"each is placed once")


def _numbers(pads: Iterable[Pad]) -> set[str]:
    return {p.number.strip() for p in pads}


def _pins_confirm(e: FootprintExtraction, lands: Lands, leads: set[str],
                  everything: set[str]) -> bool:
    """Whether the pin table has the same lands where the count alone looks wrong."""
    n = e.pin_count
    # Modules skip numbers; then the pin table has the same gaps.
    if (n == len(everything) and family_pin_count(e.package_family) in (None, len(leads))
            and everything == {p.number.strip() for p in e.pins}):
        return True
    # A shell or mounting land that was counted.
    return (bool(lands.mounts)
            and n - len(leads) in (len(_numbers(lands.mounts)), len(lands.mounts))
            and leads == {p.number.strip() for p in e.pins if not is_mount_label(p.number)})


def _count_is_explained(e: FootprintExtraction, joined: dict[str, str]) -> bool:
    """Whether ``pin_count`` and ``pads[]`` agree. The count means the leads, but a
    reading may have counted the exposed pad, a tab or a cut lead as well; whatever else
    is missing was lost."""
    lands = sort_lands(e)
    slugs = set(exposed_numbers(e).values())
    if e.exposed_pad is not None:
        slugs.add(own_number(e, lands))
    leads = {n for n in _numbers(lands.leads) if n not in joined or n.isdigit()}
    # The pin table may list the slug once more, as pin 9; no lead is meant.
    leads |= {n for n in (*joined, *joined.values()) if n.isdigit()
              and (int(n) <= e.pin_count or n in _numbers(e.pads))} - slugs
    n, everything = e.pin_count, leads | slugs
    if n == len(leads) or (joined and n == len({joined.get(k, k) for k in everything})):
        return True
    if _pins_confirm(e, lands, leads, everything):
        return True
    if not all(k.isdigit() for k in everything):
        return False
    if everything == {str(i) for i in range(1, n + 1)}:
        return True             # own_number gives the exposed pad no lost lead's number
    if is_tab_family(e.package_family.strip()):
        cut = cut_lead(e, set(map(int, leads)))
        everything |= {str(cut)} if cut is not None else set()
        whole = everything == {str(i) for i in range(1, len(everything) + 1)}
        # Lands counted one by one: a tab numbered like its lead, and a cut lead.
        drawn = len(lands.leads) + len(lands.exposed) + (e.exposed_pad is not None)
        counts = {drawn} if cut is None else {len(leads) + 1, len(everything), drawn, drawn + 1}
        return whole and n in counts
    return False


def _pin_without_number(e: FootprintExtraction, slug: str) -> str | None:
    """The label of the only pin that has a word for a number, GND, where the leads are
    numbered and no pin is that of the exposed pad: it is the pad's."""
    words = [p.number.strip().upper() for p in e.pins if not re.search(r"\d", p.number)
             and not is_mount_label(p.number)]
    leads = sort_lands(e).leads
    if (len(words) != 1 or any(land_number(p.number) == int(slug) for p in e.pins)
            or any(land_number(p.number) is None for p in leads)):
        return None
    return words[0]


def _renumbered(e: FootprintExtraction, joined: dict[str, str]) -> FootprintExtraction:
    """Every land under the number it has in the footprint, and ``pin_count`` as the
    number of leads where the two agree."""
    own, number = exposed_numbers(e), exposed_pad_number(e)
    explained = _count_is_explained(e, joined)
    pads = [p if (n := own.get(p.number, p.number.strip())) == p.number and n not in joined
            else p.model_copy(update={"number": joined.get(n, n)}) for p in e.pads]
    ep = e.exposed_pad
    if ep is not None and number is not None:
        ep = ep.model_copy(update={"number": number})
    # A pin table may call the pad by its label, GND or EP.
    labels = {n: own for n, own in exposed_labels(e).items() if land_number(n) is None}
    if number is not None and (word := _pin_without_number(e, number)) is not None:
        labels.setdefault(word, number)
    pins = [p if (n := labels.get(p.number.strip().upper())) is None
            else p.model_copy(update={"number": n}) for p in e.pins]
    out = e.model_copy(update={"pads": pads, "exposed_pad": ep, "pins": pins})
    if not explained:
        return out
    leads = {joined.get(n, n) for n in _numbers(sort_lands(e).leads)}
    count = len(leads - {number, *(joined.get(n, n) for n in own.values())})
    # Which land is a lead may depend on the count, so it is settled twice.
    for _ in range(2):
        out = out.model_copy(update={"pin_count": max(count, 1)})
        count = len(_numbers(sort_lands(out).leads))
    return out


def _joined_note(joined: dict[str, str]) -> str:
    groups: dict[str, list[str]] = defaultdict(list)
    for n, land in joined.items():
        groups[land].append(n)
    text = "; ".join(f"pads {', '.join(sorted([land, *ns], key=lambda n: (len(n), n)))} are one "
                     f"land, numbered {land}" for land, ns in groups.items())
    return f"{text}: check in the datasheet that they are one terminal"


def _turned(p: Pad) -> Pad:
    return p.model_copy(update={"size_mm": [p.size_mm[1], p.size_mm[0]]})


def _row_overlaps(row: list[Pad]) -> bool:
    return any(a.number != b.number and pad_gap(a, b) < -OVERLAP_TOL_MM for a, b in pairwise(row))


def _turn_sizes(pads: list[Pad]) -> tuple[list[Pad], str | None]:
    """Turn the pads of a row whose long side was given along the row.

    Neighbours in a row that overlap as written but not with width and height
    exchanged can only have been read in the other frame."""
    turn: set[int] = set()
    for axis in (0, 1):
        for row in rows(pads, axis):
            if (len(row) >= 2 and _row_overlaps(row)
                    and not _row_overlaps([_turned(p) for p in row])):
                turn |= {id(p) for p in row}
    if not turn:
        return pads, None
    if two_row_axis(pads) is not None and len({tuple(p.size_mm) for p in pads}) == 1:
        turn = {id(p) for p in pads}         # the short row of a SOT-23 goes along
    fixed = [_turned(p) if id(p) in turn else p for p in pads]
    if len(overlapping_pads(fixed)) >= len(overlapping_pads(pads)):
        return pads, None
    names = ", ".join([p.number for p in pads if id(p) in turn][:6])
    return fixed, (f"width and height of {len(turn)} pads ({names}...) were exchanged: "
                   f"as written they overlap their neighbours")


def _narrow_tht(pads: list[Pad]) -> tuple[list[Pad], str | None]:
    """Narrow drilled pads that touch their neighbours, keeping the pitch.

    The TO-92 trap: 1.6 mm pads on 1.27 mm centres. The holes are right and the
    pads short, so they become ovals across the row."""
    out = list(pads)
    changed = []
    for i, p in enumerate(pads):
        if not p.drill_mm:
            continue
        for axis in (0, 1):
            step = min((abs(p.position_mm[axis] - q.position_mm[axis]) for q in pads
                        if q.number != p.number and q.drill_mm
                        and abs(p.position_mm[1 - axis] - q.position_mm[1 - axis]) <= ROW_TOL_MM),
                       default=None)
            if step is None or p.size_mm[axis] + MIN_THT_GAP_MM <= step:
                continue
            narrow = step - NARROWED_GAP_MM
            if narrow <= p.drill_mm + 0.1:
                continue
            size = list(out[i].size_mm)
            size[axis] = round(narrow, 4)
            shape = "oval" if p.shape.lower() in ("circle", "oval") else p.shape
            out[i] = out[i].model_copy(update={"size_mm": size, "shape": shape})
            changed.append(p.number)
    if not changed:
        return pads, None
    size = next(p.size_mm for p in out if p.number == changed[0])
    return out, (f"pads {', '.join(changed)} would touch at this lead spacing; narrowed to "
                 f"{size[0]:g} x {size[1]:g} mm")


def prepare_pads(e: FootprintExtraction) -> Prepared:
    """``e`` with the exposed pad folded out of ``pads[]``, every land under its final
    number, sizes read in the wrong frame turned, and touching through-hole pads
    narrowed. ``pin_count`` becomes the number of leads when it is explained."""
    if not e.pads:
        return Prepared(e)
    notes = []
    e, note = fold_exposed_pad(e)
    if note:
        notes.append(("exposed_pad_in_pads", note))
    joined = joined_leads(e)
    if joined:
        notes.append(("joined_leads", _joined_note(joined)))
    given = e.exposed_pad.number if e.exposed_pad else None
    e = _renumbered(e, joined)
    if (land_number(given) is None and e.exposed_pad is not None and e.exposed_pad.number
            and is_tab_family(e.package_family.strip()) and not joined):
        notes.append(("tab_number",
                      f"the tab is pad {e.exposed_pad.number}, the number no lead has"))
    pads, note = _drop_repeats(e.pads)
    if note:
        notes.append(("pad_repeated", note))
    e = e.model_copy(update={"pads": pads})
    leads = list(sort_lands(e).leads)
    fixed, note = _turn_sizes(leads)
    if note:
        notes.append(("pad_size_turned", note))
    fixed, note = _narrow_tht(fixed)
    if note:
        notes.append(("pad_narrowed", note))
    now = {id(p): q for p, q in zip(leads, fixed, strict=True)}
    e = e.model_copy(update={"pads": [now.get(id(p), p) for p in pads]})
    return Prepared(e, tuple(notes), joined)


# --- complete, representative or contradictory ------------------------------


@dataclass(frozen=True)
class PadSet:
    """``status`` is ``empty``, ``complete``, ``representative`` or
    ``inconsistent``; ``reason`` says why for the last two."""
    status: str
    reason: str = ""


def _missing(e: FootprintExtraction) -> str:
    have = _numbers(sort_lands(e).leads)
    gone = [str(i) for i in range(1, e.pin_count + 1) if str(i) not in have]
    return f" (missing {', '.join(gone[:8])})" if gone and len(gone) < e.pin_count else ""


def missing_leads(prepared: Prepared) -> list[int]:
    """Numbers the leads of a prepared extraction leave out, or that an empty place
    between them would have. A package name that counts the leads settles it, and the
    cut lead of a DPAK is none."""
    e = prepared.extraction
    leads = list(sort_lands(e).leads)
    have = {n for p in leads if (n := land_number(p.number)) is not None}
    if (not have or len(have) != len(_numbers(leads)) or is_tab_family(e.package_family.strip())
            or family_pin_count(e.package_family) == len(have)):
        return []
    slug = land_number(exposed_pad_number(e))
    other = {n for p in e.pads if (n := land_number(p.number)) is not None} | {slug}
    other |= {n for k in (*prepared.joined, *prepared.joined.values())
              if (n := land_number(k)) is not None}
    top = max(*have, slug - 1 if slug else 0)
    gone = set(range(1, top + 1)) - have - other
    if len(gone) > max(1, len(have) // 4):  # a converter with 5 leads on 24 places
        gone = set()
    if slug and slug < max(have) and slug not in have and not prepared.joined:
        gone.add(slug)                      # the exposed pad stands in the leads' row
    return sorted(gone | (empty_places(leads) or set()))


def _side_of(p: Pad, extent: Box) -> tuple[int, int]:
    """The outward direction of a perimeter pad, from its position."""
    hx = max(abs(extent[0]), abs(extent[2])) or 1.0
    hy = max(abs(extent[1]), abs(extent[3])) or 1.0
    x, y = p.position_mm[0] / hx, p.position_mm[1] / hy
    if abs(x) >= abs(y):
        return (-1 if x < 0 else 1), 0
    return 0, (-1 if y < 0 else 1)


def _on_one_line(pads: list[Pad]) -> bool:
    return any(len(rows(pads, axis)) == 1 for axis in (0, 1))


def classify(e: FootprintExtraction, *, sides: int | None) -> PadSet:
    """What a (prepared) ``pads[]`` is. ``sides`` is 4 for a quad family, 2 for a
    dual-row one and None for a family with no symmetry to continue a row by."""
    if not e.pads:
        return PadSet("empty", "extraction has empty pads[]")
    leads = list(sort_lands(e).leads)
    numbers, n = _numbers(leads), len(leads)
    if e.pin_count == len(numbers):
        return PadSet("complete")
    if n and n < e.pin_count and sides and len(numbers) == n:
        if _on_one_line(leads) and n <= max(1, e.pin_count // sides):
            return PadSet("representative", f"{n} of {e.pin_count} pads were extracted")
        if sides == 4 and e.pin_count % 4 == 0 and n * 2 == e.pin_count:
            extent = pads_extent(leads)
            by_side = Counter(_side_of(p, extent) for p in leads)
            if sorted(by_side.values()) == [n // 2, n // 2] and _adjacent(by_side):
                return PadSet("representative", f"{n} of {e.pin_count} pads were extracted")
    return PadSet("inconsistent", f"pads[] has {len(numbers)} lead numbers but pin_count is "
                                  f"{e.pin_count}{_missing(e)}")


def _adjacent(sides: Counter) -> bool:
    return all(a[0] * b[0] + a[1] * b[1] == 0 for a, b in combinations(sides, 2))


def complete_from_row(e: FootprintExtraction, *, sides: int) -> FootprintExtraction:
    """Continue one side (or two adjacent sides of a quad) by the package's
    symmetry: numbers go on counter-clockwise, each side centred on the body.

    Raises ``ValueError`` when the side does not fix the rest: a pin count the
    sides cannot share, or one side of a rectangular quad, whose other sides may
    hold a different number of pins."""
    n = e.pin_count
    if n % sides:
        msg = f"pin count {n} must be a multiple of {sides}"
        raise ValueError(msg)
    per_side = n // sides
    lands = sort_lands(e)
    leads = list(lands.leads)
    extent = pads_extent(leads)
    groups: dict[tuple[int, int], list[Pad]] = defaultdict(list)
    for p in leads:
        groups[_side_of(p, extent) if len(leads) > per_side
               else _line_side(leads)].append(p)
    body = e.body_mm
    if (sides == 4 and len(groups) == 1 and body and body.width and body.length
            and abs(body.width - body.length) > ROW_TOL_MM):
        msg = (f"only one side of a {body.width:g} x {body.length:g} mm quad was extracted; "
               f"the pins per side of a rectangular body cannot be inferred")
        raise ValueError(msg)
    out: list[Pad] = []
    for side, given in groups.items():
        out += _side_and_opposites(e, side, given, per_side, sides, only_opposite=len(groups) == 2)
    pads = sorted(out, key=lambda p: int(p.number))
    if [p.number for p in pads] != [str(i) for i in range(1, n + 1)]:
        msg = "the extracted side does not start at a corner pin, so the rest cannot be numbered"
        raise ValueError(msg)
    return e.model_copy(update={"pads": [*pads, *lands.exposed, *lands.mounts]})


def _line_side(pads: list[Pad]) -> tuple[int, int]:
    """The side a single line of pads forms: the one it runs across."""
    x = sum(p.position_mm[0] for p in pads) / len(pads)
    y = sum(p.position_mm[1] for p in pads) / len(pads)
    along_y = len(pads) > 1 and len(rows(pads, 0)) == 1
    along_x = len(pads) > 1 and len(rows(pads, 1)) == 1
    if along_y or (not along_x and abs(x) >= abs(y)):
        return (-1 if x < 0 else 1), 0
    return 0, (-1 if y < 0 else 1)


def _side_and_opposites(e: FootprintExtraction, side: tuple[int, int], given: list[Pad],
                        per_side: int, sides: int, *, only_opposite: bool) -> list[Pad]:
    nums = sorted(int(p.number) for p in given if p.number.isdigit())
    if len(nums) != len(given) or (nums[0] - 1) % per_side:
        msg = "the extracted side does not start at a corner pin, so the rest cannot be numbered"
        raise ValueError(msg)
    first = next(p for p in given if int(p.number) == nums[0])
    axis = 0 if side[0] else 1
    dist = abs(first.position_mm[axis])
    along = sorted(p.position_mm[1 - axis] for p in given)
    pitch = e.pitch_mm or (min(b - a for a, b in pairwise(along)) if len(along) > 1 else None)
    if pitch is None or pitch <= 0 or dist <= 0:
        msg = "a representative side needs pitch_mm and a distance from the body centre"
        raise ValueError(msg)
    out = []
    step = 180 if sides == 2 or only_opposite else 90
    for turn in range(0, 360, step):
        nx, ny = turn_point(side, turn)
        w, h = first.size_mm if turn % 180 == 0 else reversed(first.size_mm)
        start = nums[0] + (turn // 90 * per_side if sides == 4 else turn // 180 * per_side)
        for k in range(per_side):
            off = (k - (per_side - 1) / 2) * pitch
            # counter-clockwise from the top: down the left side, along the bottom
            pos = [round(nx * dist + ny * off, 4), round(ny * dist - nx * off, 4)]
            out.append(first.model_copy(update={
                "number": str((start + k - 1) % e.pin_count + 1),
                "position_mm": pos, "size_mm": [w, h]}))
    return out


__all__ = [
    "MIN_THT_GAP_MM", "OVERLAP_TOL_MM", "ROW_TOL_MM", "SAME_POINT_MM", "PadSet", "Prepared",
    "classify", "complete_from_row", "family_pin_count", "fold_exposed_pad", "is_tab_family",
    "is_tht_family", "missing_leads", "overlapping_pads", "pad_box", "pad_gap", "pads_extent",
    "prepare_pads", "rows", "says_exposed_pad", "turn_point", "two_row_axis", "union_box",
    "winding",
]
