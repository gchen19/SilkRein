"""Count net labels whose TEXT is printed inside a part body, by the ink rule.

SR-2125: the in-memory frames that move labels — ``legibility_refine``'s pass-2
label slide above all — score with the ink ruler OFF (``scoring.SELECTOR_INK_RULER``,
SR-1548). There ``_body_x_label`` demotes a label sitting on ANY body's pin axis to a
COSMETIC ``structural_pin_label`` (the connector-strip idiom, applied to every
body), so sliding a label straight through a two-pin cap on its own pin axis
reads as free. ``diagnose`` (ink ON, SR-1535) keeps that demotion for connector
strips only and prices the cap case ``label_inside_body`` HARD — tps546c23 under
SR-2125 slid ``VOUT`` 7.62 mm into C8 for a SOFT the frame could see and shipped a
HARD it could not.

This prices that ONE kind with the production ink rule — the same classifier,
text zone and thresholds — without turning the rest of the ruler on (that is
SR-1548's re-rank). The twin of ``pair_classify.count_power_glyph_on_label`` (SR-2166).
"""
from __future__ import annotations

from .boundary_score import DEFAULT_COSMETIC_AREA_THRESHOLD_MM2, ViolationKind
from .boundary_score_model import _LABEL_KINDS
from .boundary_score_pins import _build_pin_owning_body
from .obstacle_pool import Kind, ObstaclePool
from .pair_classify import PairContext, _body_x_label, _overlap_area


def count_label_inside_body(pool: ObstaclePool) -> int:
    """Body × label pairs ``diagnose`` classes ``label_inside_body`` (HARD)."""
    labels = [ob for k in _LABEL_KINDS for ob in pool.iter_kind(k)]
    if not labels:
        return 0
    pairs = []
    for body in pool.iter_kind(Kind.BODY):
        for lab in labels:
            area = _overlap_area(body.bbox, lab.bbox)
            if area > 0.0:
                pairs.append((body, lab, area))
    if not pairs:
        return 0
    ctx = PairContext(cosmetic_area_threshold_mm2=DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
                      pool=pool, pin_owning_body=_build_pin_owning_body(pool),
                      detect_ink_overlaps=True)
    n = 0
    for body, lab, area in pairs:
        v = _body_x_label(body, lab, area, ctx)
        if v is not None and v[1] is ViolationKind.LABEL_INSIDE_BODY:
            n += 1
    return n
