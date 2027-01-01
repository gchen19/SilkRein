"""Footprint courtyard + pad geometry, derived from the pad union.

:data:`kicad_mcp.authoring.pcb_writer.FOOTPRINT_CATALOG` stores pads only —
no body or courtyard outline — so the courtyard here is *derived*: the union
of every pad's 4 corners (in footprint-LOCAL mm) grown by a fixed clearance.
The pad walk mirrors ``pcb_writer._compute_pad_bbox`` / ``_emit_footprint``
exactly so courtyard and pad-world math agree with what the emitter writes.

SR-466 exception: a through-hole *library pass-through* entry (SR-320) carries the
raw ``.kicad_mod`` text, and its REAL courtyard / silkscreen / Reference text
extends well past the pad union (a DO-35 body sits between two distant pads;
a disc cap's ref text rides 2.5 mm above a 3 mm land). The pad-derived
envelope let both placers pack THT parts into each other's courtyards
(``courtyards_overlap`` / ``pth_inside_courtyard``) and silk (``silk_overlap``).
For those entries the half-extents below additionally merge the parsed
``F.CrtYd``/silk graphics plus a conservative Reference-text box, so spacing
covers everything the emitter writes verbatim. SMD catalog families carry no
source text and keep the byte-identical pad-derived envelope.

All functions are pure. Position (``at``) is always passed explicitly — these
helpers never read ``part.at_mm`` so the caller fully owns placement (a
forthcoming ``pcb_at_mm`` field on ``PartSpec`` can be wired in caller-side
without touching this module).

SR-3506: a part on the BACK is stored with its footprint-local ``y`` negated
(KiCad's flip), so everything here that is footprint-local is in that frame
for a back-side part: the pads through ``catalog_entry(part)``, and whatever
is parsed from a library's own text mirrored on the way out
(:mod:`silkrein.parts.authoring.pcb.back_side`). The ``*_key`` helpers that
take a footprint name know no side and return the front-side footprint.

Units are millimetres throughout.
"""
from __future__ import annotations

import math
from itertools import pairwise

from silkrein.core import sexpr
from silkrein.parts.authoring.library_footprint import _as_field
from silkrein.parts.authoring.pcb.back_side import (
    is_back,
    mirror_bbox,
    mirror_points,
    mirror_rects,
)
from silkrein.parts.authoring.pcb.custom_pad import copper_box
from silkrein.parts.authoring.pcb.footprint_graphics import (
    _graphic_layer,
    _graphic_local_points,
)
from silkrein.parts.authoring.pcb.pad_offsets import copper_pads, shape_offset

from ..pcb_writer import FOOTPRINT_CATALOG, catalog_entry
from .pad_apertures import lead_apertures

# IPC density-B nominal courtyard excess around the pad union (per side).
COURTYARD_CLEARANCE_MM = 0.25


def _rotate2(x: float, y: float, rot_deg: float) -> tuple[float, float]:
    """World offset of a footprint-local point under a footprint rotation.

    KiCad's board frame is **y-down**, so a footprint rotated by ``rot_deg``
    lands a local offset ``(x, y)`` at ``R(-rot_deg)·(x, y)`` — clockwise in
    screen terms, *not* the CCW ``R(+rot_deg)``. This matches
    :func:`analysis.pdn._parse_pads` (verified pad-for-pad against pcbnew
    ``GetPosition`` on a rotated SOIC/0805); the old CCW form y-mirrored every
    pad of a 90°/270° part (≈6.6 mm off on a SOIC-8 — F1). Origin-centred
    half-extents (``max(|·|)``) are sign-invariant; per-pad positions and the
    offset courtyard box of a pin-1-origin footprint (SR-1804) are not.
    """
    if rot_deg == 0:
        return (x, y)
    r = math.radians(-rot_deg)
    c, s = math.cos(r), math.sin(r)
    return (x * c - y * s, x * s + y * c)


# --- SR-466: through-hole library-footprint envelope ---------------------------
#
# ``_library_envelope`` parses the raw ``.kicad_mod`` text a library
# pass-through catalog entry carries into a footprint-LOCAL graphics bbox
# (courtyard + silkscreen, stroke-inflated) plus the Reference-text anchor.
# Cached per catalog key, valid only for the source text it was computed from:
# a ``.kicad_mod`` rewritten on disk is re-registered under the same key (SR-3056)
# and the new text may be exactly as long as the old. Comparing the text costs
# nothing in the usual case — it is the very same ``str`` object.

# Layers whose graphics bound the part for spacing purposes: the REAL
# courtyard, plus silkscreen (body outlines / pin-1 markers can poke past the
# courtyard, and KiCad's silk_overlap DRC checks them against neighbours).
_ENVELOPE_LAYER_SUFFIXES = (".CrtYd", ".SilkS")

# Reference-text box model (KiCad stroke font, deliberately generous): each
# glyph advances ~0.9x the font width; the rendered bbox adds the stroke
# thickness all round and descender/overbar room vertically.
_TEXT_CHAR_ADVANCE = 1.0   # x half-extent = 0.5 * chars * advance * size_w
_TEXT_HEIGHT_FACTOR = 0.8  # y half-extent = factor * size_h

_LIB_ENVELOPE_CACHE: dict[str, tuple[tuple[str, bool], dict | None]] = {}


def _is_through_hole(cat: dict) -> bool:
    """SR-466 gate: only through-hole entries get the parsed envelope (the
    measured defect class); SMD library pass-throughs keep the pad-derived
    envelope until a measured improvement justifies widening the gate."""
    if str(cat.get("attr", "")) == "through_hole":
        return True
    pad_meta = cat.get("pad_meta") or {}
    return any(m.get("pad_type") in ("thru_hole", "np_thru_hole")
               for m in pad_meta.values())


