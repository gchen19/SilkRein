"""SR-1552 — the connector-idiom exemption priced by ink.

The COSMETIC ``structural_pin_label`` demotion (SR-1535) explained WHY a label at a
``Connector*`` strip's pin lands inside the strip's bbox (the library draws the
pin labels inside a long-thin outline); it said nothing about whether the reader
can still read it. The SR-1553 calibration measured every production
``structural_pin_label`` verdict (116, all COSMETIC) against a blind vision judge:

* the 67 ``Connector*`` × label pairs are ALL in the soft band or worse — "net
  label text runs into connector body outline" (soft) at 0.93-2.90 mm² of text
  inside the strip, "label text drawn across connector body; underscore lost in
  pin" (hard) from 4.00 mm² up. Priced here as ``label_on_connector_strip``:
  SOFT below ``_STRIP_LABEL_OVERPRINT_HARD_MM2`` (3.5, in the 2.90/4.00 gap),
  HARD at or above it — 55 of 67 band-agree, the 12 residual share their
  geometry with the majority (the judge's own soft/hard line).
* the own-net pin-axis glyph demotions (op-amp V+/V- stubs, a GND at a LED's
  cathode) were RIGHT 27 of 28 — except when the glyph is drawn INSIDE the part
  (led_single_source's GND through the LED's emission arrows, 4.71 mm² of glyph
  box; window_comparator's VREF inside R1, 3.60), which the judge calls hard and
  ``_OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2`` (3.0) now prices HARD
  ``power_symbol_inside_body``. Every judged "none" measures <= 1.96.

Both rules live behind ``detect_ink_overlaps`` (OFF in ``score_pool``, ON in
``score_schematic``), so the selector's and every in-memory refine frame's
verdicts are byte-identical — the blind frame keeps the demotion. Synthetic pools
(the ``test_boundary_score`` idiom); the corpus numbers are in the commit body and
``tests/goldens/calibrate_scorer/judgments.jsonl``.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.boundary_score import (
    _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2,
    _STRIP_LABEL_OVERPRINT_HARD_MM2,
    Tier,
    ViolationKind,
    score_pool,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_pin_tip_obstacle,
)


def _pool(*obstacles: Obstacle) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obstacles:
        p.add(ob)
    return p


def _label(uuid, name, bbox, *, anchor, rot=0) -> Obstacle:
    return Obstacle(uuid=uuid, kind=Kind.LABEL, name=name, anchor=anchor, bbox=bbox,
                    rotation_deg=rot, mutability=Mutability.ANCHOR_LOCKED)


def _power_symbol(uuid, net, bbox, *, anchor) -> Obstacle:
    return Obstacle(uuid=uuid, kind=Kind.POWER_SYMBOL, name=net, anchor=anchor, bbox=bbox,
                    mutability=Mutability.ANCHOR_LOCKED)


def _pin(uuid, ref, num, tip) -> Obstacle:
    return make_pin_tip_obstacle(uuid=uuid, ref=ref, pin_number=num, tip=tip)


def _strip(bbox=(125.73, 55.88, 128.27, 140.0)) -> Obstacle:
    """A ``Conn_01x33`` stand-in: 2.54 mm wide, pin tips on the left at x = 124.46
    (1.27 mm outside the outline, as on the emitted corpus sheets)."""
    body = make_body_obstacle(uuid="u1", ref="U1", bbox=bbox)
    return Obstacle(**{**body.__dict__, "name": "Connector_Generic:Conn_01x33"})


def _ink(pool, **kw):
    return score_pool(pool, detect_ink_overlaps=True, **kw)


def _kinds(score, tier: Tier) -> list[ViolationKind]:
    return [v.kind for v in getattr(score, tier.name.lower())]


# --- LABEL × connector strip --------------------------------------------------


def test_label_touching_strip_outline_is_soft():
    """tps65263's BST1 at U1 pin 3: the text zone runs from the anchor at the pin
    tip and its last digit ends 0.51 mm past the outline = 0.93 mm² of text —
    the judge's "label last digit crosses connector body edge", soft."""
    strip = _strip()
    pin = _pin("u1.3", "U1", "3", (124.46, 60.96))
    lab = _label("l-bst1", "BST1", (121.92, 60.05, 126.24, 61.87), anchor=(124.46, 60.96))
    score = _ink(_pool(strip, pin, lab))
    assert score.lethal == [] and score.hard == [] and score.cosmetic == []
    assert _kinds(score, Tier.SOFT) == [ViolationKind.LABEL_ON_CONNECTOR_STRIP]
    (v,) = score.soft
    assert "enters connector strip" in v.description


