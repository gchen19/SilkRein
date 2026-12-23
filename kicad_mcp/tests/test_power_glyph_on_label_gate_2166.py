"""SR-2166 — the in-memory frames that MOVE power glyphs could not see a glyph on a label.

``power_glyph_on_label`` (SR-1547) is an INK kind: ``_power_symbol_x_label`` returns
``None`` unless ``detect_ink_overlaps`` is on, and the in-memory frames that move
glyphs — ``legibility_refine`` (cap nudges carry their GND glyphs; pass 2 slides
labels) and the serializer's pierce-clear ``_GlyphPass`` — score with it OFF
(``scoring.SELECTOR_INK_RULER``, SR-1548). Measured under the SR-2125 WIP (9cde38ff):

* dual_ldo_power_tree shipped (1,2,0,3): the pierce-clear pass re-faced U1's GND
  (rot 0 -> 180 at (118.11, 99.06)) onto the ``VDD_3V3`` label to clear a pierce,
  trading a colour-blind ``wire_over_power_glyph`` LETHAL for it — level in its
  LETHAL slot, invisible in ``diagnose``'s. With the gate: (0,2,0,3).
* tps546c23 shipped (2,2,12,25), a GND on ``VOUT`` from refine; with the gate
  (1,2,12,26) — refine refuses 4 such candidates.

``count_power_glyph_on_label`` prices that one kind with the production rule, and
both actors refuse a move that raises it. The geometry is the parser's, copied
from the SR-2125 dual_ldo sheet.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Mutability, Obstacle, ObstaclePool
from kicad_mcp.authoring.sch.pair_classify import count_power_glyph_on_label
from kicad_mcp.authoring.sch_gd.layer1_geometry.legibility_refine import _RefinePass
from kicad_mcp.authoring.sch_gd.serialize_glyphs import _safety_holds

_GND_ROT = {0: (116.81, 99.06, 119.41, 103.06), 90: (118.11, 97.76, 122.11, 100.36),
            180: (116.81, 95.06, 119.41, 99.06), 270: (114.11, 97.76, 118.11, 100.36)}


def _u1_gnd(rot: int, net: str = "GND") -> Obstacle:
    return Obstacle(uuid="u1gnd", kind=Kind.POWER_SYMBOL, name=net,
                    anchor=(118.11, 99.06), bbox=_GND_ROT[rot], rotation_deg=rot,
                    mutability=Mutability.ANCHOR_LOCKED, bbox_at_rotation=_GND_ROT,
                    lib_id=f"power:{net}")


_VDD_3V3 = Obstacle(uuid="vdd", kind=Kind.LABEL, name="VDD_3V3", anchor=(118.11, 96.52),
                    bbox=(115.57, 94.996, 125.6665, 96.8248), rotation_deg=0,
                    mutability=Mutability.ANCHOR_LOCKED, justify="left")

# U2's GND beside its own VDD_3V3 label: boxes overlap, no ink — never counted.
_U2_GND = Obstacle(uuid="u2gnd", kind=Kind.POWER_SYMBOL, name="GND", anchor=(176.53, 105.41),
                   bbox=(175.23, 105.41, 177.83, 109.41), rotation_deg=0,
                   mutability=Mutability.ANCHOR_LOCKED, lib_id="power:GND")
_U2_VDD = Obstacle(uuid="vdd2", kind=Kind.LABEL, name="VDD_3V3", anchor=(179.07, 105.41),
                   bbox=(176.53, 103.886, 186.6265, 105.7148), rotation_deg=180,
                   mutability=Mutability.ANCHOR_LOCKED, justify="left")


def _pool(*obs: Obstacle) -> ObstaclePool:
    p = ObstaclePool()
    for o in obs:
        p.add(o)
    return p


def test_the_refaced_gnd_on_the_label_is_counted():
    assert count_power_glyph_on_label(_pool(_u1_gnd(180), _VDD_3V3)) == 1


def test_the_in_memory_frame_cannot_see_it():
    """The blind spot itself: the ink-off ``score_pool`` the refine frames use
    prices nothing for the pair, while the ink ruler reads it LETHAL."""
    pool = _pool(_u1_gnd(180), _VDD_3V3)
    assert not any(v.kind.value == "power_glyph_on_label"
                   for v in score_pool(pool, detect_overlay_short=True).all())
    lethal = score_pool(pool, detect_overlay_short=True, detect_ink_overlaps=True).lethal
    assert [v.kind.value for v in lethal] == ["power_glyph_on_label"]


def test_the_sideways_face_the_gate_ships_is_clear():
    assert count_power_glyph_on_label(_pool(_u1_gnd(90), _VDD_3V3)) == 0


def test_boxes_only_and_own_net_are_not_counted():
    assert count_power_glyph_on_label(_pool(_U2_GND, _U2_VDD)) == 0
    # a glyph on its OWN net's label reads correctly (power_glyph_on_own_net_label)
    own = _u1_gnd(180, net="VDD_3V3")
    assert count_power_glyph_on_label(_pool(own, _VDD_3V3)) == 0


def test_refine_gate_refuses_a_move_that_raises_the_count():
    r = _RefinePass.__new__(_RefinePass)
    # SR-2125: the count is (glyph-on-label, label-inside-body, #559 text past its box).
    r.cur_gol, r.n_gol_vetoes = (0, 0, 0), 0
    assert r._gol_holds(True, (0, 0, 0))
    assert not r._gol_holds(True, (1, 0, 0))
    assert r.n_gol_vetoes == 1
    assert not r._gol_holds(False, (0, 0, 0))  # a failed gate stays failed, uncounted
    assert r.n_gol_vetoes == 1
    r.cur_gol = (2, 0, 0)                   # the CURRENT count, not the pass start
    assert r._gol_holds(True, (1, 0, 0)) and r._gol_holds(True, (2, 0, 0))
    assert not r._gol_holds(True, (1, 1, 0))   # a label pushed into a body: refused
    # pass 1 (cap nudges) does not gate label-inside-body — see its call site (SR-2125)
    assert r._gol_holds(True, (2, 1, 0), slots=(0, 2))


def test_glyph_pass_gate_refuses_a_lethal_slot_trade_for_a_glyph_on_label():
    """dual_ldo's trade: a colour-blind LETHAL cleared, a glyph drawn on a label —
    level in the LETHAL slot, so slot 4 has to refuse it on its own."""
    cur = (1, 0, 6, 7, 0)
    assert not _safety_holds((1, 0, 5, 7, 1), cur)
    assert _safety_holds((1, 0, 5, 7, 0), cur)
    assert not _safety_holds((2, 0, 5, 7, 0), cur)
