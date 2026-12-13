"""SR-3292 — a FOREIGN wire through text is priced per crossing (HARD
``wire_through_text``), not by shared bbox area.

A wire box is ~0.1 mm thick, so a wire straight through a 1.27 mm label shares
~0.18 mm² of box: under the 0.5 mm² cosmetic gate the pair classifier graded it
a COSMETIC ``sub_threshold_graze``. On SR-3000's round-4 ksz8081 one MDC wire ran
through nine of U1's labels and every one was COSMETIC in every frame.
"""
from __future__ import annotations

import pytest
from silkroute.schematic.authoring.sch import wire_through_text as wtt
from silkroute.schematic.authoring.sch.boundary_score import Tier, ViolationKind, score_pool
from silkroute.schematic.authoring.sch.obstacle_pool import (
    Kind,
    Obstacle,
    ObstaclePool,
    make_wire_obstacle,
)

_KIND = ViolationKind.WIRE_THROUGH_TEXT


def _pool(*obs) -> ObstaclePool:
    pool = ObstaclePool()
    for ob in obs:
        pool.add(ob)
    return pool


def _text(kind, name, anchor, bbox, uuid):
    return Obstacle(uuid=uuid, kind=kind, name=name, anchor=anchor, bbox=bbox)


# A horizontal label "TXD0" anchored at (100, 50), text running right.
_LABEL = _text(Kind.LABEL, "TXD0", (100.0, 50.0), (100.0, 49.4, 104.3, 50.6), "lab")


def _hits(pool, nets=None):
    return list(wtt.detect_wire_through_text(pool, nets or {}))


def test_perpendicular_foreign_wire_through_label_is_hard():
    wire = make_wire_obstacle("w", "MDC", (102.0, 45.0), (102.0, 55.0))
    pool = _pool(_LABEL, wire)
    hits = _hits(pool, {"w": frozenset({"MDC"})})
    assert [(v.tier, v.kind, v.items) for v in hits] == [(Tier.HARD, _KIND, ("w", "lab"))]
    # ...while the area rule alone grades the same pair COSMETIC (the defect).
    base = score_pool(pool, detect_wire_through_text=False)
    assert not [v for v in base.all() if v.tier in (Tier.LETHAL, Tier.HARD, Tier.SOFT)
                and "lab" in v.items]


def test_own_net_wire_is_not_a_strike():
    wire = make_wire_obstacle("w", "TXD0", (102.0, 45.0), (102.0, 55.0))
    assert _hits(_pool(_LABEL, wire), {"w": frozenset({"TXD0"})}) == []


def test_wire_ending_on_the_label_anchor_is_its_own_wire():
    wire = make_wire_obstacle("w", "", (95.0, 50.0), (100.0, 50.0))
    assert _hits(_pool(_LABEL, wire)) == []


def test_wire_ending_on_its_pin_is_not_over_that_pins_text():
    pin_text = _text(Kind.PIN_TEXT, "3", (100.0, 50.0), (98.0, 49.0, 101.0, 50.2), "pt")
    own = make_wire_obstacle("w", "", (100.0, 50.0), (110.0, 50.0))
    assert _hits(_pool(pin_text, own)) == []
    foreign = make_wire_obstacle("f", "X", (99.0, 45.0), (99.0, 55.0))
    hits = _hits(_pool(pin_text, foreign), {"f": frozenset({"X"})})
    assert [v.items for v in hits] == [("f", "pt")]


def test_caption_strike_counts_and_a_wire_beside_the_text_does_not():
    cap = _text(Kind.FREE_TEXT, "[Value] 600R@100MHz", (150.0, 80.0),
                (145.0, 79.4, 155.0, 80.6), "cap")
    through = make_wire_obstacle("t", "A", (150.0, 70.0), (150.0, 90.0))
    beside = make_wire_obstacle("b", "A", (156.0, 70.0), (156.0, 90.0))
    assert [v.items for v in _hits(_pool(cap, through, beside))] == [("t", "cap")]


def test_corner_touch_below_min_run_is_not_a_strike():
    # 0.02 mm inside the box edge
    wire = make_wire_obstacle("w", "X", (104.28, 45.0), (104.28, 55.0))
    assert wtt.run_through_box((104.28, 45.0), (104.28, 55.0), (100.0, 49.4, 104.3, 50.6)) > 0
    assert _hits(_pool(_LABEL, wire), {"w": frozenset({"X"})}) != []  # inside the box: counts
    outside = make_wire_obstacle("o", "X", (104.4, 45.0), (104.4, 55.0))
    assert _hits(_pool(_LABEL, outside), {"o": frozenset({"X"})}) == []


@pytest.mark.parametrize("switch,expected", [(False, 0), (True, 1)])
def test_score_pool_follows_the_one_switch(monkeypatch, switch, expected):
    monkeypatch.setattr(wtt, "IN_EVERY_FRAME", switch)
    pool = _pool(_LABEL, make_wire_obstacle("w", "MDC", (102.0, 45.0), (102.0, 55.0)))
    s = score_pool(pool)  # no explicit argument: every frame reads the switch
    assert sum(1 for v in s.hard if v.kind is _KIND) == expected
    # an explicit caller choice always wins
    assert sum(1 for v in score_pool(pool, detect_wire_through_text=not switch).hard
               if v.kind is _KIND) == 1 - expected
