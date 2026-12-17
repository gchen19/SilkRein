"""SR-2009 — do two pads of two different footprints occupy the same copper?

The placer's legality verdict (:mod:`outline_fit`) called a pair of parts a
collision on two grounds only: a cross-net pad short, or two DRAWN courtyards
overlapping. A footprint that draws no courtyard (until SR-2085 every catalog
family, shorthand ``"0603"``; since then only a library pass-through without
one) stacked on another with the same nets — or with an unconnected pad of one
on a pad of the other — was neither, and came back ``legal: true`` labelled
``spacing_only`` ("only the 0.25 mm margins touch").

This is the pad-on-pad test for those cases, in two strengths
(:func:`pad_contact`): INTERPENETRATING — the two pads share copper — and
TOUCHING — zero gap, no board between them. Pads of two nets (or of none) that
touch are an error to KiCad whatever the board's clearance rule is, which is
why it can be judged here without the rules; pads that are close but apart
cannot.

Each pad is the shape the emitter writes, as a CORE box grown by a radius:

* a library pass-through pad (SR-2032): its own shape, from the catalog's
  ``pad_shapes`` — ``rect`` radius 0, ``roundrect`` its ``roundrect_rratio``,
  ``circle`` / ``oval`` the stadium; ``custom`` / ``trapezoid`` are judged by
  their box (radius 0), which can only over-report;
* otherwise SMD (every catalog family — the emitter writes them all
  this way): ``roundrect``, ratio 0.25 — core = the pad shrunk by
  ``0.25 * min(w, h)``;
* through-hole ``circle`` / ``oval``: the stadium — core = the spine;
* through-hole ``rect``: the rectangle itself, radius 0.

The rounded corners matter: two roundrect pads whose bounding rectangles meet
at a corner, or share less edge than their two corner radii, have board between
them (measured: KiCad DRC passes a corner on a corner), and two round 1.7 mm
lands whose bounding squares overlap can be 0.7 mm apart.

The core is an ORIENTED box (SR-2032, second round): ``(cx, cy, hw, hh,
theta_deg)``, turned by the footprint's rotation plus the library pad's own
angle (``pad_angles``). At a multiple of 90° it is axis-aligned and the gap is
the old axis arithmetic, unchanged to the bit; at any other angle the gap is
the distance between the two turned rectangles (vertex to edge when apart,
the shallowest separating translation when they overlap), so a chip pad at
45° is its diamond, not the 1.4x square around it. Before this the oblique
core was its world bounding box, which over-reported a short on copper that
is apart (and, for the touching test, called a corner-to-corner graze a
touch). No committed board sits at such a rotation — the placer tries
multiples of 90° only — so the change is to specs and sidecars that ask for
one, and to library pads drawn at an angle (a ``(at x y 45)`` land).

#192: a ``custom`` pad (a catalog or library entry's ``pad_primitives``) is
its real copper — the anchor and every primitive, as convex pieces
(:mod:`.pad_pieces`) — not its anchor box, which is a few µm on a comb land,
nor the bounding box, which would refuse a neighbour in a notch. Its core is a
:class:`~.pad_pieces.Pieces` and its radius 0; a pair with one is judged by
:func:`.pad_pieces.pieces_gap`. Every other pair keeps the box arithmetic.
"""
from __future__ import annotations

import math

from silkroute.parts.authoring.pcb.custom_pad import copper_shapes
from silkroute.parts.authoring.pcb.footprint_registry import catalog_entry
from silkroute.parts.authoring.pcb.pad_offsets import copper_pads

from .emit_geom import _effective_pose, _rotate2
from .pad_pieces import Pieces, box_pieces, pieces_from_shapes, pieces_gap

# Pads are emitted at 4 decimals: below this, two outlines are the same line.
EPS_MM = 1e-3

APART, TOUCHING, INTERPENETRATING = 0, 1, 2

_SMD_RRATIO = 0.25                      # sexpr_emit._emit_pad: (roundrect_rratio 0.25)
_THROUGH = ("thru_hole", "np_thru_hole")
_ANGLE_EPS = 1e-9


