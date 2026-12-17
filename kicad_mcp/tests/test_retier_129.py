"""#129 — tier moves taken from the SR-3598 human one-defect ballot.

Ballot 3 put 39 one-defect pairs (13 kinds x 3) in front of a human at normal
whole-sheet viewing. Its pre-registered rule flagged five kinds; each move was
measured on its own over the routine goldens before landing, and the two that
made the corpus worse were dropped (see the PR for #129):

* ``annotation_over_annotation`` soft -> hard (human 3/3): kept, except a
  stack priced on bboxes against a ``(text_box …)`` frame, which stays SOFT
  (``pair_classify.ANNOTATION_OVER_FRAME_BBOX_TIER``: HARD there re-picked
  diff_pair_mirror off a frame graze into a worse sheet).
* ``label_over_pin_text`` soft -> hard (human 2/3): DROPPED — HARD in the
  production lex changed 18 of the first 82 goldens (8 re-picks), 11 worse in
  the eyeball lens and 5 better; i2c_pullup_pair and opamp_difference started
  shipping LETHALs.
* ``wire_detour`` untiered -> soft floor kind (human 3/3): kept.
* ``unconnected_wire_endpoint`` untiered -> hard floor kind (human 3/3): kept.
* ``inter_net_power_symbol_overlap`` lethal -> hard (human 1/3, on redundant
  duplicate glyphs only): DROPPED — the corpus's real instances are two rails'
  glyphs overprinted (debug_header_bdm26, four_sided_chip), and at HARD the
  ``power_glyph_destack`` rescue stops clearing debug_header_bdm26.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.boundary_score import Tier
from kicad_mcp.authoring.sch.pair_classify import (
    ANNOTATION_OVER_ANNOTATION_TIER,
    ANNOTATION_OVER_FRAME_BBOX_TIER,
)
from kicad_mcp.authoring.sch_gd.verification import legibility_floor as lf


def test_annotation_over_annotation_is_hard_in_both_lenses():
    """The scorer and the static floor/rescue table agree on the kind."""
    assert ANNOTATION_OVER_ANNOTATION_TIER is Tier.HARD
    assert ANNOTATION_OVER_FRAME_BBOX_TIER is Tier.SOFT
    assert lf.KIND_TIER["annotation_over_annotation"] == "hard"
    assert lf.tier_lex({"annotation_over_annotation": 2}) == (0, 2, 0)
    # still the SR-897 rescue seat, still out of the floor baseline set
    assert "annotation_over_annotation" in lf.RESCUE_KINDS
    assert "annotation_over_annotation" not in lf.LEGIBILITY_KINDS


def test_the_dropped_moves_keep_their_tiers():
    """Measured and dropped (module docstring). A later move needs its own
    corpus measurement, not this ballot alone."""
    assert lf.KIND_TIER["label_over_pin_text"] == "soft"
    assert lf.KIND_TIER["inter_net_power_symbol_overlap"] == "lethal"


def test_wire_detour_is_a_soft_floor_kind():
    """Enrolled at the scorer's tier, so the floor and the SR-2035 fold guard see
    it. The emission-deciding frames pin the detour reporter off, so the rescue
    ladder's count of it stays 0 there by construction."""
    assert "wire_detour" in lf.LEGIBILITY_KINDS
    assert "wire_detour" in lf.RESCUE_KINDS
    assert lf.KIND_TIER["wire_detour"] == "soft"
    assert lf.tier_lex({"wire_detour": 2}) == (0, 0, 2)


def test_the_pinned_emit_frame_still_cannot_see_a_detour():
    """``diagnose(ink_overlaps=False)`` — the rescue's and the in-run gates'
    frame — keeps ``detect_wire_detours`` off, which is what keeps this
    enrolment out of emission-deciding paths other than the fold guard."""
    import inspect

    from kicad_mcp.authoring.sch_gd.verification import corpus_render
    src = inspect.getsource(corpus_render.diagnose)
    assert '"detect_wire_detours": False' in src


def test_unconnected_wire_endpoint_is_a_hard_floor_kind():
    """Enrolled at the scorer's tier. Unlike the detour it is scored in every
    diagnose lens, so the rescue ladder and the in-run gates count it too."""
    assert "unconnected_wire_endpoint" in lf.LEGIBILITY_KINDS
    assert "unconnected_wire_endpoint" in lf.RESCUE_KINDS
    assert lf.KIND_TIER["unconnected_wire_endpoint"] == "hard"
    assert lf.tier_lex({"unconnected_wire_endpoint": 1}) == (0, 1, 0)
