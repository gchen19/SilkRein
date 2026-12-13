"""SR-1547 — the POWER_SYMBOL×LABEL rule. A rail glyph drawn on a net label was
UNPRICED under every lens (the pair table had every neighbour but this one); the
SR-1553 calibration ledger found 205 such pairs over the corpus + hand references,
29 judged LETHAL (a GND triangle over "VIN" on the VIN pin row reads as GND tied to
VIN), 154 boxes-only and judged "none".

The rule prices INK — the glyph box (``_power_glyph_box``) against the label's
text zone (``_label_text_zone``; a global/hier label's bbox) — never the bboxes:

* boxes-only (the glyph's net-name text zone over the label's connection pad)
  stays unpriced; a sub-threshold touch is the usual cosmetic graze;
* a FOREIGN glyph drawn on the label text is ``power_glyph_on_label`` — LETHAL
  under ``detect_overlay_short`` (the production default), HARD otherwise;
* below ``_POWER_GLYPH_ON_LABEL_LETHAL_MM2`` the glyph touches a letter rather
  than covering the label: SOFT ``inter_net_label_overlap``;
* a glyph BONDED to the label's net (same name, or the label's wire run
  coloured with the glyph's net and nothing else) reads correctly
  and is legibility only: SOFT ``power_glyph_on_own_net_label``, HARD once half
  the label's text zone is under the glyph;
* a ``power:PWR_FLAG`` is priced on its DRAWN glyph — stem line + diamond
  (SR-1705, ``_power_glyph_ink_rects``) — not its keep-out bbox, so the label
  SR-1651 anchors on the flag reads as what KiCad draws: text beside a stem;
* the whole rule is behind ``detect_ink_overlaps`` (OFF in ``score_pool`` — the
  selector's and the in-memory refine passes' frame — ON in ``score_schematic``).

Synthetic pools (the ``test_scorer_ink_overlaps_1534`` idiom). Geometry mirrors
the parser's: a ``power:GND`` at anchor (10, 10) pointing down is bbox
(8.7, 10, 11.3, 14) with a 3.4 mm glyph box; a plain rot-0 left-justified label
carries a 2.54 mm pad strip BEHIND its anchor and ~1.8 mm-tall text in front.
"""
from __future__ import annotations

import dataclasses

from kicad_mcp.authoring.sch.boundary_score import (
    _POWER_GLYPH_ON_LABEL_LETHAL_MM2,
    Tier,
    ViolationKind,
    _power_glyph_ink_box,
    _power_glyph_ink_rects,
    score_pool,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_wire_obstacle,
)


def _pool(*obstacles: Obstacle) -> ObstaclePool:
    p = ObstaclePool()
    for ob in obstacles:
        p.add(ob)
    return p


def _gnd(uuid="pwr", net="GND", anchor=(10.0, 10.0)) -> Obstacle:
    ax, ay = anchor
    return Obstacle(uuid=uuid, kind=Kind.POWER_SYMBOL, name=net, anchor=anchor,
                    bbox=(ax - 1.3, ay, ax + 1.3, ay + 4.0),
                    mutability=Mutability.ANCHOR_LOCKED)


def _label(name, anchor, *, kind=Kind.LABEL, uuid="lab", chars=None) -> Obstacle:
    """Rot-0 left-justified label: pad strip 2.54 mm behind the anchor, text
    ~1.1 mm per character in front, 1.82 mm tall."""
    ax, ay = anchor
    n = chars if chars is not None else len(name)
    return Obstacle(uuid=uuid, kind=kind, name=name, anchor=anchor,
                    bbox=(ax - 2.54, ay - 0.91, ax + 1.1 * n, ay + 0.91),
                    rotation_deg=0, mutability=Mutability.ANCHOR_LOCKED, justify="left")


def _score(pool, **kw):
    kw.setdefault("detect_ink_overlaps", True)
    kw.setdefault("detect_overlay_short", True)
    return score_pool(pool, **kw)