def _ref_text_info(prop) -> tuple[float, float, float, float, float] | None:
    """``(x, y, size_w, size_h, thickness)`` of a visible silk Reference
    property, or ``None`` (hidden / non-silk refs don't reach the board silk).
    """
    hide = sexpr.first(prop, "hide")
    if hide is not None and (len(hide) < 2 or str(hide[1]) != "no"):
        return None
    layer = str(sexpr.value_of(prop, "layer") or "F.SilkS")
    if not layer.endswith(".SilkS"):
        return None
    at = sexpr.first(prop, "at")
    x = float(at[1]) if at is not None and len(at) >= 2 else 0.0
    y = float(at[2]) if at is not None and len(at) >= 3 else 0.0
    size_w = size_h = 1.0
    thickness = 0.15
    effects = sexpr.first(prop, "effects")
    font = sexpr.first(effects, "font") if effects is not None else None
    if font is not None:
        size = sexpr.first(font, "size")
        if size is not None and len(size) >= 3:
            # KiCad font size is (size HEIGHT WIDTH).
            size_h, size_w = float(size[1]), float(size[2])
        thickness = float(sexpr.value_of(font, "thickness", thickness))
    return (x, y, size_w, size_h, thickness)


def _courtyard_to_raw(bbox: tuple[float, float, float, float]
                      ) -> tuple[float, float, float, float] | None:
    """SR-2828: a drawn courtyard pulled IN by :data:`COURTYARD_CLEARANCE_MM`.

    The raw envelope is what every caller grows by a clearance to GET a
    courtyard (a catalog family's raw envelope is its pad union). A drawn
    courtyard already is one, so adding it as drawn counted the excess twice: a
    stock ``SOT-223-3_TabPin2`` spaced at 9.35 x 7.75 mm against its own
    8.80 x 7.20 F.CrtYd, 0.275 mm a side more than the identical catalog land.
    Inset, the default-clearance envelope is exactly the drawn courtyard — or
    pads + clearance where that reaches further (the pad corners are in the
    envelope too), so it never shrinks inside the outline KiCad tests.
    Unlike :func:`_drawn_extent_corner_points` there is no grid-rounding snap:
    a pass-through's drawn outline is what reaches the board, so the envelope
    must cover it to the micron. ``None`` when the inset box is empty."""
    c = COURTYARD_CLEARANCE_MM
    x0, y0, x1, y1 = bbox[0] + c, bbox[1] + c, bbox[2] - c, bbox[3] - c
    return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else None


