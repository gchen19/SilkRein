"""SR-1670: the per-pair-kind classifiers split out of ``_classify_pair``.

Two things are tested here. The DISPATCH: every kind pair reaches at most one
rule (so the old chain's first-match order never decided anything) and the
pairs the old chain left unscored still are. And each CLASSIFIER, on two
hand-built obstacles whose geometry is checkable by eye — the rule was
previously reachable only through a whole parsed sheet.

Wires are drawn the way ``make_wire_obstacle`` pads them: 0.1 mm thick on the
thin axis, so ``_wire_endpoints`` recovers the centreline.
"""
from __future__ import annotations

import itertools

import pytest

from kicad_mcp.authoring.sch.boundary_score import Tier, ViolationKind
from kicad_mcp.authoring.sch.obstacle_pool import _PIN_STUB_HALF_MM, Kind, Obstacle
from kicad_mcp.authoring.sch.pair_classify import (
    _DISPATCH,
    _RULES,
    PairContext,
    classify_pair,
)

CTX = PairContext(cosmetic_area_threshold_mm2=0.5)


def _ob(kind, bbox, *, name="", uuid=None, anchor=None):
    x0, y0, x1, y1 = bbox
    return Obstacle(uuid=uuid or f"{kind.value}-{name}-{x0}-{y0}", kind=kind, name=name,
                    anchor=anchor if anchor is not None else ((x0 + x1) / 2, (y0 + y1) / 2),
                    bbox=bbox)


def _hwire(x0, x1, y, name=""):
    return _ob(Kind.WIRE_SEGMENT, (x0, y - 0.05, x1, y + 0.05), name=name)


def _vwire(x, y0, y1, name=""):
    return _ob(Kind.WIRE_SEGMENT, (x - 0.05, y0, x + 0.05, y1), name=name)


def _area(a, b):
    from kicad_mcp.authoring.sch.boundary_score import _overlap_area
    return _overlap_area(a.bbox, b.bbox)


def _run(a, b, ctx=CTX):
    return classify_pair(a, b, _area(a, b), ctx)


# ---- dispatch -----------------------------------------------------------------
def test_no_kind_pair_matches_two_rules():
    for ka, kb in itertools.combinations_with_replacement(list(Kind), 2):
        ks = frozenset((ka, kb))
        hits = [rule.__name__ for pred, rule in _RULES if pred(ks)]
        assert len(hits) <= 1, (sorted(k.value for k in ks), hits)


@pytest.mark.parametrize("pair", [
    (Kind.BODY, Kind.SUBSYSTEM_REGION),
    (Kind.PIN_STUB, Kind.PIN_STUB),
    (Kind.PIN_STUB, Kind.LABEL),
    (Kind.FREE_TEXT, Kind.PIN_TEXT),       # the FREE_TEXT catch-all's fall-through
    (Kind.FREE_TEXT, Kind.PIN_STUB),
    (Kind.BODY, Kind.PIN_TEXT),
    (Kind.NO_CONNECT, Kind.WIRE_SEGMENT),
])
def test_unscored_pairs_have_no_rule(pair):
    assert frozenset(pair) not in _DISPATCH


def test_dispatch_is_symmetric_in_argument_order():
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="U1", uuid="u1")
    wire = _hwire(-5, 15, 5, name="N1")
    assert _run(body, wire) == _run(wire, body)


# ---- classifiers ----------------------------------------------------------------
def test_wire_through_body_interior_is_hard_or_lethal():
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="U1", uuid="u1")
    wire = _hwire(-5, 15, 5, name="N1")
    tier, kind, _ = _run(wire, body)
    assert (tier, kind) == (Tier.HARD, ViolationKind.WIRE_THROUGH_BODY)
    lethal = PairContext(cosmetic_area_threshold_mm2=0.5, detect_wire_body_lethal=True)
    assert _run(wire, body, lethal)[0] is Tier.LETHAL


def test_wire_grazing_body_edge_is_cosmetic():
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="U1", uuid="u1")
    wire = _hwire(-5, 15, 10.0, name="N1")        # sits on the bottom edge
    assert _run(wire, body)[1] is ViolationKind.SUB_THRESHOLD_GRAZE


