"""A catalog pad's ``custom`` shape: its primitives, carried to the board (#183).

A KiCad ``custom`` pad is an ANCHOR (its ``(size …)``, often a few µm) plus the
shapes under ``(primitives …)``, drawn in the pad's own frame; the land is
their union. A catalog entry's ``pads`` are ``(number, (x, y), (w, h))``, so
an ingested custom pad kept only its anchor: tps56a37's comb pad 8 reached the
board as a 5 µm dot. The entry now carries the shape beside the pad::

    entry["pad_primitives"] = {number: [(x, y, options_text, primitives_text), ...]}

one row per numbered custom pad. ``(x, y)`` is that pad's row in ``pads`` (a
number may have several apertures); ``options_text`` is the source's
``(options …)`` node or ``""``, and ``primitives_text`` its ``(primitives …)``
node, both as S-expression text. The catalog emitter writes a ``custom`` pad
from them (:func:`silkroute.layout.authoring.pcb.sexpr_emit._emit_pad`).

The catalog writes a pad's angle as the footprint's rotation and nothing else
(a catalog pad has no angle of its own: a 90° rect pad has its size swapped).
So a custom pad's own angle is turned INTO its primitives here: every point
goes to ``R(-A)·p``, the rule KiCad applies to a pad drawn at ``A`` degrees
(:func:`.pad_offsets.local_shape_offset`). The anchor's ``(w, h)`` is swapped
at a quarter turn like any other catalog pad. Pad offsets stay footprint-local;
the footprint's own rotation is the outer ``(at …)``'s, never baked in.

A back-side part's entry mirrors the rows' centres and the primitives with
them (:func:`flip_rows`, KiCad's flip of the shape in the pad's frame).

Two source forms are normalised so KiCad reads the land the source drew:

* a ``gr_poly`` with no ``(fill …)`` (a legacy file, which predates the token)
  gets ``(fill yes)``, as ``kicad-cli fp upgrade`` writes the same pad (KiCad
  10 fills it either way, measured; the token says so to every other reader);
* a ``gr_rect`` turned by an angle that is not a quarter turn becomes the
  ``gr_poly`` of its four corners (a ``gr_rect`` is axis-aligned).

A primitive this module does not know is carried as is, its points turned,
with a warning; a custom pad with no primitives warns that its land is the
anchor alone.
"""
from __future__ import annotations

import copy

import sexpdata
from silkroute.core import sexpr
from silkroute.parts.authoring.pcb.pad_offsets import local_shape_offset

__all__ = ["KEY", "custom_pad_row", "flip_rows", "indent", "row_for"]

KEY = "pad_primitives"

# The primitive kinds KiCad writes under a custom pad.
_KNOWN = frozenset({"gr_poly", "gr_line", "gr_arc", "gr_circle", "gr_rect",
                    "gr_curve", "gr_bbox", "gr_vector"})
# Children that are one pad-local point.
_POINT_TAGS = frozenset({"start", "end", "mid", "center", "xy"})
# Two centres are the same pad when they agree to this (mm).
_SAME_MM = 1e-9
_QUARTER_EPS_DEG = 1e-6


def _dump(node, level: int) -> str:
    from silkroute.parts.authoring.library_footprint import _dump_node
    return _dump_node(node, level)


def _turn_points(node: list, angle: float) -> None:
    """Every pad-local point under ``node`` turned by the pad angle, in place."""
    tag = sexpr.tag_of(node)
    if tag in _POINT_TAGS and len(node) >= 3:
        x, y = local_shape_offset((float(node[1]), float(node[2])), angle)
        node[1], node[2] = round(x, 6) + 0.0, round(y, 6) + 0.0
        return
    for child in node[1:]:
        if isinstance(child, list):
            _turn_points(child, angle)


def _rect_as_poly(node: list) -> list:
    """A ``gr_rect`` as the ``gr_poly`` of its four corners, other children kept."""
    start, end = sexpr.first(node, "start"), sexpr.first(node, "end")
    x0, y0 = float(start[1]), float(start[2])
    x1, y1 = float(end[1]), float(end[2])
    sym = sexpdata.Symbol
    pts = [sym("pts")] + [[sym("xy"), x, y]
                          for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    rest = [c for c in node[1:]
            if not (isinstance(c, list) and sexpr.tag_of(c) in ("start", "end"))]
    return [sym("gr_poly"), pts, *rest]


def _normalise(node: list, angle: float, number: str,
               warnings: list[str]) -> list:
    tag = sexpr.tag_of(node) or "?"
    if tag not in _KNOWN:
        warnings.append(
            f"pad {number}: custom-pad primitive {tag!r} is not one this "
            f"emitter knows; carried as written, check the land on the board")
    quarter = abs(angle - 90.0 * round(angle / 90.0)) <= _QUARTER_EPS_DEG
    if tag == "gr_rect" and not quarter:
        node = _rect_as_poly(node)
        tag = "gr_poly"
    if tag == "gr_poly" and sexpr.first(node, "fill") is None:
        node.append([sexpdata.Symbol("fill"), sexpdata.Symbol("yes")])
    if angle:
        _turn_points(node, angle)
    return node


def custom_pad_row(pad) -> tuple[tuple | None, list[str]]:
    """``((x, y, options_text, primitives_text), warnings)`` for one parsed
    :class:`silkroute.parts.footprints.parse.Pad` of shape ``custom``; the row
    is ``None`` (and a warning says so) when the pad draws no primitive."""
    warnings: list[str] = []
    prims = pad.primitives
    shapes = [c for c in (prims or [])[1:] if isinstance(c, list)]
    if not shapes:
        w, h = pad.size_mm
        warnings.append(
            f"pad {pad.number}: custom pad with no primitives; its land is the "
            f"{w:g} x {h:g} mm anchor alone")
        return None, warnings
    angle = pad.rotation_deg % 360.0
    out = [sexpdata.Symbol("primitives")]
    out += [_normalise(copy.deepcopy(s), angle, pad.number, warnings) for s in shapes]
    options = _dump(pad.pad_options, 0) if pad.pad_options else ""
    x, y = pad.position_mm
    return (float(x), float(y), options, _dump(out, 0)), warnings


def flip_rows(rows_by_number: dict) -> dict:
    """``pad_primitives`` as a back-side part's entry stores it: centres and
    primitive points with ``y`` negated (:func:`.back_side.flip_node`)."""
    from silkroute.parts.authoring.pcb.back_side import flip_node, mirror_point

    out: dict = {}
    for num, rows in rows_by_number.items():
        flipped = []
        for x, y, options, prims in rows:
            node = sexpr.loads(prims)
            flip_node(node)
            flipped.append((*mirror_point((x, y)), options, _dump(node, 0)))
        out[num] = flipped
    return out


def row_for(entry: dict, number: str, pos: tuple[float, float]) -> tuple | None:
    """The ``pad_primitives`` row of pad ``number`` at footprint-local ``pos``."""
    for row in (entry.get(KEY) or {}).get(number, ()):
        if abs(row[0] - pos[0]) <= _SAME_MM and abs(row[1] - pos[1]) <= _SAME_MM:
            return row
    return None


def indent(text: str, level: int) -> str:
    """S-expression ``text`` (from :func:`custom_pad_row`) re-indented to ``level`` tabs."""
    return _dump(sexpr.loads(text), level)
