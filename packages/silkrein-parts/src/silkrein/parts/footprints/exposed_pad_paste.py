"""Copper, paste windows and thermal vias of an exposed pad (#573).

One paste opening the size of a thermal pad prints too much solder: the part
floats on it and the outer joints open. KiCad's stock parts split the opening into
windows that cover about two thirds of the land, on unnumbered paste-only pads,
and so does :func:`add_exposed_pad`. The copper pad itself carries no paste.

A solder-mask-defined pad has copper that reaches under the mask (#736). Its opening
is then a pad of its own on ``F.Mask``, as in KiCad's ``..._EP3.4x9.7mm_Mask...`` parts,
and the paste and the vias stay inside it.

With ``thermal_vias`` the land also gets plated holes between the windows and a
land on the back, all with the pad's number. The default hole is 0.3 mm in a
0.6 mm pad; the 0.2 mm of the stock libraries is below several fabs' minimum
(#548).
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from silkrein.parts.footprints.writer import Footprint, Pad

#: Share of the land the paste covers.
PASTE_COVERAGE = 0.65
#: Largest paste window pitch, mm.
WINDOW_PITCH_MM = 1.2
#: Smallest window pitch that still leaves room for a via between the windows.
VIA_WINDOW_PITCH_MM = 0.8
VIA_DRILL_MM = 0.3
VIA_PAD_MM = 0.6
#: Paste stays this far from the wall of a via hole.
PASTE_TO_HOLE_MM = 0.02


def _count(side: float, with_vias: bool) -> int:
    n = max(1, math.ceil(side / WINDOW_PITCH_MM - 1e-6))
    if with_vias and n == 1 and side >= 2 * VIA_WINDOW_PITCH_MM:
        n = 2
    return n


def _grid(n: int, side: float) -> list[float]:
    return [round((k - (n - 1) / 2) * side / n, 4) for k in range(n)]


def _crossings(n: int, side: float) -> list[float]:
    """The lines between the windows; the centre line when there is one window."""
    return [round((k - n / 2) * side / n, 4) for k in range(1, n)] or [0.0]


def add_exposed_pad(fp: Footprint, number: str | int, x: float, y: float, w: float, h: float, *,
                    mask_opening_mm: Sequence[float] | None = None,
                    thermal_vias: bool = False, via_drill_mm: float = VIA_DRILL_MM,
                    via_pad_mm: float = VIA_PAD_MM) -> str | None:
    """Append the exposed pad ``number`` (``w`` x ``h`` at ``x, y``) to ``fp``.
    ``mask_opening_mm`` is a solder mask opening smaller than that copper.

    Returns a sentence when thermal vias were asked for but do not fit, and adds
    it to ``fp.notes`` for a caller that only gets the finished footprint."""
    copper = Pad(number=number, type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
                 at=[x, y], size=[w, h], layers=["F.Cu"] if mask_opening_mm else ["F.Cu", "F.Mask"])
    copper.kicad_property = "pad_prop_heatsink"
    fp.append(copper)
    copper_size = [w, h]
    if mask_opening_mm:
        w, h = mask_opening_mm              # what can be soldered
        fp.append(Pad(number="", type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
                      at=[x, y], size=[w, h], layers=["F.Mask"]))

    nx, ny = _count(w, thermal_vias), _count(h, thermal_vias)
    vias = thermal_vias and nx * ny > 1 and min(w, h) >= via_pad_mm + 0.1
    scale = math.sqrt(PASTE_COVERAGE)
    win = [w / nx * scale, h / ny * scale]
    if vias:
        # Between two windows the hole needs its full width, at a crossing of
        # four only the corners have to stand clear of it.
        reach = via_drill_mm + 2 * PASTE_TO_HOLE_MM
        gap = reach if 1 in (nx, ny) else reach / math.sqrt(2)
        win = [min(size, side / n - gap) if n > 1 else size
               for size, side, n in zip(win, (w, h), (nx, ny), strict=True)]
    for dx in _grid(nx, w):
        for dy in _grid(ny, h):
            fp.append(Pad(number="", type=Pad.TYPE_SMT, shape=Pad.SHAPE_ROUNDRECT,
                          at=[round(x + dx, 4), round(y + dy, 4)],
                          size=[round(win[0], 3), round(win[1], 3)], layers=["F.Paste"]))
    if not vias:
        if thermal_vias:
            note = (f"thermal vias are recommended but do not fit a {w:g} x {h:g} mm "
                    f"exposed pad; none were placed")
            fp.notes.append(note)
            return note
        return None
    for dx in _crossings(nx, w):
        for dy in _crossings(ny, h):
            fp.append(Pad(number=number, type=Pad.TYPE_THT, shape=Pad.SHAPE_CIRCLE,
                          at=[round(x + dx, 4), round(y + dy, 4)], size=[via_pad_mm, via_pad_mm],
                          drill=via_drill_mm, layers=["*.Cu"]))
    fp.append(Pad(number=number, type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
                  at=[x, y], size=copper_size, layers=["B.Cu"]))
    return None


__all__ = ["PASTE_COVERAGE", "VIA_DRILL_MM", "VIA_PAD_MM", "add_exposed_pad"]