def test_label_printed_over_strip_is_hard():
    """tps546c25's PMB_CLK: a whole character cell (2.54 mm of text, 4.64 mm²)
    printed over the strip — "label text printed over connector body and pin
    stub", hard."""
    strip = _strip()
    pin = _pin("u1.9", "U1", "9", (124.46, 76.20))
    # text zone (anchor .. x1) reaches 2.54 mm past the strip's left edge
    lab = _label("l-clk", "PMB_CLK", (121.92, 75.29, 128.27, 77.11), anchor=(121.92, 76.20))
    # anchored 2.54 mm left of the pin tip on its axis (stub-end placement)
    score = _ink(_pool(strip, pin, lab))
    assert score.lethal == [] and score.soft == [] and score.cosmetic == []
    assert _kinds(score, Tier.HARD) == [ViolationKind.LABEL_ON_CONNECTOR_STRIP]
    (v,) = score.hard
    assert "printed over connector strip" in v.description
    assert ViolationKind.LABEL_INSIDE_BODY not in _kinds(score, Tier.HARD)


def test_hard_threshold_sits_in_the_measured_gap():
    """The judged ink is grid-quantised: 2.90 mm² (1.59 mm of text, soft 42 of
    54) and 4.00 mm² (2.54 mm, hard 11 of 13). The line must fall between them."""
    assert 2.90 < _STRIP_LABEL_OVERPRINT_HARD_MM2 < 4.00


def test_blind_frame_keeps_the_structural_demotion():
    """``score_pool``'s default (the selector's and every in-memory refine frame)
    is byte-identical: the strip label is still COSMETIC ``structural_pin_label``
    whatever the ink — adopting the ruler in selection is SR-1548's lane."""
    strip = _strip()
    pin = _pin("u1.9", "U1", "9", (124.46, 76.20))
    lab = _label("l-clk", "PMB_CLK", (121.92, 75.29, 128.27, 77.11), anchor=(121.92, 76.20))
    blind = score_pool(_pool(strip, pin, lab))
    assert _kinds(blind, Tier.COSMETIC) == [ViolationKind.STRUCTURAL_PIN_LABEL]
    assert blind.soft == [] and blind.hard == []


def test_label_text_clear_of_strip_is_still_a_graze():
    """Only the label's connection-pad strip (no ink) reaches the outline: the
    SR-1535 graze, not a strip violation. A right-side pin: the label reads RIGHT
    from its anchor at the tip, and the 2.54 mm pad behind the anchor is what
    lies over the strip (2.31 mm² of bbox, 0 of text)."""
    strip = _strip()
    pin = _pin("u1.20", "U1", "20", (129.54, 99.06))
    lab = _label("l-en", "EN", (127.0, 98.15, 133.5, 99.97), anchor=(129.54, 99.06))
    score = _ink(_pool(strip, pin, lab))
    assert score.soft == [] and score.hard == []
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.SUB_THRESHOLD_GRAZE]


def test_compact_body_label_is_unchanged_label_inside_body():
    """The SR-1535 lmr33630 case is untouched: text drawn into a Device:R on its
    own pin axis is HARD ``label_inside_body``, not the strip kind."""
    body = make_body_obstacle(uuid="r1", ref="R1", bbox=(167.89, 115.57, 169.93, 120.65))
    pin = _pin("r1.2", "R1", "2", (168.91, 121.92))
    lab = _label("l-fb", "FB", (167.39, 119.76, 169.21, 124.46), anchor=(168.91, 121.92),
                 rot=270)
    score = _ink(_pool(body, pin, lab))
    assert _kinds(score, Tier.HARD) == [ViolationKind.LABEL_INSIDE_BODY]


# --- POWER_SYMBOL on its own net's pin axis -----------------------------------


