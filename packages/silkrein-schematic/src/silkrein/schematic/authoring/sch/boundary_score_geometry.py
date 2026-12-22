"""Glyph and wire geometry: power-glyph boxes and ink, the glyph-pierce run/penetration test,
collinear overlap, pin-stub crossings and pin-tip coincidence.

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from .boundary_score_model import (
    _LABEL_KINDS,
)
from .obstacle_pool import _PIN_STUB_HALF_MM, Kind, Obstacle, ObstaclePool
from .pwr_flag_glyph_ink import pwr_flag_ink_rects

# A collinear overlap shorter than this is a coincident endpoint / junction,
# not two wires drawn on top of each other. Mirrors wire_hygiene._OVERLAP_MIN_MM.
_OVERLAY_COLLINEAR_MIN_MM = 0.1

# A power symbol's parsed bbox spans the GLYPH (triangle / arrow / bar, ~2× the
# placer's 1.7 mm glyph half-size at the pin-tip anchor) PLUS the net-name text
# stacked beyond it. A foreign wire crossing the TEXT region is label clutter
# (a SOFT, handled elsewhere), not a short — only a wire raking the GLYPH reads
# as a bonded connection. So ``wire_over_power_glyph`` measures against the glyph
# region only: the bbox clipped to within this depth of the anchor. Calibrated
# against the corpus (real rakes land ~2.54 mm = one grid from the anchor; text
# grazes land 3.81–5.08 mm out), so 3.4 mm keeps every glyph rake and drops the
# text grazes. Gold = 0 either way.
_PWR_GLYPH_DEPTH_MM = 3.4


def _power_glyph_box(pwr: Obstacle) -> tuple[float, float, float, float]:
    """The glyph (not text) sub-region of a power symbol's bbox: the bbox clipped
    to within :data:`_PWR_GLYPH_DEPTH_MM` of the anchor (the pin tip, which sits at
    the glyph edge of the bbox). Outward-direction-agnostic — clipping the full
    bbox keeps the glyph-side portion and drops the net-name text beyond it."""
    ax, ay = pwr.anchor
    x0, y0, x1, y1 = pwr.bbox
    d = _PWR_GLYPH_DEPTH_MM
    return (max(x0, ax - d), max(y0, ay - d), min(x1, ax + d), min(y1, ay + d))


#: SR-1547 — half-width of a power symbol's drawn glyph ACROSS its pin axis. The
#: bbox is as wide as the net-name text, and :func:`_power_glyph_box` only clips
#: along the pin axis, so a rail with a long name (solar_charger's
#: ``+3V0_Display``, 12 mm of text above a 1.3 mm-wide arrow) keeps a 6.8 mm-wide
#: "glyph" box that reaches labels the arrow never touches. KiCad's widest glyph
#: is the GND bar at ±1.27 mm (PWR_FLAG's diamond ±1.0, the arrows ±0.76); 1.6
#: keeps every drawn glyph whole and drops the text overhang.
_PWR_GLYPH_HALF_WIDTH_MM = 1.6


def _power_glyph_ink_box(pwr: Obstacle) -> tuple[float, float, float, float]:
    """SR-1547: :func:`_power_glyph_box` additionally clipped to
    :data:`_PWR_GLYPH_HALF_WIDTH_MM` either side of the pin axis. The pin axis is
    the one the anchor's bbox edge is perpendicular to (a down-pointing GND has
    its anchor on the top edge, so the axis is vertical and the clip is in x); an
    anchor on no edge, or on a corner, clips both ways. Used by the
    POWER_SYMBOL×LABEL rule only — the wire and body rules keep the shared box so
    the selection frame is byte-identical."""
    x0, y0, x1, y1 = _power_glyph_box(pwr)
    ax, ay = pwr.anchor
    h = _PWR_GLYPH_HALF_WIDTH_MM
    tol = 0.05
    on_x_edge = abs(ax - x0) <= tol or abs(ax - x1) <= tol   # pin axis horizontal
    on_y_edge = abs(ay - y0) <= tol or abs(ay - y1) <= tol   # pin axis vertical
    if on_y_edge and not on_x_edge:
        return (max(x0, ax - h), y0, min(x1, ax + h), y1)
    if on_x_edge and not on_y_edge:
        return (x0, max(y0, ay - h), x1, min(y1, ay + h))
    return (max(x0, ax - h), max(y0, ay - h), min(x1, ax + h), min(y1, ay + h))


def _power_glyph_ink_rects(pwr: Obstacle, label: Obstacle | None = None) -> list:
    """SR-1705: a PWR_FLAG priced on the stem + diamond KiCad draws while ``label``
    reads across its pin axis (``pwr_flag_glyph_ink``); else the ink box."""
    return pwr_flag_ink_rects(pwr, label) or [_power_glyph_ink_box(pwr)]


def _power_name_text_zones(pwr: Obstacle) -> list[tuple[float, float, float, float]]:
    """SR-1560: the parts of a power symbol's bbox BEYOND its glyph box along the pin
    axis — where the net-name text ("VCC", "GND") is drawn. Ink too: a value text
    crowding the rail's name is a text-on-text overprint even though it never
    touches the glyph. Empty when the bbox is all glyph."""
    x0, y0, x1, y1 = pwr.bbox
    gx0, gy0, gx1, gy1 = _power_glyph_box(pwr)
    zones = []
    if gy1 < y1 - 1e-6:
        zones.append((x0, gy1, x1, y1))
    if gy0 > y0 + 1e-6:
        zones.append((x0, y0, x1, gy0))
    if gx1 < x1 - 1e-6:
        zones.append((gx1, gy0, x1, gy1))
    if gx0 > x0 + 1e-6:
        zones.append((x0, gy0, gx0, gy1))
    return zones


# A wire legitimately touching a glyph anchor measures ~0 mm inside the glyph
# box (the anchor sits on the box edge; the wire factory pads ~0.1 mm). Half a
# millimetre of interior run is unambiguous piercing.
_GLYPH_PIERCE_MIN_MM = 0.5


def _glyph_pierce_run_pen(
    seg: tuple[tuple[float, float], tuple[float, float]],
    box: tuple[float, float, float, float],
    anchor: tuple[float, float],
) -> tuple[float, float]:
    """``(run, pen)`` for an axis-aligned wire ``seg`` against a power-glyph
    ``box``. ``run`` is the along-wire length of the box overlap; ``pen`` is how
    far that overlap penetrates the BODY direction (the axis-snapped vector from
    the ``anchor`` — which sits on a box edge — toward the box centre, i.e. where
    the filled triangle/arrow is). A wire grazing the anchor edge has pen≈0; a
    wire crossing into the body has pen>0. Returns ``(0, 0)`` for a wire that
    doesn't axis-align onto the box."""
    (wax, way), (wbx, wby) = seg
    gx0, gy0, gx1, gy1 = box
    ax, ay = anchor
    bcx, bcy = (gx0 + gx1) / 2.0, (gy0 + gy1) / 2.0
    if abs(bcx - ax) >= abs(bcy - ay):
        bdx, bdy = (1.0 if bcx >= ax else -1.0), 0.0
    else:
        bdx, bdy = 0.0, (1.0 if bcy >= ay else -1.0)
    if abs(way - wby) < 0.2 and gy0 - 0.1 <= way <= gy1 + 0.1:
        cl, ch = max(min(wax, wbx), gx0), min(max(wax, wbx), gx1)
        if ch <= cl:
            return 0.0, 0.0
        pen = max((cl - ax) * bdx + (way - ay) * bdy,
                  (ch - ax) * bdx + (way - ay) * bdy, 0.0)
        return ch - cl, pen
    if abs(wax - wbx) < 0.2 and gx0 - 0.1 <= wax <= gx1 + 0.1:
        cl, ch = max(min(way, wby), gy0), min(max(way, wby), gy1)
        if ch <= cl:
            return 0.0, 0.0
        pen = max((wax - ax) * bdx + (cl - ay) * bdy,
                  (wax - ax) * bdx + (ch - ay) * bdy, 0.0)
        return ch - cl, pen
    return 0.0, 0.0


