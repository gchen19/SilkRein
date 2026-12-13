"""SR-1954 — the two WIRE × POWER_SYMBOL rules price the wire against the ink the
glyph DRAWS, not its keep-out box (in the ink frame).

``_power_glyph_box`` is ``bboxes_for_power_symbol_rotations``' keep-out (2.6 mm
wide, clipped to 3.4 mm deep); the stock ``power`` library draws an arrow
±0.762 × 2.54 mm and a GND triangle ±1.27 × 2.54 mm. Measured against the
``kicad-cli sch export svg`` oracle (``design/data/sch_gd_1802/scripts/svg_ink.py``)
on the 94 loadable hand references: 6 of the 70 production-lens LETHAL
``wire_over_power_glyph`` and 6 of the 179 eyeball HARD
``wire_through_own_power_body`` had NO shared ink — a wire 0.10-1.18 mm clear of
the drawn glyph, inside the box. On the two heaviest carriers that is the issue's
2 of 19 (0.22 and 0.51 mm clear).

The correction follows ``detect_ink_overlaps``, as SR-1547's ink box and SR-1953's
hand-off do: ``score_schematic``'s production default and the eyeball lens
measure the drawn ink; ``score_pool``'s in-memory frames (the selector, the
pierce-clear actors, ``count_glyph_pierces``) keep the box, so emission and
selection are byte-identical (0 of 101 goldens move).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring.sch import power_glyph_ink as ink
from kicad_mcp.authoring.sch.boundary_score import (
    ViolationKind,
    score_pool,
    score_schematic,
)
from kicad_mcp.authoring.sch.label_geometry import bboxes_for_power_symbol_rotations
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch.pair_classify import _glyph_pierce_hit, count_glyph_pierces

HAND = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
ANCHOR = (150.0, 100.0)


def _glyph(lib_id: str, rot: int = 0, name: str | None = None) -> Obstacle:
    name = name or lib_id.split(":")[1]
    table = bboxes_for_power_symbol_rotations(name, ANCHOR, lib_id=lib_id)
    return Obstacle(uuid=f"pwr-{name}", kind=Kind.POWER_SYMBOL, name=name, anchor=ANCHOR,
                    bbox=table[rot], rotation_deg=rot, bbox_at_rotation=table,
                    mutability=Mutability.ANCHOR_LOCKED, lib_id=lib_id)


def _wire(uuid: str, a, b, name: str = "SIG") -> Obstacle:
    return make_wire_obstacle(uuid, name, a, b)


def _pool(glyph: Obstacle, wire: Obstacle, label_net: str = "SIG") -> ObstaclePool:
    """``glyph`` + a foreign wire coloured ``label_net`` by a label on its far end."""
    p = ObstaclePool()
    p.add(glyph)
    p.add(wire)
    (x0, y0), (x1, y1) = (wire.bbox[0], wire.bbox[1]), (wire.bbox[2], wire.bbox[3])
    lx, ly = (x0, (y0 + y1) / 2) if x1 - x0 > y1 - y0 else ((x0 + x1) / 2, y0)
    p.add(Obstacle(uuid="lab", kind=Kind.LABEL, name=label_net, anchor=(lx, ly),
                   bbox=(lx - 4.0, ly - 0.6, lx, ly + 0.6),
                   mutability=Mutability.ANCHOR_LOCKED))
    return p


def _kinds(sc) -> set[ViolationKind]:
    return {v.kind for v in list(sc.lethal) + list(sc.hard)}


# --- the clearance ruler ------------------------------------------------------

@pytest.mark.parametrize("lib_id,rot", [
    ("power:+3V3", 0), ("power:+3V3", 90), ("power:+3V3", 180), ("power:+3V3", 270),
    ("power:GND", 0), ("power:GND", 90), ("power:GND", 180), ("power:GND", 270),
    ("power:PWR_FLAG", 0), ("power:PWR_FLAG", 180),
])
def test_drawn_ink_lies_inside_the_keep_out_box(lib_id, rot):
    """The ink polygons sit inside the glyph's own box at every rotation — the
    direction is read off the box edge, so the two can never disagree."""
    g = _glyph(lib_id, rot)
    x0, y0, x1, y1 = g.bbox
    for poly in ink.glyph_ink_polys(g):
        for x, y in poly:
            assert x0 - 1e-6 <= x <= x1 + 1e-6 and y0 - 1e-6 <= y <= y1 + 1e-6, (lib_id, rot, poly)


def test_clearance_matches_the_svg_oracle_on_the_issue_pairs():
    """The three numbers SR-1953's oracle read on the carriers: a real crossing
    (pens overlap by one pen), and the two phantoms at 0.2156 / 0.5123 mm."""
    pool = _carrier_pool("four_sided_chip/initial.kicad_sch")
    vcc = next(p for p in pool.iter_kind(Kind.POWER_SYMBOL)
               if p.lib_id == "power:VCC" and p.anchor == (104.0, 106.65))
    seg = ((102.87, 84.84), (102.87, 105.41))
    assert ink.wire_ink_clearance(seg, vcc) == pytest.approx(0.2156, abs=1e-3)
    pool = _carrier_pool("mcu_quad_decoupling/initial.kicad_sch")
    gnd = next(p for p in pool.iter_kind(Kind.POWER_SYMBOL)
               if p.lib_id == "power:GND" and p.anchor == (92.38, 54.36))
    seg = ((91.44, 56.9), (91.44, 78.81))
    assert ink.wire_ink_clearance(seg, gnd) == pytest.approx(0.5123, abs=1e-3)
    gnd2 = next(p for p in pool.iter_kind(Kind.POWER_SYMBOL)
                if p.lib_id == "power:GND" and p.anchor == (92.38, 59.44))
    seg = ((92.38, 61.98), (94.92, 61.98))
    assert ink.wire_ink_clearance(seg, gnd2) == pytest.approx(-0.1524, abs=1e-3)


def _carrier_pool(rel: str) -> ObstaclePool:
    from kicad_mcp.authoring.sch.obstacle_pool_parser_build import build_pool_from_sch
    return build_pool_from_sch(HAND / rel, drop_hidden_pin_names=True)


# --- the LETHAL foreign-wire rule ----------------------------------------------

def test_a_wire_across_the_arrow_is_still_the_short():
    """Positive control: a foreign wire 2.0 mm up the arrow (through the head)."""
    g = _glyph("power:+3V3")
    w = _wire("w", (144.0, 98.0), (156.0, 98.0))
    sc = score_pool(_pool(g, w), detect_overlay_short=True, detect_ink_overlaps=True)
    assert ViolationKind.WIRE_OVER_POWER_GLYPH in _kinds(sc)


def test_a_wire_inside_the_box_but_past_the_arrow_tip_is_not():
    """3.0 mm up: inside the 3.4 mm keep-out, 0.31 mm of air past the 2.54 mm
    tip. The ink frame drops it; the ranking frame (ink OFF) keeps the box."""
    g = _glyph("power:+3V3")
    w = _wire("w", (144.0, 97.0), (156.0, 97.0))
    on = score_pool(_pool(g, w), detect_overlay_short=True, detect_ink_overlaps=True)
    off = score_pool(_pool(g, w), detect_overlay_short=True, detect_ink_overlaps=False)
    assert ViolationKind.WIRE_OVER_POWER_GLYPH not in _kinds(on)
    assert ViolationKind.WIRE_OVER_POWER_GLYPH in _kinds(off)


def test_a_wire_beside_the_arrow_inside_the_text_width_is_not():
    """A rail with a long name keeps a text-wide box; a vertical wire 1.1 mm off
    the pin axis runs the full box depth without touching the ±0.762 mm head."""
    g = _glyph("power:+3V3", name="+3V3_LONG_RAIL")
    w = _wire("w", (151.1, 90.0), (151.1, 99.5))
    on = score_pool(_pool(g, w), detect_overlay_short=True, detect_ink_overlaps=True)
    off = score_pool(_pool(g, w), detect_overlay_short=True, detect_ink_overlaps=False)
    assert ViolationKind.WIRE_OVER_POWER_GLYPH not in _kinds(on)
    assert ViolationKind.WIRE_OVER_POWER_GLYPH in _kinds(off)


def test_a_hairline_gap_still_reads_as_contact():
    """0.94 mm off the axis is 0.026 mm of air to the head tip — under SR-1802's
    half-pixel band, so it stays the short (mcu_quad_decoupling shows them
    touching)."""
    g = _glyph("power:+3V3")
    w = _wire("w", (150.94, 90.0), (150.94, 99.5))
    sc = score_pool(_pool(g, w), detect_overlay_short=True, detect_ink_overlaps=True)
    assert ViolationKind.WIRE_OVER_POWER_GLYPH in _kinds(sc)


def test_a_wire_under_the_triangle_apex_is_not_a_short_on_a_gnd():
    """GND triangle at rot 0 grows DOWN: apex at +2.54. A wire at +3.0 is inside
    the box and 0.31 mm under the apex."""
    g = _glyph("power:GND")
    w = _wire("w", (144.0, 103.0), (156.0, 103.0))
    on = score_pool(_pool(g, w), detect_overlay_short=True, detect_ink_overlaps=True)
    off = score_pool(_pool(g, w), detect_overlay_short=True, detect_ink_overlaps=False)
    assert ViolationKind.WIRE_OVER_POWER_GLYPH not in _kinds(on)
    assert ViolationKind.WIRE_OVER_POWER_GLYPH in _kinds(off)
    real = _wire("w2", (144.0, 101.8), (156.0, 101.8))   # through the bar/sides
    assert ViolationKind.WIRE_OVER_POWER_GLYPH in _kinds(
        score_pool(_pool(g, real), detect_overlay_short=True, detect_ink_overlaps=True))


# --- the HARD own-body pierce rule ----------------------------------------------

def test_pierce_predicate_follows_the_ink_flag_and_the_counter_keeps_the_box():
    g = _glyph("power:GND")
    phantom = _wire("w", (144.0, 103.0), (156.0, 103.0))
    real = _wire("w2", (144.0, 101.8), (156.0, 101.8))
    assert _glyph_pierce_hit(phantom, g) is not None          # the box, as before
    assert _glyph_pierce_hit(phantom, g, ink=True) is None
    assert _glyph_pierce_hit(real, g, ink=True) is not None
    p = ObstaclePool()
    p.add(g)
    p.add(phantom)
    assert count_glyph_pierces(p) == 1                       # the actors' count: unchanged


def test_eyeball_lens_drops_the_phantom_pierce_only():
    g = _glyph("power:GND")
    phantom = _wire("w", (144.0, 103.0), (156.0, 103.0), name="")
    p = ObstaclePool()
    p.add(g)
    p.add(phantom)
    on = score_pool(p, detect_glyph_pierce=True, detect_ink_overlaps=True)
    off = score_pool(p, detect_glyph_pierce=True, detect_ink_overlaps=False)
    assert ViolationKind.WIRE_THROUGH_OWN_POWER_BODY not in _kinds(on)
    assert ViolationKind.WIRE_THROUGH_OWN_POWER_BODY in _kinds(off)


# --- the carriers ---------------------------------------------------------------

@pytest.mark.parametrize("sheet,lethal_after,phantom", [
    # production lens before SR-1954: 12 and 7 (SR-1953's 19 promoted pairs); the
    # phantom = (glyph anchor, wire segment) the oracle read 0.51 / 0.22 mm clear
    ("mcu_quad_decoupling/initial.kicad_sch", 11,
     ((92.38, 54.36), ((91.44, 56.9), (91.44, 78.81)))),
    ("four_sided_chip/initial.kicad_sch", 6,
     ((104.0, 106.65), ((102.87, 84.84), (102.87, 105.41)))),
])
def test_the_carriers_lose_exactly_the_phantom(sheet, lethal_after, phantom):
    """SR-1953's 19 promoted pairs: 17 real stay LETHAL, the 2 phantoms fall out —
    one per carrier, and it is the pair the oracle named. (Ink OFF is not the
    pre-SR-1954 count: that frame also prices uncoloured wires, SR-1536.)"""
    from kicad_mcp.authoring.sch.boundary_score_model import _wire_endpoints
    from kicad_mcp.authoring.sch.obstacle_pool_parser_build import build_pool_from_sch
    sc = score_schematic(HAND / sheet, detect_net_merge=True)
    pool = build_pool_from_sch(HAND / sheet, drop_hidden_pin_names=True)
    hits = [v for v in sc.lethal if v.kind is ViolationKind.WIRE_OVER_POWER_GLYPH]
    assert len(hits) == lethal_after
    pairs = set()
    for v in hits:
        obs = [pool.get(u) for u in v.items]
        pwr = next(o for o in obs if o is not None and o.kind is Kind.POWER_SYMBOL)
        wire = next(o for o in obs if o is not None and o.kind is Kind.WIRE_SEGMENT)
        pairs.add((pwr.anchor, _wire_endpoints(wire)))
    assert phantom not in pairs