def test_own_axis_glyph_at_pin_stub_stays_cosmetic():
    """An LM358's V- flag on its own pin stub: 1.51 mm² of glyph box over the
    body, the judge's "glyph below body on pin stub, no contact" (21 of 21 none)."""
    body = make_body_obstacle(uuid="u1", ref="U1", bbox=(50.0, 50.0, 60.16, 62.7))
    pin = _pin("u1.4", "U1", "4", (55.08, 62.7))
    glyph = _power_symbol("g-vm", "V-", (53.56, 62.2, 56.6, 65.6), anchor=(55.08, 62.7))
    score = _ink(_pool(body, pin, glyph), pin_nets={"U1.4": "V-"}, detect_overlay_short=True)
    assert score.lethal == [] and score.hard == [] and score.soft == []
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.STRUCTURAL_PIN_LABEL]


def test_own_axis_glyph_drawn_inside_body_is_hard():
    """led_single_source's GND at D1's cathode: the pin is recessed in the LED's
    loose bbox, so the whole glyph box (4.71 mm²) sits inside it — drawn through
    the emission arrows. The intended bond, and still unreadable: HARD
    ``power_symbol_inside_body``, never the LETHAL short (it IS the right net)."""
    led = make_body_obstacle(uuid="d1", ref="D1", bbox=(100.0, 100.0, 105.0, 106.0))
    k_pin = _pin("d1.1", "D1", "1", (102.5, 104.0))          # recessed 2 mm inside
    glyph = _power_symbol("g-gnd", "GND", (101.23, 104.0, 103.77, 107.4), anchor=(102.5, 104.0))
    score = _ink(_pool(led, k_pin, glyph), pin_nets={"D1.1": "GND"}, detect_overlay_short=True)
    assert score.lethal == [] and score.cosmetic == [] and score.soft == []
    assert _kinds(score, Tier.HARD) == [ViolationKind.POWER_SYMBOL_INSIDE_BODY]
    (v,) = score.hard
    assert "own net's pin axis" in v.description


def test_own_axis_hard_threshold_sits_between_judged_none_and_hard():
    """Judged none tops out at 1.96 mm² (a GND at a LED's cathode); judged hard
    starts at 3.60 (VREF inside R1)."""
    assert 1.96 < _OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2 < 3.60


def test_blind_frame_keeps_own_axis_glyph_cosmetic():
    led = make_body_obstacle(uuid="d1", ref="D1", bbox=(100.0, 100.0, 105.0, 106.0))
    k_pin = _pin("d1.1", "D1", "1", (102.5, 104.0))
    glyph = _power_symbol("g-gnd", "GND", (101.23, 104.0, 103.77, 107.4), anchor=(102.5, 104.0))
    blind = score_pool(_pool(led, k_pin, glyph), pin_nets={"D1.1": "GND"})
    assert blind.hard == [] and blind.lethal == []
    assert _kinds(blind, Tier.COSMETIC) == [ViolationKind.STRUCTURAL_PIN_LABEL]


def test_stacked_strip_label_keeps_the_984_revocation():
    """SR-984's contract survives the re-pricing: a strip label that ALSO collides
    with other text is the stack, not the lone idiom — HARD, as it was through
    the revoked cosmetic record before SR-1552 (mosfet_gate_drive's GPIO). Without
    the text collision the same geometry is the SOFT touch."""
    strip = _strip()
    pin = _pin("u1.3", "U1", "3", (124.46, 60.96))
    lab = _label("l-bst1", "BST1", (121.92, 60.05, 126.24, 61.87), anchor=(124.46, 60.96))
    other = _label("l-sw", "SW1", (121.92, 60.05, 126.24, 61.87), anchor=(123.0, 60.96))
    score = _ink(_pool(strip, pin, lab, other), detect_text_eclipse=True)
    strip_v = [v for v in score.all() if v.kind is ViolationKind.LABEL_ON_CONNECTOR_STRIP
               and "l-bst1" in v.items]
    assert strip_v and all(v.tier is Tier.HARD for v in strip_v)
    assert any("also collides with other text" in v.description for v in strip_v)
    lone = _ink(_pool(strip, pin, lab), detect_text_eclipse=True)
    assert _kinds(lone, Tier.SOFT) == [ViolationKind.LABEL_ON_CONNECTOR_STRIP]