def _collinear_overlap_len(
    a0: tuple[float, float], a1: tuple[float, float],
    b0: tuple[float, float], b1: tuple[float, float],
) -> float:
    """Length of the shared overlap of two COLLINEAR axis-aligned segments, or 0
    if they aren't on the same line / only touch at a point. A positive value
    means the two segments are drawn on top of each other for that span. Mirrors
    ``wire_hygiene._collinear_overlap_len`` so the scorer and the exemption-free
    detector agree."""
    tol = 1e-3
    # Both horizontal on the same y?
    if abs(a0[1] - a1[1]) <= tol and abs(b0[1] - b1[1]) <= tol and abs(a0[1] - b0[1]) <= tol:
        lo = max(min(a0[0], a1[0]), min(b0[0], b1[0]))
        hi = min(max(a0[0], a1[0]), max(b0[0], b1[0]))
        return max(0.0, hi - lo)
    # Both vertical on the same x?
    if abs(a0[0] - a1[0]) <= tol and abs(b0[0] - b1[0]) <= tol and abs(a0[0] - b0[0]) <= tol:
        lo = max(min(a0[1], a1[1]), min(b0[1], b1[1]))
        hi = min(max(a0[1], a1[1]), max(b0[1], b1[1]))
        return max(0.0, hi - lo)
    return 0.0


