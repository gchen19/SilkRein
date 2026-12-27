"""Can solder reach every pad: which pads no mask or paste opening lies over (#859, BF-10).

A pad's own layer list is not the whole answer. KiCad's own footprints draw the copper of
a thermal pad without a mask layer and open it with a second, smaller pad of the same
number, leave its vias under the mask, and draw the stencil windows as pads with no
number or as graphics on ``F.Paste``. So a pad that does not list the layer is open when
an opening from anywhere on the board lies over its copper.

**Mask** is judged per pad NUMBER of a footprint: a number is covered when none of its
pads is open, on any side it has copper on. A solid thermal pad on the back that stays
under the mask, or a tented thermal via, is therefore no finding, and neither is a second
land of one number that alone lacks its opening.

**Paste** is judged per surface-mount pad, except where another pad of its number is
soldered and this one is not meant to be: copper that lists no mask layer of its own (it
joins another pad, or stays covered), and a thermal pad's bare copper on the other side of
the board.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from silkrein.core.analysis.mask_openings import MaskOpenings
from silkrein.core.pad_copper import PadCopper

#: Points tried across a pad on each axis.
_GRID = 9
#: The share of the pad they span: an opening that only grazes the edge opens nothing.
_SPAN = 0.8


class Land(Protocol):
    """What is read of a pad (the stencil review's ``_Pad``)."""

    number: str
    pad_type: str
    size_mm: tuple[float, float]
    rot_deg: float
    layers: tuple[str, ...]
    copper: PadCopper | None

    @property
    def copper_at(self) -> tuple[float, float]: ...


def _outer_sides(pad: Land) -> tuple[str, ...]:
    """``("F",)``, ``("B",)`` or both: the outer sides the pad has copper on."""
    if {"*.Cu", "F&B.Cu"} & set(pad.layers):
        return ("F", "B")
    return tuple(s for s in ("F", "B") if f"{s}.Cu" in pad.layers)


def _holds(pad: Land, x: float, y: float) -> bool:
    from silkrein.analysis.analysis.stencil import _point_in_pad  # lazy: it imports this
    if pad.copper is not None:
        return pad.copper.distance(x, y) <= 0.0
    return _point_in_pad(pad, x, y, tol_mm=0.0)      # type: ignore[arg-type]


def _points(pad: Land) -> list[tuple[float, float]]:
    from silkrein.analysis.analysis.stencil import _rotate_board
    cx, cy = pad.copper_at
    steps = [_SPAN * (i / (_GRID - 1) - 0.5) for i in range(_GRID)]
    out = []
    for u in steps:
        for v in steps:
            dx, dy = _rotate_board(u * pad.size_mm[0], v * pad.size_mm[1], pad.rot_deg)
            out.append((cx + dx, cy + dy))
    return [p for p in out if _holds(pad, *p)] if pad.copper is not None else out


def _lists(pad: Land, kind: str) -> bool:
    """Does the pad's own layer list open the ``Mask`` / ``Paste`` over it?"""
    names = {f"{s}.{kind}" for s in (*_outer_sides(pad), "*", "F&B")}
    return bool(names & set(pad.layers))


def is_open(pad: Land, openings: MaskOpenings) -> bool:
    """Does the pad list the layer, or does an opening lie over its copper, on an outer
    side it has copper on?"""
    if _lists(pad, openings.kind):
        return True
    names = {f"{s}.{openings.kind}" for s in _outer_sides(pad)}
    pts = _points(pad)
    if not pts:
        return False
    box = (min(p[0] for p in pts), min(p[1] for p in pts),
           max(p[0] for p in pts), max(p[1] for p in pts))
    for name in sorted(names):
        for o in openings.near(name, box):
            mid = ((o.bbox[0] + o.bbox[2]) / 2.0, (o.bbox[1] + o.bbox[3]) / 2.0)
            if any(o.contains(*p) for p in pts) or (o.contains(*mid) and _holds(pad, *mid)):
                return True
    return False


def _lands(pads: Sequence[Any]) -> list[Any]:
    """Numbered pads with copper on an outer side; the rest is not soldered to."""
    return [p for p in pads if p.number and _outer_sides(p) and min(p.size_mm) > 0
            and p.pad_type != "np_thru_hole"]


def covered_numbers(pads: Sequence[Any], mask: MaskOpenings) -> tuple[list[str], int]:
    """``(the pad numbers under solder mask, how many numbers there are)`` of one
    footprint."""
    open_by: dict[str, bool] = {}
    for p in _lands(pads):
        open_by[p.number] = open_by.get(p.number) or is_open(p, mask)
    return [n for n, is_it in open_by.items() if not is_it], len(open_by)


def pads_without_paste(pads: Sequence[Any], mask: MaskOpenings, paste: MaskOpenings,
                       *, side: str = "F") -> list[str]:
    """The numbers of the surface-mount pads no stencil opening lies over. ``side`` is
    the side the part is on (``"F"`` / ``"B"``)."""
    lands = _lands(pads)
    missing = [p for p in lands if p.pad_type == "smd" and not is_open(p, paste)]
    if not missing:
        return []
    soldered = {p.number for p in lands if is_open(p, mask)}
    pasted = {p.number for p in lands if p.pad_type == "smd" and is_open(p, paste)}
    return [p.number for p in missing
            if (p.number not in soldered or _lists(p, mask.kind))
            and (side in _outer_sides(p) or p.number not in pasted)]


__all__ = ["covered_numbers", "is_open", "pads_without_paste"]
