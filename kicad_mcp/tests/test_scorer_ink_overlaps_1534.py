"""SR-1534 / SR-1535 / SR-1536 — three scorer rules that priced REAL ink overlaps as
COSMETIC, measured on the shipped ``lmr33630`` at its recorded combo
(``{connection_aware_orient, pin_anchor}``): the sheet carried a 10.22 mm² same-net
VOUT-on-VOUT overprint, a VCC glyph drawn 8.23 + 4.61 mm² INTO U1's body, and an FB
label 1.68 mm² into R2 — production lex read (0, 0, 0, 10).

* SR-1534 — two SAME-net labels printed on top of each other are unreadable
  regardless of net. ``same_net_label_overlap`` is COSMETIC only for a graze
  (sub-threshold) or for collinear duplicates spaced along one wire run;
  otherwise SOFT, and HARD (``label_over_label``'s tier) once ≥ 50 % of the
  smaller label is gone.
* SR-1535 — the ``structural_pin_label`` demotion is the CONNECTOR-STRIP idiom
  (pins drawn inside a long-thin outline); it fired for any body, and a power
  glyph's OWN ``#PWR`` pin (assigned to the nearest body) made every glyph on
  any body "structural". Compact bodies now price a label/glyph on their pin
  axis at the real kind; ``#PWR`` pins never count as the body's own.
* SR-1536 — ``detect_overlay_short`` is the production default in
  ``score_schematic`` (the selector's, ``refine_region``'s and the MCP tools'
  scorer), and the BODY×POWER_SYMBOL own-net exemption needs the glyph ON the
  axis of a pin of its own net — not merely "the body has a pin on that net".

Synthetic pools (the ``test_boundary_score`` idiom) so the geometry is priced
directly; the lmr33630 end-to-end numbers live in the commit body.
"""
from __future__ import annotations

from pathlib import Path

from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    ViolationKind,
    score_pool,
    score_schematic,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)

_HERE = Path(__file__).resolve().parent


def _pool(*obstacles: Obstacle) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obstacles:
        p.add(ob)
    return p


def _label(uuid, name, bbox, *, anchor=None, rot=0) -> Obstacle:
    if anchor is None:
        anchor = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return Obstacle(uuid=uuid, kind=Kind.LABEL, name=name, anchor=anchor, bbox=bbox,
                    rotation_deg=rot, mutability=Mutability.ANCHOR_LOCKED)


def _power_symbol(uuid, net, bbox, *, anchor=None) -> Obstacle:
    if anchor is None:
        anchor = ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)
    return Obstacle(uuid=uuid, kind=Kind.POWER_SYMBOL, name=net, anchor=anchor, bbox=bbox,
                    mutability=Mutability.ANCHOR_LOCKED)


def _pin(uuid, ref, num, tip) -> Obstacle:
    return make_pin_tip_obstacle(uuid=uuid, ref=ref, pin_number=num, tip=tip)


def _score(pool, **kw):
    """Every rule under test lives behind ``detect_ink_overlaps`` (OFF in
    ``score_pool`` so the in-memory refine passes stay byte-identical, ON in
    ``score_schematic``)."""
    return score_pool(pool, detect_ink_overlaps=True, **kw)


def _kinds(score, tier: Tier) -> list[ViolationKind]:
    return [v.kind for v in getattr(score, tier.name.lower())]


# --- SR-1534: same-net label × label ------------------------------------------


def test_same_net_full_overprint_is_hard():
    """lmr33630's two VOUT labels: 6.86 x 1.82 mm each, offset 1.27 mm on one row
    ⇒ 10.22 mm² overlap = 82 % of either label. Neither is readable."""
    a = _label("l-a", "VOUT", (166.37, 110.24, 173.23, 112.06), anchor=(168.91, 111.76))
    b = _label("l-b", "VOUT", (167.64, 110.24, 174.50, 112.06), anchor=(170.18, 111.76))
    score = _score(_pool(a, b))
    assert _kinds(score, Tier.HARD) == [ViolationKind.LABEL_OVER_LABEL]
    assert score.lethal == [] and score.cosmetic == []


def test_same_net_graze_stays_cosmetic():
    """Below the cosmetic area threshold the pair is still the graze it was."""
    a = _label("l-a", "SIG", (10.0, 10.0, 20.0, 12.0))
    b = _label("l-b", "SIG", (19.8, 10.0, 29.8, 12.0))   # 0.2 x 2 = 0.4 mm²
    score = _score(_pool(a, b))
    assert score.hard == [] and score.soft == []
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.SUB_THRESHOLD_GRAZE]