def test_body_on_own_pin_stub_is_legit_foreign_is_hard():
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="Device:R", uuid="u1")
    own = _ob(Kind.PIN_STUB, (9, 4, 12, 6), name="U1.1", uuid="u1/pinstub/0")
    foreign = _ob(Kind.PIN_STUB, (9, 4, 12, 6), name="U2.1", uuid="u2/pinstub/0")
    assert _run(body, own) is None
    assert _run(body, foreign)[:2] == (Tier.HARD, ViolationKind.BODY_OVER_FOREIGN_PIN)


def test_wire_over_pin_stub_only_when_opted_in():
    # A horizontal pin stub from its tip (0, 5) to the body edge at x = 2.54,
    # bbox inflated by the half-width the pool gives it; a vertical wire at
    # x = 1.27 cuts across it between tip and body.
    h = _PIN_STUB_HALF_MM
    stub = _ob(Kind.PIN_STUB, (-h, 5 - h, 2.54 + h, 5 + h), name="U1.1",
               uuid="u1/pinstub/0", anchor=(0.0, 5.0))
    wire = _vwire(1.27, 0, 10, name="N1")
    assert _run(wire, stub) is None
    on = PairContext(cosmetic_area_threshold_mm2=0.5, detect_wire_over_pin_stub=True)
    assert _run(wire, stub, on)[:2] == (Tier.LETHAL, ViolationKind.WIRE_OVER_PIN_STUB)


def test_body_overlap_thresholded_by_area():
    a = _ob(Kind.BODY, (0, 0, 10, 10), name="A", uuid="a")
    big = _ob(Kind.BODY, (5, 5, 15, 15), name="B", uuid="b")        # 25 mm²
    sliver = _ob(Kind.BODY, (9.9, 0, 20, 1), name="C", uuid="c")    # 0.1 mm²
    assert _run(a, big)[:2] == (Tier.HARD, ViolationKind.BODY_OVERLAP)
    assert _run(a, sliver)[1] is ViolationKind.SUB_THRESHOLD_GRAZE


def test_label_inside_foreign_body_is_hard():
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="U1", uuid="u1")
    label = _ob(Kind.GLOBAL_LABEL, (2, 2, 8, 4), name="VIN")
    assert _run(body, label)[:2] == (Tier.HARD, ViolationKind.LABEL_INSIDE_BODY)


def test_power_symbol_inside_body_legacy_frame():
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="U1", uuid="u1")
    pwr = _ob(Kind.POWER_SYMBOL, (2, 2, 6, 6), name="GND", anchor=(4, 2))
    assert _run(body, pwr)[:2] == (Tier.HARD, ViolationKind.POWER_SYMBOL_INSIDE_BODY)


def test_annotation_on_own_body_is_ignored_foreign_is_hard():
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="U1", uuid="u1")
    own = _ob(Kind.FREE_TEXT, (2, 2, 8, 4), name="[Reference] U1", uuid="u1/prop/Reference")
    foreign = _ob(Kind.FREE_TEXT, (2, 2, 8, 4), name="[Value] 10k", uuid="r9/prop/Value")
    assert _run(own, body) is None
    assert _run(foreign, body)[:2] == (Tier.HARD, ViolationKind.ANNOTATION_OVER_FOREIGN_BODY)


def test_annotation_stack_opt_in():
    a = _ob(Kind.FREE_TEXT, (0, 0, 6, 2), name="[Reference] C5", uuid="c5/prop/Reference")
    b = _ob(Kind.FREE_TEXT, (1, 0, 7, 2), name="[Value] 100nF", uuid="c5/prop/Value")
    assert _run(a, b) is None
    on = PairContext(cosmetic_area_threshold_mm2=0.5, detect_annotation_stack=True)
    assert _run(a, b, on)[:2] == (Tier.HARD, ViolationKind.ANNOTATION_OVER_ANNOTATION)  # #129


def test_label_over_annotation_bbox_frame_is_hard():
    free = _ob(Kind.FREE_TEXT, (0, 0, 6, 2), name="[Reference] C8", uuid="c8/prop/Reference")
    label = _ob(Kind.GLOBAL_LABEL, (4, 0, 10, 2), name="VBAT")
    assert _run(label, free)[:2] == (Tier.HARD, ViolationKind.LABEL_OVER_ANNOTATION)


