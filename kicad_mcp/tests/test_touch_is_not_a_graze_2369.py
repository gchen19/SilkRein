"""SR-2369 — a bbox TOUCH is not a graze, in any frame.

Two boxes whose edges coincide come out of float arithmetic either exactly
touching or overlapping by a ~1e-14 mm sliver, depending on their absolute
coordinates. The scorer used to count the sliver as a COSMETIC
``sub_threshold_graze``, so page centring (a rigid translation) moved the lex of
opamp_inverter, and selection-time lexes on four_sided_chip carried 64 such
noise grazes (body x power_symbol / body x wire, 1.4e-14 mm wide) that the
shipped sheet did not.

These tests pin the scorer's verdict on a touch to the touch, not to where on the
page it happens to sit.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.boundary_score_model import (
    _TOUCH_TOL_MM,
    _pair_overlap_area,
)
from kicad_mcp.authoring.sch.incremental_score import IncrementalScorer
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
)

# Translations a placer frame -> page frame shift can apply: grid multiples,
# and the kind of odd offsets page centring computes.
_OFFSETS = [0.0, 1.27, 12.7, 37.338, 101.6, 148.5 - 63.73, 210.0 / 3.0]


def _shift(b, dx, dy):
    return (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)


def _touching_pair(dx: float, dy: float, *, gap: float = 0.0):
    """A body whose right edge is built from a different float sum than the
    power glyph's left edge — the shape of SR-2369's Cvn/PINV touch."""
    origin = 50.8 + dx
    body = (origin, 20.0 + dy, origin + 1.27 * 3 + 0.635, 27.62 + dy)
    left = (50.8 + 0.635 + dx) + 1.27 * 3 - gap   # same edge, other path
    pwr = (left, 21.0 + dy, left + 3.0, 25.0 + dy)
    return body, pwr


def _pool(body_bbox, pwr_bbox) -> ObstaclePool:
    p = ObstaclePool()
    p.add(make_body_obstacle(uuid="bd", ref="C1", bbox=body_bbox))
    p.add(Obstacle(
        uuid="pw", kind=Kind.POWER_SYMBOL, name="GND",
        anchor=((pwr_bbox[0] + pwr_bbox[2]) / 2, (pwr_bbox[1] + pwr_bbox[3]) / 2),
        bbox=pwr_bbox, mutability=Mutability.ANCHOR_LOCKED,
    ))
    return p


def test_noise_sliver_is_a_touch():
    a = (0.0, 0.0, 10.0 + 1.4e-14, 5.0)
    b = (10.0, 0.0, 14.0, 5.0)
    assert _pair_overlap_area(a, b) == 0.0
    # transposed axis too
    a_t = (0.0, 0.0, 5.0, 10.0 + 1.4e-14)
    b_t = (0.0, 10.0, 5.0, 14.0)
    assert _pair_overlap_area(a_t, b_t) == 0.0


def test_a_real_sliver_still_overlaps():
    """The tolerance must not swallow ink: a 10 x _TOUCH_TOL_MM overlap counts."""
    w = 10 * _TOUCH_TOL_MM
    a = (0.0, 0.0, 10.0 + w, 5.0)
    b = (10.0, 0.0, 14.0, 5.0)
    assert _pair_overlap_area(a, b) == pytest.approx(w * 5.0)


@pytest.mark.parametrize("dx", _OFFSETS)
@pytest.mark.parametrize("dy", [0.0, 7.62, 33.02 + 0.1])
def test_touch_scores_the_same_in_every_frame(dx, dy):
    """score_pool and IncrementalScorer report no violation for a touch, and
    the same lex, wherever on the page the pair is translated."""
    ref_body, ref_pwr = _touching_pair(0.0, 0.0)
    ref_lex = score_pool(_pool(ref_body, ref_pwr)).lex_tuple()
    body, pwr = _touching_pair(dx, dy)
    full = score_pool(_pool(body, pwr))
    assert not full.cosmetic and not full.soft and not full.hard
    assert full.lex_tuple() == ref_lex
    inc = IncrementalScorer(_pool(body, pwr))
    assert inc.current()[0] == ref_lex
    # A candidate move that lands the body ON the touch (the refine path's
    # in-memory decision) is not a graze either.
    inc_far = IncrementalScorer(_pool(_shift(body, -20.0, 0.0), pwr))
    assert inc_far.score_with_bbox("bd", body)[0] == ref_lex


@pytest.mark.parametrize("dx", _OFFSETS)
def test_real_overlap_is_still_scored_in_every_frame(dx):
    body, pwr = _touching_pair(dx, 0.0, gap=0.05)
    full = score_pool(_pool(body, pwr))
    assert full.cosmetic or full.soft or full.hard
    ref = score_pool(_pool(*_touching_pair(0.0, 0.0, gap=0.05))).lex_tuple()
    assert full.lex_tuple() == ref
