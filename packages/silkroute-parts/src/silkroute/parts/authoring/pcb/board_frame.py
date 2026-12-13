"""Footprint children a board file stores in BOARD coordinates (SR-3511).

Almost everything inside a ``(footprint …)`` block of a ``.kicad_pcb`` is in
the footprint's own frame: pads, ``fp_*`` graphics, texts. KiCad moves them by
the footprint's ``(at x y rot)`` when it reads the file. Two kinds of child
are not: a rule area / keep-out ``(zone …)`` and KiCad 10's ``(point …)``
items are written in board coordinates, already moved and rotated, and KiCad
reads them where the file says.

A library ``.kicad_mod`` draws them around the footprint's own origin — which
is the same thing only for a part at the board origin, unrotated. Copied as
they are, a module's antenna keep-out or a connector's via keep-out sits at the
corner of the page instead of under the part.

The transform is the one KiCad applies to everything else, done here once at
emission (measured against pcbnew placing the same library footprint, 10.0):

    board = part_at + R(-rot) · local              front
    board = part_at + R(-rot) · (local.x, -local.y)  back

with ``rot`` the angle the board file stores for the part on either side — the
back-side convention of :mod:`.back_side`. Layers are not touched here;
:func:`.back_side.flip_node` swaps them for a back-side part.
"""
from __future__ import annotations

import math

from silkroute.core import sexpr

__all__ = ["BOARD_FRAME_TAGS", "local_to_board", "place_node"]

#: The footprint children stored in board coordinates.
BOARD_FRAME_TAGS = frozenset({"zone", "point"})

# The point-carrying nodes of a zone outline: a vertex, or the three points of
# an arc segment.
_OUTLINE_POINT_TAGS = frozenset({"xy", "start", "mid", "end"})
# The zone children that hold outlines.
_OUTLINE_TAGS = frozenset({"polygon", "filled_polygon"})

# sin / cos of the right angles, exact: a part at 90° must not move a vertex
# by 6e-17 mm and print it as ``-0``.
_RIGHT = {0.0: (1.0, 0.0), 90.0: (0.0, 1.0), 180.0: (-1.0, 0.0), 270.0: (0.0, -1.0)}


def _cos_sin(rot_deg: float) -> tuple[float, float]:
    rot = float(rot_deg) % 360.0
    if rot in _RIGHT:
        return _RIGHT[rot]
    a = math.radians(rot)
    return math.cos(a), math.sin(a)


def local_to_board(local: tuple[float, float], origin: tuple[float, float],
                   rot_deg: float, *, back: bool = False) -> tuple[float, float]:
    """A footprint-local point of the FRONT-side library footprint, where the
    board file stores it for a part at ``origin`` turned ``rot_deg``. Rounded
    to the nanometre, KiCad's own resolution."""
    x, y = float(local[0]), float(local[1])
    if back:
        y = -y
    c, s = _cos_sin(rot_deg)
    bx = round(origin[0] + x * c + y * s, 6)
    by = round(origin[1] - x * s + y * c, 6)
    return (bx + 0.0, by + 0.0)             # never -0.0


def _move(node: list, origin, rot_deg: float, back: bool) -> None:
    if len(node) >= 3 and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                              for v in node[1:3]):
        node[1], node[2] = local_to_board((node[1], node[2]), origin, rot_deg, back=back)


def _move_outline(node: list, origin, rot_deg: float, back: bool) -> None:
    for child in node:
        if not isinstance(child, list):
            continue
        if sexpr.tag_of(child) in _OUTLINE_POINT_TAGS:
            _move(child, origin, rot_deg, back)
        else:
            _move_outline(child, origin, rot_deg, back)


def place_node(node, origin: tuple[float, float], rot_deg: float, *,
               back: bool = False) -> bool:
    """Rewrite a parsed ``zone`` or ``point`` footprint child from the library's
    footprint-local coordinates to board coordinates, in place. Any other node
    is left alone; returns whether ``node`` was one of the two."""
    if not isinstance(node, list):
        return False
    tag = sexpr.tag_of(node)
    if tag == "point":
        at = sexpr.first(node, "at")
        if at is not None:
            _move(at, origin, rot_deg, back)
        return True
    if tag == "zone":
        for child in node:
            if isinstance(child, list) and sexpr.tag_of(child) in _OUTLINE_TAGS:
                _move_outline(child, origin, rot_deg, back)
        return True
    return False