def test_foreign_label_anchored_on_wire_is_lethal_same_net_is_ignored():
    wire = _hwire(0, 20, 5, name="N1")
    wire = Obstacle(uuid="w1", kind=wire.kind, name="N1", anchor=wire.anchor, bbox=wire.bbox)
    label = _ob(Kind.LABEL, (10, 3.5, 16, 5.5), name="VOUT", anchor=(10.0, 5.0))
    assert _run(wire, label)[:2] == (Tier.LETHAL, ViolationKind.LABEL_ANCHOR_ON_FOREIGN_WIRE)
    own = PairContext(cosmetic_area_threshold_mm2=0.5,
                      wire_nets_by_uuid={"w1": frozenset({"VOUT"})})
    assert _run(wire, label, own) is None


def test_wire_across_power_glyph_needs_overlay_opt_in():
    pwr = _ob(Kind.POWER_SYMBOL, (8, 5, 12, 9), name="GND", anchor=(10, 5))
    wire = _hwire(0, 20, 7, name="VCC")
    wire = Obstacle(uuid="w1", kind=wire.kind, name="VCC", anchor=wire.anchor, bbox=wire.bbox)
    assert _run(wire, pwr) is None
    on = PairContext(cosmetic_area_threshold_mm2=0.5, detect_overlay_short=True,
                     wire_nets_by_uuid={"w1": frozenset({"VCC"})})
    assert _run(wire, pwr, on)[:2] == (Tier.LETHAL, ViolationKind.WIRE_OVER_POWER_GLYPH)


def test_wire_crossing_same_component_is_cosmetic_different_is_soft():
    h = _hwire(0, 20, 10)
    v = _vwire(10, 0, 20)
    h = Obstacle(uuid="h", kind=h.kind, name="", anchor=h.anchor, bbox=h.bbox)
    v = Obstacle(uuid="v", kind=v.kind, name="", anchor=v.anchor, bbox=v.bbox)
    assert _run(h, v)[:2] == (Tier.SOFT, ViolationKind.INTER_NET_WIRE_CROSSING)
    same = PairContext(cosmetic_area_threshold_mm2=0.5,
                       wire_component_by_uuid={"h": 1, "v": 1})
    assert _run(h, v, same)[:2] == (Tier.COSMETIC, ViolationKind.SAME_NET_WIRE_CROSSING)


def test_wires_meeting_at_an_endpoint_are_not_a_crossing():
    assert _run(_hwire(0, 10, 10), _vwire(10, 10, 20)) is None


def test_pin_text_pile_opt_in():
    a = _ob(Kind.PIN_TEXT, (0, 0, 6, 1.5), name="PA1")
    b = _ob(Kind.PIN_TEXT, (1, 0, 7, 1.5), name="DSCLK")
    assert _run(a, b) is None
    on = PairContext(cosmetic_area_threshold_mm2=0.5, detect_pin_text_pile=True)
    assert _run(a, b, on)[:2] == (Tier.SOFT, ViolationKind.PIN_TEXT_OVER_PIN_TEXT)


def test_label_over_pin_text_promotes_on_eclipse():
    pin_text = _ob(Kind.PIN_TEXT, (0, 0, 4, 1.5), name="FB")
    label = _ob(Kind.GLOBAL_LABEL, (0, 0, 6, 1.5), name="VOUT")   # covers all of it
    assert _run(label, pin_text)[:2] == (Tier.SOFT, ViolationKind.LABEL_OVER_PIN_TEXT)
    ecl = PairContext(cosmetic_area_threshold_mm2=0.5, detect_text_eclipse=True)
    assert _run(label, pin_text, ecl)[:2] == (Tier.HARD, ViolationKind.LABEL_OVER_PIN_TEXT)


def test_wire_over_pin_text_is_soft_at_any_area():
    pin_text = _ob(Kind.PIN_TEXT, (0, 0, 4, 1.5), name="EN")
    assert _run(_vwire(2, -5, 5), pin_text)[:2] == (Tier.SOFT, ViolationKind.WIRE_OVER_PIN_TEXT)


