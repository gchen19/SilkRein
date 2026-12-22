"""Two footprints with the same copper under other numbers (#575).

A pad number is a name, and packages exist whose lands two libraries name differently
without either being wrong:

* the tab of a DPAK is lead 2 for one vendor and pin 4 for the next
  (:func:`tab_number`);
* KiCad's VSONP-8 numbers the terminals of a power MOSFET, the three source leads 1, 1
  and 1, where the datasheet counts them (:func:`grouped_numbers`);
* the ends of a chip LED or a capacitor are + and - instead of 1 and 2
  (:func:`named_ends`).

Neither is a contradiction, and neither confirms the part: a person has to compare the
numbers. What does not fall under this is a tab on the number of a lead that stands
beside it. That joins two nets.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from silkroute.parts.footprints.diff import (
    CRITICAL,
    _around,
    _covered,
    _exposed,
    _Land,
    _lands,
    diff_footprint,
)
from silkroute.parts.footprints.pad_land import Box, land_box
from silkroute.parts.footprints.parse import Footprint

# Leads this close to one line are a row, and a lead this close to the tab's middle is
# the one that is part of it.
_LINE_MM = 0.3
# Share of the smaller of two lands that has to coincide.
_SAME_PLACE = 0.6


def _middle(b: Box) -> tuple[float, float]:
    return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2


def _area(b: Box) -> float:
    return (b[2] - b[0]) * (b[3] - b[1])


def _agree(gen: Footprint, ref: Footprint) -> bool:
    return not diff_footprint(gen, ref).mismatches(CRITICAL)


def _renumbered(fp: Footprint, number: str, new: str, box: Box | None = None) -> Footprint:
    """``fp`` with the pads called ``number`` (those inside ``box``) called ``new``."""
    def within(pad_box: Box) -> bool:
        x, y = _middle(pad_box)
        return box is None or (box[0] <= x <= box[2] and box[1] <= y <= box[3])
    return replace(fp, pads=[
        replace(p, number=new) if p.number == number and within(land_box(p)) else p
        for p in fp.pads])


# --- the tab --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Tab:
    number: str
    box: Box
    beside: frozenset[str]          # leads that stand apart from the tab's middle


def _tab(fp: Footprint) -> _Tab | None:
    """The tab of a package with all its leads in one row, opposite the tab. An exposed
    pad between two rows, or inside a square of leads, is none."""
    pieces = [(n, b) for n, land in _lands(fp.pads).items() for b in land.pieces]
    if len(pieces) < 3:
        return None
    number, box = max(pieces, key=lambda p: _area(p[1]))
    leads = [(n, _middle(b)) for n, b in pieces if b != box]
    at = _middle(box)
    for axis in (0, 1):
        line = [p[axis] for _, p in leads]
        if max(line) - min(line) <= _LINE_MM and abs(at[axis] - line[0]) > _LINE_MM:
            return _Tab(number, box, frozenset(
                n for n, p in leads if abs(p[1 - axis] - at[1 - axis]) > _LINE_MM))
    return None


# KiCad's TO-263-7 of a SiC transistor has its lead 4 apart from the tab.
_JOINED_LEADS = (3, 5)


def tab_and_middle(fp: Footprint) -> tuple[str, str] | None:
    """The numbers of the tab and of the lead that is one piece of metal with it, the
    middle one of three or five leads. That lead may be cut off and have no land. None
    for a package without such a pair."""
    tab = _tab(fp)
    if tab is None:
        return None
    lands = _lands(fp.pads)
    leads = {int(n) for n, land in lands.items() if n.isdigit() and (
        n != tab.number or len(land.pieces) > 1)}
    places = max(leads, default=0)
    middle = (places + 1) // 2
    if places not in _JOINED_LEADS or set(range(1, places + 1)) - leads - {middle} or (
            str(middle) in tab.beside or tab.number in tab.beside):
        return None
    return tab.number, str(middle)


def tab_number(gen: Footprint, ref: Footprint) -> tuple[str, str] | None:
    """``(number here, number there)`` when the two packages differ in nothing critical
    but the number of their tab, and both are numbers a tab can have: one of its own, or
    that of the lead in its middle. None for a tab on another lead's number."""
    mine, theirs = _tab(gen), _tab(ref)
    if mine is None or theirs is None or mine.number == theirs.number:
        return None
    if mine.number in mine.beside | theirs.beside:
        return None
    if not _agree(_renumbered(gen, mine.number, theirs.number, mine.box), ref):
        return None
    return mine.number, theirs.number


# --- two ends with names --------------------------------------------------------------