def _corner_radius(pw: float, ph: float, meta: dict | None, drawn=None) -> float:
    """The radius the emitted pad's outline is rounded by (see the module doc).
    ``drawn`` is the library pad's own ``[shape, roundrect_rratio]``, if known."""
    if drawn:
        shape, rratio = drawn[0], drawn[1]
        if shape in ("circle", "oval"):
            return min(pw, ph) / 2.0
        if shape == "roundrect":
            return (_SMD_RRATIO if rratio is None else float(rratio)) * min(pw, ph)
        return 0.0                      # rect, custom, trapezoid: the box
    meta = meta or {}
    if meta.get("pad_type") not in _THROUGH:
        return _SMD_RRATIO * min(pw, ph)
    shape = meta.get("shape") or "circle"           # sexpr_emit._emit_th_pad's default
    if shape == "rect":
        return 0.0
    return _SMD_RRATIO * min(pw, ph) if shape == "roundrect" else min(pw, ph) / 2.0


def core_box(cx: float, cy: float, hw: float, hh: float, theta_deg: float) -> tuple:
    """An oriented core ``(cx, cy, hw, hh, theta_deg)``, normalised so that a
    box at a multiple of 90° reads ``theta_deg == 0.0`` (its sides swapped at
    90° / 270°) and takes the exact axis-aligned path in :func:`pad_gap`."""
    hw, hh = max(hw, 0.0), max(hh, 0.0)
    t = theta_deg % 180.0
    if t < _ANGLE_EPS or 180.0 - t < _ANGLE_EPS:
        return (cx, cy, hw, hh, 0.0)
    if abs(t - 90.0) < _ANGLE_EPS:
        return (cx, cy, hh, hw, 0.0)
    return (cx, cy, hw, hh, t)


def _core(c) -> tuple:
    """A core as :func:`pad_gap` takes it: the oriented 5-tuple, or the
    axis-aligned world box ``(x0, y0, x1, y1)`` the first SR-2032 round used;
    a custom pad's :class:`~.pad_pieces.Pieces` as is."""
    if isinstance(c, Pieces):
        return c
    if len(c) == 4:
        x0, y0, x1, y1 = c
        return ((x0 + x1) / 2.0, (y0 + y1) / 2.0, (x1 - x0) / 2.0, (y1 - y0) / 2.0, 0.0)
    return c


def pad_shapes_world(part, at=None, rot=None) -> list[tuple[str, tuple, float]]:
    """``[(pad_name, core, radius)]`` for every catalog pad of ``part`` — the
    pad is ``core`` (:func:`core_box`, degenerate for a round or oval pad)
    grown by ``radius`` all round. At the part's effective pose, or at the
    ``at`` / ``rot`` a placer is trying (either overrides its half).

    A custom pad (#192) is its copper as :class:`~.pad_pieces.Pieces`, radius 0."""
    cat = catalog_entry(part)
    meta = cat.get("pad_meta") or {}
    drawn = cat.get("pad_shapes") or {}
    angles = cat.get("pad_angles") or {}
    x, y, prot = _effective_pose(part)
    if at is not None:
        x, y = float(at[0]), float(at[1])
    if rot is not None:
        prot = float(rot)
    out = []
    custom = bool(cat.get("pad_primitives"))
    for row, (num, (px, py), (pw, ph)) in zip(cat.get("pads") or (), copper_pads(cat),
                                             strict=True):  # SR-3531: on the copper
        key = str(num)
        shapes = copper_shapes(cat, *row) if custom else None
        if shapes is not None:
            out.append((key, pieces_from_shapes(shapes, _placer(x, y, prot)), 0.0))
            continue
        r = _corner_radius(pw, ph, meta.get(key) or meta.get(num),
                           drawn.get(key) or drawn.get(num))
        own = angles.get(key) or angles.get(num) or 0.0
        wx, wy = _rotate2(px, py, prot)
        out.append((key, core_box(x + wx, y + wy, pw / 2.0 - r, ph / 2.0 - r,
                                  prot + float(own)), r))
    return out