def test_label_over_label_same_and_different_net():
    a = _ob(Kind.GLOBAL_LABEL, (0, 0, 6, 2), name="VIN")
    same = _ob(Kind.GLOBAL_LABEL, (3, 0, 9, 2), name="VIN")
    other = _ob(Kind.GLOBAL_LABEL, (3, 0, 9, 2), name="EN")
    assert _run(a, same)[:2] == (Tier.COSMETIC, ViolationKind.SAME_NET_LABEL_OVERLAP)
    assert _run(a, other)[:2] == (Tier.SOFT, ViolationKind.INTER_NET_LABEL_OVERLAP)
    ecl = PairContext(cosmetic_area_threshold_mm2=0.5, detect_text_eclipse=True)
    # 6 mm² of a 12 mm² label is 50 % — under the 60 % LETHAL line: HARD
    assert _run(a, other, ecl)[:2] == (Tier.HARD, ViolationKind.LABEL_OVER_LABEL)


def test_power_symbol_on_label_is_unpriced_off_the_ink_frame():
    pwr = _ob(Kind.POWER_SYMBOL, (0, 0, 4, 4), name="GND", anchor=(2, 0))
    label = _ob(Kind.GLOBAL_LABEL, (1, 1, 7, 3), name="VIN")
    assert _run(pwr, label) is None


def test_power_symbol_pair_same_net_cosmetic_cross_net_soft_or_lethal():
    a = _ob(Kind.POWER_SYMBOL, (0, 0, 4, 4), name="GND")
    same = _ob(Kind.POWER_SYMBOL, (2, 0, 6, 4), name="GND")
    other = _ob(Kind.POWER_SYMBOL, (2, 0, 6, 4), name="+3V3")
    assert _run(a, same)[:2] == (Tier.COSMETIC, ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP)
    assert _run(a, other)[:2] == (Tier.SOFT, ViolationKind.INTER_NET_LABEL_OVERLAP)
    on = PairContext(cosmetic_area_threshold_mm2=0.5, detect_overlay_short=True)
    assert _run(a, other, on)[:2] == (Tier.LETHAL,
                                      ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP)


def test_wires_sharing_an_endpoint_are_a_junction_not_an_overlay_short():
    # Two different-net wires drawn on top of each other over 5 mm read as one
    # bonded wire (LETHAL under the overlay frame) — unless they share an
    # endpoint, which the chain treats as a junction vertex and skips outright.
    on = PairContext(cosmetic_area_threshold_mm2=0.5, detect_overlay_short=True)
    long_, stacked = _hwire(0, 10, 10), _hwire(2, 7, 10)
    assert _run(long_, stacked, on)[:2] == (Tier.LETHAL, ViolationKind.INTER_NET_WIRE_OVERLAP)
    assert _run(long_, _hwire(0, 5, 10), on) is None


# ---- SR-1813: body × caption and caption × caption priced by drawn INK ----------
# The ink frame (``detect_ink_overlaps``, production's default in
# ``score_schematic``) reads a symbol field's GLYPH BAND where the bbox frame
# reads its padded keepout. Geometry below is the corpus's own: a caption box
# 3.54 × 1.70 mm whose band is inset 0.48 mm at each reading end and 0.086/0.264
# top/bottom, against a 1.52 × 4.06 mm Device:C — crystal_lse_32k's ``Cl1``.
_INK = PairContext(cosmetic_area_threshold_mm2=0.5, detect_ink_overlaps=True)
_INK_STACK = PairContext(cosmetic_area_threshold_mm2=0.5, detect_ink_overlaps=True,
                         detect_annotation_stack=True)


def _caption(bbox, band, *, name="[Reference] Cl1", uuid="cl1/prop/Reference"):
    x0, y0, x1, y1 = bbox
    return Obstacle(uuid=uuid, kind=Kind.FREE_TEXT, name=name,
                    anchor=((x0 + x1) / 2, (y0 + y1) / 2), bbox=bbox,
                    glyph_ink_bbox=band)


def test_caption_over_body_bbox_frame_is_unchanged_by_the_ink_rule():
    """Off the ink frame nothing moves: the padded box, the 0.5 mm² threshold."""
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="U1", uuid="u1")
    cap = _caption((2, 2, 8, 4), (2.5, 2.1, 7.5, 3.8), name="[Value] 10k",
                   uuid="r9/prop/Value")
    assert _run(cap, body)[:2] == (Tier.HARD, ViolationKind.ANNOTATION_OVER_FOREIGN_BODY)
    graze = _caption((2, 9.95, 8, 11.6), (2.5, 10.0, 7.5, 11.5), name="[Value] 10k",
                     uuid="r9/prop/Value")          # 0.3 mm² of box, no band inside
    assert _run(graze, body)[:2] == (Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)


