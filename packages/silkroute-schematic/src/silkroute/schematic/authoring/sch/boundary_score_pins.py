"""Pin and body structure: effective pin anchors, the body that owns a pin, structural labels,
glyph/label bonding, connector bodies, body stubs, compact-body rakes and interior entry.

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

import math
from typing import Optional

from .boundary_score_model import (
    _wire_endpoints,
)
from .cross_cluster import segment_enters_bbox_interior
from .obstacle_pool import Kind, Obstacle, ObstaclePool

# Tolerance for matching label/wire anchor coords to pin_tip anchor
# coords. Pin tips snap to KiCad's 0.0001 mm precision; KiCad authoring
# tools round to 2-3 decimals. 0.05 mm catches every honest match
# without lumping in nearby-but-distinct pins.
_PIN_TIP_MATCH_TOL_MM = 0.05


def _build_pin_effective_anchor_set(
    pool: ObstaclePool,
) -> frozenset[tuple[float, float]]:
    """Coords that are EFFECTIVELY at a pin terminal — either the
    pin tip directly, or the far endpoint of a single wire segment
    whose other endpoint sits at a pin tip.

    The label-inside-body classifier uses this to downgrade
    "structural pin labels" (labels placed at the standard stub-end
    location off a pin, often inside a connector's body bbox by
    symbol design).

    Both cases produce the same visual outcome:

    1. Direct: ``(label … (at pin_x pin_y))`` — no stub wire,
       label anchored at the pin tip.
    2. Stub: ``(wire pin → stub_end) + (label … (at stub_end))`` —
       the dominant pattern in KiCad authoring; KiCad's
       PIN_STUB_LENGTH = 5.08 mm puts the label two grids away.

    Both look like "label at a pin" to a reader; both should
    downgrade. Building the set once per :func:`score_pool` is
    O(P + W). Coord-rounded keys are tolerant to floating-point
    noise from the parser.
    """
    pin_tip_coords = frozenset(
        (round(tip.anchor[0], 3), round(tip.anchor[1], 3))
        for tip in pool.iter_kind(Kind.PIN_TIP)
    )
    effective: set[tuple[float, float]] = set(pin_tip_coords)
    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        endpoints = _wire_endpoints(wire)
        if endpoints is None:
            continue
        a, b = endpoints
        a_key = (round(a[0], 3), round(a[1], 3))
        b_key = (round(b[0], 3), round(b[1], 3))
        if a_key in pin_tip_coords:
            effective.add(b_key)
        if b_key in pin_tip_coords:
            effective.add(a_key)
    return frozenset(effective)


# Backwards-compat alias for tests written against the earlier API.
# Returns the same anchors that downgrade label_inside_body, just
# named after the broader semantic.
def _build_pin_tip_anchor_set(pool: ObstaclePool) -> frozenset[tuple[float, float]]:
    return _build_pin_effective_anchor_set(pool)


def _is_at_pin_tip(
    anchor: tuple[float, float],
    pin_tip_anchors: frozenset[tuple[float, float]],
) -> bool:
    """True iff ``anchor`` matches any pin tip in the pool within
    :data:`_PIN_TIP_MATCH_TOL_MM`. The rounded set lookup handles
    most cases; for off-by-noise anchors we fall back to a linear
    sweep (rare, cheap)."""
    key = (round(anchor[0], 3), round(anchor[1], 3))
    if key in pin_tip_anchors:
        return True
    # Off-grid noise fallback. Negligible on properly-snapped
    # schematics; included so a sandbox-generated fixture with
    # 0.001-mm drift doesn't silently miss the discriminator.
    ax, ay = anchor
    for tx, ty in pin_tip_anchors:
        if abs(tx - ax) <= _PIN_TIP_MATCH_TOL_MM and abs(ty - ay) <= _PIN_TIP_MATCH_TOL_MM:
            return True
    return False


# Maximum distance a pin's tip can be from its owning body's bbox.
# Used only as a sanity cap when assigning each pin tip to its
# nearest body — pins that are further than this from every body
# are considered orphans (probably free-floating power symbols /
# no_connect points). Set wide enough to handle ICs with long pin
# extensions (BQ25622 has 7.62 mm pin lines = 3 grids).
_BODY_NEAR_PIN_TOL_MM = 12.7


# Maximum distance along a pin's axis from the pin tip where a label
# can still be "structurally pin-attached." Slightly larger than the
# canonical PIN_STUB_LENGTH (5.08 mm) so a stub-plus-tiny-noise still
# qualifies. Larger than this and the label is unambiguously elsewhere.
_PIN_AXIS_STUB_TOL_MM = 5.5


def _build_pin_owning_body(
    pool: ObstaclePool,
) -> dict[str, str]:
    """For each pin tip, return the uuid of the body whose bbox is
    closest (Chebyshev distance). Captures the standard "pin extends
    outward from its IC/connector/resistor body" relationship, even
    when the pin extension is long (BQ25622's 7.62 mm pin lines).

    Pins farther than :data:`_BODY_NEAR_PIN_TOL_MM` from every body
    are excluded (e.g. free-floating power-flag pins that don't
    belong to any drawn body). Returns ``{pin_uuid: body_uuid}``.
    """
    # SR-1062: this P×B loop runs twice per legibility-refine frame (score_pool and
    # count_label_inside_body), ~11 M builtin ``max`` calls per tps7h4012 build.
    # The comparisons below are ``max``'s own rule spelled inline — start from the
    # first argument, replace only on a strict ``>`` — so every value (including
    # -0.0 and NaN) is the one ``max(0.0, a, b)`` / ``max(dx, dy)`` returned.
    # The ``max`` call itself is what costs here, hence FURB136 is waived.
    bodies = [(body.bbox, body.uuid) for body in pool.iter_kind(Kind.BODY)]
    out: dict[str, str] = {}
    for pin in pool.iter_kind(Kind.PIN_TIP):
        px, py = pin.anchor
        best_dist: Optional[float] = None
        best_uuid: Optional[str] = None
        for (bx0, by0, bx1, by1), body_uuid in bodies:
            # Chebyshev distance from point to bbox.
            a, b = bx0 - px, px - bx1
            dist = a if a > 0.0 else 0.0  # noqa: FURB136 — no builtin call (see above)
            dist = b if b > dist else dist  # noqa: FURB136 — no builtin call (see above)
            a, b = by0 - py, py - by1
            dy = a if a > 0.0 else 0.0  # noqa: FURB136 — no builtin call (see above)
            dy = b if b > dy else dy  # noqa: FURB136 — no builtin call (see above)
            dist = dy if dy > dist else dist  # noqa: FURB136 — no builtin call (see above)
            if best_dist is None or dist < best_dist:
                best_dist = dist
                best_uuid = body_uuid
        if best_uuid is not None and best_dist is not None and best_dist <= _BODY_NEAR_PIN_TOL_MM:
            out[pin.uuid] = best_uuid
    return out


def _iter_pins_on_body(
    body: Obstacle,
    pool: ObstaclePool,
    pin_owning_body: dict[str, str],
):
    """Yield pin tips assigned to this body via :func:`_build_pin_owning_body`."""
    for pin in pool.iter_kind(Kind.PIN_TIP):
        if pin_owning_body.get(pin.uuid) == body.uuid:
            yield pin


def _label_is_structural_for_body(
    label: Obstacle,
    body: Obstacle,
    pool: ObstaclePool,
    pin_owning_body: dict[str, str],
    *,
    exclude_pwr_pins: bool = False,
) -> bool:
    """True if ``label`` is anchored on the axis line of one of
    ``body``'s own pins, within stub-wire distance of the pin tip.

    Distinguishes:

    - **J6/J5 connector labels:** anchored at or one stub away from
      the connector's own pin tips. → structural.
    - **R26 case:** label anchored at the MCU's pin coord (the MCU's
      owning_body is the MCU, not R26) far from R26 → NOT structural
      for R26.

    "Pin belongs to body" uses the pre-built closest-body index so
    pin-extension length doesn't matter — BQ25622's 7.62 mm pin
    lines and a connector's 3.81 mm stubs are handled the same way.
    """
    lx, ly = label.anchor
    for pin in _iter_pins_on_body(body, pool, pin_owning_body):
        # SR-1535: a power symbol's own ``#PWR_*`` pin is assigned to the nearest
        # body by ``_build_pin_owning_body``, so every glyph drawn onto any
        # body used to be "on the axis of one of the body's pins" — its own.
        # lmr33630's VCC glyph sat 3.8 mm off U1's VCC row and was structural
        # for exactly that reason. Only the body's real pins count.
        if exclude_pwr_pins and pin.name.startswith("#PWR"):
            continue
        if _anchor_on_pin_axis((lx, ly), pin.anchor):
            return True
    return False


def _anchor_on_pin_axis(anchor: tuple[float, float], tip: tuple[float, float]) -> bool:
    """``anchor`` lies on ``tip``'s horizontal or vertical axis within stub-wire
    distance of the tip (the on-axis test both structural checks share)."""
    lx, ly = anchor
    px, py = tip
    # Horizontal pin (label on same y, label x within stub of pin x).
    if (abs(py - ly) <= _PIN_TIP_MATCH_TOL_MM
            and abs(px - lx) <= _PIN_AXIS_STUB_TOL_MM):
        return True
    # Vertical pin (label on same x, label y within stub of pin y).
    return (abs(px - lx) <= _PIN_TIP_MATCH_TOL_MM
            and abs(py - ly) <= _PIN_AXIS_STUB_TOL_MM)


def _glyph_on_own_net_pin_axis(
    pwr: Obstacle,
    body: Obstacle,
    pool: ObstaclePool,
    pin_owning_body: dict[str, str],
    pin_nets: dict[str, str] | None,
) -> bool:
    """SR-1536: True iff ``pwr`` sits on the axis of one of ``body``'s pins that
    carries the glyph's OWN net — the rail marker at the part's own pin, the one
    bond a reader is meant to see. With a spec, a pin the spec puts on the
    glyph's net exempts anywhere on its axis within stub distance; a pad the
    spec does not resolve is NOT "own". SPEC-LESS (empty ``pin_nets``) only a
    glyph whose anchor IS a pin tip exempts (the "GND symbol on the IC's GND
    pin" idiom): "anywhere on the axis" is within 5.5 mm of a pin on every
    small part, so a glyph dropped at a foreign body's CENTRE would read as
    structural — the LETHAL ``test_rescue_body_overlap`` perturbs in."""
    for pin in _iter_pins_on_body(body, pool, pin_owning_body):
        if pin.name.startswith("#PWR"):
            continue
        if not pin_nets:
            if (abs(pin.anchor[0] - pwr.anchor[0]) <= _PIN_TIP_MATCH_TOL_MM
                    and abs(pin.anchor[1] - pwr.anchor[1]) <= _PIN_TIP_MATCH_TOL_MM):
                return True
            continue
        if (_anchor_on_pin_axis(pwr.anchor, pin.anchor)
                and pin_nets.get(pin.name) == pwr.name):
            return True
    return False


def _anchor_on_segment(seg, p) -> bool:
    """``p`` lies on the axis-aligned wire ``seg`` — endpoint OR interior — within
    :data:`_PIN_TIP_MATCH_TOL_MM`. (Hoisted from :func:`_labels_share_wire_run` for
    SR-1547; a diagonal segment is never a match.)"""
    (x0, y0), (x1, y1) = seg
    tol = _PIN_TIP_MATCH_TOL_MM
    if abs(x0 - x1) <= tol:   # vertical
        lo, hi = sorted((y0, y1))
        return abs(p[0] - x0) <= tol and lo - tol <= p[1] <= hi + tol
    if abs(y0 - y1) <= tol:   # horizontal
        lo, hi = sorted((x0, x1))
        return abs(p[1] - y0) <= tol and lo - tol <= p[0] <= hi + tol
    return False


def _labels_share_wire_run(a: Obstacle, b: Obstacle, pool: ObstaclePool) -> bool:
    """SR-1534: both labels' anchors lie on ONE wire segment (endpoint or interior)
    — collinear duplicates spaced along a run, the redundancy-by-design case."""
    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        seg = _wire_endpoints(wire)
        if seg is not None and _anchor_on_segment(seg, a.anchor) \
                and _anchor_on_segment(seg, b.anchor):
            return True
    return False


def _power_glyph_bonded_to_label(
    pwr: Obstacle, label: Obstacle,
    pool: ObstaclePool | None,
    wire_nets_by_uuid: dict[str, frozenset[str]] | None,
) -> bool:
    """SR-1547: the glyph is the rail of the LABEL's own net — same name, or a wire
    through the label's anchor is coloured with the glyph's net AND NOTHING ELSE
    (the ground-sense idiom: tps546c25's GND triangle terminates the wire its
    GOSNS label names, and the run reads {GND, GOSNS}). Then a glyph over the text
    reads CORRECTLY and the overlap is a legibility defect, not a visual short.

    A run carrying a THIRD name is not that: ltm4644's hand reference anchors
    VIN1 on a GND column bus coloured {GND, VIN1, VOUT2} — the label sits on the
    rail's wire, the judge reads the short, and the pair must stay LETHAL."""
    if pwr.name == label.name:
        return True
    if pool is None or not wire_nets_by_uuid:
        return False
    own = frozenset((pwr.name, label.name))
    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        nets = wire_nets_by_uuid.get(wire.uuid)
        if not nets or pwr.name not in nets or not nets <= own:
            continue
        seg = _wire_endpoints(wire)
        if seg is not None and _anchor_on_segment(seg, label.anchor):
            return True
    return False


# Aspect-ratio threshold: bodies whose longest dimension is ≥ this
# multiple of their shortest dimension are treated as connector-style
# (long thin strip with empty interior, pins along the length). Labels
# inside such a body are typically in the empty pin-name-rendering
# region and don't clash with anything visible.
#
# Calibrated against solar_charger sources 2026-05-18:
#   Conn_01x24_MountingPin: 2.54 × 61.72 mm → aspect 24.3 (downgrade)
#   Conn_01x06_MountingPin: 2.54 × 17.78 mm → aspect 7.0  (downgrade)
#   Device:R (R26):         2.03 × 5.08 mm  → aspect 2.5  (stays HARD)
#   BQ25622 IC:            13.34 × 1.83 mm  → aspect 7.3  (would downgrade
#                                              for label inside — currently
#                                              irrelevant because the wire-
#                                              through-body issue dominates)
# Threshold 5.0 cleanly separates connector-style from compact bodies
# in our corpus; tighten if a counter-example surfaces.
_CONNECTOR_BODY_ASPECT_THRESHOLD = 5.0


def _is_connector_style_body(body: Obstacle, *, by_name: bool = False) -> bool:
    """True if ``body`` is a connector strip (empty interior, the library
    draws pin labels inside the outline, label-inside is structural): either
    a ``Connector*`` library symbol by name (SR-1535 — a ``Conn_01x03`` is
    2.54 x 7.62 mm, aspect 3.0, and the aspect test alone called it compact;
    the idiom is the library's, not the aspect's) or any body long-thin
    enough by aspect."""
    if by_name and ((body.name or "").startswith("Connector") or (
            getattr(body, "lib_id", "") or "").startswith("Connector")):
        return True
    x0, y0, x1, y1 = body.bbox
    w = x1 - x0
    h = y1 - y0
    if w <= 0.0 or h <= 0.0:
        return False
    long_dim = max(w, h)
    short_dim = min(w, h)
    return (long_dim / short_dim) >= _CONNECTOR_BODY_ASPECT_THRESHOLD


def _wire_is_body_stub(
    wire: Obstacle,
    body: Obstacle,
    pool: ObstaclePool,
    pin_owning_body: dict[str, str],
    pin_effective_anchors: frozenset[tuple[float, float]],
) -> bool:
    """True if ``wire`` is the body's own wiring — either a stub that
    terminates inside the body (label-at-stub-end pattern) OR a
    connecting wire whose one endpoint is at a pin of THIS body
    (regardless of where the other endpoint is).

    Two sub-cases:

    1. **Body-owned-pin endpoint** — one wire endpoint coincides
       with a pin tip whose owning body == this body. The wire is
       carrying this body's signal somewhere and may enter the bbox
       for its own PIN-STUB SPAN (pins and their name text render
       inside the graphical bbox). SR-180 (user ruling 2026-07-20): it
       may NOT traverse the interior beyond that span — BQ25622's
       U3.3-straight-across-to-R1.0 wire is a defect, exactly like a
       foreign wire cutting the body (see ``_OWN_WIRING_MAX_RUN_MM``).

    2. **Stub into body** — one endpoint at any pin-effective coord
       and the other endpoint INSIDE the body bbox. The label-at-
       stub-end pattern on connectors where the body bbox extends
       over the label-placement region.

    Both sub-cases preserve the per-body invariant: a wire whose
    endpoints are both pin tips of OTHER bodies but whose interior
    crosses THIS body is NOT a stub for this body (neither sub-case
    fires).
    """
    endpoints = _wire_endpoints(wire)
    if endpoints is None:
        return False
    a, b = endpoints

    body_pins = list(_iter_pins_on_body(body, pool, pin_owning_body))
    x0, y0, x1, y1 = body.bbox

    # Sub-case 1: one endpoint at a pin of this body. Capture EVERY matched pin so
    # the compact-passive guard below can ask WHERE they sit.
    #
    # SR-823: this used to be a single last-write-wins slot, which made the verdict
    # depend on the ORDER the two endpoints are visited. A wire can match a pin of
    # this body at BOTH ends — ``_iter_pins_on_body`` is a nearest-bbox heuristic,
    # so a power symbol's own pin a millimetre off the body is "owned" by it too —
    # and the loop then threw away the recessed match and kept the far one. That is
    # what flagged indicator_not_anchored's D1: the K-pin end (recessed inside the
    # LED's loose bbox) was overwritten by the GND-symbol end 1.8 mm outside it.
    matched_pins: list[tuple[float, float]] = [
        pin.anchor
        for endpoint in (a, b)
        for pin in body_pins
        if (abs(pin.anchor[0] - endpoint[0]) <= _PIN_TIP_MATCH_TOL_MM
            and abs(pin.anchor[1] - endpoint[1]) <= _PIN_TIP_MATCH_TOL_MM)
    ]

    # Sub-case 2: stub-into-body (legacy connector-label case).
    sub2 = False
    if not matched_pins:
        a_key = (round(a[0], 3), round(a[1], 3))
        b_key = (round(b[0], 3), round(b[1], 3))
        a_pinish = a_key in pin_effective_anchors
        b_pinish = b_key in pin_effective_anchors
        a_inside = x0 <= a[0] <= x1 and y0 <= a[1] <= y1
        b_inside = x0 <= b[0] <= x1 and y0 <= b[1] <= y1
        sub2 = (a_pinish and b_inside) or (b_pinish and a_inside)

    if not matched_pins and not sub2:
        return False

    # COMPACT-PASSIVE GUARD (false-negative fix 2026-06-28): the "own wiring may
    # legitimately cross the body" rationale is the BIG multi-pin part (an IC or
    # connector whose pin-to-pin wiring is routed through its body / pin-name
    # region — see test_wire_from_bodys_pin_crossing_its_own_body_is_cosmetic and
    # the J6 label-at-stub-end case). A COMPACT 2-pin passive (R/C/L/LED/D, ≤~5 mm)
    # has its pins OUTSIDE its body bbox, so a real connection never enters the
    # body interior — a wire slicing through it (even one reaching that part's OWN
    # pin) is a genuine wire_through_body the demotion was hiding (R2's TS divider
    # leg cut clean through its 5.23k body, unflagged). Body SIZE is the
    # discriminator, not pin count: ``_iter_pins_on_body`` geometrically
    # mis-assigns a neighbour's pin to a small passive, and the pool source
    # (sch parse vs synthetic test) carries no reliable pin tally.
    if max(x1 - x0, y1 - y0) > _PASSIVE_BODY_MAX_DIM_MM:
        # SR-180 (user ruling 2026-07-20): a pin-terminating wire is the body's
        # "own wiring" only for its own PIN-STUB SPAN. A wire that TRAVERSES the
        # body interior beyond that (BQ25622's U3.3-straight-across-to-R1.0,
        # adp5052 U1 pins 12/28/45) is a DEFECT — the old unconditional exempt
        # hid every large-IC body cut that happened to touch one of its pins.
        # The allowance covers the real stub population — measured corpus-wide
        # 2026-07-20 (KMC_180_PROBE): all 36.8k demoted wires on the 33-fixture
        # floor ran <= 2.54 mm (pin stubs into connector bbox pin-name regions),
        # so 5.08 mm (2 grid units, > any KiCad pin length in our catalogs)
        # keeps them cosmetic while any true traversal (>= body dim > 7 mm)
        # stays flagged.
        return _seg_run_inside_bbox(a, b, body.bbox) <= _OWN_WIRING_MAX_RUN_MM
    # Compact body: demote ONLY when a matched pin sits INSIDE the bbox — the
    # wire is just reaching a pin recessed inside a loose graphic bbox (the
    # rotated-LED/diode margin, where ``Device:LED``'s emission arrows extend
    # 0.762 mm past the cathode's connection point, so the axis-aligned bbox
    # swallows the first stretch of the wire leaving that pin over blank canvas).
    # A real passive pin is OUTSIDE its body, so a wire with interior run is
    # threading the body to reach a pin on the far side (or a foreign cut) — that
    # stays HARD/LETHAL.
    if not matched_pins:
        return False
    return any((x0 <= px <= x1) and (y0 <= py <= y1) for px, py in matched_pins)


_PASSIVE_BODY_MAX_DIM_MM = 7.0  # bodies larger than this (IC/connector) keep the own-wiring downgrade;
                                # compact 2-pin passives (R/C/L/LED/D ≤5.08 mm) do not
_OWN_WIRING_MAX_RUN_MM = 5.08   # SR-180: a pin-terminating wire may run at most this far
                                # inside its own body's bbox (the pin-stub span) and stay
                                # cosmetic; a longer interior run is a body traversal


def _seg_run_inside_bbox(a: tuple[float, float], b: tuple[float, float],
                         bbox: tuple[float, float, float, float]) -> float:
    """Length (mm) of segment ``a→b``'s portion inside ``bbox`` (Liang–Barsky
    clip). 0.0 when the segment misses the box entirely."""
    x0, y0, x1, y1 = bbox
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]),
                 (-dy, a[1] - y0), (dy, y1 - a[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return 0.0
            continue
        t = q / p
        if p < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
    if t1 <= t0:
        return 0.0
    return math.hypot(dx, dy) * (t1 - t0)
_RAKE_EDGE_TOL_MM = 0.1         # collinear-with-edge tolerance
_RAKE_SPAN_FRAC = 0.9          # a rake must cover >=this fraction of the body edge's length


def _wire_rakes_compact_body_edge(wire: "Obstacle", body: "Obstacle") -> bool:
    """True if ``wire`` runs collinear with one of a COMPACT passive's body edges
    and spans (nearly) the whole edge — a wire visually lying ON the part, not a
    corner tangent. Large bodies (IC/connector) are exempt (wires routed beside
    them are routine)."""
    x0, y0, x1, y1 = body.bbox
    if max(x1 - x0, y1 - y0) > _PASSIVE_BODY_MAX_DIM_MM:
        return False
    ep = _wire_endpoints(wire)
    if ep is None:
        return False
    (ax, ay), (bx, by) = ep
    if abs(ay - by) < 1e-6:                                        # horizontal wire vs top/bottom edge
        if min(abs(ay - y0), abs(ay - y1)) > _RAKE_EDGE_TOL_MM:
            return False
        lo, hi = sorted((ax, bx))
        return (hi - lo) >= _RAKE_SPAN_FRAC * (x1 - x0) and lo <= x0 + _RAKE_EDGE_TOL_MM and hi >= x1 - _RAKE_EDGE_TOL_MM
    if abs(ax - bx) < 1e-6:                                        # vertical wire vs left/right edge
        if min(abs(ax - x0), abs(ax - x1)) > _RAKE_EDGE_TOL_MM:
            return False
        lo, hi = sorted((ay, by))
        return (hi - lo) >= _RAKE_SPAN_FRAC * (y1 - y0) and lo <= y0 + _RAKE_EDGE_TOL_MM and hi >= y1 - _RAKE_EDGE_TOL_MM
    return False


def _axis_aligned_segments_cross_interior(
    a0: tuple[float, float], a1: tuple[float, float],
    b0: tuple[float, float], b1: tuple[float, float],
    *, tol: float = 0.1,
) -> Optional[tuple[float, float]]:
    """If two axis-aligned segments cross at strictly interior points
    of BOTH, return the crossing coord. Otherwise return None.

    Excludes shared endpoints (those are junctions, not crossings).
    Excludes co-linear overlap (different problem). The schematic
    emitter is Manhattan-only — diagonal segments are out of scope.
    """
    import math

    def _is_h(a, b):
        return abs(a[1] - b[1]) < tol

    def _is_v(a, b):
        return abs(a[0] - b[0]) < tol

    # Reject if either segment is a point or both are the same orientation.
    if _is_h(a0, a1) and _is_h(b0, b1):
        return None  # both horizontal — collinear overlap, not a crossing
    if _is_v(a0, a1) and _is_v(b0, b1):
        return None
    if not (_is_h(a0, a1) or _is_v(a0, a1)):
        return None
    if not (_is_h(b0, b1) or _is_v(b0, b1)):
        return None

    # Normalize so a is horizontal and b is vertical.
    if _is_v(a0, a1):
        a0, a1, b0, b1 = b0, b1, a0, a1
    # a is horizontal at y = a0[1], spanning x = [min(a0.x, a1.x), max].
    # b is vertical at x = b0[0], spanning y = [min(b0.y, b1.y), max].
    y_h = a0[1]
    x_v = b0[0]
    ax_lo, ax_hi = sorted((a0[0], a1[0]))
    by_lo, by_hi = sorted((b0[1], b1[1]))

    # Cross point candidate.
    cx, cy = x_v, y_h
    # Strictly interior to both segments (exclude endpoints).
    if not (ax_lo + tol < cx < ax_hi - tol):
        return None
    if not (by_lo + tol < cy < by_hi - tol):
        return None
    return (cx, cy)


def _wire_enters_bbox_interior(
    wire: Obstacle,
    bbox: tuple[float, float, float, float],
    *,
    edge_tol_mm: float = 0.1,
) -> bool:
    """True if the wire's recovered segment passes through the bbox's
    INTERIOR (not just grazes the edge).

    The wire factory pads 1D segments to ~0.1 mm thickness so the
    overlap-area machinery can detect them; a wire running parallel
    to a body's edge at <0.05 mm away produces non-zero bbox overlap
    even though no real interior crossing happened. We discriminate
    by shrinking the bbox by ``edge_tol_mm`` and checking whether the
    wire's actual segment intersects the shrunken interior. If the
    bbox is too thin to shrink (e.g. another wire), fall back to the
    bbox-overlap result (the caller already established overlap > 0).
    """
    endpoints = _wire_endpoints(wire)
    if endpoints is None:
        return True  # diagonal/point-like — defer to caller
    a, b = endpoints
    # Geometry core lives in the shared ``cross_cluster`` module so the
    # classifier and scorer use one definition (Step 3 unification).
    return segment_enters_bbox_interior(a, b, bbox, edge_tol_mm=edge_tol_mm)
