"""SR-2155 — the ink a power glyph actually draws, for pricing a same-net PILEUP.

``pair_classify._power_symbol_x_power_symbol`` used to price every same-net
glyph x glyph overlap COSMETIC (``same_net_power_symbol_overlap``: "a doubled
rail marker"). That is right for the two shapes the corpus ships by design:

* the serializer's driver ``PWR_FLAG`` stacked on its rail glyph's OWN anchor
  (45 stacks on 37 of the 101 goldens) — one marker point;
* identical glyphs stacked on one anchor (``usb_front_end_c``'s three GNDs) —
  they print as one glyph.

It is wrong for a glyph from a DIFFERENT anchor drawn onto another marker:
``lt8640`` / ``tps61235`` ship a cap's GND triangle drawn into the regulator's
PWR_FLAG diamond, and SR-2125's dual_ldo_power_tree retry drew C3's GND onto U1's
GND + PWR_FLAG — three glyphs on one spot, read as a single smudge. The bbox
cannot tell those apart (a GND's box is 3.4 x 3.2 mm of keep-out around a 2.54 mm
triangle; ``tps61088``'s flag sits beside two GNDs with a visible gap and its box
still reads 0.77 mm2), so the rule measures the DRAWN ink: the stock KiCad
``power:`` lib_symbol geometry, as polygons in the glyph's own frame.

Glyph geometry (lib units, along the pin axis from the anchor, ``a``; across it,
``l``) — read off the ``lib_symbols`` the emitter writes:

* GND family:  stem 0 -> 1.27, triangle base at a=1.27 (|l| <= 1.27), apex a=2.54
* PWR_FLAG:    stem 0 -> 1.27, diamond 1.27 -> 2.54, |l| <= 1.016
* rail arrows (+3V3, VCC, VDD, +5V, ...): stem 0 -> 2.54, head 1.27 -> 2.54,
  |l| <= 0.762 (an open chevron; its hull is what the eye reads as the marker).
  VSS / VEE are this open arrow, and a negative rail (-5V, -12V, ...) is the
  same hull drawn as a closed, filled head (SR-2450).

The net-name text is deliberately NOT ink here: a same-net glyph on its own
rail's name is the coincident-flag idiom above, not a pileup.
"""
from __future__ import annotations

from .pwr_flag_glyph_ink import PWR_FLAG_LIB_ID

Pt = tuple[float, float]
Poly = list[Pt]

_STEM_HALF = 0.0762      # half KiCad's 0.1524 mm default stroke

_GND_POLYS: list[Poly] = [
    [(0.0, -_STEM_HALF), (1.27, -_STEM_HALF), (1.27, _STEM_HALF), (0.0, _STEM_HALF)],
    [(1.27, -1.27), (2.54, 0.0), (1.27, 1.27)],
]
_FLAG_POLYS: list[Poly] = [
    [(0.0, -_STEM_HALF), (1.27, -_STEM_HALF), (1.27, _STEM_HALF), (0.0, _STEM_HALF)],
    [(1.27, 0.0), (1.905, -1.016), (2.54, 0.0), (1.905, 1.016)],
]
_RAIL_POLYS: list[Poly] = [
    [(0.0, -_STEM_HALF), (1.27, -_STEM_HALF), (1.27, _STEM_HALF), (0.0, _STEM_HALF)],
    [(1.27, -0.762), (2.54, 0.0), (1.27, 0.762)],
]

#: Anchors closer than this are ONE marker point (the stacked driver flag, an
#: identical-glyph stack) — the doubled-marker case, which stays COSMETIC.
COINCIDENT_ANCHOR_MM = 0.05


def _is_ground(lib_id: str) -> bool:
    name = lib_id.split(":", 1)[-1].upper()
    # SR-2450: not VSS / VEE — the stock library draws both as the up-arrow
    # (``(xy 0 0) (xy 0 2.54) (xy 0.762 1.27) (xy -0.762 1.27) …``), so their
    # ink is the rail hull, not a triangle.
    return name.startswith("GND") or name in ("EARTH", "CHASSIS")


