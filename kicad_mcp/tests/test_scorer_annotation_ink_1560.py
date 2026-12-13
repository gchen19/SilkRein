"""SR-1560 — ``label_over_annotation`` priced by INK, tiered by how much is
overprinted. Before this it was a flat HARD on any FREE_TEXT × LABEL /
POWER_SYMBOL bbox overlap, and the SR-1553 blind-judge ledger disagreed on 66 of
the 107 hand-reference pairs it priced:

* a bordered ``(text_box …)`` counted as solid ink — a VCC arrow beside a group
  frame's header, inside the frame, 7 of 7 judged "none";
* a GND glyph's bbox reaching a value text through its net-name text zone
  ("value text below GND glyph with gap"), 17 judged "none";
* a value text sharing a row edge with a label ("10k" on the top of "VPULL" —
  both still read), 28 judged "soft".

The rule now measures the annotation's ink (its ``ink_bbox`` when the bbox is a
frame, else the bbox) against the label's text zone / the power symbol's glyph
ink box plus its net-name text zones, and tiers:

* label: ink < the cosmetic threshold → graze; < ``_ANNOTATION_OVERPRINT_HARD_MM2``
  (3.0 mm², ~two character cells) → SOFT "touches"; ≥ → HARD "overprints";
* power symbol: ink < ``_POWER_GLYPH_ON_ANNOTATION_GRAZE_MM2`` (1.5 mm² — the
  glyph box over-measures a triangle) → graze; else SOFT (no judged pair reads
  worse — a value is not a net, so the rail stays unambiguous);
* behind ``detect_ink_overlaps`` (OFF in the selector's frame): the flat HARD
  is byte-identical when the flag is off.

Synthetic pools, the ``test_scorer_power_glyph_on_label_1547`` idiom. A rot-0
left-justified plain label carries a 2.54 mm connection-pad strip BEHIND its
anchor and ~1.1 mm per character of 1.82 mm-tall text in front; a property text
is its glyph band (~1.7 mm tall).
"""
from __future__ import annotations

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch.boundary_score import (
    _ANNOTATION_OVERPRINT_HARD_MM2,
    _POWER_GLYPH_ON_ANNOTATION_GRAZE_MM2,
    Tier,
    ViolationKind,
    score_pool,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
)
from kicad_mcp.authoring.sch.obstacle_pool_parser import _register_textbox


def _pool(*obstacles: Obstacle) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obstacles:
        p.add(ob)
    return p


def _value(text, bbox, uuid="sym-R1/prop/value") -> Obstacle:
    x0, y0, _x1, y1 = bbox
    return Obstacle(uuid=uuid, kind=Kind.FREE_TEXT, name=f"[Value] {text}",
                    anchor=(x0, (y0 + y1) / 2), bbox=bbox,
                    mutability=Mutability.FULLY_MUTABLE)


def _label(name, anchor, *, uuid="lab") -> Obstacle:
    ax, ay = anchor
    return Obstacle(uuid=uuid, kind=Kind.LABEL, name=name, anchor=anchor,
                    bbox=(ax - 2.54, ay - 0.91, ax + 1.1 * len(name), ay + 0.91),
                    rotation_deg=0, mutability=Mutability.ANCHOR_LOCKED, justify="left")


def _gnd(anchor=(10.0, 10.0), *, depth=4.0, uuid="pwr", net="GND") -> Obstacle:
    """Down-pointing rail glyph: anchor on the top edge, glyph box the first
    3.4 mm below it, net-name text zone the rest of ``depth``."""
    ax, ay = anchor
    return Obstacle(uuid=uuid, kind=Kind.POWER_SYMBOL, name=net, anchor=anchor,
                    bbox=(ax - 1.3, ay, ax + 1.3, ay + depth),
                    mutability=Mutability.ANCHOR_LOCKED)


def _score(pool, **kw):
    kw.setdefault("detect_ink_overlaps", True)
    return score_pool(pool, **kw)


