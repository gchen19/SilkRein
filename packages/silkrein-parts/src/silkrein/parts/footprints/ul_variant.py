"""Which footprint of an Ultra Librarian bundle is the part's (#576).

A bundle holds one land per IPC-7351 density: ``X`` (nominal), ``X-L`` (least)
and ``X-M`` (most). In a sorted listing ``X-L`` comes first, so taking the first
file built every part with the tightest lands. The bundle's own symbol names the
nominal one.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import PurePosixPath

_FOOTPRINT = re.compile(r'\(property\s+"Footprint"\s+"([^"]+)"')
_DENSITY = re.compile(r"[-_][LM]$", re.IGNORECASE)


def _stem(member: str) -> str:
    return PurePosixPath(member.replace("\\", "/")).stem


def pick_footprint_member(
    members: Sequence[str], symbol_text: str | None = None,
) -> tuple[str | None, list[str]]:
    """The ``.kicad_mod`` of ``members`` to use, and what to warn about.

    The one the bundle's symbol names, else the nominal density, else the first.
    """
    mods = [m for m in members if m.lower().endswith(".kicad_mod")]
    if not mods:
        return None, []
    named = {n.partition(":")[2] or n for n in _FOOTPRINT.findall(symbol_text or "")}
    for m in mods:
        if _stem(m) in named:
            return m, []
    stems = {_stem(m) for m in mods}
    nominal = [m for m in mods if not _DENSITY.search(_stem(m))]
    with_variants = [
        m for m in nominal
        if any(_DENSITY.sub("", s) == _stem(m) for s in stems if s != _stem(m))]
    pick = (with_variants or nominal or mods)[0]
    base = _DENSITY.sub("", _stem(pick))
    others = sorted({s for s in stems if _DENSITY.sub("", s) != base})
    notes = []
    if _DENSITY.search(_stem(pick)):
        notes.append(
            f"the bundle holds no nominal footprint; {_stem(pick)!r} is a "
            f"least/most density variant")
    if others:
        notes.append(
            f"the bundle holds several footprints and its symbol names none of "
            f"them: {_stem(pick)!r} was taken, not {', '.join(others[:5])}")
    return pick, notes


__all__ = ["pick_footprint_member"]