def _local_polys(lib_id: str) -> list[Poly]:
    if lib_id == PWR_FLAG_LIB_ID:
        return _FLAG_POLYS
    if _is_ground(lib_id):
        return _GND_POLYS
    return _RAIL_POLYS


def glyph_direction(pwr) -> tuple[int, int] | None:
    """Unit screen direction the glyph grows from its anchor: away from the bbox
    edge the anchor sits on (the same reading ``pwr_flag_direction`` uses).
    ``None`` when the anchor is on no single edge."""
    ax, ay = pwr.anchor
    x0, y0, x1, y1 = pwr.bbox
    tol = 0.05
    hits = [d for d, on in (((0, -1), abs(ay - y1) <= tol), ((0, 1), abs(ay - y0) <= tol),
                            ((-1, 0), abs(ax - x1) <= tol), ((1, 0), abs(ax - x0) <= tol))
            if on]
    return hits[0] if len(hits) == 1 else None


def glyph_ink_polys(pwr) -> list[Poly] | None:
    """The glyph's drawn ink as convex polygons in sheet mm, or ``None`` when its
    direction cannot be read off the bbox."""
    d = glyph_direction(pwr)
    if d is None:
        return None
    ax, ay = pwr.anchor
    dx, dy = d
    # lateral unit = d rotated 90 degrees; the glyphs are symmetric, so its sign
    # does not matter.
    lx, ly = -dy, dx
    return [[(ax + a * dx + w * lx, ay + a * dy + w * ly) for a, w in poly]
            for poly in _local_polys(getattr(pwr, "lib_id", ""))]


def _area(poly: Poly) -> float:
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return abs(s) / 2.0


def _clip(subject: Poly, clip: Poly) -> Poly:
    """Sutherland-Hodgman: ``subject`` clipped to the CONVEX polygon ``clip``."""
    def orient(poly: Poly) -> float:
        return sum(poly[i][0] * poly[(i + 1) % len(poly)][1]
                   - poly[(i + 1) % len(poly)][0] * poly[i][1] for i in range(len(poly)))
    sign = 1.0 if orient(clip) >= 0 else -1.0
    out = list(subject)
    for i in range(len(clip)):
        if not out:
            break
        cx0, cy0 = clip[i]
        cx1, cy1 = clip[(i + 1) % len(clip)]

        def side(p: Pt, cx0=cx0, cy0=cy0, cx1=cx1, cy1=cy1) -> float:
            return sign * ((cx1 - cx0) * (p[1] - cy0) - (cy1 - cy0) * (p[0] - cx0))

        inp, out = out, []
        for j in range(len(inp)):
            p, q = inp[j], inp[(j + 1) % len(inp)]
            sp, sq = side(p), side(q)
            if sp >= 0:
                out.append(p)
            if (sp >= 0) != (sq >= 0):
                t = sp / (sp - sq)
                out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
    return out


def ink_area(pwr) -> float:
    polys = glyph_ink_polys(pwr)
    return sum(_area(p) for p in polys) if polys else 0.0


def shared_ink(a, b) -> float | None:
    """mm2 of drawn glyph ink ``a`` and ``b`` share, or ``None`` when either
    glyph's direction is unreadable."""
    pa, pb = glyph_ink_polys(a), glyph_ink_polys(b)
    if pa is None or pb is None:
        return None
    return sum(_area(_clip(p, q)) for p in pa for q in pb)


def anchors_coincide(a, b) -> bool:
    return (abs(a.anchor[0] - b.anchor[0]) <= COINCIDENT_ANCHOR_MM
            and abs(a.anchor[1] - b.anchor[1]) <= COINCIDENT_ANCHOR_MM)