def _library_envelope(footprint_key: str) -> dict | None:
    """Parsed spacing envelope of a library pass-through catalog entry.

    ``{"gfx_bbox": (x0, y0, x1, y1) | None, "ref": (x, y, sw, sh, th) | None}``
    in footprint-local mm, or ``None`` when the entry has no library source.
    Through-hole: ``gfx_bbox`` unions courtyard + silk graphics inflated by
    half their stroke width, plus the Reference text (SR-466). SMD (SR-1236):
    courtyard graphics only, on their centreline and pulled in by the courtyard
    clearance (SR-2828, :func:`_courtyard_to_raw`); ``ref`` is ``None``.
    """
    cat = FOOTPRINT_CATALOG.get(footprint_key)
    if not cat:
        return None
    src = cat.get("library_source_text")
    if not src:
        return None
    # SR-1236: an SMD library pass-through gets its REAL courtyard too. Its pads
    # can sit well inside the body (Coilcraft XxL4020: pads span 3.85 mm, the
    # F.CrtYd is 4.52 mm), so the pad-derived envelope let the recipe cascade
    # tuck the inductor into the IC's courtyard — ``courtyards_overlap`` on
    # every TPS62130 build. Courtyard ONLY for SMD: silk and the Reference box
    # would inflate chip parts by a text height and cost every tight pack, and
    # KiCad grades silk overlap as a warning, courtyards as an error.
    through_hole = _is_through_hole(cat)
    layer_suffixes = _ENVELOPE_LAYER_SUFFIXES if through_hole else (".CrtYd",)
    stamp = (src, through_hole)
    cached = _LIB_ENVELOPE_CACHE.get(footprint_key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    root = sexpr.loads(src)
    env: dict | None
    if sexpr.tag_of(root) != "footprint":
        env = None
    else:
        x0 = y0 = math.inf
        x1 = y1 = -math.inf
        ref = None
        for child in root[1:]:
            if not isinstance(child, list):
                continue
            tag = sexpr.tag_of(child)
            field = _as_field(child)        # #1248: KiCad 6 / 7 write it as an ``fp_text``
            if (sexpr.tag_of(field) == "property" and len(field) >= 3
                    and str(field[1]) == "Reference"):
                if through_hole:
                    ref = _ref_text_info(field)
                continue
            if not (tag or "").startswith("fp_"):
                continue
            if not _graphic_layer(child).endswith(layer_suffixes):
                continue
            pts, width = _graphic_local_points(child)
            # SR-2828: an SMD courtyard is taken on its centreline — the outline
            # KiCad's ``courtyards_overlap`` tests — not its stroke edge.
            grow = width / 2.0 if through_hole else 0.0
            for (px, py) in pts:
                x0 = min(x0, px - grow)
                y0 = min(y0, py - grow)
                x1 = max(x1, px + grow)
                y1 = max(y1, py + grow)
        gfx_bbox = (x0, y0, x1, y1) if x0 <= x1 else None
        if gfx_bbox is not None and not through_hole:
            gfx_bbox = _courtyard_to_raw(gfx_bbox)
        env = {"gfx_bbox": gfx_bbox, "ref": ref} if (gfx_bbox or ref) else None
    _LIB_ENVELOPE_CACHE[footprint_key] = (stamp, env)
    return env


_LIB_COURTYARD_CACHE: dict[str, tuple[str, list | None]] = {}
_CRTYD_JOIN_MM = 1e-3


def _rectilinear_loops_to_rects(loops) -> list[tuple[float, float, float, float]] | None:
    """Decompose closed axis-aligned loops into rectangles (horizontal slabs,
    even-odd), or ``None`` when any edge is not axis-aligned."""
    rects: list[tuple[float, float, float, float]] = []
    for loop in loops:
        n = len(loop)
        vert: list[tuple[float, float, float]] = []      # (x, y_lo, y_hi)
        for i in range(n):
            (ax, ay), (bx, by) = loop[i], loop[(i + 1) % n]
            if abs(ax - bx) <= _CRTYD_JOIN_MM:
                if abs(ay - by) > _CRTYD_JOIN_MM:
                    vert.append((ax, min(ay, by), max(ay, by)))
            elif abs(ay - by) > _CRTYD_JOIN_MM:
                return None                               # a diagonal edge
        ys = sorted({round(y, 6) for _x, y in loop})
        for ya, yb in pairwise(ys):
            if yb - ya <= _CRTYD_JOIN_MM:
                continue
            ym = (ya + yb) / 2.0
            xs = sorted(x for x, lo, hi in vert if lo < ym < hi)
            if len(xs) % 2:
                return None
            rects.extend((xs[i], ya, xs[i + 1], yb) for i in range(0, len(xs), 2)
                         if xs[i + 1] - xs[i] > _CRTYD_JOIN_MM)
    return rects


def _chain_segments(segs) -> list[list[tuple[float, float]]] | None:
    """Join line segments end to end into closed loops; ``None`` if any is left
    open (a courtyard that is not a closed outline cannot be reasoned about)."""
    left = list(segs)
    loops: list[list[tuple[float, float]]] = []

    def same(p, q):
        return abs(p[0] - q[0]) <= _CRTYD_JOIN_MM and abs(p[1] - q[1]) <= _CRTYD_JOIN_MM

    while left:
        a, b = left.pop()
        loop = [a, b]
        while not same(loop[-1], loop[0]):
            for i, (c, d) in enumerate(left):
                if same(c, loop[-1]):
                    loop.append(d)
                elif same(d, loop[-1]):
                    loop.append(c)
                else:
                    continue
                del left[i]
                break
            else:
                return None
        loops.append(loop[:-1])
    return loops


def library_courtyard_rects(
    part, rot_deg: float,
) -> list[tuple[float, float, float, float]] | None:
    """The ``*.CrtYd`` outline a library pass-through footprint carries — the
    courtyard the emitter writes into the board and KiCad's
    ``courtyards_overlap`` compares — as rectangles relative to the footprint
    origin at ``rot_deg``.

    Exact, not a bounding box: a stock SOIC's courtyard is a plus-shaped
    outline (wide across the leads, narrow along the body) and a chip cap
    tucked into its corner notch is NOT a KiCad overlap (measured, SR-1914).

    A catalog-emitted footprint (no library source) gets the one rectangle
    the emitter writes for it (SR-2085, :func:`emitted_courtyard_local`).

    ``None`` when there is nothing exact to compare: a library footprint that
    draws none, an outline that is not closed
    axis-aligned lines / rects / polys (arcs, circles, chamfers), or a rotation
    that is not a multiple of 90°. Unlike :func:`courtyard_offset_rect` this is
    NOT the placer's spacing envelope — no silk, no Reference text, no
    clearance, no pad union: what the placer keeps apart and what KiCad calls
    an overlap are different shapes."""
    if abs(rot_deg / 90.0 - round(rot_deg / 90.0)) > 1e-9:
        return None
    key = part.footprint
    cat = FOOTPRINT_CATALOG.get(key)
    src = cat.get("library_source_text") if cat else None
    if not src:
        # SR-2085: the catalog emitter writes the placer's envelope as one
        # rectangle — exact by construction.
        x0, y0, x1, y1 = emitted_courtyard_local(part)
        (ax, ay), (bx, by) = _rotate2(x0, y0, rot_deg), _rotate2(x1, y1, rot_deg)
        return [(min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))]
    cached = _LIB_COURTYARD_CACHE.get(key)
    if cached is None or cached[0] != src:
        rects: list | None = None
        root = sexpr.loads(src)
        if sexpr.tag_of(root) == "footprint":
            segs: list = []
            loops: list | None = []
            for child in root[1:]:
                if not isinstance(child, list):
                    continue
                tag = sexpr.tag_of(child) or ""
                if not tag.startswith("fp_") or not _graphic_layer(child).endswith(".CrtYd"):
                    continue
                pts, _width = _graphic_local_points(child)
                if tag == "fp_line" and len(pts) == 2:
                    segs.append((pts[0], pts[1]))
                elif tag == "fp_rect" and len(pts) == 2:
                    (x0, y0), (x1, y1) = pts
                    loops.append([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
                elif tag == "fp_poly" and len(pts) >= 3:
                    loops.append(list(pts))
                else:                       # arc / circle / curve: not exact
                    loops = None
                    break
            chained = _chain_segments(segs) if loops is not None else None
            if chained is not None and (loops or chained):
                rects = _rectilinear_loops_to_rects([*loops, *chained]) or None
        cached = (src, rects)
        _LIB_COURTYARD_CACHE[key] = cached
    if cached[1] is None:
        return None
    out = []
    for x0, y0, x1, y1 in (mirror_rects(cached[1]) if is_back(part) else cached[1]):
        (ax, ay), (bx, by) = _rotate2(x0, y0, rot_deg), _rotate2(x1, y1, rot_deg)
        out.append((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)))
    return out


# SR-2068: a drawn courtyard side closer than this to what the pads and body
# already reach is drafting-grid rounding, not a requirement.
_DRAWN_COURTYARD_MATERIAL_MM = 0.01


def _drawn_extent_corner_points(footprint_key: str) -> list[tuple[float, float]]:
    """SR-2068: corners of what an INGESTED footprint draws — a ``.kicad_mod``
    adapted by ``footprint_to_catalog_entry`` (resolver / datasheet-extracted
    land patterns), which reaches the catalog as pads only, with no
    ``library_source_text`` for :func:`_library_envelope` to parse.

    * ``body_bbox`` (``*.Fab``) as drawn. The package is there whether or not
      a pad is: TI ``RWL0009A`` has no land on its north edge, so its pad union
      stops 0.31 mm inside the body, and a neighbour seated against the pad
      union took the room a GND return via needs. (SR-2080: a ``*.Fab`` graphic
      wholly outside a drawn courtyard — a vendor pin-1 marker — is not in
      it; see ``footprint_resolver.drawn_extents``.)
    * ``courtyard_bbox`` (``*.CrtYd``) pulled IN by
      :data:`COURTYARD_CLEARANCE_MM`. Every caller grows the raw envelope by a
      clearance to GET a courtyard; a drawn courtyard already is one, so adding
      it as drawn would count the excess twice (a stock SOIC-8 or the
      ``WQFN-HR18`` would each grow 0.25 mm a side for nothing — their drawn
      courtyard IS pads + 0.25). Inset, the default-clearance envelope is never
      smaller than the drawn courtyard and never larger because of it.

      A side counts only when it clears the pads and body by more than
      :data:`_DRAWN_COURTYARD_MATERIAL_MM`. A courtyard is drafted on a grid
      and rounded outward: ``WQFN-HR18__RYK_TEX`` draws its own 4 um outside
      pads + 0.25. That is not a spacing requirement, and 0.25 um was already
      enough to move a grid-snap tie on the bq25622 board
      (:data:`_CENTRED_EPS_MM`).
    """
    cat = FOOTPRINT_CATALOG.get(footprint_key)
    if not cat:
        return []
    pts: list[tuple[float, float]] = []
    body = cat.get("body_bbox")
    if body is not None:
        x0, y0, x1, y1 = body
        pts.extend(((x0, y0), (x1, y0), (x0, y1), (x1, y1)))
    crt = cat.get("courtyard_bbox")
    if crt is not None:
        c = COURTYARD_CLEARANCE_MM
        x0, y0, x1, y1 = crt[0] + c, crt[1] + c, crt[2] - c, crt[3] - c
        if x0 < x1 and y0 < y1:
            # What the envelope already reaches without the courtyard.
            bx = [p[0] for p in pts]
            by = [p[1] for p in pts]
            for (_num, (px, py), (pw, ph)) in copper_pads(cat):   # #192: a custom land
                bx.extend((px - pw / 2, px + pw / 2))
                by.extend((py - ph / 2, py + ph / 2))
            m = _DRAWN_COURTYARD_MATERIAL_MM
            if x0 >= min(bx) - m:
                x0 = min(bx)
            if x1 <= max(bx) + m:
                x1 = max(bx)
            if y0 >= min(by) - m:
                y0 = min(by)
            if y1 <= max(by) + m:
                y1 = max(by)
            pts.extend(((x0, y0), (x1, y0), (x0, y1), (x1, y1)))
    return pts


def _envelope_corner_points(part) -> list[tuple[float, float]]:
    """Footprint-local corner points the envelope adds beyond the pad union:
    the parsed library envelope, else (SR-2068) what an ingested footprint
    draws — empty for a pad-only catalog family."""
    env = _library_envelope(part.footprint)
    if env is None:
        drawn = _drawn_extent_corner_points(part.footprint)
        return mirror_points(drawn) if is_back(part) else drawn
    pts: list[tuple[float, float]] = []
    if env["gfx_bbox"] is not None:
        gx0, gy0, gx1, gy1 = env["gfx_bbox"]
        pts.extend(((gx0, gy0), (gx1, gy0), (gx0, gy1), (gx1, gy1)))
    if env["ref"] is not None:
        rx, ry, sw, sh, th = env["ref"]
        # The emitter writes the actual designator, so size to it.
        chars = max(len(str(getattr(part, "ref", "") or "")), 1)
        thw = 0.5 * chars * _TEXT_CHAR_ADVANCE * sw + th
        thh = _TEXT_HEIGHT_FACTOR * sh + th
        pts.extend(((rx - thw, ry - thh), (rx + thw, ry - thh),
                    (rx - thw, ry + thh), (rx + thw, ry + thh)))
    return mirror_points(pts) if is_back(part) else pts


# A box whose centre is within this of the footprint origin IS centred on it:
# the axis keeps the exact pre-SR-1804 ``max(|·|)`` extent and a zero offset.
# Two kinds of noise live below it, and neither is a pin-1 origin — a rotated
# corner carries ~1e-16 of trig error, and a datasheet-extracted land pattern
# carries sub-micron rounding (``WQFN-HR18__RYK_TEX``: y = -1.450499 … 1.45,
# centre 0.25 µm off; ``RWL0009A`` x: 1 nm). Letting 0.25 µm through as an
# "offset" moved a grid-snap tie on the bq25622 board and dropped its
# side-fidelity floor. Real offsets start two decades up (0.015 mm on a
# trimmer, 23.4 mm on a 1x20 header).
_CENTRED_EPS_MM = 1e-3


def _envelope_raw_rect(part, rot_deg: float) -> tuple[float, float, float, float]:
    """``(x0, y0, x1, y1)`` of the rotated envelope **relative to the footprint
    origin**, before any clearance: pad-union corners plus (SR-466) any library
    envelope corners, each rotated by ``rot_deg``, min/max per axis.

    SR-1804: this is NOT symmetric about the origin. KiCad's pin headers, DIPs,
    axial/radial THT parts and most connector families put the origin on
    **pin 1**, so a 1x20 header's pads span y = 0 … 48.26 mm. An axis centred
    on the origin (to :data:`_CENTRED_EPS_MM`) is returned exactly symmetric.

    SR-3561: the pad union is the pads' COPPER — a pad whose drill carries an
    ``(offset …)`` is boxed that far from its position (:func:`copper_pads`).
    """
    cat = catalog_entry(part)
    corners: list[tuple[float, float]] = []
    for (_num, (px, py), (pw, ph)) in copper_pads(cat):
        hw, hh = pw / 2, ph / 2
        corners.extend(((px - hw, py - hh), (px + hw, py - hh),
                        (px - hw, py + hh), (px + hw, py + hh)))
    corners.extend(_envelope_corner_points(part))
    if not corners:
        return (0.0, 0.0, 0.0, 0.0)
    xs: list[float] = []
    ys: list[float] = []
    for cx, cy in corners:
        rx, ry = _rotate2(cx, cy, rot_deg)
        xs.append(rx)
        ys.append(ry)

    def _axis(vals: list[float]) -> tuple[float, float]:
        lo, hi = min(vals), max(vals)
        if abs(lo + hi) <= 2.0 * _CENTRED_EPS_MM:
            m = max(abs(lo), abs(hi))
            return (-m, m)
        return (lo, hi)

    x0, x1 = _axis(xs)
    y0, y1 = _axis(ys)
    return (x0, y0, x1, y1)


def _envelope_half_extents(part, rot_deg: float,
                           clearance_mm: float) -> tuple[float, float]:
    """Rotation-aware half-extents of the smallest box **centred on the
    footprint origin** that contains the envelope: max-abs per axis of the
    rotated corners, grown by ``clearance_mm``.

    For an origin-centred footprint this IS the courtyard. For a pin-1-origin
    footprint it is a conservative over-estimate (up to 2x on the offset axis —
    SR-1804); anything that needs the real box must use
    :func:`courtyard_offset_rect` / :func:`courtyard_rect_world` instead."""
    x0, y0, x1, y1 = _envelope_raw_rect(part, rot_deg)
    return (max(abs(x0), abs(x1), 0.0) + clearance_mm,
            max(abs(y0), abs(y1), 0.0) + clearance_mm)


def courtyard_offset_rect(
    part,
    *,
    rot_deg: float | None = None,
    clearance_mm: float = COURTYARD_CLEARANCE_MM,
) -> tuple[float, float, float, float]:
    """Courtyard box ``(x0, y0, x1, y1)`` **relative to the footprint origin**
    at ``rot_deg`` (default ``part.rotation_deg``), grown by ``clearance_mm``.

    SR-1804: the real, offset box — for a pin-1-origin 1x20 header at 0° roughly
    ``(-2, -2, 2, 50)``, not the ``(-2, -50, 2, 50)`` a symmetric half-extent
    implies. Add the footprint's ``at`` to get the world rect
    (:func:`courtyard_rect_world` does exactly that)."""
    rot = part.rotation_deg if rot_deg is None else rot_deg
    x0, y0, x1, y1 = _envelope_raw_rect(part, rot)
    return (x0 - clearance_mm, y0 - clearance_mm,
            x1 + clearance_mm, y1 + clearance_mm)


def emitted_courtyard_local(part) -> tuple[float, float, float, float]:
    """SR-2085: the ``*.CrtYd`` rectangle the catalog emitter writes for a
    footprint that is not a library pass-through — :func:`courtyard_offset_rect`
    at 0°, footprint-local. KiCad rotates it by the footprint's ``(at … rot)``,
    which for a multiple of 90° is exactly the placer's box at that rotation,
    so ``courtyards_overlap`` and the placer judge the same rectangle."""
    return courtyard_offset_rect(part, rot_deg=0.0)


def emits_courtyard(part) -> bool:
    """Does the board carry a ``*.CrtYd`` outline for this part — something
    KiCad's ``courtyards_overlap`` can compare? Every catalog-emitted footprint
    does (SR-2085); a library pass-through only when its source draws one."""
    cat = FOOTPRINT_CATALOG.get(part.footprint) or {}
    src = cat.get("library_source_text")
    return not src or ".CrtYd" in src


def courtyard_half_extents(
    part,
    *,
    clearance_mm: float = COURTYARD_CLEARANCE_MM,
) -> tuple[float, float]:
    """Rotation-aware courtyard half-extents ``(hw, hh)`` in mm of the box
    **centred on the footprint origin** that contains the courtyard.

    Walks every pad's 4 corners in the footprint-local frame
    (``px ± pw/2``, ``py ± ph/2``) — plus, for a through-hole library
    footprint, the parsed courtyard/silk/ref-text envelope corners (SR-466) —
    rotates each by ``part.rotation_deg``, and returns
    ``hw = max(|rx|) + clearance``, ``hh = max(|ry|) + clearance``.

    Exact for an origin-centred footprint. For a pin-1-origin footprint it is
    a conservative bound, NOT the courtyard size (SR-1804) — callers that place,
    legalize or measure against the real box use :func:`courtyard_offset_rect`.
    """
    return _envelope_half_extents(part, part.rotation_deg, clearance_mm)


def courtyard_size_half_extents(
    part,
    *,
    rot_deg: float | None = None,
    clearance_mm: float = COURTYARD_CLEARANCE_MM,
) -> tuple[float, float]:
    """True half-SIZE ``(hw, hh)`` of the courtyard box at ``rot_deg`` (default
    ``part.rotation_deg``) — half its width and height, wherever the box sits
    relative to the footprint origin.

    SR-1901: this is the number to use for "how big is the part" (a proximity
    floor, a body span, an area estimate). :func:`courtyard_half_extents` is
    the box centred on the ORIGIN, which for a pin-1-origin footprint is up to
    2x the part on the offset axis (a 1x20 header: ~50 mm for a 27 mm half).
    Bit-identical to it for an origin-centred footprint."""
    x0, y0, x1, y1 = courtyard_offset_rect(part, rot_deg=rot_deg, clearance_mm=clearance_mm)
    return ((x1 - x0) / 2.0, (y1 - y0) / 2.0)


_BODY_BBOX_CACHE: dict[str, tuple[str, tuple | None]] = {}


def _drawn_courtyard_bbox(footprint_key: str) -> tuple[float, float, float, float] | None:
    """Bounding box (footprint-local, no stroke, no clearance) of the ``*.CrtYd``
    graphics a library pass-through footprint draws, or ``None`` when the
    footprint carries none (every pad-only catalog family)."""
    cat = FOOTPRINT_CATALOG.get(footprint_key)
    src = cat.get("library_source_text") if cat else None
    if not src:
        return None
    cached = _BODY_BBOX_CACHE.get(footprint_key)
    if cached is not None and cached[0] == src:
        return cached[1]
    bbox = None
    root = sexpr.loads(src)
    if sexpr.tag_of(root) == "footprint":
        xs: list[float] = []
        ys: list[float] = []
        for child in root[1:]:
            if not isinstance(child, list):
                continue
            if not (sexpr.tag_of(child) or "").startswith("fp_"):
                continue
            if not _graphic_layer(child).endswith(".CrtYd"):
                continue
            pts, _width = _graphic_local_points(child)
            xs.extend(p[0] for p in pts)
            ys.extend(p[1] for p in pts)
        if xs:
            bbox = (min(xs), min(ys), max(xs), max(ys))
    _BODY_BBOX_CACHE[footprint_key] = (src, bbox)
    return bbox


def body_centre_local(bbox: tuple[float, float, float, float]) -> tuple[float, float]:
    """Centre of a footprint-LOCAL body box, with an axis that is centred on the
    origin to :data:`_CENTRED_EPS_MM` returned as exactly ``0.0`` — the same
    noise floor :func:`_envelope_raw_rect` uses, so an origin-centred footprint
    has the offset ``(0.0, 0.0)`` and ``origin + offset`` is the origin, bit for
    bit."""
    cx, cy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
    return (0.0 if abs(cx) <= _CENTRED_EPS_MM else cx,
            0.0 if abs(cy) <= _CENTRED_EPS_MM else cy)


def body_bbox_local(part) -> tuple[float, float, float, float]:
    """The part's BODY box in the footprint's own frame (no clearance, no
    Reference text): the courtyard KiCad sees, as :func:`body_centre_offset`
    describes it. All zeros for a footprint with no pads and no drawing."""
    bbox = _drawn_courtyard_bbox(part.footprint)
    if bbox is not None and is_back(part):
        bbox = mirror_bbox(bbox)
    if bbox is None:
        xs: list[float] = []
        ys: list[float] = []
        # SR-3561: the copper, as ``placement_board`` boxes the pads of a
        # footprint that draws no courtyard — not the pads' positions
        for (_num, (px, py), (pw, ph)) in copper_pads(catalog_entry(part)):
            xs.extend((px - pw / 2, px + pw / 2))
            ys.extend((py - ph / 2, py + ph / 2))
        if not (FOOTPRINT_CATALOG.get(part.footprint) or {}).get("library_source_text"):
            # SR-2085: an ingested footprint's emitted courtyard also spans the
            # body it draws (empty for a static family: the pad union as before).
            drawn = _drawn_extent_corner_points(part.footprint)
            for (dx, dy) in (mirror_points(drawn) if is_back(part) else drawn):
                xs.append(dx)
                ys.append(dy)
        if not xs:
            return (0.0, 0.0, 0.0, 0.0)
        bbox = (min(xs), min(ys), max(xs), max(ys))
    return bbox


def body_centre_offset(part, *, rot_deg: float | None = None) -> tuple[float, float]:
    """SR-1943 — where the part's BODY centre sits relative to its footprint
    origin at ``rot_deg`` (default ``part.rotation_deg``), board frame.

    The body is the courtyard KiCad itself sees: the drawn ``*.CrtYd`` outline
    of a library footprint, else the pad union — for a catalog-emitted
    footprint unioned with the body it draws, which is the centre of the
    courtyard the emitter writes (SR-2085, :func:`emitted_courtyard_local`).
    Deliberately not :func:`courtyard_offset_rect`: that is the
    placer's SPACING envelope, which for a through-hole part also spans its
    silkscreen and Reference text — a DIP-8's is centred 1 mm north of the
    package. This is the point "which side of the IC is it on" is measured
    from, and it is the same point :func:`placement_board.body_centres` reads
    back off an emitted board.

    Exactly ``(0.0, 0.0)`` for an origin-centred footprint. A pin-1-origin one
    (pin header, DIP, radial/axial THT) is offset by half its pin row: a 1x08
    header by 8.89 mm."""
    rot = part.rotation_deg if rot_deg is None else rot_deg
    bbox = body_bbox_local(part)
    cx, cy = body_centre_local(bbox)
    if cx == 0.0 and cy == 0.0:
        return (0.0, 0.0)
    return _rotate2(cx, cy, rot)


def body_centre_world(part, *, at: tuple[float, float],
                      rot_deg: float | None = None) -> tuple[float, float]:
    """The part's body centre on the board with its footprint ORIGIN at ``at``
    (:func:`body_centre_offset`). ``at`` itself for an origin-centred part."""
    ox, oy = body_centre_offset(part, rot_deg=rot_deg)
    return (at[0] + ox, at[1] + oy)


def courtyard_rect_world(
    part,
    *,
    at: tuple[float, float],
    rot_deg: float | None = None,
) -> tuple[float, float, float, float]:
    """Axis-aligned world bbox ``(x0, y0, x1, y1)`` of the part courtyard.

    ``at`` is the footprint **origin** (what the emitter writes as ``(at x y)``),
    which is the courtyard centre only for an origin-centred footprint (SR-1804).
    Uses ``rot_deg`` when given, else ``part.rotation_deg``; the box is computed
    at the effective rotation, so the returned AABB tightly bounds the rotated
    courtyard.
    """
    x0, y0, x1, y1 = courtyard_offset_rect(part, rot_deg=rot_deg)
    ax, ay = at
    return (ax + x0, ay + y0, ax + x1, ay + y1)


def _half_extents_at(part, rot_deg: float) -> tuple[float, float]:
    """Origin-centred courtyard half-extents at an arbitrary rotation (see
    :func:`courtyard_half_extents` — a conservative bound for an offset part)."""
    return _envelope_half_extents(part, rot_deg, COURTYARD_CLEARANCE_MM)


def pad_world_positions(
    part,
    *,
    at: tuple[float, float],
    rot_deg: float | None = None,
) -> dict[str, tuple[float, float]]:
    """Pad number → world ``(x, y)`` centre, mirroring ``_compute_pad_bbox``.

    Each local pad centre ``(px, py)`` is rotated by the effective rotation,
    then translated by ``at``. Uses ``rot_deg`` when given, else
    ``part.rotation_deg``. A number with several apertures (the SOT-223 tab is
    a second pad "2") resolves to its lead, whatever the file order (SR-2826).
    """
    rot = part.rotation_deg if rot_deg is None else rot_deg
    cat = catalog_entry(part)
    ax, ay = at
    out: dict[str, tuple[float, float]] = {}
    for num, ((px, py), _size) in lead_apertures(cat["pads"]).items():
        rx, ry = _rotate2(px, py, rot)
        out[num] = (ax + rx, ay + ry)
    return out


def back_pose_in_place(
    part,
    *,
    at: tuple[float, float],
    rot_deg: float,
) -> tuple[tuple[float, float], float]:
    """SR-3506 — the back-side pose ``(at, rot_deg)`` of a part that was placed as
    a FRONT-side part at the given pose and is now moved to the back.

    A back-side footprint is the front-side one mirrored (KiCad's flip), so a
    part cannot keep both its pose and the ground it covers. The placer cleared
    the ground: this returns the pose whose envelope (:func:`courtyard_offset_rect`)
    is exactly the packed one. A box has two mirror lines through its centre,
    and the one that moves the pads least is taken:

    * across the local x axis — rotation kept, origin shifted along local y by
      twice the envelope centre's offset. For a part centred on its origin with
      its pads on that axis (every chip passive) this is the packed pose itself
      and no pad moves;
    * across the local y axis — rotation + 180°, origin shifted along local x.
      A single-row header on a pin-1 origin keeps every pin where it was.

    ``part`` is the front-side part (its ``layer`` is not read)."""
    x0, y0, x1, y1 = _envelope_raw_rect(_Front(part), 0.0)
    cx, cy = body_centre_local((x0, y0, x1, y1))
    pads = [pos for _num, pos, _size in FOOTPRINT_CATALOG[part.footprint]["pads"]]
    across_x = sum(abs(py - cy) for _px, py in pads)
    across_y = sum(abs(px - cx) for px, _py in pads)
    if across_x <= across_y + _CENTRED_EPS_MM:
        if cy == 0.0:
            return at, rot_deg              # the packed pose, untouched
        dx, dy = _rotate2(0.0, 2.0 * cy, rot_deg)
        return (at[0] + dx, at[1] + dy), rot_deg
    dx, dy = _rotate2(2.0 * cx, 0.0, rot_deg) if cx else (0.0, 0.0)
    return (at[0] + dx, at[1] + dy), (float(rot_deg) + 180.0) % 360.0


class _Front:
    """``part`` read as a front-side part, whatever its ``layer`` says."""

    layer = "F.Cu"

    def __init__(self, part):
        self._part = part

    def __getattr__(self, name):
        return getattr(self._part, name)


def aabb_overlap_area(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> float:
    """Overlap area (mm²) of two ``(x0, y0, x1, y1)`` rects; 0.0 if disjoint."""
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    dx = min(ax1, bx1) - max(ax0, bx0)
    dy = min(ay1, by1) - max(ay0, by0)
    if dx <= 0.0 or dy <= 0.0:
        return 0.0
    return dx * dy


# --- edge-based pad-to-pad distance (the trace-length metric) ----------------
#
# A connecting trace runs **edge to edge** — pad boundary to pad boundary — not
# centre to centre. Centre-to-centre overstates the trace by ~half each pad's
# span and, worse, *mis-ranks orientations*: a wide pad (the TPS61235 SW pad is
# ~3 mm) has a far *centre* but a near *edge*. For "which way should this pad
# face / which rotation", the edge gap is the right objective; the centre is an
# artifact of pad size. (See ``design/trace_distance_metric_kickoff_2026-06-15``.)
#
# Pads here sit at 0/90/180/270, so the world rect is axis-aligned (w/h swap at
# 90/270) and the AABB-of-rotated-corners IS the exact rect — no inflation. At an
# off-grid rotation the AABB slightly *overstates* the rect; that's the honest
# first cut the kickoff calls for (a later refinement could project along the
# connection axis). 0 when the rects overlap.


def pad_local_size(footprint: str, pad_num: str | int) -> tuple[float, float] | None:
    """Footprint-local pad size ``(pw, ph)`` for ``pad_num``; ``None`` if the
    footprint or pad is unknown."""
    cat = FOOTPRINT_CATALOG.get(footprint)
    if not cat:
        return None
    hit = lead_apertures(cat["pads"]).get(str(pad_num))
    return None if hit is None else tuple(hit[1])


def _rect_aabb(cx: float, cy: float, pw: float, ph: float,
               rot_deg: float) -> tuple[float, float, float, float]:
    """World AABB ``(x0, y0, x1, y1)`` of a pad rect centred at ``(cx, cy)`` with
    footprint-local size ``(pw, ph)`` under footprint rotation ``rot_deg``. Exact
    for rot ∈ {0, 90, 180, 270}; an AABB (slight over-estimate) otherwise."""
    hw, hh = pw / 2.0, ph / 2.0
    xs: list[float] = []
    ys: list[float] = []
    for ox, oy in ((-hw, -hh), (hw, -hh), (-hw, hh), (hw, hh)):
        rx, ry = _rotate2(ox, oy, rot_deg)
        xs.append(cx + rx)
        ys.append(cy + ry)
    return (min(xs), min(ys), max(xs), max(ys))


def pad_rect_world(footprint, pad_num: str | int,
                   center: tuple[float, float],
                   rot_deg: float) -> tuple[float, float, float, float] | None:
    """World AABB of pad ``pad_num`` placed with its centre at ``center`` under
    footprint rotation ``rot_deg``. ``None`` if the pad/footprint is unknown.

    ``center`` is the pad's *world* position (e.g. from
    :func:`analysis.pdn._parse_pads` or :func:`pad_world_positions`); the pad's
    size is read from the catalog, so this composes with a measured PCB.

    SR-3531: the box is the pad's COPPER. A pad whose drill carries an
    ``(offset …)`` has its shape that far from its position, so the box is moved
    by the entry's offset for it, turned by ``rot_deg``. ``footprint`` is a
    catalog key or a PART: an offset is footprint-local, so for a back-side part
    it is the mirrored one, and only a part says which side it is on (a key is
    the front-side footprint, as everywhere in this module).

    SR-3561: a pad drawn off-axis inside its footprint (the entry's
    ``pad_angles``) is the box of the turned rectangle, at ``rot_deg`` plus its
    own angle — the angle the emitter writes on the pad, and the rule of
    :func:`.stitching._circuit_pad_boxes`. Mirrored for a back-side PART.

    #192: a ``custom`` pad is the bounding box of its anchor and primitives
    (:func:`.custom_pad.copper_box`; a box is what this returns), moved with
    ``center`` as the pad's position moves."""
    if isinstance(footprint, str):
        cat = FOOTPRINT_CATALOG.get(footprint)
    else:       # the entry in the part's stored frame, as pad_world_positions reads it
        cat = catalog_entry(footprint) if FOOTPRINT_CATALOG.get(footprint.footprint) else None
    if not cat:
        return None
    hit = lead_apertures(cat["pads"]).get(str(pad_num))
    if hit is None:
        return None
    (px, py), (pw, ph) = hit
    cx, cy = center
    box = copper_box(cat, str(pad_num), (px, py), (pw, ph)) \
        if cat.get("pad_primitives") else None
    if box is not None:
        (bx, by), (bw, bh) = box
        ox, oy = _rotate2(bx - px, by - py, rot_deg)
        return _rect_aabb(cx + ox, cy + oy, bw, bh, rot_deg)
    if cat.get("pad_shape_offsets"):
        dx, dy = shape_offset(cat, pad_num, (px, py), (pw, ph))
        ox, oy = _rotate2(dx, dy, rot_deg)
        cx, cy = cx + ox, cy + oy
    angles = cat.get("pad_angles")
    own = float(angles.get(str(pad_num)) or 0.0) if angles else 0.0
    return _rect_aabb(cx, cy, pw, ph, rot_deg + own if own else rot_deg)


def rect_gap(a: tuple[float, float, float, float],
             b: tuple[float, float, float, float]) -> float:
    """Minimum distance between two axis-aligned ``(x0, y0, x1, y1)`` rects; 0.0
    when they overlap or touch."""
    dx = max(0.0, a[0] - b[2], b[0] - a[2])
    dy = max(0.0, a[1] - b[3], b[1] - a[3])
    return math.hypot(dx, dy)


def pad_edge_gap(fp_a, pad_a: str | int, center_a: tuple[float, float],
                 rot_a: float,
                 fp_b, pad_b: str | int, center_b: tuple[float, float],
                 rot_b: float) -> float:
    """Edge-to-edge gap (mm) between two pads given each pad's footprint (a
    catalog key or a part, as :func:`pad_rect_world` takes it), pad
    number, world centre, and footprint rotation. Falls back to the centre-to-
    centre distance if either pad size is unknown, so callers always get a
    monotone number."""
    ra = pad_rect_world(fp_a, pad_a, center_a, rot_a)
    rb = pad_rect_world(fp_b, pad_b, center_b, rot_b)
    if ra is None or rb is None:
        return math.hypot(center_a[0] - center_b[0], center_a[1] - center_b[1])
    return rect_gap(ra, rb)