def test_same_net_partial_overlap_is_soft():
    """Above the threshold but under 50 % and NOT on a shared wire run: SOFT —
    degraded readability, not a full overprint."""
    a = _label("l-a", "SIG", (10.0, 10.0, 20.0, 12.0), anchor=(10.0, 11.0))  # 20 mm² of text
    b = _label("l-b", "SIG", (18.0, 10.0, 28.0, 12.0), anchor=(18.0, 11.0))  # 4 mm² = 20 %
    score = _score(_pool(a, b))
    assert score.hard == []
    assert _kinds(score, Tier.SOFT) == [ViolationKind.SAME_NET_LABEL_OVERLAP]


def test_same_net_collinear_duplicates_on_one_wire_run_stay_cosmetic():
    """Two labels for one net spaced along the SAME wire, texts just touching:
    the redundancy-by-design case the kind was named for."""
    wire = make_wire_obstacle(uuid="w", net_name="SIG", start=(5.0, 11.0), end=(40.0, 11.0))
    a = _label("l-a", "SIG", (10.0, 10.0, 20.0, 12.0), anchor=(10.0, 11.0))
    b = _label("l-b", "SIG", (18.0, 10.0, 28.0, 12.0), anchor=(18.0, 11.0))
    score = _score(_pool(wire, a, b))
    assert score.hard == [] and score.soft == []
    assert ViolationKind.SAME_NET_LABEL_OVERLAP in _kinds(score, Tier.COSMETIC)


def test_same_net_overprint_on_one_wire_run_is_still_hard():
    """Sharing a wire does not make an 82 % overprint readable."""
    wire = make_wire_obstacle(uuid="w", net_name="VOUT", start=(160.0, 111.76), end=(180.0, 111.76))
    a = _label("l-a", "VOUT", (166.37, 110.24, 173.23, 112.06), anchor=(168.91, 111.76))
    b = _label("l-b", "VOUT", (167.64, 110.24, 174.50, 112.06), anchor=(170.18, 111.76))
    score = _score(_pool(wire, a, b))
    assert _kinds(score, Tier.HARD) == [ViolationKind.LABEL_OVER_LABEL]


# --- SR-1535: the structural demotion is the connector idiom -------------------


def test_label_on_connector_strip_pin_axis_is_priced_by_ink():
    """A 2.54 x 22.86 mm Conn_01x09 (aspect 9): a label at its pin tip running into
    the outline is the library's own pin labeling — but the reader still loses
    the letter drawn on the strip. SR-1552: 0.51 mm of BOOT's "T" inside the
    outline (0.93 mm² of text) is SOFT ``label_on_connector_strip`` — the SR-1553
    judge's "last letter touches connector edge" (lmr33630's own BOOT pair) —
    no longer the COSMETIC ``structural_pin_label`` demotion (SR-1535)."""
    body = make_body_obstacle(uuid="u1", ref="U1", bbox=(144.78, 97.79, 147.32, 120.65))
    pin = _pin("p7", "U1", "7", (140.97, 114.3))
    lab = _label("l-boot", "BOOT", (138.43, 112.78, 145.29, 114.6), anchor=(140.97, 114.3))
    score = _score(_pool(body, pin, lab))
    assert score.hard == [] and score.cosmetic == []
    assert _kinds(score, Tier.SOFT) == [ViolationKind.LABEL_ON_CONNECTOR_STRIP]
    # The blind frame (``score_pool`` default, the selector's) keeps the demotion.
    blind = score_pool(_pool(body, pin, lab))
    assert _kinds(blind, Tier.COSMETIC) == [ViolationKind.STRUCTURAL_PIN_LABEL]
    assert blind.soft == [] and blind.hard == []


def test_label_text_into_compact_body_on_its_pin_axis_is_label_inside_body():
    """lmr33630's FB label at R1's bottom pin tip: rot 270 (text runs UP from
    the anchor, into the 2.03 x 5.08 mm resistor), 0.89 mm of glyph printed over
    the body — the render shows the F over the outline. Real ink on the part."""
    body = make_body_obstacle(uuid="r1", ref="R1", bbox=(167.89, 115.57, 169.93, 120.65))
    pin = _pin("p2", "R1", "2", (168.91, 121.92))
    lab = _label("l-fb", "FB", (167.39, 119.76, 169.21, 124.46), anchor=(168.91, 121.92), rot=270)
    score = _score(_pool(body, pin, lab))
    assert _kinds(score, Tier.HARD) == [ViolationKind.LABEL_INSIDE_BODY]
    assert score.cosmetic == []


