"""Packages with a lead left out, under the name of the whole one (#575).

An isolated or a high-voltage part comes in an SOIC-8 without pin 7, and its datasheet
says SOIC-8. A reading that missed a lead looks the same, so the difference is a question.
KiCad has footprints for the usual ones (``SOIC-8-N7``, ``SOIC-16W-12``, ``DIP-5-6``); the
package lookup leaves them out, because a footprint that lost the pin would match them.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from pathlib import Path

from silkroute.parts.footprints import package_reference
from silkroute.parts.footprints.diff import CRITICAL, FootprintFidelityDiff, exposed_lands
from silkroute.parts.footprints.package_reference import PackageCandidate, PackageQuery
from silkroute.parts.footprints.pad_land import has_copper
from silkroute.parts.footprints.parse import Footprint
from silkroute.parts.package_family import same_family

_CUT = re.compile(
    r"(?:^|_)(?P<family>[A-Z]*(?:SO|SOIC|SOP|SOJ|DIP))-\d+W?-N?\d+(-\d+EP)?_(?!.*Socket)")
_LIBRARIES = ("Package_SO", "Package_DIP")
#: No package has more than this share of its leads left out.
_MOST = 1 / 3


def _numbers(fp: Footprint) -> set[str]:
    return {p.number for p in fp.pads if p.number and has_copper(p)}


def cut_leads(fp: Footprint, ref: Footprint, diff: FootprintFidelityDiff,
              symbol: Mapping[str, str] | None) -> list[str]:
    """The leads of ``ref`` that ``fp`` has no land for, when that is all that differs and
    the symbol does without them too. Else empty."""
    if symbol is None or {c.dimension for c in diff.mismatches(CRITICAL)} - {
            "pad_count", "pin_numbers"}:
        return []
    mine, theirs = _numbers(fp), _numbers(ref)
    gone = theirs - mine
    if mine - theirs or gone & (set(symbol) | exposed_lands(ref)) or len(
            gone) > _MOST * len(theirs):
        return []
    return sorted(gone, key=lambda n: (len(n), n))


def kicads_with_the_same_leads(
    fp: Footprint, diff: Callable[[Footprint, Path], FootprintFidelityDiff],
    read: Callable[[Path], Footprint], query: PackageQuery | None = None,
    like: str = "",
) -> list[PackageCandidate]:
    """KiCad's footprints of packages with a lead left out that have the very numbers of
    ``fp`` in the same places. ``query``: only those of its family and number of leads.
    ``like``: only those of the family of this footprint."""
    found, mine = [], _numbers(fp)

    def wanted(family: str) -> bool:
        name = like if query is None else query.family
        return (query is None or query.pins == len(mine)) and (
            same_family(name, family) is True or name.split("-")[0].upper() == family)

    for root in package_reference.footprint_roots():
        for lib in _LIBRARIES:
            for path in sorted((root / f"{lib}.pretty").glob("*-*-*_*.kicad_mod")):
                m = _CUT.search(path.stem)
                if m is None or not wanted(m["family"]):
                    continue
                ref = read(path)
                if _numbers(ref) == mine and not diff(fp, path).mismatches(CRITICAL):
                    found.append(PackageCandidate(f"{lib}:{path.stem}", path, 0.0))
    return found


__all__ = ["cut_leads", "kicads_with_the_same_leads"]