def test_caption_glyph_band_inside_body_is_hard_even_sub_threshold_on_area():
    """crystal_lse_32k: 0.4458 mm² of box (cosmetic on area, 0.054 under the
    threshold) but 0.0387 mm² of drawn band inside the capacitor — the two
    0.508 mm plates amputate the tails of ``Cl1`` and it reads Cl1/C11/Cll."""
    body = _ob(Kind.BODY, (135.128, 113.538, 136.652, 117.602), name="Device:C",
               uuid="cl2")
    cap = _caption((133.2, 112.1335, 136.7385, 113.8305),
                   (133.6802, 112.22, 136.5021, 113.5662))
    from kicad_mcp.authoring.sch.boundary_score import _overlap_area
    assert round(_area(cap, body), 4) == 0.4458          # the area gate's number
    assert round(_overlap_area(cap.glyph_ink_bbox, body.bbox), 4) == 0.0387
    assert _run(cap, body, _INK)[:2] == (
        Tier.HARD, ViolationKind.ANNOTATION_OVER_FOREIGN_BODY)
    # and the bbox frame still demotes it, which is the defect this fixes
    assert _run(cap, body)[:2] == (Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)


def test_body_grazing_only_the_captions_padding_stays_cosmetic():
    """diff_pair_mirror / tps61235 / max38641: a body in the caption's side
    bearing or descender band. Larger box overlap than the crystal case, zero
    band — and the render reads them perfectly."""
    body = _ob(Kind.BODY, (146.05, 114.554, 151.13, 116.586), name="Device:R",
               uuid="r2b")
    cap = _caption((148.44, 112.9455, 150.899, 114.6425),
                   (148.9202, 113.032, 150.5814, 114.3782), name="[Reference] R2",
                   uuid="r2/prop/Reference")
    assert round(_area(cap, body), 4) == 0.2176      # 4.4× the crystal's... ink: 0
    assert _run(cap, body, _INK)[:2] == (Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)


def test_plain_text_block_keeps_the_keepout_ruler():
    """A caption with no measured band (a plain ``(text …)``, a ``text_box``)
    must NOT get the low ink threshold — its box is still a keepout, and
    ``glyph_ink_bbox`` is deliberately not claimed for it (label_geometry)."""
    body = _ob(Kind.BODY, (0, 0, 10, 10), name="U1", uuid="u1")
    note = _ob(Kind.FREE_TEXT, (9.95, 2, 14, 4), name="see note", uuid="t1")
    assert note.glyph_ink_bbox is None
    assert _run(note, body, _INK)[:2] == (Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)


def test_caption_stack_splits_by_band_merged_token_is_hard():
    """adp5052 ``C4``+``100k`` ("C100k4"): bands substantially superimposed."""
    a = _caption((0, 0, 6, 2), (0.5, 0.1, 5.5, 1.8), name="[Reference] C4",
                 uuid="c4/prop/Reference")
    b = _caption((1, 0, 7, 2), (1.5, 0.1, 6.5, 1.8), name="[Value] 100k",
                 uuid="r1/prop/Value")
    assert _run(a, b, _INK_STACK)[:2] == (
        Tier.HARD, ViolationKind.ANNOTATION_STACK_ILLEGIBLE)


def test_caption_stack_edge_overlap_stays_soft():
    """tps546c23 ``R3``×``10k``: the bands touch along one edge — defaced, read-
    able, 0.021-0.103 mm² of measured ink across the five corpus cases."""
    a = _caption((0, 0, 6, 2), (0.5, 0.1, 5.5, 1.8), name="[Reference] R3",
                 uuid="r3/prop/Reference")
    b = _caption((4.9, 0, 10.9, 2), (5.4, 0.1, 10.4, 1.8), name="[Value] 10k",
                 uuid="r4/prop/Value")
    from kicad_mcp.authoring.sch.boundary_score import _overlap_area
    band = _overlap_area(a.glyph_ink_bbox, b.glyph_ink_bbox)
    assert 0.0233 < band < 0.5, band      # between the two SR-1813 thresholds
    assert _run(a, b, _INK_STACK)[:2] == (
        Tier.HARD, ViolationKind.ANNOTATION_OVER_ANNOTATION)  # #129: was SOFT


