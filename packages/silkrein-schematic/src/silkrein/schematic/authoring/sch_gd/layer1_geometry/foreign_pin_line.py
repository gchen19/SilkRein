"""#913: a foreign pin's DRAWN line, its whole length, as a keep-out for a late repair.

``maze_obstacles`` boxes one pitch (2.54 mm) of every foreign pin, tip inward. A
symbol with longer pins — KiCad's USB-C receptacles draw 5.08 mm — leaves a free
column between that box and the body, and a detour round the body takes it: down
the pin column, across every pin on that side. ``member_body_repair`` runs after
the passes that take wires off pins, on a score that does not count a wire over a
pin, so it asks this module twice: for the boxes its router must keep out of, and
whether the shape it found touches a pin line anyway.
"""
from __future__ import annotations

from collections.abc import Iterable
from itertools import pairwise

from .ship_grid import _ship_variants
from .wire_cleanup import _pin_stub_seg

_XY = tuple[float, float]
_BBox = tuple[float, float, float, float]
_Seg = tuple[_XY, _XY]

_PAD_MM = 0.5          # ``maze_obstacles``' margin: half a grid step short of the next track
_DEFAULT_LEN_MM = 2.54  # a pin whose owner's body is unknown
_TOL = 1e-3


def _line_along_outward(tip: _XY, outward: _XY, body: _BBox | None) -> _Seg:
    """``tip`` inward to the body edge it faces, for a tip that is not squarely
    outside one edge (a corner pin, or one drawn inside its own box)."""
    ox, oy = outward
    reach = _DEFAULT_LEN_MM
    if body is not None:
        gap = (tip[0] - body[2] if ox > 0 else body[0] - tip[0] if ox < 0
               else tip[1] - body[3] if oy > 0 else body[1] - tip[1])
        if gap > 0:
            reach = gap
    return (tip, (tip[0] - ox * reach, tip[1] - oy * reach))


def foreign_pin_lines(pin_tips: dict[tuple[str, str], _XY], own: Iterable,
                      ref_bboxes: dict[str, _BBox], pin_outward: dict) -> list[_Seg]:
    """The drawn line, tip to body edge, of every pin that is not in ``own``."""
    own = set(own)
    out = []
    for key, tip in pin_tips.items():
        if key in own:
            continue
        body = ref_bboxes.get(key[0])
        line = _pin_stub_seg(tip, body) if body is not None else None
        if line is None:
            outward = pin_outward.get((round(tip[0], 3), round(tip[1], 3)))
            line = _line_along_outward(tip, outward, body) if outward else None
        if line is not None:
            out.append(line)
    return out


def pin_line_boxes(lines: Iterable[_Seg]) -> list[_BBox]:
    """``lines`` as router obstacles."""
    return [(min(a[0], b[0]) - _PAD_MM, min(a[1], b[1]) - _PAD_MM,
             max(a[0], b[0]) + _PAD_MM, max(a[1], b[1]) + _PAD_MM) for a, b in lines]


def _touch(s: _Seg, t: _Seg) -> bool:
    """Two axis-aligned segments share a point (a crossing, a tee or an overlap)."""
    return all(min(s[0][ax], s[1][ax]) <= max(t[0][ax], t[1][ax]) + _TOL
               and min(t[0][ax], t[1][ax]) <= max(s[0][ax], s[1][ax]) + _TOL
               for ax in (0, 1))


def touches_pin_line(points: list[_XY], lines: list[_Seg]) -> bool:
    """Whether the polyline, as it lies or as the serializer may write it, touches
    any of ``lines`` anywhere: across it, along it, or with a corner on it."""
    return any(_touch(seg, line) for shape in _ship_variants(points)
               for seg in pairwise(shape) for line in lines)