def test_label_connection_pad_over_body_is_not_ink():
    """lmr33630's FB label at R2's TOP pin tip: rot 90, text runs UP away from
    the body; only the 2.54 mm connection-pad strip behind the anchor reaches
    1.27 mm into the body bbox (1.68 mm² — the same number every Device:R
    produces, and the render shows the text clear of the part). A graze."""
    body = make_body_obstacle(uuid="r2", ref="R2", bbox=(122.17, 120.65, 124.21, 125.73))
    pin = _pin("p1", "R2", "1", (123.19, 119.38))
    lab = _label("l-fb", "FB", (121.67, 117.22, 123.49, 121.92), anchor=(123.19, 119.38), rot=90)
    score = _score(_pool(body, pin, lab))
    assert score.hard == []
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.SUB_THRESHOLD_GRAZE]


def test_short_connector_is_connector_style_by_name():
    """bias_string's U1 is a ``Connector_Generic:Conn_01x03`` — 2.54 x 7.62 mm,
    aspect 3.0, which the aspect test alone calls compact. The idiom is the
    library's: the label at its pin tip is recognised as the strip case by NAME
    (it is not ``label_inside_body``) — and SR-1552 prices that case by ink: the
    whole "_O" of CMP_OUT is printed over the strip (2.54 mm of text, 4.62 mm²,
    the judge's "underscore lost in pin line"), HARD ``label_on_connector_strip``."""
    body = make_body_obstacle(uuid="u1", ref="U1", bbox=(163.83, 105.41, 166.37, 113.03))
    body = Obstacle(**{**body.__dict__, "name": "Connector_Generic:Conn_01x03"})
    pin = _pin("p3", "U1", "3", (160.02, 111.76))
    lab = _label("l-cmp", "CMP_OUT", (157.48, 110.24, 167.58, 112.06), anchor=(160.02, 111.76))
    score = _score(_pool(body, pin, lab))
    assert score.cosmetic == [] and score.soft == []
    assert _kinds(score, Tier.HARD) == [ViolationKind.LABEL_ON_CONNECTOR_STRIP]
    assert ViolationKind.LABEL_INSIDE_BODY not in _kinds(score, Tier.HARD)
    blind = score_pool(_pool(body, pin, lab))
    assert _kinds(blind, Tier.COSMETIC) == [ViolationKind.STRUCTURAL_PIN_LABEL]


def test_glyph_own_pwr_pin_does_not_make_it_structural():
    """The SR-1535 mechanism on lmr33630: the VCC glyph's own ``#PWR_VCC.1`` pin is
    assigned to U1 by proximity, and the old check found the glyph "on the axis of
    one of U1's pins" — its own. U1 is connector-style, VCC's pin (U1.6) is on
    another row: the glyph drawn into the outline is POWER_SYMBOL_INSIDE_BODY."""
    body = make_body_obstacle(uuid="u1", ref="U1", bbox=(144.78, 97.79, 147.32, 120.65))
    pins = [_pin(f"p{i}", "U1", str(i), (140.97, 99.06 + 2.54 * (i - 1))) for i in range(1, 10)]
    pwr_pin = _pin("pp", "#PWR_VCC", "1", (144.78, 115.57))
    glyph = _power_symbol("g-vcc", "VCC", (143.27, 112.53, 146.29, 115.57), anchor=(144.78, 115.57))
    pin_nets = {"U1.6": "VCC", "U1.7": "BOOT", "U1.8": "SW"}
    score = _score(_pool(body, *pins, pwr_pin, glyph), pin_nets=pin_nets)
    assert _kinds(score, Tier.HARD) == [ViolationKind.POWER_SYMBOL_INSIDE_BODY]
    assert score.cosmetic == [] and score.lethal == []


# --- SR-1536: glyph on a body — LETHAL by default, own-net axis cosmetic ---------


