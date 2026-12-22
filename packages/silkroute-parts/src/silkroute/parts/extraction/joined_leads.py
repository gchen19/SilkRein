"""Leads that share one land with the slug: 5 x 6 mm power MOSFETs (#573).

A PowerPAK SO-8 or TDSON-8 has eight leads, but the four of the drain are one piece
with the slug, and its land pattern prints one land for all of them. Readings differ:
one land numbered 5, eight lead lands under an overlapping exposed pad, four lands and
an exposed pad. KiCad gives the whole land the lowest of the numbers, and so does
:func:`joined_leads`.

Only the pin names, or a package that is always built this way, say that leads are one
terminal. Without either, an overlap stays the misreading it usually is.
"""
from __future__ import annotations

import re

from silkroute.parts.extraction.exposed_pad import (
    Lands,
    is_exposed_label,
    land_number,
    own_number,
    sort_lands,
)
from silkroute.parts.extraction.models import FootprintExtraction, Pad
from silkroute.parts.extraction.pad_geometry import (
    OVERLAP_TOL_MM,
    median_area,
    pad_area,
    pad_gap,
)

# Packages whose drain leads are always one piece with the slug.
_ALWAYS_JOINED = re.compile(
    r"POWER[-_ ]?PAK|T[DS]{1,2}SON|SUPER[-_ ]?SO|LFPAK|POWER[-_ ]?FLAT|WPAK|PDFN|SO-?8-?FL")
_SPAN = re.compile(r"\d+(?:\s*[-,/&~\u2013]\s*\d+)+")
_DRAIN = re.compile(r"D\d?")
_TERMINALS = (("DRAIN", "D"), ("SOURCE", "S"), ("GATE", "G"),
              ("COLLECTOR", "C"), ("EMITTER", "E"), ("BASE", "B"),
              ("CATHODE", "K"), ("ANODE", "A"))


def is_joined_package(family: str) -> bool:
    """Whether the package's drain leads are always one piece with its slug."""
    return _ALWAYS_JOINED.search(family.upper()) is not None


def span_members(number: str) -> list[int]:
    """The leads a label such as ``5-8`` or ``5,6,7,8`` stands for."""
    if not _SPAN.fullmatch(number.strip()):
        return []
    values = [int(n) for n in re.findall(r"\d+", number)]
    if len(values) == 2 and re.search(r"[-~\u2013]", number):
        values = list(range(values[0], values[1] + 1))
    return values


def terminal(name: str | None) -> str | None:
    """A pin name reduced to its terminal (``Drain`` and ``D`` are one), None when it
    names none."""
    text = re.sub(r"\s+", " ", (name or "").strip().upper())
    if not text or text.isdigit() or is_exposed_label(text):
        return None
    for word, letter in _TERMINALS:
        if m := re.search(rf"\b{word}[-_ ]?(\d?)\b", text):
            return letter + m.group(1)
    return text


def _terminals(e: FootprintExtraction) -> dict[int, str]:
    out: dict[int, str] = {}
    for p in e.pins:
        name = terminal(p.name)
        members = span_members(p.number) or (
            [n] if (n := land_number(p.number)) is not None else [])
        if name:
            out |= dict.fromkeys(members, name)
    return out


def _one_terminal(e: FootprintExtraction, names: dict[int, str], numbers: set[int]) -> bool:
    """Whether the leads ``numbers`` are one terminal, by name or by package."""
    known = {names.get(n) for n in numbers}
    if known == {None}:
        return is_joined_package(e.package_family)
    return len(known) == 1


def _hint_fits(e: FootprintExtraction, name: str | None) -> bool:
    """What the datasheet says of the exposed pad does not name another terminal."""
    hint = terminal(e.exposed_pad.net_hint) if e.exposed_pad else None
    return hint is None or name is None or " " in hint or hint == name


def _touching_groups(lands: list[Pad], big: list[Pad]) -> list[list[Pad]]:
    """Lands of different numbers that overlap a large one, or lie on one point."""
    groups: list[list[Pad]] = []
    for b in big:
        hit = [p for p in lands if p is not b and p.number != b.number
               and pad_gap(p, b) < -OVERLAP_TOL_MM]
        if not hit:
            continue
        group = [b, *hit]
        for g in [g for g in groups if any(p is q for p in g for q in group)]:
            groups.remove(g)
            group = [*g, *(p for p in group if not any(p is q for q in g))]
        groups.append(group)
    return groups


def _number(p: Pad) -> int | None:
    return land_number(p.number)