def test_caption_stack_padding_only_is_cosmetic():
    """The bands miss entirely — only the keepouts overlap. SR-1802 measured five
    of these at 3.5-65.9 mm from the other text's glyphs."""
    a = _caption((0, 0, 6, 2), (0.5, 0.1, 5.5, 1.8), name="[Reference] C1",
                 uuid="c1/prop/Reference")
    b = _caption((5.6, 0, 11.6, 2), (6.1, 0.1, 11.1, 1.8), name="[Value] 47nF",
                 uuid="c2/prop/Value")
    assert _run(a, b, _INK_STACK)[:2] == (Tier.COSMETIC,
                                          ViolationKind.SUB_THRESHOLD_GRAZE)


def test_caption_stack_off_the_ink_frame_keeps_the_kind():
    """The emission-deciding frames all pin ``ink_overlaps=False``; there the
    stack must still be the kind it has always been, on the frame zone — HARD
    since #129 (it was SOFT), the same tier as on the ink frame."""
    a = _caption((0, 0, 6, 2), (0.5, 0.1, 5.5, 1.8), name="[Reference] C4",
                 uuid="c4/prop/Reference")
    b = _caption((1, 0, 7, 2), (1.5, 0.1, 6.5, 1.8), name="[Value] 100k",
                 uuid="r1/prop/Value")
    off = PairContext(cosmetic_area_threshold_mm2=0.5, detect_annotation_stack=True)
    assert _run(a, b, off)[:2] == (Tier.HARD, ViolationKind.ANNOTATION_OVER_ANNOTATION)


def test_caption_on_a_text_box_frame_stays_soft_off_the_ink_frame():
    """#129: off the ink frame a ``(text_box …)`` is priced on its whole
    bordered frame, so a caption inside a subsystem frame reads as a stack with
    no ink touching (SR-1802; diff_pair_mirror's 'driver' title vs Cdrv). That
    case keeps the old SOFT — HARD there re-picked diff_pair_mirror into a
    worse sheet. On the ink frame the frame is measured by its text block."""
    title = Obstacle(uuid="tb-driver", kind=Kind.FREE_TEXT, name="driver",
                     anchor=(0, 0), bbox=(0, 0, 20, 10),
                     ink_bbox=(0, 0, 6, 2))
    cap = _caption((2, 3, 8, 5), (2.5, 3.1, 7.5, 4.8), name="[Reference] Cdrv",
                   uuid="cdrv/prop/Reference")
    off = PairContext(cosmetic_area_threshold_mm2=0.5, detect_annotation_stack=True)
    assert _run(title, cap, off)[:2] == (Tier.SOFT,
                                         ViolationKind.ANNOTATION_OVER_ANNOTATION)
    assert _run(cap, title, off)[:2] == (Tier.SOFT,
                                         ViolationKind.ANNOTATION_OVER_ANNOTATION)
    # on the ink frame the title's text block (0..6 x 0..2) misses the caption
    assert _run(title, cap, _INK_STACK)[1] is not ViolationKind.ANNOTATION_OVER_ANNOTATION


def test_the_new_kind_is_tiered_and_in_neither_gate_set():
    """SR-1870's discipline, stated as an assertion: the kind is mapped (so
    ``tier_lex`` can never silently score it 0) and in neither
    ``LEGIBILITY_KINDS`` (a nonzero population on an enrolled fixture would be
    a blessed rise, not a ratchet) nor ``RESCUE_KINDS``
    (``registry_rescue._final_frame_legibility`` is emission-deciding)."""
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        KIND_TIER,
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
    )
    k = ViolationKind.ANNOTATION_STACK_ILLEGIBLE.value
    assert KIND_TIER[k] == "hard"
    assert k not in LEGIBILITY_KINDS
    assert k not in RESCUE_KINDS
    # and the kind it was split from keeps its rescue seat; #129 raised its
    # tier to the same HARD
    assert KIND_TIER["annotation_over_annotation"] == "hard"
    assert "annotation_over_annotation" in RESCUE_KINDS