def test_glyph_on_foreign_compact_body_is_lethal_by_default():
    body = make_body_obstacle(uuid="c4", ref="C4", bbox=(48.0, 48.0, 52.0, 52.0))
    c_pin = _pin("c4.1", "C4", "1", (50.0, 46.0))
    glyph = _power_symbol("g-gnd", "GND", (49.0, 49.0, 51.5, 53.0), anchor=(50.0, 53.0))
    score = _score(_pool(body, c_pin, glyph), pin_nets={"C4.1": "SIG"},
                       detect_overlay_short=True)
    assert _kinds(score, Tier.LETHAL) == [ViolationKind.POWER_GLYPH_ON_BODY]


def test_glyph_on_own_net_pin_axis_is_cosmetic():
    """The canonical "GND symbol on the IC's GND pin": the glyph sits on the axis
    of the pin that carries ITS net (tip inside the loose bbox) — structural."""
    body = make_body_obstacle(uuid="u1", ref="U1", bbox=(50.0, 50.0, 70.0, 70.0))
    pin = _pin("u1.8", "U1", "8", (60.0, 70.0))
    # SR-1552: the glyph box reaches 0.5 mm into the body (1.5 mm², the LM358 /
    # LED stub idiom the judge calls none) — a glyph DRAWN INSIDE the part
    # (>= 3.0 mm²) is HARD even on its own axis, see test_scorer_connector_strip_1552.
    glyph = _power_symbol("g-gnd", "GND", (58.5, 69.5, 61.5, 73.0), anchor=(60.0, 70.0))
    score = _score(_pool(body, pin, glyph), pin_nets={"U1.8": "GND"},
                       detect_overlay_short=True)
    assert score.lethal == [] and score.hard == []
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.STRUCTURAL_PIN_LABEL]


def test_glyph_on_own_net_body_off_its_pin_axis_is_hard_not_cosmetic():
    """"The body has SOME pin on that net" no longer buys COSMETIC: the glyph is
    on pin 3's axis (net SIG) while the body's GND pin is on the far edge. Ink
    on the part, but "GND bonded to a part that has GND" is not a misreading —
    HARD ``power_symbol_inside_body``, not the LETHAL short."""
    body = make_body_obstacle(uuid="u1", ref="U1", bbox=(50.0, 50.0, 70.0, 70.0))
    gnd_pin = _pin("u1.8", "U1", "8", (60.0, 70.0))
    sig_pin = _pin("u1.3", "U1", "3", (48.0, 55.0))
    glyph = _power_symbol("g-gnd", "GND", (49.0, 53.5, 53.0, 56.5), anchor=(49.0, 55.0))
    score = _score(_pool(body, gnd_pin, sig_pin, glyph),
                       pin_nets={"U1.8": "GND", "U1.3": "SIG"}, detect_overlay_short=True)
    assert score.lethal == [] and score.cosmetic == []
    assert _kinds(score, Tier.HARD) == [ViolationKind.POWER_SYMBOL_INSIDE_BODY]


def test_spec_less_glyph_at_own_pin_tip_keeps_geometric_demotion():
    """Without a spec the pin's net is unknown; the on-axis geometry alone keeps
    the pre-SR-1536 demotion (a bare ``score_schematic(path)`` must not LETHAL every
    GND-at-pin glyph)."""
    body = make_body_obstacle(uuid="u1", ref="U1", bbox=(50.0, 50.0, 70.0, 70.0))
    pin = _pin("u1.8", "U1", "8", (60.0, 70.0))
    glyph = _power_symbol("g-gnd", "GND", (58.5, 69.5, 61.5, 73.0), anchor=(60.0, 70.0))
    score = _score(_pool(body, pin, glyph), detect_overlay_short=True)
    assert score.lethal == [] and score.hard == []
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.STRUCTURAL_PIN_LABEL]


def test_score_schematic_default_detects_overlay_short(tmp_path):
    """SR-1536: the production entry point surfaces the overlay-short family by
    default — the selector, refine_region and the MCP tools all read it."""
    import inspect
    sig = inspect.signature(score_schematic)
    assert sig.parameters["detect_overlay_short"].default is True
    assert sig.parameters["detect_ink_overlaps"].default is True
    # score_pool (the in-memory refine primitive) keeps both opt-in: the refine
    # passes minimise its lex, and the new pricing folded into them moved 21
    # corpus emissions, 13 worse on the eyeball lens (see score_pool).
    pp = inspect.signature(score_pool).parameters
    assert pp["detect_overlay_short"].default is False
    assert pp["detect_ink_overlaps"].default is False


