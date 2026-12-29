"""TO-220 and TO-247 parts that lie on the board (#884).

CERN names the way the leads are formed by a suffix, ``TO-220-2-H`` or
``TO-247-hflip``; KiCad writes it out. The tab's mounting hole is plated and has a
number in some libraries and is a plain hole in KiCad's. That number is no lead.
"""
from __future__ import annotations

import re
from dataclasses import replace

from silkrein.parts.footprints.parse import Footprint, Pad

_FORM = re.compile(r"(TO-?(?:\d{3}|3P)[^_]*?)-(HFLIP|H|V)(?:_[A-Z])?", re.IGNORECASE)
#: Mirrored about the leads, the part lies on its face: KiCad's TabUp.
_KICADS_FORM = {"H": "HORIZONTAL_TABDOWN", "HFLIP": "HORIZONTAL_TABUP", "V": "VERTICAL"}
# A screw goes through it. The holes for the leads of these packages are under 2 mm.
_SCREW_HOLE_MM = 2.5


def spelled_out(name: str) -> str:
    """``TO-220-2-H`` as ``TO-220-2_HORIZONTAL_TABDOWN``; other names as they are."""
    m = _FORM.fullmatch(name)
    return f"{m[1]}_{_KICADS_FORM[m[2].upper()]}" if m else name


def lies_flat(name: str) -> bool:
    return "HORIZONTAL_TAB" in name.upper()


def _is_tab_hole(pad: Pad) -> bool:
    return bool(pad.number and pad.pad_type == "thru_hole"
                and (pad.drill_mm or 0.0) >= _SCREW_HOLE_MM)


def tab_hole_numbers(fp: Footprint) -> list[str]:
    """The numbers that only a mounting hole has, and no lead."""
    leads = {p.number for p in fp.pads if not _is_tab_hole(p)}
    return sorted({p.number for p in fp.pads if _is_tab_hole(p)} - leads)


def leads_on_the_tab(fp: Footprint) -> list[str]:
    """The numbers that a lead shares with a mounting hole: the tab is on that lead's net."""
    holes = {p.number for p in fp.pads if _is_tab_hole(p)}
    return sorted(holes - set(tab_hole_numbers(fp)))


def with_plain_tab_hole(fp: Footprint) -> Footprint:
    """``fp`` with its mounting holes as KiCad draws them: no copper and no number."""
    return replace(fp, pads=[
        replace(p, number="", pad_type="np_thru_hole", size_mm=(p.drill_mm, p.drill_mm))
        if _is_tab_hole(p) else p for p in fp.pads])


def tab_side(fp: Footprint) -> int:
    """On which side of the leads, going from the first to the last, the mounting hole
    is: 1 or -1, whichever way the footprint is turned, and 0 when that is not clear."""
    leads = sorted((p for p in fp.pads if p.number.isdigit() and not _is_tab_hole(p)),
                   key=lambda p: int(p.number))
    holes = [p for p in fp.pads if _is_tab_hole(p) or (
        p.pad_type == "np_thru_hole" and (p.drill_mm or 0.0) >= _SCREW_HOLE_MM)]
    if len(leads) < 2 or not holes:
        return 0
    (x0, y0), (x1, y1) = leads[0].position_mm, leads[-1].position_mm
    sides = {(turn > 0) - (turn < 0) for turn in (
        (x1 - x0) * (h.position_mm[1] - y0) - (y1 - y0) * (h.position_mm[0] - x0)
        for h in holes)}
    return sides.pop() if len(sides) == 1 else 0


__all__ = ["leads_on_the_tab", "lies_flat", "spelled_out", "tab_hole_numbers", "tab_side",
           "with_plain_tab_hole"]