def _placer(x: float, y: float, prot: float):
    """Footprint-local point -> board, for a footprint at ``(x, y, prot)``."""
    def place(u: float, v: float) -> tuple[float, float]:
        wx, wy = _rotate2(u, v, prot)
        return x + wx, y + wy
    return place


def _as_pieces(core, r) -> Pieces:
    return core if isinstance(core, Pieces) else box_pieces(_corners(core), r)


def _axes(theta: float) -> tuple[tuple[float, float], tuple[float, float]]:
    return _rotate2(1.0, 0.0, theta), _rotate2(0.0, 1.0, theta)


def _corners(c) -> list[tuple[float, float]]:
    cx, cy, hw, hh, th = c
    out = []
    for sx, sy in ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)):
        rx, ry = _rotate2(sx * hw, sy * hh, th)
        out.append((cx + rx, cy + ry))
    return out


def _point_segment(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    l2 = dx * dx + dy * dy
    if l2 <= 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _polygon_distance(pa, pb) -> float:
    best = math.inf
    for src, dst in ((pa, pb), (pb, pa)):
        for px, py in src:
            for i in range(4):
                ax, ay = dst[i]
                bx, by = dst[(i + 1) % 4]
                best = min(best, _point_segment(px, py, ax, ay, bx, by))
    return best


def _oriented_gap(a, b) -> float:
    """Signed distance between two oriented cores: the separating-axis depth
    (negative) when they overlap, the vertex-to-edge distance when apart."""
    (uxa, uya), (uxb, uyb) = _axes(a[4]), _axes(b[4])
    depth = math.inf
    for nx, ny in (uxa, uya, uxb, uyb):
        pa = a[0] * nx + a[1] * ny
        ea = abs(a[2] * (uxa[0] * nx + uxa[1] * ny)) + abs(a[3] * (uya[0] * nx + uya[1] * ny))
        pb = b[0] * nx + b[1] * ny
        eb = abs(b[2] * (uxb[0] * nx + uxb[1] * ny)) + abs(b[3] * (uyb[0] * nx + uyb[1] * ny))
        pen = min((pa + ea) - (pb - eb), (pb + eb) - (pa - ea))
        if pen <= 0.0:
            return _polygon_distance(_corners(a), _corners(b))
        depth = min(depth, pen)
    return -depth


def pad_gap(a, b) -> float:
    """Board between pad ``a`` and pad ``b`` (mm) — two ``(core, radius)``
    shapes from :func:`pad_shapes_world`. Negative when they share copper.

    SR-2032: a signed distance — when the two CORES overlap, minus the shallower
    of their overlaps on the two axes (for turned cores, the shallowest
    separating translation), so two square-cornered (radius 0) pads stacked
    on each other read as sharing copper, not as touching."""
    (ca, ra), (cb, rb) = a, b
    ca, cb = _core(ca), _core(cb)
    if isinstance(ca, Pieces) or isinstance(cb, Pieces):    # #192: a custom pad
        return pieces_gap(_as_pieces(ca, ra), _as_pieces(cb, rb))
    if ca[4] == 0.0 and cb[4] == 0.0:
        ax0, ay0, ax1, ay1 = ca[0] - ca[2], ca[1] - ca[3], ca[0] + ca[2], ca[1] + ca[3]
        bx0, by0, bx1, by1 = cb[0] - cb[2], cb[1] - cb[3], cb[0] + cb[2], cb[1] + cb[3]
        dx = max(ax0 - bx1, bx0 - ax1)
        dy = max(ay0 - by1, by0 - ay1)
        if dx < 0.0 and dy < 0.0:
            return max(dx, dy) - ra - rb
        return math.hypot(max(dx, 0.0), max(dy, 0.0)) - ra - rb
    return _oriented_gap(ca, cb) - ra - rb


def pad_contact(a, b) -> int:
    """:data:`INTERPENETRATING` (shared copper), :data:`TOUCHING` (zero gap:
    two flat edges butted, a round pad tangent to another) or :data:`APART`,
    to :data:`EPS_MM`."""
    gap = pad_gap(a, b)
    return INTERPENETRATING if gap < -EPS_MM else TOUCHING if gap <= EPS_MM else APART