def _seg_dist(p: Pt, q: Pt, r: Pt, s: Pt) -> float:
    """Distance between segments pq and rs (0 when they cross)."""
    def cross(o: Pt, a: Pt, b: Pt) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    d1, d2 = cross(r, s, p), cross(r, s, q)
    d3, d4 = cross(p, q, r), cross(p, q, s)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 and d2 and d3 and d4:
        return 0.0

    def pt_seg(x: Pt, a: Pt, b: Pt) -> float:
        vx, vy = b[0] - a[0], b[1] - a[1]
        ll = vx * vx + vy * vy
        t = 0.0 if ll == 0 else max(0.0, min(1.0, ((x[0] - a[0]) * vx + (x[1] - a[1]) * vy) / ll))
        return ((x[0] - a[0] - t * vx) ** 2 + (x[1] - a[1] - t * vy) ** 2) ** 0.5
    return min(pt_seg(p, r, s), pt_seg(q, r, s), pt_seg(r, p, q), pt_seg(s, p, q))


#: SR-1062: ``_poly_gap`` is a pure function of its two vertex lists, and the
#: legibility-refine descent re-scores the same glyph pairs frame after frame
#: (every unmoved pair of same-net glyphs, ~1.3 M point-segment distances per
#: tps7h4012 build). Keyed on the exact vertex floats; bounded by a wholesale
#: clear so it can never grow without limit.
_POLY_GAP_MEMO: dict = {}
_POLY_GAP_MEMO_MAX = 50_000


def _poly_gap(pa: Poly, pb: Poly) -> float:
    key = (tuple(pa), tuple(pb))
    hit = _POLY_GAP_MEMO.get(key)
    if hit is not None:
        return hit
    gap = _poly_gap_uncached(pa, pb)
    if len(_POLY_GAP_MEMO) >= _POLY_GAP_MEMO_MAX:
        _POLY_GAP_MEMO.clear()
    _POLY_GAP_MEMO[key] = gap
    return gap


def _poly_gap_uncached(pa: Poly, pb: Poly) -> float:
    if _area(_clip(pa, pb)) > 0.0:
        return 0.0
    return min(_seg_dist(pa[i], pa[(i + 1) % len(pa)], pb[j], pb[(j + 1) % len(pb)])
               for i in range(len(pa)) for j in range(len(pb)))


def ink_gap(a, b) -> float | None:
    """Clear air (mm) between two glyphs' drawn ink; 0 when they touch or
    overlap. ``None`` when either direction is unreadable."""
    pa, pb = glyph_ink_polys(a), glyph_ink_polys(b)
    if pa is None or pb is None:
        return None
    return min(_poly_gap(p, q) for p in pa for q in pb)


# ---- a WIRE against the glyph's ink (SR-1954) --------------------------------
#: KiCad's default stroke, the pen of both the wire and the glyph's outline.
PEN_MM = 0.1524
#: A gap between the wire's pen and the glyph's pen narrower than this still
#: reads as contact: SR-1802's ``BORDERLINE_MM``
#: (``design/data/sch_gd_1802/scripts/classify_1802.py``), half a pixel at
#: 300 dpi — a gap no render the judge sees can draw.
WIRE_INK_TOUCH_BAND_MM = 0.05


def _seg_poly_dist(a: Pt, b: Pt, poly: Poly) -> float:
    """Distance from segment ab to convex ``poly`` (0 when it enters or crosses)."""
    n = len(poly)
    if n >= 3 and (_area(_clip([a, b, b, a], poly)) > 0.0 or _point_in_convex(a, poly)
                   or _point_in_convex(b, poly)):
        return 0.0
    return min(_seg_dist(a, b, poly[i], poly[(i + 1) % n]) for i in range(n))


def _point_in_convex(p: Pt, poly: Poly) -> bool:
    sign = 0
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        c = (x1 - x0) * (p[1] - y0) - (y1 - y0) * (p[0] - x0)
        if c == 0:
            continue
        s = 1 if c > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def wire_ink_clearance(seg, pwr) -> float | None:
    """Pen clearance (mm) between a wire's centreline ``seg`` and the glyph's
    DRAWN ink: the closest distance to the glyph polygons less the two pens
    (the stem polygon is already one pen wide, so it gives up only the wire's
    half). Negative = the pens overlap; ``None`` when the glyph's direction is
    unreadable and the caller keeps its box verdict.

    SR-1954: ``pair_classify``'s two WIRE × POWER_SYMBOL rules priced the wire
    against ``_power_glyph_box`` — the keep-out, 2.6 mm wide and 3.4 mm deep —
    while the arrow KiCad draws is ±0.762 × 2.54 and the triangle ±1.27 × 2.54.
    On the two heaviest hand references 2 of 19 LETHAL ``wire_over_power_glyph``
    were a wire 0.22 / 0.51 mm clear of the triangle."""
    polys = glyph_ink_polys(pwr)
    if polys is None:
        return None
    a, b = seg
    half = PEN_MM / 2.0
    best = None
    for i, poly in enumerate(polys):
        d = _seg_poly_dist(a, b, poly) - half - (0.0 if i == 0 else half)
        best = d if best is None else min(best, d)
    return best


