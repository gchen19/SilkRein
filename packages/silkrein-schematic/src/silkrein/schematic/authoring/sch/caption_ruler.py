"""The caption ruler (SR-1289, SR-1802) — is a wire drawn THROUGH a part's caption?

Pure geometry over two bboxes, lifted out of :mod:`boundary_score` so the
oversized module does not carry it (SR-1663). :mod:`pair_classify` is the only
consumer.
"""

from __future__ import annotations

#: SR-1289. A wire drawn straight THROUGH a part's caption is one of the most
#: visible defects on a sheet, and it could not be scored above COSMETIC: the
#: pair classifies HARD only above ``DEFAULT_COSMETIC_AREA_THRESHOLD_MM2`` =
#: 0.5, but a wire is modelled 0.1 mm thick and a caption box is ~1.70 mm tall,
#: so a perpendicular crossing tops out at 0.17 mm² — a third of the threshold.
#: Corpus census: 230 wire x caption overlaps, ZERO above it.
#:
#: Lowering the threshold is not the fix. For a 1-D object over text, "how much
#: area do you cover" and "do you cross the glyphs" are unrelated questions, so
#: any threshold low enough to catch a crossing also reclassifies every
#: legitimate stub graze. The predicate has to be GEOMETRIC — the same reason
#: SR-192 S3 chose one over an area signature, and the same reason
#: ``detect_text_eclipse`` prices an obscured FRACTION.
#:
#: The measure: clip the wire's CENTRELINE to the caption box and compare the
#: chord against the caption's extent along the wire's own direction. A wire
#: that enters one side and leaves the other traverses 1.0 — the text is cut in
#: half. A stub that stops at the edge, or clips a corner, traverses a little.
_WIRE_CAPTION_TRAVERSAL_FRACTION = 0.9

#: SR-1802 — a traversal is only worth HARD when it is a STRIKE-THROUGH.
#:
#: The bbox ruler sees a caption as one rectangle of ink. It is not: at 1.27 mm
#: the stroke font inks roughly a 0.6-font column per character with ~0.3 font of
#: whitespace between them, and the scorer has no glyph outlines. So the two
#: geometries differ in what they can be trusted to say:
#:
#:   * a wire running ALONG the reading axis inside the glyph band crosses EVERY
#:     character's strokes — a clean line through "10uF". Measured with the SVG
#:     oracle on the 101 routine goldens: 4 of 4 such findings carry real shared
#:     ink (0.120-0.147 mm²), and the renders read them as defaced text.
#:   * a wire crossing the reading axis PERPENDICULAR cuts one character column,
#:     and whether that column holds a stem or the gap beside it is sub-glyph
#:     detail a bbox cannot resolve. Measured over the same corpus: 7 of 18 carry
#:     ink, 11 carry NONE (7 of those under half a pixel at 300 dpi, i.e. a line
#:     drawn between two characters: "10|0nF", "2N|3906"). A 39 %-precision
#:     predicate must not report HARD, and the renders agree — the misses read
#:     perfectly, the hits read as one nicked stem.
#:
#: So the perpendicular case reports SOFT: still a finding a reviewer should look
#: at, but not a claim the text is unreadable. Promoting it needs glyph geometry
#: (the SVG ink oracle in ``design/data/sch_gd_1802/scripts/svg_ink.py``), not a
#: lower threshold — the SR-1705 shape again. :func:`_wire_strikes_through_caption`
#: is the predicate.


def _wire_centreline(bb: tuple[float, float, float, float]):
    """``(p0, p1, is_vertical)`` for a thin axis-aligned wire bbox.

    The parser models a wire as a 0.1 mm-thick rectangle, so its centreline is
    the mid-line of the long axis — recoverable from the bbox alone, which is
    all a scored obstacle carries.
    """
    x0, y0, x1, y1 = bb
    w, h = x1 - x0, y1 - y0
    if h >= w:                                   # vertical (or a point)
        x = (x0 + x1) / 2.0
        return (x, y0), (x, y1), True
    y = (y0 + y1) / 2.0
    return (x0, y), (x1, y), False


def _centreline_across_glyph_band(
    wire_bbox: tuple[float, float, float, float],
    band: tuple[float, float, float, float],
) -> bool:
    """Is the wire's centreline ACROSS ``band`` — inside it on the axis the wire
    does NOT travel along?

    SR-1802. The traversal fraction below is measured along the wire's OWN axis,
    which says how far the wire runs but nothing about whether it runs over the
    glyphs. Without this test a wire drawn PARALLEL to a caption and just clear
    of it — 0.23 mm under the baseline of a horizontal Reference, say — scores a
    94-98 % traversal and reads as a strike-through it is not: measured on 5 of
    the 101 routine goldens (back_to_back_fet, debug_header_cortex10,
    mosfet_high_side_switch, tl431_shunt_ref, tps7h4012), all with zero shared
    ink under the SVG oracle. ``band`` must therefore be the DRAWN GLYPH BAND
    and not the padded keep-out box, or the same parallel wire passes this test
    on 0.27 mm of blank margin.
    """
    (ax, ay), _, vertical = _wire_centreline(wire_bbox)
    x0, y0, x1, y1 = band
    return (x0 <= ax <= x1) if vertical else (y0 <= ay <= y1)


def _wire_strikes_through_caption(
    wire_bbox: tuple[float, float, float, float],
    caption_rotation_deg: float,
) -> bool:
    """Does the wire run ALONG the caption's reading axis — a strike-through?

    See :data:`_WIRE_CAPTION_TRAVERSAL_FRACTION`'s note for why this separates a
    verdict the bbox ruler can make (every glyph is crossed) from one it cannot
    (one character column, stem or gap unknown). A caption reads vertically at
    90/270; ``rotation_deg`` is 0 for the kinds that carry none, which is the
    horizontal case.
    """
    _, _, wire_vertical = _wire_centreline(wire_bbox)
    caption_vertical = round(caption_rotation_deg) % 180 != 0
    return wire_vertical == caption_vertical


def _wire_caption_traversal(
    wire_bbox: tuple[float, float, float, float],
    text_bbox: tuple[float, float, float, float],
) -> float:
    """How much of ``text_bbox`` the wire's centreline crosses, in [0, 1].

    1.0 means the centreline spans the caption from one side to the other along
    the wire's direction of travel — the reader sees the text cut. Near 0 means
    it clipped an edge. Returns 0.0 when the centreline is not ACROSS the box
    (:func:`_centreline_across_glyph_band`).

    ``text_bbox`` is the caption's DRAWN GLYPH BAND, not its keep-out bbox: the
    caller passes ``_annotation_ink_zone``. Measuring on the keepout put 22 of
    the 48 corpus findings in a blank side bearing and 5 more under the baseline
    (SR-1802; SR-1705's lesson that a keep-out box is not ink).
    """
    if not _centreline_across_glyph_band(wire_bbox, text_bbox):
        return 0.0                                # centreline beside the glyphs
    (ax, ay), (bx, by), vertical = _wire_centreline(wire_bbox)
    tx0, ty0, tx1, ty1 = text_bbox
    if vertical:
        lo, hi = max(min(ay, by), ty0), min(max(ay, by), ty1)
        span = ty1 - ty0
    else:
        lo, hi = max(min(ax, bx), tx0), min(max(ax, bx), tx1)
        span = tx1 - tx0
    if span <= 0.0:
        return 0.0
    return max(0.0, min(1.0, (hi - lo) / span))
