"""Which copper of an extraction is a lead, and which is not (#573).

``pads[]`` may hold more than leads: the exposed pad, once or in several pieces, under
the number, label or no number the datasheet gives it; a power tab; mounting lands of a
connector. A pin count means the leads, so they are told apart here, once, for the
footprint builder, the symbol builder and the checks. :func:`exposed_pad_number` is
the number the exposed pad has in the footprint and must have in the symbol.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from silkroute.parts.extraction.families import (
    family_pin_count,
    is_known,
    is_tab_family,
    normalize_family,
    sides,
)
from silkroute.parts.extraction.lost_lead import empty_places, leaves_a_gap
from silkroute.parts.extraction.models import FootprintExtraction, Pad
from silkroute.parts.extraction.pad_geometry import (
    ROW_TOL_MM,
    median_area,
    pad_area,
    pad_gap,
    pads_extent,
    rows,
)

# Vertical through-hole power packages: the metal tab is not a land.
_NO_EXPOSED_LAND = re.compile(r"^TO-?(220|247|218|264|126|3P)")
# Labels of copper that holds a part down: KiCad's MP and SH, S1 of a USB shell. A
# bare S is the sleeve of a jack and M1 a ball, so neither is one.
_MOUNT_LABEL = re.compile(r"(MP|SH|SHIELD|SHELL|MH|MNT|MOUNT|MTG|HOLDDOWN|NPTH|FIX)[-_ ]?\d*|S\d+",
                          re.IGNORECASE)
_PAD_WORD = (r"(?:E[-_ ]?P|E[-_ ]?PAD|EXP|DAP|TAB|SLUG|FLAG|THERMAL|HEAT[-_ ]?SINK|MB"
             r"|MOUNTING[-_ ]?BASE|(?:[A-Z]+[-_ ])?PAD(?:DLE)?"
             r"|(?:THERMAL|EXPOSED|POWER|DIE|CENT(?:ER|RE))PAD(?:DLE)?)")
_EXPOSED_LABEL = re.compile(rf"{_PAD_WORD}[-_ ]?\d*|0", re.IGNORECASE)
# "9 (EP)", "9/EP", "EP (9)": the number and the label of one pad.
_NUMBER_AND_LABEL = re.compile(
    rf"(?P<a>\d+)\s*[-/,:]?\s*\(?\s*{_PAD_WORD}\s*\)?|{_PAD_WORD}\s*\(\s*(?P<b>\d+)\s*\)",
    re.IGNORECASE)
# What a slug is connected to: a drain, collector, cathode, or ground.
_SLUG_NET = re.compile(r"D\d?|DRAIN\d?|C|COLLECTOR|K|CATHODE|[AP]?GND\d*|VSS|GROUND", re.IGNORECASE)
#: Pieces of one exposed pad touch, up to the rounding of a drawing.
_TOUCH_MM = 0.05


@lru_cache(maxsize=4096)
def is_mount_label(number: str | None) -> bool:
    """Whether a pad number names a mounting land (MP, SH, S1, MH, none at all), which
    is never a lead: no pin count includes it and no pin belongs to it."""
    text = (number or "").strip()
    return not text or _MOUNT_LABEL.fullmatch(text) is not None


@lru_cache(maxsize=4096)
def is_exposed_label(number: str | None) -> bool:
    """Whether a pad is labelled as the exposed pad (EP, PAD, TAB, ``9 (EP)``)."""
    text = (number or "").strip()
    return (_EXPOSED_LABEL.fullmatch(text) or _NUMBER_AND_LABEL.fullmatch(text)) is not None


@lru_cache(maxsize=4096)         # asked for every pad, many times
def land_number(label: str | None) -> int | None:
    """The number in a pad's or pin's label: 9 for ``9`` and for ``9 (EP)``, None for
    ``EP``, ``EP2`` and ``GND``."""
    text = (label or "").strip()
    if m := _NUMBER_AND_LABEL.fullmatch(text):
        text = m["a"] or m["b"]
    return int(text) if text.isdigit() and int(text) > 0 else None


@dataclass(frozen=True)
class Lands:
    """The entries of ``pads[]`` by what they are."""
    leads: tuple[Pad, ...]
    exposed: tuple[Pad, ...]
    mounts: tuple[Pad, ...]


def _is_inside(p: Pad, others: list[Pad]) -> bool:
    """``p`` lies in the middle of the package, or is far larger than a lead."""
    if not others:
        return False
    if pad_area(p) >= 3 * median_area(others):
        return True
    x0, y0, x1, y1 = pads_extent(others)
    (x, y) = p.position_mm
    return abs(x - (x0 + x1) / 2) < 0.3 * (x1 - x0) and abs(y - (y0 + y1) / 2) < 0.3 * (y1 - y0)


def _is_central(p: Pad, others: list[Pad]) -> bool:
    """A large land over the centre of the other pads."""
    if len(others) < 3 or pad_area(p) < 2 * median_area(others):
        return False
    cx = sum(q.position_mm[0] for q in others) / len(others)
    cy = sum(q.position_mm[1] for q in others) / len(others)
    return (abs(p.position_mm[0] - cx) < p.size_mm[0] / 2
            and abs(p.position_mm[1] - cy) < p.size_mm[1] / 2)


def lands_between(pads: list[Pad], leads: list[Pad]) -> list[Pad]:
    """The ``pads`` that lie between ``leads``: off the edge of their field on both axes,
    where the middle of a lead is on it."""
    if not leads:
        return []
    xs, ys = zip(*(p.position_mm for p in leads), strict=True)
    edges = [(min(at) + ROW_TOL_MM, max(at) - ROW_TOL_MM) for at in (xs, ys)]
    return [p for p in pads if all(low < v < high for (low, high), v
                                   in zip(edges, p.position_mm, strict=True))]


def _named_inside(e: FootprintExtraction, pads: list[Pad]) -> set[str]:
    """Labels that are no number, of lands that lie between numbered leads: GND, PGND or
    anything else the drawing writes on the thermal pad. A lead named so is on the edge,
    as is a switch or shield contact of a connector."""
    leads = [p for p in pads
             if land_number(p.number) is not None and not is_exposed_label(p.number)]
    words = [p for p in pads if land_number(p.number) is None and not p.drill_mm]
    if not words or len(leads) < 3 or len(leads) <= len({p.number for p in words}):
        return set()
    if min(len(rows(leads, axis)) for axis in (0, 1)) > 1:
        return {p.number for p in lands_between(words, leads)}
    if not is_known(normalize_family(e.package_family)):    # a connector's shell
        return set()
    return {p.number for p in words if pad_area(p) >= 3 * median_area(leads)}


def _in_a_leads_place(pads: list[Pad]) -> set[str]:
    """The number of the land in the middle, when a lead at the edge should have it.

    Long leads, those in the corners and an inner row lie between the others too: the
    exposed pad covers the centre, and is large where it is not alone there."""
    inner = lands_between(pads, pads)
    if not inner:
        return set()
    alone = len({p.number for p in inner}) == 1
    x0, y0, x1, y1 = pads_extent(pads)
    centre = ((x0 + x1) / 2, (y0 + y1) / 2)
    # No median without one pad is smaller than this. A grid of 2000 balls has none so large.
    usual = sorted(map(pad_area, pads))[(len(pads) - 1) // 2]
    middle = [p for p in inner if (pad_area(p) >= 2 * usual and _is_central(
        p, [q for q in pads if q is not p])) or (
        alone and all(abs(c - at) <= size / 2 for c, at, size in zip(
            centre, p.position_mm, p.size_mm, strict=True)))]
    if len(numbers := {p.number for p in middle}) != 1:
        return set()
    same = [p for p in pads if p.number in numbers]         # its fingers, or its tiles
    if len(same) != sum(p.number in numbers for p in inner):
        return set()                                        # one land with a real lead
    others, number = [p for p in pads if p.number not in numbers], land_number(same[0].number)
    lost = number is not None and (
        number in (empty_places(others) or ()) or leaves_a_gap(others, number))
    return numbers if lost else set()


def _has_its_own_pin(e: FootprintExtraction, pads: list[Pad], label: str,
                     exposed: set[str]) -> bool:
    """Whether the land ``label`` that lies between the leads is one of them, as a module's
    test points and its inner row are: the pin table names it like any other pin. A land as
    small as a lead needs no more than that; a larger one, or one on ground, may still be
    the exposed pad unless pads, pins and count all agree."""
    own = [p for p in pads if p.number == label]
    pin = next((q for q in e.pins if q.number.strip() == label.strip()), None)
    given = e.exposed_pad and (e.exposed_pad.number or "").strip()
    if (len(own) != 1 or pin is None or pin.function == "exposed_pad" or given == label.strip()
            or is_exposed_label(label) or is_exposed_label(pin.name)):
        return False
    others = [p for p in pads if p.number not in exposed]
    small = bool(others) and pad_area(own[0]) <= 1.2 * median_area(others)
    grounded = pin.function == "ground" or _SLUG_NET.fullmatch((pin.name or "").strip())
    if small and not grounded:
        return True
    numbers = {p.number.strip() for p in pads}
    return (numbers == {q.number.strip() for q in e.pins} and len(numbers) == e.pin_count
            and not is_known(normalize_family(e.package_family))
            and (small or not _is_central(own[0], others)))


def _exposed_numbers(e: FootprintExtraction, pads: list[Pad]) -> set[str]:
    """The labels in ``pads`` that mean an exposed pad."""
    ep = e.exposed_pad
    pins = {p.number.strip() for p in e.pins if p.function == "exposed_pad"}
    out = _named_inside(e, pads) | {p.number for p in pads
                                    if is_exposed_label(p.number) or p.number.strip() in pins}
    # Many modules begin to count at 0, in the middle of an edge row.
    out -= {p.number for p in pads if p.number.strip() == "0" and "0" not in pins
            and not _is_inside(p, [q for q in pads if q is not p])}
    body = ep and Pad(number="", position_mm=ep.position_mm, size_mm=ep.size_mm, shape="rect")
    if ep is not None and ep.number:
        # Unless it is a lead at the edge that has the same number.
        out |= {p.number for p in pads if p.number.strip() == ep.number.strip()
                and (land_number(p.number) is None or pad_gap(p, body) <= _TOUCH_MM
                     or _is_inside(p, [q for q in pads if q.number != p.number]))}
    beyond = {p.number for p in pads if (land_number(p.number) or 0) > e.pin_count} - out
    for number in beyond | {p.number for p in pads if land_number(p.number) == e.pin_count} - out:
        own = [p for p in pads if p.number == number]
        others = [p for p in pads if p.number not in beyond | out]
        touching = body is not None and all(pad_gap(p, body) <= _TOUCH_MM for p in own)
        # Fingers of a body without a number; a lead that overlaps it is reported.
        finger = touching and not land_number(ep.number) and all(
            pad_gap(p, body) >= -_TOUCH_MM for p in own)
        if finger or (number in beyond
                      and (touching or any(_is_inside(p, others) for p in own))):
            out.add(number)
    if ep is None:
        out |= _in_a_leads_place([p for p in pads if p.number not in out])
    # A pin count may include it; then it is the last number, or the last few.
    top = e.pin_count
    while ep is None:
        own = [p for p in pads if land_number(p.number) == top]
        others = [p for p in pads if p.number not in out and land_number(p.number) != top]
        if (len(own) != 1 or not _is_central(own[0], others)
                or any(q.position_mm == own[0].position_mm for q in others)):
            break
        out.add(own[0].number)
        top -= 1
    lost = {n for n in _in_a_leads_place(pads) if (land_number(n) or 0) <= e.pin_count}
    return {n for n in out if n in lost or not _has_its_own_pin(e, pads, n, out)}


def _tab(e: FootprintExtraction, pads: list[Pad]) -> Pad | None:
    """The tab of a DPAK among ``pads``: clearly larger than any lead."""
    if e.exposed_pad is not None or len(pads) < 2 or not is_tab_family(e.package_family.strip()):
        return None
    first, second = sorted(pads, key=pad_area, reverse=True)[:2]
    return first if pad_area(first) >= 1.5 * pad_area(second) else None


def sort_lands(e: FootprintExtraction) -> Lands:
    """``pads[]`` as leads, exposed lands and mounting lands."""
    mounts = [p for p in e.pads if is_mount_label(p.number)]
    rest = [p for p in e.pads if not is_mount_label(p.number)]
    numbers = _exposed_numbers(e, rest)
    tab = _tab(e, [p for p in rest if p.number not in numbers])
    exposed = [p for p in rest if p.number in numbers or p is tab]
    leads = [p for p in rest if not (p.number in numbers or p is tab)]
    return Lands(tuple(leads), tuple(exposed), tuple(mounts))


def cut_lead(e: FootprintExtraction, leads: set[int]) -> int | None:
    """The middle lead of a DPAK or D2PAK that is cut off and has no land."""
    top = max(leads, default=0)
    gone = set(range(1, top + 1)) - leads
    middle = (top + 1) // 2
    return middle if gone == {middle} and is_tab_family(e.package_family.strip()) else None


def _says_exposed(e: FootprintExtraction, number: int) -> bool:
    """The pin table itself calls ``number`` the exposed pad."""
    return any(land_number(p.number) == number
               and (p.function == "exposed_pad" or is_exposed_label(p.name)) for p in e.pins)


def _is_beyond_count(e: FootprintExtraction, lands: Lands, number: int) -> bool:
    """The pin table and a land in the middle both have this number, beyond the pin count
    as that of another lead is: the numbers of a module that leaves some out."""
    drawn = {land_number(p.number) for p in lands.exposed}
    drawn |= {land_number(e.exposed_pad.number)} if e.exposed_pad else set()
    leads = [land_number(p.number) or 0 for p in lands.leads]
    return (min(number, max(leads, default=0)) > e.pin_count and number in drawn
            and any(land_number(p.number) == number for p in e.pins))


def is_lost_lead(e: FootprintExtraction, lands: Lands, number: int, *,
                 stated: bool = False) -> bool:
    """Whether ``number``, which no lead has, is that of a lead the reading lost, so
    that no exposed pad may have it, whatever number or label the reading gave.

    The leads that are there say so first: an empty place opposite one of them. Where
    their pattern does not, the package name and the pin table do. ``stated``: the
    reading gives the exposed pad this number."""
    leads = {n for p in lands.leads if (n := land_number(p.number)) is not None}
    if (number in leads or family_pin_count(e.package_family) == len(leads)
            or is_tab_family(e.package_family.strip()) or _says_exposed(e, number)
            or _is_beyond_count(e, lands, number)):
        return False
    empty = empty_places(lands.leads)
    if number in (empty or ()):
        return True
    return number == e.pin_count == max(leads, default=0) + 1 and _reads_as_lead(
        e, placed=empty is not None, stated=stated)


def _reads_as_lead(e: FootprintExtraction, *, placed: bool, stated: bool) -> bool:
    """Whether the name and the pin table make the last pin a lead and not the exposed
    pad. ``placed``: the leads fill every place, so none is missing."""
    number, named = e.pin_count, family_pin_count(e.package_family)
    in_rows = sides(normalize_family(e.package_family)) is not None and number % 2 == 0
    if named == number and in_rows:
        return True                         # an SOIC-8 has eight leads, whatever is pad 8
    if (placed or named == number - 1
            or (stated and all((land_number(p.number) or 0) <= number for p in e.pins))):
        return False
    pin = next((p for p in e.pins if land_number(p.number) == number), None)
    if pin is not None and pin.name and not pin.name.strip().isdigit():
        return _SLUG_NET.fullmatch(pin.name.strip()) is None
    return named == number or in_rows


def stated_exposed_number(e: FootprintExtraction, lands: Lands) -> str | None:
    """The exposed pad's number where the reading gives one: its own, that of a piece
    in ``pads[]``, or that of its pin. The number of a lost lead is none."""
    ep = e.exposed_pad
    if ep is not None and (own := land_number(ep.number)) is not None:
        return None if is_lost_lead(e, lands, own, stated=True) else str(own)
    pieces = lands.exposed
    if ep is not None:
        body = Pad(number="", position_mm=ep.position_mm, size_mm=ep.size_mm, shape="rect")
        pieces = [p for p in lands.exposed if pad_gap(p, body) <= _TOUCH_MM]
    numbered = {n for p in pieces if (n := land_number(p.number)) is not None
                and not _is_a_leads(e, lands, p.number)}
    if kept := [n for n in sorted(numbered) if not is_lost_lead(e, lands, n, stated=True)]:
        return str(kept[0])
    pins = {n for p in e.pins
            if p.function == "exposed_pad" and (n := land_number(p.number)) is not None}
    pins -= {land_number(p.number) for p in (*lands.leads, *lands.exposed)}
    return str(pins.pop()) if len(pins) == 1 else None


def own_number(e: FootprintExtraction, lands: Lands) -> str:
    """The exposed pad's number before leads that share its land are looked at."""
    stated = stated_exposed_number(e, lands)
    if stated is not None:
        return stated
    leads = {n for p in lands.leads if (n := land_number(p.number)) is not None}
    cut = cut_lead(e, leads)
    if cut is not None:                     # leads 1 and 3 of a DPAK: the tab is pad 2
        return str(cut)
    counted = leads == set(range(1, e.pin_count)) and len(leads) > 1
    number = e.pin_count if counted else max([e.pin_count, *leads]) + 1
    taken = {land_number(p.number) for p in lands.exposed}
    while (number in taken and not counted) or is_lost_lead(e, lands, number):
        number, counted = number + 1, False
    return str(number)