def _overlapped(e: FootprintExtraction, lands: Lands, body: Pad | None,
                names: dict[int, str]) -> dict[str, str]:
    """Leads drawn one by one over the large land they belong to."""
    leads = list(lands.leads)
    slugs = [*lands.exposed, *([body] if body else [])]
    big = slugs + [p for p in leads if pad_area(p) >= 3 * median_area(leads)]
    stacked = [p for p in leads if any(q is not p and q.position_mm == p.position_mm
                                       and q.size_mm == p.size_mm for q in leads)]
    big += [p for p in stacked if not any(p is q for q in big)]
    out: dict[str, str] = {}
    for group in _touching_groups([*leads, *slugs], big):
        numbers = {n for p in group if (n := _number(p)) is not None
                   and any(p is q for q in leads)}
        others = {n for p in group if (n := _number(p)) is not None} - numbers
        said = {names[n] for n in others if n in names}
        if len(numbers) < 2 or not _one_terminal(e, names, numbers):
            continue
        name = names.get(min(numbers))
        if (name is not None and said - {name}) or (body in group and not _hint_fits(e, name)):
            continue
        # The slug may carry the lowest of the leads' numbers already.
        lowest = min(numbers | {n for n in others if n <= e.pin_count})
        out |= {str(n): str(lowest) for n in (numbers | others) - {lowest}}
    return out


def _carrier(e: FootprintExtraction, names: dict[int, str], n: int,
             carriers: set[int]) -> int | None:
    """The large land that holds the unlisted lead ``n``, or None: then ``n`` is lost.

    An exposed pad under a row of GND or NC leads is no slug, so without a land of the
    same name only a drain, or a package that is always joined, counts."""
    name = names.get(n)
    if name is not None and (same := {c for c in carriers if names.get(c) == name}):
        return min(same)
    below = max((c for c in carriers if c < n), default=min(carriers))
    if name is not None and (below in names or len(carriers) > 1):
        return None
    drain = _DRAIN.fullmatch(name or names.get(below, "")) is not None
    return below if drain or is_joined_package(e.package_family) else None


def _lead_counts(e: FootprintExtraction, names: dict[int, str]) -> list[int]:
    """How many leads there may be. ``pin_count`` may have counted the lands (5), where
    the pin table has all eight leads, and maybe the slug as a ninth."""
    top = max(names, default=0)
    return [n for n in dict.fromkeys((e.pin_count, top - top % 2)) if n % 2 == 0 and n >= 6]


def _unlisted(top: int, e: FootprintExtraction, lands: Lands, body: Pad | None,
              names: dict[int, str], joined: dict[str, str]) -> dict[str, str]:
    """Leads of the second side that the reading leaves out, because their land is the
    slug's. Nothing but large lands may lie there: a lost lead is no joined one."""
    half = top // 2
    if not lands.leads:
        return {}
    area = median_area(list(lands.leads))
    listed = [p for p in (*lands.leads, *lands.exposed) if _number(p) is not None]
    first = {_number(p) for p in listed if _number(p) <= half}
    carriers = {_number(p) for p in listed if _number(p) > half}
    small = {n for n in carriers
             if max(pad_area(p) for p in listed if _number(p) == n) < 2 * area}
    if body is not None:
        carriers.add(int(body.number))
    missing = (set(range(half + 1, top + 1)) - carriers
               - {int(n) for n in joined if n.isdigit()})
    if len(first) < half or small or not carriers or not missing:
        return {}
    groups: dict[int, set[int]] = {}
    for n in missing:
        carrier = _carrier(e, names, n, carriers)
        if carrier is None or (body is not None and not _hint_fits(e, names.get(n))):
            return {}
        groups.setdefault(carrier, {carrier}).add(n)
    if any(len({names[n] for n in g if n in names}) > 1 for g in groups.values()):
        return {}
    return {str(n): str(min(group)) for group in groups.values() for n in group - {min(group)}}


def joined_leads(e: FootprintExtraction) -> dict[str, str]:
    """``{lead number or label: number of the land it is part of}``, empty for a part
    whose leads all have lands of their own."""
    lands = sort_lands(e)
    ep, names = e.exposed_pad, _terminals(e)
    out = {}
    for p in e.pads:
        if members := span_members(p.number):
            out |= {n: str(min(members)) for n in (p.number, *map(str, members))
                    if n != str(min(members))}
    if ep is None and not lands.exposed and not out and len(lands.leads) < 4:
        return {}
    body = None
    if ep is not None:
        body = Pad(number=own_number(e, lands), position_mm=ep.position_mm, size_mm=ep.size_mm,
                   shape="rect")
    out |= _overlapped(e, lands, body, names)
    for top in _lead_counts(e, names):
        if more := _unlisted(top, e, lands, body, names, out):
            return out | more | _slug_pin(e, names, more)
    return out


def _slug_pin(e: FootprintExtraction, names: dict[int, str],
              more: dict[str, str]) -> dict[str, str]:
    """The slug listed once more in the pin table: pin 9 D beside the drain leads 5-8."""
    have = {p.number.strip() for p in e.pads} | set(more)
    land = {names[int(k)]: v for k, v in more.items() if int(k) in names}
    return {str(n): land[name] for n, name in names.items()
            if n > max(map(int, more)) and name in land and str(n) not in have}


__all__ = ["is_joined_package", "joined_leads", "span_members", "terminal"]
