"""SR-2155 — a same-net power-glyph PILEUP is not a doubled rail marker.

Every same-net glyph x glyph overlap used to price COSMETIC
``same_net_power_symbol_overlap``. SR-2125's dual_ldo_power_tree retry moved C3
right and drew its GND glyph onto U1's GND + PWR_FLAG — three glyphs on one spot
— and the scorer charged one cosmetic and one sub-threshold graze for it.

The geometry below is copied from real sheets (anchor, rotation, lib_id and the
parser's bbox), so each case is the obstacle the scorer actually sees:

* the pile:   SR-2125 dual_ldo_power_tree (branch 9cde38ff), lt8640 and tps61235
              (shipped goldens on main @db454984 — the same shape: a cap's GND
              drawn into the regulator's PWR_FLAG diamond);
* harmless:   boot_strap_pullup's driver flag stacked on its own +3V3 glyph,
              adp5052's GND pin column kissing at a corner, tps61088's flag
              beside a GND with 0.63 mm of air.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch.boundary_score import (
    Tier,
    ViolationKind,
    _overlap_area,
    score_pool,
)
from kicad_mcp.authoring.sch.obstacle_pool import Kind, Obstacle, ObstaclePool
from kicad_mcp.authoring.sch.pair_classify import PairContext, classify_pair


def ink_gap(a, b):
    from kicad_mcp.authoring.sch.power_glyph_ink import ink_gap as _gap
    return _gap(a, b)


def shared_ink(a, b):
    from kicad_mcp.authoring.sch.power_glyph_ink import shared_ink as _ink
    return _ink(a, b)


_PILEUP = "power_glyph_pileup"


def _pwr(uid, net, lib, anchor, rot, bbox):
    return Obstacle(uuid=uid, kind=Kind.POWER_SYMBOL, name=net, anchor=anchor,
                    bbox=bbox, rotation_deg=rot, lib_id=f"power:{lib}")


def _classify(a, b):
    return classify_pair(a, b, _overlap_area(a.bbox, b.bbox),
                         PairContext(cosmetic_area_threshold_mm2=0.5))


# dual_ldo_power_tree under SR-2125: U1's GND + its driver flag on one anchor, and
# C3's upward GND from (109.22, 97.79).
U1_GND = _pwr("u1gnd", "GND", "GND", (107.95, 99.06), 270, (103.95, 97.76, 107.95, 100.36))
U1_FLAG = _pwr("u1flag", "GND", "PWR_FLAG", (107.95, 99.06), 0,
               (106.435, 96.02, 109.465, 99.06))
C3_GND = _pwr("c3gnd", "GND", "GND", (109.22, 97.79), 180, (107.92, 93.79, 110.52, 97.79))


def test_the_2125_pile_prices_soft_pileup_not_a_cosmetic():
    pool = ObstaclePool()
    for o in (U1_GND, U1_FLAG, C3_GND):
        pool.add(o)
    sc = score_pool(pool)
    kinds = sorted((v.tier.name, v.kind.value) for v in sc.all())
    assert ("SOFT", "power_glyph_pileup") in kinds, kinds
    assert len(sc.soft) == 1
    # the flag on its own glyph's anchor stays the harmless doubled marker
    assert _classify(U1_GND, U1_FLAG)[:2] == (
        Tier.COSMETIC, ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP)


@pytest.mark.parametrize("flag,gnd", [
    # lt8640: a GND from 5.08 mm above, apex on the flag diamond's tip
    (_pwr("f", "GND", "PWR_FLAG", (165.1, 59.69), 0, (163.585, 56.65, 166.615, 59.69)),
     _pwr("g", "GND", "GND", (165.1, 54.61), 0, (163.8, 54.61, 166.4, 58.61))),
    # tps61235: a GND triangle drawn into the diamond
    (_pwr("f", "GND", "PWR_FLAG", (171.45, 134.62), 0, (169.935, 131.58, 172.965, 134.62)),
     _pwr("g", "GND", "GND", (168.91, 132.08), 90, (168.91, 130.78, 172.91, 133.38))),
])
def test_a_glyph_from_another_anchor_on_a_pwr_flag_is_a_pileup(flag, gnd):
    assert ink_gap(flag, gnd) <= 0.1524
    assert _classify(flag, gnd)[:2] == (Tier.SOFT, _PILEUP)
    assert _classify(gnd, flag)[:2] == (Tier.SOFT, _PILEUP)


def test_the_driver_flag_stacked_on_its_own_rail_glyph_stays_cosmetic():
    rail = _pwr("r", "+3V3", "+3V3", (156.21, 92.71), 0, (154.051, 87.186, 158.369, 92.71))
    flag = _pwr("f", "+3V3", "PWR_FLAG", (156.21, 92.71), 0, (154.695, 89.67, 157.725, 92.71))
    assert shared_ink(rail, flag) > 0.5          # they DO overprint …
    assert _classify(rail, flag)[:2] == (        # … on one marker point
        Tier.COSMETIC, ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP)


def test_a_gnd_pin_column_kissing_at_a_corner_stays_cosmetic():
    a = _pwr("a", "GND", "GND", (144.78, 80.01), 270, (140.78, 78.71, 144.78, 81.31))
    b = _pwr("b", "GND", "GND", (144.78, 82.55), 270, (140.78, 81.25, 144.78, 83.85))
    assert ink_gap(a, b) == 0.0 and shared_ink(a, b) == 0.0
    assert _classify(a, b)[0] is Tier.COSMETIC


def test_a_flag_with_visible_air_beside_a_glyph_stays_cosmetic():
    flag = _pwr("f", "GND", "PWR_FLAG", (160.02, 116.84), 0, (158.505, 113.8, 161.535, 116.84))
    gnd = _pwr("g", "GND", "GND", (163.83, 115.57), 270, (159.83, 114.27, 163.83, 116.87))
    assert ink_gap(flag, gnd) > 0.5
    assert _classify(flag, gnd)[:2] == (
        Tier.COSMETIC, ViolationKind.SAME_NET_POWER_SYMBOL_OVERLAP)


def test_two_glyphs_overprinting_from_different_anchors_is_a_pileup():
    # a GND drawn 0.6 mm below another, same direction: most of its triangle
    a = _pwr("a", "GND", "GND", (100.0, 100.0), 0, (98.7, 100.0, 101.3, 104.0))
    b = _pwr("b", "GND", "GND", (100.0, 100.6), 0, (98.7, 100.6, 101.3, 104.6))
    assert _classify(a, b)[:2] == (Tier.SOFT, _PILEUP)


def test_different_nets_are_not_a_pileup():
    flag = _pwr("f", "GND", "PWR_FLAG", (165.1, 59.69), 0, (163.585, 56.65, 166.615, 59.69))
    rail = _pwr("g", "VIN", "GND", (165.1, 54.61), 0, (163.8, 54.61, 166.4, 58.61))
    assert _classify(flag, rail)[1] != _PILEUP
