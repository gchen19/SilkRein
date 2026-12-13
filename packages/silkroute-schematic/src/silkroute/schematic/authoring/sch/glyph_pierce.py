"""The WIRE × POWER_SYMBOL glyph-PIERCE predicate and its sheet-wide counter.

Split out of :mod:`pair_classify` (SR-1954, under the SR-1663 size ratchet); that
module re-exports both names, so ``pair_classify.count_glyph_pierces`` and
``pair_classify._glyph_pierce_hit`` keep working.
"""
from __future__ import annotations

from .bbox_touch import overlap_area as _overlap_area
from .boundary_score_geometry import (
    _GLYPH_PIERCE_MIN_MM,
    _glyph_pierce_run_pen,
    _power_glyph_box,
)
from .boundary_score_model import _wire_endpoints
from .obstacle_pool import Kind, Obstacle, ObstaclePool
from .power_glyph_ink import wire_shares_glyph_ink


def wire_clear_of_glyph_ink(wire: Obstacle, pwr: Obstacle) -> bool:
    """True only when ``wire`` is PROVEN clear of ``pwr``'s drawn ink (SR-1954): an
    axis-aligned wire whose pen misses the glyph polygons by at least the touch
    band. A diagonal wire or an unmodelled glyph is not proven clear, so the
    caller keeps its box verdict."""
    seg = _wire_endpoints(wire)
    return seg is not None and wire_shares_glyph_ink(seg, pwr) is False


def _glyph_pierce_hit(wire: Obstacle, pwr: Obstacle, *, ink: bool = False,
                      ) -> tuple[float, float] | None:
    """``(run, pen)`` when ``wire`` pierces ``pwr``'s glyph body, else None — the
    WIRE_THROUGH_OWN_POWER_BODY predicate, shared by the classifier above and
    :func:`count_glyph_pierces` so the two can never disagree.

    ``ink`` (SR-1954): the box is the glyph's KEEP-OUT (2.6 × 3.4 mm clipped); the
    arrow / triangle KiCad draws is smaller, and a wire inside the box but clear
    of the drawn strokes is not a pierce. The classifier passes the frame's
    ``detect_ink_overlaps`` — the reporter lenses measure the drawn ink, the
    ranking frames and the pierce-clear actors (``count_glyph_pierces``, ink
    OFF) keep the keep-out, as SR-1547 / SR-1953 did, so emission and selection are
    byte-identical. An unmodelled glyph keeps the box verdict either way."""
    seg = _wire_endpoints(wire)
    if seg is None:
        return None
    run, pen = _glyph_pierce_run_pen(seg, _power_glyph_box(pwr), pwr.anchor)
    if run > _GLYPH_PIERCE_MIN_MM and pen > _GLYPH_PIERCE_MIN_MM:
        if ink and wire_shares_glyph_ink(seg, pwr) is False:
            return None
        return run, pen
    return None


def count_glyph_pierces(pool: ObstaclePool) -> int:
    """How many ``wire_through_own_power_body`` violations
    ``score_pool(pool, detect_glyph_pierce=True, …)`` reports — without scoring
    the rest of the sheet (SR-1865).

    Exact, not an estimate: that kind has ONE producer, the pierce branch at the
    top of :func:`_wire_x_power_symbol`, which reads nothing from the
    :class:`PairContext` but the flag and is reached for every WIRE × POWER_SYMBOL
    pair whose bboxes overlap with positive area (``score_pool``'s grid yields
    exactly those pairs, and none of its pre-classify skips apply to this kind
    pair). No later pass of ``score_pool`` adds, drops or re-tiers it. So the count
    is that same predicate over those same pairs. ``refine_glyph_pierce`` asks
    only this number of a rejected re-face, and used to pay a whole second
    ``score_pool`` for it."""
    wires = list(pool.iter_kind(Kind.WIRE_SEGMENT))
    n = 0
    for pwr in pool.iter_kind(Kind.POWER_SYMBOL):
        pb = pwr.bbox
        for wire in wires:
            if _overlap_area(wire.bbox, pb) > 0.0 and _glyph_pierce_hit(wire, pwr) is not None:
                n += 1
    return n