def _pair_verdicts(score) -> list[tuple[Tier, ViolationKind]]:
    return [(v.tier, v.kind) for v in score.all() if set(v.items) == {"pwr", "lab"}]


# --------------------------------------------------------------------- foreign net

def test_foreign_glyph_drawn_on_label_text_is_lethal():
    # GND glyph box x 8.7..11.3, y 10..13.4; "VIN" text zone x 9.5..12.8, y 11.09..12.91
    # -> 1.8 x 1.82 = 3.28 mm² of the label's text under the triangle.
    sc = _score(_pool(_gnd(), _label("VIN", (9.5, 12.0))))
    assert _pair_verdicts(sc) == [(Tier.LETHAL, ViolationKind.POWER_GLYPH_ON_LABEL)]
    (v,) = sc.lethal
    assert "reads as the GND rail on net VIN" in v.description


def test_overlay_short_off_prices_the_same_ink_hard():
    sc = _score(_pool(_gnd(), _label("VIN", (9.5, 12.0))), detect_overlay_short=False)
    assert _pair_verdicts(sc) == [(Tier.HARD, ViolationKind.POWER_GLYPH_ON_LABEL)]


def test_ink_overlaps_off_leaves_the_pair_unpriced():
    """The selector's / refine passes' frame: byte-identical to before SR-1547."""
    sc = _score(_pool(_gnd(), _label("VIN", (9.5, 12.0))), detect_ink_overlaps=False)
    assert _pair_verdicts(sc) == []


def test_boxes_only_overlap_is_not_a_collision():
    """The label's connection pad under the glyph's text zone: bboxes overlap by
    2.3 mm², no ink touches (154 of the ledger's 205 pairs) — unpriced."""
    lab = _label("VIN", (11.5, 12.0))              # text starts 0.2 mm right of the glyph box
    assert lab.bbox[0] < 11.3                      # the bboxes DO overlap
    sc = _score(_pool(_gnd(), lab))
    assert _pair_verdicts(sc) == []


def test_glyph_touching_one_letter_is_soft():
    """Ink above the cosmetic threshold but below the drawn-on threshold — "GND tip
    touches the N of AVIN" — is the SOFT different-net text touch."""
    lab = _label("AVIN", (11.0, 12.0))             # 0.3 x 1.82 = 0.55 mm² of ink
    sc = _score(_pool(_gnd(), lab))
    assert 0.5 <= 0.3 * 1.82 < _POWER_GLYPH_ON_LABEL_LETHAL_MM2
    assert _pair_verdicts(sc) == [(Tier.SOFT, ViolationKind.INTER_NET_LABEL_OVERLAP)]


def test_sub_threshold_touch_is_a_cosmetic_graze():
    lab = _label("VIN", (11.1, 12.0))              # 0.2 x 1.82 = 0.36 mm²
    sc = _score(_pool(_gnd(), lab))
    assert _pair_verdicts(sc) == [(Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)]


def test_global_label_is_measured_on_its_bbox():
    """Global / hierarchical labels carry no pad strip: the bbox is the ink."""
    lab = _label("VIN", (11.5, 12.0), kind=Kind.GLOBAL_LABEL)   # bbox reaches back to 8.96
    sc = _score(_pool(_gnd(), lab))
    assert _pair_verdicts(sc) == [(Tier.LETHAL, ViolationKind.POWER_GLYPH_ON_LABEL)]


# --------------------------------------------------------------------- bonded

def test_same_net_glyph_on_label_is_soft_legibility():
    sc = _score(_pool(_gnd(), _label("GND", (9.5, 12.0), chars=5)))   # 3.28 of 9.6 mm²
    assert _pair_verdicts(sc) == [(Tier.SOFT, ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL)]


def test_same_net_glyph_covering_half_the_label_is_hard():
    sc = _score(_pool(_gnd(), _label("GND", (9.5, 12.0), chars=2)))   # 1.8 of 2.2 -> 82 %
    assert _pair_verdicts(sc) == [(Tier.HARD, ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL)]