# --- SR-1536: an uncoloured wire across a glyph is not a short ------------------


def test_uncoloured_wire_across_glyph_is_not_lethal():
    """Spec-less sheet, no label anywhere on the wire's net: the wire crossing the
    GND glyph box infers an EMPTY net set. Unknown is not "different" (SR-1458) —
    no LETHAL. The four hand-drawn references that gained one under SR-1536 were
    exactly this shape."""
    glyph = _power_symbol("g-gnd", "GND", (92.68, 63.5, 95.28, 67.5), anchor=(93.98, 63.5))
    wire = make_wire_obstacle(uuid="w", net_name="", start=(68.58, 66.04), end=(96.52, 66.04))
    score = _score(_pool(glyph, wire), detect_overlay_short=True)
    assert score.lethal == []


def test_wire_ending_at_glyph_anchor_is_not_lethal():
    """The wire that CONNECTS to the glyph (endpoint on its anchor / pin tip) is
    its own power connection, not a rake — with or without a net name."""
    glyph = _power_symbol("g-gnd", "GND", (92.68, 63.5, 95.28, 67.5), anchor=(93.98, 63.5))
    wire = make_wire_obstacle(uuid="w", net_name="", start=(93.98, 63.5), end=(93.98, 70.0))
    score = _score(_pool(glyph, wire), detect_overlay_short=True)
    assert score.lethal == []


def test_labelled_foreign_wire_across_glyph_stays_lethal():
    """A wire the sheet PROVES is on another net (coloured by its label) drawn
    through the glyph is still the visual short."""
    glyph = _power_symbol("g-gnd", "GND", (92.68, 63.5, 95.28, 67.5), anchor=(93.98, 63.5))
    wire = make_wire_obstacle(uuid="w", net_name="VOUT", start=(68.58, 66.04), end=(96.52, 66.04))
    lab = _label("l-vout", "VOUT", (60.0, 65.0, 68.58, 67.0), anchor=(68.58, 66.04))
    score = _score(_pool(glyph, wire, lab), detect_overlay_short=True)
    assert [v.kind for v in score.lethal] == [ViolationKind.WIRE_OVER_POWER_GLYPH]


def test_flag_off_keeps_legacy_pricing():
    """``detect_ink_overlaps=False`` (score_pool's default) is byte-identical to
    the pre-SR-1534 pricing: a same-net overprint is the cosmetic kind and a
    label's pad strip into a resistor is structural."""
    a = _label("l-a", "VOUT", (166.37, 110.24, 173.23, 112.06), anchor=(168.91, 111.76))
    b = _label("l-b", "VOUT", (167.64, 110.24, 174.50, 112.06), anchor=(170.18, 111.76))
    score = score_pool(_pool(a, b))
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.SAME_NET_LABEL_OVERLAP]
    body = make_body_obstacle(uuid="r2", ref="R2", bbox=(122.17, 120.65, 124.21, 125.73))
    pin = _pin("p1", "R2", "1", (123.19, 119.38))
    lab = _label("l-fb", "FB", (121.67, 117.22, 123.49, 121.92), anchor=(123.19, 119.38), rot=90)
    score = score_pool(_pool(body, pin, lab))
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.STRUCTURAL_PIN_LABEL]


def test_glyph_bbox_text_zone_over_body_is_not_ink():
    """four_sided_chip: the VCC PWR_FLAG's bbox (net-name text zone included)
    hangs 1.34 mm² over its own VCC cap, but the drawn arrow ends 0.7 mm short
    of the plates — glyph box x body = 0. A graze, not power_symbol_inside_body."""
    body = make_body_obstacle(uuid="c1", ref="C1", bbox=(146.56, 119.89, 150.62, 121.41))
    p1 = _pin("c1.1", "C1", "1", (148.59, 116.84))
    p2 = _pin("c1.2", "C1", "2", (148.59, 124.46))
    glyph = _power_symbol("g-vcc", "VCC", (144.43, 115.57, 147.67, 121.09), anchor=(146.05, 115.57))
    score = _score(_pool(body, p1, p2, glyph), pin_nets={"C1.1": "VCC", "C1.2": "GND"},
                   detect_overlay_short=True)
    assert score.lethal == [] and score.hard == []
    assert _kinds(score, Tier.COSMETIC) == [ViolationKind.SUB_THRESHOLD_GRAZE]
