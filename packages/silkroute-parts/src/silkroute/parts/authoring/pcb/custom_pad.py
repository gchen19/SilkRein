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

Readers before the board exists (#192). :func:`copper_shapes` is a row's
copper as the board will hold it, footprint-local: the anchor (its rectangle
turned by the entry's ``pad_angles``, or the circle of ``(anchor circle)``)
plus every primitive, read by the same
:func:`silkroute.core.copper_geometry.pad_primitive_shapes` the board readers
(:mod:`silkroute.core.pad_copper`, SR-3462) use. :func:`copper_box` is the
bounding box of that union, for the readers that can only take a box.
"""
from __future__ import annotations

import copy
import functools

import sexpdata
from silkroute.core import sexpr
from silkroute.core.copper_geometry import pad_primitive_shapes
from silkroute.parts.authoring.pcb.pad_offsets import local_shape_offset

__all__ = ["KEY", "copper_box", "copper_shapes", "custom_pad_row", "flip_rows",
           "indent", "row_for", "shapes_box"]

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


@functools.lru_cache(maxsize=1024)
def _pad_centred(options: str, primitives: str, w: float, h: float,
                 angle: float) -> tuple:
    """A row's copper centred on the pad, footprint axes: ``((op, args), ...)``
    with ``op`` ``circle`` ``(cx, cy, r)`` / ``capsule`` ``(a, b, width)`` /
    ``poly`` ``(pts,)``. The anchor comes first."""
    opts = sexpr.loads(options) if options else None
    anchor = sexpr.value_of(opts, "anchor", "circle") if opts is not None else "circle"
    if str(sexpr._sym(anchor) or anchor) == "circle":     # pad_copper's reading
        out = [("circle", (0.0, 0.0, w / 2.0))]
    else:
        out = [("poly", ([local_shape_offset(p, angle) for p in (
            (-w / 2.0, -h / 2.0), (w / 2.0, -h / 2.0),
            (w / 2.0, h / 2.0), (-w / 2.0, h / 2.0))],))]
    node = sexpr.loads(f'(pad "x" smd custom (at 0 0) (size {w!r} {h!r}) {primitives})')
    shapes, _unread = pad_primitive_shapes(node, (0.0, 0.0, 0.0))
    # A kind the reader does not know is not here; the ingest warned about it.
    out += [(s.op, s.args) for s in shapes]
    return tuple(out)


def _moved(shape: tuple, dx: float, dy: float) -> tuple:
    op, args = shape
    if op == "circle":
        return op, (args[0] + dx, args[1] + dy, args[2])
    if op == "capsule":
        a, b, width = args
        return op, ((a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy), width)
    return op, ([(x + dx, y + dy) for x, y in args[0]],)


def copper_shapes(entry: dict, number, pos, size) -> tuple | None:
    """The copper of the ``pads`` row ``(number, pos, size)``, footprint-local
    mm, as ``((op, args), ...)`` (see :func:`_pad_centred`); ``None`` when the
    row is not a custom pad with primitives. Centred on the pad's COPPER: a
    drill ``(offset …)`` moves anchor and primitives alike (SR-3503)."""
    row = row_for(entry, str(number), pos)
    if row is None:
        return None
    from silkroute.parts.authoring.pcb.pad_offsets import shape_offset
    angles = entry.get("pad_angles") or {}
    angle = float(angles.get(str(number)) or angles.get(number) or 0.0)
    dx, dy = shape_offset(entry, number, pos, size)
    local = _pad_centred(row[2], row[3], float(size[0]), float(size[1]), angle)
    return tuple(_moved(s, pos[0] + dx, pos[1] + dy) for s in local)


def shapes_box(shapes) -> tuple[float, float, float, float]:
    """``(x0, y0, x1, y1)`` round ``((op, args), ...)`` shapes."""
    xs: list[float] = []
    ys: list[float] = []
    for op, args in shapes:
        if op == "circle":
            cx, cy, r = args
            xs += (cx - r, cx + r)
            ys += (cy - r, cy + r)
        elif op == "capsule":
            a, b, width = args
            half = width / 2.0
            xs += (a[0] - half, a[0] + half, b[0] - half, b[0] + half)
            ys += (a[1] - half, a[1] + half, b[1] - half, b[1] + half)
        else:
            xs += [x for x, _y in args[0]]
            ys += [y for _x, y in args[0]]
    return min(xs), min(ys), max(xs), max(ys)


def copper_box(entry: dict, number, pos, size) -> tuple | None:
    """``((cx, cy), (w, h))``: the footprint-local bounding box of a custom
    pad's anchor and primitives (:func:`copper_shapes`), or ``None`` for a pad
    that is not one. Already in footprint axes: the pad's own angle is in it."""
    shapes = copper_shapes(entry, number, pos, size)
    if shapes is None:
        return None
    x0, y0, x1, y1 = shapes_box(shapes)
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0), (x1 - x0, y1 - y0)