def _wire_crosses_pin_stub(
    a: tuple[float, float], b: tuple[float, float], stub: Obstacle,
) -> bool:
    """True if axis-aligned wire segment ``a→b`` interior-crosses the pin STUB's
    drawn line (tip→root) — i.e. the wire rakes the pin between its body edge and
    its tip. The wire that legitimately CONNECTS at the tip shares it as an
    endpoint and is excluded. Mirrors the exemption-free detector's
    ``wire_hygiene._seg_crosses_stub`` (reconstructing the stub segment from the
    PIN_STUB obstacle's tip-anchor + inflated bbox) so the scorer's LETHAL count
    matches the count the corpus gate pins to zero."""
    eps = 1e-6
    tx, ty = stub.anchor                         # pin tip
    if ((abs(a[0] - tx) <= 1e-3 and abs(a[1] - ty) <= 1e-3)
            or (abs(b[0] - tx) <= 1e-3 and abs(b[1] - ty) <= 1e-3)):
        return False                             # the connecting wire — not a rake
    x0, y0, x1, y1 = stub.bbox
    h = _PIN_STUB_HALF_MM
    if (x1 - x0) >= (y1 - y0):                    # horizontal stub at y≈ty
        ends = (x0 + h, x1 - h)
        rootx = ends[0] if abs(tx - ends[1]) < abs(tx - ends[0]) else ends[1]
        sx_lo, sx_hi = sorted((tx, rootx))
        if abs(a[0] - b[0]) <= 1e-3:             # wire vertical
            wx = a[0]
            wy_lo, wy_hi = sorted((a[1], b[1]))
            # SR-127: the stub row must be STRICTLY interior to the wire's span —
            # a wire whose OWN endpoint lands on the stub row merely TOUCHES it
            # at its L-route corner (its own connection stub), it does not rake
            # THROUGH. Inclusive (``<=``) mis-counted that endpoint touch as a
            # lethal rake on x/y-mirrored single-unit connectors (the corner of a
            # pin's own drop wire sits on that pin's stub line).
            return (sx_lo + eps < wx < sx_hi - eps
                    and wy_lo + eps < ty < wy_hi - eps)
    else:                                        # vertical stub at x≈tx
        ends = (y0 + h, y1 - h)
        rooty = ends[0] if abs(ty - ends[1]) < abs(ty - ends[0]) else ends[1]
        sy_lo, sy_hi = sorted((ty, rooty))
        if abs(a[1] - b[1]) <= 1e-3:             # wire horizontal
            wy = a[1]
            wx_lo, wx_hi = sorted((a[0], b[0]))
            return (sy_lo + eps < wy < sy_hi - eps
                    and wx_lo + eps < tx < wx_hi - eps)  # SR-127: strict interior
    return False


def _seg_passes_through_point(
    a: tuple[float, float], b: tuple[float, float], p: tuple[float, float],
    *, tol: float = 0.1,
) -> bool:
    """True if ``p`` lies strictly between ``a`` and ``b`` on an
    axis-aligned segment (Manhattan emitter assumption)."""
    import math
    if math.hypot(p[0] - a[0], p[1] - a[1]) < tol:
        return False
    if math.hypot(p[0] - b[0], p[1] - b[1]) < tol:
        return False
    if abs(a[0] - b[0]) < tol:
        if abs(p[0] - a[0]) > tol:
            return False
        lo, hi = sorted((a[1], b[1]))
        return lo + tol < p[1] < hi - tol
    if abs(a[1] - b[1]) < tol:
        if abs(p[1] - a[1]) > tol:
            return False
        lo, hi = sorted((a[0], b[0]))
        return lo + tol < p[0] < hi - tol
    return False


def _pin_tip_net_via_coincidence(
    pool: ObstaclePool, coord: tuple[float, float], *, tol: float = 0.1,
) -> Optional[str]:
    """Return the net name a pin at ``coord`` is on, if a power_symbol
    or label's anchor sits at the same coord. KiCad's connect-by-coord
    rule makes label-anchor / power-anchor coincidence equivalent to a
    bonded connection.

    Returns ``None`` if no label/power_symbol anchors there — caller
    treats that as "net unknown" and conservatively assumes it's
    foreign (the LETHAL classification's safe default)."""
    import math
    for ob in pool.iter_obstacles():
        if ob.kind not in (Kind.POWER_SYMBOL, *_LABEL_KINDS):
            continue
        if math.hypot(ob.anchor[0] - coord[0], ob.anchor[1] - coord[1]) < tol:
            return ob.name
    return None


# ----------------------------------------------------------------
# Per-tier classifiers
# ----------------------------------------------------------------


def _both_in_dcdc_loop(
    a_uuid: str, b_uuid: str,
    dcdc_loop_wires: Optional[list[frozenset[str]]],
) -> bool:
    """True iff the two crossing wires BOTH belong to the SAME DCDC converter's power-stage loop.

    ``dcdc_loop_wires`` is one frozenset of WIRE UUIDs per converter — the wires of the switch node +
    inductor + loop input/output caps. Membership is resolved GEOMETRICALLY in :func:`score_pool` (a
    wire whose endpoint sits on a pin of a recipe-derived loop net), because ``_infer_wire_nets`` leaves
    many of these short power-stage wires net-less. A crossing between two loop wires is INHERENT to a
    tight power loop (the cap/inductor connections to the switch / output), so it is acceptable rather
    than a lethal visual short. Requires BOTH wires in the SAME loop (a crossing between a loop wire and
    an unrelated net, or across two different converters, stays lethal)."""
    if not dcdc_loop_wires:
        return False
    return any(a_uuid in loop and b_uuid in loop for loop in dcdc_loop_wires)