def named_ends(gen: Footprint, ref: Footprint) -> list[str] | None:
    """The names of a two-pad part's ends when the reference numbers them and nothing
    else is critical. Which of them is 1 is not the same for an LED and a capacitor."""
    mine, theirs = sorted(_lands(gen.pads)), sorted(_lands(ref.pads))
    if len(mine) != 2 or theirs != ["1", "2"] or any(n.isdigit() for n in mine):
        return None
    ends = dict(zip(mine, theirs, strict=True))
    return mine if _agree(_merged(gen, ends), ref) else None


# --- one number for several leads -----------------------------------------------------

def _placed(lands: Mapping[str, _Land]) -> list[tuple[str, tuple]]:
    """Every separate land as ``(number, (centre, size))`` about the middle of all."""
    cx, cy = _middle(_around(land.box for land in lands.values()))
    return [(n, ((x - cx, y - cy), (b[2] - b[0], b[3] - b[1])))
            for n, land in lands.items() for b in land.pieces for x, y in [_middle(b)]]


def _groups(fine: Mapping[str, _Land], coarse: Mapping[str, _Land]) -> dict[str, str] | None:
    """``{number in fine: number in coarse}`` of the lands in the same place, None when
    one lies on two numbers, or on none, or a number of ``coarse`` has nothing."""
    out: dict[str, str] = {}
    there = _placed(coarse)
    for n, at in _placed(fine):
        on = {m for m, other in there if _covered(at, other) >= _SAME_PLACE}
        if len(on) != 1 or out.setdefault(n, *on) not in on:
            return None
    return out if set(out.values()) == set(coarse) else None


def _in_order(groups: Mapping[str, str]) -> bool:
    """Do the terminals follow each other as the leads do: 1, 1, 1, 2, 3?"""
    if not all(n.isdigit() and m.isdigit() for n, m in groups.items()):
        return False
    said = [int(groups[n]) for n in sorted(groups, key=int)]
    return said == sorted(said)


def _one_terminal_each(groups: Mapping[str, str], names: Mapping[str, str]) -> bool | None:
    """Whether the leads that share a number have one name, which no other lead has.
    None when the names do not say: P1, P2 and P3 may be one terminal."""
    said: dict[str, list[str]] = {}
    for n, m in groups.items():
        said.setdefault(m, []).append(names.get(n, "").strip().upper())
    shared = {m: set(group) for m, group in said.items() if len(group) > 1}
    if any(name and name in other for m, group in shared.items() for name in group
           for k, other in said.items() if k != m):
        return False
    return True if all(len(g) == 1 and "" not in g for g in shared.values()) else None


def _merged(fp: Footprint, groups: Mapping[str, str]) -> Footprint:
    return replace(fp, pads=[replace(p, number=groups.get(p.number, p.number))
                             for p in fp.pads])


def _shared(groups: Mapping[str, str]) -> list[str]:
    """``["1, 2, 3 are 1"]``: the leads that have one number on the other side."""
    said: dict[str, list[str]] = {}
    for n, m in groups.items():
        said.setdefault(m, []).append(n)
    return [f"{', '.join(_sorted(ns))} are {m}" for m, ns in said.items() if len(ns) > 1]


def _sorted(numbers: Iterable[str]) -> list[str]:
    return sorted(numbers, key=lambda n: (not n.isdigit(), int(n) if n.isdigit() else 0, n))


def grouped_numbers(gen: Footprint, ref: Footprint,
                    names: Mapping[str, str] | None = None) -> str | None:
    """What to say when the copper is the reference's and only one of the two gives
    several lands one number; None when that is not all.

    A lead on the wrong terminal shows in the order of the numbers, or in ``names``,
    the symbol's ``{number: name}``: a source among the gates."""
    g, r = _lands(gen.pads), _lands(ref.pads)
    if len(g) > len(r) and len(r) > 1 and (groups := _groups(g, r)):
        named = _one_terminal_each(groups, names or {})
        fits = named if named is not None else _in_order(groups)
        # that a lead apart from the tab is its net too is no numbering of leads
        big = max(r, key=lambda n: max(map(_area, r[n].pieces)))
        tied = len(r[big].pieces) > 1 and sum(m == big for m in groups.values()) > 1
        if fits and not tied and _agree(_merged(gen, groups), ref):
            return "numbers the terminals and not the leads: " + "; ".join(_shared(groups))
    if len(r) > len(g) > 1 and (groups := _groups(r, g)):
        # one piece of copper with the slug, or two pins with one number, which is a short
        whole = all(len(g[m].pieces) == 1 for m in groups.values()
                    if sum(v == m for v in groups.values()) > 1)
        slug = {groups[n] for n in _exposed(r)}
        joined = {m for m in groups.values() if sum(v == m for v in groups.values()) > 1}
        if whole and joined <= slug and _in_order(groups) and _agree(gen, _merged(ref, groups)):
            return ("has lands of their own for leads that are one with the slug here: "
                    + "; ".join(_shared(groups)))
    return None


__all__ = ["grouped_numbers", "named_ends", "tab_and_middle", "tab_number"]