def test_glyph_terminating_the_labelled_wire_is_bonded():
    """The ground-sense idiom (tps546c25 GOSNS): the GND triangle's stub joins the
    wire its label names, so the run is coloured {GND, GOSNS} — it IS that net's
    rail, and the crowding is SOFT."""
    stub = make_wire_obstacle("w1", "", (10.0, 6.0), (10.0, 10.0))     # ends at the glyph anchor
    run = make_wire_obstacle("w2", "", (10.0, 6.0), (10.0, 12.0))      # ends at the label anchor
    sc = _score(_pool(_gnd(), _label("GOSNS", (10.0, 12.0)), stub, run))
    assert _pair_verdicts(sc) == [(Tier.SOFT, ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL)]


def test_label_on_a_run_carrying_a_third_name_is_not_bonded():
    """ltm4644's hand reference: VIN1 anchored on a GND column bus that also
    carries VOUT2. The label sits on the rail's wire — the judge reads the
    short, and so must the scorer."""
    run = make_wire_obstacle("w", "VOUT2", (9.5, 12.0), (9.5, 20.0))   # coloured VOUT2 ...
    bus = make_wire_obstacle("w2", "GND", (9.5, 20.0), (9.5, 30.0))    # ... and GND
    sc = _score(_pool(_gnd(), _label("VIN1", (9.5, 12.0)), run, bus))
    assert (Tier.LETHAL, ViolationKind.POWER_GLYPH_ON_LABEL) in _pair_verdicts(sc)


def test_label_wire_coloured_with_the_glyph_net_is_bonded():
    """A wire through the label's anchor that carries the glyph's net (a corner
    run rather than one segment) bonds the two too."""
    wire = make_wire_obstacle("w", "GND", (9.5, 12.0), (9.5, 20.0))
    sc = _score(_pool(_gnd(), _label("GOSNS", (9.5, 12.0)), wire))
    assert _pair_verdicts(sc) == [(Tier.SOFT, ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL)]


def test_label_wire_on_another_net_does_not_bond():
    wire = make_wire_obstacle("w", "VIN", (9.5, 12.0), (9.5, 20.0))
    sc = _score(_pool(_gnd(), _label("VIN", (9.5, 12.0)), wire))
    assert (Tier.LETHAL, ViolationKind.POWER_GLYPH_ON_LABEL) in _pair_verdicts(sc)


# --------------------------------------------------------------------- PWR_FLAG (SR-1705)
# A PWR_FLAG is priced on what KiCad DRAWS — a 1.27 mm stem line, then the diamond
# 1.27..2.54 mm out, ±1.016 across — not on its 3.03 x 3.04 mm keep-out bbox. The
# geometry below is the parser's, read off SR-1653's opamp sheets: a rot-0 flag has
# its anchor on the bbox's bottom edge; a plain rot-0 label's bbox runs 2.54 mm
# behind the anchor, 1.524 above and 0.305 below it, the text zone in front.

def _flag(net="V-", anchor=(10.0, 10.0), *, grows="up", lib_id="power:PWR_FLAG") -> Obstacle:
    ax, ay = anchor
    bbox = {"up": (ax - 1.515, ay - 3.04, ax + 1.515, ay),
            "right": (ax, ay - 1.515, ax + 3.04, ay + 1.515)}[grows]
    return Obstacle(uuid="pwr", kind=Kind.POWER_SYMBOL, name=net, anchor=anchor,
                    bbox=bbox, mutability=Mutability.ANCHOR_LOCKED, lib_id=lib_id)


def _plabel(name, anchor, *, width, toward="right") -> Obstacle:
    """Parser-faithful plain label: text ``width`` mm long growing ``toward``."""
    ax, ay = anchor
    if toward == "right":
        bbox, rot, just = (ax - 2.54, ay - 1.524, ax + width, ay + 0.305), 0, "left"
    elif toward == "up":
        bbox, rot, just = (ax - 1.524, ay - width, ax + 0.305, ay + 2.54), 90, "left"
    else:
        bbox, rot, just = (ax - width, ay - 1.524, ax + 2.54, ay + 0.305), 180, "right"
    return Obstacle(uuid="lab", kind=Kind.LABEL, name=name, anchor=anchor, bbox=bbox,
                    rotation_deg=rot, mutability=Mutability.ANCHOR_LOCKED, justify=just)