def wire_shares_glyph_ink(seg, pwr) -> bool | None:
    """Does the wire ``seg`` share drawn ink with power symbol ``pwr`` — overlap,
    or a gap under :data:`WIRE_INK_TOUCH_BAND_MM`? ``None`` = unreadable glyph."""
    c = wire_ink_clearance(seg, pwr)
    return None if c is None else c < WIRE_INK_TOUCH_BAND_MM


# ---- the pileup verdict ---------------------------------------------------
#: A same-net glyph from ANOTHER anchor whose drawn ink comes within this of a
#: PWR_FLAG's reads as part of the flag: the default 0.1524 mm stroke makes
#: anything closer print as touching. Census (101 shipped goldens + the SR-2125
#: retry): every flag pair at <= this is 0.000 mm apart or overlapping (lt8640,
#: tps61235, dual_ldo_power_tree@SR-2125); the nearest clean one is tps61088 at
#: 0.629 mm, a visible gap.
PILEUP_FLAG_TOUCH_MM = 0.1524

#: A same-net glyph from another anchor drawn over this fraction of the
#: smaller glyph's ink. No shipped golden has ANY shared ink between
#: non-coincident non-flag glyphs (the GND columns at 2.54 mm pitch kiss at a
#: corner, 0 mm2), so the floor is set by legibility, not by the corpus.
#:
#: #531: it was 0.25, a hair above every way two GND triangles can cross on the
#: 1.27 mm grid: perpendicular 0.225 (0.41 mm2, the lt3045 re-pick that read as
#: one star), side by side at 1.27 mm 0.223, base to base 0.208. Below those the
#: next grid pose is 0.107, one glyph's STEM through the other's triangle.
PILEUP_INK_FRACTION = 0.20


def pileup_verdict(a, b) -> str | None:
    """Description of a same-net power-glyph PILEUP between ``a`` and ``b``
    (callers pass two same-net power symbols whose bboxes overlap), or ``None``
    when the overlap is the harmless doubled marker.

    Harmless, kept COSMETIC: anchors that coincide (the driver flag stacked on
    its own rail glyph; identical stacked glyphs); glyphs that only share bbox
    keep-out; parallel glyphs in a pin-pitch column that kiss at a corner.
    A pileup: a glyph from another anchor touching a PWR_FLAG (it hides the
    flag), or drawn over >= PILEUP_INK_FRACTION of a glyph's ink."""
    if anchors_coincide(a, b):
        return None
    gap = ink_gap(a, b)
    if gap is None:
        return None
    flag = next((o for o in (a, b) if getattr(o, "lib_id", "") == PWR_FLAG_LIB_ID), None)
    if flag is not None and gap <= PILEUP_FLAG_TOUCH_MM:
        other = b if flag is a else a
        return (f"power_symbol '{other.name}' glyph drawn onto the PWR_FLAG on "
                f"net '{flag.name}' from another anchor ({gap:.2f} mm of air) — "
                f"the flag and the marker read as one smudge")
    if gap > 0.0:
        return None
    shared = shared_ink(a, b) or 0.0
    smaller = min(ink_area(a), ink_area(b))
    if smaller > 0.0 and shared / smaller >= PILEUP_INK_FRACTION:
        return (f"two power_symbols on net '{a.name}' from different anchors "
                f"overprint ({shared:.2f} mm² of glyph ink, "
                f"{shared / smaller:.0%} of the smaller glyph)")
    return None