def _is_first(e: FootprintExtraction, lands: Lands, label: str, place: int, *,
              alone: bool) -> bool:
    """Whether the land ``label`` of ``pads[]`` is part of the first exposed pad. EP2
    beside EP1 is another net, unless it touches it."""
    ep = e.exposed_pad
    if ep is None:
        return place == 0
    own, text = (ep.number or "").strip().upper(), label.strip().upper()
    body = Pad(number="", position_mm=ep.position_mm, size_mm=ep.size_mm, shape="rect")
    if text == own or any(pad_gap(p, body) <= _TOUCH_MM for p in lands.exposed
                          if p.number == label):
        return True
    further = text[-1:].isdigit() and text != "0" and (own != "" or not text.endswith("1"))
    return not further and (alone or (own == "" and place == 0))


def _is_a_leads(e: FootprintExtraction, lands: Lands, label: str) -> bool:
    """Whether the number in ``label``, "9 (EP)", is that of a lead away from the pad. The
    tab of an SOT-223 does have the number of its middle lead."""
    if is_tab_family(e.package_family.strip()):
        return False
    own = [p for p in lands.exposed if p.number == label]
    leads = [p for p in lands.leads if land_number(p.number) == land_number(label)]
    return bool(leads) and all(pad_gap(p, q) > ROW_TOL_MM for p in own for q in leads)