def test_pwr_flag_ink_is_its_stem_and_diamond():
    stem, diamond = _power_glyph_ink_rects(_flag())
    assert stem == (10.0 - 0.0762, 10.0 - 1.27, 10.0 + 0.0762, 10.0)
    assert diamond == (10.0 - 1.016, 10.0 - 2.54, 10.0 + 1.016, 10.0 - 1.27)
    stem, diamond = _power_glyph_ink_rects(_flag(grows="right"))
    assert stem == (10.0, 10.0 - 0.0762, 11.27, 10.0 + 0.0762)
    assert diamond == (11.27, 10.0 - 1.016, 12.54, 10.0 + 1.016)


def test_other_glyphs_and_an_ambiguous_flag_keep_the_ink_box():
    gnd = _gnd()
    assert _power_glyph_ink_rects(gnd) == [_power_glyph_ink_box(gnd)]
    odd = dataclasses.replace(_flag(), anchor=(10.0, 8.5))   # on no bbox edge
    assert _power_glyph_ink_rects(odd) == [_power_glyph_ink_box(odd)]


def test_flag_coincident_with_its_own_net_label_is_a_graze():
    """SR-1651's naming idiom — "V-" anchored ON the flag, text beside the stem and
    under the diamond. The kicad-cli SVG shows no shared ink (0.07 mm gap); the
    keep-out box read 58 % of the label obscured and went HARD."""
    lab = _plabel("V-", (10.0, 10.0), width=2.159)
    assert _pair_verdicts(_score(_pool(_flag(), lab))) == [
        (Tier.COSMETIC, ViolationKind.SUB_THRESHOLD_GRAZE)]
    boxed = _flag(lib_id="")                      # the same bbox priced as a box
    assert _pair_verdicts(_score(_pool(boxed, lab))) == [
        (Tier.HARD, ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL)]


def test_flag_stem_running_into_its_own_label_text_is_soft():
    """opamp_noninverting's VIN (run_on_spec): the flag sits 2.54 mm from the
    label anchor and its stem climbs into the V of "VIN" — a real touch, still
    readable: SOFT."""
    lab = _plabel("VIN", (12.54, 10.0), width=3.238, toward="left")
    assert _pair_verdicts(_score(_pool(_flag(net="VIN"), lab))) == [
        (Tier.SOFT, ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL)]


def test_flag_diamond_drawn_on_its_own_label_text_is_still_hard():
    """The re-measure is not an exemption: a diamond ON the text still eclipses it."""
    lab = _plabel("V-", (9.0, 8.425), width=2.0)  # text zone 9..11 x 6.9..8.73
    assert _pair_verdicts(_score(_pool(_flag(), lab))) == [
        (Tier.HARD, ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL)]


def test_flag_diamond_on_a_foreign_label_is_still_lethal():
    lab = _plabel("VIN", (9.0, 8.425), width=2.0)
    assert _pair_verdicts(_score(_pool(_flag(net="V-"), lab))) == [
        (Tier.LETHAL, ViolationKind.POWER_GLYPH_ON_LABEL)]


def test_label_reading_along_the_flag_axis_keeps_the_box():
    """opamp_difference (main): a vertical "V-" anchored on the flag reads UP the
    stem and draws its "-" inside the diamond — a lost character ("V-" or "V+"?).
    The drawn-glyph area reads 35 %, so this orientation keeps the box: HARD."""
    lab = _plabel("V-", (10.0, 10.0), width=2.159, toward="up")
    assert _power_glyph_ink_rects(_flag(), lab) == [_power_glyph_ink_box(_flag())]
    assert _pair_verdicts(_score(_pool(_flag(), lab))) == [
        (Tier.HARD, ViolationKind.POWER_GLYPH_ON_OWN_NET_LABEL)]
