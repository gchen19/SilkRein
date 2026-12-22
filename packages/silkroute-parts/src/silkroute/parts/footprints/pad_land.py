"""The copper of a parsed ``.kicad_mod`` pad, as the pad checks need it (#575).

The pad checks used to read every pad as ``(size w h)`` at 0 degrees. A row of
pads stored turned by 90 degrees then "overlapped" its neighbours, a pad turned
in place into its neighbour did not, and a custom pad was only its anchor.

Here a pad is a set of convex pieces, each grown by a radius: a rectangle, a
rounded rectangle, a slot, a circle, a trapezoid, or a custom pad's anchor and
primitives (triangles of its polygons). :func:`land_overlap_mm` is how far two
pads reach into each other, :func:`land_box` the footprint-frame box of one.

It also says what a pad is for: :func:`is_aperture` (a paste or mask window with
no copper) and :func:`copper_sides`.
"""
from __future__ import annotations

import functools
import itertools
import math
from dataclasses import dataclass

import sexpdata
from silkroute.core import sexpr
from silkroute.core.pad_copper import PadCopper, pad_node_copper
from silkroute.parts.footprints.parse import Footprint, Pad
from silkroute.parts.footprints.silk_geometry import SilkInk, pad_shape, silk_ink

Point = tuple[float, float]
Box = tuple[float, float, float, float]

_AREA_EPS = 1e-12
_SIDES = {"F.Cu": {"F"}, "B.Cu": {"B"}, "*.Cu": {"F", "B"}, "F&B.Cu": {"F", "B"}}


# --- what a pad is ------------------------------------------------------------

def has_copper(pad: Pad) -> bool:
    return any(layer.endswith(".Cu") for layer in pad.layers)


def is_aperture(pad: Pad) -> bool:
    """A paste or mask window: no copper, nothing but ``*.Paste`` / ``*.Mask``.

    KiCad's own way to split the paste under an exposed pad into windows."""
    return (pad.pad_type in ("smd", "connect") and bool(pad.layers)
            and all(layer.endswith((".Paste", ".Mask")) for layer in pad.layers))


def is_plated_hole(pad: Pad) -> bool:
    return pad.pad_type == "thru_hole" and pad.drill_mm is not None


def copper_sides(pad: Pad) -> frozenset[str]:
    """``{"F"}``, ``{"B"}`` or both: the outer copper the pad is on. A plated
    hole is reachable from both faces whatever inner layers it names."""
    return frozenset(itertools.chain.from_iterable(
        _SIDES.get(layer, ()) for layer in pad.layers))


def mask_sides(pad: Pad) -> frozenset[str]:
    """The faces whose solder mask the pad opens."""
    names = {"F.Mask": {"F"}, "B.Mask": {"B"}, "*.Mask": {"F", "B"}, "F&B.Mask": {"F", "B"}}
    return frozenset(itertools.chain.from_iterable(names.get(x, ()) for x in pad.layers))


def net_tie_groups(fp: Footprint) -> list[frozenset[str]]:
    """``(net_tie_pad_groups "1,2" "3,4")``: pads KiCad allows to touch."""
    return [frozenset(n.strip() for n in str(group).split(","))
            for node in fp.raw_body if sexpr.tag_of(node) == "net_tie_pad_groups"
            for group in node[1:]]


# --- a pad as convex pieces ----------------------------------------------------

@dataclass(frozen=True)
class _Piece:
    """Every point within ``r`` of a convex core (point, segment or polygon)."""
    core: tuple[Point, ...]
    r: float

    @functools.cached_property
    def box(self) -> Box:
        xs, ys = [p[0] for p in self.core], [p[1] for p in self.core]
        return min(xs) - self.r, min(ys) - self.r, max(xs) + self.r, max(ys) + self.r


def _pad_node(pad: Pad) -> list:
    """``pad`` back as the node :mod:`silkroute.core.pad_copper` reads."""
    sym = sexpdata.Symbol
    node = [sym("pad"), pad.number, sym(pad.pad_type), sym(pad.shape),
            [sym("at"), *pad.position_mm, pad.rotation_deg], [sym("size"), *pad.size_mm]]
    if pad.shape_offset_mm != (0.0, 0.0):
        node.append([sym("drill"), [sym("offset"), *pad.shape_offset_mm]])
    if pad.rect_delta_mm != (0.0, 0.0):
        node.append([sym("rect_delta"), *pad.rect_delta_mm])
    return node + [n for n in (pad.primitives, pad.pad_options) if n is not None]


def _cross(o: Point, a: Point, b: Point) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _edges(pts: tuple[Point, ...]) -> list[tuple[Point, Point]]:
    if len(pts) < 3:
        return [(pts[0], pts[-1])]
    return list(zip(pts, (*pts[1:], pts[0]), strict=True))


def _is_ear(poly: list[Point], i: int) -> bool:
    a, b, c = poly[i - 1], poly[i], poly[(i + 1) % len(poly)]
    if _cross(a, b, c) <= 0:
        return False
    return not any(_cross(a, b, q) >= 0 and _cross(b, c, q) >= 0 and _cross(c, a, q) >= 0
                   for q in poly if q not in (a, b, c))


