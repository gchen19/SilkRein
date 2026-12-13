"""SR-2400 — the emitter reads a bbox TOUCH as a touch, in any frame.

SR-2369 (``test_touch_is_not_a_graze_2369.py``) pinned the scorer's pair gate.
The same strict ``x0 >= x1`` boundary also fed emitter decisions — ink sums and
``> 0.0`` move vetoes in glyph_reface, pwr_flag_unstack, wire_across_flag,
legibility, annotation_collisions, pair_classify, caption_crowding,
boundary_score_api and annotation_resolve's private copy — so whether a label
placement or a glyph turn was blocked could depend on where on the page the
touch sat. They now all share :mod:`kicad_mcp.authoring.sch.bbox_touch`.
"""
from __future__ import annotations

import importlib

import pytest

from kicad_mcp.authoring.sch import annotation_resolve
from kicad_mcp.authoring.sch.bbox_touch import TOUCH_TOL_MM, overlap_area, overlap_rect

# Translations a placer-frame -> page-frame shift can apply: grid multiples,
# and the kind of odd offsets page centring computes. 12.7 and 37.338 are the
# frames where SR-2369's touch comes out as a 1.4e-14 mm sliver.
_OFFSETS = [0.0, 1.27, 12.7, 37.338, 101.6, 148.5 - 63.73, 210.0 / 3.0]


def _touching_pair(dx: float, dy: float, *, gap: float = 0.0):
    """A body whose right edge is built from a different float sum than the
    label's left edge — SR-2369's Cvn/PINV shape."""
    origin = 50.8 + dx
    body = (origin, 20.0 + dy, origin + 1.27 * 3 + 0.635, 27.62 + dy)
    left = (50.8 + 0.635 + dx) + 1.27 * 3 - gap   # same edge, other path
    label = (left, 21.0 + dy, left + 3.0, 25.0 + dy)
    return body, label


def test_the_fixture_really_produces_a_sliver_somewhere():
    """Guard the guard: at least one frame must give the strict boundary a
    positive sliver, or the translation test below asserts nothing."""
    slivers = []
    for dx in _OFFSETS:
        body, label = _touching_pair(dx, 0.0)
        w = min(body[2], label[2]) - max(body[0], label[0])
        slivers.append(w)
    assert any(0.0 < w <= TOUCH_TOL_MM for w in slivers), slivers


def test_rect_and_area_agree_on_the_boundary():
    for dx in _OFFSETS:
        body, label = _touching_pair(dx, 0.0)
        assert overlap_area(body, label) == 0.0
        assert overlap_rect(body, label) is None
    w = 10 * TOUCH_TOL_MM
    a, b = (0.0, 0.0, 10.0 + w, 5.0), (10.0, 0.0, 14.0, 5.0)
    assert overlap_area(a, b) == pytest.approx(w * 5.0)
    assert overlap_rect(a, b) == (10.0, 0.0, 10.0 + w, 5.0)


@pytest.mark.parametrize("dx", _OFFSETS)
@pytest.mark.parametrize("dy", [0.0, 7.62, 33.02 + 0.1])
def test_annotation_placement_score_is_translation_invariant(dx, dy):
    """annotation_resolve's candidate score (which picks where a Value/Ref
    text goes) treats a label that touches a body as clear of it, in every
    frame — it used to carry its own strict copy of the overlap helper."""
    ref_body, ref_label = _touching_pair(0.0, 0.0)
    ref = annotation_resolve._score(ref_label, [], [ref_body])
    body, label = _touching_pair(dx, dy)
    got = annotation_resolve._score(label, [], [body])
    assert got == ref == (0, 0.0, 0, 0.0)
    # The soft side of the same decision.
    assert annotation_resolve._score(label, [body]) == (0, 0.0, 0, 0.0)


@pytest.mark.parametrize("dx", _OFFSETS)
def test_a_real_overlap_still_blocks_in_every_frame(dx):
    body, label = _touching_pair(dx, 0.0, gap=0.05)
    hard, area, _, _ = annotation_resolve._score(label, [], [body])
    assert hard == 1
    assert area == pytest.approx(0.05 * 4.0, rel=1e-6)


# Every module that binds an overlap helper at import time binds THE helper:
# a new strict copy anywhere in this list fails here, not in a golden.
_BOUND = [
    ("kicad_mcp.authoring.sch.boundary_score_model", "_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch.boundary_score_model", "_pair_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch.boundary_score_model", "_overlap_rect", overlap_rect),
    ("kicad_mcp.authoring.sch.boundary_score", "_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch.boundary_score", "_overlap_rect", overlap_rect),
    ("kicad_mcp.authoring.sch.annotation_resolve", "_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch.annotation_collisions", "_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch.pair_classify", "_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch.boundary_score_api", "_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch.label_body_ink", "_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch_gd.layer0_invariants.legibility", "_overlap_area", overlap_area),
    # Private strict copies that SR-2400 folded into the shared helper.
    ("kicad_mcp.authoring.sch.power_symbols", "_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch.netclass_flags", "_overlap", overlap_area),
    ("kicad_mcp.authoring.sch_gd._util", "_bbox_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch_gd.glue_stages_labels", "_bbox_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label", "_bbox_overlap_area", overlap_area),
    ("kicad_mcp.authoring.sch_gd.pwr_flag_naming", "_overlap", overlap_area),
    ("kicad_mcp.authoring.sch_gd.serialize_annotations", "_rect_overlap_area", overlap_area),
]


@pytest.mark.parametrize(
    "mod,name,fn", _BOUND, ids=[f"{m.rsplit('.', 1)[1]}.{n}" for m, n, _ in _BOUND])
def test_every_consumer_binds_the_shared_helper(mod, name, fn):
    assert getattr(importlib.import_module(mod), name) is fn