def _verdicts(score, a="sym-R1/prop/value", b="lab"):
    return [(v.tier, v.kind, v.description) for v in score.all()
            if set(v.items) == {a, b}]


# ------------------------------------------------------------------ label × text

def test_value_text_sharing_a_row_edge_with_a_label_is_soft():
    """The "10k on the top of VPULL" idiom: the label's text zone x 10..15.5,
    y 11.09..12.91; a value band one grid row above overlaps the top 0.6 mm →
    5.5 × 0.6 = 3.3 mm² of bbox, but the judge reads both. Keep the ink under
    the HARD bar by making the value shorter than the label."""
    lab = _label("VPULL", (10.0, 12.0))
    val = _value("10k", (10.5, 9.9, 13.5, 11.69))     # 3.0 x 0.6 = 1.8 mm² of ink
    (v,) = _verdicts(_score(_pool(lab, val)))
    assert v[:2] == (Tier.SOFT, ViolationKind.LABEL_OVER_ANNOTATION)
    assert "touches annotation" in v[2] and "mm² of text" in v[2]


def test_value_text_overprinting_a_label_is_hard():
    """"3.3uH printed over VOUT": the value band lies on the label row — the
    whole text zone height × most of its width."""
    lab = _label("VOUT", (10.0, 12.0))
    val = _value("3.3uH", (10.2, 11.2, 15.0, 12.8))    # 4.4 x 1.6 = 7.0 mm² of ink
    (v,) = _verdicts(_score(_pool(lab, val)))
    assert v[:2] == (Tier.HARD, ViolationKind.LABEL_OVER_ANNOTATION)
    assert "overprints annotation" in v[2] and "of the smaller text obscured" in v[2]


def test_hard_bar_is_two_character_cells():
    """The constant the calibration chose: every "printed over" verdict sits at
    ≥ 3.57 mm², every "overlaps label top" one at ≤ 2.56 mm²."""
    assert 2.56 < _ANNOTATION_OVERPRINT_HARD_MM2 < 3.57
    lab = _label("VOUT", (10.0, 12.0))
    just_under = _value("x", (10.0, 11.09, 12.9, 12.11))    # 2.9 x 1.02 = 2.96
    just_over = _value("x", (10.0, 11.09, 13.0, 12.11))     # 3.0 x 1.02 = 3.06
    assert _verdicts(_score(_pool(lab, just_under)))[0][0] is Tier.SOFT
    assert _verdicts(_score(_pool(lab, just_over)))[0][0] is Tier.HARD


def test_annotation_under_the_pad_strip_is_a_cosmetic_graze():
    """"100k and FB separated by gap": the value sits under the label's invisible
    2.54 mm connection-pad strip — bboxes overlap by 2.7 mm², ink by nothing."""
    lab = _label("FB", (10.0, 12.0))
    val = _value("100k", (7.5, 11.2, 9.9, 12.8))         # entirely behind the anchor
    (v,) = _verdicts(_score(_pool(lab, val)))
    assert v[:2] == (Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)


def test_ink_overlaps_off_keeps_the_flat_hard():
    """The selector's / refine passes' frame: byte-identical to before SR-1560."""
    lab = _label("FB", (10.0, 12.0))
    val = _value("100k", (7.5, 11.2, 9.9, 12.8))
    (v,) = _verdicts(_score(_pool(lab, val), detect_ink_overlaps=False))
    assert v[:2] == (Tier.HARD, ViolationKind.LABEL_OVER_ANNOTATION)
    assert "overlaps annotation" in v[2]


# ------------------------------------------------------------ power symbol × text

def test_glyph_bbox_reaching_a_value_through_its_name_zone_is_cosmetic():
    """"value text below GND glyph with gap": the value band overlaps the net-name
    text zone (y 13.4..14) by 2.6 × 0.5 = 1.3 mm² and the glyph by nothing —
    under the glyph graze bar."""
    val = _value("LTM4644", (7.0, 13.5, 14.0, 15.2))
    (v,) = _verdicts(_score(_pool(_gnd(), val)), b="pwr")
    assert _POWER_GLYPH_ON_ANNOTATION_GRAZE_MM2 > 1.3
    assert v[:2] == (Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)