def _triangles(points: list[Point]) -> list[tuple[Point, ...]]:
    """A simple polygon as triangles (ear clipping). When no ear is left (the
    outline touches itself) the rest is one fan, which can only over-report."""
    poly = [p for p, q in zip(points, (*points[1:], points[0]), strict=True)
            if math.dist(p, q) > 1e-9]
    if sum(a[0] * b[1] - b[0] * a[1] for a, b in _edges(tuple(poly))) < 0:
        poly.reverse()
    out: list[tuple[Point, ...]] = []
    while len(poly) > 3:
        flat = next((i for i in range(len(poly)) if abs(
            _cross(poly[i - 1], poly[i], poly[(i + 1) % len(poly)])) <= _AREA_EPS), None)
        if flat is not None:
            poly.pop(flat)
            continue
        ear = next((i for i in range(len(poly)) if _is_ear(poly, i)), None)
        if ear is None:
            return out + [(poly[0], poly[i], poly[i + 1]) for i in range(1, len(poly) - 1)]
        out.append((poly[ear - 1], poly[ear], poly[(ear + 1) % len(poly)]))
        poly.pop(ear)
    return [*out, tuple(poly)] if len(poly) == 3 else out


def _shape_pieces(op: str, args: tuple) -> list[_Piece]:
    if op == "circle":
        return [_Piece(((args[0], args[1]),), args[2])]
    if op == "capsule":
        return [_Piece((args[0], args[1]), args[2] / 2)]
    return [_Piece(tri, 0.0) for tri in _triangles(list(args[0]))]


def _rounded(pad: Pad) -> _Piece:
    """A pad with a (rounded) rectangle's outline, straight from its own frame."""
    s = pad_shape(pad)
    t = math.radians(s.rot_deg)
    hw, hh = max(s.inner_hw, 0.0), max(s.inner_hh, 0.0)
    local = ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh))
    return _Piece(tuple((s.centre[0] + u * math.cos(t) + v * math.sin(t),
                         s.centre[1] - u * math.sin(t) + v * math.cos(t))
                        for u, v in local), s.radius)


def _pieces(pad: Pad) -> list[_Piece]:
    if pad.shape != "custom" and pad.rect_delta_mm == (0.0, 0.0):
        return [_rounded(pad)]
    cu: PadCopper = pad_node_copper((0.0, 0.0, 0.0), _pad_node(pad))
    if cu.outline:
        return [_Piece(tri, 0.0) for tri in _triangles(list(cu.outline))]
    anchor = (_Piece(((cu.rect.cx, cu.rect.cy),), cu.rect.w / 2) if cu.anchor_circle
              else _rounded(pad))
    return [anchor, *itertools.chain.from_iterable(
        _shape_pieces(s.op, s.args) for s in cu.primitives)]


# --- distances ------------------------------------------------------------------

def _point_segment(p: Point, a: Point, b: Point) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    span = dx * dx + dy * dy
    t = 0.0 if span == 0 else max(0.0, min(1.0, (
        (p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / span))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _core_gap(a: tuple[Point, ...], b: tuple[Point, ...]) -> float:
    """Distance between two convex cores; minus the shallowest overlap of their
    projections (separating axes) when they share area."""
    depth = math.inf
    for p, q in itertools.chain(_edges(a), _edges(b)):
        nx, ny = p[1] - q[1], q[0] - p[0]
        norm = math.hypot(nx, ny)
        if norm > 0:
            sa = [(x * nx + y * ny) / norm for x, y in a]
            sb = [(x * nx + y * ny) / norm for x, y in b]
            depth = min(depth, max(sa) - min(sb), max(sb) - min(sa))
    if 0 < depth < math.inf:
        return -depth
    return min(min(_point_segment(p, c, d), _point_segment(q, c, d),
                   _point_segment(c, p, q), _point_segment(d, p, q))
               for p, q in _edges(a) for c, d in _edges(b))


def _pieces_overlap(a: _Piece, b: _Piece) -> float:
    ba, bb = a.box, b.box
    if ba[2] <= bb[0] or bb[2] <= ba[0] or ba[3] <= bb[1] or bb[3] <= ba[1]:
        return 0.0
    return max(0.0, a.r + b.r - _core_gap(a.core, b.core))


def land_overlap_mm(a: Pad, b: Pad) -> float:
    """How deep two pads reach into each other, in mm: 0 when they only touch or
    stand apart. Layers are not looked at."""
    return max(_pieces_overlap(p, q) for p in _pieces(a) for q in _pieces(b))


def land_box(pad: Pad) -> Box:
    """The box, in the footprint's axes, that holds the pad's copper."""
    boxes = [p.box for p in _pieces(pad)]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def pads_box(pads: list[Pad]) -> Box:
    boxes = [land_box(p) for p in pads]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


# --- drawn mask openings ---------------------------------------------------------

def _ink_box(ink: SilkInk) -> Box | None:
    if ink.fill_disk or ink.ring:
        cx, cy, r = ink.fill_disk or ink.ring
        return cx - r, cy - r, cx + r, cy + r
    pts = [p for seg in ink.segments for p in seg] or list(ink.fill_poly)
    if not pts:
        return None
    return (min(p[0] for p in pts), min(p[1] for p in pts),
            max(p[0] for p in pts), max(p[1] for p in pts))


def drawn_mask_boxes(fp: Footprint) -> list[tuple[str, Box]]:
    """``(side, box)`` of every shape drawn on a mask layer. KiCad's own mask-
    defined exposed pads open the mask with one instead of on the pad."""
    out = []
    for node in fp.raw_body:
        layer = str(sexpr.value_of(node, "layer", ""))
        if layer in ("F.Mask", "B.Mask") and (sexpr.tag_of(node) or "").startswith("fp_"):
            ink = silk_ink(node, layer) if sexpr.tag_of(node) != "fp_text" else None
            box = _ink_box(ink) if ink is not None else None
            if box is not None:
                out.append((layer[0], box))
    return out


__all__ = ["copper_sides", "drawn_mask_boxes", "has_copper", "is_aperture",
           "is_plated_hole", "land_box", "land_overlap_mm", "mask_sides",
           "net_tie_groups", "pads_box"]
