"""Exemption-free wire-hygiene detector — the geometric "eyes".

The production ``boundary_score`` deliberately EXEMPTS several wire-vs-geometry
relationships from its HARD count: a wire passing through the body of the part it
connects to (own-body), same-net wires drawn over each other, and shared-pin
cases. Those exemptions are correct for ERC/electrical-short purposes, but they
HIDE genuine *visual* defects: a wire visibly running through a cap body, two
wires drawn on top of each other (a doubled/redundant wire), or a wire grazing a
foreign pin.

This module re-reads the emitted ``.kicad_sch`` (the same artifact the scorer
reads) and the obstacle pool parsed from it, then re-tests the raw geometry with
NO exemptions. It is the EXP-D detector: an absolute "what does the drawing
actually look like" measurement that the test suite can pin to zero so these
defects can never silently regress.

Counts produced (all with locations):
  - ``wire_through_body``: a wire segment crossing ANY body interior (incl. the
    wire's own part) via ``_seg_through_bbox``.
  - ``collinear_wire_overlap``: a pair of collinear wire segments that share a
    span > 0.1 mm (drawn-over / doubled), NOT counting mere shared endpoints
    (junctions / chained polyline vertices).
  - ``wire_over_foreign_pin``: a wire passing within ~0.2 mm of a pin tip /
    no-connect marker that is not one of its own endpoints.
  - ``wire_cross``: different-net interior crossings (context only — the gold
    references carry a nonzero count on a real bus, so this is reported, not
    forced to zero).

Geometry source: :func:`obstacle_pool_parser.build_pool_from_sch` gives bodies,
pin tips, and no-connects exactly as drawn; the raw ``(wire …)`` forms are parsed
directly here (multi-point polylines split into consecutive 2-point segments).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from silkroute.core import sexpr
from silkroute.core.sexpr import tag_of

from ...sch.obstacle_pool import _PIN_STUB_HALF_MM, Kind
from ...sch.obstacle_pool_parser import build_pool_from_sch
from ..scorecard import _seg_through_bbox

_XY = tuple[float, float]
_Seg = tuple[_XY, _XY]
_BBox = tuple[float, float, float, float]

# A collinear overlap shorter than this is just a coincident endpoint / junction.
_OVERLAP_MIN_MM = 0.1
# How close a wire may pass to a foreign pin tip before it visually merges with it.
_PIN_NEAR_MM = 0.2
# A no_connect is "connected" (KiCad ``no_connect_connected`` ERC) only by EXACT
# coincidence — a wire endpoint/corner on it, or the NC point lying ON a wire
# segment (collinear pass-through). KiCad connects by coordinate, not proximity, so
# this is tight (sub-grid), unlike the 0.2 mm visual-merge band above. Matching ERC
# keeps ``wire_on_no_connect`` an exact mirror of the violation count.
_NC_ON_WIRE_MM = 1e-3
# A wire may touch a body bbox only briefly (a pin sitting on the body edge).
# Beyond this run length INSIDE/ALONG the body it is "on the body" — the wire
# rides the component outline (e.g. a bus running down the IC's side), which
# gold never does. Distinct from wire_through_body (interior crossing).
_ON_BODY_MIN_MM = 1.0
# Endpoint-coincidence tolerance.
_EPS = 1e-6


def emitted_segments(geometry) -> list:
    """Every drawn, net-tagged segment in ``geometry`` — the *faithful* segment
    set, mirroring what ``serialize`` emits (``serialize.py`` emits one ``(wire)``
    per ``geometry.wires`` entry AND one per consecutive pair of each power
    symbol's ``stub`` / ``flag_stub`` polyline). Returns ``[(a, b, net), …]``,
    zero-length pairs dropped.

    This is the single source of truth the gate was missing: ``_to_pool`` and the
    selector's crossing term both fed ``geometry.wires`` ONLY, so a wire×power-stub
    crossing (F2) and a stub's own geometry were invisible to the in-process gate.

    CAVEAT — restub: ``serialize`` may RELOCATE a colliding power symbol and rewrite
    its ``stub`` (``serialize.py`` ~390) on a translated COPY, so on the rare fixture
    where a relocation fires, these pre-serialize segments can differ from the file.
    For a restub-invariant faithful measurement, prefer the emitted file
    (``parse_wire_segments``); :func:`segments_match_file` is the tripwire that flags
    divergence so the caller knows when the geometry surface is safe to gate on."""
    segs: list = []
    for w in geometry.wires:
        a, b = tuple(w.a), tuple(w.b)
        if abs(a[0] - b[0]) > _EPS or abs(a[1] - b[1]) > _EPS:
            segs.append((a, b, w.net))
    for ps in geometry.power_symbols:
        for poly in (ps.stub, ps.flag_stub):
            for i in range(len(poly) - 1):
                a, b = tuple(poly[i]), tuple(poly[i + 1])
                if abs(a[0] - b[0]) > _EPS or abs(a[1] - b[1]) > _EPS:
                    segs.append((a, b, ps.net))
    return segs


def segments_match_file(geometry, sch_path: Path | str) -> tuple[bool, int, int]:
    """Faithfulness tripwire: does :func:`emitted_segments` reproduce the same
    NUMBER of drawn segments as the serialized artifact? Returns
    ``(ok, n_geometry, n_file)``. A mismatch means ``serialize`` STRUCTURALLY
    added/removed a segment (e.g. a restub relocation), so the in-memory geometry
    surface is NOT safe to gate on for that fixture — measure the file instead.
    (Translation is rigid and does not change the count, so this stays true under
    centering.)

    The count applies serialize's KNOWN grid-snap first: ``serialize`` quantizes
    free corners to the 1.27 mm grid (``_snap_endpoint``) and the artifact drops
    the resulting zero-length fragments, so a benign sub-grid router bend (e.g.
    four_sided IO1's 0.24 mm jog that snaps to zero in the file) would otherwise
    read as a phantom extra segment. Dropping segments that snap to zero models
    that transform — leaving the tripwire to flag only the STRUCTURAL divergences
    it exists for (restub adds/removes a non-degenerate stub, which never zeros).
    Corpus pin tips are on-grid, so this plain grid snap matches serialize's
    pin-tip-exempt snap; an off-grid pin would need the exemption."""
    g = 1.27
    def _snaps_to_zero(a, b) -> bool:
        sa = (round(a[0] / g) * g, round(a[1] / g) * g)
        sb = (round(b[0] / g) * g, round(b[1] / g) * g)
        return abs(sa[0] - sb[0]) <= _EPS and abs(sa[1] - sb[1]) <= _EPS
    n_geom = sum(1 for a, b, _ in emitted_segments(geometry)
                 if not _snaps_to_zero(a, b))
    n_file = len(parse_wire_segments(sch_path))
    return (n_geom == n_file, n_geom, n_file)


def wire_cross_different_net(segments_with_net) -> int:
    """Count DIFFERENT-net interior crossings (one H + one V crossing strictly
    interior to both) given an iterable of ``(a, b, net)`` segments. Same-net
    crossings (a net wiring across itself) and shared-endpoint junctions are NOT
    counted — this is the scorer-faithful ``inter_net_wire_crossing`` measure,
    used to compare against the gold reference's bar."""
    segs = [(a, b, net) for a, b, net in segments_with_net
            if abs(a[0] - b[0]) > _EPS or abs(a[1] - b[1]) > _EPS]
    n = 0
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            a0, a1, na = segs[i]
            b0, b1, nb = segs[j]
            if na == nb:
                continue
            if (_same_pt(a0, b0) or _same_pt(a0, b1)
                    or _same_pt(a1, b0) or _same_pt(a1, b1)):
                continue
            if _segments_cross_interior((a0, a1), (b0, b1)):
                n += 1
    return n


def collinear_wire_overlap_different_net(segments_with_net) -> int:
    """Count DIFFERENT-net collinear overlaps — two axis-aligned segments lying on
    the SAME line and sharing a span > 0.1 mm while carrying DIFFERENT nets, given
    an iterable of ``(a, b, net)`` segments. Two opposite-net wires drawn on top of
    each other read as a SHORT to a human even though KiCad keeps them separate (no
    junction dot → ERC 0/0). This is the net-aware companion to
    :func:`wire_cross_different_net` (the "wires crossing wires" measure) for the
    "wires drawn over each other" defect. Also the metric the orient gate consumes
    to reward a re-orientation that un-stacks a decap's opposite-rail escapes (the
    signal_bus VCC/GND-in-one-column legibility-short).

    Same-net collinear overlaps are merely REDUNDANT (a doubled wire) and are NOT
    counted here — they remain the lower-tier net-BLIND ``collinear_wire_overlap``
    measure (:class:`HygieneReport`). The net-blindness of that count is the bug
    this function fixes: a same-net overlap is cosmetic, a different-net one is a
    legibility-short. Measured off the FULL emitted segment set
    (:func:`emitted_segments` — wires + power-symbol stubs), so an escape wire
    overlapping an opposite-rail stub is caught too; the orient gate measures it
    over ``geometry.wires`` (the signal_bus stack is wire-on-wire)."""
    segs = [(a, b, net) for a, b, net in segments_with_net
            if abs(a[0] - b[0]) > _EPS or abs(a[1] - b[1]) > _EPS]
    n = 0
    for i in range(len(segs)):
        for j in range(i + 1, len(segs)):
            a0, a1, na = segs[i]
            b0, b1, nb = segs[j]
            if na == nb:
                continue
            if _collinear_overlap_len((a0, a1), (b0, b1)) > _OVERLAP_MIN_MM:
                n += 1
    return n


@dataclass
class HygieneReport:
    """Exemption-free wire-hygiene measurement for one emitted schematic."""

    wire_through_body: int = 0
    wire_on_body: int = 0
    wire_over_pin_stub: int = 0
    collinear_wire_overlap: int = 0
    wire_over_foreign_pin: int = 0
    wire_on_no_connect: int = 0
    wire_cross: int = 0
    through_body_locs: list = field(default_factory=list)
    on_body_locs: list = field(default_factory=list)
    pin_stub_locs: list = field(default_factory=list)
    overlap_locs: list = field(default_factory=list)
    foreign_pin_locs: list = field(default_factory=list)
    no_connect_locs: list = field(default_factory=list)
    cross_locs: list = field(default_factory=list)

    @property
    def wire_wire_crossing(self) -> int:
        """Raw exemption-free wire-over-wire crossing count: two wire/stub
        segments whose interiors cross at a point they do NOT share as an
        endpoint, regardless of net. This is the EXP-F headline metric — the
        "wire visibly crossing another wire" the user sees. (Alias for
        ``wire_cross``; the detector counts ALL segments, incl. power stubs.)"""
        return self.wire_cross

    def as_counts(self) -> dict:
        return {
            "wire_through_body": self.wire_through_body,
            "wire_on_body": self.wire_on_body,
            "wire_over_pin_stub": self.wire_over_pin_stub,
            "collinear_wire_overlap": self.collinear_wire_overlap,
            "wire_over_foreign_pin": self.wire_over_foreign_pin,
            "wire_on_no_connect": self.wire_on_no_connect,
            "wire_cross": self.wire_cross,
            "wire_wire_crossing": self.wire_cross,
        }


# --- raw wire parsing -------------------------------------------------------

def parse_wire_segments(sch_path: Path | str | None = None, *, tree: list | None = None) -> list[_Seg]:
    """Every ``(wire (pts (xy …) …))`` split into consecutive 2-point segments.

    Multi-point polylines become N-1 segments. Degenerate (zero-length) segments
    are dropped (they're invisible and only confuse the collinear test).

    ``tree`` (PERF, optional): reuse a pre-parsed S-expr tree instead of re-reading
    and re-parsing the file. Identical result to the path form on the same text."""
    if tree is None:
        tree = sexpr.load(Path(sch_path))
    segs: list[_Seg] = []
    if not isinstance(tree, list):
        return segs
    for node in tree[1:]:
        if not isinstance(node, list) or not node or tag_of(node) != "wire":
            continue
        pts_node = None
        for child in node[1:]:
            if isinstance(child, list) and tag_of(child) == "pts":
                pts_node = child
                break
        if pts_node is None:
            continue
        pts: list[_XY] = []
        for pt in pts_node[1:]:
            if isinstance(pt, list) and len(pt) >= 3 and tag_of(pt) == "xy":
                try:
                    pts.append((float(pt[1]), float(pt[2])))
                except (TypeError, ValueError):
                    continue
        for a, b in zip(pts[:-1], pts[1:]):
            if abs(a[0] - b[0]) > _EPS or abs(a[1] - b[1]) > _EPS:
                segs.append((a, b))
    return segs


# --- geometric helpers ------------------------------------------------------

def _same_pt(a: _XY, b: _XY) -> bool:
    return abs(a[0] - b[0]) <= 1e-3 and abs(a[1] - b[1]) <= 1e-3


def _is_h(a: _XY, b: _XY) -> bool:
    return abs(a[1] - b[1]) <= 1e-3


def _is_v(a: _XY, b: _XY) -> bool:
    return abs(a[0] - b[0]) <= 1e-3


def seg_len_in_bbox(seg: _Seg, bb: _BBox) -> float:
    """Length of an axis-aligned segment that lies inside ``bb`` (boundary
    inclusive). A wire connecting to a pin whose tip is OUTSIDE the body touches
    the body only at a point (→ 0); a wire running ALONG the body edge or across
    it returns the run length. Diagonal segments (not used by the orthogonal
    router) return 0."""
    (ax, ay), (bx, by) = seg
    x0, y0, x1, y1 = bb
    if _is_h(seg[0], seg[1]):
        if not (y0 - _EPS <= ay <= y1 + _EPS):
            return 0.0
        lo, hi = sorted((ax, bx))
        return max(0.0, min(hi, x1) - max(lo, x0))
    if _is_v(seg[0], seg[1]):
        if not (x0 - _EPS <= ax <= x1 + _EPS):
            return 0.0
        lo, hi = sorted((ay, by))
        return max(0.0, min(hi, y1) - max(lo, y0))
    return 0.0


def pin_stub_segment(tip: _XY, body_bbox: _BBox) -> _Seg | None:
    """The pin's drawn stub: from its TIP (outside the body) to the body edge it
    is adjacent to. A right-side pin tip (tx > body.x1, ty in [y0,y1]) gives the
    horizontal stub (tx,ty)->(x1,ty); similarly for the other three sides.
    Returns None if the tip is not just outside one edge (e.g. a corner / a tip
    that coincides with the body — small 2-terminal parts where there is no
    meaningful stub to cross)."""
    tx, ty = tip
    x0, y0, x1, y1 = body_bbox
    inside_y = y0 - _EPS <= ty <= y1 + _EPS
    inside_x = x0 - _EPS <= tx <= x1 + _EPS
    if tx > x1 and inside_y:
        return ((tx, ty), (x1, ty))          # right-side pin, horizontal stub
    if tx < x0 and inside_y:
        return ((tx, ty), (x0, ty))          # left-side pin
    if ty > y1 and inside_x:
        return ((tx, ty), (tx, y1))          # bottom-side pin, vertical stub
    if ty < y0 and inside_x:
        return ((tx, ty), (tx, y0))          # top-side pin
    return None


def _seg_crosses_stub(seg: _Seg, stub: _Seg, tip: _XY) -> bool:
    """True if axis-aligned ``seg`` interior-crosses the pin ``stub`` line — a
    wire raking across the pin graphic between the body edge and the tip. The
    wire that legitimately connects AT the tip shares it as an endpoint and is
    excluded."""
    if _same_pt(seg[0], tip) or _same_pt(seg[1], tip):
        return False
    (sa, sb) = stub
    # Stub is horizontal (right/left pin) or vertical (top/bottom pin).
    if abs(sa[1] - sb[1]) <= _EPS:           # horizontal stub at y=sa[1]
        sx_lo, sx_hi = sorted((sa[0], sb[0]))
        # A vertical wire crossing it: wire at x in (sx_lo,sx_hi), spanning y=sa[1]
        if _is_v(seg[0], seg[1]):
            wx = seg[0][0]
            wy_lo, wy_hi = sorted((seg[0][1], seg[1][1]))
            # SR-127: the stub row must be STRICTLY interior to the wire's span (a
            # wire whose own endpoint lands on the stub row merely TOUCHES it at
            # its L-corner — its own connection — rather than raking THROUGH).
            # Mirrors the boundary_score._wire_crosses_pin_stub fix.
            return (sx_lo + _EPS < wx < sx_hi - _EPS
                    and wy_lo + _EPS < sa[1] < wy_hi - _EPS)
    else:                                    # vertical stub at x=sa[0]
        sy_lo, sy_hi = sorted((sa[1], sb[1]))
        if _is_h(seg[0], seg[1]):
            wy = seg[0][1]
            wx_lo, wx_hi = sorted((seg[0][0], seg[1][0]))
            return (sy_lo + _EPS < wy < sy_hi - _EPS
                    and wx_lo + _EPS < sa[0] < wx_hi - _EPS)  # SR-127: strict interior
    return False


def _collinear_overlap_len(s1: _Seg, s2: _Seg) -> float:
    """Length of the shared overlap of two COLLINEAR axis-aligned segments.

    Returns 0 if they aren't collinear/parallel-on-the-same-line, or only touch
    at a point. A positive value > 0 means the two segments are drawn on top of
    each other for that span."""
    a0, a1 = s1
    b0, b1 = s2
    # Both horizontal on the same y?
    if _is_h(a0, a1) and _is_h(b0, b1) and abs(a0[1] - b0[1]) <= 1e-3:
        lo = max(min(a0[0], a1[0]), min(b0[0], b1[0]))
        hi = min(max(a0[0], a1[0]), max(b0[0], b1[0]))
        return max(0.0, hi - lo)
    # Both vertical on the same x?
    if _is_v(a0, a1) and _is_v(b0, b1) and abs(a0[0] - b0[0]) <= 1e-3:
        lo = max(min(a0[1], a1[1]), min(b0[1], b1[1]))
        hi = min(max(a0[1], a1[1]), max(b0[1], b1[1]))
        return max(0.0, hi - lo)
    return 0.0


def _segments_cross_interior(s1: _Seg, s2: _Seg) -> bool:
    """True iff one H + one V segment cross at a point strictly interior to both
    (mirrors the production scorer's axis-aligned interior-cross test)."""
    a0, a1 = s1
    b0, b1 = s2
    tol = 0.1
    if _is_h(a0, a1) and _is_h(b0, b1):
        return False
    if _is_v(a0, a1) and _is_v(b0, b1):
        return False
    if not (_is_h(a0, a1) or _is_v(a0, a1)):
        return False
    if not (_is_h(b0, b1) or _is_v(b0, b1)):
        return False
    if _is_v(a0, a1):
        a0, a1, b0, b1 = b0, b1, a0, a1
    y_h = a0[1]
    x_v = b0[0]
    ax_lo, ax_hi = sorted((a0[0], a1[0]))
    by_lo, by_hi = sorted((b0[1], b1[1]))
    if not (ax_lo + tol < x_v < ax_hi - tol):
        return False
    if not (by_lo + tol < y_h < by_hi - tol):
        return False
    return True


def _point_near_segment(pt: _XY, seg: _Seg, tol: float) -> bool:
    """True if ``pt`` lies within ``tol`` of segment ``seg`` (perpendicular
    distance for axis-aligned segments, with on-span check)."""
    a, b = seg
    if _is_h(a, b):
        if abs(pt[1] - a[1]) > tol:
            return False
        lo, hi = sorted((a[0], b[0]))
        return lo - tol <= pt[0] <= hi + tol
    if _is_v(a, b):
        if abs(pt[0] - a[0]) > tol:
            return False
        lo, hi = sorted((a[1], b[1]))
        return lo - tol <= pt[1] <= hi + tol
    # General (diagonal) — point-to-segment distance.
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 <= _EPS:
        return (pt[0] - ax) ** 2 + (pt[1] - ay) ** 2 <= tol * tol
    t = ((pt[0] - ax) * dx + (pt[1] - ay) * dy) / L2
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t * dx, ay + t * dy
    return (pt[0] - cx) ** 2 + (pt[1] - cy) ** 2 <= tol * tol


def pin_on_segment_interior(pt: _XY, segs) -> bool:
    """SR-1503 — the detector's own ``wire_over_foreign_pin`` test for ONE pin
    tip against ``[(a, b), …]``: within ``_PIN_NEAR_MM`` of a segment it is
    not an endpoint of. Net-blind on purpose — a glyph's pin on its OWN trunk's
    interior is the measured defect (bus_with_third_consumer's VCC glyph at the
    midpoint of ``95.25 → 100.33``): the wire runs THROUGH the pin instead of
    terminating at it. Shared by the power-glyph placer and the serializer's
    pierce-relocate pass so a placement refused here is exactly one this
    detector would count on the emitted file."""
    for a, b in segs:
        if _same_pt(pt, a) or _same_pt(pt, b):
            continue                    # a wire ENDING at the pin is how it attaches
        if _point_near_segment(pt, (a, b), _PIN_NEAR_MM):
            return True
    return False


# --- the detector -----------------------------------------------------------

def detect_wire_hygiene(
    sch_path: Path | str | None = None,
    *,
    pool=None,
    segs: list[_Seg] | None = None,
    gate_counts_only: bool = False,
) -> HygieneReport:
    """Exemption-free wire-hygiene measurement for an emitted ``.kicad_sch``.

    Reads bodies / pin tips / no-connects from the obstacle pool (so the geometry
    matches what KiCad renders) and the raw wires directly, then tests every wire
    segment against every body interior, every other wire segment (collinear
    overlap + interior cross), and every foreign pin tip — with NONE of the
    production scorer's same-net / own-body / shared-pin exemptions.

    ``pool``/``segs`` (PERF, optional): pass an already-built pool and wire-segment
    list (e.g. the ones the legibility-refine score loop just built from the same
    serialized text) to skip re-reading and re-parsing the file. Identical result.

    ``gate_counts_only`` (PERF, S6-e SR-197): compute ONLY the four counts the
    refine ``_score`` accept-gate sums — ``wire_through_body``, ``wire_on_body``,
    ``collinear_wire_overlap``, ``wire_over_foreign_pin`` — and SKIP the three the
    gate never reads (``wire_on_no_connect``, ``wire_over_pin_stub``, and the
    O(S²) ``wire_cross`` scan). Those left at 0. Byte-identical for the four gate
    counts, so the refine caller (the only opt-in) is behaviour-preserving; every
    other caller keeps the default and the full report. wire_cross alone is a
    second segs×segs quadratic, so skipping it roughly halves the O(S²) work."""
    rep = HygieneReport()
    if segs is None:
        segs = parse_wire_segments(sch_path)
    if pool is None:
        pool = build_pool_from_sch(sch_path)

    bodies = [(ob.name, ob.bbox) for ob in pool.iter_kind(Kind.BODY)]
    # SR-1441 — DEDUPE coincident same-name pin tips. A rail glyph and its
    # mandatory ``power:PWR_FLAG`` are required to sit at the SAME anchor (the
    # "PWR_FLAG + rail glyph are required together" idiom), and the pool names a
    # power pin from its NET, so both register a PIN_TIP with the identical name
    # at the identical point. Counting both made ``wire_over_foreign_pin`` score
    # 2 for one wire passing one visible pin — every power anchor paid double in
    # ``selection._override_holds``' (wofp, wops, wtb, wob) guard.
    # Keyed on (name, point): two DIFFERENT pins that happen to be coincident
    # carry different names and stay counted separately (that is a real defect
    # and must not be collapsed).
    _seen_tips: set[tuple[str, int, int]] = set()
    pin_tips = []
    for ob in pool.iter_kind(Kind.PIN_TIP):
        _ax, _ay = ob.anchor
        _key = (ob.name, round(_ax * 1000.0), round(_ay * 1000.0))
        if _key in _seen_tips:
            continue
        _seen_tips.add(_key)
        pin_tips.append((ob.name, ob.anchor))
    no_connects = [(ob.name, ob.anchor) for ob in pool.iter_kind(Kind.NO_CONNECT)]

    # PERF: precompute each segment's axis-aligned bbox once. The pairwise loops
    # below (S×body, S×pin, S×stub, S²) each use a cheap bbox-separation reject
    # keyed off these before the real predicate — a segment can only cross/overlap
    # a body/pin/stub/segment that lies within its bbox padded by the predicate's
    # distance tolerance. _BB_PAD (1.0 mm) safely exceeds every such tolerance
    # (_PIN_NEAR_MM 0.2, _NC_ON_WIRE_MM, the 0.3 body inset, the 0.1 cross tol),
    # so the reject NEVER skips a true positive — byte-identical counts, the
    # expensive geometry calls just don't fire for provably-far pairs. This is the
    # SR-197 fix: these scans went O(S²)/O(S×P) per _score × 800+ refine iterations.
    _BB_PAD = 1.0
    seg_bb: list[_BBox] = []
    for _sa, _sb in segs:
        seg_bb.append((_sa[0] if _sa[0] < _sb[0] else _sb[0],
                       _sa[1] if _sa[1] < _sb[1] else _sb[1],
                       _sa[0] if _sa[0] > _sb[0] else _sb[0],
                       _sa[1] if _sa[1] > _sb[1] else _sb[1]))

    def _bb_far(p: _BBox, q: _BBox) -> bool:
        return (p[2] + _BB_PAD < q[0] or q[2] + _BB_PAD < p[0]
                or p[3] + _BB_PAD < q[1] or q[3] + _BB_PAD < p[1])

    def _pt_far(sb: _BBox, x: float, y: float) -> bool:
        return (x < sb[0] - _BB_PAD or x > sb[2] + _BB_PAD
                or y < sb[1] - _BB_PAD or y > sb[3] + _BB_PAD)

    # 1. wire_through_body — any wire interior crossing any body interior.
    for si, seg in enumerate(segs):
        _sbb = seg_bb[si]
        for name, bb in bodies:
            if _bb_far(_sbb, bb):
                continue
            if _seg_through_bbox(seg[0], seg[1], bb, inset=0.3):
                rep.wire_through_body += 1
                rep.through_body_locs.append(
                    {"wire": si, "a": seg[0], "b": seg[1], "body": name, "bbox": bb})
                break  # one count per wire-segment is enough

    # 1b. wire_on_body — a wire RUNNING ALONG (or across) a body for more than a
    #     pin-touch. The 0.3 mm-inset interior test above EXEMPTS a wire that
    #     rides the body edge (a bus down the IC's side); this catches it. Pin
    #     connections terminate at the pin TIP (outside the body), so they touch
    #     the bbox only at a point → 0 run length. Gold scores 0 on all 8.
    for si, seg in enumerate(segs):
        _sbb = seg_bb[si]
        for name, bb in bodies:
            if _bb_far(_sbb, bb):
                continue
            run = seg_len_in_bbox(seg, bb)
            if run > _ON_BODY_MIN_MM:
                rep.wire_on_body += 1
                rep.on_body_locs.append(
                    {"wire": si, "a": seg[0], "b": seg[1], "body": name,
                     "bbox": bb, "run_mm": round(run, 2)})
                break

    # 2. collinear_wire_overlap — collinear segment pairs sharing a span > 0.1 mm.
    for i in range(len(segs)):
        _ibb = seg_bb[i]
        for j in range(i + 1, len(segs)):
            if _bb_far(_ibb, seg_bb[j]):
                continue
            ov = _collinear_overlap_len(segs[i], segs[j])
            if ov > _OVERLAP_MIN_MM:
                rep.collinear_wire_overlap += 1
                rep.overlap_locs.append(
                    {"wire_a": i, "wire_b": j, "overlap_mm": round(ov, 3),
                     "seg_a": segs[i], "seg_b": segs[j]})

    # 3. wire_over_foreign_pin — wire passing near a pin/NC that is not one of its
    #    own endpoints. (Power-symbol pins are registered as PIN_TIP too, so this
    #    catches a wire grazing a rail's anchor.)
    targets = [("pin", n, xy) for n, xy in pin_tips]
    for si, seg in enumerate(segs):
        _sbb = seg_bb[si]
        for kind, name, xy in targets:
            if _pt_far(_sbb, xy[0], xy[1]):
                continue  # provably beyond _PIN_NEAR_MM — not an endpoint, not near
            if _same_pt(xy, seg[0]) or _same_pt(xy, seg[1]):
                continue  # own endpoint — the wire legitimately connects here
            if _point_near_segment(xy, seg, _PIN_NEAR_MM):
                rep.wire_over_foreign_pin += 1
                rep.foreign_pin_locs.append(
                    {"wire": si, "a": seg[0], "b": seg[1], "kind": kind,
                     "pin": name, "at": xy})

    # 3a. wire_on_no_connect — F1. A no-connect marker means "this pin is
    #     INTENTIONALLY unconnected". A wire endpoint/corner landing on it, or a
    #     wire passing exactly through it, is the KiCad ``no_connect_connected`` ERC
    #     violation — NOT a legitimate connection. The §3 loop above EXEMPTS any
    #     endpoint coincident with a pin tip (correct for real pins); that exemption
    #     used to swallow this case too, hiding the defect. Counted PER NC pin (one
    #     pin touched by both an approach leg and a jog is one violation, matching
    #     ERC), via connect-by-exact-coordinate (``_NC_ON_WIRE_MM``), not proximity.
    for nc_name, nc_xy in (() if gate_counts_only else no_connects):
        for si, seg in enumerate(segs):
            if _pt_far(seg_bb[si], nc_xy[0], nc_xy[1]):
                continue
            if (_same_pt(nc_xy, seg[0]) or _same_pt(nc_xy, seg[1])
                    or _point_near_segment(nc_xy, seg, _NC_ON_WIRE_MM)):
                rep.wire_on_no_connect += 1
                rep.no_connect_locs.append(
                    {"wire": si, "a": seg[0], "b": seg[1], "nc": nc_name, "at": nc_xy})
                break  # one count per NC pin

    # 3b. wire_over_pin_stub — a wire raking ACROSS a foreign pin's drawn stub
    #     (between the body edge and the pin tip), not just near the tip. This is
    #     the "wires crossing over pins" a collector bus does when it routes in
    #     the pin-stub band instead of beyond the tips.
    #
    #     Uses the AUTHORITATIVE ``PIN_STUB`` obstacles (tip-anchor + the inflated
    #     pin-line bbox), which the parser registers ONLY for parts with >=3 pins
    #     (``_register_stub = _n_pins >= 3``). So this is scoped to real IC pin
    #     COLUMNS — power-symbol pins (1-pin ``#PWR_*``) and <=2-pin passives are
    #     absent — and it uses the pin's TRUE geometry (tip → root along the pin
    #     line into the body). The earlier heuristic ("find the body the tip sits
    #     just outside of, smallest stub") mis-picked a NEIGHBOR body for a
    #     left-side pin with a close neighbor and reconstructed the stub on the
    #     WRONG side, FALSE-flagging the pin's own connecting wire as a rake
    #     (bq25622 U1.2/U1.9). Reading the stub straight off the obstacle makes
    #     this EXACTLY the production scorer's WIRE x PIN_STUB classifier
    #     (boundary_score._wire_crosses_pin_stub) — detector and gate agree, and
    #     gold = 0 on all 8.
    for ob in (() if gate_counts_only else pool.iter_kind(Kind.PIN_STUB)):
        tip = ob.anchor
        x0, y0, x1, y1 = ob.bbox
        h = _PIN_STUB_HALF_MM
        tx, ty = tip
        if (x1 - x0) >= (y1 - y0):           # horizontal stub at y≈ty
            ends = (x0 + h, x1 - h)
            rootx = ends[0] if abs(tx - ends[1]) < abs(tx - ends[0]) else ends[1]
            stub = ((tx, ty), (rootx, ty))
        else:                                # vertical stub at x≈tx
            ends = (y0 + h, y1 - h)
            rooty = ends[0] if abs(ty - ends[1]) < abs(ty - ends[0]) else ends[1]
            stub = ((tx, ty), (tx, rooty))
        _stub_bb = (x0, y0, x1, y1)  # inflated pin-line bbox contains the stub
        for si, seg in enumerate(segs):
            if _bb_far(seg_bb[si], _stub_bb):
                continue
            if _seg_crosses_stub(seg, stub, tip):
                rep.wire_over_pin_stub += 1
                rep.pin_stub_locs.append(
                    {"pin": ob.name, "tip": tip, "stub": stub,
                     "wire": si, "a": seg[0], "b": seg[1]})
                break  # one count per crossed pin

    # 4. wire_cross — interior crossings (context). The pool can't tell us the
    #    net per wire here, so we count ALL interior crossings of non-endpoint-
    #    sharing segment pairs. (On the gold references this is the bar.)
    #    S6-e: the refine gate never reads this O(S²) count — skip it there.
    for i in range(0 if gate_counts_only else len(segs)):
        _ibb = seg_bb[i]
        for j in range(i + 1, len(segs)):
            if _bb_far(_ibb, seg_bb[j]):
                continue
            a0, a1 = segs[i]
            b0, b1 = segs[j]
            if (_same_pt(a0, b0) or _same_pt(a0, b1)
                    or _same_pt(a1, b0) or _same_pt(a1, b1)):
                continue
            if _segments_cross_interior(segs[i], segs[j]):
                rep.wire_cross += 1
                rep.cross_locs.append({"wire_a": i, "wire_b": j,
                                       "seg_a": segs[i], "seg_b": segs[j]})

    return rep


def faithful_lethal_wire_counts(sch_path: Path | str, *, spec=None) -> dict:
    """The unified faithful LETHAL "wire rides a body" family for ONE serialized
    ``.kicad_sch`` — the SINGLE measure the build-time emit-block
    (``authoring._scan_lethal_wire_on_body``) and the scorecard ratchet
    (``scorecard._lethal_wire_count``) share, so the two can never drift on what
    counts as a lethal wire-body defect (kickoff #2, 2026-06-08). The three members:

      - ``wire_through_body`` : a wire cutting a FOREIGN component body's interior
        (``boundary_score.WIRE_THROUGH_BODY`` — a wire through its OWN connected body
        is demoted to a COSMETIC structural stub by ``pair_classify._wire_x_body``, so this is
        net-exact and own-body-exempt).
      - ``wire_on_body``      : a wire RIDING a body edge for >1mm (the
        ``detect_wire_hygiene`` companion; the scorer's 0.3mm-inset interior test
        misses the edge-ride, so it's measured off the geometry detector).
      - ``cross``             : a DIFFERENT-net wire×wire / wire×power-stub interior
        crossing (``INTER_NET_WIRE_CROSSING``; same-net excluded — net-exact).

    Scored FAITHFULLY off the FILE (``detect_overlay_short=True`` so wire×power-stub
    crossings are seen — the stubs serialize as ``(wire)``). Tier-AGNOSTIC: it reads
    ``wire_body_counts`` over ``score.all()``, so the count is identical whether or not
    the caller promoted the kinds to LETHAL (``detect_wire_body_lethal``) — the
    promotion changes the lex tuple, not what this enumerates. Returns
    ``{wire_through_body, wire_on_body, cross, total, items}``; degrades to zeros on a
    parse/score failure (report-only, never raises — the caller decides whether to
    gate) and then carries ``unread``, the error of each half that did not run, so the
    zeros do not read as a clean sheet."""
    # Lazy scorer import keeps this module's top-level deps purely geometric.
    from ...sch.boundary_score import (
        ViolationKind as _VK,
    )
    from ...sch.boundary_score import (
        score_schematic,
        wire_body_counts,
        wire_body_violations,
    )
    wtb = won = cross = 0
    items: list = []
    unread: list[str] = []
    try:
        sc = score_schematic(sch_path, spec=spec, detect_net_merge=True,
                             detect_overlay_short=True,
                             # SR-1534-SR-1536 emit frame pinned, see _ship_frame_lex_cost
                             # (+ SR-1559's text eclipse)
                             detect_ink_overlaps=False, detect_text_eclipse=False)
    except Exception as exc:  # noqa: BLE001
        sc = None
        unread.append(f"{type(exc).__name__}: {exc}")
    if sc is not None:
        wtb, cross = wire_body_counts(sc)
        for v in wire_body_violations(sc):
            kind = ("wire_through_body"
                    if v.kind == _VK.WIRE_THROUGH_BODY else "cross")
            items.append({"kind": kind, "violation": v.kind.value,
                          "description": v.description, "location": v.location})
    try:
        rep = detect_wire_hygiene(sch_path)
    except Exception as exc:  # noqa: BLE001
        rep = None
        unread.append(f"{type(exc).__name__}: {exc}")
    if rep is not None and rep.wire_on_body:
        won = rep.wire_on_body
        for loc in rep.on_body_locs:
            items.append({"kind": "wire_on_body", "violation": "wire_on_body",
                          "description": (f"wire rides body '{loc.get('body')}' "
                                          f"edge {loc.get('run_mm')}mm"),
                          "location": loc.get("a")})
    return {"wire_through_body": wtb, "wire_on_body": won, "cross": cross,
            "total": wtb + won + cross, "items": items,
            **({"unread": unread} if unread else {})}