def test_glyph_drawn_through_a_value_is_soft():
    """"GND glyph drawn through value text": 2.6 × 1.4 = 3.64 mm² of the glyph's
    ink box on the value band — SOFT, never HARD (a value is not a net)."""
    val = _value("TPS59124RGER", (5.0, 12.0, 20.0, 13.4))
    (v,) = _verdicts(_score(_pool(_gnd(), val)), b="pwr")
    assert v[:2] == (Tier.SOFT, ViolationKind.LABEL_OVER_ANNOTATION)
    assert v[2].startswith("power_symbol 'GND' overlaps annotation")


def test_value_text_crowding_the_rail_name_is_soft():
    """"22uF crowds power glyph name": zero glyph contact, but the value band lies
    on the net-name text zone (y 13.4..16.0) by 2.6 × 1.5 = 3.9 mm² — text on
    text, priced."""
    val = _value("22uF", (7.0, 14.0, 14.0, 15.5))
    (v,) = _verdicts(_score(_pool(_gnd(depth=6.0), val)), b="pwr")
    assert v[:2] == (Tier.SOFT, ViolationKind.LABEL_OVER_ANNOTATION)


# ---------------------------------------------------------------- text_box frame

def _frame(text="core", at=(10.0, 10.0), size=(30.0, 12.0), uuid="tb") -> Obstacle:
    """What ``_register_textbox`` builds for a group frame's header box."""
    x, y = at
    w, h = size
    pool = ObstaclePool()
    node = sexpr.loads(
        f'(text_box "{text}" (at {x} {y} 0) (size {w} {h}) '
        f'(effects (font (size 1.27 1.27))) (uuid "{uuid}"))'
    )
    _register_textbox(node, pool, label_idx=0)
    (ob,) = list(pool.iter_obstacles())
    return ob


def test_text_box_registers_its_header_as_the_ink():
    ob = _frame()
    assert ob.kind is Kind.FREE_TEXT
    assert ob.bbox == (10.0, 10.0, 40.0, 22.0)          # the frame is the keepout
    x0, y0, x1, y1 = ob.ink_bbox
    assert (x0, y0) == (10.0, 10.0)                     # header at the top-left
    assert 4.0 < x1 - x0 < 6.0                          # "core": 4 × 1.08 + pad
    assert 2.0 < y1 - y0 < 2.6                          # one 1.27 mm line + pad


def test_glyph_inside_the_frame_beside_the_header_is_not_a_collision():
    """"group frame line clear of VCC glyph": the arrow's bbox lies inside the
    bordered box (4.9 mm² of bbox overlap), the header text is 15 mm away."""
    frame = _frame()
    vcc = _gnd(anchor=(30.0, 18.0), net="VCC", uuid="pwr")
    (v,) = _verdicts(_score(_pool(frame, vcc)), a="tb", b="pwr")
    assert v[:2] == (Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)
    assert "0.000 mm²" in v[2]


def test_glyph_on_the_frame_header_is_still_priced():
    frame = _frame()
    vcc = _gnd(anchor=(11.0, 9.0), net="VCC", uuid="pwr")   # glyph box y 9..12.4 on the header
    (v,) = _verdicts(_score(_pool(frame, vcc)), a="tb", b="pwr")
    assert v[:2] == (Tier.SOFT, ViolationKind.LABEL_OVER_ANNOTATION)


def test_frame_ink_is_ignored_when_ink_overlaps_is_off():
    frame = _frame()
    vcc = _gnd(anchor=(30.0, 18.0), net="VCC", uuid="pwr")
    (v,) = _verdicts(_score(_pool(frame, vcc), detect_ink_overlaps=False), a="tb", b="pwr")
    assert v[0] is Tier.HARD
