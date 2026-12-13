"""A catalog pad's drill ``(offset dx dy)``: where its COPPER is (SR-3531).

A pad's ``(at x y)`` is its position: the hole, the node a net lands on. A pad
whose drill carries ``(offset dx dy)`` has its SHAPE moved off that position by
the offset, written in the pad's own frame (SR-3503; KiCad's DRC measures the
copper there). The board-file readers apply it
(:func:`silkroute.core.pad_rect.file_pad_rect`). A catalog entry's ``pads`` are
``(number, (x, y), (w, h))`` at the pad's POSITION, so every reader that built
a copper box from them before the board file existed put an offset pad's
copper on its hole — wrong by the whole offset.

The entry keeps the position (routing, net nodes and the emitter want the
hole) and carries the offset beside it::

    entry["pad_shape_offsets"] = {number: [(x, y, w, h, dx, dy), ...]}

one row per numbered pad with a non-zero offset. ``(x, y)`` and ``(w, h)`` are
that pad's row in ``pads`` (a number may have several apertures, and they need
not share an offset); ``(dx, dy)`` is the displacement of the shape's centre
from the position in FOOTPRINT-LOCAL axes — the file's offset already turned by
the pad's own angle, ``R(-A)·(dx, dy)``, the rule ``file_pad_rect`` applies. A
reader therefore adds it to the pad's centre and then rotates by the footprint
rotation like any other footprint-local point. For a back-side part it is
mirrored with the centres (``y`` negated,
:func:`.back_side.back_entry`).

:func:`copper_pads` is ``pads`` with each centre moved onto its copper; a
reader of pad COPPER iterates that instead of ``entry["pads"]``. A reader of
pad positions (a net's node, a drill, pin order) keeps reading ``pads``.

Only a library entry read from a ``.kicad_mod``
(:func:`..library_footprint.build_catalog_entry`) has offsets: the catalog
families and the entries the catalog emitter writes carry no drill offset in
the file either.
"""
from __future__ import annotations

import math

__all__ = ["copper_pads", "local_shape_offset", "shape_offset", "shape_offsets"]

KEY = "pad_shape_offsets"

# Two rows of ``pads`` are the same aperture when they agree to this (mm).
_SAME_MM = 1e-9
#: An angle this close to a multiple of 90° is that multiple (as
#: :mod:`silkroute.core.pad_rect` reads a file angle).
_QUARTER_EPS_DEG = 1e-6


def local_shape_offset(offset: tuple[float, float],
                       pad_angle_deg: float) -> tuple[float, float]:
    """A pad's drill offset in footprint-local axes: ``R(-A)·(dx, dy)`` for a
    pad drawn at ``A`` degrees inside its footprint. Exact at a quarter turn."""
    ox, oy = float(offset[0]), float(offset[1])
    a = float(pad_angle_deg) % 360.0
    q = round(a / 90.0)
    if abs(a - 90.0 * q) <= _QUARTER_EPS_DEG:
        c, s = ((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, -1.0))[q % 4]
    else:
        r = math.radians(a)
        c, s = math.cos(r), math.sin(r)
    return (ox * c + oy * s + 0.0, -ox * s + oy * c + 0.0)


def shape_offsets(parsed_pads, pads: list) -> dict:
    """The ``pad_shape_offsets`` value for an entry whose ``pads`` list was
    built from ``parsed_pads`` (:class:`silkroute.parts.footprints.parse.Pad`),
    numbered pads only and in the same order."""
    out: dict = {}
    numbered = [p for p in parsed_pads if p.number]
    for p, (num, (x, y), (w, h)) in zip(numbered, pads, strict=True):
        ox, oy = p.shape_offset_mm
        if not (ox or oy):
            continue
        dx, dy = local_shape_offset((ox, oy), p.rotation_deg)
        out.setdefault(num, []).append((x, y, w, h, dx, dy))
    return out


def shape_offset(entry: dict, num, pos, size) -> tuple[float, float]:
    """How far the copper of the ``pads`` row ``(num, pos, size)`` sits from
    ``pos``, footprint-local mm; ``(0, 0)`` for a pad with no drill offset."""
    table = entry.get(KEY)
    if not table:
        return (0.0, 0.0)
    for x, y, w, h, dx, dy in table.get(str(num)) or table.get(num) or ():
        if (abs(x - pos[0]) <= _SAME_MM and abs(y - pos[1]) <= _SAME_MM
                and abs(w - size[0]) <= _SAME_MM and abs(h - size[1]) <= _SAME_MM):
            return (dx, dy)
    return (0.0, 0.0)


def copper_pads(entry: dict):
    """``entry["pads"]`` with every centre on its COPPER: the same
    ``(number, (x, y), (w, h))`` rows, an offset pad's ``(x, y)`` moved by its
    offset. The very ``pads`` list when the entry has no offset pad."""
    pads = entry.get("pads") or ()
    if not entry.get(KEY):
        return pads
    out = []
    for num, pos, size in pads:
        dx, dy = shape_offset(entry, num, pos, size)
        out.append((num, (pos[0] + dx, pos[1] + dy), size) if (dx or dy)
                   else (num, pos, size))
    return out