def exposed_numbers(e: FootprintExtraction) -> dict[str, str]:
    """``{label in the reading: number in the footprint}`` of the exposed lands that
    ``pads[]`` lists. Only labels without a number (EP, PAD) change."""
    lands = sort_lands(e)
    labels = list(dict.fromkeys(p.number for p in lands.exposed))
    if not labels:
        return {}
    first = own_number(e, lands)
    words = [n for n in labels if land_number(n) is None]
    out = {n: str(own) for n in labels if (own := land_number(n)) is not None
           and not is_lost_lead(e, lands, own, stated=True)
           and not _is_a_leads(e, lands, n)}
    words += [n for n in labels if n not in out and n not in words]
    free = max([e.pin_count, int(first), *(int(n) for n in out.values())]) + 1
    for i, n in enumerate(words):
        if _is_first(e, lands, n, i, alone=len(words) == 1):
            out[n] = first
        else:
            out[n] = str(free)
            free += 1
    return out


def exposed_pad_number(e: FootprintExtraction) -> str | None:
    """The number of the exposed pad, or None when the footprint has none.

    The datasheet's own number wins, wherever the reading has it. Otherwise it is one
    past the highest lead (KiCad's convention: pad 9 on an SO-8 PowerPAD), so a label
    such as ``EP`` or ``PAD`` becomes a number the symbol and footprint both use. Where
    leads share its land it has the lowest of their numbers (:mod:`.joined_leads`)."""
    if _NO_EXPOSED_LAND.match(e.package_family.strip().upper()):
        return None
    lands = sort_lands(e)
    if e.exposed_pad is None and not lands.exposed:
        return None
    from silkroute.parts.extraction.joined_leads import joined_leads
    number = own_number(e, lands)
    return joined_leads(e).get(number, number)


def exposed_labels(e: FootprintExtraction) -> dict[str, str]:
    """``{label of an exposed pad, in capitals: its number in the footprint}``, for the
    lands of ``pads[]`` and for ``exposed_pad`` itself (Nexperia's ``mb``, ``GND``)."""
    out = {label.strip().upper(): n for label, n in exposed_numbers(e).items()}
    own = ((e.exposed_pad and e.exposed_pad.number) or "").strip().upper()
    if own and (number := exposed_pad_number(e)) is not None:
        out.setdefault(own, number)
    return out


__all__ = ["Lands", "cut_lead", "exposed_labels", "exposed_numbers", "exposed_pad_number",
           "is_exposed_label", "is_lost_lead", "is_mount_label", "land_number", "lands_between",
           "own_number", "sort_lands", "stated_exposed_number"]
